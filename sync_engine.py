#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
sync_engine.py - โมดูลจัดการเชื่อมต่อฐานข้อมูล เช็กพอร์ต VPN และดึง-ส่งข้อมูลแบบ Batch Upsert
"""

import json
import hashlib
import logging
import os
import re
import socket
import sys
import threading
import time
import uuid
from datetime import datetime, timedelta
from concurrent.futures import ThreadPoolExecutor, as_completed

import mysql.connector
from mysql.connector import Error
from mysql.connector.constants import FieldType

from app_paths import get_app_dir, get_resource_path

CONFIG_FILE = os.path.join(get_app_dir(), "config.json")
SYNC_SNAPSHOT_TABLE = "app_sync_row_snapshot"
SYNC_BASELINE_TABLE = "app_sync_baseline"
SYNC_MODES = {"all", "new", "updated"}

# ตัวเลือกประหยัดแบนด์วิดท์สำหรับการซิงค์สองชั้น (JHCIS→District→Host DB)
SYNC_OPTION_MODES = {"incremental", "full"}
HOSPITAL_SCOPES = {"selected_only", "all"}
DEFAULT_INCREMENTAL_DAYS = 3
UPDATE_COLUMN_NAME = "d_update"
SYNCED_AT_COLUMN_NAME = "district_synced_at"

# Logging will be configured at runtime in main.py
# LOG_FILE is computed at runtime to ensure correct path in frozen executable
def get_log_file():
    return os.path.join(get_app_dir(), "sync.log")

def setup_logging():
    """Configure logging for the application. Call this once at startup."""
    log_file = get_log_file()
    # Remove any existing handlers
    root_logger = logging.getLogger()
    for handler in root_logger.handlers[:]:
        root_logger.removeHandler(handler)
        handler.close()
    
    # Create file handler with explicit UTF-8 encoding
    file_handler = logging.FileHandler(log_file, encoding="utf-8")
    file_handler.setLevel(logging.INFO)
    file_handler.setFormatter(logging.Formatter("%(asctime)s [%(levelname)s] %(message)s"))
    
    # Configure root logger
    root_logger.setLevel(logging.INFO)
    root_logger.addHandler(file_handler)
    
    # Also log to console if available (for debug builds)
    if sys.stdout is not None:
        console_handler = logging.StreamHandler(sys.stdout)
        console_handler.setLevel(logging.INFO)
        console_handler.setFormatter(logging.Formatter("%(asctime)s [%(levelname)s] %(message)s"))
        root_logger.addHandler(console_handler)


def _safe_console_print(msg, stream):
    """พิมพ์ข้อความลงคอนโซลแบบปลอดภัย ไม่พังเพราะ encoding ของเทอร์มินัล (เช่น cp874)"""
    if stream is None:
        return
    text = str(msg)
    encoding = getattr(stream, "encoding", None) or "utf-8"
    try:
        stream.write(text.encode(encoding, errors="replace").decode(encoding) + "\n")
    except (UnicodeError, ValueError, OSError):
        try:
            stream.write(text.encode(encoding, errors="backslashreplace").decode(encoding) + "\n")
        except (UnicodeError, ValueError, OSError):
            pass
    try:
        stream.flush()
    except (ValueError, OSError):
        pass


def log_info(msg):
    logging.info(msg)
    _safe_console_print(msg, sys.stdout)


def log_error(msg):
    logging.error(msg)
    _safe_console_print(msg, sys.stderr)


def _repair_hospital_name_encoding(name):
    prefix = "\u0e40\u0e18\u0e03\u0e40\u0e18"
    repeated_marker = "\u0e40\u0e18"
    if (
        not isinstance(name, str)
        or (
            not name.startswith(prefix)
            and name.count(repeated_marker) < 2
        )
    ):
        return name

    cp874_bytes = {}
    for byte_value in range(256):
        try:
            character = bytes((byte_value,)).decode("cp874")
        except UnicodeDecodeError:
            continue
        cp874_bytes.setdefault(character, byte_value)

    recovered_bytes = bytearray()
    for character in name:
        codepoint = ord(character)
        if 0x80 <= codepoint <= 0x9F:
            recovered_bytes.append(codepoint)
        elif character in cp874_bytes:
            recovered_bytes.append(cp874_bytes[character])
        else:
            return name

    try:
        recovered = recovered_bytes.decode("utf-8")
    except UnicodeDecodeError:
        return name
    if not any("\u0e00" <= character <= "\u0e7f" for character in recovered):
        return name
    if any(ord(character) < 0x20 or 0x7F <= ord(character) <= 0x9F for character in recovered):
        return name
    return recovered


def _repair_hospital_names(config):
    if not isinstance(config, dict):
        return config
    hospitals = config.get("hospitals", [])
    if isinstance(hospitals, list):
        for hospital in hospitals:
            if isinstance(hospital, dict):
                hospital["name"] = _repair_hospital_name_encoding(
                    hospital.get("name")
                )
    return config


def load_config():
    """อ่านการตั้งค่าจาก config.json (UTF-8)"""
    if not os.path.exists(CONFIG_FILE):
        template_path = get_resource_path("config.example.json")
        if not os.path.isfile(template_path):
            return {}
        try:
            with open(template_path, "r", encoding="utf-8") as template_file:
                config = json.load(template_file)
            with open(CONFIG_FILE, "x", encoding="utf-8") as config_file:
                json.dump(config, config_file, ensure_ascii=False, indent=2)
            return _repair_hospital_names(config)
        except FileExistsError:
            pass
        except (json.JSONDecodeError, OSError) as error:
            log_error(f"ไม่สามารถสร้าง config.json จากไฟล์ตัวอย่างได้: {error}")
            return {}
    try:
        with open(CONFIG_FILE, "r", encoding="utf-8") as f:
            return _repair_hospital_names(json.load(f))
    except (json.JSONDecodeError, OSError) as e:
        log_error(f"ไม่สามารถอ่าน config.json ได้: {str(e)}")
        return {}


def save_config(config):
    """บันทึกการตั้งค่าลง config.json (UTF-8, ไม่ escape ภาษาไทย)"""
    try:
        with open(CONFIG_FILE, "w", encoding="utf-8") as f:
            json.dump(config, f, ensure_ascii=False, indent=2)
        return True
    except OSError as e:
        log_error(f"ไม่สามารถบันทึก config.json ได้: {str(e)}")
        return False


def check_vpn_port(ip, port=3333, timeout=2):
    """
    ตรวจสอบว่าพอร์ต VPN (Radmin) ของ รพ.สต. เปิดอยู่หรือไม่
    ใช้ socket.create_connection timeout=2 วินาที
    """
    try:
        with socket.create_connection((ip, port), timeout=timeout):
            return True
    except (socket.timeout, OSError, ConnectionRefusedError):
        return False


def get_hospital_port(hospital):
    """Return and validate the client MySQL port; default to the VPN port."""
    port_value = hospital.get("port", 3333)
    if port_value in (None, ""):
        port_value = 3333
    try:
        port = int(port_value)
    except (TypeError, ValueError) as error:
        raise ValueError("Port ของ รพ.สต. ต้องเป็นตัวเลข") from error
    if not 1 <= port <= 65535:
        raise ValueError("Port ของ รพ.สต. ต้องอยู่ระหว่าง 1 ถึง 65535")
    return port


def get_jhcis_connection(hospital, jhcis_default):
    """
    สร้างการเชื่อมต่อ MySQL ของ JHCIS ผ่าน Radmin VPN
    """
    user = hospital.get("user")
    if not user:
        user = jhcis_default.get("user", "root")
    password = hospital.get(
        "password", jhcis_default.get("password", "")
    )
    database = hospital.get("database") or jhcis_default.get("database", "jhcisdb")
    return mysql.connector.connect(
        host=hospital["ip"],
        port=get_hospital_port(hospital),
        database=database,
        user=user,
        use_pure=True,
        charset="utf8mb4",
        password=password,
        connect_timeout=10,
        autocommit=True
    )


def get_hostatom_connection(hostatom_db):
    """
    สร้างการเชื่อมต่อ MySQL บน Host DB (Web Hosting)
    กำหนด connect_timeout=15 เพื่อรองรับความหน่วงของอินเทอร์เน็ต
    """
    return mysql.connector.connect(
        host=hostatom_db["host"],
        port=hostatom_db.get("port", 3306),
        database=hostatom_db["database"],
        user=hostatom_db["user"],
        use_pure=True,
        charset="utf8mb4",
        password=hostatom_db["password"],
        connect_timeout=15,
        autocommit=True
    )


def test_hostatom_connection(hostatom_db):
    """
    ทดสอบการเชื่อมต่อ Host DB และตรวจสอบว่ามีตาราง central_person อยู่หรือไม่
    คืนค่า (สำเร็จไหม, ข้อความแจ้ง)
    """
    try:
        conn = get_hostatom_connection(hostatom_db)
        cursor = conn.cursor()
        cursor.execute("SHOW TABLES LIKE 'central_person'")
        result = cursor.fetchone()
        cursor.close()
        conn.close()
        if result:
            return True, "การเชื่อมต่อสำเร็จ และพบตาราง central_person ในฐานข้อมูลแล้ว"
        else:
            return True, "การเชื่อมต่อสำเร็จ แต่ยังไม่พบตาราง central_person กรุณา Import table_setup_hostatom.sql ก่อน"
    except Error as e:
        return False, str(e)


def extract_person_from_jhcis(conn, last_sync=None):
    """
    ดึงข้อมูลจากตาราง person ของ JHCIS
    ฟิลด์: pcucodeperson, pid, cid, prename, fname, lname, sex, birth, typelive, dischargetype, d_update
    ถ้าใส่ last_sync (datetime) จะดึงเฉพาะแถวที่ d_update >= last_sync (โหมด Incremental)
    """
    cursor = conn.cursor(dictionary=True)
    sql = """
    SELECT 
        pcucodeperson,
        pid,
        cid,
        prename,
        fname,
        lname,
        sex,
        birth,
        typelive,
        dischargetype,
        d_update
    FROM person
    """
    if last_sync is not None:
        sql += " WHERE d_update >= %s"
    sql += "\n    ORDER BY d_update, pcucodeperson, pid"
    try:
        if last_sync is not None:
            cursor.execute(sql, (last_sync,))
        else:
            cursor.execute(sql)
        rows = cursor.fetchall()
    finally:
        cursor.close()
    return rows


def _fetch_jhcis_metadata(hospital, jhcis_default, query):
    connection = get_jhcis_connection(hospital, jhcis_default)
    cursor = None
    try:
        cursor = connection.cursor()
        cursor.execute(query)
        return cursor.fetchall()
    finally:
        try:
            if cursor is not None:
                cursor.close()
        finally:
            connection.close()


def get_jhcis_tables(hospital, jhcis_default):
    return [row[0] for row in _fetch_jhcis_metadata(
        hospital, jhcis_default, "SHOW TABLES"
    )]


def get_jhcis_table_columns(hospital, jhcis_default, table_name):
    if not isinstance(table_name, str) or not table_name:
        raise ValueError("กรุณาเลือกชื่อตาราง JHCIS")
    quoted_table = "`" + table_name.replace("`", "``") + "`"
    rows = _fetch_jhcis_metadata(
        hospital, jhcis_default, f"SHOW COLUMNS FROM {quoted_table}"
    )
    return [(row[0], row[1]) for row in rows]


def validate_read_only_select(query):
    if not isinstance(query, str) or not query.strip():
        raise ValueError("กรุณากรอก SQL สำหรับทดสอบ")

    index = 0
    while index < len(query):
        while index < len(query) and query[index].isspace():
            index += 1
        if query.startswith("/*", index):
            if query.startswith("/*!", index):
                raise ValueError("ไม่อนุญาต MySQL executable comments ใน SQL ทดสอบ")
            comment_end = query.find("*/", index + 2)
            if comment_end == -1:
                raise ValueError("SQL มี comment ที่ยังไม่ปิด")
            index = comment_end + 2
        elif query.startswith("#", index) or (
            query.startswith("--", index)
            and (index + 2 == len(query) or query[index + 2].isspace())
        ):
            line_end = query.find("\n", index)
            index = len(query) if line_end == -1 else line_end + 1
        else:
            break

    keyword = re.match(r"[A-Za-z]+", query[index:])
    if not keyword or keyword.group(0).upper() != "SELECT":
        raise ValueError("อนุญาตเฉพาะคำสั่ง SELECT สำหรับ Run SQL")
    quote = None
    line_comment = False
    block_comment = False
    statement_ended = False
    terminator_index = None
    visible_sql = []
    index = 0
    while index < len(query):
        char = query[index]
        next_char = query[index + 1] if index + 1 < len(query) else ""

        if line_comment:
            visible_sql.append(" ")
            if char in "\r\n":
                line_comment = False
        elif block_comment:
            visible_sql.append(" ")
            if char == "*" and next_char == "/":
                block_comment = False
                index += 1
        elif quote:
            visible_sql.append(" ")
            if char == "\\":
                index += 1
            elif char == quote:
                if next_char == quote:
                    index += 1
                else:
                    quote = None
        elif char in ("'", '"', "`"):
            if statement_ended and not char.isspace():
                raise ValueError("อนุญาต SQL ได้ครั้งละหนึ่งคำสั่ง")
            visible_sql.append(" ")
            quote = char
        elif query.startswith("/*!", index):
            raise ValueError("ไม่อนุญาต MySQL executable comments ใน SQL ทดสอบ")
        elif query.startswith("/*", index):
            visible_sql.append(" ")
            block_comment = True
            index += 1
        elif char == "#" or (
            char == "-"
            and next_char == "-"
            and (index + 2 == len(query) or query[index + 2].isspace())
        ):
            visible_sql.append(" ")
            line_comment = True
            if char == "-":
                index += 1
        elif char == ";":
            visible_sql.append(char)
            if statement_ended:
                raise ValueError("อนุญาต SQL ได้ครั้งละหนึ่งคำสั่ง")
            statement_ended = True
            terminator_index = index
        elif statement_ended and not char.isspace():
            raise ValueError("อนุญาต SQL ได้ครั้งละหนึ่งคำสั่ง")
        else:
            visible_sql.append(char)
        index += 1

    if re.search(
        r"\bINTO\s+(?:OUTFILE|DUMPFILE)\b",
        "".join(visible_sql),
        re.IGNORECASE
    ):
        raise ValueError("ไม่อนุญาต SELECT INTO OUTFILE/DUMPFILE")
    return query[:terminator_index].rstrip() if terminator_index is not None else query.rstrip()


def preview_person_sql(hospital, jhcis_default, query, max_rows=100):
    validate_read_only_select(query)
    if not isinstance(max_rows, int) or max_rows < 1:
        raise ValueError("จำนวนแถวตัวอย่างต้องมากกว่า 0")

    connection = get_jhcis_connection(hospital, jhcis_default)
    cursor = None
    try:
        cursor = connection.cursor()
        cursor.execute("START TRANSACTION READ ONLY")
        cursor.execute(query)
        if cursor.description is None:
            raise ValueError("SQL ต้องคืนผลลัพธ์เป็นชุดข้อมูล")
        columns = [description[0] for description in cursor.description]
        rows = cursor.fetchmany(max_rows + 1)
        truncated = len(rows) > max_rows
        while cursor.fetchmany(1000):
            pass
        return columns, rows[:max_rows], truncated
    finally:
        try:
            connection.rollback()
        finally:
            try:
                if cursor is not None:
                    cursor.close()
            finally:
                connection.close()


def inspect_jhcis_select_columns(hospital, jhcis_default, query):
    query = validate_read_only_select(query)
    connection = get_jhcis_connection(hospital, jhcis_default)
    cursor = None
    try:
        cursor = connection.cursor()
        cursor.execute("START TRANSACTION READ ONLY")
        cursor.execute(f"SELECT * FROM (\n{query}\n) AS _mapping_metadata LIMIT 0")
        if cursor.description is None:
            raise ValueError("SQL ต้องคืนผลลัพธ์เป็นชุดข้อมูล")
        columns = [
            {
                "name": description[0],
                "mysql_type": FieldType.get_info(description[1]),
                "column_size": description[3] or description[2],
            }
            for description in cursor.description
        ]
        cursor.fetchall()
        return columns
    finally:
        try:
            if connection is not None:
                try:
                    connection.rollback()
                except Error as error:
                    log_error(f"ยกเลิกการอ่าน Metadata จาก JHCIS ไม่สำเร็จ: {error}")
        finally:
            try:
                if cursor is not None:
                    cursor.close()
            finally:
                connection.close()


def inspect_jhcis_mapping_sources(hospitals, jhcis_default, query):
    """Inspect SQL result metadata for each hospital without fetching data rows."""
    validate_read_only_select(query)
    if not hospitals:
        raise ValueError("ไม่มีสถานบริการให้ตรวจสอบ")

    def inspect(hospital):
        try:
            columns = inspect_jhcis_select_columns(hospital, jhcis_default, query)
            names = [str(column["name"]).casefold() for column in columns]
            if len(names) != len(set(names)):
                raise ValueError("SQL คืนชื่อคอลัมน์ซ้ำ")
            return {"hospital": hospital, "columns": columns, "error": None}
        except (Error, OSError, TypeError, ValueError) as error:
            return {"hospital": hospital, "columns": None, "error": str(error)}

    with ThreadPoolExecutor(max_workers=min(4, len(hospitals))) as executor:
        return list(executor.map(inspect, hospitals))


def upsert_person_to_hostatom(conn, rows, batch_size=500):
    """
    ส่งข้อมูลขึ้น Host DB แบบ Batch Upsert (ON DUPLICATE KEY UPDATE)
    แยกเป็นก้อนย่อยตาม batch_size เพื่อป้องกัน max_allowed_packet และ gone away
    """
    if not rows:
        return 0

    total_inserted = 0
    sql = """
    INSERT INTO central_person 
    (pcucodeperson, pid, cid, prename, fname, lname, sex, birth, typelive, dischargetype, d_update, synced_at)
    VALUES (%s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, CURRENT_TIMESTAMP)
    ON DUPLICATE KEY UPDATE
    cid=VALUES(cid),
    prename=VALUES(prename),
    fname=VALUES(fname),
    lname=VALUES(lname),
    sex=VALUES(sex),
    birth=VALUES(birth),
    typelive=VALUES(typelive),
    dischargetype=VALUES(dischargetype),
    d_update=VALUES(d_update),
    synced_at=CURRENT_TIMESTAMP
    """
    cursor = conn.cursor()
    try:
        for i in range(0, len(rows), batch_size):
            batch = rows[i:i + batch_size]
            values = [
                (
                    r.get("pcucodeperson"),
                    r.get("pid"),
                    r.get("cid"),
                    r.get("prename"),
                    r.get("fname"),
                    r.get("lname"),
                    r.get("sex"),
                    r.get("birth"),
                    r.get("typelive"),
                    r.get("dischargetype"),
                    r.get("d_update")
                )
                for r in batch
            ]
            cursor.executemany(sql, values)
            conn.commit()
            total_inserted += len(batch)
            log_info(f"Upsert batch {i // batch_size + 1}: {len(batch)} รายการ (รวม {total_inserted})")
    finally:
        cursor.close()
    return total_inserted


def sync_hospital(hospital, jhcis_default, hostatom_db, batch_size=500, sync_options=None):
    """
    ซิงค์ข้อมูล person ของโรงพยาบาลแห่งเดียว
    ขั้นตอน: เช็ก VPN -> ดึงจาก JHCIS -> ส่งขึ้น Host DB แบบ Upsert
    """
    sync_options = normalize_sync_options(sync_options)
    result = {
        "hospital": hospital,
        "success": False,
        "count": 0,
        "message": ""
    }

    try:
        # ขั้นที่ 1: เช็กสถานะ VPN ด้วยพอร์ตที่ตั้งไว้ของ รพ.สต.
        hospital_port = get_hospital_port(hospital)
        if not check_vpn_port(hospital["ip"], hospital_port, timeout=2):
            result["message"] = f"❌ VPN ออฟไลน์ (Port {hospital_port} ไม่ตอบสนอง)"
            log_error(f"[{hospital['code']}] {hospital['name']} - {result['message']}")
            return result

        # ขั้นที่ 2: ดึงข้อมูลจาก JHCIS (รองรับโหมด Incremental เพื่อประหยัดแบนด์วิดท์)
        cutoff = None
        if sync_options["sync_mode"] == "incremental":
            cutoff = datetime.now() - timedelta(days=sync_options["incremental_days"])
        conn_jhcis = get_jhcis_connection(hospital, jhcis_default)
        rows = extract_person_from_jhcis(conn_jhcis, cutoff)
        conn_jhcis.close()

        if not rows:
            result["success"] = True
            result["count"] = 0
            result["message"] = "✔ ไม่มีข้อมูลให้อัปเดต"
            log_info(f"[{hospital['code']}] {hospital['name']} - {result['message']}")
            return result

        # ขั้นที่ 3: ส่งขึ้น Host DB แบบ Batch Upsert
        conn_hostatom = get_hostatom_connection(hostatom_db)
        count = upsert_person_to_hostatom(conn_hostatom, rows, batch_size)
        conn_hostatom.close()

        result["success"] = True
        result["count"] = count
        result["message"] = f"✔ สำเร็จ: {count} รายการ"
        log_info(f"[{hospital['code']}] {hospital['name']} - {result['message']}")
        return result

    except Error as e:
        result["message"] = f"❌ Database Error: {str(e)}"
        log_error(f"[{hospital['code']}] {hospital['name']} - {result['message']}")
        return result
    except Exception as e:
        result["message"] = f"❌ Error: {str(e)}"
        log_error(f"[{hospital['code']}] {hospital['name']} - {result['message']}")
        return result


def sync_hospitals(hospitals, jhcis_default, hostatom_db, batch_size=500,
                   selected_only=True, max_workers=5, sync_options=None):
    """
    ซิงค์ข้อมูลหลายโรงพยาบาลพร้อมกันโดยใช้ ThreadPoolExecutor
    เพื่อไม่ให้หน้าต่าง GUI ค้าง (Not Responding)
    """
    if selected_only:
        target_hospitals = [h for h in hospitals if h.get("selected", False)]
    else:
        target_hospitals = list(hospitals)

    if not target_hospitals:
        return []

    results = []
    with ThreadPoolExecutor(max_workers=max_workers) as executor:
        future_to_hospital = {
            executor.submit(
                sync_hospital, h, jhcis_default, hostatom_db, batch_size, sync_options
            ): h
            for h in target_hospitals
        }
        for future in as_completed(future_to_hospital):
            try:
                results.append(future.result())
            except Exception as e:
                h = future_to_hospital[future]
                results.append({
                    "hospital": h,
                    "success": False,
                    "count": 0,
                    "message": f"❌ Thread Error: {str(e)}"
                })
                log_error(f"[{h['code']}] {h['name']} - Thread Error: {str(e)}")

    return results


_DYNAMIC_IDENTIFIER_RE = re.compile(r"^[A-Za-z_][A-Za-z0-9_]*$")


def _validate_dynamic_identifier(value, label):
    if not isinstance(value, str) or not _DYNAMIC_IDENTIFIER_RE.fullmatch(value):
        raise ValueError(f"{label} ต้องเป็น identifier ที่ขึ้นต้นด้วยตัวอักษรหรือ _ และมีเฉพาะ A-Z, 0-9, _")
    return value


def _quote_dynamic_identifier(value):
    return "`" + value.replace("`", "``") + "`"


def normalize_sync_options(options):
    """ตรวจสอบและทำให้ค่าตัวเลือกการซิงค์ถูกต้อง (whitelist เท่านั้น)."""
    if not isinstance(options, dict):
        options = {}
    # ค่าเริ่มต้นต้องเป็น full เสมอ เพื่อไม่ให้ข้อมูลตกหล่นโดยไม่รู้ตัว
    sync_mode = str(options.get("sync_mode", "full")).strip().lower()
    if sync_mode not in SYNC_OPTION_MODES:
        sync_mode = "full"
    try:
        incremental_days = int(options.get("incremental_days", DEFAULT_INCREMENTAL_DAYS))
    except (TypeError, ValueError):
        incremental_days = DEFAULT_INCREMENTAL_DAYS
    if incremental_days < 1:
        incremental_days = 1
    elif incremental_days > 365:
        incremental_days = 365
    hospital_scope = str(options.get("hospital_scope", "selected_only")).strip().lower()
    if hospital_scope not in HOSPITAL_SCOPES:
        hospital_scope = "selected_only"
    return {
        "sync_mode": sync_mode,
        "incremental_days": incremental_days,
        "hospital_scope": hospital_scope,
    }


def _incremental_cutoff_sql(days):
    """สร้าง SQL expression เปรียบเทียบวันที่ย้อนหลัง (days ผ่าน whitelist แล้ว)."""
    days = int(days)
    if days < 1:
        days = 1
    elif days > 365:
        days = 365
    return f"DATE_SUB(NOW(), INTERVAL {days} DAY)"


def _has_top_level_where(query):
    """คืนค่า True หากมี WHERE อยู่นอกวงเล็บย่อย (นอก subquery)."""
    query = str(query or "").strip()
    if not re.search(r"\bWHERE\b", query, re.IGNORECASE):
        return False
    depth = 0
    quote = None
    index = 0
    length = len(query)
    while index < length:
        char = query[index]
        next_char = query[index + 1] if index + 1 < length else ""
        if quote:
            if char == "\\":
                index += 2
                continue
            if char == quote:
                if next_char == quote:
                    index += 2
                    continue
                quote = None
            index += 1
            continue
        if query.startswith("/*!", index):
            return True
        if query.startswith("/*", index):
            end = query.find("*/", index + 2)
            index = length if end == -1 else end + 2
            continue
        if char == "#" or (
            char == "-"
            and next_char == "-"
            and (index + 2 == length or query[index + 2].isspace())
        ):
            if char == "-":
                index += 1
            line_end = query.find("\n", index)
            index = length if line_end == -1 else line_end + 1
            continue
        if char in ("'", '"', "`"):
            quote = char
            index += 1
            continue
        if char == "(":
            depth += 1
            index += 1
            continue
        if char == ")":
            depth = max(0, depth - 1)
            index += 1
            continue
        if depth == 0 and re.match(r"\bWHERE\b", query[index:], re.IGNORECASE):
            return True
        index += 1
    return False


def _wrap_incremental_query(query, update_column, days):
    """ห่อ SELECT เดิมเป็น subquery แล้วกรอง d_update ย้อนหลัง (เฉพาะกรณีไม่มี WHERE)."""
    query = str(query or "").strip()
    if query.endswith(";"):
        query = query[:-1].rstrip()
    column = _quote_dynamic_identifier(update_column)
    cutoff = _incremental_cutoff_sql(days)
    return f"SELECT * FROM ({query}) AS _sync_src WHERE {column} >= {cutoff}"


def get_district_db_config(config=None):
    source = load_config() if config is None else config
    if not isinstance(source, dict) or not source:
        raise ValueError("config.json ไม่มีการตั้งค่าที่ใช้งานได้")
    district_db = source.get("district_db", source)
    if not isinstance(district_db, dict):
        raise ValueError("ไม่พบการตั้งค่า district_db ใน config.json")
    required_keys = ("host", "port", "database", "user", "password")
    missing_keys = [key for key in required_keys if key not in district_db]
    if missing_keys:
        raise ValueError(
            "district_db ใน config.json ขาดค่า: " + ", ".join(missing_keys)
        )
    return dict(district_db)


def get_district_connection(district_db):
    district_db = get_district_db_config(district_db)
    host = str(district_db["host"]).strip()
    database = str(district_db["database"]).strip()
    user = str(district_db["user"]).strip()
    if not host or not database or not user:
        raise ValueError("กรุณาตั้งค่า Host, Database และ User ของ MySQL อำเภอ")
    port = int(district_db["port"])
    if not 1 <= port <= 65535:
        raise ValueError("Port ของ MySQL อำเภอต้องอยู่ระหว่าง 1 ถึง 65535")
    return mysql.connector.connect(
        host=host,
        port=port,
        database=database,
        user=user,
        use_pure=True,
        charset="utf8mb4",
        password=str(district_db["password"]),
        connect_timeout=5,
        read_timeout=15,
        autocommit=False
    )


def get_district_sync_hostatom_connection(hostatom_db):
    host = str(hostatom_db.get("host", "")).strip()
    database = str(hostatom_db.get("database", "")).strip()
    user = str(hostatom_db.get("user", "")).strip()
    if not host or not database or not user:
        raise ValueError("กรุณาตั้งค่า Host, Database และ User ของ Host DB")
    port = int(hostatom_db.get("port", 3306))
    if not 1 <= port <= 65535:
        raise ValueError("Port ของ Host DB ต้องอยู่ระหว่าง 1 ถึง 65535")
    return mysql.connector.connect(
        host=host,
        port=port,
        database=database,
        user=user,
        use_pure=True,
        charset="utf8mb4",
        password=str(hostatom_db.get("password", "")),
        connect_timeout=15,
        autocommit=False
    )


def test_district_connection(district_db):
    connection = None
    try:
        connection = get_district_connection(district_db)
        cursor = connection.cursor()
        cursor.execute("SELECT 1")
        cursor.fetchone()
        cursor.close()
        return True, "เชื่อมต่อ MySQL อำเภอสำเร็จ"
    except (Error, TypeError, ValueError) as error:
        return False, str(error)
    finally:
        if connection is not None:
            connection.close()


def test_district_sync_hostatom_connection(hostatom_db):
    connection = None
    try:
        connection = get_district_sync_hostatom_connection(hostatom_db)
        cursor = connection.cursor()
        cursor.execute("SELECT 1")
        cursor.fetchone()
        cursor.close()
        return True, "เชื่อมต่อ Host DB Port 3306 สำเร็จ"
    except (Error, TypeError, ValueError) as error:
        return False, str(error)
    finally:
        if connection is not None:
            connection.close()


def get_sql_mappings(district_db):
    connection = get_district_connection(district_db)
    try:
        cursor = connection.cursor(dictionary=True)
        try:
            cursor.execute(
            """
            SELECT id, task_code, task_name, jhcis_extract_sql,
                   jhcis_excluded_sql, jhcis_excluded_source_sha256,
                   district_table AS local_source_table, host_staging_table,
                   host_procedure_name, f43_filename, is_active, sort_order,
                   updated_at
            FROM sql_mapping
            ORDER BY sort_order, id
            """
            )
        except Error as error:
            if error.errno != 1054 or "jhcis_excluded_" not in str(error).lower():
                raise
            log_info("ฐานอำเภอยังไม่มีคอลัมน์รายงานรายการที่คัดออก; ต้องอัปเกรดก่อนใช้ Mapping ที่กำหนดรายงาน")
            cursor.execute(
                """
                SELECT id, task_code, task_name, jhcis_extract_sql,
                       district_table AS local_source_table, host_staging_table,
                       host_procedure_name, f43_filename, is_active, sort_order,
                       updated_at
                FROM sql_mapping
                ORDER BY sort_order, id
                """
            )
        return cursor.fetchall()
    finally:
        connection.close()


def mapping_sql_fingerprint(query):
    return hashlib.sha256(str(query or "").strip().encode("utf-8")).hexdigest()


def _validate_mapping_primary_keys(columns):
    if not isinstance(columns, list):
        raise ValueError("รายการ PK ต้องเป็นรายการชื่อคอลัมน์")
    seen = set()
    for column in columns:
        _validate_dynamic_identifier(column, "คอลัมน์ PK")
        key = column.casefold()
        if key in seen:
            raise ValueError(f"พบคอลัมน์ PK ซ้ำ: {column}")
        seen.add(key)
    return columns


def get_mapping_primary_keys(district_db, mapping_id):
    connection = get_district_connection(district_db)
    try:
        cursor = connection.cursor()
        cursor.execute(
            "SELECT sql_sha256, columns_json FROM sql_mapping_primary_keys WHERE mapping_id=%s",
            (int(mapping_id),),
        )
        row = cursor.fetchone()
        if row is None:
            return None
        if not isinstance(row[0], str) or re.fullmatch(r"[0-9a-f]{64}", row[0]) is None:
            raise ValueError(f"ลายนิ้วมือ SQL ของ Mapping {mapping_id} ไม่ถูกต้อง")
        try:
            columns = json.loads(row[1])
        except (TypeError, ValueError) as error:
            raise ValueError(f"ข้อมูล PK ของ Mapping {mapping_id} ไม่ถูกต้อง") from error
        return {"sql_sha256": row[0], "columns": _validate_mapping_primary_keys(columns)}
    finally:
        connection.close()


def save_mapping_primary_keys(district_db, mapping_id, query, columns):
    columns = _validate_mapping_primary_keys(columns)
    if not str(query or "").strip():
        raise ValueError("ต้องบันทึก SQL ของ Mapping ก่อนบันทึก PK")
    fingerprint = mapping_sql_fingerprint(query)
    connection = get_district_connection(district_db)
    try:
        cursor = connection.cursor()
        cursor.execute(
            "SELECT jhcis_extract_sql FROM sql_mapping WHERE id=%s FOR UPDATE",
            (int(mapping_id),),
        )
        row = cursor.fetchone()
        if row is None:
            raise ValueError(f"ไม่พบ Mapping id {mapping_id}")
        if mapping_sql_fingerprint(row[0]) != fingerprint:
            raise ValueError("SQL ในฐานอำเภอเปลี่ยนแล้ว กรุณาโหลด Mapping ใหม่ก่อนบันทึก PK")
        cursor.execute(
            """
            INSERT INTO sql_mapping_primary_keys (mapping_id, sql_sha256, columns_json)
            VALUES (%s, %s, %s)
            ON DUPLICATE KEY UPDATE sql_sha256=VALUES(sql_sha256),
                                    columns_json=VALUES(columns_json)
            """,
            (int(mapping_id), fingerprint, json.dumps(columns, ensure_ascii=False)),
        )
        connection.commit()
        return {"sql_sha256": fingerprint, "columns": list(columns)}
    except Exception:
        connection.rollback()
        raise
    finally:
        connection.close()


def save_sql_mapping(district_db, mapping):
    task_code = str(mapping.get("task_code", "")).strip().upper()
    task_name = str(mapping.get("task_name", "")).strip()
    if not task_code or not task_name:
        raise ValueError("กรุณากรอกรหัสงานและชื่อข้อมูล")
    local_source_table = _validate_dynamic_identifier(
        mapping.get("district_table", mapping.get("local_source_table")),
        "district_table"
    )
    host_staging_table = _validate_dynamic_identifier(
        mapping.get("host_staging_table"), "host_staging_table"
    )
    host_procedure_name = _validate_dynamic_identifier(
        mapping.get("host_procedure_name"), "host_procedure_name"
    )
    f43_filename = str(mapping.get("f43_filename") or "").strip() or None
    if f43_filename and (
        len(f43_filename) > 100 or "/" in f43_filename or "\\" in f43_filename
    ):
        raise ValueError("f43_filename ต้องเป็นชื่อแฟ้มไม่เกิน 100 ตัวอักษร")
    query = str(
        mapping.get("jhcis_extract_sql", mapping.get("local_extract_sql")) or ""
    ).strip()
    if query:
        validate_read_only_select(query)
    values = (
        task_code,
        task_name,
        query,
        local_source_table,
        host_staging_table,
        host_procedure_name,
        f43_filename,
        1 if mapping.get("is_active", True) else 0,
        int(mapping.get("sort_order", 0)),
    )
    connection = get_district_connection(district_db)
    try:
        cursor = connection.cursor()
        if mapping.get("is_active", True):
            report = {}
            if mapping.get("id"):
                try:
                    # จำกัดเวลารอ lock ไม่ให้บันทึกค้างเงียบ ๆ 50 วินาที (ค่าเริ่มต้นของ MySQL)
                    cursor.execute("SET SESSION innodb_lock_wait_timeout = 5")
                    cursor.execute(
                        "SELECT jhcis_excluded_sql, jhcis_excluded_source_sha256 "
                        "FROM sql_mapping WHERE id=%s FOR UPDATE",
                        (int(mapping["id"]),),
                    )
                    stored_report = cursor.fetchone()
                    if stored_report is None:
                        raise ValueError(f"ไม่พบ Mapping id {mapping['id']}")
                    report = {
                        "jhcis_excluded_sql": stored_report[0],
                        "jhcis_excluded_source_sha256": stored_report[1],
                    }
                except Error as error:
                    if error.errno != 1054 or "jhcis_excluded_" not in str(error).lower():
                        raise
                    log_info(
                        "ฐานอำเภอยังไม่มีคอลัมน์รายงานรายการที่คัดออก; "
                        "ต้องอัปเกรดก่อนใช้ Mapping ที่กำหนดรายงาน"
                    )
            try:
                _excluded_query_for_mapping(report, query)
            except ValueError as error:
                raise ValueError(
                    f"บันทึก Mapping แบบเปิดใช้งานไม่ได้: {error}; "
                    "ตรวจสอบ SQL รายงานและ fingerprint ก่อนเปิดใช้งาน"
                ) from error
        if mapping.get("id"):
            f43_assignment = (
                "f43_filename=%s," if "f43_filename" in mapping else ""
            )
            update_values = (
                values if "f43_filename" in mapping
                else values[:6] + values[7:]
            )
            cursor.execute(
                f"""
                UPDATE sql_mapping
                SET task_code=%s, task_name=%s, jhcis_extract_sql=%s,
                    district_table=%s, host_staging_table=%s,
                    host_procedure_name=%s, {f43_assignment}
                    is_active=%s, sort_order=%s
                WHERE id=%s
                """,
                update_values + (int(mapping["id"]),)
            )
            if cursor.rowcount == 0:
                cursor.execute(
                    "SELECT id FROM sql_mapping WHERE id=%s", (int(mapping["id"]),)
                )
                if cursor.fetchone() is None:
                    raise ValueError(f"ไม่พบ Mapping id {mapping['id']}")
        else:
            cursor.execute(
                """
                INSERT INTO sql_mapping (
                    task_code, task_name, jhcis_extract_sql, district_table,
                    host_staging_table, host_procedure_name, f43_filename,
                    is_active, sort_order
                ) VALUES (%s, %s, %s, %s, %s, %s, %s, %s, %s)
                """,
                values
            )
        connection.commit()
        return cursor.lastrowid
    except Exception:
        connection.rollback()
        raise
    finally:
        connection.close()


def delete_sql_mapping(district_db, mapping_id):
    connection = get_district_connection(district_db)
    try:
        cursor = connection.cursor()
        cursor.execute("DELETE FROM sql_mapping WHERE id=%s", (int(mapping_id),))
        if cursor.rowcount == 0:
            raise ValueError(f"ไม่พบ Mapping id {mapping_id}")
        connection.commit()
    except Exception:
        connection.rollback()
        raise
    finally:
        connection.close()


def execute_generated_ddl(target, statements, config):
    if not isinstance(statements, (list, tuple)) or not statements:
        raise ValueError("ไม่มีคำสั่ง SQL สำหรับดำเนินการ")
    if target == "district":
        connection = get_district_connection(get_district_db_config(config))
    elif target == "host":
        hostatom_db = config.get("hostatom_db", {})
        connection = get_district_sync_hostatom_connection(hostatom_db)
    else:
        raise ValueError(f"ไม่รู้จักฐานข้อมูลปลายทาง: {target}")

    cursor = None
    try:
        cursor = connection.cursor()
        for statement in statements:
            cursor.execute(statement)
        connection.commit()
    except Exception:
        try:
            connection.rollback()
        except Error as rollback_error:
            log_error(f"rollback DDL {target} ไม่สำเร็จ: {rollback_error}")
        raise
    finally:
        try:
            if cursor is not None:
                cursor.close()
        finally:
            connection.close()


def _dynamic_report(task_code, message, current, total, progress_callback, detail=None):
    """รายงานความคืบหน้าแบบละเอียดทั้งลง Log และส่งให้หน้าจอ

    detail (ถ้ามี) คือ dict ตัวเลขละเอียด เช่น batch_no, batch_size,
    elapsed_sec, rows_per_sec, eta_sec, remaining — หน้าจอจะแสดงเป็น
    บล็อกสไตล์ Terminal ส่วน Log ไฟล์จะบันทึกเฉพาะข้อความหลัก
    เพื่อไม่ให้ sync.log บวมเกินจำเป็น
    """
    formatted = f"[{task_code}] {message}"
    log_info(formatted)
    if progress_callback is not None:
        try:
            progress_callback(formatted, current, total, detail)
        except TypeError:
            # Callback เก่าที่ยังรับ 3 ค่านั้นเท่านั้น
            progress_callback(formatted, current, total)


def _validate_sync_mode(sync_mode):
    sync_mode = str(sync_mode or "all").strip().lower()
    if sync_mode not in SYNC_MODES:
        raise ValueError(f"ไม่รองรับโหมดซิงค์: {sync_mode}")
    return sync_mode


def _snapshot_digest(values):
    serialized = json.dumps(
        list(values),
        ensure_ascii=False,
        separators=(",", ":"),
        default=str,
    )
    return hashlib.sha256(serialized.encode("utf-8")).hexdigest()


def _snapshot_identity(task_code, scope):
    mapping_key = _snapshot_digest((str(task_code).strip().upper(),))
    scope_key = _snapshot_digest((str(scope or "").strip(),))
    return mapping_key, scope_key


def _ensure_sync_snapshot_tables(connection):
    cursor = connection.cursor()
    try:
        cursor.execute(
            f"""
            CREATE TABLE IF NOT EXISTS {_quote_dynamic_identifier(SYNC_SNAPSHOT_TABLE)} (
                stage VARCHAR(24) CHARACTER SET ascii NOT NULL,
                mapping_key CHAR(64) CHARACTER SET ascii NOT NULL,
                scope_key CHAR(64) CHARACTER SET ascii NOT NULL,
                row_key CHAR(64) CHARACTER SET ascii NOT NULL,
                row_hash CHAR(64) CHARACTER SET ascii NOT NULL,
                updated_at TIMESTAMP NOT NULL DEFAULT CURRENT_TIMESTAMP
                    ON UPDATE CURRENT_TIMESTAMP,
                PRIMARY KEY (stage, mapping_key, scope_key, row_key)
            ) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4
            """
        )
        cursor.execute(
            f"""
            CREATE TABLE IF NOT EXISTS {_quote_dynamic_identifier(SYNC_BASELINE_TABLE)} (
                stage VARCHAR(24) CHARACTER SET ascii NOT NULL,
                mapping_key CHAR(64) CHARACTER SET ascii NOT NULL,
                scope_key CHAR(64) CHARACTER SET ascii NOT NULL,
                completed_at TIMESTAMP NOT NULL DEFAULT CURRENT_TIMESTAMP,
                PRIMARY KEY (stage, mapping_key, scope_key)
            ) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4
            """
        )
        connection.commit()
    finally:
        cursor.close()


def _get_primary_key_columns(cursor, table_name):
    cursor.execute(
        f"SHOW INDEX FROM {_quote_dynamic_identifier(table_name)} "
        "WHERE Key_name = 'PRIMARY'"
    )
    description = [column[0].lower() for column in cursor.description]
    key_name_index = description.index("key_name")
    sequence_index = description.index("seq_in_index")
    column_name_index = description.index("column_name")
    primary_keys = sorted(
        (
            int(row[sequence_index]),
            str(row[column_name_index]),
        )
        for row in cursor.fetchall()
        if str(row[key_name_index]).upper() == "PRIMARY"
    )
    return [column for _, column in primary_keys]


def _has_sync_baseline(cursor, stage, mapping_key, scope_key):
    cursor.execute(
        f"SELECT 1 FROM {_quote_dynamic_identifier(SYNC_BASELINE_TABLE)} "
        "WHERE stage = %s AND mapping_key = %s AND scope_key = %s LIMIT 1",
        (stage, mapping_key, scope_key),
    )
    return cursor.fetchone() is not None


def _mark_sync_baseline(cursor, stage, mapping_key, scope_key):
    cursor.execute(
        f"""
        INSERT INTO {_quote_dynamic_identifier(SYNC_BASELINE_TABLE)}
            (stage, mapping_key, scope_key)
        VALUES (%s, %s, %s)
        ON DUPLICATE KEY UPDATE completed_at = CURRENT_TIMESTAMP
        """,
        (stage, mapping_key, scope_key),
    )


def _load_snapshot_hashes(cursor, stage, mapping_key, scope_key, row_keys):
    hashes = {}
    unique_keys = list(dict.fromkeys(row_keys))
    for offset in range(0, len(unique_keys), 500):
        batch_keys = unique_keys[offset:offset + 500]
        placeholders = ", ".join(["%s"] * len(batch_keys))
        cursor.execute(
            f"""
            SELECT row_key, row_hash
            FROM {_quote_dynamic_identifier(SYNC_SNAPSHOT_TABLE)}
            WHERE stage = %s AND mapping_key = %s AND scope_key = %s
                AND row_key IN ({placeholders})
            """,
            (stage, mapping_key, scope_key, *batch_keys),
        )
        hashes.update(cursor.fetchall())
    return hashes


def _filter_snapshot_rows(sync_mode, snapshots, existing_hashes):
    if sync_mode == "all":
        return snapshots
    if sync_mode == "new":
        return [
            item for item in snapshots
            if item["row_key"] not in existing_hashes
        ]
    return [
        item for item in snapshots
        if item["row_key"] in existing_hashes
        and item["row_hash"] != existing_hashes[item["row_key"]]
    ]


def _save_snapshot_rows(
    cursor, stage, mapping_key, scope_key, snapshots
):
    if not snapshots:
        return
    cursor.executemany(
        f"""
        INSERT INTO {_quote_dynamic_identifier(SYNC_SNAPSHOT_TABLE)}
            (stage, mapping_key, scope_key, row_key, row_hash)
        VALUES (%s, %s, %s, %s, %s)
        ON DUPLICATE KEY UPDATE
            row_hash = VALUES(row_hash),
            updated_at = CURRENT_TIMESTAMP
        """,
        [
            (
                stage,
                mapping_key,
                scope_key,
                item["row_key"],
                item["row_hash"],
            )
            for item in snapshots
        ],
    )


def _close_dynamic_resources(resources):
    for resource in reversed(resources):
        try:
            resource.close()
        except Error as error:
            log_error(f"ปิดทรัพยากรฐานข้อมูลไม่สำเร็จ: {error}")


def _excluded_query_for_mapping(task_row, source_query):
    query = str(task_row.get("jhcis_excluded_sql") or "").strip()
    fingerprint = str(task_row.get("jhcis_excluded_source_sha256") or "").strip()
    if not query and not fingerprint:
        if "/* exclusion_report_required */" in source_query.lower():
            raise ValueError("Mapping นี้ต้องกำหนด SQL รายงานรายการที่คัดออกก่อน Sync")
        return None
    if not query or fingerprint != mapping_sql_fingerprint(source_query):
        raise ValueError("SQL ตรวจรายการที่ตัดออกไม่ตรงกับ SQL ต้นทางของ Mapping")
    return validate_read_only_select(query)


def _count_excluded_rows(cursor, query, incremental, sync_options, cutoff):
    if not query:
        return None
    statement = f"SELECT COUNT(*) AS row_count FROM ({query}\n) AS _excluded_src"
    params = None
    if incremental:
        if cutoff is not None:
            statement += f" WHERE {_quote_dynamic_identifier(UPDATE_COLUMN_NAME)} >= %s"
            params = (cutoff,)
        else:
            statement += (
                f" WHERE {_quote_dynamic_identifier(UPDATE_COLUMN_NAME)} >= "
                f"{_incremental_cutoff_sql(sync_options['incremental_days'])}"
            )
    if params is None:
        cursor.execute(statement)
    else:
        cursor.execute(statement, params)
    return int(cursor.fetchone()["row_count"])


def sync_jhcis_to_district(
    task_row, hospital, jhcis_default, district_db, batch_size=500,
    progress_callback=None, sync_options=None, cutoff=None, cancel_event=None
):
    district_db = get_district_db_config(district_db)
    task_code = str(task_row.get("task_code", "")).strip()
    if not task_code:
        raise ValueError("Mapping ไม่มี task_code")
    destination_table = _validate_dynamic_identifier(
        task_row.get("district_table", task_row.get("local_source_table")),
        "district_table"
    )
    query = str(task_row.get("jhcis_extract_sql") or "").strip()
    if not query:
        raise ValueError(f"Mapping {task_code} ยังไม่ได้กำหนด jhcis_extract_sql")
    validate_read_only_select(query)
    excluded_query = _excluded_query_for_mapping(task_row, query)
    try:
        batch_size = int(batch_size)
    except (TypeError, ValueError) as error:
        raise ValueError("batch_size ต้องเป็นจำนวนเต็ม") from error
    if batch_size <= 0:
        raise ValueError("batch_size ต้องเป็นจำนวนเต็มมากกว่า 0")

    # ตัวเลือกประหยัดแบนด์วิดท์: กรอง d_update เฉพาะกรณี SELECT ไม่มี WHERE อยู่แล้ว
    sync_options = normalize_sync_options(sync_options)
    incremental_query = None
    incremental_params = None
    # ห่อเป็น subquery เสมอ จึงใช้ได้แม้ SQL เดิมมี WHERE อยู่แล้ว
    if sync_options["sync_mode"] == "incremental":
        if cutoff is not None:
            incremental_query = (
                f"SELECT * FROM ({query}) AS _sync_src "
                f"WHERE {_quote_dynamic_identifier(UPDATE_COLUMN_NAME)} >= %s"
            )
            incremental_params = (cutoff,)
        else:
            incremental_query = _wrap_incremental_query(
                query, UPDATE_COLUMN_NAME, sync_options["incremental_days"]
            )

    jhcis_connection = None
    jhcis_cursor = None
    district_connection = None
    district_cursor = None
    uploaded_rows = 0
    excluded_rows = None
    try:
        _dynamic_report(
            task_code,
            f"อ่าน SQL จาก JHCIS ({hospital.get('name', hospital.get('code', ''))})",
            0, 0, progress_callback
        )
        jhcis_connection = get_jhcis_connection(hospital, jhcis_default)
        jhcis_cursor = jhcis_connection.cursor(dictionary=True)
        jhcis_cursor.execute("START TRANSACTION READ ONLY")
        incremental_applied = False
        if incremental_query is not None:
            excluded_rows = _count_excluded_rows(
                jhcis_cursor, excluded_query, True, sync_options, cutoff
            )
            try:
                if incremental_params is not None:
                    jhcis_cursor.execute(incremental_query, incremental_params)
                else:
                    jhcis_cursor.execute(incremental_query)
                incremental_applied = True
            except Error as error:
                log_error(
                    f"[{task_code}] ไม่สามารถใช้ Incremental filter ได้ "
                    f"({error}); จะดึงข้อมูลแบบเต็มแทน"
                )
        if not incremental_applied:
            if sync_options["sync_mode"] == "incremental":
                log_info(
                    f"[{task_code}] ใช้ Incremental filter ไม่ได้ → ดึงตาม SQL เดิมแบบเต็ม"
                )
            excluded_rows = _count_excluded_rows(
                jhcis_cursor, excluded_query, False, sync_options, cutoff
            )
            jhcis_cursor.execute(query)
        if incremental_applied:
            _dynamic_report(
                task_code,
                f"โหมด Incremental: ดึงเฉพาะ {UPDATE_COLUMN_NAME} "
                f"ย้อนหลัง {sync_options['incremental_days']} วัน",
                0, 0, progress_callback
            )
        if excluded_rows is not None:
            _dynamic_report(
                task_code,
                f"{hospital.get('code', '')}: คัดออก {excluded_rows} แถวตาม SQL ตรวจสอบ",
                0, 0, progress_callback
            )
        if not jhcis_cursor.description:
            raise RuntimeError("jhcis_extract_sql ต้องคืนผลลัพธ์เป็นชุดข้อมูล")

        source_columns = [column[0] for column in jhcis_cursor.description]
        for column in source_columns:
            _validate_dynamic_identifier(column, "คอลัมน์จาก jhcis_extract_sql")
        if len(set(column.lower() for column in source_columns)) != len(source_columns):
            raise RuntimeError("jhcis_extract_sql คืนชื่อคอลัมน์ซ้ำ")

        district_connection = get_district_connection(district_db)
        district_cursor = district_connection.cursor()
        district_cursor.execute(
            f"SELECT * FROM {_quote_dynamic_identifier(destination_table)} LIMIT 0"
        )
        if not district_cursor.description:
            raise RuntimeError(f"ไม่พบคอลัมน์ในตาราง {destination_table}")
        destination_columns = [column[0] for column in district_cursor.description]
        district_cursor.fetchall()
        destination_by_lower = {
            column.lower(): column for column in destination_columns
        }
        transfer_columns = []
        used_destination_columns = set()
        for source in source_columns:
            target_column = destination_by_lower.get(source.lower())
            if target_column is None and source.lower() == "pcucodeperson":
                target_column = destination_by_lower.get("hospcode")
            if target_column is None:
                continue
            if target_column.lower() in used_destination_columns:
                raise RuntimeError(
                    f"หลายคอลัมน์จาก JHCIS ถูกจับคู่ไปยัง {target_column}"
                )
            used_destination_columns.add(target_column.lower())
            transfer_columns.append((source, target_column))
        if not transfer_columns:
            raise RuntimeError(
                f"ไม่พบคอลัมน์ร่วมกันระหว่าง jhcis_extract_sql และ {destination_table}; "
                "ตั้งชื่อหรือ alias คอลัมน์ SQL ให้ตรงกับตารางอำเภอ"
            )

        insert_columns = [destination for _, destination in transfer_columns]
        insert_sql = (
            f"INSERT INTO {_quote_dynamic_identifier(destination_table)} "
            f"({', '.join(_quote_dynamic_identifier(column) for column in insert_columns)}) "
            f"VALUES ({', '.join(['%s'] * len(insert_columns))}) "
            f"ON DUPLICATE KEY UPDATE "
            + ", ".join(
                (
                    f"{_quote_dynamic_identifier(column)}="
                    f"COALESCE(NULLIF(NULLIF(VALUES({_quote_dynamic_identifier(column)}), 0), ''), "
                    f"{_quote_dynamic_identifier(column)})"
                    if column.lower() in ("xgis", "ygis")
                    else
                    f"{_quote_dynamic_identifier(column)}=VALUES({_quote_dynamic_identifier(column)})"
                )
                for column in insert_columns
            )
        )
        # นับจำนวนรวมล่วงหน้าแบบอ่านอย่างเดียวเพื่อให้หน้าจอแสดง %
        # และจำนวนคงเหลือได้ ถ้านับไม่ได้ให้ทำงานต่อแบบเดิม (total=0)
        total_to_upload = 0
        try:
            _count_query = incremental_query if incremental_applied else query
            _count_params = incremental_params if incremental_applied else None
            _count_cursor = jhcis_connection.cursor()
            try:
                _count_sql = f"SELECT COUNT(*) AS _total FROM (\n{_count_query}\n) AS _count_src"
                if _count_params is not None:
                    _count_cursor.execute(_count_sql, _count_params)
                else:
                    _count_cursor.execute(_count_sql)
                _count_row = _count_cursor.fetchone()
                total_to_upload = int(_count_row[0]) if _count_row else 0
            finally:
                _count_cursor.close()
        except Exception as _count_error:
            log_info(
                f"[{task_code}] นับจำนวนรวมล่วงหน้าไม่ได้ ({_count_error}); "
                f"จะแสดงเฉพาะจำนวนที่บันทึกแล้ว"
            )
            total_to_upload = 0
        _sync_started_at = time.monotonic()
        _batch_no = 0
        _dynamic_report(
            task_code,
            f"เริ่มบันทึกข้อมูลเข้า {destination_table} "
            f"(ทั้งหมด {total_to_upload:,} แถว, Batch ละ {batch_size:,} แถว)"
            if total_to_upload else f"เริ่มบันทึกข้อมูลเข้า {destination_table}",
            0, total_to_upload, progress_callback
        )
        while True:
            if cancel_event is not None and cancel_event.is_set():
                # หยุดระหว่าง Batch: Batch ก่อนหน้าที่ commit แล้วคงอยู่
                # ส่วน Batch ปัจจุบันยังไม่เริ่มเขียน จึงไม่ต้อง rollback เพิ่ม
                _dynamic_report(
                    task_code,
                    f"{hospital.get('code', '')}: ผู้ใช้สั่งหยุด — หยุดก่อนบันทึก Batch ถัดไป "
                    f"(บันทึกแล้ว {uploaded_rows} แถว)",
                    uploaded_rows, 0, progress_callback
                )
                return {
                    "success": False,
                    "cancelled": True,
                    "task_code": task_code,
                    "hospital": hospital,
                    "destination_table": destination_table,
                    "count": uploaded_rows,
                    "excluded_count": excluded_rows,
                    "message": (
                        f"ยกเลิกโดยผู้ใช้: บันทึกแล้ว {uploaded_rows} แถวเข้า "
                        f"{destination_table} (Batch ที่ commit แล้วคงอยู่)"
                    ),
                }
            batch = jhcis_cursor.fetchmany(batch_size)
            if not batch:
                break
            values = [
                tuple(row[source] for source, _ in transfer_columns)
                for row in batch
            ]
            district_cursor.executemany(insert_sql, values)
            district_connection.commit()
            uploaded_rows += len(batch)
            _batch_no += 1
            _detail = _batch_detail(
                _sync_started_at, _batch_no, len(batch), uploaded_rows, total_to_upload
            )
            _dynamic_report(
                task_code,
                f"{hospital.get('code', '')}: บันทึก {uploaded_rows:,} แถวเข้า {destination_table} "
                f"(Batch ที่ {_batch_no}, +{len(batch):,} แถว)",
                uploaded_rows, total_to_upload, progress_callback,
                detail=_detail,
            )

        excluded_message = (
            f"; คัดออก {excluded_rows} แถว" if excluded_rows is not None else ""
        )
        _dynamic_report(
            task_code,
            f"{hospital.get('code', '')}: ดึงเข้า {destination_table} สำเร็จ "
            f"({uploaded_rows} แถว){excluded_message}",
            uploaded_rows, uploaded_rows, progress_callback
        )
        return {
            "success": True,
            "task_code": task_code,
            "hospital": hospital,
            "destination_table": destination_table,
            "count": uploaded_rows,
            "excluded_count": excluded_rows,
            "message": f"สำเร็จ: {uploaded_rows} แถวเข้า {destination_table}{excluded_message}",
        }
    except Exception as error:
        if district_connection is not None:
            try:
                district_connection.rollback()
            except Error as rollback_error:
                log_error(f"[{task_code}] rollback ฐานอำเภอไม่สำเร็จ: {rollback_error}")
        log_error(
            f"[{task_code}] JHCIS → ฐานอำเภอ "
            f"({hospital.get('code', '')}) ล้มเหลวหลังบันทึก {uploaded_rows} แถว: {error}"
        )
        raise
    finally:
        if jhcis_cursor is not None:
            try:
                jhcis_connection.rollback()
            except Error as rollback_error:
                log_error(f"[{task_code}] rollback JHCIS ไม่สำเร็จ: {rollback_error}")
        _close_dynamic_resources(
            [
                resource for resource in (
                    jhcis_connection, jhcis_cursor,
                    district_connection, district_cursor
                )
                if resource is not None
            ]
        )


def count_jhcis_incremental(task_row, hospital, jhcis_default, sync_options=None, cutoff=None):
    """
    นับจำนวนข้อมูลใหม่/ที่อัปเดตจาก JHCIS โดยไม่ต้องเขียนลงฐานอำเภอ
    ใช้สำหรับปุ่ม "ตรวจสอบข้อมูลใหม่" ในหน้าต่างส่งเฉพาะสถานบริการ
    ใช้ตรรกะ Incremental เดียวกันกับ sync_jhcis_to_district (กรอง d_update ย้อนหลัง)
    """
    sync_options = normalize_sync_options(sync_options)
    task_code = str(task_row.get("task_code", "")).strip()
    if not task_code:
        raise ValueError("Mapping ไม่มี task_code")
    query = str(task_row.get("jhcis_extract_sql") or "").strip()
    if not query:
        raise ValueError(f"Mapping {task_code} ยังไม่ได้กำหนด jhcis_extract_sql")
    validate_read_only_select(query)

    connection = None
    cursor = None
    applied = False
    try:
        connection = get_jhcis_connection(hospital, jhcis_default)
        cursor = connection.cursor()
        cursor.execute("START TRANSACTION READ ONLY")
        if sync_options["sync_mode"] == "incremental":
            if cutoff is not None:
                count_sql = (
                    f"SELECT COUNT(*) AS row_count FROM ({query}) AS _count_src "
                    f"WHERE {_quote_dynamic_identifier(UPDATE_COLUMN_NAME)} >= %s"
                )
                try:
                    cursor.execute(count_sql, (cutoff,))
                    applied = True
                except Error as error:
                    log_error(
                        f"[{task_code}] นับข้อมูลแบบ Incremental ไม่ได้ "
                        f"({error}); นับแบบเต็มแทน"
                    )
            else:
                count_sql = (
                    f"SELECT COUNT(*) AS row_count FROM ({query}) AS _count_src "
                    f"WHERE {_quote_dynamic_identifier(UPDATE_COLUMN_NAME)} >= "
                    f"{_incremental_cutoff_sql(sync_options['incremental_days'])}"
                )
                try:
                    cursor.execute(count_sql)
                    applied = True
                except Error as error:
                    log_error(
                        f"[{task_code}] นับข้อมูลแบบ Incremental ไม่ได้ "
                        f"({error}); นับแบบเต็มแทน"
                    )
        if not applied:
            cursor.execute(f"SELECT COUNT(*) AS row_count FROM ({query}) AS _count_src")
        total = int(cursor.fetchone()[0])
        if applied:
            message = (
                f"{total} รายการ (เฉพาะที่แก้ไข/เพิ่ม ย้อนหลัง "
                f"{sync_options['incremental_days']} วัน)"
            )
        else:
            message = f"{total} รายการ (ทั้งหมด)"
        return {
            "success": True,
            "task_code": task_code,
            "hospital": hospital,
            "count": total,
            "incremental": applied,
            "message": message,
        }
    finally:
        if connection is not None:
            try:
                if cursor is not None:
                    cursor.close()
            finally:
                try:
                    connection.rollback()
                except Error:
                    pass
                connection.close()


def run_sync_task(task_row, config=None, progress_callback=None,
                  sync_options=None, selected_hospcodes=None, cutoff=None,
                  source_filter=None, cancel_event=None):
    config = config or load_config()
    district_db = get_district_db_config(config)
    hostatom_db = config.get("hostatom_db", {})
    try:
        batch_size = int(hostatom_db.get("batch_size", 500))
    except (TypeError, ValueError) as error:
        raise ValueError("batch_size ต้องเป็นจำนวนเต็ม") from error
    if batch_size <= 0:
        raise ValueError("batch_size ต้องมากกว่า 0")

    # ค่าเริ่มต้นคือ Full Sync (ไม่กรอง) — โหมดอัปเดตต้องส่ง sync_options มาชัดเจนเท่านั้น
    if sync_options is None:
        sync_options = {"sync_mode": "full"}
    sync_options = normalize_sync_options(sync_options)

    valid_codes = None
    if selected_hospcodes is not None:
        valid_codes = [
            str(code).strip() if code is not None else ""
            for code in selected_hospcodes
        ]
        if not valid_codes or any(not code for code in valid_codes):
            raise ValueError(
                "ขอบเขตสถานบริการที่เลือกต้องมี hospcode ครบทุกแห่ง "
                "จะไม่มีการส่งข้อมูล"
            )

    task_code = str(task_row.get("task_code", "")).strip()
    if not task_code:
        raise ValueError("Mapping ไม่มี task_code")
    source_table = _validate_dynamic_identifier(
        task_row.get("district_table", task_row.get("local_source_table")),
        "district_table"
    )
    staging_table = _validate_dynamic_identifier(
        task_row.get("host_staging_table"), "host_staging_table"
    )
    procedure_name = _validate_dynamic_identifier(
        task_row.get("host_procedure_name"), "host_procedure_name"
    )

    resources = []
    district_connection = None
    hostatom_connection = None
    host_lock_acquired = False
    host_lock_name = None
    uploaded_rows = 0
    total_rows = 0
    try:
        _dynamic_report(task_code, "Step 1: อ่านข้อมูลจากฐานอำเภอ", 0, 0, progress_callback)
        district_connection = get_district_connection(district_db)
        resources.append(district_connection)

        # อ่านชื่อคอลัมน์ก่อน เพื่อตรวจหาคอลัมน์ที่ใช้กรองข้อมูล
        columns_cursor = district_connection.cursor()
        resources.append(columns_cursor)
        columns_cursor.execute(
            f"SELECT * FROM {_quote_dynamic_identifier(source_table)} LIMIT 0"
        )
        if not columns_cursor.description:
            raise RuntimeError(f"ไม่พบคอลัมน์ในตาราง {source_table}")
        source_columns = [column[0] for column in columns_cursor.description]
        columns_cursor.fetchall()
        if len(set(source_columns)) != len(source_columns):
            raise RuntimeError(f"ตาราง {source_table} มีชื่อคอลัมน์ซ้ำ")

        source_by_lower = {column.lower(): column for column in source_columns}
        hospcode_column = None
        for candidate in ("hospcode", "pcucodeperson"):
            if candidate in source_by_lower:
                hospcode_column = source_by_lower[candidate]
                break
        update_column = source_by_lower.get(UPDATE_COLUMN_NAME)
        synced_at_column = source_by_lower.get(SYNCED_AT_COLUMN_NAME)

        where_clauses = []
        where_params = []
        scope_text = "ทั้งหมด"

        # ขอบเขต รพ.สต. (กรองเฉพาะ hospcode ที่เลือก)
        if valid_codes is not None:
            if hospcode_column is None:
                raise ValueError(
                    f"ไม่พบคอลัมน์ hospcode หรือ pcucodeperson ใน {source_table}; "
                    "ไม่สามารถกรองสถานบริการที่เลือกได้ จะไม่มีการส่งข้อมูล"
                )
            placeholders = ", ".join(["%s"] * len(valid_codes))
            where_clauses.append(
                f"{_quote_dynamic_identifier(hospcode_column)} IN ({placeholders})"
            )
            where_params.extend(valid_codes)
            scope_text = "เฉพาะที่เลือก"

        if source_filter is not None:
            filter_columns = source_filter.get("columns") or []
            filter_keys = source_filter.get("keys") or []
            if not filter_columns or not filter_keys:
                raise ValueError("ตัวกรองแถวที่นำเข้าต้องมีคอลัมน์และ Primary Key")
            resolved_columns = []
            for column in filter_columns:
                safe_column = _validate_dynamic_identifier(
                    column, "คอลัมน์ Primary Key"
                )
                resolved = source_by_lower.get(safe_column.lower())
                if resolved is None:
                    raise ValueError(
                        f"ไม่พบคอลัมน์ Primary Key {safe_column} ใน {source_table}"
                    )
                resolved_columns.append(resolved)
            normalized_keys = []
            seen_keys = set()
            for key in filter_keys:
                key = tuple(key)
                if len(key) != len(resolved_columns) or any(
                    value is None for value in key
                ):
                    raise ValueError("รูปแบบ Primary Key ของรายการนำเข้าไม่ถูกต้อง")
                if key not in seen_keys:
                    seen_keys.add(key)
                    normalized_keys.append(key)
            column_sql = ", ".join(
                _quote_dynamic_identifier(column) for column in resolved_columns
            )
            key_sql = ", ".join(
                "(" + ", ".join(["%s"] * len(resolved_columns)) + ")"
                for _ in normalized_keys
            )
            where_clauses.append(f"({column_sql}) IN ({key_sql})")
            where_params.extend(
                value for key in normalized_keys for value in key
            )
            scope_text += " | เฉพาะ Primary Key ที่นำเข้า"

        # โหมดข้อมูล: Incremental กรองเฉพาะรายการที่เพิ่งอัปเดต
        if sync_options["sync_mode"] == "incremental":
            cutoff_expr = (
                None if cutoff is not None
                else _incremental_cutoff_sql(sync_options["incremental_days"])
            )
            incremental_parts = []
            if update_column is not None:
                if cutoff_expr is not None:
                    incremental_parts.append(
                        f"{_quote_dynamic_identifier(update_column)} >= {cutoff_expr}"
                    )
                else:
                    incremental_parts.append(
                        f"{_quote_dynamic_identifier(update_column)} >= %s"
                    )
                    where_params.append(cutoff)
            if synced_at_column is not None:
                if cutoff_expr is not None:
                    incremental_parts.append(
                        f"{_quote_dynamic_identifier(synced_at_column)} >= {cutoff_expr}"
                    )
                else:
                    incremental_parts.append(
                        f"{_quote_dynamic_identifier(synced_at_column)} >= %s"
                    )
                    where_params.append(cutoff)
            if incremental_parts:
                where_clauses.append("(" + " OR ".join(incremental_parts) + ")")
            else:
                _dynamic_report(
                    task_code,
                    f"ไม่พบคอลัมน์ {UPDATE_COLUMN_NAME}/{SYNCED_AT_COLUMN_NAME} "
                    f"ใน {source_table} → ดึงแบบเต็ม",
                    0, 0, progress_callback
                )

        where_sql = ""
        if where_clauses:
            where_sql = " WHERE " + " AND ".join(where_clauses)
        query_params = tuple(where_params) or None

        count_cursor = district_connection.cursor()
        resources.append(count_cursor)
        count_cursor.execute(
            f"SELECT COUNT(*) FROM {_quote_dynamic_identifier(source_table)}{where_sql}",
            query_params,
        )
        total_rows = int(count_cursor.fetchone()[0])

        source_cursor = district_connection.cursor()
        resources.append(source_cursor)
        source_cursor.execute(
            f"SELECT * FROM {_quote_dynamic_identifier(source_table)}{where_sql}",
            query_params,
        )
        if not source_cursor.description:
            raise RuntimeError(f"ไม่พบคอลัมน์ในตาราง {source_table}")
        source_columns = [column[0] for column in source_cursor.description]
        if len(set(source_columns)) != len(source_columns):
            raise RuntimeError(f"ตาราง {source_table} มีชื่อคอลัมน์ซ้ำ")

        mode_text = (
            "Incremental" if sync_options["sync_mode"] == "incremental" else "Full"
        )
        _dynamic_report(
            task_code,
            f"โหมด: {mode_text} | ขอบเขต: {scope_text} -> "
            f"พบข้อมูลต้องส่ง {total_rows} รายการ",
            total_rows, total_rows, progress_callback
        )
        _dynamic_report(
            task_code,
            f"Step 2: อ่าน {source_table} ({len(source_columns)} คอลัมน์, {total_rows} แถว)",
            0,
            total_rows,
            progress_callback
        )

        hostatom_connection = get_district_sync_hostatom_connection(hostatom_db)
        resources.append(hostatom_connection)
        host_cursor = hostatom_connection.cursor()
        resources.append(host_cursor)
        lock_key = f"{hostatom_db.get('database', '')}:{staging_table}".encode("utf-8")
        host_lock_name = "district_sync_" + hashlib.sha256(lock_key).hexdigest()[:32]
        host_cursor.execute("SELECT GET_LOCK(%s, %s)", (host_lock_name, 30))
        lock_result = host_cursor.fetchone()
        if not lock_result or lock_result[0] != 1:
            raise TimeoutError(f"ล็อก staging table {staging_table} ไม่สำเร็จภายใน 30 วินาที")
        host_lock_acquired = True
        _dynamic_report(task_code, f"Step 3: ล็อก {staging_table} สำเร็จ", 0, total_rows, progress_callback)
        host_cursor.execute(f"TRUNCATE TABLE {_quote_dynamic_identifier(staging_table)}")
        hostatom_connection.commit()

        host_cursor.execute(f"SELECT * FROM {_quote_dynamic_identifier(staging_table)} LIMIT 0")
        if not host_cursor.description:
            raise RuntimeError(f"ไม่พบคอลัมน์ใน staging table {staging_table}")
        staging_columns = [column[0] for column in host_cursor.description]
        host_cursor.fetchall()
        staging_by_lower = {column.lower(): column for column in staging_columns}
        transfer_columns = [
            (source_column, staging_by_lower[source_column.lower()])
            for source_column in source_columns
            if source_column.lower() in staging_by_lower
            and source_column.lower() not in ("batch_id", "uploaded_at")
        ]
        skipped_columns = [
            column for column in source_columns
            if column.lower() not in staging_by_lower
        ]
        if skipped_columns:
            _dynamic_report(
                task_code,
                f"Step 3: ข้ามคอลัมน์ที่ไม่มีใน staging: {', '.join(skipped_columns)}",
                0,
                total_rows,
                progress_callback
            )
        if not transfer_columns:
            raise RuntimeError("ไม่พบคอลัมน์ร่วมกันระหว่าง source table และ staging table")

        batch_id_column = staging_by_lower.get("batch_id")
        insert_columns = [target for _, target in transfer_columns]
        if batch_id_column:
            insert_columns.append(batch_id_column)
        insert_sql = (
            f"INSERT INTO {_quote_dynamic_identifier(staging_table)} "
            f"({', '.join(_quote_dynamic_identifier(column) for column in insert_columns)}) "
            f"VALUES ({', '.join(['%s'] * len(insert_columns))})"
        )
        source_indexes = {column: index for index, column in enumerate(source_columns)}
        batch_id = uuid.uuid4().hex
        _host_started_at = time.monotonic()
        _host_batch_no = 0
        _dynamic_report(task_code, f"Step 3: เริ่มส่งข้อมูลเข้า {staging_table} (ทั้งหมด {total_rows:,} แถว, Batch ละ {batch_size:,} แถว)", 0, total_rows, progress_callback)

        while True:
            if cancel_event is not None and cancel_event.is_set():
                # หยุดก่อน merge: staging อาจมีข้อมูลครึ่งเดียว
                # จึงต้องรายงานชัดว่า real table ยังไม่ถูกแตะต้องในรอบนี้
                _dynamic_report(
                    task_code,
                    f"ผู้ใช้สั่งหยุด — หยุดก่อนส่ง Batch ถัดไปเข้า {staging_table} "
                    f"(ส่งแล้ว {uploaded_rows}/{total_rows}) ยังไม่ merge ลง real table",
                    uploaded_rows, total_rows, progress_callback
                )
                return {
                    "success": False,
                    "cancelled": True,
                    "task_code": task_code,
                    "count": uploaded_rows,
                    "total": total_rows,
                    "message": (
                        f"ยกเลิกโดยผู้ใช้: ส่งเข้า staging แล้ว {uploaded_rows}/{total_rows} แถว "
                        f"ยังไม่เรียก {procedure_name} (real table ไม่ถูกแตะต้องในรอบนี้)"
                    ),
                }
            batch = source_cursor.fetchmany(batch_size)
            if not batch:
                break
            values = []
            for row in batch:
                row_values = tuple(
                    row[source_indexes[source_column]]
                    for source_column, _ in transfer_columns
                )
                if batch_id_column:
                    row_values += (batch_id,)
                values.append(row_values)
            host_cursor.executemany(insert_sql, values)
            hostatom_connection.commit()
            uploaded_rows += len(batch)
            _host_batch_no += 1
            _host_detail = _batch_detail(
                _host_started_at, _host_batch_no, len(batch), uploaded_rows, total_rows
            )
            _dynamic_report(
                task_code,
                f"Step 3: ส่งเข้า {staging_table} ({uploaded_rows:,}/{total_rows:,}) "
                f"(Batch ที่ {_host_batch_no}, +{len(batch):,} แถว)",
                uploaded_rows,
                total_rows,
                progress_callback,
                detail=_host_detail,
            )

        if cancel_event is not None and cancel_event.is_set():
            return {
                "success": False,
                "cancelled": True,
                "task_code": task_code,
                "count": uploaded_rows,
                "total": total_rows,
                "message": (
                    f"ยกเลิกโดยผู้ใช้ก่อน merge: ข้อมูลใน staging ครบ {uploaded_rows} แถว "
                    f"แต่ยังไม่เรียก {procedure_name} (real table ไม่ถูกแตะต้องในรอบนี้)"
                ),
            }
        _dynamic_report(
            task_code,
            f"Step 4: เรียก {procedure_name} เพื่อ merge ลง real table",
            uploaded_rows,
            total_rows,
            progress_callback
        )
        procedure_cursor = hostatom_connection.cursor()
        resources.append(procedure_cursor)
        procedure_cursor.callproc(procedure_name)
        for result_cursor in procedure_cursor.stored_results():
            result_cursor.fetchall()
            result_cursor.close()
        hostatom_connection.commit()
        result = {
            "success": True,
            "task_code": task_code,
            "count": uploaded_rows,
            "message": f"สำเร็จ: ส่ง {uploaded_rows} แถวและเรียก {procedure_name} แล้ว",
        }
        _dynamic_report(
            task_code,
            f"Step 4: merge สำเร็จ ({uploaded_rows} แถว)",
            uploaded_rows,
            total_rows,
            progress_callback
        )
        return result
    except Exception as error:
        if district_connection is not None:
            try:
                district_connection.rollback()
            except Error as rollback_error:
                log_error(f"[{task_code}] rollback MySQL อำเภอล้มเหลว: {rollback_error}")
        if hostatom_connection is not None:
            try:
                hostatom_connection.rollback()
            except Error as rollback_error:
                log_error(f"[{task_code}] rollback Host DB ล้มเหลว: {rollback_error}")
        log_error(f"[{task_code}] Pipeline ล้มเหลว: {error}")
        raise
    finally:
        if host_lock_acquired and hostatom_connection is not None:
            release_cursor = None
            try:
                release_cursor = hostatom_connection.cursor()
                release_cursor.execute("SELECT RELEASE_LOCK(%s)", (host_lock_name,))
                release_cursor.fetchone()
            except Error as error:
                log_error(f"[{task_code}] ปลดล็อก staging table ไม่สำเร็จ: {error}")
            finally:
                if release_cursor is not None:
                    release_cursor.close()
        _close_dynamic_resources(resources)
def _load_active_mappings(district_db):
    return [
        row for row in get_sql_mappings(district_db)
        if bool(row.get("is_active"))
    ]


def _report_progress(progress_callback, message, current=0, total=0, detail=None):
    if progress_callback is not None:
        try:
            progress_callback(message, current, total, detail)
        except TypeError:
            progress_callback(message, current, total)


def _batch_detail(started_at, batch_no, batch_rows, uploaded_rows, total_rows):
    """สร้าง dict ตัวเลขละเอียดต่อ Batch ให้หน้าจอและ Log ใช้ร่วมกัน"""
    elapsed = max(0.0, time.monotonic() - started_at) if started_at else 0.0
    remaining = None
    eta_sec = None
    rate = None
    if total_rows:
        remaining = max(0, int(total_rows) - int(uploaded_rows))
        if elapsed > 0 and uploaded_rows > 0:
            rate = uploaded_rows / elapsed
            eta_sec = remaining / rate if rate > 0 else None
    return {
        "batch_no": int(batch_no),
        "batch_rows": int(batch_rows),
        "uploaded": int(uploaded_rows),
        "total": int(total_rows or 0),
        "remaining": remaining,
        "elapsed_sec": round(elapsed, 2),
        "eta_sec": round(eta_sec, 1) if eta_sec is not None else None,
        "rows_per_sec": round(rate, 1) if rate else None,
    }


def _count_district_updated(mapping, district_db, hospcode, opts, cutoff=None):
    """นับจำนวนเรคคอร์ดในฐานอำเภอของ hospcode ที่อัปเดตตามช่วงเวลาที่กำหนด."""
    table = _validate_dynamic_identifier(
        mapping.get("district_table", mapping.get("local_source_table")),
        "district_table",
    )
    connection = get_district_connection(district_db)
    cursor = None
    try:
        cursor = connection.cursor()
        cursor.execute(f"SELECT * FROM {_quote_dynamic_identifier(table)} LIMIT 0")
        if not cursor.description:
            return 0
        columns = [column[0] for column in cursor.description]
        cursor.fetchall()
        lower = {column.lower() for column in columns}
        if "hospcode" not in lower and "pcucodeperson" not in lower:
            return 0
        hcol = "hospcode" if "hospcode" in lower else "pcucodeperson"
        where = f"{_quote_dynamic_identifier(hcol)} = %s"
        params = [hospcode]
        if "d_update" in lower:
            if cutoff is not None:
                where += (
                    f" AND {_quote_dynamic_identifier('d_update')} >= %s"
                )
                params.append(cutoff)
            else:
                where += (
                    f" AND {_quote_dynamic_identifier('d_update')} >= "
                    f"{_incremental_cutoff_sql(opts['incremental_days'])}"
                )
        cursor.execute(
            f"SELECT COUNT(*) FROM {_quote_dynamic_identifier(table)} "
            f"WHERE {where}",
            tuple(params),
        )
        return int(cursor.fetchone()[0])
    finally:
        if cursor is not None:
            cursor.close()
        connection.close()


def preview_incremental_counts(selected_hospitals, days_back, progress_callback=None,
                               cutoff=None, config=None):
    """
    ปุ่มที่ 1 (ตรวจเช็กข้อมูลใหม่): นับเรคคอร์ดที่อัปเดตจริงใน JHCIS และฐานอำเภอ
    คืน { counts: {code: {jhcis, district, errors}}, total_jhcis, total_district }
    """
    if config is None:
        config = load_config()
    district_db = get_district_db_config(config)
    jhcis_default = dict(config.get("jhcis_default", {}))
    opts = normalize_sync_options({
        "sync_mode": "incremental",
        "incremental_days": days_back,
        "hospital_scope": "selected_only",
    })
    mappings = _load_active_mappings(district_db)
    counts = {}
    errors = []
    total_jhcis = 0
    total_district = 0
    for hospital in selected_hospitals:
        code = str(hospital.get("code", "")).strip()
        jhcis_count = 0
        district_count = 0
        hospital_errors = []
        for mapping in mappings:
            task_code = str(mapping.get("task_code", "")).strip()
            if not str(mapping.get("jhcis_extract_sql") or "").strip():
                _report_progress(
                    progress_callback,
                    f"[{code}] / {task_code}: ข้าม JHCIS "
                    "เพราะยังไม่มี jhcis_extract_sql",
                )
                try:
                    district_count += _count_district_updated(
                        mapping, district_db, code, opts, cutoff
                    )
                except Exception as error:
                    message = (
                        f"{code} / {task_code}: เช็คฐานอำเภอล้มเหลว - {error}"
                    )
                    hospital_errors.append(message)
                    errors.append(message)
                    _report_progress(
                        progress_callback,
                        message,
                    )
                continue
            try:
                result = count_jhcis_incremental(
                    mapping, hospital, jhcis_default, opts, cutoff
                )
                jhcis_count += result["count"]
            except Exception as error:
                message = f"{code} / {task_code}: เช็ค JHCIS ล้มเหลว - {error}"
                hospital_errors.append(message)
                errors.append(message)
                _report_progress(
                    progress_callback,
                    message,
                )
            try:
                district_count += _count_district_updated(
                    mapping, district_db, code, opts, cutoff
                )
            except Exception as error:
                message = (
                    f"{code} / {task_code}: เช็คฐานอำเภอล้มเหลว - {error}"
                )
                hospital_errors.append(message)
                errors.append(message)
                _report_progress(
                    progress_callback,
                    message,
                )
        counts[code] = {"jhcis": jhcis_count, "district": district_count}
        if hospital_errors:
            counts[code]["errors"] = hospital_errors
        total_jhcis += jhcis_count
        total_district += district_count
        _report_progress(
            progress_callback,
            f"[{code}] {hospital.get('name', '')}: "
            f"JHCIS ใหม่={jhcis_count} | รอส่งขึ้น Cloud={district_count}",
        )
    return {
        "counts": counts,
        "total_jhcis": total_jhcis,
        "total_district": total_district,
        "errors": errors,
    }
def sync_incremental_to_district(selected_hospitals, days_back, progress_callback=None,
                                 cutoff=None, config=None):
    """
    ปุ่มที่ 2 (ส่งเข้าฐานอำเภอ)
    คืน { results: {code: {ok, sent, msg}}, total_sent }
    """
    if config is None:
        config = load_config()
    district_db = get_district_db_config(config)
    jhcis_default = dict(config.get("jhcis_default", {}))
    hostatom_db = dict(config.get("hostatom_db", {}))
    opts = normalize_sync_options({
        "sync_mode": "incremental",
        "incremental_days": days_back,
        "hospital_scope": "selected_only",
    })
    batch_size = int(hostatom_db.get("batch_size", 500))
    mappings = _load_active_mappings(district_db)
    results = {}
    total_sent = 0
    for hospital in selected_hospitals:
        code = str(hospital.get("code", "")).strip()
        sent = 0
        ok = True
        messages = []
        for mapping in mappings:
            task_code = str(mapping.get("task_code", "")).strip()
            if not str(mapping.get("jhcis_extract_sql") or "").strip():
                messages.append(
                    f"{task_code}: ข้าม JHCIS (ยังไม่มี jhcis_extract_sql)"
                )
                _report_progress(
                    progress_callback,
                    f"[{code}] / {task_code}: ข้ามการดึง JHCIS "
                    "เพราะยังไม่มี jhcis_extract_sql",
                )
                continue
            try:
                _report = lambda m, c=0, t=0: _report_progress(progress_callback, f"[{code}] {m}")  # noqa: E731
                result = sync_jhcis_to_district(
                    mapping, hospital, jhcis_default, district_db,
                    batch_size=batch_size,
                    progress_callback=_report,
                    sync_options=opts,
                    cutoff=cutoff,
                    cancel_event=cancel_event,
                )
                sent += result["count"]
                message = f"{task_code}: {result['count']}"
                if result.get("excluded_count") is not None:
                    message += f" (คัดออก {result['excluded_count']} แถว)"
                messages.append(message)
            except Exception as error:
                ok = False
                messages.append(f"{task_code}: ล้มเหลว - {error}")
        results[code] = {"ok": ok, "sent": sent, "msg": "; ".join(messages)}
        total_sent += sent
        _report_progress(
            progress_callback,
            f"[{code}] {hospital.get('name', '')}: ส่งเข้าฐานอำเภอสำเร็จ {sent} แถว",
        )
    return {"results": results, "total_sent": total_sent}


def sync_incremental_to_cloud(selected_hospitals, days_back, progress_callback=None,
                              cutoff=None, config=None):
    """
    ปุ่มที่ 3 (ส่งขึ้น Cloud DB)
    คืน { results: {code: {ok, sent, msg}}, total_sent, all_ok }
    """
    if config is None:
        config = load_config()
    district_db = get_district_db_config(config)
    opts = normalize_sync_options({
        "sync_mode": "incremental",
        "incremental_days": days_back,
        "hospital_scope": "selected_only",
    })
    selected_hospcodes = [
        str(hospital.get("code", "")).strip()
        for hospital in selected_hospitals
        if str(hospital.get("code", "")).strip()
    ]
    if not selected_hospcodes:
        raise ValueError("ไม่มี hospcode ของสถานบริการที่เลือก จะไม่มีการส่งข้อมูล")
    sync_config = {
        "district_db": district_db,
        "hostatom_db": dict(config.get("hostatom_db", {})),
    }
    mappings = _load_active_mappings(district_db)
    if not mappings:
        raise ValueError("ไม่พบ Mapping ที่เปิดใช้งานใน sql_mapping")
    total_sent = 0
    failed_jobs = []
    for mapping in mappings:
        task_code = str(mapping.get("task_code", "")).strip()
        try:
            def _report(message, current=0, total=0):
                _report_progress(progress_callback, f"[Cloud] {message}")

            result = run_sync_task(
                mapping, config=sync_config, progress_callback=_report,
                sync_options=opts, selected_hospcodes=selected_hospcodes,
                cutoff=cutoff,
            )
            total_sent += result.get("count", 0)
            _report_progress(
                progress_callback, f"[Cloud] {task_code}: {result.get('message', 'สำเร็จ')}"
            )
        except Exception as error:
            failed_jobs.append(f"{task_code}: {error}")
            _report_progress(progress_callback, f"[Cloud] {task_code}: ล้มเหลว - {error}")
    all_ok = not failed_jobs and bool(mappings)
    per_code = total_sent // max(1, len(selected_hospcodes)) if all_ok else 0
    results = {}
    for code in selected_hospcodes:
        results[code] = {
            "ok": all_ok,
            "sent": total_sent,
            "msg": (
                f"ส่งขึ้น Cloud DB สำเร็จ {per_code} แถว (รวม {total_sent})"
                if all_ok else "ล้มเหลว: " + "; ".join(failed_jobs)
            ),
        }
    if all_ok and total_sent > 0:
        # บันทึกเฉพาะเมื่อส่งสำเร็จจริง จะได้ไม่ข้ามข้อมูลรอบหน้า
        try:
            config["last_incremental_sync_at"] = datetime.now().isoformat(timespec="seconds")
            save_config(config)
        except Exception:
            pass
    return {"results": results, "total_sent": total_sent, "all_ok": all_ok}