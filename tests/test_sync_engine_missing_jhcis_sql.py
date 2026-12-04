import json
import queue
import tempfile
import tkinter as tk
import unittest
from pathlib import Path
from tkinter import ttk as tk_ttk
from unittest.mock import MagicMock, patch

from mysql.connector import Error

from file_importer_43 import F43ImportPartialError
from main import JHCISPersonSyncApp
from sync_engine import (
    load_config,
    get_sql_mappings,
    mapping_sql_fingerprint,
    preview_incremental_counts,
    sync_jhcis_to_district,
    sync_incremental_to_district,
)


class ExcludedRowsReportingTests(unittest.TestCase):
    def setUp(self):
        self.query = "SELECT pid, d_update FROM source WHERE valid = 1"
        self.mapping = {
            "task_code": "PROCEDURE_OPD",
            "district_table": "org_procedure_opd",
            "jhcis_extract_sql": self.query,
            "jhcis_excluded_sql": "SELECT pid, d_update FROM source WHERE valid = 0",
            "jhcis_excluded_source_sha256": mapping_sql_fingerprint(self.query),
        }
        self.source = MagicMock()
        self.source_cursor = self.source.cursor.return_value
        self.source_cursor.description = [("pid",), ("d_update",)]
        self.source_cursor.fetchone.return_value = {"row_count": 3}
        self.source_cursor.fetchmany.side_effect = [
            [{"pid": "1", "d_update": "2026-01-01"}], []
        ]
        self.district = MagicMock()
        self.district_cursor = self.district.cursor.return_value
        self.district_cursor.description = [("pid",), ("d_update",)]

    def run_sync(self, **kwargs):
        with patch("sync_engine.get_district_db_config", return_value={}), \
             patch("sync_engine.get_jhcis_connection", return_value=self.source), \
             patch("sync_engine.get_district_connection", return_value=self.district), \
             patch("sync_engine.log_error"), \
             patch("sync_engine._dynamic_report") as report:
            result = sync_jhcis_to_district(
                self.mapping, {"code": "001"}, {}, {}, **kwargs
            )
        return result, report

    def test_reports_excluded_rows_and_inserts_only_query_results(self):
        result, report = self.run_sync()
        self.assertEqual(result["count"], 1)
        self.assertEqual(result["excluded_count"], 3)
        self.assertEqual(self.district_cursor.executemany.call_args.args[1],
                         [("1", "2026-01-01")])
        self.assertTrue(any("คัดออก 3 แถว" in call.args[1]
                            for call in report.call_args_list))

    def test_incremental_exclusion_count_uses_same_cutoff(self):
        self.run_sync(sync_options={"sync_mode": "incremental"},
                      cutoff="2026-01-01")
        statements = self.source_cursor.execute.call_args_list
        count_call = next(call for call in statements
                          if "AS _excluded_src" in call.args[0])
        extract_call = next(call for call in statements
                            if "AS _sync_src" in call.args[0])
        self.assertEqual(count_call.args[1], ("2026-01-01",))
        self.assertEqual(extract_call.args[1], ("2026-01-01",))

    def test_changed_source_sql_stops_before_connecting(self):
        self.mapping["jhcis_extract_sql"] += " "
        self.mapping["jhcis_extract_sql"] += "AND other = 1"
        with patch("sync_engine.get_district_db_config", return_value={}), \
             patch("sync_engine.get_jhcis_connection") as connect:
            with self.assertRaisesRegex(ValueError, "ไม่ตรง"):
                sync_jhcis_to_district(self.mapping, {"code": "001"}, {}, {})
        connect.assert_not_called()

    def test_count_failure_stops_before_district_writes(self):
        self.source_cursor.execute.side_effect = [None, RuntimeError("count failed")]
        with self.assertRaisesRegex(RuntimeError, "count failed"):
            self.run_sync()
        self.district_cursor.executemany.assert_not_called()

    def test_required_report_cannot_be_omitted(self):
        self.mapping["jhcis_extract_sql"] = "/* exclusion_report_required */ " + self.query
        self.mapping["jhcis_excluded_sql"] = None
        self.mapping["jhcis_excluded_source_sha256"] = None
        with patch("sync_engine.get_district_db_config", return_value={}), \
             patch("sync_engine.get_jhcis_connection") as connect:
            with self.assertRaisesRegex(ValueError, "ต้องกำหนด SQL"):
                sync_jhcis_to_district(self.mapping, {"code": "001"}, {}, {})
        connect.assert_not_called()

    def test_incremental_fallback_recounts_exclusions_for_full_mode(self):
        self.source_cursor.execute.side_effect = [None, None, Error("incremental failed"), None, None]
        self.source_cursor.fetchone.side_effect = [{"row_count": 1}, {"row_count": 5}]
        result, _ = self.run_sync(sync_options={"sync_mode": "incremental"},
                                  cutoff="2026-01-01")
        self.assertEqual(result["excluded_count"], 5)
        count_calls = [call for call in self.source_cursor.execute.call_args_list
                       if "AS _excluded_src" in call.args[0]]
        self.assertEqual(len(count_calls), 2)
        self.assertNotIn("WHERE `d_update` >=", count_calls[1].args[0])

    def test_procedure_count_query_matches_extraction_except_length_filter(self):
        root = Path(__file__).resolve().parents[1] / "sql"
        extraction = (root / "extract_procedure_opd.sql").read_text(encoding="utf-8")
        excluded = (root / "count_excluded_procedure_opd.sql").read_text(encoding="utf-8")
        normalized = extraction.removeprefix("/* exclusion_report_required */\n")
        normalized = normalized.replace(" <= 7\n", " > 7\n")
        normalized = normalized.split("ORDER BY visit.pcucode ASC", 1)[0].strip()
        self.assertEqual(normalized, excluded.strip())

    def test_legacy_schema_still_loads_unrelated_mappings(self):
        cursor = self.district.cursor.return_value
        cursor.execute.side_effect = [
            Error(msg="Unknown column 'jhcis_excluded_sql'", errno=1054), None
        ]
        cursor.fetchall.return_value = [{"task_code": "PERSON"}]
        with patch("sync_engine.get_district_connection", return_value=self.district), \
             patch("sync_engine.log_info") as log:
            result = get_sql_mappings({})
        self.assertEqual(result, [{"task_code": "PERSON"}])
        log.assert_called_once()


class ImportResultUiTests(unittest.TestCase):
    def setUp(self):
        self.app = object.__new__(JHCISPersonSyncApp)
        self.app.root = MagicMock()
        self.app.import_busy = False
        self.app.import_event_queue = queue.Queue()
        self.app.import_status_var = MagicMock()
        self.app._set_43_import_busy = MagicMock()
        self.app._render_43_import_entries = MagicMock()
        self.app._on_43_import_selection = MagicMock()
        self.app._append_43_import_log = MagicMock()
        self.app._show_43_import_result = MagicMock()
        self.result = {
            "imported": 2, "skipped_rows": 1, "homes_updated": 0,
            "failed_files": [],
            "files": [{
                "display_name": "clinic.zip -> SERVICE.txt", "task_code": "SERVICE",
                "table": "org_service", "total_rows": 3, "imported": 2,
                "skipped_rows": 1, "homes_updated": 0, "status": "success",
                "error": None,
            }],
        }

    def test_import_event_opens_per_file_summary_with_skipped_warning(self):
        self.app.import_event_queue.put(("operation_done", "import", self.result, None))
        self.app._drain_43_import_events()
        result, title, summary = self.app._show_43_import_result.call_args.args
        self.assertIs(result, self.result)
        self.assertIn("ถูกข้าม", title)
        self.assertIn("ข้าม 1", summary)

    def test_partial_import_event_reports_committed_files(self):
        error = F43ImportPartialError(RuntimeError("database unavailable"), self.result)
        self.app.import_event_queue.put(("operation_done", "import", self.result, error))
        self.app._drain_43_import_events()
        result, title, summary = self.app._show_43_import_result.call_args.args
        self.assertIs(result, self.result)
        self.assertIn("ไม่สมบูรณ์", title)
        self.assertIn("2 รายการ", summary)
        self.assertIn("database unavailable", summary)

    def test_full_import_separates_district_failure_from_host_upload(self):
        error = F43ImportPartialError(RuntimeError("database unavailable"), self.result)
        self.app.import_event_queue.put(("full_import_done", self.result, None, error))
        self.app._drain_43_import_events()
        result, title, summary = self.app._show_43_import_result.call_args.args
        self.assertIs(result, self.result)
        self.assertIn("ไม่สำเร็จ", title)
        self.assertIn("ยังไม่ได้ส่งขึ้น Host DB", summary)
        self.assertIn("นำเข้าฐานอำเภอไม่สมบูรณ์", summary)

    def test_full_import_displays_partial_host_count_as_aggregate(self):
        error = RuntimeError("Host DB unavailable")
        self.app.import_event_queue.put(("full_import_done", self.result, 1, error))
        self.app._drain_43_import_events()
        _, _, summary = self.app._show_43_import_result.call_args.args
        self.assertIn("Host DB ส่ง 1 รายการ", summary)
        self.assertIn("ส่งขึ้น Host DB ไม่สำเร็จ", summary)
        self.assertIn("รายละเอียดรายแฟ้มเป็นผลการนำเข้าฐานอำเภอ", summary)

    def test_partial_worker_events_preserve_report_for_both_import_buttons(self):
        error = F43ImportPartialError(RuntimeError("database unavailable"), self.result)
        self.app.config = {"district_db": {}, "hostatom_db": {}}
        self.app.import_entries = [{
            "checked": True, "validation_ok": True, "mapping": {"task_code": "SERVICE"}
        }]

        def thread_factory(*, target, daemon):
            thread = MagicMock()
            thread.start.side_effect = target
            return thread

        with patch("main.threading.Thread", side_effect=thread_factory), \
             patch("main.import_selected_files", side_effect=error):
            self.app._start_43_import()
            self.assertEqual(self.app.import_event_queue.get_nowait(),
                             ("operation_done", "import", self.result, error))
            self.app._start_43_full_import()
            self.assertEqual(self.app.import_event_queue.get_nowait(),
                             ("full_import_done", self.result, None, error))

    def test_summary_window_displays_each_file_and_long_error_details(self):
        try:
            root = tk.Tk()
        except tk.TclError:
            self.skipTest("Tk display is unavailable")
        root.withdraw()
        app = object.__new__(JHCISPersonSyncApp)
        app.root = root
        failed = {
            **self.result["files"][0], "display_name": "second.txt",
            "imported": 0, "status": "failed", "error": "รายละเอียดข้อผิดพลาด",
        }
        unknown = {
            **failed, "display_name": "third.txt", "status": "unknown",
            "error": "commit connection lost",
        }
        other_files = [
            {**self.result["files"][0], "display_name": f"file-{index}.txt"}
            for index in range(40)
        ]
        result = {
            **self.result,
            "files": [self.result["files"][0], failed, unknown, *other_files],
        }
        try:
            app._show_43_import_result(result, "สรุป", "รวม 2 รายการ")
            root.update()
            window = next(child for child in root.winfo_children()
                          if isinstance(child, tk.Toplevel))
            container = next(child for child in window.winfo_children()
                             if isinstance(child, tk_ttk.Frame))
            tree = next(child for child in container.winfo_children()
                        if isinstance(child, tk_ttk.Treeview))
            self.assertEqual(len(tree.get_children()), 43)
            self.assertTrue(tree.cget("yscrollcommand"))
            self.assertTrue(tree.cget("xscrollcommand"))
            self.assertEqual(tree.item("0", "values")[0], "clinic.zip -> SERVICE.txt")
            self.assertIn("รายละเอียดข้อผิดพลาด", tree.item("1", "values")[-1])
            self.assertEqual(tree.item("2", "values")[4], "ไม่ยืนยัน")
            self.assertIn("ไม่ยืนยันผล Commit", tree.item("2", "values")[-1])
            tree.selection_set("1")
            tree.event_generate("<<TreeviewSelect>>")
            root.update()
            labels = [child for child in container.winfo_children()
                      if isinstance(child, tk_ttk.Label) and child.cget("textvariable")]
            self.assertTrue(any("รายละเอียดข้อผิดพลาด" in root.getvar(label.cget("textvariable"))
                                for label in labels))
        finally:
            root.destroy()


class MissingJhcisSqlTests(unittest.TestCase):
    def setUp(self):
        self.config = {
            "district_db": {},
            "jhcis_default": {},
            "hostatom_db": {"batch_size": 500},
        }
        self.hospital = {"code": "001", "name": "Clinic"}
        self.mapping = {
            "task_code": "SERVICE",
            "jhcis_extract_sql": None,
            "district_table": "org_service",
            "is_active": 1,
        }

    def test_load_config_recovers_mojibake_hospital_names_without_writing_file(self):
        garbled_name = (
            "\u0e40\u0e18\u0e03\u0e40\u0e18\u009e."
            "\u0e40\u0e18\u0e0a\u0e40\u0e18\u2022."
        )
        garbled_short_name = (
            "\u0e40\u0e19\u20ac\u0e40\u0e18\u0e07"
            "\u0e40\u0e18\u008a 2"
        )
        with tempfile.TemporaryDirectory() as temporary_directory:
            config_path = Path(temporary_directory) / "config.json"
            original_config = {
                "district_db": {"host": "district.example"},
                "hospitals": [{
                    "code": "001",
                    "name": garbled_name,
                    "selected": True,
                }, {
                    "code": "002",
                    "name": garbled_short_name,
                    "selected": True,
                }],
            }
            config_path.write_text(
                json.dumps(original_config, ensure_ascii=False),
                encoding="utf-8",
            )

            with patch("sync_engine.CONFIG_FILE", str(config_path)):
                loaded_config = load_config()

            self.assertEqual(
                loaded_config["hospitals"][0]["name"],
                "รพ.สต.",
            )
            self.assertEqual(
                loaded_config["hospitals"][1]["name"],
                "เวช 2",
            )
            self.assertEqual(
                json.loads(config_path.read_text(encoding="utf-8")),
                original_config,
            )

    @patch("main.run_sync_task", return_value={"count": 2})
    def test_host_db_upload_groups_imported_keys_and_limits_to_source_dataset(
        self, run_sync_task
    ):
        app = object.__new__(JHCISPersonSyncApp)
        app.config = {
            "district_db": {"database": "district"},
            "hostatom_db": {"database": "host"},
        }
        app.import_event_queue = queue.Queue()
        mapping = {"task_code": "SERVICE", "host_staging_table": "store_service"}
        entries = [
            {
                "mapping": mapping,
                "imported_key_columns": ["hospcode", "pid"],
                "imported_keys": [("001", "10")],
                "hospcodes": ["001"],
            },
            {
                "mapping": mapping,
                "imported_key_columns": ["hospcode", "pid"],
                "imported_keys": [("001", "20")],
                "hospcodes": ["001"],
            },
        ]

        uploaded_count = app._upload_43_entries_to_host_db(entries)

        self.assertEqual(uploaded_count, 2)
        run_sync_task.assert_called_once()
        self.assertEqual(
            run_sync_task.call_args.kwargs["source_filter"],
            {
                "columns": ["hospcode", "pid"],
                "keys": [("001", "10"), ("001", "20")],
            },
        )
        self.assertEqual(
            run_sync_task.call_args.kwargs["selected_hospcodes"], ["001"]
        )
        self.assertEqual(
            run_sync_task.call_args.kwargs["config"]["hostatom_db"],
            {"database": "host"},
        )

    @patch(
        "main.run_sync_task",
        side_effect=[{"count": 500}, RuntimeError("Host DB connection lost")],
    )
    def test_host_db_upload_error_preserves_successful_partial_count(
        self, run_sync_task
    ):
        app = object.__new__(JHCISPersonSyncApp)
        app.config = {
            "district_db": {"database": "district"},
            "hostatom_db": {"database": "host"},
        }
        app.import_event_queue = queue.Queue()
        entry = {
            "mapping": {"task_code": "PERSON"},
            "imported_key_columns": ["hospcode", "pid"],
            "imported_keys": [("001", str(index)) for index in range(501)],
            "hospcodes": ["001"],
        }

        with self.assertRaises(RuntimeError) as raised:
            app._upload_43_entries_to_host_db([entry])

        self.assertEqual(raised.exception.uploaded_count, 500)
        self.assertEqual(run_sync_task.call_count, 2)

    @patch("sync_engine.count_jhcis_incremental")
    @patch("sync_engine._count_district_updated", return_value=3)
    @patch("sync_engine._load_active_mappings")
    @patch("sync_engine.get_district_db_config", return_value={})
    def test_preview_counts_district_rows_without_running_empty_jhcis_sql(
        self,
        _district_config,
        load_mappings,
        _district_count,
        count_jhcis,
    ):
        load_mappings.return_value = [self.mapping]

        result = preview_incremental_counts(
            [self.hospital], 7, config=self.config
        )

        count_jhcis.assert_not_called()
        self.assertEqual(result["counts"]["001"], {"jhcis": 0, "district": 3})

    def test_preview_returns_query_errors_for_completion_details(self):
        mapping = {
            **self.mapping,
            "jhcis_extract_sql": "SELECT pid FROM person",
        }
        with patch(
            "sync_engine.get_district_db_config", return_value={}
        ), patch(
            "sync_engine._load_active_mappings", return_value=[mapping]
        ), patch(
            "sync_engine.count_jhcis_incremental",
            side_effect=ValueError("JHCIS timeout"),
        ), patch(
            "sync_engine._count_district_updated", return_value=3
        ):
            result = preview_incremental_counts(
                [self.hospital], 7, config=self.config
            )

        self.assertEqual(result["counts"]["001"]["jhcis"], 0)
        self.assertEqual(result["counts"]["001"]["district"], 3)
        self.assertEqual(
            result["errors"],
            ["001 / SERVICE: เช็ค JHCIS ล้มเหลว - JHCIS timeout"],
        )

    @patch("sync_engine.sync_jhcis_to_district")
    @patch("sync_engine._load_active_mappings")
    @patch("sync_engine.get_district_db_config", return_value={})
    def test_district_sync_skips_unconfigured_jhcis_mapping_without_failure(
        self,
        _district_config,
        load_mappings,
        sync_jhcis,
    ):
        load_mappings.return_value = [self.mapping]

        result = sync_incremental_to_district(
            [self.hospital], 7, config=self.config
        )

        sync_jhcis.assert_not_called()
        self.assertTrue(result["results"]["001"]["ok"])
        self.assertIn("SERVICE: ข้าม JHCIS", result["results"]["001"]["msg"])

    @patch("main.get_sql_mappings")
    @patch("main.get_district_db_config", return_value={})
    def test_full_flow_allows_cloud_stage_when_no_mapping_has_jhcis_sql(
        self,
        _district_config,
        load_mappings,
    ):
        load_mappings.return_value = [self.mapping]
        config = {
            **self.config,
            "sync_options": {"hospital_scope": "selected_only"},
            "hospitals": [{**self.hospital, "selected": True}],
        }
        app = object.__new__(JHCISPersonSyncApp)

        success, summary, details = app._perform_jhcis_to_district(config=config)

        self.assertTrue(success)
        self.assertIn("จะส่งข้อมูลที่มีในฐานอำเภอขึ้น Cloud ต่อ", summary)
        self.assertIn("SERVICE: ข้าม JHCIS", details[0])


if __name__ == "__main__":
    unittest.main()
