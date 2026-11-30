import json
import queue
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from main import JHCISPersonSyncApp
from sync_engine import (
    load_config,
    preview_incremental_counts,
    sync_incremental_to_district,
)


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
