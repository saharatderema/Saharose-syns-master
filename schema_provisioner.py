"""Safe creation and registration of MOPH standard 43-file schemas."""

import re
from contextlib import ExitStack
from concurrent.futures import ThreadPoolExecutor

from mysql.connector import Error
from mysql.connector.constants import FieldType
from mysql.connector.errors import ProgrammingError

from f43_standard_registry import (
    F43_FILES, F43_BY_CODE, F43_ADDITIONAL_MAPPING_CODES, STANDARD_VERSION,
)
from file_importer_43 import _map_header
from sync_engine import (
    _validate_dynamic_identifier,
    get_district_connection,
    get_district_db_config,
    get_hostatom_connection,
    get_jhcis_connection,
    load_config,
    validate_read_only_select,
    _excluded_query_for_mapping,
)


_MYSQL_TYPE_PATTERN = re.compile(
    r"^(?:VARCHAR\((?:100|255|500)\)|DATE|DATETIME|"
    r"DECIMAL\((?:4,1|10,7|20,6)\))$"
)


def _quote(name, label):
    return "`" + _validate_dynamic_identifier(name, label) + "`"


def _report(progress_callback, message, current, total):
    if progress_callback is not None:
        progress_callback(message, current, total)


def _table_exists(cursor, table_name):
    cursor.execute(
        "SELECT COUNT(*) FROM information_schema.tables "
        "WHERE table_schema = DATABASE() AND table_name = %s",
        (table_name,),
    )
    return bool(cursor.fetchone()[0])


def _describe(cursor, table_name):
    cursor.execute("DESCRIBE " + _quote(table_name, "table name"))
    return cursor.fetchall()


def _primary_keys(cursor, table_name):
    cursor.execute(
        "SELECT column_name FROM information_schema.statistics "
        "WHERE table_schema = DATABASE() AND table_name = %s "
        "AND index_name = 'PRIMARY' ORDER BY seq_in_index",
        (table_name,),
    )
    return [str(row[0]).casefold() for row in cursor.fetchall()]


def _procedure_exists(cursor, procedure_name):
    cursor.execute(
        "SELECT COUNT(*) FROM information_schema.routines "
        "WHERE routine_schema = DATABASE() AND routine_type = 'PROCEDURE' "
        "AND routine_name = %s",
        (procedure_name,),
    )
    return bool(cursor.fetchone()[0])


def _validate_table(cursor, table_name, definition, extra_columns=()):
    rows = _describe(cursor, table_name)
    actual = {str(row[0]).casefold(): row for row in rows}
    required = {
        column["name"].casefold(): column
        for column in definition["columns"]
    }
    for name in extra_columns:
        required[name.casefold()] = None
    missing = sorted(set(required) - set(actual))
    if missing:
        raise ValueError(
            f"ตาราง {table_name} มีโครงสร้างเดิมไม่ครบ "
            f"(ขาด {', '.join(missing)}); ระบบไม่แก้โครงสร้างตารางเดิมอัตโนมัติ"
        )
    mismatched = []
    for name, column in required.items():
        if not isinstance(column, dict) or "mysql_type" not in column:
            continue
        row = actual[name]
        actual_type = str(row[1]).casefold()
        expected_type = str(column["mysql_type"]).casefold()
        actual_nullable = str(row[2]).upper() == "YES"
        expected_nullable = bool(column["nullable"]) and not column["primary_key"]
        if actual_type != expected_type or actual_nullable != expected_nullable:
            mismatched.append(
                f"{name} ({row[1]}, nullable={actual_nullable}; "
                f"ต้องเป็น {column['mysql_type']}, nullable={expected_nullable})"
            )
    if mismatched:
        raise ValueError(
            f"ตาราง {table_name} มีชนิด/NULL ของคอลัมน์ไม่ตรงมาตรฐาน v"
            f"{STANDARD_VERSION}: {', '.join(mismatched)}; "
            "ระบบไม่แก้โครงสร้างตารางเดิมอัตโนมัติ"
        )

    actual_keys = _primary_keys(cursor, table_name)
    expected_keys = [key.casefold() for key in definition["primary_keys"]]
    if actual_keys != expected_keys:
        raise ValueError(
            f"Primary Key ของ {table_name} ไม่ตรงกับมาตรฐาน v{STANDARD_VERSION}: "
            f"พบ {actual_keys}, ต้องเป็น {expected_keys}; "
            "ระบบไม่เปลี่ยน Primary Key ของตารางเดิม"
        )
    return actual


def _column_definition(column):
    mysql_type = str(column["mysql_type"]).upper()
    if not _MYSQL_TYPE_PATTERN.fullmatch(mysql_type):
        raise ValueError(
            f"MySQL type ไม่ได้รับอนุญาตใน registry: {column['name']} {mysql_type}"
        )
    nullable = column["nullable"] and not column["primary_key"]
    null_sql = "NULL" if nullable else "NOT NULL"
    return f"{_quote(column['name'], 'column name')} {mysql_type} {null_sql}"


def _create_district_table(cursor, definition):
    table = "org_" + definition["table_suffix"]
    quoted_table = _quote(table, "district table")
    definitions = [
        _column_definition(column) for column in definition["columns"]
    ]
    definitions.append(
        "`district_synced_at` TIMESTAMP NOT NULL DEFAULT CURRENT_TIMESTAMP "
        "ON UPDATE CURRENT_TIMESTAMP"
    )
    definitions.append(
        "PRIMARY KEY ("
        + ", ".join(_quote(key, "primary key") for key in definition["primary_keys"])
        + ")"
    )
    field_names = {column["name"] for column in definition["columns"]}
    if "d_update" in field_names:
        definitions.append("KEY `idx_d_update` (`d_update`)")
    if "cid" in field_names:
        definitions.append("KEY `idx_cid` (`cid`)")
    cursor.execute(
        f"CREATE TABLE IF NOT EXISTS {quoted_table} (\n"
        + ",\n".join("    " + item for item in definitions)
        + "\n) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 "
        "COLLATE=utf8mb4_unicode_ci"
    )
    _validate_table(cursor, table, definition, ("district_synced_at",))
    return table


def _create_host_tables(cursor, definition):
    suffix = definition["table_suffix"]
    staging_table = "store_" + suffix
    real_table = "real_" + suffix
    primary_key = ", ".join(
        _quote(key, "primary key") for key in definition["primary_keys"]
    )
    columns = [_column_definition(column) for column in definition["columns"]]

    staging_columns = list(columns)
    staging_columns.extend((
        "`batch_id` VARCHAR(50) NOT NULL",
        "`uploaded_at` TIMESTAMP NOT NULL DEFAULT CURRENT_TIMESTAMP",
        f"PRIMARY KEY ({primary_key})",
        f"KEY {_quote('ix_' + suffix + '_batch', 'index name')} (`batch_id`)",
    ))
    cursor.execute(
        f"CREATE TABLE IF NOT EXISTS {_quote(staging_table, 'staging table')} (\n"
        + ",\n".join("    " + item for item in staging_columns)
        + "\n) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 "
        "COLLATE=utf8mb4_unicode_ci"
    )

    real_columns = list(columns)
    real_columns.extend((
        "`last_synced_at` TIMESTAMP NOT NULL DEFAULT CURRENT_TIMESTAMP "
        "ON UPDATE CURRENT_TIMESTAMP",
        f"PRIMARY KEY ({primary_key})",
    ))
    cursor.execute(
        f"CREATE TABLE IF NOT EXISTS {_quote(real_table, 'real table')} (\n"
        + ",\n".join("    " + item for item in real_columns)
        + "\n) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 "
        "COLLATE=utf8mb4_unicode_ci"
    )
    _validate_table(
        cursor, staging_table, definition, ("batch_id", "uploaded_at")
    )
    _validate_table(cursor, real_table, definition, ("last_synced_at",))
    return staging_table, real_table


def _merge_procedure_sql(definition):
    suffix = definition["table_suffix"]
    staging_table = "store_" + suffix
    real_table = "real_" + suffix
    procedure = "sp_merge_" + suffix
    names = [column["name"] for column in definition["columns"]]
    quoted_names = [_quote(name, "column name") for name in names]
    insert_names = quoted_names + ["`last_synced_at`"]
    select_names = quoted_names + ["CURRENT_TIMESTAMP"]
    updates = [
        f"{quoted} = VALUES({quoted})"
        for name, quoted in zip(names, quoted_names)
        if name not in definition["primary_keys"]
    ]
    updates.append("`last_synced_at` = CURRENT_TIMESTAMP")
    return (
        f"CREATE PROCEDURE {_quote(procedure, 'procedure name')}()\n"
        "BEGIN\n"
        f"    INSERT INTO {_quote(real_table, 'real table')} (\n"
        "        " + ",\n        ".join(insert_names) + "\n"
        "    )\n"
        "    SELECT\n"
        "        " + ",\n        ".join(select_names) + "\n"
        f"    FROM {_quote(staging_table, 'staging table')}\n"
        "    ON DUPLICATE KEY UPDATE\n"
        "        " + ",\n        ".join(updates) + ";\n\n"
        f"    TRUNCATE TABLE {_quote(staging_table, 'staging table')};\n"
        "END"
    )


def _ensure_host_procedure(cursor, definition):
    procedure = "sp_merge_" + definition["table_suffix"]
    if _procedure_exists(cursor, procedure):
        return False
    cursor.execute(_merge_procedure_sql(definition))
    return True


def _ensure_person_schema(district_cursor, host_cursor):
    expected = {
        "district": (
            "org_person",
            ("pcucodeperson", "pid", "hcode", "xgis", "ygis"),
            (),
        ),
        "store": (
            "store_person",
            ("pcucodeperson", "pid", "hcode", "xgis", "ygis"),
            ("batch_id", "uploaded_at"),
        ),
        "real": (
            "real_person",
            ("pcucodeperson", "pid", "hcode", "xgis", "ygis"),
            ("last_synced_at",),
        ),
    }
    for label, (table, required_columns, extra_columns) in expected.items():
        cursor = district_cursor if label == "district" else host_cursor
        if cursor is None:
            continue
        if not _table_exists(cursor, table):
            raise ValueError(
                f"ไม่พบ {table}; PERSON ใช้ schema GIS เดิมเฉพาะของระบบ "
                "และจะไม่สร้างตารางทดแทนโดยอัตโนมัติ"
            )
        rows = _describe(cursor, table)
        columns = {str(row[0]).casefold(): row for row in rows}
        missing = [name for name in required_columns if name not in columns]
        missing.extend(
            name for name in extra_columns if name not in columns
        )
        if missing:
            raise ValueError(
                f"{table} ขาดคอลัมน์เดิมที่จำเป็น: {', '.join(missing)}"
            )
        keys = _primary_keys(cursor, table)
        if keys != ["pcucodeperson", "pid"]:
            raise ValueError(
                f"Primary Key ของ {table} ไม่ตรง schema เดิม: {keys}"
            )

    if host_cursor is not None:
        if not _procedure_exists(host_cursor, "sp_merge_person"):
            raise ValueError(
                "ไม่พบ sp_merge_person; ระบบจะไม่สร้างทับ procedure GIS เดิมอัตโนมัติ"
            )


def _insert_mapping(cursor, definition, is_active=True):
    code = definition["code"]
    query = definition.get("jhcis_default_sql") or ""
    name = str(definition["thai_name"] or code)[:150]
    cursor.execute(
        """
        INSERT INTO sql_mapping (
            task_code, task_name, jhcis_extract_sql, district_table,
            host_staging_table, host_procedure_name, f43_filename,
            is_active, sort_order
        )
        SELECT %s, %s, %s, %s, %s, %s, %s, %s, %s
        WHERE NOT EXISTS (
            SELECT 1 FROM sql_mapping WHERE UPPER(TRIM(task_code)) = %s
        )
        """,
        (
            code,
            name,
            query,
            "org_" + definition["table_suffix"],
            "store_" + definition["table_suffix"],
            "sp_merge_" + definition["table_suffix"],
            definition["filename"],
            int(is_active),
            definition["number"] * 10,
            code,
        ),
    )
    return bool(cursor.rowcount)


def create_default_mappings(district_db):
    """Insert missing workbook file mappings, disabled, in one transaction."""
    definitions = list(F43_FILES) + [
        {
            "number": number,
            "code": code,
            "thai_name": code,
            "table_suffix": code.lower(),
            "filename": code + ".txt",
        }
        for number, code in enumerate(F43_ADDITIONAL_MAPPING_CODES, start=44)
    ]
    with ExitStack() as stack:
        connection = get_district_connection(district_db)
        stack.callback(connection.close)
        cursor = connection.cursor()
        stack.callback(cursor.close)
        try:
            connection.start_transaction()
            cursor.execute(
                "SELECT ENGINE FROM information_schema.tables "
                "WHERE table_schema = DATABASE() AND table_name = %s",
                ("sql_mapping",),
            )
            table = cursor.fetchone()
            if not table or str(table[0]).casefold() != "innodb":
                raise ValueError(
                    "ไม่พบตาราง sql_mapping แบบ InnoDB; "
                    "ไม่สามารถรับประกันการ rollback ได้"
                )
            inserted = []
            existing = []
            for definition in definitions:
                target = inserted if _insert_mapping(
                    cursor, definition, is_active=False
                ) else existing
                target.append(definition["code"])
            connection.commit()
        except Exception:
            connection.rollback()
            raise
    return {"inserted": inserted, "existing": existing}


def _configuration(config):
    config = load_config() if config is None else config
    return (
        get_district_db_config(config),
        dict(config.get("hostatom_db", {})),
    )


def inspect_mapping_columns(mapping, source_columns, config=None):
    """Compare SQL result column names with existing district and host tables."""
    source_names = []
    seen = set()
    for column in source_columns:
        name = _validate_dynamic_identifier(column["name"], "source column")
        if name.casefold() in seen:
            raise ValueError(f"พบคอลัมน์ SQL ซ้ำ: {name}")
        source_names.append(name)
        seen.add(name.casefold())
    if not source_names:
        raise ValueError("ต้องดึงโครงสร้างคอลัมน์จาก SQL ก่อน")

    district_table = _validate_dynamic_identifier(
        mapping.get("district_table", mapping.get("local_source_table")),
        "district table",
    )
    staging_table = _validate_dynamic_identifier(
        mapping.get("host_staging_table"), "host staging table"
    )
    if not staging_table.casefold().startswith("store_") or len(staging_table) <= 6:
        raise ValueError(
            "ตรวจสอบ Host real table อัตโนมัติได้เฉพาะ staging ที่ขึ้นต้นด้วย store_"
        )
    real_table = _validate_dynamic_identifier(
        "real_" + staging_table[6:], "host real table"
    )
    district_db, hostatom_db = _configuration(config)
    with ExitStack() as stack:
        district_connection = get_district_connection(district_db)
        stack.callback(district_connection.close)
        host_connection = get_hostatom_connection(hostatom_db)
        stack.callback(host_connection.close)
        district_cursor = district_connection.cursor()
        stack.callback(district_cursor.close)
        host_cursor = host_connection.cursor()
        stack.callback(host_cursor.close)
        results = []
        for label, cursor, table in (
            ("District", district_cursor, district_table),
            ("Host staging", host_cursor, staging_table),
            ("Host real", host_cursor, real_table),
        ):
            if not _table_exists(cursor, table):
                raise ValueError(f"ไม่พบตาราง {label}: {table}")
            rows = _describe(cursor, table)
            actual = {str(row[0]).casefold(): str(row[0]) for row in rows}
            reserved = {"district_synced_at", "batch_id", "uploaded_at", "last_synced_at"}
            results.append({
                "target": label,
                "table": table,
                "missing": [name for name in source_names if name.casefold() not in actual],
                "not_in_sql": [
                    str(row[0]) for row in rows
                    if str(row[0]).casefold() not in seen
                    and str(row[0]).casefold() not in reserved
                ],
            })
        return results


def inspect_mapping_column_comparison(mapping, source_columns, config):
    """Read both mapped tables independently and compare every column by name."""
    names = None if source_columns is None else [column["name"] for column in source_columns]
    if names is not None and len({name.casefold() for name in names}) != len(names):
        raise ValueError("พบชื่อคอลัมน์ SQL ซ้ำ กรุณาแก้ alias ก่อนเปรียบเทียบ")

    targets = []
    for label, key in (("District", "district_table"), ("Host staging", "host_staging_table")):
        table = mapping.get(key, "")
        try:
            table = _validate_dynamic_identifier(table, label + " table")
            with ExitStack() as stack:
                if key == "district_table":
                    connection = get_district_connection(get_district_db_config(config))
                else:
                    connection = get_hostatom_connection(dict(config.get("hostatom_db", {})))
                stack.callback(connection.close)
                cursor = connection.cursor()
                stack.callback(cursor.close)
                if not _table_exists(cursor, table):
                    raise ValueError(f"ไม่พบตาราง {table}")
                columns = [str(row[0]) for row in _describe(cursor, table)]
            targets.append({"label": label, "table": table, "columns": columns, "error": None})
        except Exception as error:
            targets.append({"label": label, "table": table, "columns": None, "error": str(error)})

    sources = [names, targets[0]["columns"], targets[1]["columns"]]
    indexed = [
        None if columns is None else {name.casefold(): name for name in columns}
        for columns in sources
    ]
    ordered = {}
    for columns in sources:
        for name in columns or []:
            ordered.setdefault(name.casefold(), name)
    system_columns = {"district_synced_at", "batch_id", "uploaded_at"}
    rows = []
    for key in ordered:
        values = [None if index is None else index.get(key) for index in indexed]
        if key in system_columns and values[0] is None:
            status = "คอลัมน์ระบบ"
        else:
            status = "ตรวจไม่ครบ" if any(index is None for index in indexed) else (
                "ครบ" if all(value is not None for value in values) else "ไม่ครบ"
            )
        rows.append({"values": values, "status": status})
    return {"rows": rows, "targets": targets, "source_available": names is not None}


def _inspect_readiness_source(hospital, defaults, query, excluded_query=None):
    connection = None
    cursor = None
    result = None
    cleanup_errors = []
    try:
        connection = get_jhcis_connection(hospital, defaults)
        if hasattr(type(connection), "read_timeout"):
            connection.read_timeout = 30
        cursor = connection.cursor()
        cursor.execute("START TRANSACTION READ ONLY")
        cursor.execute(f"SELECT * FROM (\n{query}\n) AS _mapping_metadata LIMIT 0")
        if not cursor.description:
            raise ValueError("SQL ไม่คืนคอลัมน์")
        columns = [(str(row[0]), FieldType.get_info(row[1])) for row in cursor.description]
        cursor.fetchall()
        names = [name.casefold() for name, _ in columns]
        if len(set(names)) != len(names):
            raise ValueError("SQL คืนชื่อคอลัมน์ซ้ำ")
        incremental_error = "ไม่มี D_UPDATE" if "d_update" not in names else None
        if incremental_error is None:
            try:
                cursor.execute(
                    f"SELECT * FROM (\n{query}\n) AS _sync_src WHERE `d_update` >= %s LIMIT 0",
                    ("2000-01-01 00:00:00",),
                )
                cursor.fetchall()
            except ProgrammingError as error:
                incremental_error = str(error)
        excluded_error = None
        if excluded_query:
            try:
                cursor.execute(
                    f"SELECT * FROM (\n{excluded_query}\n) AS _excluded_src "
                    "WHERE `d_update` >= %s LIMIT 0",
                    ("2000-01-01 00:00:00",),
                )
                cursor.fetchall()
            except ProgrammingError as error:
                excluded_error = str(error)
        result = {
            "columns": columns, "incremental_error": incremental_error,
            "excluded_error": excluded_error, "error": None,
        }
    except (Error, OSError, TypeError, ValueError) as error:
        result = {
            "columns": None, "incremental_error": None,
            "excluded_error": None, "error": str(error),
        }
    finally:
        if cursor is not None:
            try:
                cursor.close()
            except (Error, OSError) as error:
                cleanup_errors.append(f"ปิด cursor ไม่สำเร็จ: {error}")
        if connection is not None:
            try:
                connection.rollback()
            except (Error, OSError) as error:
                cleanup_errors.append(f"ปิด transaction ไม่สำเร็จ: {error}")
            finally:
                try:
                    connection.close()
                except (Error, OSError) as error:
                    cleanup_errors.append(f"ปิด connection ไม่สำเร็จ: {error}")
    if cleanup_errors:
        result["error"] = "; ".join(
            ([result["error"]] if result["error"] else []) + cleanup_errors
        )
    return result


def inspect_all_mapping_readiness(mappings, config, progress_callback=None):
    """Inspect saved Direct Sync configuration without reading patient rows or writing data."""
    hospitals = list(config.get("hospitals") or [])
    defaults = dict(config.get("jhcis_default") or {})
    statuses = {}
    with ExitStack() as stack:
        connections = {}
        for label, factory in (
            ("District", lambda: get_district_connection(get_district_db_config(config))),
            ("Host", lambda: get_hostatom_connection(dict(config.get("hostatom_db") or {}))),
        ):
            try:
                connection = factory()
                stack.callback(connection.close)
                cursor = connection.cursor()
                stack.callback(cursor.close)
                connections[label] = (cursor, None)
            except (Error, OSError, KeyError, TypeError, ValueError) as error:
                connections[label] = (None, str(error))
        tables = {}

        def table_info(label, name):
            cursor, connection_error = connections[label]
            if connection_error:
                return None, f"{label}: {connection_error}", True
            try:
                name = _validate_dynamic_identifier(name, label + " table")
                cache_key = (label, name.casefold())
                if cache_key not in tables:
                    if not _table_exists(cursor, name):
                        tables[cache_key] = (None, f"ไม่พบตาราง {label}: {name}", False)
                    else:
                        rows = _describe(cursor, name)
                        tables[cache_key] = (
                            {"columns": {str(row[0]).casefold(): row for row in rows},
                             "primary_keys": _primary_keys(cursor, name)},
                            None, False,
                        )
                return tables[cache_key]
            except (Error, OSError, TypeError, ValueError) as error:
                return None, f"{label} {name}: {error}", True

        for index, mapping in enumerate(mappings):
            issues, unknown = [], []
            code = str(mapping.get("task_code") or "").strip()
            query = str(mapping.get("jhcis_extract_sql") or "").strip()
            if not mapping.get("is_active"):
                issues.append("Mapping ปิดใช้งาน")
            valid_query = excluded_query = None
            if not query:
                issues.append("ไม่มี SQL ดึงข้อมูลจาก JHCIS")
            else:
                try:
                    valid_query = validate_read_only_select(query)
                    excluded_query = _excluded_query_for_mapping(mapping, query)
                except ValueError as error:
                    valid_query = None
                    issues.append(f"SQL หรือรายงานรายการคัดออกไม่ถูกต้อง: {error}")
            district_name = mapping.get("district_table", mapping.get("local_source_table"))
            staging_name = mapping.get("host_staging_table")
            real_name = (
                "real_" + staging_name[6:]
                if isinstance(staging_name, str) and staging_name.lower().startswith("store_")
                and len(staging_name) > 6 else None
            )
            district, error, uncertain = table_info("District", district_name)
            if error:
                (unknown if uncertain else issues).append(error)
            staging, error, uncertain = table_info("Host", staging_name)
            if error:
                (unknown if uncertain else issues).append(error)
            real = None
            if real_name:
                real, error, uncertain = table_info("Host", real_name)
                if error:
                    (unknown if uncertain else issues).append(error)
            else:
                unknown.append("ไม่ทราบชื่อ Host real table จาก staging ที่ไม่ได้ขึ้นต้นด้วย store_")
            cursor, connection_error = connections["Host"]
            if connection_error:
                unknown.append(f"Host procedure: {connection_error}")
            else:
                try:
                    procedure = _validate_dynamic_identifier(
                        mapping.get("host_procedure_name"), "Host procedure"
                    )
                    if not _procedure_exists(cursor, procedure):
                        issues.append(f"ไม่พบ Host procedure: {procedure}")
                except (Error, OSError, TypeError, ValueError) as error:
                    unknown.append(f"ตรวจ Host procedure ไม่สำเร็จ: {error}")

            if district and staging:
                system = {"district_synced_at", "batch_id", "uploaded_at", "last_synced_at"}
                district_columns = set(district["columns"]) - system
                staging_columns = set(staging["columns"]) - system
                missing = sorted(district_columns - staging_columns)
                if missing:
                    issues.append("Host staging ขาดคอลัมน์ District: " + ", ".join(missing))
                missing = sorted(staging_columns - district_columns)
                if missing:
                    issues.append("District ขาดคอลัมน์ Host staging: " + ", ".join(missing))
                if district["primary_keys"] != staging["primary_keys"] or not district["primary_keys"]:
                    issues.append("Primary Key District และ Host staging ไม่ตรงกันหรือไม่มี PK")
                for name in sorted(district_columns & staging_columns):
                    if str(district["columns"][name][1]).lower() != str(staging["columns"][name][1]).lower():
                        issues.append(f"ชนิดคอลัมน์ {name} ของ District และ Host staging ต่างกัน")
            if staging and real:
                system = {"batch_id", "uploaded_at", "last_synced_at", "district_synced_at"}
                missing = sorted((set(staging["columns"]) - system) - set(real["columns"]))
                if missing:
                    issues.append("Host real ขาดคอลัมน์ staging: " + ", ".join(missing))
                missing = sorted((set(real["columns"]) - system) - set(staging["columns"]))
                if missing:
                    issues.append("Host staging ขาดคอลัมน์ real: " + ", ".join(missing))
                if staging["primary_keys"] != real["primary_keys"] or not staging["primary_keys"]:
                    issues.append("Primary Key Host staging และ real ไม่ตรงกันหรือไม่มี PK")
                for name in sorted((set(staging["columns"]) & set(real["columns"])) - system):
                    if str(staging["columns"][name][1]).lower() != str(real["columns"][name][1]).lower():
                        issues.append(f"ชนิดคอลัมน์ {name} ของ Host staging และ real ต่างกัน")
            definition = F43_BY_CODE.get(code.upper())
            if definition:
                for label, table in (("District", district), ("Host staging", staging), ("Host real", real)):
                    if table:
                        names = list(table["columns"])
                        missing = [
                            column["source_name"] for column in definition["columns"]
                            if _map_header(column["source_name"], names) is None
                        ]
                        if missing:
                            issues.append(f"{label} ขาดคอลัมน์มาตรฐาน v{STANDARD_VERSION}: " + ", ".join(missing))
                        expected_keys = [
                            _map_header(key.upper(), names) for key in definition["primary_keys"]
                        ]
                        if any(name is None for name in expected_keys) or [
                            name.casefold() for name in expected_keys
                        ] != table["primary_keys"]:
                            issues.append(f"Primary Key {label} ไม่ตรงมาตรฐาน v{STANDARD_VERSION}")
            else:
                unknown.append(f"ไม่มีรายละเอียดโครงสร้างมาตรฐานสำหรับ {code}")
            if valid_query:
                if not hospitals:
                    unknown.append("ไม่มีสถานบริการ JHCIS ให้ตรวจ")
                else:
                    with ThreadPoolExecutor(max_workers=min(2, len(hospitals))) as executor:
                        results = list(executor.map(
                            lambda hospital: _inspect_readiness_source(
                                hospital, defaults, valid_query, excluded_query
                            ),
                            hospitals,
                        ))
                    for hospital, result in zip(hospitals, results):
                        label = str(hospital.get("name") or hospital.get("code") or "JHCIS")
                        if result["error"]:
                            unknown.append(f"{label}: ตรวจ SQL ไม่สำเร็จ: {result['error']}")
                            continue
                        if result["incremental_error"]:
                            issues.append(f"{label}: ตรวจ Incremental ไม่ผ่าน: {result['incremental_error']}")
                        if result["excluded_error"]:
                            issues.append(f"{label}: SQL นับรายการคัดออกไม่ผ่าน: {result['excluded_error']}")
                        columns = {name.casefold(): kind for name, kind in result["columns"]}
                        if columns.get("d_update") not in ("DATETIME", "TIMESTAMP"):
                            issues.append(f"{label}: D_UPDATE ไม่ใช่ DATETIME/TIMESTAMP")
                        if district:
                            source_names = set(columns)
                            mapped = {
                                ("hospcode" if name == "pcucodeperson" and name not in district["columns"]
                                 and "hospcode" in district["columns"] else name)
                                for name in source_names
                            }
                            missing = sorted((set(district["columns"]) - {"district_synced_at"}) - mapped)
                            if missing:
                                issues.append(f"{label}: SQL ขาดคอลัมน์ District: " + ", ".join(missing))
                            extra = sorted(mapped - set(district["columns"]))
                            if extra:
                                issues.append(f"{label}: District ไม่มีคอลัมน์ SQL: " + ", ".join(extra))
            state = "incomplete" if issues else ("unknown" if unknown else "structure_ok")
            statuses[mapping["id"]] = {"state": state, "issues": issues, "unknown": unknown}
            _report(progress_callback, f"ตรวจ {code} ({index + 1}/{len(mappings)})", index + 1, len(mappings))
    return statuses


def inspect_43_tables(config=None):
    """Return read-only readiness status for the district and Host DB schemas."""
    district_db, hostatom_db = _configuration(config)
    district_connection = get_district_connection(district_db)
    host_connection = get_hostatom_connection(hostatom_db)
    district_cursor = district_connection.cursor()
    host_cursor = host_connection.cursor()
    try:
        statuses = {}
        for definition in F43_FILES:
            code = definition["code"]
            suffix = definition["table_suffix"]
            if code == "PERSON":
                district_table = "org_person"
                district_expected = {
                    "pcucodeperson", "pid", "hcode", "xgis", "ygis"
                }
                host_tables = ("store_person", "real_person")
                host_extras = {
                    "store_person": {"batch_id", "uploaded_at"},
                    "real_person": {"last_synced_at"},
                }
                host_expected = district_expected
            else:
                district_table = "org_" + suffix
                district_expected = {
                    column["name"].casefold() for column in definition["columns"]
                }
                host_tables = ("store_" + suffix, "real_" + suffix)
                host_expected = district_expected
                host_extras = {
                    "store_" + suffix: {"batch_id", "uploaded_at"},
                    "real_" + suffix: {"last_synced_at"},
                }

            district_exists = _table_exists(district_cursor, district_table)
            district_ready = False
            district_standard_ready = False
            if district_exists:
                if code == "PERSON":
                    rows = _describe(district_cursor, district_table)
                    columns = {str(row[0]).casefold() for row in rows}
                    district_ready = (
                        district_expected.issubset(columns)
                        and _primary_keys(district_cursor, district_table)
                        == ["pcucodeperson", "pid"]
                    )
                    try:
                        _validate_table(district_cursor, district_table, definition)
                        district_standard_ready = True
                    except ValueError:
                        pass
                else:
                    try:
                        _validate_table(
                            district_cursor,
                            district_table,
                            definition,
                            ("district_synced_at",),
                        )
                        district_ready = True
                        district_standard_ready = True
                    except ValueError:
                        district_ready = False

            host_ready = True
            host_standard_ready = True
            for table in host_tables:
                if not _table_exists(host_cursor, table):
                    host_ready = False
                    host_standard_ready = False
                    continue
                if code == "PERSON":
                    rows = _describe(host_cursor, table)
                    columns = {str(row[0]).casefold() for row in rows}
                    expected_keys = ["pcucodeperson", "pid"]
                    table_ready = (
                        host_expected.issubset(columns)
                        and host_extras[table].issubset(columns)
                        and _primary_keys(host_cursor, table) == expected_keys
                    )
                    try:
                        _validate_table(host_cursor, table, definition)
                    except ValueError:
                        host_standard_ready = False
                else:
                    extra_columns = tuple(host_extras[table])
                    try:
                        _validate_table(
                            host_cursor, table, definition, extra_columns
                        )
                        table_ready = True
                    except ValueError:
                        table_ready = False
                if not table_ready:
                    host_ready = False
                    if code != "PERSON":
                        host_standard_ready = False

            procedure = "sp_merge_" + suffix
            procedure_exists = _procedure_exists(host_cursor, procedure)
            statuses[code] = {
                "district_table": district_table,
                "district_exists": district_exists,
                "district_ready": district_ready,
                "district_standard_ready": district_standard_ready,
                "host_staging_table": host_tables[0],
                "host_real_table": host_tables[1],
                "host_ready": host_ready and procedure_exists,
                "host_standard_ready": host_standard_ready and procedure_exists,
                "procedure_exists": procedure_exists,
            }
        return statuses
    finally:
        district_cursor.close()
        host_cursor.close()
        district_connection.close()
        host_connection.close()


def provision_43_tables(
    selected_file_codes,
    create_on_district=True,
    create_on_hostatom=True,
    progress_callback=None,
    config=None,
):
    """Create missing 43-file tables and register mappings without altering tables."""
    selected_codes = {
        str(code or "").strip().upper().removesuffix(".TXT")
        for code in selected_file_codes
    }
    unknown = selected_codes - set(F43_BY_CODE)
    if unknown:
        raise ValueError("ไม่รู้จักรหัสแฟ้ม: " + ", ".join(sorted(unknown)))
    if not selected_codes:
        raise ValueError("กรุณาเลือกแฟ้มอย่างน้อย 1 แฟ้ม")
    if not create_on_district and not create_on_hostatom:
        raise ValueError("ต้องเลือกสร้างตารางอย่างน้อยหนึ่งฐานข้อมูล")

    definitions = [
        definition for definition in F43_FILES
        if definition["code"] in selected_codes
    ]
    district_db, hostatom_db = _configuration(config)
    district_connection = get_district_connection(district_db)
    host_connection = (
        get_hostatom_connection(hostatom_db) if create_on_hostatom else None
    )
    district_cursor = district_connection.cursor()
    host_cursor = host_connection.cursor() if host_connection else None
    results = []
    try:
        total = len(definitions)
        for index, definition in enumerate(definitions, start=1):
            code = definition["code"]
            suffix = definition["table_suffix"]
            _report(
                progress_callback,
                f"[{code}] กำลังตรวจสอบ schema v{STANDARD_VERSION}",
                index - 1,
                total,
            )

            if code == "PERSON":
                _ensure_person_schema(
                    district_cursor if create_on_district else None,
                    host_cursor if create_on_hostatom else None,
                )
                district_table = "org_person"
                if create_on_district:
                    _validate_table(
                        district_cursor,
                        district_table,
                        {
                            "columns": [
                                {"name": name} for name in (
                                    "pcucodeperson", "pid", "hcode", "xgis", "ygis"
                                )
                            ],
                            "primary_keys": ["pcucodeperson", "pid"],
                        },
                    )
                if create_on_hostatom:
                    for table in ("store_person", "real_person"):
                        if not _table_exists(host_cursor, table):
                            raise ValueError(
                                f"ไม่พบ {table}; ระบบไม่สร้าง Person GIS schema ทดแทน"
                            )
                procedure_created = False
            else:
                district_table = "org_" + suffix
                if create_on_district:
                    _create_district_table(district_cursor, definition)
                    district_connection.commit()
                if create_on_hostatom:
                    staging, real = _create_host_tables(host_cursor, definition)
                    procedure_created = _ensure_host_procedure(
                        host_cursor, definition
                    )
                    host_connection.commit()
                else:
                    staging, real = "store_" + suffix, "real_" + suffix
                    procedure_created = False

            district_exists = _table_exists(district_cursor, district_table)
            registered = False
            if district_exists:
                registered = _insert_mapping(district_cursor, definition)
                district_connection.commit()
            results.append({
                "code": code,
                "district_table": district_table,
                "district_exists": district_exists,
                "mapping_inserted": registered,
                "procedure_created": procedure_created,
            })
            _report(
                progress_callback,
                f"[{code}] เสร็จสิ้น "
                f"(district={'พร้อม' if district_exists else 'ไม่ได้สร้าง'}, "
                f"mapping={'เพิ่มใหม่' if registered else 'คงของเดิม/ยังไม่พร้อม'})",
                index,
                total,
            )
        return {
            "standard_version": STANDARD_VERSION,
            "processed": len(results),
            "results": results,
        }
    except Exception:
        district_connection.rollback()
        if host_connection is not None:
            host_connection.rollback()
        raise
    finally:
        district_cursor.close()
        if host_cursor is not None:
            host_cursor.close()
        district_connection.close()
        if host_connection is not None:
            host_connection.close()
