import unittest
from unittest.mock import MagicMock, patch

from mysql.connector import Error

from main import JHCISPersonSyncApp
from f43_standard_registry import F43_ADDITIONAL_MAPPING_CODES, F43_BY_CODE, F43_FILES
from schema_provisioner import (
    create_default_mappings, inspect_mapping_columns, inspect_mapping_column_comparison,
    inspect_all_mapping_readiness, _inspect_readiness_source,
)
from sync_engine import (
    delete_sql_mapping, inspect_jhcis_mapping_sources,
    inspect_jhcis_select_columns, save_sql_mapping, get_mapping_primary_keys,
    save_mapping_primary_keys, mapping_sql_fingerprint,
)


class MappingDatabaseTests(unittest.TestCase):
    def setUp(self):
        self.mapping = {
            "task_code": "PERSON",
            "task_name": "Person",
            "jhcis_extract_sql": "SELECT pid FROM person",
            "local_source_table": "org_person",
            "host_staging_table": "store_person",
            "host_procedure_name": "sp_merge_person",
            "is_active": True,
            "sort_order": 0,
        }
        self.connection = MagicMock()
        self.cursor = self.connection.cursor.return_value
        self.cursor.lastrowid = 12
        self.cursor.fetchone.return_value = (None, None)

    def test_insert_never_overwrites_an_existing_mapping(self):
        with patch("sync_engine.get_district_connection", return_value=self.connection):
            self.assertEqual(save_sql_mapping({}, self.mapping), 12)
        statement = self.cursor.execute.call_args.args[0]
        self.assertNotIn("ON DUPLICATE KEY UPDATE", statement.upper())

    def test_invalid_sql_is_rejected_before_connection(self):
        self.mapping["jhcis_extract_sql"] = "DELETE FROM person"
        with patch("sync_engine.get_district_connection") as connect:
            with self.assertRaises(ValueError):
                save_sql_mapping({}, self.mapping)
        connect.assert_not_called()

    def test_update_without_f43_field_preserves_existing_association(self):
        self.mapping["id"] = 12
        self.cursor.rowcount = 1
        with patch("sync_engine.get_district_connection", return_value=self.connection):
            save_sql_mapping({}, self.mapping)
        statement, values = self.cursor.execute.call_args.args
        self.assertNotIn("f43_filename=", statement)
        self.assertEqual(values[-1], 12)

    def test_update_writes_selected_mapping_sql_to_jhcis_extract_sql(self):
        self.mapping.update(id=12, jhcis_extract_sql="SELECT pid, hcode FROM person")
        self.cursor.rowcount = 1
        with patch("sync_engine.get_district_connection", return_value=self.connection):
            save_sql_mapping({}, self.mapping)
        statement, values = self.cursor.execute.call_args.args
        self.assertIn("jhcis_extract_sql=%s", statement)
        self.assertIn("WHERE id=%s", statement)
        self.assertEqual(values[2], "SELECT pid, hcode FROM person")
        self.assertEqual(values[-1], 12)
        self.connection.commit.assert_called_once()

    def test_explicit_f43_field_can_be_updated(self):
        self.mapping.update(id=12, f43_filename="PERSON.txt")
        self.cursor.rowcount = 1
        with patch("sync_engine.get_district_connection", return_value=self.connection):
            save_sql_mapping({}, self.mapping)
        statement, values = self.cursor.execute.call_args.args
        self.assertIn("f43_filename=%s", statement)
        self.assertIn("PERSON.txt", values)

    def test_empty_jhcis_sql_is_allowed_for_file_import_mappings(self):
        self.mapping["jhcis_extract_sql"] = None
        with patch("sync_engine.get_district_connection", return_value=self.connection):
            save_sql_mapping({}, self.mapping)
        self.assertEqual(self.cursor.execute.call_args.args[1][2], "")

    def test_update_missing_record_does_not_report_success(self):
        self.mapping["id"] = 12
        self.cursor.rowcount = 0
        self.cursor.fetchone.return_value = None
        with patch("sync_engine.get_district_connection", return_value=self.connection):
            with self.assertRaisesRegex(ValueError, "12"):
                save_sql_mapping({}, self.mapping)
        self.connection.commit.assert_not_called()

    def test_update_unchanged_existing_record_succeeds(self):
        self.mapping["id"] = 12
        self.cursor.rowcount = 0
        self.cursor.fetchone.side_effect = [(None, None), (12,)]
        with patch("sync_engine.get_district_connection", return_value=self.connection):
            save_sql_mapping({}, self.mapping)
        self.connection.commit.assert_called_once()

    def test_active_mapping_rejects_sql_changed_from_exclusion_report(self):
        self.mapping.update(id=12, jhcis_extract_sql="SELECT pid FROM person")
        self.cursor.fetchone.return_value = (
            "SELECT pid, d_update FROM person",
            mapping_sql_fingerprint("/* exclusion_report_required */\nSELECT pid FROM person"),
        )
        with patch("sync_engine.get_district_connection", return_value=self.connection):
            with self.assertRaisesRegex(ValueError, "fingerprint"):
                save_sql_mapping({}, self.mapping)
        self.connection.rollback.assert_called_once()
        self.connection.commit.assert_not_called()
        self.assertFalse(any("UPDATE sql_mapping" in call.args[0]
                             for call in self.cursor.execute.call_args_list))

    def test_disabled_mapping_can_be_saved_to_allow_repair(self):
        self.mapping.update(id=12, is_active=False)
        self.cursor.rowcount = 1
        with patch("sync_engine.get_district_connection", return_value=self.connection):
            save_sql_mapping({}, self.mapping)
        self.assertFalse(any("FOR UPDATE" in call.args[0]
                             for call in self.cursor.execute.call_args_list))
        self.connection.commit.assert_called_once()

    def test_active_mapping_with_matching_exclusion_report_saves(self):
        self.mapping["id"] = 12
        self.cursor.rowcount = 1
        self.cursor.fetchone.return_value = (
            "SELECT pid, d_update FROM person",
            mapping_sql_fingerprint(self.mapping["jhcis_extract_sql"]),
        )
        with patch("sync_engine.get_district_connection", return_value=self.connection):
            save_sql_mapping({}, self.mapping)
        self.connection.commit.assert_called_once()

    def test_active_mapping_requires_report_when_marked(self):
        self.mapping.update(id=12, jhcis_extract_sql="/* exclusion_report_required */ SELECT pid FROM person")
        with patch("sync_engine.get_district_connection", return_value=self.connection):
            with self.assertRaisesRegex(ValueError, "รายงาน"):
                save_sql_mapping({}, self.mapping)
        self.connection.commit.assert_not_called()

    def test_active_mapping_on_legacy_schema_without_exclusion_columns_saves(self):
        self.mapping["id"] = 12
        self.cursor.rowcount = 1
        self.cursor.execute.side_effect = [
            None, Error(msg="Unknown column 'jhcis_excluded_sql'", errno=1054), None
        ]
        with patch("sync_engine.get_district_connection", return_value=self.connection), \
             patch("sync_engine.log_info") as log:
            save_sql_mapping({}, self.mapping)
        log.assert_called_once()
        self.connection.commit.assert_called_once()

    def test_active_mapping_sets_lock_timeout_before_row_lock(self):
        self.mapping["id"] = 12
        self.cursor.rowcount = 1
        self.cursor.fetchone.return_value = (
            "SELECT pid, d_update FROM person",
            mapping_sql_fingerprint(self.mapping["jhcis_extract_sql"]),
        )
        with patch("sync_engine.get_district_connection", return_value=self.connection):
            save_sql_mapping({}, self.mapping)
        executed = [call.args[0] for call in self.cursor.execute.call_args_list]
        timeout_index = next(
            i for i, stmt in enumerate(executed)
            if "innodb_lock_wait_timeout" in stmt
        )
        lock_index = next(
            i for i, stmt in enumerate(executed) if "FOR UPDATE" in stmt
        )
        self.assertLess(timeout_index, lock_index)

    def test_delete_missing_record_does_not_report_success(self):
        self.cursor.rowcount = 0
        with patch("sync_engine.get_district_connection", return_value=self.connection):
            with self.assertRaisesRegex(ValueError, "12"):
                delete_sql_mapping({}, 12)
        self.connection.commit.assert_not_called()

    def test_primary_keys_are_saved_with_sql_fingerprint(self):
        self.cursor.fetchone.return_value = ("SELECT pid, seq FROM person",)
        with patch("sync_engine.get_district_connection", return_value=self.connection):
            saved = save_mapping_primary_keys(
                {}, 12, "SELECT pid, seq FROM person", ["pid", "seq"]
            )
        self.assertEqual(saved["columns"], ["pid", "seq"])
        self.assertEqual(saved["sql_sha256"], mapping_sql_fingerprint("SELECT pid, seq FROM person"))
        statement, values = self.cursor.execute.call_args.args
        self.assertIn("sql_mapping_primary_keys", statement)
        self.assertEqual(values[0], 12)
        self.assertEqual(values[2], '["pid", "seq"]')
        self.connection.commit.assert_called_once()

    def test_primary_key_save_rejects_concurrently_changed_sql(self):
        self.cursor.fetchone.return_value = ("SELECT different FROM person",)
        with patch("sync_engine.get_district_connection", return_value=self.connection):
            with self.assertRaisesRegex(ValueError, "SQL"):
                save_mapping_primary_keys({}, 12, "SELECT pid FROM person", ["pid"])
        self.connection.rollback.assert_called_once()
        self.connection.commit.assert_not_called()
        self.assertEqual(self.cursor.execute.call_count, 1)

    def test_primary_key_load_restores_empty_selection_and_rejects_invalid_data(self):
        fingerprint = mapping_sql_fingerprint("SELECT pid FROM person")
        self.cursor.fetchone.return_value = (fingerprint, "[]")
        with patch("sync_engine.get_district_connection", return_value=self.connection):
            self.assertEqual(
                get_mapping_primary_keys({}, 12),
                {"sql_sha256": fingerprint, "columns": []},
            )
            self.cursor.fetchone.return_value = (fingerprint, '["PID", "pid"]')
            with self.assertRaisesRegex(ValueError, "ซ้ำ"):
                get_mapping_primary_keys({}, 12)

    def test_primary_key_save_rejects_invalid_names_before_connecting(self):
        with patch("sync_engine.get_district_connection") as connect:
            with self.assertRaises(ValueError):
                save_mapping_primary_keys({}, 12, "SELECT pid FROM person", ["pid", "PID"])
        connect.assert_not_called()

    def test_metadata_query_does_not_fetch_source_rows(self):
        self.cursor.description = [("pid", 3, None, None)]
        with patch("sync_engine.get_jhcis_connection", return_value=self.connection):
            columns = inspect_jhcis_select_columns(
                {"code": "001"}, {}, "SELECT pid FROM person; -- comment"
            )
        self.assertEqual(columns[0]["name"], "pid")
        query = self.cursor.execute.call_args_list[1].args[0]
        self.assertIn("SELECT pid FROM person", query)
        self.assertNotIn("; -- comment", query)
        self.assertIn("LIMIT 0", query)
        self.cursor.fetchall.assert_called_once()

    def test_metadata_query_preserves_semicolons_in_literals_and_line_comments(self):
        self.cursor.description = [("value", 3, None, None)]
        query = "SELECT ';' AS value -- comment"
        with patch("sync_engine.get_jhcis_connection", return_value=self.connection):
            inspect_jhcis_select_columns({"code": "001"}, {}, query)
        wrapped = self.cursor.execute.call_args_list[1].args[0]
        self.assertIn(query + "\n)", wrapped)
        self.assertIn("LIMIT 0", wrapped)

    def test_multi_hospital_metadata_keeps_results_and_errors_separate(self):
        hospitals = [{"code": "001"}, {"code": "002"}, {"code": "003"}]

        def inspect(hospital, _defaults, _query):
            if hospital["code"] == "002":
                raise OSError("VPN unavailable")
            return [{
                "name": "pid" if hospital["code"] == "001" else "other",
                "mysql_type": "LONG", "column_size": 11,
            }]

        with patch("sync_engine.inspect_jhcis_select_columns", side_effect=inspect):
            results = inspect_jhcis_mapping_sources(hospitals, {}, "SELECT pid FROM person")
        self.assertEqual([r["hospital"]["code"] for r in results], ["001", "002", "003"])
        self.assertEqual(results[0]["columns"][0]["name"], "pid")
        self.assertIn("VPN unavailable", results[1]["error"])
        self.assertEqual(results[2]["columns"][0]["name"], "other")

    def test_multi_hospital_inspection_rejects_invalid_sql_before_connections(self):
        with patch("sync_engine.inspect_jhcis_select_columns") as inspect:
            with self.assertRaises(ValueError):
                inspect_jhcis_mapping_sources([{"code": "001"}], {}, "DELETE FROM person")
        inspect.assert_not_called()

    def test_schema_comparison_reports_missing_and_unmapped_without_writes(self):
        district = MagicMock()
        host = MagicMock()
        mapping = {
            "district_table": "org_person",
            "host_staging_table": "store_person",
        }
        schemas = {
            "org_person": [("pid",), ("hid",), ("district_synced_at",)],
            "store_person": [("pid",), ("batch_id",)],
            "real_person": [("pid",), ("legacy",), ("last_synced_at",)],
        }
        with patch("schema_provisioner._configuration", return_value=({}, {})), \
             patch("schema_provisioner.get_district_connection", return_value=district), \
             patch("schema_provisioner.get_hostatom_connection", return_value=host), \
             patch("schema_provisioner._table_exists", return_value=True), \
             patch("schema_provisioner._describe", side_effect=lambda _c, t: schemas[t]):
            result = inspect_mapping_columns(
                mapping, [{"name": "PID"}, {"name": "new_field"}],
                config={"district_db": {}, "hostatom_db": {}},
            )
        self.assertEqual(result[0]["missing"], ["new_field"])
        self.assertEqual(result[0]["not_in_sql"], ["hid"])
        self.assertEqual(result[1]["not_in_sql"], [])
        self.assertEqual(result[2]["not_in_sql"], ["legacy"])
        district.close.assert_called_once()
        host.close.assert_called_once()

    def test_schema_comparison_rejects_ambiguous_staging_table(self):
        with patch("schema_provisioner.get_district_connection") as connect:
            with self.assertRaisesRegex(ValueError, "store_"):
                inspect_mapping_columns(
                    {"district_table": "org_person", "host_staging_table": "custom"},
                    [{"name": "pid"}], config={},
                )
        connect.assert_not_called()

    def test_comparison_includes_all_names_and_reserved_columns(self):
        district, host = MagicMock(), MagicMock()
        schemas = {
            "org_person": [("pid",), ("district_synced_at",), ("district_only",)],
            "custom_stage": [("PID",), ("batch_id",), ("host_only",)],
        }
        with patch("schema_provisioner.get_district_db_config", return_value={}), \
             patch("schema_provisioner.get_district_connection", return_value=district), \
             patch("schema_provisioner.get_hostatom_connection", return_value=host), \
             patch("schema_provisioner._table_exists", return_value=True), \
             patch("schema_provisioner._describe", side_effect=lambda _c, t: schemas[t]):
            result = inspect_mapping_column_comparison(
                {"district_table": "org_person", "host_staging_table": "custom_stage"},
                [{"name": "Pid"}, {"name": "sql_only"}], {},
            )
        self.assertEqual(
            result["rows"],
            [
                {"values": ["Pid", "pid", "PID"], "status": "ครบ"},
                {"values": ["sql_only", None, None], "status": "ไม่ครบ"},
                {"values": [None, "district_synced_at", None], "status": "คอลัมน์ระบบ"},
                {"values": [None, "district_only", None], "status": "ไม่ครบ"},
                {"values": [None, None, "batch_id"], "status": "คอลัมน์ระบบ"},
                {"values": [None, None, "host_only"], "status": "ไม่ครบ"},
            ],
        )
        district.close.assert_called_once()
        host.close.assert_called_once()

    def test_comparison_keeps_available_results_when_host_fails(self):
        district = MagicMock()
        with patch("schema_provisioner.get_district_db_config", return_value={}), \
             patch("schema_provisioner.get_district_connection", return_value=district), \
             patch("schema_provisioner.get_hostatom_connection", side_effect=RuntimeError("offline")), \
             patch("schema_provisioner._table_exists", return_value=True), \
             patch("schema_provisioner._describe", return_value=[("pid",)]):
            result = inspect_mapping_column_comparison(
                {"district_table": "org_person", "host_staging_table": "store_person"},
                None, {},
            )
        self.assertFalse(result["source_available"])
        self.assertEqual(result["targets"][1]["error"], "offline")
        self.assertEqual(result["rows"], [{"values": [None, "pid", None], "status": "ตรวจไม่ครบ"}])

    def test_comparison_queries_only_mapped_table_metadata(self):
        district, host = MagicMock(), MagicMock()
        for connection, columns in (
            (district, [("pid",), ("district_only",)]),
            (host, [("PID",), ("host_only",)]),
        ):
            cursor = connection.cursor.return_value
            cursor.fetchone.return_value = (1,)
            cursor.fetchall.return_value = columns
        with patch("schema_provisioner.get_district_db_config", return_value={}), \
             patch("schema_provisioner.get_district_connection", return_value=district), \
             patch("schema_provisioner.get_hostatom_connection", return_value=host):
            result = inspect_mapping_column_comparison(
                {"district_table": "org_person", "host_staging_table": "store_person"},
                [{"name": "pid"}], {},
            )
        self.assertEqual([row["status"] for row in result["rows"]], ["ครบ", "ไม่ครบ", "ไม่ครบ"])
        for connection, table in ((district, "org_person"), (host, "store_person")):
            cursor = connection.cursor.return_value
            calls = cursor.execute.call_args_list
            self.assertEqual(len(calls), 2)
            self.assertIn("information_schema.tables", calls[0].args[0])
            self.assertEqual(calls[0].args[1], (table,))
            self.assertEqual(calls[1].args[0], f"DESCRIBE `{table}`")
            cursor.close.assert_called_once()
            connection.close.assert_called_once()

    def test_comparison_reports_missing_table_without_losing_other_target(self):
        district, host = MagicMock(), MagicMock()
        district.cursor.return_value.fetchone.return_value = (0,)
        host.cursor.return_value.fetchone.return_value = (1,)
        host.cursor.return_value.fetchall.return_value = [("pid",)]
        with patch("schema_provisioner.get_district_db_config", return_value={}), \
             patch("schema_provisioner.get_district_connection", return_value=district), \
             patch("schema_provisioner.get_hostatom_connection", return_value=host):
            result = inspect_mapping_column_comparison(
                {"district_table": "missing", "host_staging_table": "store_person"},
                [{"name": "pid"}], {},
            )
        self.assertIn("ไม่พบตาราง", result["targets"][0]["error"])
        self.assertEqual(result["rows"], [{"values": ["pid", None, "pid"], "status": "ตรวจไม่ครบ"}])
        district.cursor.return_value.close.assert_called_once()
        district.close.assert_called_once()

    def test_comparison_rejects_duplicate_sql_aliases_without_connections(self):
        with patch("schema_provisioner.get_district_connection") as connect:
            with self.assertRaisesRegex(ValueError, "ซ้ำ"):
                inspect_mapping_column_comparison({}, [{"name": "pid"}, {"name": "PID"}], {})
        connect.assert_not_called()


class MappingReadinessTests(unittest.TestCase):
    def setUp(self):
        self.mapping = {
            "id": 1, "task_code": "TEST", "is_active": 1,
            "jhcis_extract_sql": "SELECT pid, d_update FROM person",
            "local_source_table": "org_test", "host_staging_table": "store_test",
            "host_procedure_name": "sp_merge_test",
        }
        self.definition = {
            "columns": [{"source_name": "PID"}, {"source_name": "D_UPDATE"}],
            "primary_keys": ["pid"],
        }
        self.config = {"hospitals": [{"code": "001"}, {"code": "002"}]}
        self.columns = [("pid", "varchar(100)"), ("d_update", "datetime")]
        self.source = {
            "columns": [("pid", "VAR_STRING"), ("d_update", "DATETIME")],
            "incremental_error": None, "excluded_error": None, "error": None,
        }

    def inspect(self, source=None, procedure=True):
        with patch("schema_provisioner.get_district_db_config", return_value={}), \
             patch("schema_provisioner.get_district_connection", return_value=MagicMock()), \
             patch("schema_provisioner.get_hostatom_connection", return_value=MagicMock()), \
             patch("schema_provisioner._table_exists", return_value=True), \
             patch("schema_provisioner._describe", return_value=self.columns), \
             patch("schema_provisioner._primary_keys", return_value=["pid"]), \
             patch("schema_provisioner._procedure_exists", return_value=procedure), \
             patch("schema_provisioner.F43_BY_CODE", {"TEST": self.definition}), \
             patch("schema_provisioner._inspect_readiness_source", side_effect=source or (
                 lambda *_args: dict(self.source)
             )):
            return inspect_all_mapping_readiness([self.mapping], self.config)[1]

    def test_complete_metadata_is_not_a_data_validation(self):
        result = self.inspect()
        self.assertEqual(result["state"], "structure_ok")
        self.assertEqual(result["issues"], [])
        self.assertEqual(result["unknown"], [])

    def test_unreachable_hospital_is_unknown_not_ready(self):
        def source(hospital, *_args):
            if hospital["code"] == "002":
                return {"columns": None, "incremental_error": None,
                        "excluded_error": None, "error": "offline"}
            return dict(self.source)
        result = self.inspect(source)
        self.assertEqual(result["state"], "unknown")
        self.assertTrue(any("002" in error and "offline" in error
                            for error in result["unknown"]))

    def test_missing_source_columns_and_procedure_are_incomplete(self):
        def source(*_args):
            return {**self.source, "columns": [("pid", "VAR_STRING")],
                    "incremental_error": "ไม่มี D_UPDATE"}
        result = self.inspect(source, procedure=False)
        self.assertEqual(result["state"], "incomplete")
        self.assertTrue(any("procedure" in issue for issue in result["issues"]))
        self.assertTrue(any("d_update" in issue.lower() for issue in result["issues"]))

    def test_stale_exclusion_report_cannot_be_ready(self):
        self.mapping["jhcis_excluded_sql"] = "SELECT pid FROM person"
        self.mapping["jhcis_excluded_source_sha256"] = "stale"
        result = self.inspect()
        self.assertEqual(result["state"], "incomplete")
        self.assertTrue(any("ไม่ตรง" in issue for issue in result["issues"]))

    def test_string_update_timestamp_and_invalid_exclusion_are_reported(self):
        def source(*_args):
            return {**self.source, "columns": [("pid", "VAR_STRING"),
                                                ("d_update", "VAR_STRING")],
                    "excluded_error": "invalid exclusion SQL"}
        result = self.inspect(source)
        self.assertEqual(result["state"], "incomplete")
        self.assertTrue(any("DATETIME/TIMESTAMP" in issue for issue in result["issues"]))
        self.assertTrue(any("invalid exclusion SQL" in issue for issue in result["issues"]))

    def test_source_metadata_uses_read_only_and_incremental_parameters(self):
        connection = MagicMock()
        cursor = connection.cursor.return_value
        cursor.description = [("pid", 253), ("d_update", 12)]
        with patch("schema_provisioner.get_jhcis_connection", return_value=connection):
            result = _inspect_readiness_source({"code": "001"}, {}, "SELECT pid, d_update FROM person")
        self.assertIsNone(result["error"])
        self.assertIsNone(result["incremental_error"])
        self.assertEqual(cursor.execute.call_args_list[0].args[0], "START TRANSACTION READ ONLY")
        self.assertEqual(cursor.execute.call_args_list[2].args[1], ("2000-01-01 00:00:00",))
        self.assertTrue(all("LIMIT 0" in call.args[0]
                            for call in cursor.execute.call_args_list[1:]))
        connection.rollback.assert_called_once()
        connection.close.assert_called_once()

    def test_connection_failure_and_cleanup_error_are_reported_for_the_site(self):
        connection = MagicMock()
        cursor = connection.cursor.return_value
        cursor.description = [("pid", 253), ("d_update", 12)]
        cursor.execute.side_effect = [None, None, Error("connection lost")]
        connection.rollback.side_effect = Error("rollback failed")
        with patch("schema_provisioner.get_jhcis_connection", return_value=connection):
            result = _inspect_readiness_source({"code": "001"}, {}, "SELECT pid, d_update FROM person")
        self.assertIn("connection lost", result["error"])
        self.assertIn("rollback failed", result["error"])
        connection.close.assert_called_once()

    def test_result_is_discarded_if_mapping_changes_during_check(self):
        app = object.__new__(JHCISPersonSyncApp)
        app.mapping_readiness_busy = True
        app.btn_check_mapping_readiness = MagicMock()
        app.mapping_readiness_status_var = MagicMock()
        app.sql_mapping_rows = [{**self.mapping, "jhcis_extract_sql": "SELECT changed"}]
        app.config = self.config
        app.mapping_readiness_results = {}
        signature = {1: app._mapping_readiness_signature(self.mapping)}
        app._finish_all_mapping_readiness(
            signature, self.config, {1: {"state": "structure_ok", "issues": [], "unknown": []}}, None
        )
        self.assertFalse(app.mapping_readiness_results)
        self.assertIn("เปลี่ยนระหว่างตรวจ", app.mapping_readiness_status_var.set.call_args.args[0])

    def test_completed_check_updates_row_and_explains_data_is_unchecked(self):
        app = object.__new__(JHCISPersonSyncApp)
        app.mapping_readiness_busy = True
        app.btn_check_mapping_readiness = MagicMock()
        app.mapping_readiness_status_var = MagicMock()
        app.sql_mapping_tree = MagicMock()
        app.sql_mapping_tree.exists.return_value = True
        app.sql_mapping_rows = [self.mapping]
        app.config = self.config
        signature = {1: app._mapping_readiness_signature(self.mapping)}
        app._finish_all_mapping_readiness(
            signature, self.config, {1: {"state": "structure_ok", "issues": [], "unknown": []}}, None
        )
        app.sql_mapping_tree.set.assert_called_once_with("1", "readiness", "โครงสร้างครบ*")
        self.assertIn("ยังไม่ตรวจข้อมูลจริง", app.mapping_readiness_status_var.set.call_args.args[0])


class DefaultMappingTests(unittest.TestCase):
    def setUp(self):
        self.connection = MagicMock()
        self.cursor = self.connection.cursor.return_value
        self.cursor.fetchone.return_value = ("InnoDB",)

    def test_creates_only_missing_mappings_disabled_and_is_repeatable(self):
        existing = {"PERSON": "custom SQL", "HOME": "custom HOME"}
        inserted = {}

        def execute(statement, values):
            if statement.lstrip().startswith("INSERT"):
                code = values[-1]
                self.cursor.rowcount = int(code not in existing)
                if self.cursor.rowcount:
                    inserted[code] = values
                    existing[code] = values

        self.cursor.execute.side_effect = execute
        with patch("schema_provisioner.get_district_connection", return_value=self.connection):
            result = create_default_mappings({})
            repeated = create_default_mappings({})

        self.assertIn(
            "UPPER(TRIM(task_code))", self.cursor.execute.call_args_list[1].args[0]
        )
        self.assertEqual(len(result["inserted"]), 50)
        self.assertEqual(result["existing"], ["PERSON", "HOME"])
        self.assertEqual(len(repeated["existing"]), 52)
        self.assertEqual(repeated["inserted"], [])
        self.assertEqual(existing["PERSON"], "custom SQL")
        self.assertEqual(existing["HOME"], "custom HOME")
        self.assertEqual(set(existing), {
            entry["code"] for entry in F43_FILES
        } | set(F43_ADDITIONAL_MAPPING_CODES))
        for code, values in inserted.items():
            expected_sql = F43_BY_CODE.get(code, {}).get("jhcis_default_sql") or ""
            self.assertEqual(values[2], expected_sql)
            self.assertEqual(values[7], 0)
            self.assertEqual(values[6], code + ".txt")
        self.assertEqual(inserted["POLICY"][8], 520)
        self.assertEqual(self.connection.commit.call_count, 2)

    def test_service_default_sql_matches_v24_fields_and_required_rules(self):
        service = F43_BY_CODE["SERVICE"]
        query = service["jhcis_default_sql"]
        self.assertTrue(query)
        for field in service["columns"]:
            self.assertRegex(query, rf"\bAS\s+{field['source_name']}\b")
        self.assertIn("DATE_SUB(CURDATE(), INTERVAL 5 YEAR)", query)
        self.assertIn("NULLIF(visit.dateupdate, '0000-00-00 00:00:00')", query)
        self.assertIn("SUM(COALESCE(d.unit, 0) * COALESCE(d.realprice, 0))", query)
        self.assertIn("visit.pressure REGEXP", query)

    def test_address_default_is_created_disabled_with_cid_and_date_fallback(self):
        self.cursor.rowcount = 1
        with patch("schema_provisioner.get_district_connection", return_value=self.connection):
            create_default_mappings({})

        inserts = [
            call.args[1] for call in self.cursor.execute.call_args_list
            if len(call.args) > 1 and call.args[1][-1] == "ADDRESS"
        ]
        self.assertEqual(len(inserts), 1)
        query = inserts[0][2]
        for field in F43_BY_CODE["ADDRESS"]["columns"]:
            self.assertRegex(query, rf"\bAS\s+{field['source_name']}\b")
        self.assertIn("p.idcard AS CID", query)
        self.assertIn("COALESCE(p.dateupdate, h.dateupdate)", query)
        self.assertEqual(inserts[0][7], 0)

    def test_new_person_has_legacy_sql_but_is_disabled(self):
        self.cursor.rowcount = 1
        with patch("schema_provisioner.get_district_connection", return_value=self.connection):
            result = create_default_mappings({})
        person = self.cursor.execute.call_args_list[1].args[1]
        self.assertEqual(len(result["inserted"]), 52)
        self.assertEqual(person[2], F43_FILES[0]["jhcis_default_sql"])
        self.assertEqual(person[7], 0)

    def test_insert_failure_rolls_back_without_commit(self):
        self.cursor.execute.side_effect = [None, None, RuntimeError("insert failed")]
        with patch("schema_provisioner.get_district_connection", return_value=self.connection):
            with self.assertRaisesRegex(RuntimeError, "insert failed"):
                create_default_mappings({})
        self.connection.rollback.assert_called_once()
        self.connection.commit.assert_not_called()
        self.cursor.close.assert_called_once()
        self.connection.close.assert_called_once()

    def test_nontransactional_table_is_rejected(self):
        self.cursor.fetchone.return_value = ("MyISAM",)
        with patch("schema_provisioner.get_district_connection", return_value=self.connection):
            with self.assertRaisesRegex(ValueError, "InnoDB"):
                create_default_mappings({})
        self.cursor.execute.assert_called_once()
        self.connection.rollback.assert_called_once()
        self.connection.commit.assert_not_called()


class MappingFormTests(unittest.TestCase):
    def test_full_refresh_interrupted_by_write_is_queued(self):
        app = object.__new__(JHCISPersonSyncApp)
        app.sql_mapping_loading = True
        app.sql_mapping_full_refresh_active = True
        app.sql_mapping_refresh_pending = False
        app.sql_mapping_full_refresh_pending = False
        app.sql_mapping_request_id = 1
        app.mapping_test_request_id = 0
        app.mapping_form_id = None
        app.mapping_pk_loading = False
        app.mapping_column_widgets = []
        app.sql_mapping_entries = {}
        for name in (
            "sql_mapping_active_switch", "mapping_sql_text",
            "btn_save_sql_mapping", "btn_add_sql_mapping", "btn_create_default_mappings",
            "btn_refresh_sql_mappings", "btn_extract_mapping_columns", "btn_test_mapping_sql",
            "btn_inspect_mapping_schema", "btn_inspect_mapping_sources",
            "btn_generate_mapping_ddl", "btn_delete_sql_mapping",
            "_cancel_mapping_column_load", "_refresh_mapping_pk_status", "root",
        ):
            setattr(app, name, MagicMock())

        app._set_mapping_write_in_progress(True)
        self.assertTrue(app.sql_mapping_full_refresh_pending)
        app._set_mapping_write_in_progress(False)
        app.root.after_idle.assert_called_once_with(app._refresh_sql_mappings, True)

    def test_refresh_discards_results_from_old_district_config(self):
        app = object.__new__(JHCISPersonSyncApp)
        app.sql_mapping_request_id = 4
        app.sql_mapping_loading = True
        app.sql_mapping_refresh_pending = False
        app.config = {"district_db": {"host": "new"}}
        app.btn_refresh_sql_mappings = MagicMock()
        app.sql_mapping_status_var = MagicMock()
        app._render_sql_mappings = MagicMock()
        app._finish_sql_mapping_refresh(
            4, [{"id": 1}], None, full_refresh=True,
            district_config={"host": "old"},
        )
        app._render_sql_mappings.assert_not_called()
        self.assertIn("เปลี่ยนระหว่างโหลด", app.sql_mapping_status_var.set.call_args.args[0])

    def _mapping_form_app(self):
        app = object.__new__(JHCISPersonSyncApp)
        app.mapping_column_request_id = 0
        app.mapping_column_loading = False
        app.mapping_column_worker_active = False
        app.mapping_column_pending = None
        app.mapping_comparison_request_id = 0
        app.mapping_comparison_tree = MagicMock()
        app.mapping_comparison_tree.get_children.return_value = ()
        app.mapping_comparison_status_var = MagicMock()
        app.mapping_test_request_id = 0
        app.mapping_save_in_progress = False
        app.mapping_form_id = None
        app.mapping_pk_request_id = 0
        app.mapping_pk_saved = None
        app.mapping_pk_loading = False
        app.mapping_pk_saving = False
        app.mapping_pk_error = None
        app.mapping_pk_dirty = False
        app.mapping_pk_status_var = MagicMock()
        app.btn_save_mapping_pk = MagicMock()
        app.btn_reload_mapping_pk = MagicMock()
        app.mapping_column_widgets = []
        app._load_mapping_primary_keys = MagicMock()
        values = {}
        app.sql_mapping_entries = {
            key: MagicMock() for key in (
                "task_code", "task_name", "local_source_table",
                "host_staging_table", "host_procedure_name", "sort_order",
            )
        }
        for key, entry in app.sql_mapping_entries.items():
            entry.get.side_effect = lambda selected=key: str(values.get(selected, ""))
        app._set_mapping_entry = lambda key, value: values.__setitem__(key, value)
        app.sql_mapping_active_var = MagicMock()
        app.sql_mapping_active_switch = MagicMock()
        app.btn_save_sql_mapping = MagicMock()
        app.btn_edit_sql_mapping = MagicMock()
        app.mapping_sql_text = MagicMock()
        text = {"value": ""}
        app.mapping_sql_text.delete.side_effect = lambda *_args: text.update(value="")
        app.mapping_sql_text.insert.side_effect = lambda _pos, value: text.update(value=value)
        app.mapping_sql_text.get.side_effect = lambda *_args: text["value"]
        app.mapping_form_status_var = MagicMock()
        app.mapping_sql_context_var = MagicMock()
        app.mapping_column_status_var = MagicMock()
        app.mapping_standard_status_var = MagicMock()
        app.mapping_standard_tree = MagicMock()
        app.mapping_standard_tree.get_children.return_value = ()
        app.mapping_column_tabs = MagicMock()
        app.mapping_ddl_status_var = MagicMock()
        app.btn_test_mapping_sql = MagicMock()
        app.btn_delete_sql_mapping = MagicMock()
        app.btn_extract_mapping_columns = MagicMock()
        app._render_mapping_columns = MagicMock()
        app._set_mapping_output_scripts = MagicMock()
        app.root = MagicMock()
        return app

    def test_loaded_mapping_is_locked_until_edit_button(self):
        app = self._mapping_form_app()
        app._load_sql_mapping_form({"id": 10, "task_code": "HOME", "jhcis_extract_sql": "SELECT 1"})
        app.mapping_sql_text.configure.assert_called_with(state="normal")
        app.btn_save_sql_mapping.configure.assert_called_with(state="disabled")
        app.btn_edit_sql_mapping.configure.assert_called_with(state="normal")
        app._unlock_mapping_for_edit()
        app.mapping_sql_text.configure.assert_called_with(state="normal")
        app.btn_save_sql_mapping.configure.assert_called_with(state="normal")
        app.btn_edit_sql_mapping.configure.assert_called_with(state="disabled")

    def test_locked_form_stops_state_blink(self):
        app = self._mapping_form_app()
        app._stop_mapping_state_blink = MagicMock()
        app._apply_mapping_edit_lock(False)
        app._stop_mapping_state_blink.assert_called_once_with()
        app._stop_mapping_state_blink.reset_mock()
        app._apply_mapping_edit_lock(True)
        app._stop_mapping_state_blink.assert_not_called()

    def test_selection_displays_saved_sql_and_schedules_its_metadata(self):
        app = self._mapping_form_app()
        mapping = {"id": 10, "task_code": "HOME", "jhcis_extract_sql": "SELECT hid FROM home"}
        app._load_sql_mapping_form(mapping)
        self.assertEqual(app.mapping_sql_text.get(), mapping["jhcis_extract_sql"])
        app.mapping_column_tabs.set.assert_called_once_with("ผล SQL จาก JHCIS")
        self.assertEqual(app.mapping_standard_tree.insert.call_count, len(F43_FILES[5]["columns"]))
        callback = app.root.after.call_args.args
        self.assertEqual(callback[0], 250)
        app._extract_mapping_columns = MagicMock()
        callback[1](*callback[2:])
        app._extract_mapping_columns.assert_called_once()

    def test_switch_to_empty_mapping_clears_previous_sql_and_cancels_stale_request(self):
        app = self._mapping_form_app()
        app._load_sql_mapping_form({"id": 1, "task_code": "PERSON", "jhcis_extract_sql": "SELECT pid FROM person"})
        old_callback = app.root.after.call_args.args
        app._load_sql_mapping_form({"id": 2, "task_code": "POLICY", "jhcis_extract_sql": ""})
        app._extract_mapping_columns = MagicMock()
        old_callback[1](*old_callback[2:])
        self.assertEqual(app.mapping_sql_text.get(), "")
        self.assertEqual(app.mapping_column_defs, [])
        app._extract_mapping_columns.assert_not_called()
        app.mapping_column_tabs.set.assert_called_with("อ้างอิงมาตรฐาน v2.4")
        self.assertIn("ยังไม่มีรายละเอียด schema", app.mapping_standard_status_var.set.call_args.args[0])

    def test_standard_reference_does_not_populate_sql_columns(self):
        app = self._mapping_form_app()
        app.mapping_column_defs = []
        app._render_mapping_standard_reference("service")
        self.assertEqual(app.mapping_column_defs, [])
        self.assertIn("ไม่ใช่ผล SQL", app.mapping_standard_status_var.set.call_args.args[0])
        first = app.mapping_standard_tree.insert.call_args_list[0].kwargs["values"]
        self.assertEqual(first[:3], ("HOSPCODE", "C", "Y"))

    def test_only_latest_automatic_request_runs_after_previous_worker(self):
        app = self._mapping_form_app()
        app._load_sql_mapping_form({"id": 2, "task_code": "HOME", "jhcis_extract_sql": "SELECT hid FROM home"})
        callback = app.root.after.call_args.args
        app.mapping_column_worker_active = True
        app._start_automatic_mapping_columns(*callback[2:])
        self.assertEqual(app.mapping_column_pending, callback[2:])
        app._extract_mapping_columns = MagicMock()
        app._finish_mapping_column_extraction(0, "old", None, None, {})
        pending_callback = app.root.after_idle.call_args.args
        pending_callback[0](*pending_callback[1:])
        app._extract_mapping_columns.assert_called_once()

    def test_editing_sql_invalidates_inflight_metadata(self):
        app = self._mapping_form_app()
        app.mapping_form_loading = False
        app.mapping_form_dirty = False
        app.mapping_column_loading = True
        app.mapping_column_worker_active = True
        app.mapping_column_defs = [{"name": "old"}]
        app.mapping_sql_text.edit_modified.return_value = True
        app.generated_mapping_scripts = None
        app._on_mapping_sql_changed()
        self.assertEqual(app.mapping_column_request_id, 1)
        self.assertFalse(app.mapping_column_loading)
        self.assertTrue(app.mapping_column_worker_active)
        self.assertTrue(app.mapping_form_dirty)
        self.assertEqual(app.mapping_column_defs, [])
        self.assertIn("บันทึก", app.mapping_sql_context_var.set.call_args.args[0])

    def test_metadata_completion_shows_sql_columns_and_source(self):
        app = self._mapping_form_app()
        app._load_sql_mapping_form({
            "id": 2, "task_code": "HOME", "jhcis_extract_sql": "SELECT hid FROM home"
        })
        app.mapping_column_request_id += 1
        app.mapping_column_worker_active = True
        app.mapping_column_loading = True
        app.generated_mapping_scripts = None
        app._finish_mapping_column_extraction(
            app.mapping_column_request_id, "SELECT hid FROM home",
            [{"name": "hid", "mysql_type": "VAR_STRING", "column_size": 30}],
            None, {"code": "001", "name": "Hospital A"},
        )
        self.assertEqual([col["name"] for col in app.mapping_column_defs], ["hid"])
        self.assertIn("Hospital A", app.mapping_column_status_var.set.call_args.args[0])
        self.assertIn("PK เป็นข้อเสนอแนะ", app.mapping_column_status_var.set.call_args.args[0])
        app._render_mapping_columns.assert_called_with(app.mapping_column_defs)

    def test_metadata_failure_does_not_replace_standard_reference(self):
        app = self._mapping_form_app()
        app._load_sql_mapping_form({
            "id": 2, "task_code": "HOME", "jhcis_extract_sql": "SELECT hid FROM home"
        })
        app.mapping_column_request_id += 1
        app.mapping_column_worker_active = True
        app.mapping_column_loading = True
        with patch("main.log_error"):
            app._finish_mapping_column_extraction(
                app.mapping_column_request_id, "SELECT hid FROM home",
                None, RuntimeError("VPN unavailable"), {"code": "001"},
            )
        self.assertEqual(app.mapping_column_defs, [])
        self.assertIn("VPN unavailable", app.mapping_column_status_var.set.call_args.args[0])
        self.assertEqual(app.mapping_standard_tree.insert.call_count, len(F43_FILES[5]["columns"]))

    def test_multi_hospital_results_show_metadata_differences_and_failures(self):
        app = object.__new__(JHCISPersonSyncApp)
        hospitals = [{"code": "001"}, {"code": "002"}, {"code": "003"}]
        app.config = {"hospitals": hospitals, "jhcis_default": {}}
        app.mapping_sql_text = MagicMock()
        app.mapping_sql_text.get.return_value = "SELECT pid FROM person"
        app.btn_inspect_mapping_sources = MagicMock()
        app.mapping_column_status_var = MagicMock()
        app.root = MagicMock()
        results = [
            {"hospital": hospitals[0], "error": None, "columns": [
                {"name": "pid", "mysql_type": "LONG", "column_size": 11},
            ]},
            {"hospital": hospitals[1], "error": None, "columns": [
                {"name": "other", "mysql_type": "LONG", "column_size": 11},
            ]},
            {"hospital": hospitals[2], "error": "connection failed", "columns": None},
        ]
        with patch("main.messagebox.showinfo") as show:
            app._finish_mapping_source_inspection(
                "SELECT pid FROM person", hospitals, {}, results, None
            )
        message = show.call_args.args[1]
        self.assertIn("ขาด pid", message)
        self.assertIn("เพิ่ม other", message)
        self.assertIn("003: ตรวจไม่สำเร็จ", message)
        app.mapping_column_status_var.set.assert_called_with(
            "ตรวจ metadata สำเร็จ 2/3 สถานบริการ"
        )

    def test_setup_distinguishes_legacy_person_from_standard_schema(self):
        app = object.__new__(JHCISPersonSyncApp)
        app.f43_setup_frame = MagicMock()
        app.f43_setup_tree = MagicMock()
        app.f43_setup_selection = set()
        app.f43_setup_status = {
            "PERSON": {
                "district_exists": True,
                "district_ready": True,
                "district_standard_ready": False,
                "host_ready": True,
                "host_standard_ready": False,
            },
        }

        app._render_43_setup_rows()

        person = next(call for call in app.f43_setup_tree.item.call_args_list
                      if call.args[0] == "PERSON")
        self.assertIn("มาตรฐานไม่ครบ", person.kwargs["values"][-1])

    def test_mapping_list_does_not_claim_unverified_sql_is_ready(self):
        app = object.__new__(JHCISPersonSyncApp)
        app.sql_mapping_tree = MagicMock()
        app.sql_mapping_tree.selection.return_value = ()
        app.sql_mapping_tree.get_children.return_value = ()
        app._on_sql_mapping_selection = MagicMock()
        app.sql_mapping_status_var = MagicMock()
        rows = [
            {"id": 1, "is_active": True, "jhcis_extract_sql": "SELECT 1"},
            {"id": 2, "is_active": True, "jhcis_extract_sql": ""},
            {"id": 3, "is_active": False, "jhcis_extract_sql": "SELECT 1"},
        ]

        app._render_sql_mappings(rows)

        calls = app.sql_mapping_tree.insert.call_args_list
        self.assertEqual(calls[0].kwargs["values"][5], "มี SQL — ยังไม่ตรวจ")
        self.assertEqual(calls[1].kwargs["values"][5], "ยังไม่มี SQL")
        self.assertEqual(calls[2].kwargs["values"][5], "มี SQL — ยังไม่ตรวจ")

    def test_default_mapping_requires_confirmation(self):
        app = object.__new__(JHCISPersonSyncApp)
        app.mapping_save_in_progress = False
        app.f43_setup_busy = False
        app.root = MagicMock()
        with patch("main.messagebox.askyesno", return_value=False) as confirm, \
             patch("main.create_default_mappings") as create, \
             patch("main.load_config") as load:
            app._create_default_mappings()
        self.assertIn("52 ตาราง", confirm.call_args.args[1])
        self.assertIn("ปิดใช้งาน", confirm.call_args.args[1])
        create.assert_not_called()
        load.assert_not_called()

    def test_default_mapping_completion_refreshes_without_discarding_form(self):
        app = object.__new__(JHCISPersonSyncApp)
        app._set_mapping_write_in_progress = MagicMock()
        app._render_sql_mappings = MagicMock()
        app._show_default_mapping_report = MagicMock()
        app.sql_mapping_status_var = MagicMock()
        app.root = MagicMock()
        app.mapping_form_dirty = True
        codes = [item["code"] for item in F43_FILES] + list(F43_ADDITIONAL_MAPPING_CODES)
        rows = [
            {"task_code": code, "jhcis_extract_sql": "SELECT 1" if code == "PERSON" else "",
             "is_active": code in {"PERSON", "HOME"}}
            for code in codes
        ]
        app._finish_create_default_mappings(
            {"inserted": ["POLICY"], "existing": ["PERSON"]}, None, rows, None
        )
        report = app._show_default_mapping_report.call_args.args[0]
        self.assertIn("POLICY", report)
        self.assertIn("แฟ้มที่ยังไม่มี SQL ดึงตรง (51)", report)
        self.assertIn("Mapping ที่เปิดใช้งาน (1)", report)
        self.assertIn("HOME", report)
        self.assertTrue(app.mapping_form_dirty)
        app._set_mapping_write_in_progress.assert_called_once_with(False)
        app._render_sql_mappings.assert_called_once_with(rows)

    def test_confirmed_default_mapping_runs_worker_and_reports_completion(self):
        app = object.__new__(JHCISPersonSyncApp)
        app.mapping_save_in_progress = False
        app.f43_setup_busy = False
        app.root = MagicMock()
        app.root.after.side_effect = lambda _delay, callback, *args: callback(*args)
        app.sql_mapping_status_var = MagicMock()
        app._set_mapping_write_in_progress = MagicMock()
        app._finish_create_default_mappings = MagicMock()
        result = {"inserted": ["POLICY"], "existing": ["PERSON"]}

        def thread_factory(target, daemon):
            self.assertTrue(daemon)
            thread = MagicMock()
            thread.start.side_effect = target
            return thread

        with patch("main.messagebox.askyesno", return_value=True), \
             patch("main.load_config", return_value={}), \
             patch("main.get_district_db_config", return_value={"database": "district"}), \
             patch("main.create_default_mappings", return_value=result) as create, \
             patch("main.get_sql_mappings", return_value=[{"task_code": "PERSON"}]) as fetch, \
             patch("main.threading.Thread", side_effect=thread_factory):
            app._create_default_mappings()
        create.assert_called_once_with({"database": "district"})
        fetch.assert_called_once_with({"database": "district"})
        app._set_mapping_write_in_progress.assert_called_once_with(True)
        app._finish_create_default_mappings.assert_called_once_with(
            result, None, [{"task_code": "PERSON"}], None
        )

    def test_default_mapping_failure_does_not_report_success(self):
        app = object.__new__(JHCISPersonSyncApp)
        app._set_mapping_write_in_progress = MagicMock()
        app._refresh_sql_mappings = MagicMock()
        app.sql_mapping_status_var = MagicMock()
        app.root = MagicMock()
        with patch("main.messagebox.showerror") as show, \
             patch("main.messagebox.showinfo") as success:
            app._finish_create_default_mappings(None, RuntimeError("failed"), None, None)
        show.assert_called_once()
        success.assert_not_called()
        app._refresh_sql_mappings.assert_not_called()

    def test_default_mapping_reload_failure_reports_commit_and_retries_refresh(self):
        app = object.__new__(JHCISPersonSyncApp)
        app._set_mapping_write_in_progress = MagicMock()
        app._refresh_sql_mappings = MagicMock()
        app.sql_mapping_status_var = MagicMock()
        app.root = MagicMock()
        with patch("main.messagebox.showwarning") as warn:
            app._finish_create_default_mappings(
                {"inserted": ["POLICY"], "existing": []},
                None, None, RuntimeError("connection failed"),
            )
        self.assertIn("เติม Mapping แล้ว", warn.call_args.args[1])
        self.assertIn("connection failed", warn.call_args.args[1])
        app._refresh_sql_mappings.assert_called_once()

    def test_selection_during_write_keeps_the_current_mapping(self):
        app = object.__new__(JHCISPersonSyncApp)
        app.mapping_save_in_progress = True
        app.mapping_form_id = 1
        app.sql_mapping_tree = MagicMock()
        app.sql_mapping_tree.selection.return_value = ("2",)
        app.sql_mapping_tree.exists.return_value = True
        app._load_sql_mapping_form = MagicMock()

        app._on_sql_mapping_selection()

        app.sql_mapping_tree.selection_set.assert_called_once_with("1")
        app._load_sql_mapping_form.assert_not_called()

    def test_new_metadata_request_invalidates_previously_generated_scripts(self):
        app = object.__new__(JHCISPersonSyncApp)
        app.mapping_pk_dirty = False
        app.mapping_sql_text = MagicMock()
        app.mapping_sql_text.get.return_value = "SELECT pid FROM person"
        app.mapping_hospital = {"code": "001"}
        app.config = {"jhcis_default": {}}
        app.mapping_column_loading = False
        app.mapping_column_worker_active = False
        app.mapping_column_request_id = 0
        app.mapping_test_request_id = 0
        app.mapping_column_defs = [{"name": "old"}]
        app.mapping_column_tabs = MagicMock()
        app._render_mapping_columns = MagicMock()
        app._refresh_mapping_pk_status = MagicMock()
        app._clear_mapping_comparison = MagicMock()
        app._invalidate_generated_mapping_scripts = MagicMock()
        app.btn_extract_mapping_columns = MagicMock()
        app.btn_test_mapping_sql = MagicMock()
        app.mapping_column_status_var = MagicMock()

        with patch("main.threading.Thread"):
            app._extract_mapping_columns()

        self.assertEqual(app.mapping_column_defs, [])
        app._render_mapping_columns.assert_called_once_with([])
        app._invalidate_generated_mapping_scripts.assert_called_once()


if __name__ == "__main__":
    unittest.main()
