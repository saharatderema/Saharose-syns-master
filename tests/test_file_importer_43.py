import tempfile
import unittest
import zipfile
from pathlib import Path
from unittest.mock import MagicMock, patch

from f43_standard_registry import F43_FILES
from file_importer_43 import (
    F43ImportPartialError,
    _convert_value,
    _validate_standard_storage,
    _normalize_import_rows,
    _parse_delimited,
    import_selected_files,
    scan_import_files,
    validate_import_entries,
)


class _FakeCursor:
    def __init__(self, statements):
        self.statements = statements
        self.description = None
        self.rowcount = 0

    def execute(self, statement, params=None):
        self.statements.append((statement, params))
        self.description = None

    def fetchall(self):
        return [
            ("pcucodeperson", "varchar(100)", "NO", "PRI", None, ""),
            ("pid", "int", "NO", "PRI", None, ""),
            ("fname", "varchar(100)", "YES", "", None, ""),
            ("hcode", "int", "YES", "", None, ""),
            ("xgis", "varchar(100)", "YES", "", None, ""),
            ("ygis", "varchar(100)", "YES", "", None, ""),
        ]

    def executemany(self, statement, values):
        self.statements.append((statement, list(values)))
        self.rowcount = len(values)

    def close(self):
        pass


class _FakeConnection:
    def __init__(self):
        self.statements = []

    def cursor(self):
        return _FakeCursor(self.statements)

    def commit(self):
        pass

    def rollback(self):
        pass

    def close(self):
        pass


class _FakeChronicCursor(_FakeCursor):
    def fetchall(self):
        return [
            ("hospcode", "varchar(100)", "NO", "PRI", None, ""),
            ("pid", "varchar(100)", "NO", "PRI", None, ""),
            ("date_diag", "date", "NO", "PRI", None, ""),
            ("chronic", "varchar(100)", "NO", "PRI", None, ""),
            ("hosp_dx", "varchar(255)", "YES", "", None, ""),
        ]


class _FakeChronicConnection(_FakeConnection):
    def cursor(self):
        return _FakeChronicCursor(self.statements)


class _FakeExpandedPersonCursor(_FakeCursor):
    def fetchall(self):
        return [
            ("pcucodeperson", "varchar(100)", "NO", "PRI", None, ""),
            ("pid", "varchar(100)", "NO", "PRI", None, ""),
            ("hcode", "varchar(100)", "YES", "", None, ""),
            ("hn", "varchar(255)", "YES", "", None, ""),
            ("race", "varchar(255)", "YES", "", None, ""),
            ("ddischarge", "varchar(255)", "YES", "", None, ""),
        ]


class _FakeExpandedPersonConnection(_FakeConnection):
    def cursor(self):
        return _FakeExpandedPersonCursor(self.statements)


class FileImporter43Tests(unittest.TestCase):
    def test_registry_contains_exactly_43_unique_files_with_keys(self):
        self.assertEqual(len(F43_FILES), 43)
        self.assertEqual(
            len({item["filename"].casefold() for item in F43_FILES}), 43
        )
        self.assertTrue(all(item["primary_keys"] for item in F43_FILES))
        self.assertTrue(all(
            set(item["primary_keys"]).issubset(
                {column["name"] for column in item["columns"]}
            )
            for item in F43_FILES
        ))

    def test_service_clock_text_is_not_parsed_as_a_date(self):
        self.assertEqual(
            _convert_value("08:30:00", "time_serv", "VARCHAR(255)"),
            "08:30:00",
        )
        self.assertEqual(
            _convert_value("20260311", "date_serv", "DATE").isoformat(),
            "2026-03-11",
        )

    def test_text_codes_and_standard_text_dates_keep_their_original_values(self):
        self.assertEqual(_convert_value("00000000", "didstd", "VARCHAR(255)"), "00000000")
        self.assertEqual(_convert_value("20240101", "bdate", "VARCHAR(255)"), "20240101")
        self.assertEqual(
            _convert_value("20240101010203", "d_update", "VARCHAR(255)"),
            "20240101010203",
        )
        self.assertIsNone(_convert_value("00000000", "date_serv", "DATE"))
        with self.assertRaisesRegex(ValueError, "รูปแบบวันที่"):
            _convert_value("20241301", "bdate", "VARCHAR(255)")

    def test_auto_normalization_trims_and_standardizes_known_date_and_numbers(self):
        headers = ["HOSPCODE", "PID", "DATE_DIAG", "AMOUNT"]
        rows = [{
            "HOSPCODE": " 001 ",
            "PID": "0012.0",
            "DATE_DIAG": "20240102",
            "AMOUNT": "001.200",
        }]
        columns = {
            "hospcode": {"type": "varchar(10)"},
            "pid": {"type": "int"},
            "date_diag": {"type": "date"},
            "amount": {"type": "decimal(8,2)"},
        }

        corrections = _normalize_import_rows(headers, rows, columns)

        self.assertEqual(len(corrections), 4)
        self.assertEqual(corrections[1], {
            "row_index": 0,
            "source_column": "PID",
            "old_value": "0012.0",
            "new_value": "12",
        })
        self.assertEqual(rows[0], {
            "HOSPCODE": "001",
            "PID": "12",
            "DATE_DIAG": "2024-01-02",
            "AMOUNT": "1.2",
        })

    def test_cp874_export_decodes_thai_text(self):
        data = "HOSPCODE|TEXT\n09491|ทดสอบ\n".encode("cp874")

        headers, rows, encoding, delimiter = _parse_delimited(data)

        self.assertEqual(headers, ["HOSPCODE", "TEXT"])
        self.assertEqual(rows[0]["TEXT"], "ทดสอบ")
        self.assertEqual(encoding, "cp874")
        self.assertEqual(delimiter, "|")

    def test_person_integer_pid_rejects_leading_zero_and_overflow_without_coercion(self):
        mapping = {"task_code": "PERSON"}
        columns = {"pid": {"type": "int"}}
        for value in ("0012", "123456789012345", "12.0"):
            with self.subTest(value=value):
                rows = [{"PID": value}]
                with self.assertRaisesRegex(ValueError, "PID.*รักษาค่าเดิม"):
                    _validate_standard_storage(mapping, ["PID"], rows, columns)
                self.assertEqual(rows[0]["PID"], value)

        _validate_standard_storage(mapping, ["PID"], [{"PID": "12"}], columns)
        _validate_standard_storage(
            mapping, ["PID"], [{"PID": "0012"}], {"pid": {"type": "varchar(100)"}}
        )

    def test_newborn_numeric_cid_schema_is_rejected(self):
        with self.assertRaisesRegex(ValueError, "CID.*decimal"):
            _validate_standard_storage(
                {"task_code": "NEWBORN"},
                ["CID"],
                [{"CID": "0123456789012"}],
                {"cid": {"type": "decimal(20,6)"}},
            )

    def test_person_import_rejects_pid_that_would_lose_leading_zeros(self):
        connection = _FakeConnection()
        entry = {
            "checked": True,
            "mapping": {"task_code": "PERSON", "district_table": "org_person"},
            "display_name": "PERSON.txt",
            "headers": ["HOSPCODE", "PID", "NAME"],
            "rows": [{"HOSPCODE": "001", "PID": "0012", "NAME": "Example"}],
        }
        with patch("file_importer_43.get_district_connection", return_value=connection):
            with self.assertRaisesRegex(ValueError, "PID.*รักษาค่าเดิม"):
                import_selected_files({}, [entry])
        self.assertEqual(len(connection.statements), 1)
        self.assertEqual(entry["rows"][0]["PID"], "0012")

    def test_person_import_rejects_hid_that_would_lose_leading_zeros(self):
        connection = _FakeConnection()
        entry = {
            "checked": True,
            "mapping": {"task_code": "PERSON", "district_table": "org_person"},
            "display_name": "PERSON.txt",
            "headers": ["HOSPCODE", "PID", "HID"],
            "rows": [{"HOSPCODE": "001", "PID": "12", "HID": "0012"}],
        }
        with patch("file_importer_43.get_district_connection", return_value=connection):
            validated = validate_import_entries({}, [entry])
            self.assertFalse(validated[0]["validation_ok"])
            self.assertIn("HID", entry["status"])
            self.assertEqual(entry["rows"][0]["HID"], "0012")
            entry["checked"] = True
            with self.assertRaisesRegex(ValueError, "HID.*รักษาค่าเดิม"):
                import_selected_files({}, [entry])
        self.assertTrue(all(sql.startswith("DESCRIBE") for sql, _ in connection.statements))

    def test_missing_standard_person_field_is_reported_instead_of_discarded(self):
        connection = _FakeConnection()
        entry = {
            "checked": True,
            "mapping": {"task_code": "PERSON", "district_table": "org_person"},
            "display_name": "PERSON.txt",
            "headers": ["HOSPCODE", "PID", "RACE"],
            "rows": [{"HOSPCODE": "001", "PID": "12", "RACE": "099"}],
        }
        with patch("file_importer_43.get_district_connection", return_value=connection):
            validate_import_entries({}, [entry])
            self.assertFalse(entry["validation_ok"])
            self.assertIn("RACE", entry["status"])
            entry["checked"] = True
            with self.assertRaisesRegex(ValueError, "RACE"):
                import_selected_files({}, [entry])
        self.assertTrue(all(sql.startswith("DESCRIBE") for sql, _ in connection.statements))

    def test_expanded_person_import_preserves_identifiers_and_new_fields(self):
        connection = _FakeExpandedPersonConnection()
        entry = {
            "checked": True,
            "mapping": {"task_code": "PERSON", "district_table": "org_person"},
            "display_name": "PERSON.txt",
            "headers": ["HOSPCODE", "PID", "HID", "HN", "RACE", "DDISCHARGE"],
            "rows": [{
                "HOSPCODE": "001", "PID": "00012", "HID": "0012",
                "HN": "HN01", "RACE": "099", "DDISCHARGE": "20240101",
            }],
        }
        with patch("file_importer_43.get_district_connection", return_value=connection):
            validate_import_entries({}, [entry])
            self.assertTrue(entry["validation_ok"], entry["status"])
            result = import_selected_files({}, [entry])

        self.assertEqual(result["imported"], 1)
        statement, values = connection.statements[-1]
        self.assertIn("`hcode`, `hn`, `race`, `ddischarge`", statement)
        self.assertEqual(values[0], ("001", "00012", "0012", "HN01", "099", "20240101"))
        self.assertEqual(entry["imported_keys"], [("001", "00012")])

    def test_zip_scan_finds_nested_files_case_insensitively(self):
        mappings = [
            {
                "task_code": "PERSON",
                "f43_filename": "PERSON.txt",
                "district_table": "org_person",
                "is_active": 1,
            },
            {
                "task_code": "HOME",
                "f43_filename": "HOME.txt",
                "district_table": "org_home",
                "is_active": 1,
            },
        ]
        with tempfile.TemporaryDirectory() as temporary_directory:
            archive_path = Path(temporary_directory) / "clinic.zip"
            with zipfile.ZipFile(archive_path, "w") as archive:
                archive.writestr(
                    "nested/person.TXT",
                    "HOSPCODE|PID|NAME\n001|2|Example\n",
                )
                archive.writestr(
                    "nested/HOME.txt",
                    "HOSPCODE|HID|LONGITUDE|LATITUDE\n001|8|100.5|6.2\n",
                )

            entries = scan_import_files([archive_path], mappings)

        self.assertEqual(
            {entry["mapping"]["task_code"] for entry in entries}, {"PERSON", "HOME"}
        )
        person = next(entry for entry in entries if entry["mapping"]["task_code"] == "PERSON")
        self.assertIsNotNone(person["home_data"])
        self.assertEqual(person["record_count"], 1)

    def test_zip_scan_accepts_csv_and_uses_csv_home_for_person(self):
        mappings = [
            {"task_code": code, "f43_filename": code + ".txt",
             "district_table": "org_" + code.lower(), "is_active": 1}
            for code in ("PERSON", "HOME")
        ]
        with tempfile.TemporaryDirectory() as temporary_directory:
            archive_path = Path(temporary_directory) / "clinic.zip"
            with zipfile.ZipFile(archive_path, "w") as archive:
                archive.writestr("nested/person.CSV", "HOSPCODE|PID\n001|2\n")
                archive.writestr(
                    "nested/home.csv",
                    "HOSPCODE|HID|LONGITUDE|LATITUDE\n001|8|100.5|6.2\n",
                )
            entries = scan_import_files([archive_path], mappings)

        self.assertEqual({entry["mapping"]["task_code"] for entry in entries},
                         {"PERSON", "HOME"})
        person = next(entry for entry in entries
                      if entry["mapping"]["task_code"] == "PERSON")
        self.assertIsNotNone(person["home_data"])

    def test_zip_person_uses_home_from_the_same_folder(self):
        mappings = [
            {"task_code": code, "f43_filename": code + ".txt",
             "district_table": "org_" + code.lower(), "is_active": 1}
            for code in ("PERSON", "HOME")
        ]
        with tempfile.TemporaryDirectory() as temporary_directory:
            archive_path = Path(temporary_directory) / "clinics.zip"
            with zipfile.ZipFile(archive_path, "w") as archive:
                for folder, coordinate in (("first", "100.1"), ("second", "100.2")):
                    archive.writestr(folder + "/PERSON.txt", "HOSPCODE|PID\n001|2\n")
                    archive.writestr(
                        folder + "/HOME.txt",
                        "HOSPCODE|HID|LONGITUDE|LATITUDE\n001|8|" + coordinate + "|6.2\n",
                    )
            entries = scan_import_files([archive_path], mappings)

        people = {entry["member"]: entry for entry in entries
                  if entry.get("mapping", {}).get("task_code") == "PERSON"}
        self.assertIn(b"100.1", people["first/PERSON.txt"]["home_data"])
        self.assertIn(b"100.2", people["second/PERSON.txt"]["home_data"])

    def test_zip_rejects_ambiguous_home_files_for_person(self):
        mappings = [{
            "task_code": "PERSON", "f43_filename": "PERSON.txt",
            "district_table": "org_person", "is_active": 1,
        }]
        with tempfile.TemporaryDirectory() as temporary_directory:
            archive_path = Path(temporary_directory) / "clinics.zip"
            with zipfile.ZipFile(archive_path, "w") as archive:
                archive.writestr("person/PERSON.txt", "HOSPCODE|PID\n001|2\n")
                archive.writestr("first/HOME.txt", "HOSPCODE|HID\n001|8\n")
                archive.writestr("second/HOME.txt", "HOSPCODE|HID\n001|8\n")
            entries = scan_import_files([archive_path], mappings)

        self.assertFalse(any(entry.get("checked") for entry in entries))
        self.assertTrue(any("HOME" in entry.get("status", "") for entry in entries))

    def test_zip_does_not_share_one_home_across_person_folders(self):
        mappings = [{
            "task_code": "PERSON", "f43_filename": "PERSON.txt",
            "district_table": "org_person", "is_active": 1,
        }]
        with tempfile.TemporaryDirectory() as temporary_directory:
            archive_path = Path(temporary_directory) / "clinics.zip"
            with zipfile.ZipFile(archive_path, "w") as archive:
                archive.writestr("first/HOME.txt", "HOSPCODE|HID\n001|8\n")
                archive.writestr("first/PERSON.txt", "HOSPCODE|PID\n001|2\n")
                archive.writestr("second/PERSON.txt", "HOSPCODE|PID\n001|3\n")
            entries = scan_import_files([archive_path], mappings)

        self.assertFalse(any(entry.get("member") == "second/PERSON.txt"
                             for entry in entries))
        self.assertTrue(any("HOME" in entry.get("status", "") for entry in entries
                            if entry.get("error")))

    def test_person_partial_upsert_preserves_existing_gis_and_uses_composite_home_key(self):
        connection = _FakeConnection()
        home_data = (
            b"HOSPCODE|HID|LONGITUDE|LATITUDE\n"
            b"001|8|100.5|6.2\n"
        )
        entries = [{
            "checked": True,
            "mapping": {
                "task_code": "PERSON",
                "district_table": "org_person",
            },
            "display_name": "clinic.zip -> PERSON.txt",
            "headers": ["HOSPCODE", "PID", "NAME"],
            "rows": [{
                "HOSPCODE": "001",
                "PID": "2",
                "NAME": "Example",
            }],
            "home_data": home_data,
            "encoding": "utf-8",
        }]

        with patch("file_importer_43.get_district_connection", return_value=connection):
            result = import_selected_files({}, entries)

        insert_sql = connection.statements[1][0]
        home_update_sql = connection.statements[2][0]
        self.assertIn("`pcucodeperson`, `pid`, `fname`", insert_sql)
        self.assertNotIn("`xgis`", insert_sql)
        self.assertNotIn("`ygis`", insert_sql)
        self.assertIn("WHERE `pcucodeperson`=%s AND `hcode`=%s", home_update_sql)
        self.assertEqual(result["homes_updated"], 1)
        self.assertEqual(entries[0]["imported_keys"], [("001", "2")])
        self.assertEqual(result["files"][0]["homes_updated"], 1)
        self.assertEqual(result["files"][0]["imported"], 1)

    def test_chronic_import_skips_rows_with_blank_composite_primary_key(self):
        connection = _FakeChronicConnection()
        mappings = [{
            "task_code": "CHRONIC",
            "f43_filename": "CHRONIC.txt",
            "district_table": "org_chronic",
            "is_active": 1,
        }]
        with tempfile.TemporaryDirectory() as temporary_directory:
            archive_path = Path(temporary_directory) / "clinic.zip"
            with zipfile.ZipFile(archive_path, "w") as archive:
                archive.writestr(
                    "CHRONIC.txt",
                    "HOSPCODE|PID|DATE_DIAG|CHRONIC|HOSP_DX\n"
                    "001|10|20240101|E11.9|001\n"
                    "001|11|20240102||001\n"
                    "001|12||I10|001\n",
                )
            entries = scan_import_files([archive_path], mappings)

        log_messages = []

        with patch("file_importer_43.get_district_connection", return_value=connection):
            result = import_selected_files(
                {}, entries, log_callback=log_messages.append
            )

        insert_statement, inserted_values = connection.statements[1]
        self.assertIn("ON DUPLICATE KEY UPDATE", insert_statement)
        self.assertEqual(len(inserted_values), 1)
        self.assertEqual(result["imported"], 1)
        self.assertEqual(result["skipped_rows"], 2)
        self.assertEqual(result["failed_files"], [])
        self.assertEqual(result["files"][0]["total_rows"], 3)
        self.assertEqual(result["files"][0]["imported"], 1)
        self.assertEqual(result["files"][0]["skipped_rows"], 2)
        self.assertEqual(entries[0]["imported_keys"][0][1], "10")
        self.assertIn("ข้ามแถวคีย์ว่าง 2 แถว", entries[0]["status"])
        self.assertTrue(any("แถวข้อมูลและคอลัมน์" in message for message in log_messages))

    def test_preflight_skips_invalid_rows_and_imports_only_valid_rows(self):
        connection = _FakeChronicConnection()
        mappings = [{
            "task_code": "CHRONIC",
            "f43_filename": "CHRONIC.txt",
            "district_table": "org_chronic",
            "is_active": 1,
        }]
        with tempfile.TemporaryDirectory() as temporary_directory:
            archive_path = Path(temporary_directory) / "clinic.zip"
            with zipfile.ZipFile(archive_path, "w") as archive:
                archive.writestr(
                    "CHRONIC.txt",
                    "HOSPCODE|PID|DATE_DIAG|CHRONIC\n"
                    "001|10|20240101|\n"
                    "001|11|20240102|E11.9\n",
                )
            entries = scan_import_files([archive_path], mappings)

        with patch("file_importer_43.get_district_connection", return_value=connection):
            validated = validate_import_entries({}, entries)
            result = import_selected_files({}, validated)

        entry = validated[0]
        inserted_values = connection.statements[-1][1]
        self.assertTrue(entry["validation_ok"])
        self.assertEqual(entry["invalid_row_indexes"], [0])
        self.assertEqual(entry["valid_row_indexes"], [1])
        self.assertEqual(result["imported"], 1)
        self.assertEqual(result["skipped_rows"], 1)
        self.assertEqual(entry["skipped_rows"], 1)
        self.assertEqual(len(inserted_values), 1)
        self.assertEqual(inserted_values[0][1], "11")

    def test_preflight_validates_chronic_schema_and_primary_keys_without_writes(self):
        connection = _FakeChronicConnection()
        mappings = [{
            "task_code": "CHRONIC",
            "f43_filename": "CHRONIC.txt",
            "district_table": "org_chronic",
            "is_active": 1,
        }]
        with tempfile.TemporaryDirectory() as temporary_directory:
            archive_path = Path(temporary_directory) / "clinic.zip"
            with zipfile.ZipFile(archive_path, "w") as archive:
                header = "HOSPCODE|PID|DATE_DIAG|CHRONIC\n"
                archive.writestr(
                    "valid/CHRONIC.txt",
                    header + "001|10|20240101|E11.9\n",
                )
                archive.writestr(
                    "invalid/CHRONIC.txt",
                    header + "001|11|20240102|\n",
                )
                archive.writestr(
                    "invalid-date/CHRONIC.txt",
                    header + "001|12|20241301|I10\n",
                )
            entries = scan_import_files([archive_path], mappings)

        with patch("file_importer_43.get_district_connection", return_value=connection):
            validated = validate_import_entries({}, entries)

        self.assertEqual(len(validated), 3)
        self.assertTrue(validated[0]["validation_ok"])
        self.assertIn("ผ่านหลังปรับข้อมูลอัตโนมัติ", validated[0]["status"])
        self.assertFalse(validated[1]["validation_ok"])
        self.assertFalse(validated[1]["checked"])
        self.assertIn("Primary Key chronic ว่าง", validated[1]["status"])
        chronic_issue = next(
            issue for issue in validated[1]["validation_issues"]
            if issue.get("column") == "chronic"
        )
        self.assertEqual(chronic_issue["row_index"], 0)
        self.assertEqual(chronic_issue["source_column"], "CHRONIC")
        self.assertFalse(validated[2]["validation_ok"])
        self.assertIn("รูปแบบวันที่", validated[2]["status"])
        date_issue = next(
            issue for issue in validated[2]["validation_issues"]
            if issue.get("source_column") == "DATE_DIAG"
        )
        self.assertEqual(date_issue["row_index"], 0)
        self.assertEqual(len(connection.statements), 3)
        self.assertTrue(all(
            statement.startswith("DESCRIBE")
            for statement, _ in connection.statements
        ))

    def test_chronic_file_with_only_blank_primary_keys_fails_explicitly(self):
        connection = _FakeChronicConnection()
        entry = {
            "checked": True,
            "mapping": {
                "task_code": "CHRONIC",
                "district_table": "org_chronic",
            },
            "display_name": "clinic.zip -> CHRONIC.txt",
            "headers": ["HOSPCODE", "PID", "DATE_DIAG", "CHRONIC"],
            "rows": [{
                "HOSPCODE": "001",
                "PID": "10",
                "DATE_DIAG": "",
                "CHRONIC": "",
            }],
            "encoding": "utf-8",
        }

        with patch("file_importer_43.get_district_connection", return_value=connection):
            with self.assertRaisesRegex(ValueError, "ไม่มีแถวที่มี Primary Key ครบ"):
                import_selected_files({}, [entry])

        self.assertEqual(len(connection.statements), 1)
        self.assertEqual(entry["imported_keys"], [])
        self.assertTrue(entry["status"].startswith("นำเข้าไม่ได้:"))

    def test_all_invalid_chronic_file_does_not_stop_later_files(self):
        connection = _FakeChronicConnection()
        invalid_entry = {
            "checked": True,
            "mapping": {
                "task_code": "CHRONIC",
                "district_table": "org_chronic",
            },
            "display_name": "clinic.zip -> CHRONIC.txt",
            "headers": ["HOSPCODE", "PID", "DATE_DIAG", "CHRONIC"],
            "rows": [{
                "HOSPCODE": "001",
                "PID": "10",
                "DATE_DIAG": "",
                "CHRONIC": "",
            }],
            "encoding": "utf-8",
        }
        valid_entry = {
            **invalid_entry,
            "display_name": "clinic.zip -> CHRONIC-valid.txt",
            "rows": [{
                "HOSPCODE": "001",
                "PID": "11",
                "DATE_DIAG": "20240101",
                "CHRONIC": "E11.9",
            }],
        }

        with patch("file_importer_43.get_district_connection", return_value=connection):
            result = import_selected_files({}, [invalid_entry, valid_entry])

        self.assertEqual(result["imported"], 1)
        self.assertEqual(result["failed_files"], [invalid_entry["display_name"]])
        self.assertEqual(
            [(item["status"], item["imported"], item["skipped_rows"])
             for item in result["files"]],
            [("failed", 0, 1), ("success", 1, 0)],
        )
        self.assertTrue(invalid_entry["status"].startswith("นำเข้าไม่ได้:"))
        self.assertEqual(len(connection.statements), 3)

    def test_partial_failure_reports_committed_and_unprocessed_files(self):
        connection = _FakeChronicConnection()
        entries = [{
            "checked": True,
            "mapping": {"task_code": "CHRONIC", "district_table": "org_chronic"},
            "display_name": f"file-{index}.txt",
            "headers": ["HOSPCODE", "PID", "DATE_DIAG", "CHRONIC"],
            "rows": [{
                "HOSPCODE": "001", "PID": str(index),
                "DATE_DIAG": "20240101", "CHRONIC": "E11.9",
            }],
            "imported_keys": [("stale",)],
        } for index in range(3)]
        original_cursor = connection.cursor
        calls = 0

        def cursor():
            nonlocal calls
            calls += 1
            if calls == 3:
                raise RuntimeError("database unavailable")
            return original_cursor()

        connection.cursor = cursor
        with patch("file_importer_43.get_district_connection", return_value=connection):
            with self.assertRaises(F43ImportPartialError) as raised:
                import_selected_files({}, entries)

        result = raised.exception.partial_result
        self.assertEqual(result["imported"], 1)
        self.assertEqual([item["status"] for item in result["files"]],
                         ["success", "failed", "pending"])
        self.assertIn("database unavailable", result["files"][1]["error"])
        self.assertEqual(entries[1]["imported_keys"], [])
        self.assertEqual(entries[2]["imported_keys"], [])
        self.assertIn("นำเข้าไม่ได้", entries[1]["status"])
        self.assertEqual(entries[2]["status"], "รอนำเข้า")

    def test_commit_error_is_reported_as_unconfirmed_not_zero_imported(self):
        connection = _FakeChronicConnection()
        connection.commit = MagicMock(side_effect=RuntimeError("commit connection lost"))
        entry = {
            "checked": True,
            "mapping": {"task_code": "CHRONIC", "district_table": "org_chronic"},
            "display_name": "CHRONIC.txt",
            "headers": ["HOSPCODE", "PID", "DATE_DIAG", "CHRONIC"],
            "rows": [{
                "HOSPCODE": "001", "PID": "10",
                "DATE_DIAG": "20240101", "CHRONIC": "E11.9",
            }],
        }
        with patch("file_importer_43.get_district_connection", return_value=connection):
            with self.assertRaises(F43ImportPartialError) as raised:
                import_selected_files({}, [entry])
        self.assertEqual(raised.exception.partial_result["files"][0]["status"], "unknown")
        self.assertEqual(raised.exception.partial_result["imported"], 0)
        self.assertEqual(entry["imported_keys"], [])

    def test_connection_close_error_keeps_committed_file_summary(self):
        connection = _FakeChronicConnection()
        connection.close = MagicMock(side_effect=RuntimeError("close failed"))
        entry = {
            "checked": True,
            "mapping": {"task_code": "CHRONIC", "district_table": "org_chronic"},
            "display_name": "CHRONIC.txt",
            "headers": ["HOSPCODE", "PID", "DATE_DIAG", "CHRONIC"],
            "rows": [{
                "HOSPCODE": "001", "PID": "10",
                "DATE_DIAG": "20240101", "CHRONIC": "E11.9",
            }],
        }
        with patch("file_importer_43.get_district_connection", return_value=connection):
            with self.assertRaises(F43ImportPartialError) as raised:
                import_selected_files({}, [entry])
        self.assertEqual(raised.exception.partial_result["files"][0]["status"], "success")
        self.assertEqual(raised.exception.partial_result["imported"], 1)


if __name__ == "__main__":
    unittest.main()
