"""Import standard 43-file exports into the district database."""

import csv
import io
import re
import zipfile
from datetime import datetime
from decimal import Decimal, InvalidOperation
from pathlib import Path, PurePosixPath

from mysql.connector import Error as MySQLError

from sync_engine import get_district_connection, _validate_dynamic_identifier
from f43_standard_registry import F43_BY_CODE, F43_FILES


_ENCODINGS = ("utf-8-sig", "utf-8", "cp874", "tis-620")
_HEADER_ALIASES = {
    "HOSPCODE": ("hospcode", "pcucodeperson"),
    "PID": ("pid",),
    "CID": ("cid", "idcard"),
    "PRENAME": ("prename", "titlecode"),
    "NAME": ("fname", "name"),
    "LNAME": ("lname",),
    "HID": ("hid", "hcode"),
    "MSTATUS": ("mstatus", "marystatus"),
    "OCCUPATION_OLD": ("occupation_old",),
    "OCCUPATION_NEW": ("occupation_new", "occupa"),
    "NATION": ("nation",),
    "ABOGROUP": ("abogroup", "bloodgroup"),
    "TYPEAREA": ("typelive",),
    "DISCHARGE": ("dischargetype",),
    "DDISCHARGE": ("dischargedate",),
    "D_UPDATE": ("d_update",),
    "LONGITUDE": ("xgis",),
    "LATITUDE": ("ygis",),
}


class F43ImportPartialError(RuntimeError):
    def __init__(self, cause, partial_result):
        super().__init__(str(cause))
        self.partial_result = partial_result


def _decode(data):
    errors = []
    for encoding in _ENCODINGS:
        try:
            return data.decode(encoding), encoding
        except UnicodeDecodeError as error:
            errors.append(error)
    raise ValueError("ไม่สามารถตรวจจับ Encoding ของไฟล์ได้") from errors[-1]


def _parse_delimited(data):
    text, encoding = _decode(data)
    sample_lines = [line for line in text.splitlines() if line.strip()]
    if not sample_lines:
        raise ValueError("ไฟล์ไม่มีข้อมูล")
    first_line = sample_lines[0]
    delimiter = "|" if first_line.count("|") >= first_line.count(",") else ","
    reader = csv.reader(io.StringIO(text, newline=""), delimiter=delimiter)
    headers = [str(value).strip().lstrip("\ufeff") for value in next(reader)]
    if not headers or any(not header for header in headers):
        raise ValueError("ไม่พบชื่อคอลัมน์ที่ถูกต้องในแถวแรก")
    if len({header.casefold() for header in headers}) != len(headers):
        raise ValueError("ไฟล์มีชื่อคอลัมน์ซ้ำ")

    rows = []
    for row_number, values in enumerate(reader, start=2):
        if not values or not any(value.strip() for value in values):
            continue
        if len(values) != len(headers):
            raise ValueError(
                f"จำนวนข้อมูลแถวที่ {row_number} ไม่ตรงกับจำนวนคอลัมน์ "
                f"({len(values)} แทน {len(headers)})"
            )
        rows.append(dict(zip(headers, (value.strip() for value in values))))
    return headers, rows, encoding, delimiter


def _normalized_header(value):
    return re.sub(r"[^a-z0-9]", "", str(value).casefold())


def _canonical_standard_column(name):
    normalized = _normalized_header(name)
    for standard_name, aliases in _HEADER_ALIASES.items():
        if normalized == _normalized_header(standard_name) or normalized in {
            _normalized_header(alias) for alias in aliases
        }:
            return _normalized_header(standard_name)
    return normalized


def _standard_primary_key_error(mapping, destination_columns):
    code = str(mapping.get("task_code") or "").strip().upper()
    definition = next(
        (item for item in F43_FILES if item["code"] == code), None
    )
    if definition is None:
        return None

    expected = {_normalized_header(name) for name in definition["primary_keys"]}
    actual = {
        _canonical_standard_column(name)
        for name, metadata in destination_columns.items()
        if metadata["key"] == "PRI"
    }
    if actual == expected:
        return None
    return (
        f"Primary Key ของตารางไม่ตรงมาตรฐาน {code}: "
        f"ต้องเป็น {', '.join(sorted(expected))}; "
        f"พบ {', '.join(sorted(actual)) or 'ไม่มี Primary Key'}"
    )


def _table_columns(connection, table):
    table = _validate_dynamic_identifier(table, "district_table")
    cursor = connection.cursor()
    try:
        cursor.execute(f"DESCRIBE `{table}`")
        return [
            {
                "name": row[0],
                "type": row[1],
                "nullable": str(row[2]).upper() == "YES",
                "key": row[3],
                "default": row[4],
                "extra": row[5],
            }
            for row in cursor.fetchall()
        ]
    finally:
        cursor.close()


def _map_header(header, destination_names):
    destination_by_normalized = {
        _normalized_header(name): name for name in destination_names
    }
    normalized = _normalized_header(header)
    candidates = _HEADER_ALIASES.get(str(header).strip().upper(), ())
    for candidate in candidates:
        found = destination_by_normalized.get(_normalized_header(candidate))
        if found:
            return found
    return destination_by_normalized.get(normalized)


def _is_temporal_column(destination, mysql_type):
    normalized = _normalized_header(destination)
    type_name = str(mysql_type or "").casefold().split("(", 1)[0]
    return (
        type_name in ("date", "datetime", "timestamp")
        or normalized in ("birth", "bdate", "d_update")
        or "date" in normalized
        or "datetime" in normalized
    )


def _convert_value(value, destination, mysql_type=None):
    value = value.strip() if isinstance(value, str) else value
    if value in ("", None):
        return None

    column = destination.casefold()
    temporal = _is_temporal_column(destination, mysql_type)
    if temporal and value in ("00000000", "00000000000000"):
        return None
    type_name = str(mysql_type or "").casefold().split("(", 1)[0].split()
    type_name = type_name[0] if type_name else ""
    wants_datetime = (
        type_name in ("datetime", "timestamp")
        or "datetime" in _normalized_header(destination)
        or column == "d_update"
    )
    if temporal and isinstance(value, str):
        try:
            if re.fullmatch(r"\d{8}", value):
                parsed = datetime.strptime(value, "%Y%m%d")
            elif re.fullmatch(r"\d{14}", value):
                parsed = datetime.strptime(value, "%Y%m%d%H%M%S")
            else:
                parsed = datetime.fromisoformat(value)
        except ValueError as error:
            raise ValueError(
                f"รูปแบบวันที่ในคอลัมน์ {destination} ไม่ถูกต้อง"
            ) from error
        if type_name in (
            "char", "varchar", "tinytext", "text", "mediumtext", "longtext"
        ):
            return value
        if not wants_datetime:
            return parsed.date()
        return parsed
    return value


def _prepare_rows(headers, rows, destination_columns, validation_issues=None):
    source_to_destination = []
    used = set()
    for header in headers:
        destination = _map_header(header, destination_columns)
        if destination is None:
            continue
        if destination.casefold() in used:
            raise ValueError(f"หลายคอลัมน์ต้นทางถูกจับคู่กับ {destination}")
        source_to_destination.append((header, destination))
        used.add(destination.casefold())

    if not source_to_destination:
        raise ValueError("ไม่พบคอลัมน์ 43 แฟ้มที่ตรงกับตารางปลายทาง")

    primary_keys = {
        name.casefold()
        for name, metadata in destination_columns.items()
        if metadata["key"] == "PRI"
    }
    included = {destination.casefold() for _, destination in source_to_destination}
    if primary_keys and not primary_keys.issubset(included):
        missing = sorted(primary_keys - included)
        raise ValueError(
            "ไฟล์ขาดคอลัมน์ Primary Key ที่จำเป็น: " + ", ".join(missing)
        )
    if not primary_keys:
        raise ValueError("ตารางปลายทางไม่มี Primary Key สำหรับ Upsert")

    converted_rows = []
    for row_index, row in enumerate(rows):
        row_number = row_index + 2
        converted = []
        for source, destination in source_to_destination:
            try:
                converted.append(_convert_value(
                    row.get(source),
                    destination,
                    destination_columns[destination]["type"],
                ))
            except ValueError as error:
                if validation_issues is None:
                    raise ValueError(f"แถว {row_number}: {error}") from error
                validation_issues.append({
                    "row_index": row_index,
                    "column": destination,
                    "source_column": source,
                    "kind": "value",
                    "message": f"แถวข้อมูล {row_index + 1}: {error}",
                })
                converted.append(None)
        converted_rows.append(tuple(converted))
    return (
        [destination for _, destination in source_to_destination],
        converted_rows,
        [
            name for name in destination_columns
            if name.casefold() in primary_keys
        ],
    )


def _validate_mysql_value(value, column, mysql_type, row_number):
    type_text = str(mysql_type or "").casefold()
    type_name = type_text.split("(", 1)[0].split()[0]
    if value is None:
        return None

    integer_types = {
        "tinyint": (-128, 127),
        "smallint": (-32768, 32767),
        "mediumint": (-8388608, 8388607),
        "int": (-2147483648, 2147483647),
        "integer": (-2147483648, 2147483647),
        "bigint": (-9223372036854775808, 9223372036854775807),
        "year": (0, 2155),
    }
    if type_name in integer_types:
        try:
            number = int(str(value))
        except (TypeError, ValueError):
            return f"แถวข้อมูล {row_number}: {column} ต้องเป็นจำนวนเต็ม"
        minimum, maximum = integer_types[type_name]
        if "unsigned" in type_text:
            minimum = 0
            maximum = (1 << {
                "tinyint": 8,
                "smallint": 16,
                "mediumint": 24,
                "int": 32,
                "integer": 32,
                "bigint": 64,
                "year": 16,
            }[type_name]) - 1
        if not minimum <= number <= maximum:
            return f"แถวข้อมูล {row_number}: {column} เกินช่วง {mysql_type}"
        return None

    if type_name in ("decimal", "numeric", "float", "double", "real"):
        try:
            number = Decimal(str(value))
        except (InvalidOperation, TypeError, ValueError):
            return f"แถวข้อมูล {row_number}: {column} ต้องเป็นตัวเลข"
        if not number.is_finite():
            return f"แถวข้อมูล {row_number}: {column} ต้องเป็นตัวเลขที่มีค่าจำกัด"
        precision = re.search(r"\((\d+)(?:\s*,\s*(\d+))?\)", type_text)
        if precision and type_name in ("decimal", "numeric"):
            total_digits = int(precision.group(1))
            scale = int(precision.group(2) or 0)
            normalized = number.normalize().as_tuple()
            fractional_digits = max(-normalized.exponent, 0)
            integer_digits = max(len(normalized.digits) + normalized.exponent, 0)
            if (
                fractional_digits > scale
                or integer_digits > total_digits - scale
            ):
                return f"แถวข้อมูล {row_number}: {column} เกิน precision ของ {mysql_type}"
        return None

    length = re.match(r"(?:var)?char\((\d+)\)", type_text)
    if length and len(str(value)) > int(length.group(1)):
        return (
            f"แถวข้อมูล {row_number}: {column} ยาวเกิน "
            f"{length.group(1)} ตัวอักษร"
        )
    return None


def _validate_standard_storage(mapping, headers, rows, columns):
    code = str(mapping.get("task_code") or "").strip().upper()
    definition = F43_BY_CODE.get(code)
    if definition is None:
        return
    standard_columns = {
        _normalized_header(column["source_name"]): column
        for column in definition["columns"]
    }
    missing = [
        header for header in headers
        if _normalized_header(header) in standard_columns
        and _map_header(header, columns) is None
    ]
    if missing:
        raise ValueError(
            f"{code}: ตารางปลายทางไม่มีคอลัมน์สำหรับ {', '.join(missing)} "
            "ตามมาตรฐาน v2.4; ต้องปรับโครงสร้างก่อนนำเข้า"
        )
    for header in headers:
        standard_column = standard_columns.get(_normalized_header(header))
        if not standard_column:
            continue
        destination = _map_header(header, columns)
        metadata = columns[destination]
        mysql_type = str(metadata["type"]).casefold().split("(", 1)[0].split()[0]
        is_identifier = standard_column["source_name"].upper() == "CID"
        if standard_column["standard_type"] != "C" and not is_identifier:
            continue
        if mysql_type in {"decimal", "numeric", "float", "double", "real"}:
            raise ValueError(
                f"{code}: {header} ไม่สามารถเก็บใน {metadata['type']} "
                "โดยรักษาค่าเดิมได้; ต้องปรับชนิดคอลัมน์ก่อนนำเข้า"
            )
        if mysql_type not in {
            "tinyint", "smallint", "mediumint", "int", "integer", "bigint"
        }:
            continue
        for index, row in enumerate(rows, start=1):
            value = str(row.get(header) or "").strip()
            if not value:
                continue
            if (
                not re.fullmatch(r"(?:0|[1-9][0-9]*)", value)
                or _validate_mysql_value(value, header, metadata["type"], index)
            ):
                raise ValueError(
                    f"{code} แถวข้อมูล {index}: {header} ไม่สามารถเก็บใน "
                    f"{metadata['type']} โดยรักษาค่าเดิมได้; "
                    f"ต้องตรวจและปรับชนิด {header} ก่อนนำเข้า"
                )


def _normalize_import_rows(headers, rows, destination_columns):
    source_columns = []
    for source in headers:
        destination = _map_header(source, destination_columns)
        if destination:
            source_columns.append((source, destination))
    corrections = []
    integer_types = {
        "tinyint", "smallint", "mediumint", "int", "integer", "bigint", "year"
    }
    decimal_types = {"decimal", "numeric", "float", "double", "real"}

    for row_index, row in enumerate(rows):
        for source, destination in source_columns:
            original = row.get(source)
            if not isinstance(original, str):
                continue
            value = original.strip()
            if value and _is_temporal_column(
                destination, destination_columns[destination]["type"]
            ):
                try:
                    converted = _convert_value(
                        value,
                        destination,
                        destination_columns[destination]["type"],
                    )
                except ValueError:
                    converted = value
                if isinstance(converted, datetime):
                    value = converted.strftime("%Y-%m-%d %H:%M:%S")
                elif hasattr(converted, "isoformat"):
                    value = converted.isoformat()
            else:
                type_name = (
                    str(destination_columns[destination]["type"] or "")
                    .casefold()
                    .split("(", 1)[0]
                    .split()[0]
                )
                if value and type_name in (integer_types | decimal_types):
                    try:
                        number = Decimal(value)
                    except (InvalidOperation, TypeError, ValueError):
                        number = None
                    if number is not None and number.is_finite():
                        if type_name in integer_types and number == number.to_integral_value():
                            value = str(int(number))
                        elif type_name in decimal_types:
                            value = format(number.normalize(), "f")

            if value != original:
                row[source] = value
                corrections.append({
                    "row_index": row_index,
                    "source_column": source,
                    "old_value": original,
                    "new_value": value,
                })
    return corrections


def _validate_converted_rows(
    values, insert_columns, destination_columns, conversion_issues=()
):
    errors = []
    error_count = 0
    invalid_row_indexes = set()
    invalid_cells = {
        (issue["row_index"], issue["column"])
        for issue in conversion_issues
    }

    def add_error(message, row_index=None, column=None, kind="value"):
        nonlocal error_count
        error_count += 1
        if row_index is not None:
            invalid_row_indexes.add(row_index)
        if len(errors) < 20:
            errors.append({
                "row_index": row_index,
                "column": column,
                "source_column": None,
                "kind": kind,
                "message": message,
            })

    included = {column.casefold() for column in insert_columns}
    for name, metadata in destination_columns.items():
        if (
            name.casefold() not in included
            and not metadata["nullable"]
            and metadata["default"] is None
            and "auto_increment" not in str(metadata["extra"]).casefold()
        ):
            add_error(
                f"ไฟล์ขาดคอลัมน์ที่จำเป็น {name}",
                column=name,
                kind="structure",
            )

    for row_index, row in enumerate(values):
        row_number = row_index + 2
        for column, value in zip(insert_columns, row):
            metadata = destination_columns[column]
            if value is None:
                if (row_index, column) in invalid_cells:
                    continue
                if not metadata["nullable"]:
                    label = (
                        f"Primary Key {column}"
                        if metadata["key"] == "PRI"
                        else column
                    )
                    add_error(
                        f"แถวข้อมูล {row_index + 1}: {label} ว่าง",
                        row_index=row_index,
                        column=column,
                    )
                continue
            error = _validate_mysql_value(
                value, column, metadata["type"], row_number
            )
            if error:
                add_error(error, row_index=row_index, column=column)
    if error_count > len(errors):
        errors.append({
            "row_index": None,
            "column": None,
            "source_column": None,
            "kind": "summary",
            "message": (
                f"และพบข้อผิดพลาดเพิ่มเติม {error_count - len(errors)} รายการ"
            ),
        })
    return errors, invalid_row_indexes


def _matches_filename(path, expected):
    return Path(path).stem.casefold() == Path(str(expected)).stem.casefold()


def _active_file_mappings(mappings):
    return [
        mapping for mapping in mappings
        if bool(mapping.get("is_active"))
        and str(mapping.get("f43_filename") or "").strip()
    ]


def scan_import_files(file_paths, mappings):
    """Read selected archives/files in memory and return matching import entries."""
    entries = []
    supported = _active_file_mappings(mappings)
    if not supported:
        raise ValueError("ไม่พบ Mapping ที่เปิดใช้งานและกำหนด f43_filename")

    for source_path in file_paths:
        path = Path(source_path)
        suffix = path.suffix.casefold()
        try:
            source_data = path.read_bytes()
            candidates = []
            if suffix == ".zip":
                with zipfile.ZipFile(io.BytesIO(source_data)) as archive:
                    members = [
                        name for name in archive.namelist()
                        if not name.endswith("/")
                        and Path(name).suffix.casefold() in (".txt", ".csv")
                    ]
                    for member in members:
                        member_data = archive.read(member)
                        candidates.append((member, member_data))
            elif suffix in (".txt", ".csv"):
                candidates.append((path.name, source_data))
            else:
                continue

            for member, data in candidates:
                for mapping in supported:
                    expected = str(mapping["f43_filename"]).strip()
                    if not _matches_filename(member, expected):
                        continue
                    headers, rows, encoding, delimiter = _parse_delimited(data)
                    hospital_column = next(
                        (
                            header for header in headers
                            if header.strip().upper() == "HOSPCODE"
                        ),
                        None,
                    )
                    hospcodes = sorted({
                        row[hospital_column] for row in rows
                        if hospital_column and row.get(hospital_column)
                    })
                    home_data = None
                    if suffix == ".zip" and str(mapping.get("task_code", "")).upper() == "PERSON":
                        homes = [
                            (name, content) for name, content in candidates
                            if _matches_filename(name, "HOME.txt")
                        ]
                        same_folder = [
                            item for item in homes
                            if PurePosixPath(item[0]).parent == PurePosixPath(member).parent
                        ]
                        people = [
                            name for name, _ in candidates
                            if _matches_filename(name, expected)
                        ]
                        if homes and not same_folder and len(people) > 1:
                            raise ValueError(
                                f"{member}: ZIP มี PERSON หลายไฟล์ แต่ไม่พบ HOME "
                                "ในโฟลเดอร์เดียวกัน"
                            )
                        matches = same_folder or homes
                        if len(matches) > 1:
                            raise ValueError(
                                f"{member}: พบ HOME หลายไฟล์ที่จับคู่ไม่ได้แน่ชัด; "
                                "แยกไฟล์ HOME ให้อยู่โฟลเดอร์เดียวกับ PERSON"
                            )
                        if matches:
                            home_data = matches[0][1]
                    entries.append({
                        "source_path": str(path),
                        "member": member,
                        "display_name": f"{path.name} → {member}" if suffix == ".zip" else path.name,
                        "mapping": mapping,
                        "headers": headers,
                        "rows": rows,
                        "record_count": len(rows),
                        "hospcodes": hospcodes,
                        "encoding": encoding,
                        "delimiter": delimiter,
                        "home_data": home_data,
                        "checked": True,
                        "status": "พร้อมนำเข้า",
                    })
        except (OSError, zipfile.BadZipFile, ValueError, UnicodeError) as error:
            entries.append({
                "source_path": str(path),
                "member": "",
                "display_name": path.name,
                "mapping": None,
                "headers": [],
                "rows": [],
                "record_count": 0,
                "hospcodes": [],
                "home_data": None,
                "checked": False,
                "status": f"อ่านไม่ได้: {error}",
                "error": str(error),
            })

    matched_paths = {
        (entry["source_path"], entry["member"])
        for entry in entries if entry.get("mapping")
    }
    if not matched_paths and not any(entry.get("error") for entry in entries):
        raise ValueError("ไม่พบแฟ้มที่ตรงกับ f43_filename ในไฟล์ที่เลือก")
    return entries


def validate_import_entries(district_db, entries, log_callback=None):
    """Validate parsed files against destination schemas without writing data."""
    connection = get_district_connection(district_db)

    def report(message):
        if log_callback:
            log_callback(message)

    try:
        for entry in entries:
            entry["validation_ok"] = False
            entry["validation_issues"] = []
            entry["auto_corrections"] = []
            entry["invalid_row_indexes"] = []
            entry["valid_row_indexes"] = []
            if not entry.get("mapping") or entry.get("error"):
                entry["checked"] = False
                continue

            mapping = entry["mapping"]
            issues = []
            try:
                table = _validate_dynamic_identifier(
                    mapping.get(
                        "district_table", mapping.get("local_source_table")
                    ),
                    "district_table",
                )
                table_metadata = _table_columns(connection, table)
                table_columns = {item["name"]: item for item in table_metadata}
                key_error = _standard_primary_key_error(mapping, table_columns)
                if key_error:
                    issues.append({
                        "row_index": None,
                        "column": None,
                        "source_column": None,
                        "kind": "schema",
                        "message": key_error,
                    })
                if not entry.get("rows"):
                    issues.append({
                        "row_index": None,
                        "column": None,
                        "source_column": None,
                        "kind": "structure",
                        "message": "ไฟล์ไม่มีแถวข้อมูล",
                    })
                else:
                    _validate_standard_storage(
                        mapping, entry["headers"], entry["rows"], table_columns
                    )
                    corrections = _normalize_import_rows(
                        entry["headers"], entry["rows"], table_columns
                    )
                    entry["auto_corrections"] = corrections
                    conversion_issues = []
                    try:
                        insert_columns, values, _ = _prepare_rows(
                            entry["headers"],
                            entry["rows"],
                            table_columns,
                            validation_issues=conversion_issues,
                        )
                        source_by_destination = {}
                        for source in entry["headers"]:
                            destination = _map_header(source, table_columns)
                            if destination:
                                source_by_destination[
                                    destination.casefold()
                                ] = source
                        for issue in conversion_issues:
                            issue["source_column"] = source_by_destination.get(
                                issue["column"].casefold()
                            )
                        issues.extend(conversion_issues)
                        row_issues, invalid_row_indexes = _validate_converted_rows(
                            values,
                            insert_columns,
                            table_columns,
                            conversion_issues,
                        )
                        invalid_row_indexes.update(
                            issue["row_index"]
                            for issue in conversion_issues
                            if issue.get("row_index") is not None
                        )
                        for issue in row_issues:
                            if issue["column"]:
                                issue["source_column"] = source_by_destination.get(
                                    issue["column"].casefold()
                                )
                        issues.extend(row_issues)
                        entry["invalid_row_indexes"] = sorted(
                            invalid_row_indexes
                        )
                        entry["valid_row_indexes"] = [
                            row_index
                            for row_index in range(len(entry["rows"]))
                            if row_index not in invalid_row_indexes
                        ]
                    except (TypeError, ValueError) as error:
                        issues.append({
                            "row_index": None,
                            "column": None,
                            "source_column": None,
                            "kind": "structure",
                            "message": str(error),
                        })
                        entry["valid_row_indexes"] = []
                if entry.get("home_data"):
                    try:
                        _home_updates(entry["home_data"], table, table_columns)
                    except (TypeError, ValueError) as error:
                        issues.append({
                            "row_index": None,
                            "column": None,
                            "source_column": None,
                            "kind": "structure",
                            "message": str(error),
                        })
            except (MySQLError, TypeError, ValueError) as error:
                issues.append({
                    "row_index": None,
                    "column": None,
                    "source_column": None,
                    "kind": "schema",
                    "message": str(error),
                })

            entry["validation_issues"] = issues
            entry["validation_errors"] = [
                issue["message"] for issue in issues
            ]
            blocking_issues = [
                issue for issue in issues
                if issue.get("kind") not in ("value", "summary")
            ]
            if entry.get("rows") and not entry["valid_row_indexes"]:
                no_valid_rows_issue = {
                    "row_index": None,
                    "column": None,
                    "source_column": None,
                    "kind": "structure",
                    "message": "ไม่มีแถวที่ผ่านการตรวจสอบให้นำเข้า",
                }
                issues.append(no_valid_rows_issue)
                entry["validation_errors"].append(no_valid_rows_issue["message"])
                blocking_issues.append(no_valid_rows_issue)
            entry["skipped_rows"] = len(entry["invalid_row_indexes"])
            entry["validation_issues"] = issues
            entry["validation_ok"] = not blocking_issues
            if not entry["validation_ok"]:
                entry["checked"] = False
                shown_errors = entry["validation_errors"][:5]
                if len(issues) > len(shown_errors):
                    shown_errors.append(
                        f"และข้อผิดพลาดอีก {len(issues) - len(shown_errors)} รายการ"
                    )
                entry["status"] = "ตรวจไม่ผ่าน: " + " | ".join(shown_errors)
                report(f"{entry['display_name']}: {entry['status']}")
            elif entry["skipped_rows"] or entry["auto_corrections"]:
                entry["status"] = (
                    f"ผ่านหลังปรับข้อมูลอัตโนมัติ {len(entry['auto_corrections'])} จุด; "
                    f"ข้าม {entry['skipped_rows']} แถวที่ยังไม่ผ่าน"
                )
                report(
                    f"{entry['display_name']}: ปรับรูปแบบอัตโนมัติ "
                    f"{len(entry['auto_corrections'])} จุด; ข้าม "
                    f"{entry['skipped_rows']} แถวที่ไม่ผ่าน (ไม่เดาค่าข้อมูล)"
                )
            else:
                entry["status"] = "ผ่านการตรวจสอบ พร้อมนำเข้า"
                report(
                    f"{entry['display_name']}: ผ่านการตรวจสอบ "
                    f"{len(entry['rows'])} แถว (ไม่มีการเขียนข้อมูล)"
                )
    finally:
        connection.close()

    return entries


def _valid_coordinate(value):
    if value is None:
        return False
    text = str(value).strip()
    if not text:
        return False
    try:
        return float(text) != 0
    except ValueError:
        return False


def _home_updates(data, table, columns):
    headers, rows = _parse_delimited(data)[:2]
    header_lookup = {header.strip().upper(): header for header in headers}
    required = ("HOSPCODE", "HID", "LONGITUDE", "LATITUDE")
    if any(name not in header_lookup for name in required):
        raise ValueError("HOME.txt ต้องมี HOSPCODE, HID, LONGITUDE และ LATITUDE")

    destination_by_normalized = {
        _normalized_header(name): name for name in columns
    }
    hospital_column = (
        destination_by_normalized.get("hospcode")
        or destination_by_normalized.get("pcucodeperson")
    )
    house_column = destination_by_normalized.get("hid") or destination_by_normalized.get("hcode")
    longitude_column = destination_by_normalized.get("xgis")
    latitude_column = destination_by_normalized.get("ygis")
    if not all((hospital_column, house_column, longitude_column, latitude_column)):
        raise ValueError(
            f"ตาราง {table} ต้องมีคอลัมน์ hospcode/pcucodeperson, "
            "hid/hcode, xgis และ ygis เพื่ออัปเดตพิกัด"
        )

    keyed_updates = {}
    for row in rows:
        hospcode = row[header_lookup["HOSPCODE"]].strip()
        hid = row[header_lookup["HID"]].strip()
        longitude = row[header_lookup["LONGITUDE"]].strip()
        latitude = row[header_lookup["LATITUDE"]].strip()
        if (
            hospcode and hid
            and _valid_coordinate(longitude)
            and _valid_coordinate(latitude)
        ):
            keyed_updates[(hospcode, hid)] = (longitude, latitude)
    return (
        hospital_column,
        house_column,
        longitude_column,
        latitude_column,
        keyed_updates,
    )


def import_selected_files(district_db, entries, batch_size=500, log_callback=None):
    """Upsert selected file entries to their mapped district tables."""
    selected = [
        entry for entry in entries
        if entry.get("checked") and entry.get("mapping") and not entry.get("error")
    ]
    if not selected:
        raise ValueError("กรุณาเลือกแฟ้มที่พร้อมนำเข้า")
    if int(batch_size) <= 0:
        raise ValueError("batch_size ต้องมากกว่า 0")

    def report(message):
        if log_callback:
            log_callback(message)

    total_imported = 0
    total_homes_updated = 0
    total_skipped_rows = 0
    failed_files = []
    key_sets = []
    files = []
    for entry in selected:
        mapping = entry["mapping"]
        entry["imported_keys"] = []
        entry["imported_key_columns"] = []
        entry["status"] = "รอนำเข้า"
        files.append({
            "display_name": entry.get("display_name", ""),
            "task_code": mapping.get("task_code", ""),
            "table": mapping.get("district_table", mapping.get("local_source_table", "")),
            "total_rows": len(entry["rows"]),
            "imported": 0,
            "skipped_rows": 0,
            "homes_updated": 0,
            "status": "pending",
            "error": None,
        })

    def result():
        return {
            "imported": total_imported,
            "homes_updated": total_homes_updated,
            "skipped_rows": total_skipped_rows,
            "failed_files": failed_files,
            "key_sets": key_sets,
            "files": files,
        }

    connection = get_district_connection(district_db)
    current_file = None
    commit_attempted = False
    try:
        for entry, current_file in zip(selected, files):
            commit_attempted = False
            entry["skipped_rows"] = 0
            mapping = entry["mapping"]
            table = _validate_dynamic_identifier(
                mapping.get("district_table", mapping.get("local_source_table")),
                "district_table",
            )
            table_metadata = _table_columns(connection, table)
            table_columns = {item["name"]: item for item in table_metadata}
            _validate_standard_storage(
                mapping, entry["headers"], entry["rows"], table_columns
            )
            source_row_indexes = (
                list(entry["valid_row_indexes"])
                if "valid_row_indexes" in entry
                else list(range(len(entry["rows"])))
            )
            import_rows = [entry["rows"][index] for index in source_row_indexes]
            insert_columns, values, primary_key_columns = _prepare_rows(
                entry["headers"], import_rows, table_columns
            )
            auto_skipped_rows = len(entry["rows"]) - len(import_rows)
            if auto_skipped_rows:
                total_skipped_rows += auto_skipped_rows
                entry["skipped_rows"] = auto_skipped_rows
                current_file["skipped_rows"] = auto_skipped_rows
                row_numbers = [
                    str(row_index + 1)
                    for row_index in entry.get("invalid_row_indexes", [])
                ]
                detail = ", ".join(row_numbers[:10])
                if len(row_numbers) > 10:
                    detail += ", ..."
                report(
                    f"{entry['display_name']}: ข้าม {auto_skipped_rows} "
                    f"แถวที่ยังไม่ผ่านการตรวจสอบ "
                    f"(แถวข้อมูล: {detail or 'ไม่ระบุ'})"
                )
            key_indexes = [
                insert_columns.index(column) for column in primary_key_columns
            ]
            valid_values = []
            skipped_rows = []
            for source_row_index, row in zip(source_row_indexes, values):
                row_number = source_row_index + 1
                missing_keys = [
                    column for column, index in zip(primary_key_columns, key_indexes)
                    if row[index] is None
                ]
                if missing_keys:
                    skipped_rows.append((row_number, missing_keys))
                else:
                    valid_values.append(row)

            if skipped_rows:
                total_skipped_rows += len(skipped_rows)
                entry["skipped_rows"] = (
                    entry.get("skipped_rows", 0) + len(skipped_rows)
                )
                current_file["skipped_rows"] = entry["skipped_rows"]
                details = "; ".join(
                    f"{row_number} ({', '.join(columns)})"
                    for row_number, columns in skipped_rows[:10]
                )
                if len(skipped_rows) > 10:
                    details += "; ..."
                report(
                    f"{entry['display_name']}: ข้าม {len(skipped_rows)} "
                    "แถวที่ Primary Key ว่าง — "
                    f"แถวข้อมูลและคอลัมน์: {details}"
                )

            if not valid_values:
                if auto_skipped_rows and not skipped_rows:
                    error = (
                        f"ไฟล์ {entry['display_name']} ไม่มีแถวที่ผ่าน "
                        "การตรวจสอบให้นำเข้า"
                    )
                else:
                    error = (
                        f"ไฟล์ {entry['display_name']} ไม่มีแถวที่มีค่า "
                        "Primary Key ครบ "
                        f"(พบแถวที่คีย์ว่าง {len(skipped_rows)} แถว)"
                    )
                entry["status"] = f"นำเข้าไม่ได้: {error}"
                entry["imported_keys"] = []
                current_file["status"] = "failed"
                current_file["error"] = error
                failed_files.append(entry["display_name"])
                report(f"ERROR: {error}")
                continue

            values = valid_values
            imported_keys = []
            seen_keys = set()
            for row in values:
                key = tuple(row[index] for index in key_indexes)
                if key not in seen_keys:
                    seen_keys.add(key)
                    imported_keys.append(key)
            quoted_columns = ", ".join(f"`{column}`" for column in insert_columns)
            placeholders = ", ".join(["%s"] * len(insert_columns))
            updates = []
            for column in insert_columns:
                quoted = f"`{column}`"
                if column.casefold() in ("xgis", "ygis"):
                    expression = (
                        f"COALESCE(NULLIF(NULLIF(VALUES({quoted}), 0), ''), {quoted})"
                    )
                else:
                    expression = f"VALUES({quoted})"
                updates.append(f"{quoted}={expression}")
            sql = (
                f"INSERT INTO `{table}` ({quoted_columns}) "
                f"VALUES ({placeholders}) ON DUPLICATE KEY UPDATE "
                + ", ".join(updates)
            )
            cursor = connection.cursor()
            updated = 0
            try:
                for offset in range(0, len(values), int(batch_size)):
                    cursor.executemany(sql, values[offset:offset + int(batch_size)])
                if entry.get("home_data"):
                    (
                        hospital_column,
                        house_column,
                        longitude_column,
                        latitude_column,
                        home_updates,
                    ) = _home_updates(entry["home_data"], table, table_columns)
                    home_sql = (
                        f"UPDATE `{table}` SET `{longitude_column}`=%s, "
                        f"`{latitude_column}`=%s WHERE `{hospital_column}`=%s "
                        f"AND `{house_column}`=%s"
                    )
                    home_values = [
                        (longitude, latitude, hospcode, hid)
                        for (hospcode, hid), (longitude, latitude)
                        in home_updates.items()
                    ]
                    for offset in range(0, len(home_values), int(batch_size)):
                        cursor.executemany(
                            home_sql, home_values[offset:offset + int(batch_size)]
                        )
                        updated += max(cursor.rowcount, 0)
                commit_attempted = True
                connection.commit()
                total_imported += len(values)
                total_homes_updated += updated
                entry["imported_keys"] = imported_keys
                entry["imported_key_columns"] = primary_key_columns
                current_file["status"] = "success"
                current_file["imported"] = len(values)
                current_file["homes_updated"] = updated
                key_sets.append({
                    "task_code": mapping.get("task_code"),
                    "table": table,
                    "columns": primary_key_columns,
                    "keys": imported_keys,
                })
                entry["status"] = f"นำเข้าสำเร็จ {len(values)} รายการ"
                if auto_skipped_rows:
                    entry["status"] += (
                        f" (ข้ามแถวไม่ผ่านการตรวจสอบ {auto_skipped_rows} แถว)"
                    )
                if skipped_rows:
                    entry["status"] += f" (ข้ามแถวคีย์ว่าง {len(skipped_rows)} แถว)"
            except Exception as error:
                try:
                    connection.rollback()
                except Exception as rollback_error:
                    raise RuntimeError(
                        f"{error}; rollback ไม่สำเร็จ: {rollback_error}"
                    ) from error
                raise
            finally:
                cursor.close()

            if entry.get("home_data"):
                report(
                    f"{Path(entry['display_name']).name}: อัปเดตพิกัด "
                    f"{updated} หลังคาเรือนจาก HOME.txt "
                    f"(จับคู่ {len(home_updates)} คีย์ HOSPCODE+HID)"
                )
            report(
                f"{entry['display_name']}: นำเข้า {len(values)} รายการ "
                f"ลง {table} สำเร็จ (Encoding {entry.get('encoding')})"
            )
    except Exception as error:
        if current_file is not None:
            if current_file["status"] == "pending":
                current_file["status"] = "unknown" if commit_attempted else "failed"
                current_file["error"] = str(error)
                failed_files.append(current_file["display_name"])
                entry["status"] = (
                    f"ไม่ยืนยันผล Commit: {error}" if commit_attempted
                    else f"นำเข้าไม่ได้: {error}"
                )
            if total_imported or current_file["status"] == "unknown":
                raise F43ImportPartialError(error, result()) from error
        raise
    finally:
        try:
            connection.close()
        except Exception as error:
            if total_imported or any(item["status"] == "unknown" for item in files):
                raise F43ImportPartialError(error, result()) from error
            raise

    if not total_imported and failed_files:
        raise ValueError(
            "ไม่มีแถวที่มี Primary Key ครบสำหรับนำเข้า: "
            + ", ".join(failed_files)
        )

    return result()
