import csv
import io
import tempfile
import unittest
import zipfile
from pathlib import Path
from unittest.mock import patch

from f43_standard_registry import F43_BY_CODE
from file_importer_43 import import_selected_files, scan_import_files
from schema_provisioner import _column_definition, _merge_procedure_sql


IPD_FILE_CODES = (
    "ADMISSION",
    "APPOINTMENT",
    "CHARGE_IPD",
    "DIAGNOSIS_IPD",
    "DRUG_IPD",
    "FUNCTIONAL",
    "ICF",
    "PROCEDURE_IPD",
)


class _FakeCursor:
    def __init__(self, connection):
        self.connection = connection
        self.description = None
        self.rowcount = 0

    def execute(self, statement, params=None):
        self.connection.statements.append(statement)
        if statement.startswith("DESCRIBE "):
            table = statement.split("`")[1]
            self.description = self.connection.schemas[table]

    def fetchall(self):
        return self.description or []

    def executemany(self, statement, rows):
        self.connection.statements.append(statement)
        self.rowcount = len(rows)

    def close(self):
        pass


class _FakeConnection:
    def __init__(self, schemas):
        self.schemas = schemas
        self.statements = []

    def cursor(self):
        return _FakeCursor(self)

    def commit(self):
        pass

    def rollback(self):
        pass

    def close(self):
        pass


def _sample_value(column, primary_keys):
    mysql_type = column["mysql_type"].casefold().split("(", 1)[0]
    if mysql_type == "date":
        return "20260311"
    if mysql_type == "datetime":
        return "20260311121530"
    if mysql_type == "decimal":
        return "1.25"
    if column["name"] == "hospcode":
        return "09491"
    if column["name"] in primary_keys:
        return "KEY_" + column["name"].upper()
    return "X"


class IpD43SupportTests(unittest.TestCase):
    def test_eight_hospital_files_provision_and_import_from_a_synthetic_archive(self):
        definitions = [F43_BY_CODE[code] for code in IPD_FILE_CODES]
        schemas = {}
        mappings = []
        archive_buffer = io.BytesIO()

        with zipfile.ZipFile(archive_buffer, "w") as archive:
            for definition in definitions:
                code = definition["code"]
                suffix = definition["table_suffix"]
                table = "org_" + suffix
                primary_keys = set(definition["primary_keys"])
                for column in definition["columns"]:
                    _column_definition(column)
                procedure_sql = _merge_procedure_sql(definition)
                self.assertIn("store_" + suffix, procedure_sql)
                self.assertIn("real_" + suffix, procedure_sql)
                self.assertIn("TRUNCATE TABLE", procedure_sql)

                headers = [
                    column["source_name"]
                    for column in definition["columns"]
                ]
                values = [
                    _sample_value(column, primary_keys)
                    for column in definition["columns"]
                ]
                text = io.StringIO(newline="")
                writer = csv.writer(text, delimiter="|", lineterminator="\n")
                writer.writerow(headers)
                writer.writerow(values)
                archive.writestr(
                    "hospital_export/" + definition["filename"],
                    text.getvalue().encode("utf-8"),
                )

                schemas[table] = [
                    (
                        column["name"],
                        column["mysql_type"].lower(),
                        "NO" if column["primary_key"] or not column["nullable"] else "YES",
                        "PRI" if column["primary_key"] else "",
                        None,
                        "",
                    )
                    for column in definition["columns"]
                ]
                mappings.append({
                    "task_code": code,
                    "f43_filename": definition["filename"],
                    "district_table": table,
                    "is_active": 1,
                })

        with tempfile.TemporaryDirectory() as temporary_directory:
            zip_path = Path(temporary_directory) / "hospital_ipd.zip"
            zip_path.write_bytes(archive_buffer.getvalue())
            entries = scan_import_files([zip_path], mappings)

        self.assertEqual(len(entries), len(IPD_FILE_CODES))
        self.assertEqual(
            {entry["mapping"]["task_code"] for entry in entries},
            set(IPD_FILE_CODES),
        )
        self.assertTrue(all(entry["record_count"] == 1 for entry in entries))

        connection = _FakeConnection(schemas)
        with patch(
            "file_importer_43.get_district_connection",
            return_value=connection,
        ):
            result = import_selected_files({}, entries)

        self.assertEqual(result["imported"], len(IPD_FILE_CODES))
        self.assertEqual(result["homes_updated"], 0)
        upsert_statements = [
            statement for statement in connection.statements
            if statement.startswith("INSERT INTO `org_")
        ]
        self.assertEqual(len(upsert_statements), len(IPD_FILE_CODES))
        self.assertTrue(all(
            "ON DUPLICATE KEY UPDATE" in statement
            for statement in upsert_statements
        ))


if __name__ == "__main__":
    unittest.main()
