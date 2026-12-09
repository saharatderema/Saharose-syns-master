#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
main.py - หน้าต่างหลักของโปรแกรม SAHARose Sync Master (ระบบลิงค์ข้อมูลอัตโนมัติ)
รองรับการซิงค์แบบ Manual, Auto-Schedule และการแจ้งเตือนทาง Telegram / LINE
"""

import logging
import os
import subprocess
import sys


def _run_with_project_venv():
    venv_dir = os.path.join(os.path.dirname(os.path.abspath(__file__)), ".venv")
    windows_executable = (
        "pythonw.exe" if os.path.basename(sys.executable).lower() == "pythonw.exe"
        else "python.exe"
    )
    executable = (
        os.path.join(venv_dir, "Scripts", windows_executable)
        if os.name == "nt" else os.path.join(venv_dir, "bin", "python")
    )
    if not os.path.isfile(executable) or os.path.samefile(sys.prefix, venv_dir):
        return None
    try:
        return subprocess.call([executable, os.path.abspath(__file__), *sys.argv[1:]])
    except OSError as error:
        message = f"Cannot start project virtual environment: {error}"
        if sys.stderr is None:
            from tkinter import messagebox as startup_messagebox
            startup_messagebox.showerror("Application startup failed", message)
        else:
            print(message, file=sys.stderr)
        return 1


if __name__ == "__main__" and not getattr(sys, "frozen", False):
    exit_code = _run_with_project_venv()
    if exit_code is not None:
        sys.exit(exit_code)

if sys.platform == "win32":
    import ctypes

    try:
        _dpi_result = ctypes.windll.shcore.SetProcessDpiAwareness(1)
        if _dpi_result and (_dpi_result & 0xFFFFFFFF) != 0x80070005:
            logging.warning("SetProcessDpiAwareness failed: 0x%08X", _dpi_result & 0xFFFFFFFF)
    except (AttributeError, OSError) as error:
        logging.warning("Windows DPI awareness unavailable: %s", error)

import tkinter as tk
from tkinter import filedialog, messagebox, simpledialog
import copy
import json
import queue
import re
import threading
import time
from datetime import datetime

from app_paths import get_app_dir

if getattr(sys, "frozen", False):
    os.chdir(get_app_dir())

try:
    import schedule
except ImportError:
    schedule = None

try:
    import winreg
except ImportError:
    winreg = None

from mysql.connector import Error

from sync_engine import (
    load_config, save_config, check_vpn_port, get_jhcis_connection,
    get_hostatom_connection, test_hostatom_connection, extract_person_from_jhcis,
    upsert_person_to_hostatom, sync_hospital, sync_hospitals, get_jhcis_tables,
    get_jhcis_table_columns, preview_person_sql, validate_read_only_select,
    get_hospital_port, get_district_db_config,
    test_district_connection, test_district_sync_hostatom_connection,
    get_sql_mappings, save_sql_mapping, delete_sql_mapping,
    get_mapping_primary_keys, save_mapping_primary_keys, mapping_sql_fingerprint,
    inspect_jhcis_select_columns, inspect_jhcis_mapping_sources, execute_generated_ddl,
    run_sync_task, sync_jhcis_to_district, count_jhcis_incremental,
    normalize_sync_options, log_info, log_error, setup_logging
)
from file_importer_43 import (
    F43ImportPartialError, scan_import_files, validate_import_entries,
    import_selected_files,
)
from f43_standard_registry import (
    F43_ADDITIONAL_MAPPING_CODES, F43_BY_CODE, F43_FILES, STANDARD_VERSION,
)
from schema_provisioner import (
    create_default_mappings, inspect_43_tables, inspect_mapping_columns,
    inspect_mapping_column_comparison, inspect_all_mapping_readiness, provision_43_tables,
)
from ddl_generator import (
    SUPPORTED_COLUMN_TYPES, generate_mapping_scripts, suggested_column_type
)
from notifier import send_notification
from district_sync_ui import DistrictSyncWindow
from incremental_window import IncrementalSyncPanel

# Import UI Theme System
from ui_theme import (
    init_theme, setup_default_fonts, widgets as ttk,
    ContentStack, FONTS,
    SidebarNavigation, TabbedPages, ToastManager, Colors, Spacing, VSpacing, Icons,
    create_card, create_section, create_card_section,
    create_primary_button, create_secondary_button, create_ghost_button,
    create_danger_button, create_success_button, create_warning_button,
    create_small_button, create_large_button,
    create_heading_label, create_title_label, create_muted_label, create_caption_label,
    create_status_label, create_treeview, create_progressbar,
    create_teal_button, create_orange_button, create_info_button,
    add_tooltip, center_window,
    apply_appearance_mode
)

CONFIG_FILE = "config.json"
APP_VERSION = "1.0.0"
APP_NAME = "SAHARose Sync Master"
PERSON_MAPPING_FIELDS = (
    "pcucodeperson",
    "pid",
    "cid",
    "prename",
    "fname",
    "lname",
    "sex",
    "birth",
    "typelive",
    "dischargetype",
    "d_update",
)
STARTUP_REGISTRY_KEY = r"Software\Microsoft\Windows\CurrentVersion\Run"
STARTUP_REGISTRY_VALUE = "SAHARose Sync Master"
DATABASE_STATUS_REFRESH_INTERVAL_MS = 60 * 1000


class _F43UploadError(RuntimeError):
    def __init__(self, uploaded_count, cause):
        self.uploaded_count = uploaded_count
        super().__init__(str(cause))


class _ProcessMonitorHandler(logging.Handler):
    """Forward application log records to the UI without touching Tk from workers.

    ส่งข้อความทุกระดับ (DEBUG ขึ้นไป) จากทุกโมดูลของแอปเข้า Queue
    พร้อมระดับ, ชื่อโมดูล และ traceback (ถ้ามี) เพื่อให้หน้าจอ
    แสดงรายละเอียดใกล้เคียงกับ Terminal/sync.log มากที่สุด
    """

    # โมดูลของแอปเอง (ไม่รวมไลบรารีภายนอก) — ขยายจากเดิมที่กรองแค่ 3 ไฟล์
    _APP_FILES = {
        "main.py", "sync_engine.py", "district_sync_ui.py",
        "file_importer_43.py", "schema_provisioner.py", "ddl_generator.py",
        "incremental_window.py", "notifier.py", "ui_theme.py",
        "ui_theme_widgets.py", "app_paths.py", "f43_standard_registry.py",
    }

    def __init__(self, message_queue):
        super().__init__(level=logging.DEBUG)
        self.message_queue = message_queue

    def emit(self, record):
        try:
            if os.path.basename(record.pathname).casefold() not in self._APP_FILES:
                return
            level_name = record.levelname
            # รูปแบบเดียวกับ Terminal: เวลา [ระดับ] [โมดูล] ข้อความ
            timestamp = datetime.fromtimestamp(record.created).strftime("%H:%M:%S")
            module = os.path.splitext(os.path.basename(record.pathname))[0]
            message = record.getMessage()
            text = f"{timestamp} [{level_name}] [{module}] {message}"
            if record.exc_info and record.exc_info[0] is not None:
                text += "\n" + "".join(
                    __import__("traceback").format_exception(
                        record.exc_info[0], record.exc_info[1], record.exc_info[2]
                    )
                ).rstrip()
            # เก็บระดับแยกไว้กับข้อความเพื่อให้หน้าจอกรอง/ให้สีได้แม่นยำ
            self.message_queue.put((record.levelno, text))
        except Exception:
            pass


def _windows_startup_command():
    if getattr(sys, "frozen", False):
        return subprocess.list2cmdline([sys.executable])

    script_path = os.path.abspath(__file__)
    interpreter = os.path.join(os.path.dirname(sys.executable), "pythonw.exe")
    if not os.path.isfile(interpreter):
        interpreter = sys.executable
    startup_code = "import os,runpy;os.chdir({!r});runpy.run_path({!r},run_name='__main__')".format(
        os.path.dirname(script_path), script_path
    )
    return subprocess.list2cmdline([interpreter, "-c", startup_code])


def _set_windows_startup(enabled):
    if winreg is None:
        raise OSError("การตั้งค่าเริ่มต้นพร้อม Windows ใช้ได้เฉพาะบน Windows")

    with winreg.CreateKeyEx(
        winreg.HKEY_CURRENT_USER,
        STARTUP_REGISTRY_KEY,
        0,
        winreg.KEY_SET_VALUE
    ) as key:
        if enabled:
            winreg.SetValueEx(
                key,
                STARTUP_REGISTRY_VALUE,
                0,
                winreg.REG_SZ,
                _windows_startup_command()
            )
        else:
            try:
                winreg.DeleteValue(key, STARTUP_REGISTRY_VALUE)
            except FileNotFoundError:
                pass

class JHCISPersonSyncApp:
    def __init__(self, root):
        self.root = root
        self.root.title(
            f"SAHARose Sync Master v{APP_VERSION} "
            "(ระบบลิงค์ข้อมูลอัตโนมัติ)"
        )
        # ตั้งค่าไอคอนหน้าต่าง (รองรับทั้ง .py และ .exe ผ่าน sys._MEIPASS)
        try:
            if getattr(sys, "frozen", False):
                icon_path = os.path.join(sys._MEIPASS, "app_icon.ico")
            else:
                icon_path = os.path.join(os.path.dirname(os.path.abspath(__file__)), "app_icon.ico")
            if os.path.exists(icon_path):
                self.root.iconbitmap(icon_path)
        except Exception:
            pass
        minimum_width = min(960, max(320, self.root.winfo_screenwidth() - 40))
        minimum_height = min(620, max(240, self.root.winfo_screenheight() - 60))
        self.root.minsize(minimum_width, minimum_height)
        center_window(self.root, 1280, 820)

        self.config_path = os.path.join(get_app_dir(), CONFIG_FILE)
        self.config = self._load_config_safe()
        apply_appearance_mode(self.config.get("appearance_mode", "dark"))
        self.theme = init_theme(root, self.config.get("ui_theme"))
        self.config.setdefault("district_sync_schedule", {
            "enabled": False, "sync_times": ["12:00", "17:00"], "notify_on_auto": True
        })
        self.config.setdefault("sync_options", normalize_sync_options(
            self.config.get("sync_options", {})
        ))
        self.district_sync_window = None
        self.start_with_windows = bool(self.config.get("start_with_windows", True))
        self.startup_error = None
        if winreg is not None:
            try:
                _set_windows_startup(self.start_with_windows)
            except OSError as e:
                self.startup_error = str(e)
        self.start_with_windows_var = tk.BooleanVar(value=self.start_with_windows)
        self.first_run = not bool(self.config.get("setup_completed", False))
        self._first_run_win = None
        self.schedule_thread = None
        self.schedule_running = False
        self.schedule_stop = threading.Event()
        self.sync_lock = threading.Lock()
        self.auto_sync_job_id = None
        self.vpn_indicator_states = {}
        self.vpn_blink_phase = False
        self.vpn_blink_job = None
        self.vpn_check_running = False
        self.database_status_check_job_id = None
        self.database_status_check_running = False
        # สถานะเชื่อมต่อฐานข้อมูลสำหรับปุ่มสีในกล่องการไหลข้อมูล (None=ยังไม่ตรวจ)
        self._db_conn_state = {"district": None, "cloud": None}
        self._db_conn_blink_job = None
        self._db_conn_blink_phase = False
        self.btn_stop_sync = None
        self.sync_cancel_event = None
        self.district_sync_window = None
        self.process_monitor_detail_var = None
        self.process_monitor_filter_var = None
        self._process_monitor_queue = queue.Queue()
        self._process_monitor_handler = None
        self._process_monitor_after_id = None
        self.import_entries = []
        self.import_busy = False
        self.import_event_queue = queue.Queue()
        self._import_event_after_id = None
        # คิวรวมสถานะการไหลข้อมูล (ปลุก UI ครั้งเดียวต่อรอบ ไม่ใช่ทุกข้อความ)
        self._data_flow_queue = queue.Queue()
        self._data_flow_after_id = None
        self.f43_setup_frame = None
        self.f43_setup_selection = set()
        self.f43_setup_status = {}
        self.f43_setup_busy = False
        self.f43_setup_status_loading = False
        self.f43_setup_status_loaded = False

        self._setup_styles()
        self._setup_ui()
        self._process_monitor_handler = _ProcessMonitorHandler(
            self._process_monitor_queue
        )
        # ไม่ตั้ง Formatter แยก — Handler สร้างรูปแบบเดียวกับ Terminal เอง
        # (เวลา [ระดับ] [โมดูล] ข้อความ + traceback) เพื่อไม่ให้ข้อความซ้ำ
        logging.getLogger().addHandler(self._process_monitor_handler)
        self._queue_process_monitor("พร้อมแสดงขั้นตอนการประมวลผล")
        # ไม่ตั้งเวลาเช็กคิววนซ้ำทุก 100ms — จะปลุกเฉพาะตอนมีข้อความใหม่
        # (ดู _queue_process_monitor) เพื่อลดการปลุก UI thread โดยไม่จำเป็น
        self._load_hospitals_to_tree()
        # โหมดประหยัดทรัพยากร: ไม่ตรวจ VPN อัตโนมัติตอนเปิดโปรแกรม และไม่มีวงจรกะพริบ
        # ผู้ใช้กดปุ่ม "ตรวจสอบ VPN" เองเมื่อต้องการ (สถานะคงเป็น "รอตรวจสอบ" จนกว่าจะกด)
        self._update_auto_status_label()

        if self.config.get("schedule", {}).get("enabled", False) and schedule:
            self._start_scheduler()

        self.root.protocol("WM_DELETE_WINDOW", self._on_closing)
        if self.config.get("district_sync_schedule", {}).get("enabled", False):
            self.root.after(500, self._open_district_sync)
        if self.first_run:
            self.root.after(350, self._open_first_run_setup)
        if self.startup_error:
            self.root.after(0, lambda error=self.startup_error: messagebox.showerror(
                "ตั้งค่าเริ่มพร้อม Windows ไม่สำเร็จ", error
            ))
        if self.theme.error:
            self.root.after(0, lambda error=self.theme.error: messagebox.showwarning(
                "ไม่สามารถใช้ธีมที่บันทึกไว้", error, parent=self.root
            ))

    def _load_config_safe(self):
        cfg = load_config()
        if not cfg:
            cfg = {
                # ธีมเริ่มต้นแบบ Dark iOS สบายตา (Dark / darkly)
                "appearance_mode": "dark",
                "ui_theme": "darkly",
                "hostatom_db": {
                    "host": "", "port": 3306, "database": "", "user": "", "password": "", "batch_size": 500
                },
                "jhcis_default": {
                    "port": 3333, "database": "jhcisdb", "user": "root", "password": ""
                },
                "schedule": {
                    "enabled": False, "sync_times": ["12:00", "16:30"],
                    "target_mode": "selected", "notify_on_auto": True
                },
                "person_mapping": {field: field for field in PERSON_MAPPING_FIELDS},
                "sync_options": {
                    "sync_mode": "full",
                    "incremental_days": 3,
                    "hospital_scope": "selected_only"
                },
                "start_with_windows": True,
                "notification": {
                    "telegram_enabled": False, "telegram_bot_token": "", "telegram_chat_id": "",
                    "line_enabled": False, "line_channel_token": "", "line_user_id": ""
                },
                "hospitals": []
            }
        return cfg

    def _setup_styles(self):
        """App-specific custom styles - base styles are handled by ui_theme"""
        style = ttk.Style()
        # App-specific treeview style for hospital list
        style.configure("Hospital.Treeview", rowheight=30, font=FONTS["BODY"])
        style.configure("Hospital.Treeview.Heading", font=FONTS["H3"])
        
        # Custom status indicator styles for VPN status
        style.configure("VPN.Online.TLabel", foreground=Colors.STATUS_ONLINE, font=FONTS["BODY"])
        style.configure("VPN.Offline.TLabel", foreground=Colors.STATUS_OFFLINE, font=FONTS["BODY"])
        style.configure("VPN.Warning.TLabel", foreground=Colors.STATUS_WARNING, font=FONTS["BODY"])
        style.configure("VPN.Syncing.TLabel", foreground=Colors.STATUS_SYNCING, font=FONTS["BODY"])
        style.configure(
            "Mapping.Treeview", font=FONTS["BODY"], rowheight=30,
            background=Colors.WHITE, fieldbackground=Colors.WHITE,
            foreground=Colors.TEXT_PRIMARY, borderwidth=0,
        )
        style.configure(
            "Mapping.Treeview.Heading", font=FONTS["BUTTON"], padding=(6, 4),
            relief="flat", background=Colors.GRAY_50, foreground=Colors.TEXT_PRIMARY,
        )
        style.map(
            "Mapping.Treeview", background=[("selected", Colors.PRIMARY_LIGHT)],
            foreground=[("selected", Colors.PRIMARY_STRONG)],
        )

        # Treeview tag styles for hospital status colors
        style.configure("HospitalRow.Online.Treeview", background=Colors.SUCCESS_LIGHT)
        style.configure("HospitalRow.Offline.Treeview", background=Colors.DANGER_LIGHT)
        style.configure("HospitalRow.Unknown.Treeview", background=Colors.GRAY_100)

    @staticmethod
    def _best_text_color(background):
        """เลือกสีตัวหนังสือ ขาว/ดำ ให้ตัดกับสีพื้นหลังมากที่สุด (อ่านชัดทุกบัตร)"""
        try:
            hex_color = str(background).lstrip("#")
            red = int(hex_color[0:2], 16)
            green = int(hex_color[2:4], 16)
            blue = int(hex_color[4:6], 16)
        except (TypeError, ValueError, IndexError):
            return Colors.ON_ACCENT
        luminance = (0.299 * red + 0.587 * green + 0.114 * blue) / 255.0
        return "#000000" if luminance > 0.62 else Colors.ON_ACCENT

    def _create_stat_card(self, parent, icon, title, value, color, subtitle="", foreground=None):
        """สร้างบัตรสถิติสำหรับแดชบอร์ดภาพรวม (ลดความสูง 50%)

        foreground: สีตัวหนังสือบนบัตร (ถ้าไม่ระบุ เลือกขาว/ดำอัตโนมัติ
        ให้ตัดกับสีพื้นบัตรมากที่สุด อ่านชัดทั้งโหมดมืดและโหมดสว่าง)
        """
        fg = foreground or self._best_text_color(color)
        card = tk.Frame(parent, background=color, padx=Spacing.XS, pady=Spacing.XS)
        card.columnconfigure(0, weight=1)

        # แถบไอคอนด้านบน - ลด pady
        tk.Label(
            card, text=icon, font=FONTS["HERO"],
            background=color, foreground=fg,
        ).grid(row=0, column=0, sticky=tk.W, pady=(0, 0))

        # หัวข้อบัตร - ลด pady
        tk.Label(
            card, text=title, font=FONTS["CAPTION"],
            background=color, foreground=fg,
        ).grid(row=1, column=0, sticky=tk.W, pady=(0, 0))

        # ค่าตัวเลขใหญ่
        value_var = tk.StringVar(value=str(value))
        tk.Label(
            card, textvariable=value_var, font=FONTS["HERO"],
            background=color, foreground=fg,
        ).grid(row=2, column=0, sticky=tk.W)

        # คำอธิบายย่อย (ถ้ามี) - ลด pady
        if subtitle:
            tk.Label(
                card, text=subtitle, font=FONTS["CAPTION"],
                background=color, foreground=fg,
            ).grid(row=3, column=0, sticky=tk.W, pady=(0, 0))

        card.value_var = value_var
        return card

    def _setup_ui(self):
        app_shell = ttk.Frame(self.root, style="App.TFrame")
        app_shell.pack(fill=tk.BOTH, expand=True, padx=Spacing.SM, pady=VSpacing.SM)
        app_shell.rowconfigure(0, weight=1)
        app_shell.columnconfigure(1, weight=1)

        self.content_notebook = ContentStack(
            app_shell, style="Content.TFrame"
        )
        self.content_notebook.grid(row=0, column=1, sticky=tk.NSEW)

        # พื้นหลังหน้าภาพรวมเป็นสีดำตามธีม (App.TFrame = BG_PRIMARY)
        hospitals_tab = ttk.Frame(self.content_notebook, style="App.TFrame")
        mapping_tab = ttk.Frame(self.content_notebook)
        # เฟรมธรรมดา (ไม่เลื่อน) เพื่อให้กล่องประมวลผลยึดติดส่วนล่างและเห็นตลอด
        control_tab = ttk.Frame(self.content_notebook)
        import_tab = ttk.Frame(self.content_notebook)
        settings_tab = ttk.Frame(self.content_notebook)
        developer_tab = ttk.Frame(self.content_notebook)
        self.settings_tab = settings_tab
        pages = (
            (hospitals_tab, "ภาพรวม"),
            (mapping_tab, "Mapping"),
            (control_tab, "ระบบนำเข้า Direct sync"),
            (import_tab, "📂 ระบบนำเข้า 43 แฟ้ม"),
            (settings_tab, "การตั้งค่า"),
            (developer_tab, "ผู้พัฒนา"),
        )
        for page, title in pages:
            self.content_notebook.add(page, text=title)
        SidebarNavigation(
            app_shell,
            self.content_notebook,
            (
                ("🏠", "ภาพรวม", hospitals_tab),
                ("🔗", "Mapping", mapping_tab),
                ("🔄", "ระบบนำเข้า Direct sync", control_tab),
                ("📂", "ระบบนำเข้า 43 แฟ้ม", import_tab),
                ("⚙️", "การตั้งค่า", settings_tab),
                ("ℹ️", "ผู้พัฒนา", developer_tab),
            ),
        ).grid(row=0, column=0, sticky=tk.NS, padx=(0, Spacing.SM))
        self._setup_developer_tab(developer_tab)

        settings_content = ttk.ScrollableFrame(
            settings_tab,
            fg_color="transparent",
            corner_radius=0,
            scrollbar_button_color=Colors.GRAY_300,
            scrollbar_button_hover_color=Colors.GRAY_400,
        )
        settings_content.pack(fill=tk.BOTH, expand=True)

        # === แถบด้านบน: การตั้งค่าและเครื่องมือ ===
        top_frame = ttk.LabelFrame(
            settings_content, text="⚙️ การตั้งค่าและเครื่องมือ", padding=10
        )
        top_frame.pack(fill=tk.X, padx=10, pady=5)

        btn_row1 = ttk.Frame(top_frame)
        btn_row1.pack(fill=tk.X, pady=1)

        ttk.Button(btn_row1, text="🏥 จัดการรายชื่อ รพ.สต.",
                   command=self._open_hospital_manager).pack(side=tk.LEFT, padx=5)
        ttk.Button(btn_row1, text="🔔 ตั้งค่าแจ้งเตือน",
                   command=self._open_notification_settings).pack(side=tk.LEFT, padx=5)

        btn_row2 = ttk.Frame(top_frame)
        btn_row2.pack(fill=tk.X, pady=1)
        ttk.Button(
            btn_row2,
            text="🏢 District Dynamic Sync",
            command=self._open_district_sync
        ).pack(side=tk.LEFT, padx=5)
        ttk.Button(
            btn_row2,
            text="🔍 ตรวจสอบการเชื่อมต่อ",
            command=self._open_first_run_setup
        ).pack(side=tk.LEFT, padx=5)

        theme_row = ttk.Frame(top_frame)
        theme_row.pack(fill=tk.X, pady=1)
        ttk.Button(
            theme_row,
            text="🌓 สลับธีม Light/Dark",
            command=self._toggle_appearance
        ).pack(side=tk.LEFT, padx=5)
        self.theme_var = tk.StringVar(value=self.theme.current_theme)
        self.theme_selector = ttk.Combobox(
            theme_row, textvariable=self.theme_var, state="readonly",
            values=self.theme.available_themes(), width=18,
        )
        self.theme_selector.pack(side=tk.LEFT, padx=5)
        self.theme_selector.bind("<<ComboboxSelected>>", self._on_theme_selected)

        district_frame = ttk.LabelFrame(
            top_frame, text="1️⃣ ตั้งค่าฐานข้อมูลอำเภอ (MySQL) — ขั้นแรก", padding=5
        )
        district_frame.pack(fill=tk.X, pady=2)
        district_fields_frame = ttk.Frame(district_frame)
        district_fields_frame.pack(fill=tk.X)
        for column in range(2):
            district_fields_frame.columnconfigure(column, weight=1)

        district_db = self.config.get("district_db", {})
        self.entry_district_host = self._add_database_setting(
            district_fields_frame, "Host:", district_db.get("host", ""), 18,
            row=0, column=0
        )
        self.entry_district_port = self._add_database_setting(
            district_fields_frame, "Port:", district_db.get("port", ""), 7,
            row=0, column=1
        )
        self.entry_district_db = self._add_database_setting(
            district_fields_frame, "Database:", district_db.get("database", ""), 15,
            row=1, column=0
        )
        self.entry_district_user = self._add_database_setting(
            district_fields_frame, "User:", district_db.get("user", ""), 12,
            row=1, column=1
        )
        self.entry_district_pass = self._add_database_setting(
            district_fields_frame, "Password:", district_db.get("password", ""), 12,
            show="*", row=2, column=0
        )
        district_actions = ttk.Frame(district_fields_frame)
        district_actions.grid(row=2, column=1, sticky=tk.SE, padx=Spacing.XS, pady=VSpacing.XS)
        self.btn_test_district_db = ttk.Button(
            district_actions, text="ทดสอบเชื่อมต่อ",
            command=self._test_district_database
        )
        self.btn_test_district_db.pack(side=tk.LEFT, padx=(0, 3))
        ttk.Button(
            district_actions, text="บันทึกตั้งค่า",
            command=self._save_district_db_settings
        ).pack(side=tk.LEFT, padx=(3, 0))
        self.district_db_status_var = tk.StringVar(value="")
        ttk.Label(
            district_frame, textvariable=self.district_db_status_var, anchor=tk.W
        ).pack(fill=tk.X, padx=6, pady=(1, 0))

        hostatom_frame = ttk.LabelFrame(
            top_frame, text="2️⃣ ตั้งค่าฐานข้อมูล Cloud DB (Host DB) — ขั้นที่สอง", padding=5
        )
        hostatom_frame.pack(fill=tk.X, pady=2)
        hostatom_fields_frame = ttk.Frame(hostatom_frame)
        hostatom_fields_frame.pack(fill=tk.X)
        for column in range(2):
            hostatom_fields_frame.columnconfigure(column, weight=1)

        hostatom_db = self.config.get("hostatom_db", {})
        self.entry_hostatom_host = self._add_database_setting(
            hostatom_fields_frame, "Host:", hostatom_db.get("host", ""), 18,
            row=0, column=0
        )
        self.entry_hostatom_port = self._add_database_setting(
            hostatom_fields_frame, "Port:", hostatom_db.get("port", 3306), 7,
            row=0, column=1
        )
        self.entry_hostatom_db = self._add_database_setting(
            hostatom_fields_frame, "Database:", hostatom_db.get("database", ""), 15,
            row=1, column=0
        )
        self.entry_hostatom_user = self._add_database_setting(
            hostatom_fields_frame, "User:", hostatom_db.get("user", ""), 12,
            row=1, column=1
        )
        self.entry_hostatom_pass = self._add_database_setting(
            hostatom_fields_frame, "Password:", hostatom_db.get("password", ""), 12,
            show="*", row=2, column=0
        )
        self.entry_hostatom_batch_size = self._add_database_setting(
            hostatom_fields_frame, "Batch Size:", hostatom_db.get("batch_size", 500), 6,
            row=2, column=1
        )
        hostatom_actions = ttk.Frame(hostatom_fields_frame)
        hostatom_actions.grid(row=3, column=0, columnspan=2, sticky=tk.E, padx=Spacing.XS)
        self.btn_test_hostatom_db = ttk.Button(
            hostatom_actions, text="ทดสอบเชื่อมต่อ",
            command=self._test_hostatom_database
        )
        self.btn_test_hostatom_db.pack(side=tk.LEFT, padx=(0, 3))
        ttk.Button(
            hostatom_actions, text="บันทึกตั้งค่า",
            command=self._save_hostatom_db_settings
        ).pack(side=tk.LEFT, padx=(3, 0))
        self.hostatom_db_status_var = tk.StringVar(value="")
        ttk.Label(
            hostatom_frame, textvariable=self.hostatom_db_status_var, anchor=tk.W
        ).pack(fill=tk.X, padx=6, pady=(1, 0))

        # === ระบบนำเข้า Direct sync: 2 แท็บ + กล่องประมวลผลร่วมด้านล่าง ===
        sync_opts = normalize_sync_options(self.config.get("sync_options", {}))
        # โหมด Full Sync ถูกกำหนดตายตัว (ไม่มีให้เลือกในหน้านี้)
        self.sync_mode_var = tk.StringVar(value="full")
        self.incremental_days_var = tk.StringVar(
            value=str(sync_opts["incremental_days"])
        )
        self.hospital_scope_var = tk.StringVar(value=sync_opts["hospital_scope"])

        control_root = ttk.Frame(control_tab)
        control_root.pack(fill=tk.BOTH, expand=True, padx=Spacing.MD, pady=VSpacing.SM)
        control_root.columnconfigure(0, weight=1)
        control_root.rowconfigure(0, weight=1, minsize=380)
        control_root.rowconfigure(1, weight=5, minsize=190)

        self.control_tabs = TabbedPages(
            control_root,
            on_change=lambda _key: control_root.after_idle(
                self._resize_sync_layout, control_root, full_scroll
            ),
        )
        self.control_tabs.grid(row=0, column=0, sticky=tk.NSEW)
        full_page = self.control_tabs.add(
            "full", "📦  ส่งข้อมูลทั้งหมด (Full Sync)", accent=Colors.PRIMARY
        )
        update_page = self.control_tabs.add(
            "update", "⚡  ส่งเฉพาะที่อัปเดต", accent=Colors.ORANGE
        )
        auto_page = self.control_tabs.add(
            "auto", "⏰  ตั้งเวลาซิงค์อัตโนมัติ", accent=Colors.PRIMARY
        )
        full_scroll = ttk.ScrollableFrame(
            full_page, fg_color="transparent", corner_radius=0
        )
        full_scroll.pack(fill=tk.BOTH, expand=True)
        self._build_full_sync_tab(full_scroll)
        self.incremental_panel = IncrementalSyncPanel(update_page, self)
        self._build_full_sync_auto(auto_page).pack(
            fill=tk.BOTH, expand=True, padx=Spacing.XS, pady=Spacing.XS
        )

        # กล่องประมวลผลร่วม: เห็นตลอดไม่ว่าจะอยู่แท็บไหน และขยายถึงด้านล่าง
        monitor_frame = create_card_section(
            control_root,
            title=f"{Icons.CHART} กล่องประมวลผล (แสดงความคืบหน้าของทั้ง 3 แท็บ)",
            padding=Spacing.SM,
        )
        monitor_frame.grid(row=1, column=0, sticky=tk.NSEW, pady=(VSpacing.SM, 0))
        monitor_frame.rowconfigure(1, weight=1)
        monitor_frame.columnconfigure(0, weight=1)

        monitor_toolbar = ttk.Frame(monitor_frame)
        monitor_toolbar.grid(row=0, column=0, sticky=tk.EW, pady=(0, VSpacing.XS))
        self.process_monitor_state_var = tk.StringVar(value="พร้อมทำงาน")
        self.process_state_badge = ttk.Label(
            monitor_toolbar, textvariable=self.process_monitor_state_var,
            font=FONTS["BUTTON"], padding=(12, 4), bootstyle="success-inverse",
        )
        self.process_state_badge.pack(side=tk.LEFT)
        # ตัวควบคุมรายละเอียด Log: โหมดแสดงผล + ตัวกรอง + คัดลอก/บันทึก
        self.process_monitor_detail_var = tk.StringVar(value="normal")
        ttk.Combobox(
            monitor_toolbar, textvariable=self.process_monitor_detail_var,
            state="readonly", width=13,
            values=("normal", "verbose", "errors"),
        ).pack(side=tk.LEFT, padx=(Spacing.SM, 0))
        create_muted_label(monitor_toolbar, text="ค้นหา:").pack(side=tk.LEFT, padx=(Spacing.SM, 2))
        self.process_monitor_filter_var = tk.StringVar(value="")
        ttk.Entry(
            monitor_toolbar, textvariable=self.process_monitor_filter_var, width=14
        ).pack(side=tk.LEFT)
        create_small_button(
            monitor_toolbar, text="คัดลอก Log", variant="Secondary",
            command=self._copy_process_monitor,
        ).pack(side=tk.LEFT, padx=(Spacing.SM, 0))
        create_small_button(
            monitor_toolbar, text="บันทึก Log", variant="Secondary",
            command=self._save_process_monitor,
        ).pack(side=tk.LEFT, padx=(Spacing.SM, 0))
        self.btn_stop_sync = create_small_button(
            monitor_toolbar, text="หยุดดำเนินการ", variant="Danger",
            command=self._request_stop_sync,
        )
        self.btn_stop_sync.pack(side=tk.RIGHT, padx=(Spacing.SM, 0))
        self.btn_stop_sync.configure(state=tk.DISABLED)
        create_small_button(
            monitor_toolbar, text="ล้างรายการ", variant="Secondary",
            command=self._clear_process_monitor,
        ).pack(side=tk.RIGHT)

        self.process_monitor_text = tk.Text(
            monitor_frame, height=4, wrap=tk.WORD,
            font=FONTS["BODY"], state=tk.DISABLED,
            background=Colors.BG_SECONDARY,
            foreground=Colors.TEXT_PRIMARY,
        )
        # กำหนด tag สีสำหรับข้อความในกล่องประมวลผล แยกตามระดับจริง
        self.process_monitor_text.tag_configure(
            "error", foreground=Colors.DANGER, font=FONTS.get("BODY") if isinstance(FONTS, dict) else None
        )
        self.process_monitor_text.tag_configure(
            "warn", foreground=Colors.WARNING, font=FONTS.get("BODY") if isinstance(FONTS, dict) else None
        )
        self.process_monitor_text.tag_configure(
            "debug", foreground=Colors.TEXT_MUTED, font=FONTS.get("BODY") if isinstance(FONTS, dict) else None
        )
        self.process_monitor_text.tag_configure(
            "ok", foreground=Colors.SUCCESS, font=FONTS.get("BODY") if isinstance(FONTS, dict) else None
        )
        self.process_monitor_text.tag_configure(
            "default", foreground=Colors.TEXT_PRIMARY, font=FONTS.get("BODY") if isinstance(FONTS, dict) else None
        )
        self.process_monitor_text.tag_configure(
            "progress", foreground=Colors.PRIMARY_STRONG, font=FONTS.get("BODY_BOLD") if isinstance(FONTS, dict) else None
        )
        self.process_monitor_text.grid(row=1, column=0, sticky=tk.NSEW)

        def resize_sync_layout(_event):
            self._resize_sync_layout(control_root, full_scroll)

        control_root.bind("<Configure>", resize_sync_layout, add="+")
        full_scroll.bind("<Configure>", resize_sync_layout, add="+")
        control_root.after_idle(
            self._resize_sync_layout, control_root, full_scroll
        )

        # ==================== หัวบัตรภาพรวม (พื้นดำตามธีม, ตัวหนังสือสีสันชัด) ====================
        header_bg = Colors.BG_PRIMARY
        # หัวข้อหลักสีน้ำเงินธีม (สว่าง #0A84FF บนพื้นดำ / เข้ม #0071E3 บนพื้นขาว)
        header_title_fg = Colors.PRIMARY
        header_sub_fg = Colors.TEXT_PRIMARY
        header_card = tk.Frame(hospitals_tab, background=header_bg, padx=Spacing.MD, pady=Spacing.MD)
        header_card.pack(fill=tk.X, padx=Spacing.MD, pady=(Spacing.MD, VSpacing.SM))
        header_card.columnconfigure(1, weight=1)

        tk.Label(
            header_card, text=f"{Icons.HOME}  ภาพรวมระบบ SAHARose Sync Master",
            font=FONTS["H1"], background=header_bg, foreground=header_title_fg,
        ).grid(row=0, column=0, sticky=tk.W)
        tk.Label(
            header_card,
            text=f"{APP_NAME} v{APP_VERSION}  •  ระบบลิงค์ข้อมูลอัตโนมัติสำหรับหน่วยบริการ",
            font=FONTS["BODY_BOLD"], background=header_bg, foreground=header_sub_fg,
        ).grid(row=1, column=0, sticky=tk.W)

        self.dashboard_status_var = tk.StringVar(value="✅ ระบบพร้อมทำงาน")
        self.dashboard_status_badge = tk.Label(
            header_card, textvariable=self.dashboard_status_var,
            font=FONTS["BODY_BOLD"], background=Colors.SUCCESS,
            foreground=self._best_text_color(Colors.SUCCESS),
            padx=Spacing.SM, pady=VSpacing.XXS,
        )
        self.dashboard_status_badge.grid(row=0, column=1, rowspan=2, sticky=tk.E, padx=(Spacing.MD, 0))

        # ==================== บัตรสถิติ (Stat Cards) ====================
        # ใช้ tk.Frame แทน ttk.Frame เพื่อให้แสดงสีพื้นหลังบัตรได้ถูกต้อง
        stats_frame = tk.Frame(hospitals_tab, background=Colors.BG_PRIMARY)
        stats_frame.pack(fill=tk.X, padx=Spacing.MD, pady=(0, VSpacing.SM))
        for i in range(6):
            stats_frame.columnconfigure(i, weight=1)

        self.stat_value_vars = {}
        # บัตร "รวม รพ.สต." ใช้พื้นการ์ดตามธีม (ดำในโหมดมืด) แทนสีฟ้า PRIMARY
        total_card_bg = Colors.BG_SECONDARY
        total_card_fg = Colors.TEXT_PRIMARY
        stat_defs = [
            ("total",  "รวม รพ.สต.", Icons.HOSPITAL, total_card_bg,   "0", "หน่วยบริการทั้งหมดในระบบ"),
            ("online", "ออนไลน์",     Icons.ONLINE,   Colors.SUCCESS,   "0", "VPN เชื่อมต่อปกติ"),
            ("offline","ออฟไลน์",     Icons.OFFLINE,  Colors.DANGER,    "0", "VPN ไม่สามารถเชื่อมต่อได้"),
            ("synced", "ซิงค์สำเร็จ", Icons.CHECK,    Colors.SUCCESS,   "0", "ข้อมูลถูกส่งครบถ้วนแล้ว"),
            ("pending","รอดำเนินการ", Icons.PENDING,  Colors.WARNING,   "0", "รอการซิงค์หรือตรวจสอบ"),
            ("error",  "ผิดพลาด",     Icons.ERROR,    Colors.DANGER,    "0", "พบข้อผิดพลาดในการซิงค์"),
        ]

        for i, (key, title, icon, color, default, subtitle) in enumerate(stat_defs):
            card_fg = total_card_fg if key == "total" else None
            card = self._create_stat_card(stats_frame, icon, title, default, color, subtitle, foreground=card_fg)
            card.grid(row=0, column=i, sticky=tk.NSEW, padx=Spacing.XS//2, pady=Spacing.XS//2)
            self.stat_value_vars[key] = card.value_var
        # ==================== สถานะการไหลข้อมูล ====================
        flow_frame = create_card_section(hospitals_tab, title=f"{Icons.CHART}  สถานะการไหลข้อมูล", padding=Spacing.MD)
        flow_frame.pack(fill=tk.X, padx=Spacing.MD, pady=(0, VSpacing.MD))
        flow_frame.columnconfigure(0, weight=1)
        flow_frame.columnconfigure(1, weight=1)

        self.data_flow_status_vars = {
            "jhcis_to_district": tk.StringVar(value="ยังไม่มีการดึงข้อมูล"),
            "district_to_cloud": tk.StringVar(value="ยังไม่มีการส่งข้อมูล"),
        }
        self.data_flow_progress_bars = {}
        self.data_flow_status_labels = {}
        # ปุ่มสถานะเชื่อมต่อฐานข้อมูล (เขียว=เชื่อมต่อสำเร็จ, แดง=ไม่เชื่อมต่อ/ยังไม่ตรวจ)
        self.data_flow_conn_buttons = {}
        self.data_flow_conn_vars = {
            "jhcis_to_district": tk.StringVar(value="🔴 ยังไม่ตรวจการเชื่อมต่อฐานอำเภอ"),
            "district_to_cloud": tk.StringVar(value="🔴 ยังไม่ตรวจการเชื่อมต่อ Cloud DB"),
        }
        for column, stage, title in (
            (0, "jhcis_to_district", f"{Icons.DOWNLOAD}  JHCIS ลูกข่าย  →  ฐานอำเภอ"),
            (1, "district_to_cloud", f"{Icons.UPLOAD}  ฐานอำเภอ  →  Cloud DB"),
        ):
            stage_frame = create_card_section(flow_frame, title=title, padding=Spacing.SM)
            stage_frame.grid(
                row=0, column=column, sticky=tk.EW, padx=Spacing.SM, pady=VSpacing.XS
            )
            stage_frame.columnconfigure(0, weight=1)

            conn_btn = tk.Button(
                stage_frame, textvariable=self.data_flow_conn_vars[stage],
                font=FONTS["BODY_BOLD"], anchor=tk.CENTER,
                background=Colors.DANGER, foreground=self._best_text_color(Colors.DANGER),
                activebackground=Colors.DANGER, activeforeground=self._best_text_color(Colors.DANGER),
                relief=tk.FLAT, borderwidth=0, padx=Spacing.SM, pady=VSpacing.XS,
                command=self._check_database_connections_automatically,
            )
            conn_btn.grid(row=0, column=0, sticky=tk.EW, pady=(0, VSpacing.XXS))
            self.data_flow_conn_buttons[stage] = conn_btn

            status_lbl = tk.Label(
                stage_frame, textvariable=self.data_flow_status_vars[stage],
                font=FONTS["BODY"], background=Colors.BG_SECONDARY,
                foreground=Colors.TEXT_PRIMARY, anchor=tk.W, justify=tk.LEFT,
                padx=Spacing.SM, pady=VSpacing.XS,
            )
            status_lbl.grid(row=1, column=0, sticky=tk.EW)
            self.data_flow_status_labels[stage] = status_lbl

            progress_bar = create_progressbar(stage_frame, mode="determinate", maximum=100)
            progress_bar.configure(value=0)
            progress_bar.grid(row=2, column=0, sticky=tk.EW, pady=(VSpacing.XXS, 0))
            self.data_flow_progress_bars[stage] = progress_bar
        # โหมดประหยัดทรัพยากร: ไม่ตรวจการเชื่อมต่อ DB อัตโนมัติตอนเปิดโปรแกรม
        # กดปุ่มสถานะสีในกล่องนี้เองเพื่อตรวจ (เขียว=สำเร็จ, แดง=ไม่สำเร็จ/ยังไม่ตรวจ)

        # ==================== ตารางรายชื่อหน่วยบริการ ====================
        # สถิติถูกเก็บใน self.stat_value_vars (กำหนดไว้ด้านบนแล้ว)
        tree_frame = create_card_section(hospitals_tab, title=f"{Icons.HOSPITAL}  รายชื่อ รพ.สต. และสถานะการซิงค์", padding=Spacing.MD)
        tree_frame.pack(fill=tk.BOTH, expand=True, padx=Spacing.MD, pady=(0, VSpacing.MD))
        tree_frame.columnconfigure(0, weight=1)
        tree_frame.rowconfigure(1, weight=1)

        columns = ("select", "code", "name", "ip", "vpn", "sync")
        self.tree = create_treeview(tree_frame, columns=columns, show="headings", selectmode="browse")
        self.tree.heading("select", text=f"{Icons.CHECK}  เลือก", command=lambda: self._toggle_all_selection())
        self.tree.heading("code", text=f"{Icons.HOSPITAL}  รหัส")
        self.tree.heading("name", text=f"{Icons.PATIENT}  ชื่อสถานพยาบาล")
        self.tree.heading("ip", text=f"{Icons.VPN}  Radmin IP")
        self.tree.heading("vpn", text=f"{Icons.NETWORK}  สถานะ VPN")
        self.tree.heading("sync", text=f"{Icons.SYNC}  ผลการซิงค์ล่าสุด")

        self.tree.column("select", width=60, anchor="center")
        self.tree.column("code", width=80, anchor="center")
        self.tree.column("name", width=260, anchor="w")
        self.tree.column("ip", width=140, anchor="center")
        self.tree.column("vpn", width=150, anchor="center")
        self.tree.column("sync", width=220, anchor="w")

        vsb = ttk.Scrollbar(tree_frame, orient="vertical", command=self._on_tree_scroll)
        self.vsb = vsb
        self.tree.configure(yscrollcommand=self._on_tree_yscroll)
        vsb.pack(side=tk.RIGHT, fill=tk.Y)
        self.tree.pack(side=tk.LEFT, fill=tk.BOTH, expand=True)

        # กำหนดสีพื้นหลังแถวตามสถานะ VPN
        self.tree.tag_configure("status_online", background=Colors.SUCCESS_LIGHT)
        self.tree.tag_configure("status_offline", background=Colors.DANGER_LIGHT)
        self.tree.tag_configure("status_unknown", background=Colors.GRAY_100)

        self.tree.bind("<Button-1>", self._on_tree_click)
        self._setup_sql_mapping_tab(mapping_tab)
        self._setup_43_import_tab(import_tab)
        self.content_notebook.bind(
            "<<NotebookTabChanged>>", self._on_main_notebook_tab_changed, add="+"
        )

        # แถบสถานะด้านล่าง
        self.status_var = tk.StringVar(value="พร้อมทำงาน")
        self.toast_var = tk.StringVar(value="")
        status_bar = ttk.Frame(self.root, style="Statusbar.TFrame")
        status_bar.pack(side=tk.BOTTOM, fill=tk.X, padx=Spacing.SM, pady=(0, VSpacing.SM))
        ttk.Label(
            status_bar, textvariable=self.status_var,
            style="Statusbar.TLabel", anchor=tk.W, padding=Spacing.SM
        ).pack(side=tk.LEFT, fill=tk.X, expand=True)
        toast_label = ttk.Label(
            status_bar, textvariable=self.toast_var, style="Toast.TLabel",
            anchor=tk.E, padding=(Spacing.SM, Spacing.XXS)
        )
        toast_label.pack(side=tk.RIGHT, padx=Spacing.XS)
        self.toast_manager = ToastManager(self.root, self.toast_var, toast_label)

    def _resize_sync_layout(self, control_root, full_scroll):
        weight, minsize = 1, 380
        monitor_weight = 5
        current = control_root.grid_rowconfigure(0)
        if current["weight"] != weight or current["minsize"] != minsize:
            control_root.rowconfigure(0, weight=weight, minsize=minsize)
        if control_root.grid_rowconfigure(1)["weight"] != monitor_weight:
            control_root.rowconfigure(1, weight=monitor_weight)

    def _build_full_sync_tab(self, page):
        """แท็บ 'ส่งข้อมูลทั้งหมด': ขอบเขตและการซิงค์ครบวงจร."""
        page.columnconfigure(0, weight=1)

        flow = create_card_section(
            page, title=f"{Icons.PIPELINE} ซิงค์ครบวงจร  JHCIS ➜ ฐานอำเภอ ➜ Host DB",
            padding=Spacing.SM,
        )
        flow.grid(row=1, column=0, sticky=tk.EW)
        create_muted_label(
            flow,
            text=(
                "ส่งทุก Mapping ที่เปิดใช้งานโดยไม่กรองตามวันที่ — "
                "ใช้ครั้งแรก หรือเมื่อข้อมูลไม่ตรงกัน"
            ),
        ).pack(anchor=tk.W, pady=(0, VSpacing.XS))

        main_row = ttk.Frame(flow)
        main_row.pack(fill=tk.X)
        self.btn_sync_manual = create_primary_button(
            main_row,
            text=f"{Icons.SYNC}  เริ่ม Full Sync (ทุก Mapping, 2 ขั้นตอน)",
            command=self._manual_sync, height=48,
        )
        self.btn_sync_manual.pack(side=tk.LEFT, padx=(0, Spacing.SM))
        add_tooltip(
            self.btn_sync_manual,
            "ส่งทุก Mapping ที่เปิดใช้งาน 2 ขั้นตอนต่อเนื่อง\n"
            "JHCIS ทุก รพ.สต. ที่อยู่ในขอบเขต ➜ ฐานอำเภอ ➜ Host DB",
        )
        self.btn_check_vpn = create_secondary_button(
            main_row, text=f"{Icons.VPN} ตรวจสอบ VPN",
            command=self._check_all_vpn, height=48,
        )
        self.btn_check_vpn.pack(side=tk.LEFT, padx=(0, Spacing.SM))

        step_row = ttk.Frame(flow)
        step_row.pack(fill=tk.X, pady=(VSpacing.SM, 0))
        create_caption_label(
            step_row, text="หรือส่งทุก Mapping ทีละขั้น:"
        ).pack(
            side=tk.LEFT, padx=(0, Spacing.SM)
        )
        self.btn_jhcis_to_district = create_secondary_button(
            step_row, text=f"{Icons.DOWNLOAD} ขั้นที่ 1  JHCIS ➜ ฐานอำเภอ",
            command=self._start_jhcis_to_district,
        )
        self.btn_jhcis_to_district.pack(side=tk.LEFT, padx=(0, Spacing.SM))
        self.btn_district_to_cloud = create_secondary_button(
            step_row, text=f"{Icons.UPLOAD} ขั้นที่ 2  ฐานอำเภอ ➜ Host DB",
            command=self._start_district_to_cloud,
        )
        self.btn_district_to_cloud.pack(side=tk.LEFT)

        scope = create_card_section(
            page,
            title=(
                f"{Icons.SYNC} ขอบเขตสถานบริการ "
                "(ใช้กับ Full Sync และ Auto-Schedule)"
            ),
            padding=Spacing.SM,
        )
        scope.grid(row=0, column=0, sticky=tk.EW, pady=(0, VSpacing.XS))
        scope_row = ttk.Frame(scope)
        scope_row.pack(fill=tk.X, pady=(VSpacing.XXS, VSpacing.SM))
        ttk.Radiobutton(
            scope_row, text="เฉพาะ รพ.สต. ที่เลือก",
            variable=self.hospital_scope_var, value="selected_only",
            command=self._on_hospital_scope_change,
        ).pack(side=tk.LEFT, padx=(0, Spacing.MD))
        ttk.Radiobutton(
            scope_row, text="ทุก รพ.สต. (ทั้งหมด)",
            variable=self.hospital_scope_var, value="all",
            command=self._on_hospital_scope_change,
        ).pack(side=tk.LEFT)
        scope_selection_row = ttk.Frame(scope)
        scope_selection_row.pack(fill=tk.X)
        self.sync_scope_summary_var = tk.StringVar(value="")
        create_muted_label(
            scope_selection_row,
            textvariable=self.sync_scope_summary_var,
            anchor=tk.W,
        ).pack(side=tk.LEFT, fill=tk.X, expand=True)
        self.btn_select_sync_hospitals = create_secondary_button(
            scope_selection_row,
            text="เลือก รพ.สต. ที่จะส่ง...",
            command=self._open_sync_hospital_selector,
        )
        self.btn_select_sync_hospitals.pack(side=tk.RIGHT)
        create_caption_label(
            scope, text="รายชื่อสถานบริการในขอบเขต (เลื่อนดูได้)"
        ).pack(anchor=tk.W, pady=(VSpacing.XS, 0))
        self.sync_scope_hospital_list = ttk.Text(
            scope, height=3, wrap=tk.WORD, font=FONTS["BODY"],
            fg_color=Colors.WHITE, state=tk.DISABLED,
        )
        self.sync_scope_hospital_list.pack(fill=tk.X)
        self._update_sync_scope_summary()

    def _build_full_sync_auto(self, parent):
        auto = create_card_section(
            parent, title=f"{Icons.SCHEDULE} Auto-Schedule (ส่งแบบ Full Sync ตามเวลาที่ตั้ง)",
            padding=Spacing.SM,
        )
        auto_row = ttk.Frame(auto)
        auto_row.pack(fill=tk.X)
        self.lbl_auto_status = create_muted_label(
            auto_row, text="สถานะ Auto: ยังไม่เปิดใช้งาน", anchor="w"
        )
        self.lbl_auto_status.pack(side=tk.LEFT, fill=tk.X, expand=True)
        create_ghost_button(
            auto_row, text=f"{Icons.SCHEDULE} ตั้งค่า Auto-Schedule",
            command=self._open_auto_schedule,
        ).pack(side=tk.RIGHT)
        self.chk_start_with_windows = ttk.Checkbutton(
            auto, text="เปิดโปรแกรมพร้อม Windows (ผู้ใช้ปัจจุบัน)",
            variable=self.start_with_windows_var,
            command=self._toggle_windows_startup,
        )
        self.chk_start_with_windows.pack(anchor=tk.W, pady=(VSpacing.XS, 0))
        if winreg is None:
            self.chk_start_with_windows.state(["disabled"])
        return auto

    @staticmethod
    def _format_terminal_progress(detail):
        """จัดรูปแบบตัวเลขละเอียดเป็นบล็อกสไตล์ Terminal พร้อมแถบความคืบหน้า"""
        if not isinstance(detail, dict):
            return ""
        uploaded = int(detail.get("uploaded", 0) or 0)
        total = int(detail.get("total", 0) or 0)
        batch_no = int(detail.get("batch_no", 0) or 0)
        batch_rows = int(detail.get("batch_rows", 0) or 0)
        remaining = detail.get("remaining")
        elapsed = float(detail.get("elapsed_sec", 0) or 0)
        eta = detail.get("eta_sec")
        rate = detail.get("rows_per_sec")
        if total > 0:
            pct = min(100.0, uploaded * 100.0 / total) if total else 0.0
            filled = int(pct / 100.0 * 20)
            bar = "█" * filled + "░" * (20 - filled)
            head = f"  [{bar}] {pct:5.1f}%  {uploaded:,}/{total:,} แถว"
        else:
            head = f"  บันทึกแล้ว {uploaded:,} แถว"
        parts = [head]
        if batch_no:
            parts.append(f"Batch ที่ {batch_no:,} (+{batch_rows:,} แถว)")
        if remaining is not None:
            parts.append(f"เหลือ {int(remaining):,} แถว")
        parts.append(f"เวลา {elapsed:,.1f} วินาที")
        if rate:
            parts.append(f"{float(rate):,.0f} แถว/วินาที")
        if eta is not None:
            parts.append(f"ETA {float(eta):,.0f} วินาที")
        return " | ".join(parts)

    def _queue_process_monitor(self, message, level=logging.INFO, detail=None):
        timestamp = datetime.now().strftime("%H:%M:%S")
        level_name = logging.getLevelName(level)
        # รูปแบบเดียวกับ Handler: เวลา [ระดับ] [main] ข้อความ
        self._process_monitor_queue.put(
            (int(level), f"{timestamp} [{level_name}] [main] {message}", detail)
        )
        # ปลุก UI ให้ระบายคิวเฉพาะตอนมีข้อความใหม่เท่านั้น (หน่วง 250ms รวมข้อความ
        # หลายบรรทัดในรอบเดียว ลดรอบวาดหน้าจอขณะซิงค์หนัก ๆ)
        if getattr(self, "_process_monitor_after_id", None) is None:
            try:
                self._process_monitor_after_id = self.root.after(
                    250, self._drain_process_monitor
                )
            except (tk.TclError, RuntimeError, AttributeError):
                pass

    def _drain_process_monitor(self):
        self._process_monitor_after_id = None
        try:
            if not self.root.winfo_exists():
                return
        except (tk.TclError, RuntimeError):
            return

        panel = getattr(self, "incremental_panel", None)
        sync_busy = self.sync_lock.locked()
        busy = (
            sync_busy or self.vpn_check_running
            or (panel is not None and panel.is_busy())
        )
        # ปุ่มหยุดในกล่องประมวลผลเปิดใช้เฉพาะตอนกำลังส่งข้อมูลจริง
        self._sync_stop_button_state(sync_busy)
        state = "⏳ กำลังประมวลผล..." if busy else "✅ พร้อมทำงาน"
        if self.process_monitor_state_var.get() != state:
            self.process_monitor_state_var.set(state)
            try:
                self.process_state_badge.configure(
                    bootstyle="warning-inverse" if busy else "success-inverse",
                )
            except (tk.TclError, AttributeError):
                pass

        messages = []
        # จำกัดงานต่อรอบ ไม่ให้ระบาย Log ยาวครั้งเดียวจนหน้าจอหยุดตอบสนอง
        while len(messages) < 60:
            try:
                item = self._process_monitor_queue.get_nowait()
            except queue.Empty:
                break
            # รองรับทั้งรูปแบบใหม่ (ระดับ, ข้อความ[, detail]) และข้อความเดิม
            if isinstance(item, tuple) and len(item) >= 2:
                level_no, msg = int(item[0]), str(item[1])
                item_detail = item[2] if len(item) > 2 and isinstance(item[2], dict) else None
            else:
                level_no, msg, item_detail = logging.INFO, str(item), None
            messages.append((level_no, msg, item_detail))

        if messages:
            self.process_monitor_text.configure(state=tk.NORMAL)
            has_error = False
            has_ok = False
            # โหมดรายละเอียดปัจจุบัน: normal / verbose / errors
            detail_mode = getattr(self, "process_monitor_detail_var", None)
            mode_value = ""
            try:
                mode_value = detail_mode.get() if detail_mode is not None else ""
            except Exception:
                mode_value = ""
            filter_text = ""
            filter_var = getattr(self, "process_monitor_filter_var", None)
            try:
                filter_text = (filter_var.get() or "").strip().casefold() if filter_var is not None else ""
            except Exception:
                filter_text = ""
            shown = 0
            _pending_tag = None
            _pending_parts = []

            def _flush_pending():
                if _pending_parts:
                    self.process_monitor_text.insert(tk.END, "".join(_pending_parts), _pending_tag)
                    _pending_parts.clear()

            def _append_tagged(text_value, tag_value):
                nonlocal _pending_tag
                if tag_value != _pending_tag:
                    _flush_pending()
                    _pending_tag = tag_value
                _pending_parts.append(text_value)

            for level_no, msg, item_detail in messages:
                # กรองตามโหมดรายละเอียด (DEBUG แสดงเฉพาะโหมดละเอียด)
                if mode_value == "verbose":
                    pass  # แสดงทุกระดับรวม DEBUG
                elif mode_value == "errors":
                    if level_no < logging.WARNING:
                        continue
                else:  # normal: INFO ขึ้นไป (ไม่แสดง DEBUG)
                    if level_no < logging.INFO:
                        continue
                if filter_text and filter_text not in msg.casefold():
                    continue
                upper = msg.upper()
                is_error = level_no >= logging.ERROR or any(
                    kw in upper
                    for kw in (
                        "ERROR", "ไม่สำเร็จ", "ผิดพลาด", "ล้มเหลว",
                        "FAIL", "ไม่พบ", "ไม่สามารถ", "ขัดข้อง",
                        "CRITICAL", "ผิดพลาดร้ายแรง",
                    )
                )
                is_warn = logging.WARNING <= level_no < logging.ERROR
                is_debug = level_no < logging.INFO
                is_ok = (
                    not is_error and not is_warn and any(
                        kw in upper
                        for kw in (
                            "สำเร็จ", "เสร็จสิ้น", "พร้อมทำงาน", "OK",
                            "COMPLETE", "แล้วเสร็จ",
                        )
                    )
                )
                if is_error:
                    has_error = True
                elif is_ok:
                    has_ok = True
                if is_error:
                    tag = "error"
                elif is_warn:
                    tag = "warn"
                elif is_debug:
                    tag = "debug"
                elif is_ok:
                    tag = "ok"
                else:
                    tag = "default"
                _append_tagged(msg + "\n", tag)
                shown += 1
                # บล็อกตัวเลขละเอียดสไตล์ Terminal (เฉพาะโหมดปกติ/ละเอียด)
                detail = item_detail if isinstance(item, tuple) else None
                if detail and mode_value in ("", "normal", "verbose"):
                    try:
                        block = self._format_terminal_progress(detail)
                    except Exception:
                        block = ""
                    if block:
                        _append_tagged(block + "\n", "progress")
            _flush_pending()

            # อัปเดตสี badge ตามสถานะข้อความในกล่องประมวลผล
            if has_error:
                self.process_monitor_state_var.set("❌ มีข้อผิดพลาด")
                try:
                    self.process_state_badge.configure(
                        text="❌ มีข้อผิดพลาด",
                        bootstyle="danger-inverse",
                    )
                except (tk.TclError, AttributeError):
                    pass
            elif has_ok and not has_error:
                self.process_monitor_state_var.set("✅ ปกติ")
                try:
                    self.process_state_badge.configure(
                        text="✅ ปกติ",
                        bootstyle="success-inverse",
                    )
                except (tk.TclError, AttributeError):
                    pass

            # แจ้งเมื่อข้อความถูกกรองออกทั้งหมด จะได้ไม่งงว่าทำไมจอไม่ขยับ
            if messages and shown == 0:
                self.process_monitor_text.insert(
                    tk.END,
                    "— (ข้อความรอบนี้ถูกกรองตามโหมดรายละเอียด/ตัวกรองปัจจุบัน) —\n",
                    "debug",
                )

            line_count = int(
                self.process_monitor_text.index("end-1c").split(".")[0]
            )
            # จำกัด 2,000 บรรทัดพอ ไม่ให้ Text widget หนักจนหน้าจอหน่วง
            if line_count > 2000:
                trim_to = line_count - 2000 + 1
                self.process_monitor_text.delete("1.0", f"{trim_to}.0")
                self.process_monitor_text.insert(
                    "1.0",
                    f"— (ตัดบรรทัดเก่าทิ้ง {trim_to - 1} บรรทัด เพื่อจำกัดหน่วยความจำหน้าจอ) —\n",
                    "debug",
                )
            self.process_monitor_text.see(tk.END)
            self.process_monitor_text.configure(state=tk.DISABLED)

        # ไม่ตั้งเวลาวนซ้ำ — ข้อความใหม่รอบถัดไปจะปลุกผ่าน
        # _queue_process_monitor เอง (id เป็น None แล้วตอนเข้าฟังก์ชันนี้)
        self._process_monitor_after_id = None
        if not self._process_monitor_queue.empty():
            try:
                self._process_monitor_after_id = self.root.after(
                    250, self._drain_process_monitor
                )
            except (tk.TclError, RuntimeError):
                self._process_monitor_after_id = None

    def _request_stop_sync(self):
        """สั่งหยุดการส่งข้อมูลที่กำลังทำงานอยู่ (แบบร่วมมือ ไม่ตัด Thread ตรง ๆ)"""
        window = getattr(self, "district_sync_window", None)
        requested = False
        if window is not None:
            try:
                requested = window.request_cancel() or requested
            except Exception:
                requested = False
        cancel_event = getattr(self, "sync_cancel_event", None)
        if cancel_event is not None:
            cancel_event.set()
            requested = True
        if requested:
            self._queue_process_monitor("ผู้ใช้สั่งหยุด — กำลังยกเลิกการส่งข้อมูล...")
            self.process_monitor_state_var.set("⏸ กำลังหยุด...")
            button = getattr(self, "btn_stop_sync", None)
            if button is not None:
                try:
                    button.configure(state=tk.DISABLED)
                except (tk.TclError, AttributeError):
                    pass
        return requested

    def _sync_stop_button_state(self, busy):
        button = getattr(self, "btn_stop_sync", None)
        if button is None:
            return
        try:
            button.configure(state=tk.NORMAL if busy else tk.DISABLED)
        except (tk.TclError, AttributeError):
            pass

    def _copy_process_monitor(self):
        text_widget = getattr(self, "process_monitor_text", None)
        if text_widget is None:
            return
        try:
            content = text_widget.get("1.0", "end-1c")
        except Exception:
            return
        if not content.strip():
            self._queue_process_monitor("ไม่มีข้อความในกล่องประมวลผลให้คัดลอก")
            return
        try:
            self.root.clipboard_clear()
            self.root.clipboard_append(content)
        except Exception as error:
            self._queue_process_monitor(f"คัดลอก Log ไม่สำเร็จ: {error}", logging.ERROR)
            return
        self._queue_process_monitor(
            f"คัดลอกข้อความในกล่องประมวลผลแล้ว ({len(content.splitlines())} บรรทัด)"
        )

    def _save_process_monitor(self):
        text_widget = getattr(self, "process_monitor_text", None)
        if text_widget is None:
            return
        try:
            content = text_widget.get("1.0", "end-1c")
        except Exception:
            return
        if not content.strip():
            messagebox.showwarning(
                "ไม่มีข้อความ", "ไม่มีข้อความในกล่องประมวลผลให้บันทึก", parent=self.root
            )
            return
        path = filedialog.asksaveasfilename(
            parent=self.root,
            title="บันทึก Log จากกล่องประมวลผล",
            defaultextension=".log",
            initialfile=f"process_monitor_{datetime.now():%Y%m%d_%H%M%S}.log",
            filetypes=[("Log file", "*.log"), ("Text file", "*.txt"), ("All files", "*.*")],
        )
        if not path:
            return
        try:
            with open(path, "w", encoding="utf-8") as handle:
                handle.write(content)
                if content and not content.endswith("\n"):
                    handle.write("\n")
        except OSError as error:
            messagebox.showerror("บันทึก Log ไม่สำเร็จ", str(error), parent=self.root)
            self._queue_process_monitor(f"บันทึก Log ไม่สำเร็จ: {error}", logging.ERROR)
            return
        self._queue_process_monitor(f"บันทึก Log จากกล่องประมวลผลแล้ว: {path}")

    def _clear_process_monitor(self):
        while True:
            try:
                self._process_monitor_queue.get_nowait()
            except queue.Empty:
                break
        self.process_monitor_text.configure(state=tk.NORMAL)
        self.process_monitor_text.delete("1.0", tk.END)
        self.process_monitor_text.configure(state=tk.DISABLED)

    def _setup_developer_tab(self, tab):
        frame = create_card_section(tab, title=f"{Icons.INFO} ข้อมูลผู้พัฒนา", padding=Spacing.XXL)
        frame.pack(expand=True, padx=Spacing.XXXL, pady=VSpacing.XXXL)
        create_muted_label(frame, "พัฒนาโดย").pack(pady=(0, VSpacing.SM))
        create_title_label(frame, "นายสหรัต เดเระมะ").pack(pady=VSpacing.XS)
        create_muted_label(frame, "ตำแหน่งนักวิชาการคอมพิวเตอร์ชำนาญการ").pack(pady=VSpacing.XS)
        create_muted_label(frame, "สสอ.เทพา").pack(pady=(VSpacing.XS, VSpacing.MD))
        create_muted_label(frame, f"{APP_NAME} v{APP_VERSION}").pack(pady=(VSpacing.SM, 0))

    def _add_database_setting(
        self, parent, label, value, width, show="", row=0, column=0
    ):
        field = ttk.Frame(parent)
        field.grid(
            row=row, column=column, sticky=tk.EW,
            padx=Spacing.XS, pady=VSpacing.XS
        )
        create_muted_label(field, text=label).pack(
            anchor=tk.W, pady=(0, VSpacing.XXS)
        )
        entry = ttk.Entry(field, width=width, show=show)
        entry.insert(0, str(value))
        entry.pack(fill=tk.X, expand=True, ipady=Spacing.XXS)
        return entry

    def _refresh_database_settings_fields(self):
        fields = (
            ("entry_district_host", "district_db", "host", ""),
            ("entry_district_port", "district_db", "port", ""),
            ("entry_district_db", "district_db", "database", ""),
            ("entry_district_user", "district_db", "user", ""),
            ("entry_district_pass", "district_db", "password", ""),
            ("entry_hostatom_host", "hostatom_db", "host", ""),
            ("entry_hostatom_port", "hostatom_db", "port", 3306),
            ("entry_hostatom_db", "hostatom_db", "database", ""),
            ("entry_hostatom_user", "hostatom_db", "user", ""),
            ("entry_hostatom_pass", "hostatom_db", "password", ""),
            ("entry_hostatom_batch_size", "hostatom_db", "batch_size", 500),
        )
        for attribute, section, key, default in fields:
            entry = getattr(self, attribute)
            entry.delete(0, tk.END)
            entry.insert(0, str(self.config.get(section, {}).get(key, default)))

    def _setup_sql_mapping_tab(self, tab):
        self.mapping_tab = tab
        self.sql_mapping_rows = []
        self.sql_mapping_loaded = False
        self.sql_mapping_loading = False
        self.sql_mapping_refresh_pending = False
        self.sql_mapping_full_refresh_pending = False
        self.sql_mapping_full_refresh_active = False
        self.sql_mapping_request_id = 0
        self.mapping_column_request_id = 0
        self.mapping_column_loading = False
        self.mapping_column_worker_active = False
        self.mapping_column_pending = None
        self.mapping_test_request_id = 0
        self.mapping_column_defs = []
        self.mapping_column_widgets = []
        self.mapping_comparison_request_id = 0
        self.mapping_comparison_busy = False
        self.mapping_full_refresh = None
        self.mapping_pk_request_id = 0
        self.mapping_pk_saved = None
        self.mapping_pk_loading = False
        self.mapping_pk_saving = False
        self.mapping_pk_error = None
        self.mapping_pk_dirty = False
        self.generated_mapping_scripts = None
        self.mapping_form_id = None
        self.mapping_form_dirty = False
        self.mapping_form_loading = False
        self.mapping_f43_filename = None
        self.mapping_autofill_values = {}
        self.mapping_save_in_progress = False
        self.mapping_readiness_busy = False
        self.mapping_readiness_results = {}
        self.mapping_readiness_config = None
        self.mapping_state_blink_phase = False
        self.mapping_state_blink_job = None

        self.mapping_management_tabs = TabbedPages(
            tab, on_change=self._on_mapping_management_tab_changed
        )
        self.mapping_management_tabs.pack(
            fill=tk.BOTH, expand=True, padx=Spacing.MD, pady=Spacing.SM
        )
        direct_page = self.mapping_management_tabs.add(
            "direct", "🔗 Mapping Direct", accent=Colors.PRIMARY
        )
        setup_page = self.mapping_management_tabs.add(
            "setup_f43", "🧩 Setup F43", accent=Colors.SUCCESS
        )
        self._setup_f43_tab(setup_page)

        toolbar = ttk.Frame(direct_page)
        toolbar.pack(fill=tk.X, pady=(0, Spacing.XS))
        create_muted_label(
            toolbar,
            text=(
                "Mapping Direct — สร้าง SQL ข้อมูลเฉพาะจาก JHCIS "
                "และกำหนดตารางส่งต่อ District → Host DB"
            )
        ).pack(side=tk.LEFT, fill=tk.X, expand=True)
        self.sql_mapping_status_var = tk.StringVar(value="ยังไม่ได้โหลดรายการ Mapping")
        create_muted_label(toolbar, textvariable=self.sql_mapping_status_var).pack(
            side=tk.LEFT, padx=Spacing.MD
        )
        self.btn_toggle_all_mapping = create_small_button(
            toolbar, text="เปิด/ปิดใช้งาน Mapping ทั้งหมด",
            variant="Success",
            command=self._toggle_all_mapping_active,
        )
        self.btn_toggle_all_mapping.pack(side=tk.RIGHT, padx=Spacing.SM)
        self.btn_refresh_sql_mappings = create_small_button(
            toolbar, text=f"{Icons.REFRESH} รีเฟรช", variant="Primary",
            command=lambda: self._refresh_sql_mappings(full_refresh=True)
        )
        self.btn_refresh_sql_mappings.pack(side=tk.RIGHT, padx=Spacing.SM)

        workspace = ttk.Frame(direct_page)
        workspace.pack(fill=tk.BOTH, expand=True)
        workspace.grid_rowconfigure(0, weight=1)
        workspace.grid_columnconfigure(0, weight=3, uniform="sql_mapping_columns")
        workspace.grid_columnconfigure(1, weight=7, uniform="sql_mapping_columns")

        list_card = create_card_section(
            workspace, title=f"{Icons.TABLE} SQL Mapping",
            padding=(Spacing.XS, Spacing.SM)
        )
        list_card.grid(row=0, column=0, sticky=tk.NSEW, padx=(0, Spacing.SM))
        list_card.grid_rowconfigure(1, weight=1)
        list_card.grid_columnconfigure(0, weight=1)
        self.btn_add_sql_mapping = create_primary_button(
            list_card,
            text=f"{Icons.ADD} เพิ่ม Mapping ใหม่",
            command=self._add_sql_mapping,
        )
        self.btn_add_sql_mapping.grid(
            row=0, column=0, sticky=tk.EW, padx=Spacing.XS, pady=(Spacing.XS, 0)
        )
        self.btn_create_default_mappings = create_secondary_button(
            list_card,
            text="สร้าง/เติม Mapping เริ่มต้น (52 ตาราง)",
            command=self._create_default_mappings,
        )
        self.btn_create_default_mappings.grid(
            row=1, column=0, sticky=tk.EW, padx=Spacing.XS, pady=(Spacing.XS, 0)
        )
        list_card.grid_rowconfigure(1, weight=0)
        self.btn_check_mapping_readiness = create_secondary_button(
            list_card, text="ตรวจสถานะทุก Mapping",
            command=self._check_all_mapping_readiness,
        )
        self.btn_check_mapping_readiness.grid(
            row=2, column=0, sticky=tk.EW, padx=Spacing.XS, pady=(Spacing.XS, 0)
        )
        list_card.grid_rowconfigure(3, weight=1)
        columns = ("task_code", "readiness", "task_name", "source", "procedure", "active", "direct", "sort_order")
        self.sql_mapping_tree = ttk.Treeview(
            list_card, columns=columns, show="headings",
            selectmode="browse", style="Mapping.Treeview",
        )
        for column, title, width in (
            ("task_code", "ชื่อแฟ้ม (Task Code)", 110),
            ("readiness", "ผลตรวจโครงสร้าง", 145),
            ("task_name", "ชื่อ", 135),
            ("source", "District Table", 130),
            ("procedure", "Host Procedure", 150),
            ("active", "สถานะ", 75),
            ("direct", "ดึงตรง JHCIS", 110),
            ("sort_order", "ลำดับ", 55),
        ):
            self.sql_mapping_tree.heading(column, text=title)
            self.sql_mapping_tree.column(
                column, width=width, minwidth=45,
                anchor=tk.CENTER if column in ("sort_order", "active") else tk.W
            )
        y_scroll = ttk.Scrollbar(
            list_card, orient=tk.VERTICAL, command=self.sql_mapping_tree.yview
        )
        x_scroll = ttk.Scrollbar(
            list_card, orient=tk.HORIZONTAL, command=self.sql_mapping_tree.xview
        )
        self.sql_mapping_tree.configure(
            yscrollcommand=y_scroll.set, xscrollcommand=x_scroll.set
        )
        self.sql_mapping_tree.grid(
            row=3, column=0, sticky=tk.NSEW,
            padx=(Spacing.XS, 0), pady=Spacing.XS
        )
        y_scroll.grid(row=3, column=1, sticky=tk.NS, pady=Spacing.XS)
        x_scroll.grid(row=4, column=0, sticky=tk.EW, padx=Spacing.XS)
        self.btn_mapping_readiness_details = create_ghost_button(
            list_card, text="ดูรายละเอียดสถานะที่เลือก",
            command=self._show_mapping_readiness_details,
        )
        self.btn_mapping_readiness_details.grid(
            row=5, column=0, sticky=tk.EW, padx=Spacing.XS, pady=Spacing.XS
        )
        self.mapping_readiness_status_var = tk.StringVar(value="ยังไม่ได้ตรวจสถานะ")
        ttk.Label(
            list_card, textvariable=self.mapping_readiness_status_var,
            wraplength=320, justify=tk.LEFT, style="Secondary.TLabel",
        ).grid(row=6, column=0, sticky=tk.EW, padx=Spacing.XS)
        self.sql_mapping_tree.bind(
            "<<TreeviewSelect>>", self._on_sql_mapping_selection
        )
        self.sql_mapping_tree.bind(
            "<Button-1>",
            lambda _event: "break" if self.mapping_save_in_progress else None,
        )
        self.sql_mapping_tree.bind(
            "<KeyPress>",
            lambda _event: "break" if self.mapping_save_in_progress else None,
        )
        self.sql_mapping_tree.bind("<Double-1>", self._on_sql_mapping_double_click)

        self.mapping_work_area = ttk.ScrollableFrame(
            workspace,
            corner_radius=12,
            fg_color=Colors.BG_PRIMARY,
            scrollbar_button_color=Colors.GRAY_300,
        )
        self.mapping_work_area.grid(row=0, column=1, sticky=tk.NSEW)
        self.mapping_work_area.grid_columnconfigure(0, weight=1)

        self._build_mapping_form(self.mapping_work_area)
        self._reset_sql_mapping_form()

    def _setup_f43_tab(self, tab):
        self.f43_setup_frame = tab
        self.f43_setup_selection = set()
        self.f43_setup_status = {}

        container = ttk.Frame(tab)
        container.pack(fill=tk.BOTH, expand=True, padx=Spacing.XS, pady=Spacing.XS)
        container.columnconfigure(0, weight=1)
        container.rowconfigure(1, weight=1)

        header = ttk.Frame(container)
        header.grid(row=0, column=0, sticky=tk.EW, pady=(0, Spacing.XS))
        header.columnconfigure(0, weight=1)
        create_muted_label(
            header,
            text=(
                f"จัดการโครงสร้างมาตรฐาน 43 แฟ้ม v{STANDARD_VERSION} "
                "สำหรับนำเข้า ZIP; สร้างตารางที่ยังไม่มีทั้งฐานอำเภอและ Host DB "
                "ได้แม้ ZIP ปัจจุบันไม่มีแฟ้มนั้น"
            ),
        ).grid(row=0, column=0, sticky=tk.W)
        self.btn_f43_refresh_status = create_secondary_button(
            header,
            text=f"{Icons.REFRESH} ตรวจสอบสถานะ",
            command=self._refresh_43_setup_status,
        )
        self.btn_f43_refresh_status.grid(row=0, column=1, sticky=tk.E, padx=(Spacing.SM, 0))

        table_frame = ttk.Frame(container)
        table_frame.grid(row=1, column=0, sticky=tk.NSEW)
        table_frame.rowconfigure(0, weight=1)
        table_frame.columnconfigure(0, weight=1)
        columns = ("selected", "number", "filename", "thai_name", "status")
        self.f43_setup_tree = ttk.Treeview(
            table_frame, columns=columns, show="headings", selectmode="browse"
        )
        for column, title, width in (
            ("selected", "เลือก", 55),
            ("number", "ลำดับ", 55),
            ("filename", "แฟ้ม", 170),
            ("thai_name", "ชื่อ/คำอธิบายภาษาไทย", 470),
            ("status", "สถานะ District / Host DB", 245),
        ):
            self.f43_setup_tree.heading(column, text=title)
            self.f43_setup_tree.column(
                column,
                width=width,
                minwidth=45,
                anchor=tk.CENTER if column in ("selected", "number") else tk.W,
            )
        y_scroll = ttk.Scrollbar(
            table_frame, orient=tk.VERTICAL, command=self.f43_setup_tree.yview
        )
        self.f43_setup_tree.configure(yscrollcommand=y_scroll.set)
        self.f43_setup_tree.grid(row=0, column=0, sticky=tk.NSEW)
        y_scroll.grid(row=0, column=1, sticky=tk.NS)
        self.f43_setup_tree.bind("<Button-1>", self._toggle_43_setup_selection)
        for definition in F43_FILES:
            self.f43_setup_tree.insert(
                "",
                tk.END,
                iid=definition["code"],
                values=(
                    "☐",
                    definition["number"],
                    definition["filename"],
                    definition["thai_name"],
                    "กำลังตรวจสอบ...",
                ),
            )

        options = ttk.Frame(container)
        options.grid(row=2, column=0, sticky=tk.EW, pady=(Spacing.SM, 0))
        self.f43_create_district_var = tk.BooleanVar(value=True)
        self.f43_create_hostatom_var = tk.BooleanVar(value=True)
        ttk.Checkbutton(
            options,
            text="สร้าง/ตรวจสอบตารางฐานอำเภอ",
            variable=self.f43_create_district_var,
        ).pack(side=tk.LEFT, padx=(0, Spacing.MD))
        ttk.Checkbutton(
            options,
            text="สร้าง/ตรวจสอบตารางและ Stored Procedure Host DB",
            variable=self.f43_create_hostatom_var,
        ).pack(side=tk.LEFT)

        self.f43_setup_status_var = tk.StringVar(
            value="เลือกแฟ้มที่ต้องการติดตั้ง แล้วตรวจสอบสถานะฐานข้อมูล"
        )
        create_muted_label(
            container, textvariable=self.f43_setup_status_var
        ).grid(row=3, column=0, sticky=tk.W, pady=(Spacing.XS, 0))
        self.f43_setup_progress = create_progressbar(
            container, mode="determinate", maximum=len(F43_FILES)
        )
        self.f43_setup_progress.grid(
            row=4, column=0, sticky=tk.EW, pady=(Spacing.XS, 0)
        )

        actions = ttk.Frame(container)
        actions.grid(row=5, column=0, sticky=tk.EW, pady=(Spacing.SM, 0))
        self.btn_f43_select_all = create_secondary_button(
            actions,
            text="เลือกทั้งหมด 43 แฟ้ม",
            command=self._toggle_all_43_setup_selection,
        )
        self.btn_f43_select_all.pack(side=tk.LEFT, padx=(0, Spacing.SM))
        self.btn_f43_provision = create_success_button(
            actions,
            text="สร้างตารางและลงทะเบียน Mapping",
            command=self._start_43_provision,
        )
        self.btn_f43_provision.pack(side=tk.LEFT)

    def _on_mapping_management_tab_changed(self, tab_key):
        if tab_key == "setup_f43" and not self.f43_setup_status_loaded:
            self._load_43_setup_status()

    def _refresh_43_setup_status(self):
        self.f43_setup_status_loaded = False
        self._load_43_setup_status()

    def _toggle_43_setup_selection(self, event):
        if self.f43_setup_busy:
            return "break"
        row_id = self.f43_setup_tree.identify_row(event.y)
        if not row_id or self.f43_setup_tree.identify_column(event.x) != "#1":
            return
        if row_id in self.f43_setup_selection:
            self.f43_setup_selection.remove(row_id)
        else:
            self.f43_setup_selection.add(row_id)
        self._render_43_setup_rows()
        return "break"

    def _toggle_all_43_setup_selection(self):
        if self.f43_setup_busy:
            return
        codes = {entry["code"] for entry in F43_FILES}
        if self.f43_setup_selection == codes:
            self.f43_setup_selection.clear()
        else:
            self.f43_setup_selection = codes
        self._render_43_setup_rows()

    def _render_43_setup_rows(self):
        if self.f43_setup_frame is None:
            return
        for definition in F43_FILES:
            code = definition["code"]
            status = self.f43_setup_status.get(code, {})
            if not status:
                status_text = "ยังไม่ได้ตรวจสอบ"
            else:
                district = (
                    "พร้อม" if status["district_ready"]
                    else "schema ไม่ตรง" if status["district_exists"]
                    else "ยังไม่มี"
                )
                host = "พร้อม" if status["host_ready"] else "ยังไม่มี/ไม่ตรง"
                if code == "PERSON":
                    if status["district_ready"] and not status.get("district_standard_ready"):
                        district = "พร้อมแบบเดิม / มาตรฐานไม่ครบ"
                    if status["host_ready"] and not status.get("host_standard_ready"):
                        host = "พร้อมแบบเดิม / มาตรฐานไม่ครบ"
                status_text = f"District: {district} | Host DB: {host}"
            values = (
                "☑" if code in self.f43_setup_selection else "☐",
                definition["number"],
                definition["filename"],
                definition["thai_name"],
                status_text,
            )
            if self.f43_setup_tree.exists(code):
                self.f43_setup_tree.item(code, values=values)

    def _load_43_setup_status(self):
        if self.f43_setup_busy or self.f43_setup_status_loading:
            return
        self.f43_setup_status_loading = True
        self.btn_f43_refresh_status.configure(state=tk.DISABLED)
        self.f43_setup_status_var.set("กำลังตรวจสอบตารางและ Stored Procedure...")

        def worker():
            try:
                status = inspect_43_tables(config=copy.deepcopy(self.config))
                self._queue_43_import_event(("provision_status_done", status, None))
            except Exception as error:
                self._queue_43_import_event(("provision_status_done", None, error))

        try:
            threading.Thread(target=worker, daemon=True).start()
        except RuntimeError as error:
            self.f43_setup_status_loading = False
            self.btn_f43_refresh_status.configure(state=tk.NORMAL)
            self.f43_setup_status_var.set(f"เริ่มตรวจสอบไม่สำเร็จ: {error}")
            log_error(f"เริ่มตรวจสอบ schema 43 แฟ้มไม่สำเร็จ: {error}")

    def _start_43_provision(self):
        if self.f43_setup_busy or self.import_busy or self.mapping_save_in_progress:
            return
        selected = [
            code for code in (entry["code"] for entry in F43_FILES)
            if code in self.f43_setup_selection
        ]
        if not selected:
            messagebox.showwarning(
                "ยังไม่ได้เลือกแฟ้ม",
                "กรุณาเลือกแฟ้มอย่างน้อย 1 แฟ้ม",
                parent=self.root,
            )
            return
        create_district = self.f43_create_district_var.get()
        create_hostatom = self.f43_create_hostatom_var.get()
        if not create_district and not create_hostatom:
            messagebox.showwarning(
                "ยังไม่ได้เลือกฐานข้อมูล",
                "เลือกสร้างตารางอย่างน้อยหนึ่งฐานข้อมูล",
                parent=self.root,
            )
            return

        self.f43_setup_busy = True
        self.btn_f43_provision.configure(state=tk.DISABLED)
        self.btn_f43_select_all.configure(state=tk.DISABLED)
        self.f43_setup_progress.configure(
            maximum=len(selected), value=0
        )
        self.f43_setup_status_var.set(
            f"กำลังติดตั้ง {len(selected)} แฟ้ม..."
        )

        def report(message, current, total):
            self._queue_43_import_event((
                "provision_progress", message, current, total
            ))

        def worker():
            try:
                result = provision_43_tables(
                    selected,
                    create_on_district=create_district,
                    create_on_hostatom=create_hostatom,
                    progress_callback=report,
                    config=copy.deepcopy(self.config),
                )
                self._queue_43_import_event(("provision_done", result, None))
            except Exception as error:
                self._queue_43_import_event(("provision_done", None, error))

        try:
            threading.Thread(target=worker, daemon=True).start()
        except RuntimeError as error:
            self.f43_setup_busy = False
            self.btn_f43_provision.configure(state=tk.NORMAL)
            self.btn_f43_select_all.configure(state=tk.NORMAL)
            self.f43_setup_status_var.set(f"เริ่มติดตั้งไม่สำเร็จ: {error}")
            log_error(f"เริ่มติดตั้ง schema 43 แฟ้มไม่สำเร็จ: {error}")

    def _build_mapping_form(self, parent):
        form_card = create_card_section(
            parent, title="1. ข้อมูลตั้งค่า Mapping",
            padding=(Spacing.XS, Spacing.SM)
        )
        form_card.pack(fill=tk.X, padx=Spacing.XS, pady=(Spacing.XXS // 2, Spacing.XS))
        for column in range(4):
            form_card.grid_columnconfigure(column, weight=1)

        field_defs = (
            ("task_code", "Task Code", 0, 0),
            ("task_name", "Task Name", 0, 2),
            ("local_source_table", "District Table", 1, 0),
            ("host_staging_table", "Host Staging Table", 1, 2),
            ("host_procedure_name", "Host Procedure Name", 2, 0),
            ("sort_order", "Sort Order", 2, 2),
        )
        self.sql_mapping_entries = {}
        self.sql_mapping_entry_vars = {}
        for key, label, row, column in field_defs:
            ttk.Label(
                form_card, text=label, font=FONTS["CAPTION"],
                style="Secondary.TLabel", anchor="w",
            ).grid(
                row=row * 2, column=column, sticky=tk.W,
                padx=Spacing.XS, pady=(Spacing.XS, 0)
            )
            variable = tk.StringVar()
            entry = ttk.Entry(form_card, font=FONTS["BODY"], textvariable=variable)
            entry.grid(
                row=row * 2 + 1, column=column, columnspan=2, sticky=tk.EW,
                padx=Spacing.XS, pady=(Spacing.XXS // 2, Spacing.XXS // 2)
            )
            self.sql_mapping_entries[key] = entry
            self.sql_mapping_entry_vars[key] = variable

        self.sql_mapping_entry_vars["task_code"].trace_add(
            "write", lambda *_args: self._on_mapping_task_code_changed()
        )
        for key, variable in self.sql_mapping_entry_vars.items():
            if key != "task_code":
                variable.trace_add(
                    "write", lambda *_args: self._on_mapping_form_changed()
                )

        self.sql_mapping_active_var = tk.BooleanVar(value=True)
        self.sql_mapping_active_switch = ttk.Checkbutton(
            form_card,
            text="เปิดใช้งาน Mapping (ที่เลือก)",
            variable=self.sql_mapping_active_var,
            bootstyle="round-toggle",
            command=self._on_mapping_form_changed,
        )
        self.sql_mapping_active_switch.grid(
            row=8, column=0, columnspan=2, sticky=tk.W,
            padx=Spacing.XS, pady=Spacing.XS
        )

        # แถบสถานะ Mapping (แสดงสถานะเปิด/ปิดใช้งานพร้อมสีพื้นหลังกระพริบ)
        # อยู่บนบรรทัดเดียวกับปุ่ม checkbox (คำขอ: ถัดจากบรรทัดเดียวกันกับปุ่มเปิดใช้งาน Mapping)
        # ใช้ tk.Label (ไม่ใช่ ttk.Label) เพื่อให้กำหนดสีพื้นหลัง background ได้โดยตรง
        self.mapping_state_status_var = tk.StringVar(value="")
        self.mapping_state_status_label = tk.Label(
            form_card,
            textvariable=self.mapping_state_status_var,
            font=FONTS["BODY_BOLD"],
            anchor="center",
            background=Colors.BG_SECONDARY,
            foreground=Colors.TEXT_PRIMARY,
        )
        self.mapping_state_status_label.grid(
            row=8, column=2, columnspan=2, sticky=tk.EW,
            padx=Spacing.XS, pady=Spacing.XS
        )

        self.mapping_form_status_var = tk.StringVar(value="เลือกรายการหรือเพิ่ม Mapping ใหม่")
        ttk.Label(
            form_card,
            textvariable=self.mapping_form_status_var,
            font=FONTS["CAPTION"],
            style="Secondary.TLabel",
            anchor="w",
        ).grid(
            row=9, column=0, columnspan=4, sticky=tk.EW,
            padx=Spacing.XS, pady=Spacing.XS
        )

        form_buttons = ttk.Frame(form_card)
        form_buttons.grid(
            row=10, column=0, columnspan=4, sticky=tk.EW,
            padx=Spacing.XS, pady=(0, Spacing.XS)
        )
        self.btn_save_sql_mapping = create_primary_button(
            form_buttons, text=f"{Icons.SAVE} บันทึก Mapping",
            command=self._save_sql_mapping_form,
        )
        self.btn_save_sql_mapping.pack(side=tk.LEFT, padx=(0, Spacing.SM))
        self.btn_edit_sql_mapping = create_warning_button(
            form_buttons, text=f"{Icons.EDIT} แก้ไข",
            command=self._unlock_mapping_for_edit,
        )
        self.btn_edit_sql_mapping.pack(side=tk.LEFT, padx=(0, Spacing.SM))
        self.btn_delete_sql_mapping = create_danger_button(
            form_buttons, text=f"{Icons.DELETE} ลบรายการ",
            command=self._delete_sql_mapping_form,
        )
        self.btn_delete_sql_mapping.pack(side=tk.LEFT)

        sql_card = create_card_section(
            parent,
            title="2. SQL ดึงข้อมูลเฉพาะจาก JHCIS และโครงสร้างคอลัมน์",
            padding=(Spacing.XS, Spacing.SM),
        )
        sql_card.pack(fill=tk.X, padx=Spacing.XS, pady=(0, Spacing.XS))
        sql_card.grid_columnconfigure(0, weight=1)
        ttk.Label(
            sql_card,
            text=(
                "SQL ของแฟ้มที่เลือกบันทึกใน sql_mapping.jhcis_extract_sql เมื่อกดบันทึก Mapping "
                "ต้องเป็น SELECT แบบอ่านอย่างเดียวและชื่อคอลัมน์ตรงกับ District Table"
            ),
            font=FONTS["CAPTION"],
            style="Secondary.TLabel",
            anchor="w", justify=tk.LEFT, wraplength=800,
        ).grid(row=0, column=0, sticky=tk.EW, padx=Spacing.XS, pady=(Spacing.XXS // 2, 0))
        self.mapping_sql_context_var = tk.StringVar(value="เลือก Mapping เพื่อแสดง SQL")
        ttk.Label(
            sql_card, textvariable=self.mapping_sql_context_var,
            font=FONTS["CAPTION"], style="SidebarHeader.TLabel", anchor="w",
            wraplength=800, justify=tk.LEFT,
        ).grid(row=1, column=0, sticky=tk.EW, padx=Spacing.XS)
        self.mapping_sql_text = ttk.Text(
            sql_card,
            height=190,
            wrap="none",
            font=FONTS["SQL"],
            corner_radius=8,
            border_width=1,
        )
        self.mapping_sql_text.grid(
            row=2, column=0, sticky=tk.EW, padx=Spacing.XS, pady=Spacing.XS
        )
        self.mapping_sql_text.bind("<<Modified>>", self._on_mapping_sql_changed)
        for sequence in ("<Control-v>", "<Control-V>", "<Shift-Insert>"):
            self.mapping_sql_text.bind(sequence, self._paste_into_mapping_sql)
        sql_toolbar = ttk.Frame(sql_card)
        sql_toolbar.grid(
            row=3, column=0, sticky=tk.EW, padx=Spacing.XS, pady=(0, Spacing.XXS // 2)
        )
        sql_toolbar.grid_columnconfigure((0, 1), weight=1, uniform="mapping_sql_actions")
        self.btn_extract_mapping_columns = create_secondary_button(
            sql_toolbar,
            text="รีเฟรชคอลัมน์จาก SQL / JHCIS",
            command=self._extract_mapping_columns,
        )
        self.btn_extract_mapping_columns.grid(
            row=0, column=0, sticky=tk.EW, padx=(0, Spacing.XS), pady=Spacing.XXS
        )
        self.btn_test_mapping_sql = create_ghost_button(
            sql_toolbar, text=f"{Icons.PLAY} ทดสอบ Mapping",
            command=self._test_sql_mapping_form,
        )
        self.btn_test_mapping_sql.grid(
            row=0, column=1, sticky=tk.EW, padx=(Spacing.XS, 0), pady=Spacing.XXS
        )
        self.btn_inspect_mapping_schema = create_ghost_button(
            sql_toolbar, text="ตรวจคอลัมน์ District / Host",
            command=self._inspect_mapping_schema,
        )
        self.btn_inspect_mapping_schema.grid(
            row=1, column=0, sticky=tk.EW, padx=(0, Spacing.XS), pady=Spacing.XXS
        )
        create_ghost_button(
            sql_toolbar, text=f"{Icons.COPY} Copy Mapping",
            command=self._copy_sql_mapping_query,
        ).grid(row=1, column=1, sticky=tk.EW, padx=(Spacing.XS, 0), pady=Spacing.XXS)

        self.mapping_column_tabs = ttk.Tabview(
            sql_card, height=340, corner_radius=8,
        )
        self.mapping_column_tabs.grid(
            row=4, column=0, sticky=tk.EW, padx=Spacing.XS, pady=Spacing.XS
        )
        actual_tab = self.mapping_column_tabs.add("ผล SQL จาก JHCIS")
        standard_tab = self.mapping_column_tabs.add("อ้างอิงมาตรฐาน v2.4")
        actual_tab.grid_columnconfigure(0, weight=1)
        actual_tab.grid_rowconfigure(0, weight=1)
        standard_tab.grid_columnconfigure(0, weight=1)
        self.mapping_column_frame = ttk.ScrollableFrame(
            actual_tab,
            height=190,
            corner_radius=8,
            fg_color=Colors.WHITE,
            border_width=1,
            border_color=Colors.BORDER_LIGHT,
        )
        self.mapping_column_frame.grid(
            row=0, column=0, sticky=tk.NSEW, padx=Spacing.XS, pady=Spacing.XS
        )
        self.mapping_column_rows_container = ttk.Frame(self.mapping_column_frame)
        self.mapping_column_rows_container.pack(fill=tk.BOTH, expand=True)
        self._render_mapping_columns([])
        self.mapping_pk_status_var = tk.StringVar(value="เลือก Mapping เพื่อดู PK ล่าสุด")
        ttk.Label(
            actual_tab, textvariable=self.mapping_pk_status_var,
            font=FONTS["CAPTION"], style="Secondary.TLabel",
            anchor=tk.W, justify=tk.LEFT, wraplength=800,
        ).grid(row=1, column=0, sticky=tk.EW, padx=Spacing.XS)
        pk_actions = ttk.Frame(actual_tab)
        pk_actions.grid(row=2, column=0, sticky=tk.EW, padx=Spacing.XS, pady=Spacing.XS)
        self.btn_save_mapping_pk = create_primary_button(
            pk_actions, text=f"{Icons.SAVE} บันทึก PK", command=self._save_mapping_primary_keys
        )
        self.btn_save_mapping_pk.pack(side=tk.LEFT, padx=(0, Spacing.SM))
        self.btn_save_mapping_pk.configure(state=tk.DISABLED)
        self.btn_reload_mapping_pk = create_secondary_button(
            pk_actions, text=f"{Icons.REFRESH} โหลด PK ล่าสุด",
            command=self._reload_mapping_primary_keys,
        )
        self.btn_reload_mapping_pk.pack(side=tk.LEFT)
        self.btn_reload_mapping_pk.configure(state=tk.DISABLED)
        self.mapping_standard_status_var = tk.StringVar(
            value="เลือก Mapping เพื่อดูคอลัมน์อ้างอิง"
        )
        ttk.Label(
            standard_tab, textvariable=self.mapping_standard_status_var,
            font=FONTS["CAPTION"], style="Secondary.TLabel",
            anchor="w", justify=tk.LEFT, wraplength=800,
        ).grid(row=0, column=0, columnspan=2, sticky=tk.EW, padx=Spacing.XS)
        self.mapping_standard_tree = create_treeview(
            standard_tab, columns=("name", "type", "pk", "caption"),
            show="headings", selectmode="browse", height=7,
        )
        for column, title, width in (
            ("name", "ฟิลด์มาตรฐาน", 155), ("type", "ชนิด", 70),
            ("pk", "PK", 50), ("caption", "คำอธิบาย", 220),
        ):
            self.mapping_standard_tree.heading(column, text=title)
            self.mapping_standard_tree.column(column, width=width, minwidth=45, anchor=tk.W)
        standard_y = ttk.Scrollbar(
            standard_tab, orient=tk.VERTICAL, command=self.mapping_standard_tree.yview
        )
        standard_x = ttk.Scrollbar(
            standard_tab, orient=tk.HORIZONTAL, command=self.mapping_standard_tree.xview
        )
        self.mapping_standard_tree.configure(
            yscrollcommand=standard_y.set, xscrollcommand=standard_x.set
        )
        self.mapping_standard_tree.grid(row=1, column=0, sticky=tk.NSEW, padx=(Spacing.XS, 0))
        standard_y.grid(row=1, column=1, sticky=tk.NS)
        standard_x.grid(row=2, column=0, sticky=tk.EW, padx=(Spacing.XS, 0))
        self.mapping_column_status_var = tk.StringVar(
            value="ยังไม่ได้ดึงโครงสร้างคอลัมน์"
        )
        ttk.Label(
            sql_card,
            textvariable=self.mapping_column_status_var,
            font=FONTS["CAPTION"],
            style="Secondary.TLabel",
            anchor="w",
        ).grid(row=5, column=0, sticky=tk.EW, padx=Spacing.XS, pady=(0, Spacing.XXS // 2))
        self.btn_generate_mapping_ddl = create_primary_button(
            sql_card,
            text="สร้างสคริปต์ SQL จากคอลัมน์ผล SQL →",
            command=self._generate_mapping_ddl,
        )
        self.btn_generate_mapping_ddl.grid(
            row=6, column=0, sticky=tk.EW, padx=Spacing.XS, pady=(0, Spacing.XS)
        )
        self.btn_inspect_mapping_sources = create_secondary_button(
            sql_card,
            text="ตรวจ SQL กับทุกสถานบริการที่ตั้งค่า",
            command=self._inspect_mapping_sources,
        )
        self.btn_inspect_mapping_sources.grid(
            row=7, column=0, sticky=tk.EW, padx=Spacing.XS, pady=(0, Spacing.XS)
        )

        output_card = create_card_section(
            parent,
            title="3. ผลลัพธ์สคริปต์ SQL พร้อมใช้งาน",
            padding=(Spacing.XS, Spacing.SM),
        )
        output_card.pack(fill=tk.BOTH, expand=True, padx=Spacing.XS, pady=(0, Spacing.XXS // 2))
        output_card.grid_columnconfigure(0, weight=1)
        self.mapping_output_tabs = ttk.Tabview(
            output_card, corner_radius=12, height=390
        )
        self.mapping_output_tabs.grid(
            row=0, column=0, sticky=tk.NSEW, padx=Spacing.XS, pady=Spacing.XS
        )
        output_card.grid_rowconfigure(0, weight=1)
        self.mapping_output_texts = {}
        self.mapping_execute_buttons = {}
        self.mapping_output_keys = {
            "สคริปต์ฝั่งอำเภอ (District Table)": "district",
            "Host Store & Real": "host_tables",
            "สคริปต์ Procedure แม่ข่าย": "host_procedure",
        }
        for tab_name, key in self.mapping_output_keys.items():
            output_tab = self.mapping_output_tabs.add(tab_name)
            output_tab.grid_columnconfigure(0, weight=1)
            output_tab.grid_rowconfigure(1, weight=1)
            output_toolbar = ttk.Frame(output_tab)
            output_toolbar.grid(
                row=0, column=0, sticky=tk.EW, padx=Spacing.XXS // 2, pady=Spacing.XXS // 2
            )
            create_secondary_button(
                output_toolbar, text=f"{Icons.COPY} คัดลอก (Copy)",
                command=lambda selected_key=key: self._copy_generated_ddl(selected_key),
            ).pack(side=tk.LEFT, padx=(0, Spacing.XS))
            create_ghost_button(
                output_toolbar, text="บันทึก .sql",
                command=lambda selected_key=key: self._save_generated_ddl(selected_key),
            ).pack(side=tk.LEFT, padx=Spacing.XS)
            target_label = "District DB" if key == "district" else "Host DB"
            execute_button = create_success_button(
                output_toolbar, text=f"รันสร้างใน {target_label}",
                command=lambda selected_key=key: self._execute_generated_ddl(selected_key),
            )
            execute_button.pack(side=tk.RIGHT, padx=(Spacing.XS, 0))
            self.mapping_execute_buttons[key] = execute_button
            output_text = ttk.Text(
                output_tab,
                wrap="none",
                font=FONTS["SQL"],
                corner_radius=8,
                border_width=1,
                state="disabled",
            )
            output_text.grid(
                row=1, column=0, sticky=tk.NSEW,
                padx=Spacing.XXS // 2, pady=(0, Spacing.XXS // 2)
            )
            self.mapping_output_texts[key] = output_text
        self.mapping_ddl_status_var = tk.StringVar(value="สร้างสคริปต์เพื่อเริ่มใช้งาน")
        ttk.Label(
            output_card,
            textvariable=self.mapping_ddl_status_var,
            font=FONTS["CAPTION"],
            style="Secondary.TLabel",
            anchor="w",
        ).grid(row=1, column=0, sticky=tk.EW, padx=Spacing.XS, pady=(0, Spacing.XS))

        comparison_card = create_card_section(
            parent, title="4. เปรียบเทียบคอลัมน์ Mapping / District / Host",
            padding=(Spacing.XS, Spacing.SM),
        )
        comparison_card.pack(fill=tk.BOTH, expand=True, padx=Spacing.XS, pady=(0, Spacing.XS))
        comparison_card.grid_columnconfigure(0, weight=1)
        comparison_card.grid_rowconfigure(2, weight=1)
        self.btn_compare_mapping_columns = ttk.Button(
            comparison_card, text="โหลดและเปรียบเทียบคอลัมน์",
            command=self._compare_mapping_columns, bootstyle="danger",
        )
        self.btn_compare_mapping_columns.grid(
            row=0, column=0, sticky=tk.W, padx=Spacing.XS, pady=Spacing.XS
        )
        self.mapping_comparison_status_var = tk.StringVar(
            value="เลือก Mapping แล้วกดโหลดและเปรียบเทียบคอลัมน์"
        )
        ttk.Label(
            comparison_card, textvariable=self.mapping_comparison_status_var,
            font=FONTS["CAPTION"], style="Secondary.TLabel",
            anchor=tk.W, justify=tk.LEFT, wraplength=800,
        ).grid(row=1, column=0, columnspan=2, sticky=tk.EW, padx=Spacing.XS)
        self.mapping_comparison_tree = create_treeview(
            comparison_card, columns=("mapping", "district", "host", "status"),
            show="headings", selectmode="browse", height=8,
        )
        for column, title, width in (
            ("mapping", "Mapping (ผล SQL)", 180),
            ("district", "ตารางฐานอำเภอ", 180),
            ("host", "Host Staging Table", 180),
            ("status", "ผลเปรียบเทียบ", 110),
        ):
            self.mapping_comparison_tree.heading(column, text=title)
            self.mapping_comparison_tree.column(column, width=width, minwidth=80, anchor=tk.W)
        comparison_y = ttk.Scrollbar(
            comparison_card, orient=tk.VERTICAL, command=self.mapping_comparison_tree.yview
        )
        comparison_x = ttk.Scrollbar(
            comparison_card, orient=tk.HORIZONTAL, command=self.mapping_comparison_tree.xview
        )
        self.mapping_comparison_tree.configure(
            yscrollcommand=comparison_y.set, xscrollcommand=comparison_x.set
        )
        self.mapping_comparison_tree.grid(row=2, column=0, sticky=tk.NSEW, padx=(Spacing.XS, 0))
        comparison_y.grid(row=2, column=1, sticky=tk.NS)
        comparison_x.grid(row=3, column=0, sticky=tk.EW, padx=(Spacing.XS, 0))

    def _setup_43_import_tab(self, tab):
        root = ttk.Frame(tab)
        root.pack(fill=tk.BOTH, expand=True, padx=Spacing.MD, pady=Spacing.SM)
        root.columnconfigure(0, weight=1)
        root.rowconfigure(1, weight=3)
        root.rowconfigure(2, weight=2)
        root.rowconfigure(3, weight=1)

        toolbar = ttk.Frame(root)
        toolbar.grid(row=0, column=0, sticky=tk.EW, pady=(0, Spacing.XS))
        self.btn_choose_43_files = create_primary_button(
            toolbar,
            text="📦 เลือกไฟล์ 43 แฟ้ม (.zip / .txt / .csv)",
            command=self._choose_43_files,
        )
        self.btn_choose_43_files.pack(side=tk.LEFT, padx=(0, Spacing.XS))
        self.btn_clear_43_files = create_ghost_button(
            toolbar, text="🧹 ล้างรายการ", command=self._clear_43_files
        )
        self.btn_clear_43_files.pack(side=tk.LEFT, padx=Spacing.XS)
        self.import_status_var = tk.StringVar(
            value="เลือกไฟล์เพื่อสแกนและตรวจสอบก่อนนำเข้า"
        )
        create_muted_label(
            toolbar, textvariable=self.import_status_var, anchor=tk.E
        ).pack(side=tk.RIGHT, fill=tk.X, expand=True)

        list_card = create_card_section(
            root, title="รายการไฟล์ที่ตรวจพบ", padding=Spacing.XS
        )
        list_card.grid(row=1, column=0, sticky=tk.NSEW, pady=(0, Spacing.XS))
        list_card.rowconfigure(0, weight=1)
        list_card.columnconfigure(0, weight=1)
        columns = ("selected", "filename", "feed", "hospcode", "table", "count", "status")
        self.import_tree = ttk.Treeview(
            list_card, columns=columns, show="headings", selectmode="browse", height=7
        )
        for column, title, width in (
            ("selected", "เลือก", 55),
            ("filename", "ไฟล์ต้นทาง / รายการใน ZIP", 260),
            ("feed", "แฟ้มที่พบ", 120),
            ("hospcode", "HOSPCODE", 100),
            ("table", "ตารางอำเภอ", 130),
            ("count", "เรคคอร์ด", 80),
            ("status", "สถานะ", 210),
        ):
            self.import_tree.heading(column, text=title)
            self.import_tree.column(
                column, width=width, minwidth=45,
                anchor=tk.CENTER if column in ("selected", "count") else tk.W,
            )
        import_tree_scroll = ttk.Scrollbar(
            list_card, orient=tk.VERTICAL, command=self.import_tree.yview
        )
        self.import_tree.configure(yscrollcommand=import_tree_scroll.set)
        self.import_tree.grid(row=0, column=0, sticky=tk.NSEW)
        import_tree_scroll.grid(row=0, column=1, sticky=tk.NS)
        self.import_tree.bind("<Button-1>", self._toggle_43_entry_selection)
        self.import_tree.bind("<<TreeviewSelect>>", self._on_43_import_selection)

        preview_card = create_card_section(
            root, title="Preview (10 แถวแรก)", padding=Spacing.XS
        )
        preview_card.grid(row=2, column=0, sticky=tk.NSEW, pady=(0, Spacing.XS))
        preview_card.rowconfigure(0, weight=1)
        preview_card.columnconfigure(0, weight=1)
        self.import_preview_tree = ttk.Treeview(
            preview_card, show="headings", height=5
        )
        preview_y_scroll = ttk.Scrollbar(
            preview_card, orient=tk.VERTICAL, command=self.import_preview_tree.yview
        )
        preview_x_scroll = ttk.Scrollbar(
            preview_card, orient=tk.HORIZONTAL, command=self.import_preview_tree.xview
        )
        self.import_preview_tree.configure(
            yscrollcommand=preview_y_scroll.set,
            xscrollcommand=preview_x_scroll.set,
        )
        self.import_preview_tree.grid(row=0, column=0, sticky=tk.NSEW)
        preview_y_scroll.grid(row=0, column=1, sticky=tk.NS)
        preview_x_scroll.grid(row=1, column=0, sticky=tk.EW)

        log_card = create_card_section(
            root, title="Live Log และความคืบหน้า", padding=Spacing.XS
        )
        log_card.grid(row=3, column=0, sticky=tk.NSEW, pady=(0, Spacing.XS))
        log_card.columnconfigure(0, weight=1)
        self.import_progress = create_progressbar(
            log_card, mode="indeterminate", maximum=100
        )
        self.import_progress.grid(row=0, column=0, sticky=tk.EW, pady=(0, Spacing.XS))
        self.import_log_text = ttk.Text(
            log_card, height=4, wrap=tk.WORD, font=FONTS["BODY"], state=tk.DISABLED
        )
        self.import_log_text.grid(row=1, column=0, sticky=tk.NSEW)
        log_card.rowconfigure(1, weight=1)

        actions = ttk.Frame(root)
        actions.grid(row=4, column=0, sticky=tk.EW)
        self.btn_auto_repair_43 = create_secondary_button(
            actions,
            text="🛠️ ปรับแต่งอัตโนมัติทุกแฟ้ม",
            command=self._auto_repair_all_43_entries,
        )
        self.btn_auto_repair_43.configure(state=tk.DISABLED)
        self.btn_auto_repair_43.pack(side=tk.LEFT, padx=(0, Spacing.SM))
        self.btn_import_43 = create_success_button(
            actions,
            text="📥 นำเข้าข้อมูลเข้าสู่ฐานข้อมูลอำเภอ",
            command=self._start_43_import,
        )
        self.btn_import_43.pack(side=tk.LEFT, padx=(0, Spacing.SM))
        self.btn_send_43_to_hostatom = create_secondary_button(
            actions,
            text="☁️ ส่งข้อมูลชุดนี้ต่อขึ้น Host DB",
            command=self._send_43_to_hostatom,
        )
        self.btn_send_43_to_hostatom.pack(side=tk.LEFT, padx=(0, Spacing.SM))
        self.btn_full_import_43 = create_primary_button(
            actions,
            text="🚀 Full Import F43 (อำเภอ → Host DB)",
            command=self._start_43_full_import,
        )
        self.btn_full_import_43.pack(side=tk.LEFT)
        # ไม่ตั้งเวลาปลุกทุก 100ms — ปลุกเฉพาะเมื่อมีเหตุการณ์ใหม่ (ดู _queue_43_import_event)
        self._import_event_after_id = None

    def _queue_43_import_event(self, event):
        """ใส่เหตุการณ์นำเข้า 43 แฟ้มเข้าคิวและปลุกตัวระบายครั้งเดียว (ลดการปลุก UI thread)"""
        self.import_event_queue.put(event)
        if getattr(self, "_import_event_after_id", None) is None:
            try:
                self._import_event_after_id = self.root.after(250, self._drain_43_import_events)
            except (tk.TclError, RuntimeError, AttributeError):
                pass

    def _append_43_import_log(self, message):
        self.import_log_text.configure(state=tk.NORMAL)
        self.import_log_text.insert(tk.END, str(message) + "\n")
        # จำกัดจำนวนบรรทัด Log นำเข้า ไม่ให้ widget โตไม่จำกัดจนหน้าจอหน่วง
        try:
            _lines = int(self.import_log_text.index("end-1c").split(".")[0])
        except (tk.TclError, ValueError):
            _lines = 0
        if _lines > 2000:
            self.import_log_text.delete("1.0", f"{_lines - 2000 + 1}.0")
        self.import_log_text.see(tk.END)
        self.import_log_text.configure(state=tk.DISABLED)

    def _set_43_import_busy(self, busy):
        self.import_busy = busy
        state = tk.DISABLED if busy else tk.NORMAL
        self.btn_choose_43_files.configure(state=state)
        self.btn_clear_43_files.configure(state=state)
        self.btn_import_43.configure(state=state)
        self.btn_full_import_43.configure(state=state)
        self.btn_send_43_to_hostatom.configure(state=state)
        self.btn_auto_repair_43.configure(
            state=(
                tk.NORMAL
                if self.import_entries and not busy
                else tk.DISABLED
            )
        )
        # โหมดประหยัดทรัพยากร: ไม่ใช้แถบวิ่งแบบ indeterminate (ปลุกวาดหน้าจอตลอดเวลา)
        # ใช้แถบค้างไว้ที่สูงสุดเดิม ไม่ start/stop ซ้ำ ๆ ทุกครั้งที่เปลี่ยนสถานะ
        pass

    def _choose_43_files(self):
        if self.import_busy:
            return
        paths = filedialog.askopenfilenames(
            parent=self.root,
            title="เลือกไฟล์มาตรฐาน 43 แฟ้ม",
            filetypes=(
                ("43 แฟ้ม", "*.zip *.txt *.csv"),
                ("ZIP", "*.zip"),
                ("Text", "*.txt"),
                ("CSV", "*.csv"),
                ("ทุกไฟล์", "*.*"),
            ),
        )
        if not paths:
            return
        self._set_43_import_busy(True)
        self.import_status_var.set("กำลังอ่านไฟล์และตรวจสอบโครงสร้างก่อนนำเข้า...")
        self._queue_43_import_event(("log", f"เริ่มตรวจสอบไฟล์ {len(paths)} รายการ"))

        def worker():
            try:
                district_db = dict(self.config.get("district_db", {}))
                mappings = get_sql_mappings(district_db)
                entries = scan_import_files(paths, mappings)
                entries = validate_import_entries(
                    district_db,
                    entries,
                    log_callback=lambda message: self._queue_43_import_event(
                        ("log", message)
                    ),
                )
                self._queue_43_import_event(("scan_done", entries, None))
            except Exception as error:
                self._queue_43_import_event(("scan_done", None, error))

        try:
            threading.Thread(target=worker, daemon=True).start()
        except RuntimeError as error:
            self._set_43_import_busy(False)
            self.import_status_var.set(f"เริ่มอ่านไฟล์ไม่สำเร็จ: {error}")
            log_error(f"เริ่มอ่านแฟ้ม 43 แฟ้มไม่สำเร็จ: {error}")

    def _clear_43_files(self):
        if self.import_busy:
            return
        self.import_entries = []
        for item in self.import_tree.get_children():
            self.import_tree.delete(item)
        for item in self.import_preview_tree.get_children():
            self.import_preview_tree.delete(item)
        self.import_preview_tree.configure(columns=())
        self.import_status_var.set("รายการไฟล์ถูกล้างแล้ว")
        self.btn_auto_repair_43.configure(state=tk.DISABLED)

    def _toggle_43_entry_selection(self, event):
        if self.import_busy:
            return "break"
        row_id = self.import_tree.identify_row(event.y)
        if not row_id or self.import_tree.identify_column(event.x) != "#1":
            return
        index = int(row_id)
        entry = self.import_entries[index]
        if not entry.get("validation_ok"):
            self.import_tree.selection_set(row_id)
            self._on_43_import_selection()
            self.import_status_var.set(
                "เลือกนำเข้าไม่ได้: แฟ้มนี้ไม่ผ่านการตรวจสอบ ดูข้อผิดพลาดในสถานะ/Live Log"
            )
            return "break"
        entry["checked"] = not entry.get("checked", False)
        self._render_43_import_entries()
        self.import_tree.selection_set(row_id)
        self._on_43_import_selection()
        return "break"

    def _render_43_import_entries(self):
        for item in self.import_tree.get_children():
            self.import_tree.delete(item)
        for index, entry in enumerate(self.import_entries):
            mapping = entry.get("mapping") or {}
            detected_feed = mapping.get("f43_filename", "")
            if entry.get("home_data"):
                detected_feed = f"{detected_feed} + HOME.txt (GIS)"
            self.import_tree.insert(
                "", tk.END, iid=str(index),
                values=(
                    "✓" if entry.get("checked") else "✗",
                    entry.get("display_name", ""),
                    detected_feed,
                    ", ".join(entry.get("hospcodes", [])),
                    mapping.get("district_table", mapping.get("local_source_table", "")),
                    entry.get("record_count", 0),
                    entry.get("status", ""),
                ),
            )
        self.btn_auto_repair_43.configure(
            state=(
                tk.NORMAL
                if self.import_entries and not self.import_busy
                else tk.DISABLED
            )
        )

    def _on_43_import_selection(self, event=None):
        self._show_43_preview()

    def _show_43_preview(self, event=None):
        selection = self.import_tree.selection()
        for item in self.import_preview_tree.get_children():
            self.import_preview_tree.delete(item)
        if not selection:
            self.import_preview_tree.configure(columns=())
            return
        entry = self.import_entries[int(selection[0])]
        headers = entry.get("headers", [])
        if not headers:
            self.import_preview_tree.configure(columns=())
            return
        self.import_preview_tree.configure(columns=headers)
        for header in headers:
            self.import_preview_tree.heading(header, text=header)
            self.import_preview_tree.column(header, width=110, minwidth=60, stretch=False)
        for row in entry.get("rows", [])[:10]:
            self.import_preview_tree.insert(
                "", tk.END, values=tuple(row.get(header, "") for header in headers)
            )

    def _auto_repair_all_43_entries(self):
        if self.import_busy:
            return
        entries = [
            entry for entry in self.import_entries
            if entry.get("mapping")
        ]
        if not entries:
            messagebox.showwarning(
                "ยังไม่มีแฟ้มให้ปรับแต่ง",
                "เลือกไฟล์ 43 แฟ้มก่อน ระบบจะปรับแต่งและตรวจสอบทุกแฟ้มที่อ่านได้",
                parent=self.root,
            )
            return

        previous_corrections = [
            [dict(item) for item in entry.get("auto_corrections", [])]
            for entry in entries
        ]
        self._set_43_import_busy(True)
        self.import_status_var.set("กำลังปรับแต่งและตรวจสอบทุกแฟ้มอัตโนมัติ...")

        def worker():
            try:
                validated_entries = validate_import_entries(
                    dict(self.config.get("district_db", {})),
                    entries,
                    log_callback=lambda message: self._queue_43_import_event(
                        ("log", message)
                    ),
                )
                all_corrections = []
                all_issues = []
                skipped_rows = 0
                blocked_files = 0
                for entry, previous in zip(
                    validated_entries, previous_corrections
                ):
                    new_corrections = entry.get("auto_corrections", [])
                    corrections = previous + new_corrections
                    entry["auto_corrections"] = corrections
                    all_corrections.extend(
                        (entry, correction) for correction in corrections
                    )
                    skipped_rows += entry.get("skipped_rows", 0)
                    if not entry.get("validation_ok"):
                        blocked_files += 1
                    for issue in entry.get("validation_issues", []):
                        if issue.get("kind") in ("schema", "structure"):
                            all_issues.append(
                                f"{entry.get('display_name', '')}: "
                                f"{issue.get('message', '')}"
                            )
                        elif issue.get("row_index") is not None:
                            all_issues.append(
                                f"{entry.get('display_name', '')}, "
                                f"แถว {issue['row_index'] + 1}, "
                                f"{issue.get('source_column') or issue.get('column')}: "
                                f"{issue.get('message', '')}"
                            )

                self._queue_43_import_event((
                    "auto_repair_done",
                    {
                        "files_checked": len(validated_entries),
                        "corrections": all_corrections,
                        "skipped_rows": skipped_rows,
                        "blocked_files": blocked_files,
                        "issues": all_issues,
                    },
                    None,
                ))
            except Exception as error:
                self._queue_43_import_event(("auto_repair_done", None, error))

        try:
            threading.Thread(target=worker, daemon=True).start()
        except RuntimeError as error:
            self._set_43_import_busy(False)
            self.import_status_var.set(f"เริ่มปรับแต่งอัตโนมัติไม่สำเร็จ: {error}")
            log_error(f"เริ่มปรับแต่งแฟ้ม 43 แฟ้มอัตโนมัติไม่สำเร็จ: {error}")

    def _show_43_auto_repair_result(self, result):
        corrections = result["corrections"]
        details = []
        for entry, correction in corrections:
            old_value = correction.get("old_value")
            new_value = correction.get("new_value")
            old_text = repr("" if old_value is None else str(old_value))
            new_text = repr("" if new_value is None else str(new_value))
            if len(old_text) > 120:
                old_text = old_text[:117] + "..."
            if len(new_text) > 120:
                new_text = new_text[:117] + "..."
            details.append(
                f"{entry.get('display_name', '')} | "
                f"แถว {correction['row_index'] + 1} | "
                f"{correction.get('source_column', '')}: "
                f"{old_text} → {new_text}"
            )

        summary = (
            f"ตรวจสอบครบ {result['files_checked']} แฟ้ม | "
            f"ปรับรูปแบบ {len(corrections)} จุด | "
            f"ข้าม {result['skipped_rows']} แถว | "
            f"มีปัญหาโครงสร้าง {result['blocked_files']} แฟ้ม"
        )
        if result["blocked_files"] or result["skipped_rows"]:
            title = "ปรับแต่งอัตโนมัติเสร็จสิ้น (มีรายการที่แก้ไม่ได้)"
        else:
            title = "ปรับแต่งอัตโนมัติสำเร็จ"

        window = ttk.Toplevel(self.root)
        window.title(title)
        window.geometry("860x560")
        window.minsize(680, 380)
        window.transient(self.root)
        container = ttk.Frame(window)
        container.pack(fill=tk.BOTH, expand=True, padx=Spacing.MD, pady=Spacing.MD)
        container.columnconfigure(0, weight=1)
        container.rowconfigure(2, weight=1)
        create_heading_label(container, text=title).grid(
            row=0, column=0, sticky=tk.W, pady=(0, Spacing.XXS)
        )
        create_muted_label(container, text=summary).grid(
            row=1, column=0, sticky=tk.W, pady=(0, Spacing.XS)
        )

        text = ttk.Text(
            container, wrap=tk.WORD, font=FONTS["BODY"], state=tk.NORMAL, vbar=False
        )
        scrollbar = ttk.Scrollbar(
            container, orient=tk.VERTICAL, command=text.yview
        )
        text.configure(yscrollcommand=scrollbar.set)
        text.grid(row=2, column=0, sticky=tk.NSEW)
        scrollbar.grid(row=2, column=1, sticky=tk.NS)

        text.insert(tk.END, "รายละเอียดการปรับแต่งอัตโนมัติ\n")
        if details:
            text.insert(tk.END, "\n".join(details) + "\n")
        else:
            text.insert(tk.END, "ไม่มีค่าที่ต้องปรับเพิ่มจากรูปแบบอัตโนมัติ\n")
        if result["issues"]:
            text.insert(tk.END, "\nรายการที่ยังแก้ไขไม่ได้ / ถูกข้าม\n")
            text.insert(tk.END, "\n".join(result["issues"]))
        text.configure(state=tk.DISABLED)

        create_primary_button(
            container,
            text="ปิด",
            command=window.destroy,
        ).grid(row=3, column=0, sticky=tk.E, pady=(Spacing.SM, 0))
        window.grab_set()

    def _show_43_import_result(self, result, title, summary):
        window = ttk.Toplevel(self.root)
        window.title(title)
        window.geometry("1100x500")
        window.minsize(720, 340)
        window.transient(self.root)
        container = ttk.Frame(window)
        container.pack(fill=tk.BOTH, expand=True, padx=Spacing.MD, pady=Spacing.MD)
        container.columnconfigure(0, weight=1)
        container.rowconfigure(2, weight=1)
        create_heading_label(container, text=title).grid(
            row=0, column=0, sticky=tk.W, pady=(0, Spacing.XXS)
        )
        create_muted_label(container, text=summary, wraplength=1000).grid(
            row=1, column=0, sticky=tk.W, pady=(0, Spacing.XS)
        )

        columns = ("file", "code", "table", "total", "imported", "skipped", "gis", "status")
        tree = ttk.Treeview(container, columns=columns, show="headings")
        for column, heading, width in (
            ("file", "ชื่อไฟล์", 250),
            ("code", "แฟ้ม", 110),
            ("table", "ตารางฐานอำเภอ", 150),
            ("total", "แถวในไฟล์", 95),
            ("imported", "นำเข้า/อัปเดต", 110),
            ("skipped", "ข้าม", 70),
            ("gis", "อัปเดตพิกัด", 100),
            ("status", "สถานะ / รายละเอียด", 300),
        ):
            tree.heading(column, text=heading)
            tree.column(
                column, width=width, minwidth=60,
                anchor=tk.CENTER if column in ("total", "imported", "skipped", "gis") else tk.W,
                stretch=False,
            )
        vertical = ttk.Scrollbar(container, orient=tk.VERTICAL, command=tree.yview)
        horizontal = ttk.Scrollbar(container, orient=tk.HORIZONTAL, command=tree.xview)
        tree.configure(yscrollcommand=vertical.set, xscrollcommand=horizontal.set)
        tree.grid(row=2, column=0, sticky=tk.NSEW)
        vertical.grid(row=2, column=1, sticky=tk.NS)
        horizontal.grid(row=3, column=0, sticky=tk.EW)
        details = tk.StringVar(master=window, value="เลือกแฟ้มเพื่อดูรายละเอียดสถานะ")
        for index, item in enumerate(result["files"]):
            if item["status"] == "success":
                status = "สำเร็จ"
                if item["skipped_rows"]:
                    status += " (มีแถวที่ข้าม)"
            elif item["status"] == "failed":
                status = "ไม่สำเร็จ: " + str(item["error"])
            elif item["status"] == "unknown":
                status = "ไม่ยืนยันผล Commit: " + str(item["error"])
            else:
                status = "ยังไม่ได้ดำเนินการ"
            tree.insert("", tk.END, iid=str(index), values=(
                item["display_name"], item["task_code"], item["table"],
                item["total_rows"],
                "ไม่ยืนยัน" if item["status"] == "unknown" else item["imported"],
                item["skipped_rows"],
                "ไม่ยืนยัน" if item["status"] == "unknown" else item["homes_updated"],
                status,
            ))

        def show_detail(_event):
            selection = tree.selection()
            if selection:
                item = result["files"][int(selection[0])]
                status = tree.item(selection[0], "values")[-1]
                details.set(f"{item['display_name']}: {status}")

        tree.bind("<<TreeviewSelect>>", show_detail)
        create_muted_label(container, textvariable=details, wraplength=680).grid(
            row=4, column=0, sticky=tk.W, pady=(Spacing.XS, 0)
        )
        create_primary_button(
            container, text="ปิด", command=window.destroy
        ).grid(row=5, column=0, sticky=tk.E, pady=(Spacing.SM, 0))
        window.grab_set()

    def _open_43_data_correction(self):
        selection = self.import_tree.selection()
        if not selection:
            messagebox.showwarning(
                "ยังไม่ได้เลือกแฟ้ม",
                "เลือกแฟ้มที่ต้องการตรวจสอบหรือปรับแต่งก่อน",
                parent=self.root,
            )
            return

        entry_index = int(selection[0])
        entry = self.import_entries[entry_index]
        issues = entry.get("validation_issues", [])
        if not issues:
            messagebox.showinfo(
                "ไม่มีข้อมูลที่ต้องปรับแต่ง",
                "แฟ้มนี้ไม่มีรายการข้อผิดพลาดจากการตรวจสอบ",
                parent=self.root,
            )
            return

        window = ttk.Toplevel(self.root)
        window.title("ปรับแต่งข้อมูลก่อนนำเข้า")
        window.geometry("940x500")
        window.minsize(720, 360)
        window.transient(self.root)
        container = ttk.Frame(window)
        container.pack(fill=tk.BOTH, expand=True, padx=Spacing.MD, pady=Spacing.MD)
        container.columnconfigure(0, weight=1)
        container.rowconfigure(1, weight=1)
        create_muted_label(
            container,
            text=(
                f"{entry.get('display_name', '')} — "
                "แก้ไขเฉพาะข้อมูลในหน่วยความจำ; ZIP ต้นฉบับจะไม่เปลี่ยน"
            ),
        ).grid(row=0, column=0, sticky=tk.W, pady=(0, Spacing.XS))

        columns = ("row", "field", "value", "issue")
        issue_tree = ttk.Treeview(
            container, columns=columns, show="headings", selectmode="browse"
        )
        for column, title, width in (
            ("row", "แถวข้อมูล", 85),
            ("field", "คอลัมน์ไฟล์", 150),
            ("value", "ค่าปัจจุบัน", 180),
            ("issue", "ผลการตรวจสอบ", 470),
        ):
            issue_tree.heading(column, text=title)
            issue_tree.column(
                column,
                width=width,
                minwidth=60,
                anchor=tk.CENTER if column == "row" else tk.W,
            )
        issue_scroll = ttk.Scrollbar(
            container, orient=tk.VERTICAL, command=issue_tree.yview
        )
        issue_tree.configure(yscrollcommand=issue_scroll.set)
        issue_tree.grid(row=1, column=0, sticky=tk.NSEW)
        issue_scroll.grid(row=1, column=1, sticky=tk.NS)

        pending_values = {}
        for issue_index, issue in enumerate(issues):
            row_index = issue.get("row_index")
            source_column = issue.get("source_column")
            editable = row_index is not None and source_column is not None
            current_value = ""
            if editable:
                current_value = entry["rows"][row_index].get(source_column, "")
            issue_tree.insert(
                "",
                tk.END,
                iid=str(issue_index),
                values=(
                    row_index + 1 if row_index is not None else "—",
                    source_column or issue.get("column") or "โครงสร้าง",
                    current_value,
                    issue.get("message", ""),
                ),
                tags=("editable",) if editable else ("readonly",),
            )
        issue_tree.tag_configure("editable", foreground=Colors.TEXT_PRIMARY)
        issue_tree.tag_configure("readonly", foreground=Colors.TEXT_MUTED)

        actions = ttk.Frame(container)
        actions.grid(row=2, column=0, columnspan=2, sticky=tk.EW, pady=(Spacing.SM, 0))

        def edit_selected_value():
            selected_issue = issue_tree.selection()
            if not selected_issue:
                messagebox.showwarning(
                    "ยังไม่ได้เลือกข้อมูล",
                    "เลือกแถวข้อผิดพลาดที่ต้องการแก้ก่อน",
                    parent=window,
                )
                return
            issue_index = int(selected_issue[0])
            issue = issues[issue_index]
            row_index = issue.get("row_index")
            source_column = issue.get("source_column")
            if row_index is None or source_column is None:
                messagebox.showinfo(
                    "แก้จากตารางนี้ไม่ได้",
                    "ข้อผิดพลาดนี้เกี่ยวกับ Mapping หรือ schema "
                    "ไม่ใช่ค่ารายแถว กรุณาแก้โครงสร้างแล้วตรวจใหม่",
                    parent=window,
                )
                return

            key = (row_index, source_column)
            current_value = pending_values.get(
                key, entry["rows"][row_index].get(source_column, "")
            )
            new_value = simpledialog.askstring(
                "ปรับแต่งข้อมูล",
                (
                    f"แถวข้อมูล {row_index + 1}, คอลัมน์ {source_column}\n"
                    f"{issue.get('message', '')}"
                ),
                initialvalue="" if current_value is None else str(current_value),
                parent=window,
            )
            if new_value is None:
                return
            pending_values[key] = new_value
            values = list(issue_tree.item(selected_issue[0], "values"))
            values[2] = new_value
            issue_tree.item(selected_issue[0], values=values)

        def revalidate_changes():
            for (row_index, source_column), value in pending_values.items():
                entry["rows"][row_index][source_column] = value
            window.destroy()
            self._revalidate_43_entry(entry_index)

        edit_button = create_secondary_button(
            actions,
            text="✏️ แก้ไขค่าที่เลือก",
            command=edit_selected_value,
        )
        edit_button.pack(side=tk.LEFT, padx=(0, Spacing.SM))
        create_success_button(
            actions,
            text="ตรวจสอบซ้ำ",
            command=revalidate_changes,
        ).pack(side=tk.LEFT)
        create_ghost_button(
            actions,
            text="ปิดโดยไม่ใช้การแก้ไข",
            command=window.destroy,
        ).pack(side=tk.RIGHT)
        issue_tree.bind("<Double-1>", lambda _event: edit_selected_value())
        window.grab_set()

    def _revalidate_43_entry(self, entry_index):
        if self.import_busy:
            return
        entry = self.import_entries[entry_index]
        self._set_43_import_busy(True)
        self.import_status_var.set("กำลังตรวจสอบข้อมูลที่ปรับแต่ง...")

        def worker():
            try:
                validate_import_entries(
                    dict(self.config.get("district_db", {})),
                    [entry],
                    log_callback=lambda message: self._queue_43_import_event(
                        ("log", message)
                    ),
                )
                self._queue_43_import_event(
                    ("revalidate_done", entry_index, None)
                )
            except Exception as error:
                self._queue_43_import_event(
                    ("revalidate_done", entry_index, error)
                )

        try:
            threading.Thread(target=worker, daemon=True).start()
        except RuntimeError as error:
            self._set_43_import_busy(False)
            self.import_status_var.set(f"เริ่มตรวจสอบซ้ำไม่สำเร็จ: {error}")
            log_error(f"เริ่มตรวจสอบข้อมูล 43 แฟ้มซ้ำไม่สำเร็จ: {error}")

    def _start_43_import(self):
        if self.import_busy:
            return
        selected = [
            entry for entry in self.import_entries
            if entry.get("checked")
            and entry.get("mapping")
            and entry.get("validation_ok") is True
        ]
        if not selected:
            messagebox.showwarning(
                "ไม่มีแฟ้มที่ผ่านการตรวจสอบ",
                "เลือกได้เฉพาะแฟ้มที่ผ่านการตรวจสอบโครงสร้างและข้อมูลก่อนนำเข้า",
                parent=self.root,
            )
            return
        self._set_43_import_busy(True)
        self.import_status_var.set("กำลังนำเข้าฐานข้อมูลอำเภอ...")

        def worker():
            try:
                result = import_selected_files(
                    dict(self.config.get("district_db", {})),
                    selected,
                    log_callback=lambda message: self._queue_43_import_event(
                        ("log", message)
                    ),
                )
                self._queue_43_import_event(("operation_done", "import", result, None))
            except Exception as error:
                partial = (
                    error.partial_result
                    if isinstance(error, F43ImportPartialError) else None
                )
                self._queue_43_import_event(("operation_done", "import", partial, error))

        try:
            threading.Thread(target=worker, daemon=True).start()
        except RuntimeError as error:
            self._set_43_import_busy(False)
            self.import_status_var.set(f"เริ่มนำเข้าไม่สำเร็จ: {error}")
            log_error(f"เริ่มนำเข้าแฟ้ม 43 แฟ้มไม่สำเร็จ: {error}")

    def _start_43_full_import(self):
        if self.import_busy:
            return
        selected = [
            entry for entry in self.import_entries
            if entry.get("checked")
            and entry.get("mapping")
            and entry.get("validation_ok") is True
        ]
        if not selected:
            messagebox.showwarning(
                "ไม่มีแฟ้มที่ผ่านการตรวจสอบ",
                "เลือกแฟ้มที่ผ่านการตรวจสอบก่อน Full Import F43",
                parent=self.root,
            )
            return

        self._set_43_import_busy(True)
        self.import_status_var.set(
            "กำลังนำเข้าฐานอำเภอ แล้วส่งข้อมูลชุดเดียวกันขึ้น Host DB..."
        )

        def worker():
            import_result = None
            try:
                import_result = import_selected_files(
                    dict(self.config.get("district_db", {})),
                    selected,
                    log_callback=lambda message: self._queue_43_import_event(
                        ("log", message)
                    ),
                )
                imported_entries = [
                    entry for entry in selected if entry.get("imported_keys")
                ]
                if not imported_entries:
                    raise ValueError(
                        "นำเข้าฐานอำเภอแล้วแต่ไม่มีรายการที่ส่งต่อขึ้น Host DB ได้"
                    )
                try:
                    uploaded_count = self._upload_43_entries_to_host_db(
                        imported_entries
                    )
                except Exception as error:
                    self._queue_43_import_event((
                        "full_import_done",
                        import_result,
                        getattr(error, "uploaded_count", 0),
                        error,
                    ))
                    return
                self._queue_43_import_event((
                    "full_import_done", import_result, uploaded_count, None
                ))
            except Exception as error:
                if isinstance(error, F43ImportPartialError):
                    import_result = error.partial_result
                self._queue_43_import_event((
                    "full_import_done", import_result, None, error
                ))

        try:
            threading.Thread(target=worker, daemon=True).start()
        except RuntimeError as error:
            self._set_43_import_busy(False)
            self.import_status_var.set(f"เริ่ม Full Import F43 ไม่สำเร็จ: {error}")
            log_error(f"เริ่ม Full Import F43 ไม่สำเร็จ: {error}")

    def _upload_43_entries_to_host_db(self, selected):
        grouped = {}
        for entry in selected:
            mapping = entry["mapping"]
            task_code = str(mapping.get("task_code", "")).upper()
            group = grouped.setdefault(task_code, {
                "mapping": mapping,
                "columns": [],
                "keys": set(),
                "hospcodes": set(),
            })
            group["columns"] = (
                group["columns"]
                or list(entry.get("imported_key_columns", []))
            )
            group["keys"].update(entry["imported_keys"])
            group["hospcodes"].update(entry.get("hospcodes", []))

        config = {
            "district_db": dict(self.config.get("district_db", {})),
            "hostatom_db": dict(self.config.get("hostatom_db", {})),
        }
        uploaded_count = 0
        try:
            for task_code, group in grouped.items():
                if not group["columns"] or not group["keys"]:
                    raise ValueError(
                        f"{task_code}: ไม่พบ Primary Key ของรายการนำเข้า"
                    )
                if not group["hospcodes"]:
                    raise ValueError(
                        f"{task_code}: ไฟล์ไม่มี HOSPCODE จึงไม่สามารถจำกัด "
                        "ขอบเขตการส่งขึ้น Host DB ได้"
                    )
                keys = sorted(
                    group["keys"], key=lambda key: tuple(map(str, key))
                )
                for offset in range(0, len(keys), 500):
                    result = run_sync_task(
                        group["mapping"],
                        config=config,
                        progress_callback=lambda message, current=0, total=0: (
                            self._queue_43_import_event(("log", message))
                        ),
                        sync_options={
                            "sync_mode": "full",
                            "hospital_scope": "selected_only",
                        },
                        selected_hospcodes=sorted(group["hospcodes"]),
                        source_filter={
                            "columns": group["columns"],
                            "keys": keys[offset:offset + 500],
                        },
                    )
                    count = result.get("count", 0)
                    uploaded_count += count
                    self._queue_43_import_event((
                        "log",
                        f"{task_code}: ส่ง {count} รายการที่นำเข้าขึ้น Host DB สำเร็จ",
                    ))
        except Exception as error:
            raise _F43UploadError(uploaded_count, error) from error
        return uploaded_count

    def _send_43_to_hostatom(self):
        if self.import_busy:
            return
        selected = [
            entry for entry in self.import_entries
            if entry.get("checked") and entry.get("mapping")
            and entry.get("imported_keys")
        ]
        if not selected:
            messagebox.showwarning(
                "ไม่มีข้อมูลนำเข้า",
                "เลือกแฟ้มที่นำเข้าสำเร็จแล้ว จึงจะส่งข้อมูลชุดนี้ขึ้น Host DB ได้",
                parent=self.root,
            )
            return

        self._set_43_import_busy(True)
        self.import_status_var.set("กำลังส่งเฉพาะ Primary Key ที่นำเข้าขึ้น Host DB...")

        def worker():
            try:
                uploaded_count = self._upload_43_entries_to_host_db(selected)
                self._queue_43_import_event((
                    "operation_done", "upload", uploaded_count, None
                ))
            except Exception as error:
                self._queue_43_import_event(("operation_done", "upload", None, error))

        try:
            threading.Thread(target=worker, daemon=True).start()
        except RuntimeError as error:
            self._set_43_import_busy(False)
            self.import_status_var.set(f"เริ่มส่งขึ้น Host DB ไม่สำเร็จ: {error}")
            log_error(f"เริ่มส่งแฟ้ม 43 แฟ้มขึ้น Host DB ไม่สำเร็จ: {error}")

    def _drain_43_import_events(self):
        self._import_event_after_id = None
        # จำกัดงานต่อรอบ ไม่ให้ระบายคิวยาว ๆ ในครั้งเดียวจนหน้าจอค้าง
        _handled = 0
        try:
            while _handled < 60:
                try:
                    event = self.import_event_queue.get_nowait()
                except queue.Empty:
                    break
                _handled += 1
                if event[0] == "log":
                    self._append_43_import_log(event[1])
                elif event[0] == "scan_done":
                    entries, error = event[1], event[2]
                    self._set_43_import_busy(False)
                    if error is not None:
                        self.import_status_var.set(f"ตรวจสอบไฟล์ไม่สำเร็จ: {error}")
                        self._append_43_import_log(f"ERROR: {error}")
                        messagebox.showerror(
                            "ตรวจสอบไฟล์ไม่สำเร็จ", str(error), parent=self.root
                        )
                    else:
                        self.import_entries = entries
                        self._render_43_import_entries()
                        passed = sum(
                            entry.get("validation_ok") is True
                            for entry in entries
                        )
                        failed = len(entries) - passed
                        self.import_status_var.set(
                            f"ตรวจสอบก่อนนำเข้าแล้ว: ผ่าน {passed} แฟ้ม, "
                            f"ไม่ผ่าน {failed} แฟ้ม"
                        )
                        self._append_43_import_log(
                            f"สรุปตรวจสอบก่อนนำเข้า: ผ่าน {passed} แฟ้ม; "
                            f"ไม่ผ่าน {failed} แฟ้ม; "
                            "นำเข้าได้เฉพาะแฟ้มที่ผ่านการตรวจสอบ"
                        )
                        if entries:
                            self.import_tree.selection_set("0")
                            self._on_43_import_selection()
                elif event[0] == "revalidate_done":
                    entry_index, error = event[1], event[2]
                    self._set_43_import_busy(False)
                    if error is not None:
                        self.import_status_var.set(
                            f"ตรวจสอบข้อมูลซ้ำไม่สำเร็จ: {error}"
                        )
                        self._append_43_import_log(
                            f"ตรวจสอบข้อมูลซ้ำไม่สำเร็จ: {error}"
                        )
                        messagebox.showerror(
                            "ตรวจสอบซ้ำไม่สำเร็จ", str(error), parent=self.root
                        )
                    else:
                        self._render_43_import_entries()
                        self.import_tree.selection_set(str(entry_index))
                        self._on_43_import_selection()
                        entry = self.import_entries[entry_index]
                        if entry.get("validation_ok"):
                            self.import_status_var.set(
                                "ข้อมูลผ่านการตรวจสอบแล้ว "
                                "เลือกแฟ้มในช่องแรกเพื่อนำเข้า"
                            )
                        else:
                            self.import_status_var.set(entry.get("status", "ยังมีข้อผิดพลาด"))
                elif event[0] == "auto_repair_done":
                    result, error = event[1], event[2]
                    self._set_43_import_busy(False)
                    if error is not None:
                        self.import_status_var.set(
                            f"ปรับแต่งอัตโนมัติไม่สำเร็จ: {error}"
                        )
                        self._append_43_import_log(
                            f"ปรับแต่งอัตโนมัติไม่สำเร็จ: {error}"
                        )
                        messagebox.showerror(
                            "ปรับแต่งอัตโนมัติไม่สำเร็จ",
                            str(error),
                            parent=self.root,
                        )
                    else:
                        self._render_43_import_entries()
                        self._on_43_import_selection()
                        summary = (
                            f"ปรับแต่งอัตโนมัติแล้ว {len(result['corrections'])} จุด "
                            f"จาก {result['files_checked']} แฟ้ม; "
                            f"ข้าม {result['skipped_rows']} แถว"
                        )
                        self.import_status_var.set(summary)
                        self._append_43_import_log(summary)
                        self._show_43_auto_repair_result(result)
                elif event[0] == "full_import_done":
                    import_result, uploaded_count, error = (
                        event[1], event[2], event[3]
                    )
                    self._set_43_import_busy(False)
                    self._render_43_import_entries()
                    self._on_43_import_selection()
                    if import_result is None:
                        message = (
                            f"Full Import F43 ไม่สำเร็จ: {error}\n\n"
                            "ตรวจสอบ Live Log; หากนำเข้าฐานอำเภอไปแล้วบางแฟ้ม "
                            "ข้อมูลที่ Commit แล้วจะยังคงอยู่"
                        )
                        self.import_status_var.set("Full Import F43 ไม่สำเร็จ")
                        self._append_43_import_log(message)
                        messagebox.showerror(
                            "Full Import F43 ไม่สำเร็จ",
                            message,
                            parent=self.root,
                        )
                    else:
                        status = (
                            f"ฐานอำเภอยืนยันนำเข้า {import_result['imported']} รายการ; "
                        )
                        if isinstance(error, F43ImportPartialError):
                            status += "ยังไม่ได้ส่งขึ้น Host DB; "
                        else:
                            status += f"Host DB ส่ง {uploaded_count or 0} รายการ; "
                        status += (
                            f"อัปเดตพิกัด {import_result['homes_updated']} หลังคาเรือน"
                        )
                        if import_result.get("skipped_rows"):
                            status += (
                                f"; ข้าม {import_result['skipped_rows']} แถว"
                            )
                        failed_files = import_result.get("failed_files", [])
                        if isinstance(error, F43ImportPartialError):
                            status += f"; นำเข้าฐานอำเภอไม่สมบูรณ์: {error}"
                        elif error is not None:
                            status += f"; ส่งขึ้น Host DB ไม่สำเร็จ: {error}"
                        if failed_files:
                            status += f"; มีแฟ้มไม่สำเร็จ/ไม่ยืนยัน {len(failed_files)} แฟ้ม"
                        self.import_status_var.set(status)
                        self._append_43_import_log(f"Full Import F43: {status}")
                        title = (
                            "Full Import F43 เสร็จสิ้น (มีรายการไม่สำเร็จหรือถูกข้าม)"
                            if error is not None or failed_files or import_result.get("skipped_rows")
                            else "Full Import F43 สำเร็จ"
                        )
                        self._show_43_import_result(
                            import_result, title,
                            status + "\nรายละเอียดรายแฟ้มเป็นผลการนำเข้าฐานอำเภอ",
                        )
                elif event[0] == "operation_done":
                    action, result, error = event[1], event[2], event[3]
                    self._set_43_import_busy(False)
                    if error is not None:
                        partial_count = getattr(error, "uploaded_count", 0)
                        error_message = str(error)
                        if action == "upload":
                            error_message = (
                                "ส่งขึ้น Host DB ไม่สำเร็จหลังส่งสำเร็จแล้ว "
                                f"{partial_count} รายการ: {error_message}"
                            )
                        self.import_status_var.set(f"ทำงานไม่สำเร็จ: {error_message}")
                        if action == "import":
                            self._render_43_import_entries()
                            self._on_43_import_selection()
                        self._append_43_import_log(f"ERROR: {error}")
                        if action == "import" and isinstance(error, F43ImportPartialError):
                            summary = (
                                f"ยืนยันนำเข้าฐานอำเภอแล้ว {result['imported']} รายการ; "
                                f"ข้าม {result['skipped_rows']} แถว; "
                                f"หยุดเนื่องจากข้อผิดพลาด: {error}"
                            )
                            self._show_43_import_result(
                                result, "นำเข้าไม่สมบูรณ์", summary
                            )
                        else:
                            messagebox.showerror(
                                "ดำเนินการไม่สำเร็จ", error_message, parent=self.root
                            )
                    elif action == "import":
                        self._render_43_import_entries()
                        self._on_43_import_selection()
                        status = (
                            f"นำเข้าสำเร็จ {result['imported']} รายการ; "
                            f"อัปเดตพิกัด {result['homes_updated']} หลังคาเรือน"
                        )
                        if result.get("skipped_rows"):
                            status += (
                                f"; ข้าม {result['skipped_rows']} แถวที่ "
                                "ไม่ผ่านเงื่อนไขการตรวจสอบ"
                            )
                        failed_files = result.get("failed_files", [])
                        if failed_files:
                            status += f"; มีแฟ้มไม่สำเร็จ/ไม่ยืนยัน {len(failed_files)} แฟ้ม"
                        self.import_status_var.set(status)
                        summary = f"สรุป: {status}"
                        if failed_files:
                            summary += "; แฟ้ม: " + ", ".join(failed_files)
                        self._append_43_import_log(summary)
                        title = (
                            "นำเข้าข้อมูลเสร็จสิ้น (มีรายการไม่สำเร็จหรือถูกข้าม)"
                            if failed_files or result.get("skipped_rows")
                            else "นำเข้าข้อมูลสำเร็จ"
                        )
                        self._show_43_import_result(result, title, status)
                    else:
                        self.import_status_var.set("ส่งข้อมูลที่นำเข้าขึ้น Host DB สำเร็จ")
                elif event[0] == "provision_status_done":
                    statuses, error = event[1], event[2]
                    self.f43_setup_status_loading = False
                    self.btn_f43_refresh_status.configure(state=tk.NORMAL)
                    if error is not None:
                        self.f43_setup_status_loaded = False
                        self.f43_setup_status_var.set(
                            f"ตรวจสอบสถานะไม่สำเร็จ: {error}"
                        )
                        self._append_43_import_log(
                            f"Auto-Setup: ตรวจสถานะไม่สำเร็จ: {error}"
                        )
                        log_error(
                            f"ตรวจสอบ schema 43 แฟ้มไม่สำเร็จ: {error}"
                        )
                    else:
                        self.f43_setup_status_loaded = True
                        self.f43_setup_status = statuses
                        self._render_43_setup_rows()
                        self.f43_setup_status_var.set(
                            "ตรวจสอบสถานะโครงสร้าง 43 แฟ้ม v"
                            f"{STANDARD_VERSION} แล้ว"
                        )
                elif event[0] == "provision_progress":
                    message, current, total = event[1], event[2], event[3]
                    self._append_43_import_log(f"Auto-Setup: {message}")
                    self.f43_setup_status_var.set(message)
                    self.f43_setup_progress.configure(
                        maximum=max(1, total), value=current
                    )
                elif event[0] == "provision_done":
                    result, error = event[1], event[2]
                    self.f43_setup_busy = False
                    self.btn_f43_provision.configure(state=tk.NORMAL)
                    self.btn_f43_select_all.configure(state=tk.NORMAL)
                    if error is not None:
                        message = (
                            "การติดตั้งหยุดเมื่อพบข้อผิดพลาด; "
                            "ตารางที่สร้างไปแล้วจะคงอยู่และรันซ้ำได้"
                        )
                        self.f43_setup_status_var.set(f"{message}: {error}")
                        messagebox.showerror(
                            "ติดตั้งโครงสร้างไม่สำเร็จ",
                            f"{message}\n\n{error}",
                            parent=self.root,
                        )
                        self._append_43_import_log(
                            f"Auto-Setup ERROR: {error}"
                        )
                        log_error(
                            f"ติดตั้ง schema 43 แฟ้มไม่สำเร็จ: {error}"
                        )
                    else:
                        message = (
                            f"ประมวลผล {result['processed']} แฟ้ม "
                            f"ตามมาตรฐาน v{result['standard_version']} แล้ว"
                        )
                        self.f43_setup_status_var.set(message)
                        self.f43_setup_progress.configure(
                            value=result["processed"]
                        )
                        self.f43_setup_status_loaded = False
                        self._load_43_setup_status()
                        self._append_43_import_log("Auto-Setup: " + message)
                        self._refresh_sql_mappings()
                        messagebox.showinfo(
                            "ติดตั้งโครงสร้างสำเร็จ",
                            message
                            + "\n\nMapping ใหม่จะเปิดใช้งานสำหรับนำเข้าไฟล์และส่ง "
                            "District→Host DB (Mapping เดิมคงสถานะไว้); "
                            "การดึง JHCIS จะข้าม Mapping "
                            "ที่ยังไม่มี jhcis_extract_sql",
                            parent=self.root,
                        )
        except queue.Empty:
            pass
        # ไม่ตั้งเวลาวนซ้ำ — ปลุกเฉพาะเมื่อมีเหตุการณ์ใหม่ผ่าน _queue_43_import_event
        # (ถ้ายังเหลือคิวเกินขีดต่อรอบ ให้ปลุกต่อทันที)
        if not self.import_event_queue.empty() and getattr(self, "_import_event_after_id", None) is None:
            try:
                self._import_event_after_id = self.root.after(250, self._drain_43_import_events)
            except (tk.TclError, RuntimeError, AttributeError):
                pass

    def _reset_sql_mapping_form(self):
        self.mapping_full_refresh = None
        self._clear_mapping_comparison()
        self.mapping_pk_request_id += 1
        self.mapping_pk_saved = None
        self.mapping_pk_loading = False
        self.mapping_pk_error = None
        self.mapping_pk_dirty = False
        self._cancel_mapping_column_load()
        self.mapping_test_request_id += 1
        self.mapping_form_loading = True
        self.mapping_form_id = None
        self.mapping_form_dirty = False
        self.mapping_f43_filename = None
        self.mapping_autofill_values = {}
        self.mapping_column_defs = []
        self._apply_mapping_edit_lock(True)
        for entry in self.sql_mapping_entries.values():
            entry.delete(0, tk.END)
        self.sql_mapping_entries["sort_order"].insert(0, "0")
        self.sql_mapping_active_var.set(True)
        self.mapping_sql_text.delete("1.0", tk.END)
        self.mapping_sql_text.edit_modified(False)
        self.mapping_form_status_var.set("เพิ่ม Mapping ใหม่")
        self.mapping_sql_context_var.set("Mapping ใหม่ — ยังไม่มี SQL ที่บันทึก")
        self.mapping_column_status_var.set("ยังไม่ได้ดึงโครงสร้างคอลัมน์")
        self._render_mapping_columns([])
        self._render_mapping_standard_reference("")
        self.mapping_column_tabs.set("ผล SQL จาก JHCIS")
        self.generated_mapping_scripts = None
        self._set_mapping_output_scripts({})
        self.mapping_ddl_status_var.set("สร้างสคริปต์เพื่อเริ่มใช้งาน")
        self.btn_delete_sql_mapping.configure(state=tk.DISABLED)
        self.btn_test_mapping_sql.configure(state=tk.NORMAL)
        self.mapping_form_loading = False
        self._refresh_mapping_pk_status()
        self._stop_mapping_state_blink()
        self.mapping_state_status_var.set("เพิ่ม Mapping ใหม่ — ยังไม่ได้บันทึกสถานะ")

    def _apply_mapping_edit_lock(self, editing=None):
        if editing is not None:
            self.mapping_edit_unlocked = bool(editing)
        unlocked = getattr(self, "mapping_edit_unlocked", True)
        if not unlocked:
            # ฟอร์มถูกล็อก: หยุดการกระพริบแถบสถานะ ไม่ตั้งเวลา after() วนซ้ำ
            self._stop_mapping_state_blink()
        state = tk.NORMAL if unlocked else tk.DISABLED
        for entry in self.sql_mapping_entries.values():
            entry.configure(state=state)
        self.sql_mapping_active_switch.configure(state=state)
        self.mapping_sql_text.configure(state=tk.NORMAL)
        self.btn_save_sql_mapping.configure(state=state)
        edit_button = getattr(self, "btn_edit_sql_mapping", None)
        if edit_button is not None:
            can_edit = (
                not unlocked and self.mapping_form_id is not None
                and not getattr(self, "mapping_save_in_progress", False)
            )
            edit_button.configure(state=tk.NORMAL if can_edit else tk.DISABLED)

    def _unlock_mapping_for_edit(self):
        if self.mapping_save_in_progress or self.mapping_form_id is None:
            return
        self._apply_mapping_edit_lock(True)
        self.mapping_form_status_var.set(
            "โหมดแก้ไข: แก้ไขข้อมูลหรือ SQL แล้วกดบันทึก Mapping"
        )
        self.sql_mapping_entries["task_name"].focus_set()

    def _set_mapping_entry(self, key, value):
        entry = self.sql_mapping_entries[key]
        entry.delete(0, tk.END)
        if value is not None:
            entry.insert(0, str(value))

    def _mapping_generated_names(self, task_code):
        if not task_code.strip():
            return {
                "local_source_table": "",
                "host_staging_table": "",
                "host_procedure_name": "",
            }
        suffix = re.sub(r"[^A-Za-z0-9_]", "_", task_code.lower()).strip("_")
        suffix = suffix or "item"
        return {
            "local_source_table": f"org_{suffix}",
            "host_staging_table": f"store_{suffix}",
            "host_procedure_name": f"sp_merge_{suffix}",
        }

    def _highlight_current_mapping_row(self):
        """ย้ายไฮไลต์สีแดงไปยังแถวที่โหลดอยู่ในฟอร์มตอนนี้ (เฉพาะแถวนั้น)"""
        tree = getattr(self, "sql_mapping_tree", None)
        if tree is None:
            return
        current_id = getattr(self, "mapping_form_id", None)
        current_iid = str(current_id) if current_id is not None else None
        try:
            children = list(tree.get_children())
        except Exception:
            return
        for item in children:
            try:
                tags = tuple(tree.item(item, "tags") or ())
            except Exception:
                continue
            has_current = "current_mapping" in tags
            is_target = current_iid is not None and str(item) == current_iid
            if is_target and not has_current:
                try:
                    tree.item(item, tags=tags + ("current_mapping",))
                except Exception:
                    pass
                # เพิ่มเครื่องหมายนำหน้าค่า Procedure ของแถวปัจจุบันให้เด่นชัด
                try:
                    values = list(tree.item(item, "values"))
                    # คอลัมน์ procedure คือลำดับที่ 4 (0-based) หลังเพิ่มคอลัมน์ใหม่
                    if len(values) > 4:
                        proc = str(values[4] or "")
                        if proc and not proc.startswith("●"):
                            values[4] = f"● {proc}"
                            tree.item(item, values=tuple(values))
                except Exception:
                    pass
            elif has_current and not is_target:
                new_tags = tuple(t for t in tags if t != "current_mapping")
                try:
                    tree.item(item, tags=new_tags)
                except Exception:
                    pass
                try:
                    values = list(tree.item(item, "values"))
                    if len(values) > 4:
                        proc = str(values[4] or "")
                        if proc.startswith("● "):
                            values[4] = proc[2:]
                            tree.item(item, values=tuple(values))
                except Exception:
                    pass

    def _load_sql_mapping_form(self, mapping):
        self.mapping_full_refresh = None
        self._clear_mapping_comparison()
        mapping = dict(mapping)
        self.mapping_pk_request_id += 1
        self.mapping_pk_saved = None
        self.mapping_pk_error = None
        self.mapping_pk_dirty = False
        self.mapping_pk_loading = True
        self._cancel_mapping_column_load()
        self.mapping_test_request_id += 1
        self.mapping_form_loading = True
        self.mapping_form_id = int(mapping["id"])
        self.mapping_form_dirty = False
        self._highlight_current_mapping_row()
        self.btn_test_mapping_sql.configure(state=tk.NORMAL)
        self._apply_mapping_edit_lock(True)
        for key in ("task_code", "task_name", "local_source_table",
                    "host_staging_table", "host_procedure_name",
                    "sort_order"):
            self._set_mapping_entry(key, mapping.get(key, mapping.get(
                "district_table" if key == "local_source_table" else key, ""
            )))
        self.mapping_f43_filename = mapping.get("f43_filename")
        self.sql_mapping_active_var.set(bool(mapping.get("is_active", True)))
        self.mapping_sql_text.delete("1.0", tk.END)
        self.mapping_sql_text.insert(
            "1.0", mapping.get("jhcis_extract_sql") or ""
        )
        self.mapping_sql_text.edit_modified(False)
        self.mapping_autofill_values = self._mapping_generated_names(
            self.sql_mapping_entries["task_code"].get().strip()
        )
        self.mapping_form_status_var.set(
            f"กำลังแก้ไข Mapping {self.sql_mapping_entries['task_code'].get().strip()}"
        )
        task_code = self.sql_mapping_entries["task_code"].get().strip().upper()
        query = str(mapping.get("jhcis_extract_sql") or "").strip()
        self.mapping_sql_context_var.set(
            f"{task_code} — SQL ที่บันทึกไว้ (ยังไม่ยืนยันความถูกต้อง)"
            if query else f"{task_code} — ยังไม่มี SQL ดึงตรงที่บันทึกไว้"
        )
        self.mapping_column_defs = []
        self._render_mapping_columns([])
        self.mapping_column_status_var.set(
            "กำลังเตรียมตรวจ metadata จาก SQL ที่บันทึกไว้"
            if query else "ไม่มี SQL ดึงตรง จึงยังไม่มีคอลัมน์จากผล SQL"
        )
        self._render_mapping_standard_reference(task_code)
        self._update_mapping_state_status()
        self.mapping_column_tabs.set(
            "ผล SQL จาก JHCIS" if query else "อ้างอิงมาตรฐาน v2.4"
        )
        self.generated_mapping_scripts = None
        self._set_mapping_output_scripts({})
        self.mapping_ddl_status_var.set("สคริปต์ยังไม่ถูกสร้าง")
        self.btn_delete_sql_mapping.configure(state=tk.NORMAL)
        self.mapping_form_loading = False
        self._apply_mapping_edit_lock(False)
        self._refresh_mapping_pk_status()
        self._load_mapping_primary_keys(self.mapping_form_id, self.mapping_pk_request_id)
        if query:
            self.root.after(
                250, self._start_automatic_mapping_columns,
                self.mapping_form_id, self.mapping_column_request_id, query,
            )

    def _cancel_mapping_column_load(self):
        self.mapping_column_request_id += 1
        self.mapping_column_pending = None
        if not self.mapping_column_loading:
            return
        self.mapping_column_loading = False
        self.btn_extract_mapping_columns.configure(state=tk.NORMAL)
        self.btn_test_mapping_sql.configure(state=tk.NORMAL)
        self._apply_mapping_edit_lock()

    def _on_mapping_task_code_changed(self, event=None):
        if self.mapping_form_loading:
            return
        self._render_mapping_standard_reference(
            self.sql_mapping_entries["task_code"].get()
        )
        generated = self._mapping_generated_names(
            self.sql_mapping_entries["task_code"].get().strip()
        )
        for key, value in generated.items():
            entry = self.sql_mapping_entries[key]
            current = entry.get().strip()
            previous = self.mapping_autofill_values.get(key, "")
            if not current or current == previous:
                self._set_mapping_entry(key, value)
        self.mapping_autofill_values = generated
        self._on_mapping_form_changed()

    def _on_mapping_form_changed(self, event=None):
        if self.mapping_form_loading:
            return
        self.mapping_full_refresh = None
        self._clear_mapping_comparison()
        self.mapping_form_dirty = True
        self.mapping_form_status_var.set("มีการแก้ไขที่ยังไม่ได้บันทึก")
        self._invalidate_generated_mapping_scripts(
            "ข้อมูล Mapping เปลี่ยน กรุณาสร้างสคริปต์ใหม่"
        )
        self._update_mapping_state_status()

    def _update_mapping_state_status(self):
        """อัปเดตแถบสถานะ Mapping: พื้นหลังสีเขียวกระพริบเมื่อเปิดใช้งาน,
        พื้นหลังสีแดงกระพริบเมื่อปิดการใช้งาน"""
        blink_job = getattr(self, "mapping_state_blink_job", None)
        if blink_job is not None:
            try:
                self.root.after_cancel(blink_job)
            except (tk.TclError, RuntimeError):
                pass
            self.mapping_state_blink_job = None

        status_var = getattr(self, "mapping_state_status_var", None)
        active_var = getattr(self, "sql_mapping_active_var", None)
        if status_var is None or active_var is None:
            # ฟอร์มยังสร้างไม่เสร็จ (เช่น โหลด Mapping ระหว่าง khởi tạo UI)
            # ข้ามการอัปเดตแถบสถานะไปก่อน ไม่ให้โปรแกรมพัง
            return

        is_active = bool(active_var.get())
        self.mapping_state_blink_phase = False

        if is_active:
            status_var.set("สถานะ Mapping: เปิดใช้งาน")
            self._set_mapping_state_color(Colors.SUCCESS_LIGHT)
        else:
            status_var.set("สถานะ Mapping: ปิดใช้งาน")
            self._set_mapping_state_color(Colors.DANGER_LIGHT)

    def _set_mapping_state_color(self, background):
        """ตั้งสีพื้นหลังแถบสถานะ Mapping แบบคงที่ (ไม่ตั้งเวลาวนซ้ำ)"""
        label = getattr(self, "mapping_state_status_label", None)
        if label is None:
            return
        try:
            label.configure(background=background)
        except (tk.TclError, AttributeError):
            pass

    def _blink_mapping_state(self, active_color, alt_color):
        """คงไว้เพื่อความเข้ากันได้ — ไม่กระพริบวนซ้ำอีกต่อไป"""
        self._set_mapping_state_color(active_color)

    def _stop_mapping_state_blink(self):
        """หยุดการกระพริบของแถบสถานะ Mapping"""
        blink_job = getattr(self, "mapping_state_blink_job", None)
        if blink_job is not None:
            try:
                self.root.after_cancel(blink_job)
            except (tk.TclError, RuntimeError):
                pass
            self.mapping_state_blink_job = None
        label = getattr(self, "mapping_state_status_label", None)
        if label is not None:
            try:
                label.configure(background="")
            except (tk.TclError, AttributeError):
                pass

    def _toggle_all_mapping_active(self):
        """เปิด/ปิดใช้งาน Mapping ทั้งหมดพร้อมกัน"""
        if not self.sql_mapping_rows:
            messagebox.showinfo(
                "เปิด/ปิดใช้งาน Mapping ทั้งหมด",
                "ยังไม่มีรายการ Mapping ให้เปิด/ปิดใช้งาน\nกรุณารีเฟรชรายการ Mapping ก่อน",
                parent=self.root,
            )
            return

        # ตรวจสอบว่ามี Mapping ที่เปิดใช้งานอยู่หรือไม่
        active_count = sum(
            1 for row in self.sql_mapping_rows
            if bool(row.get("is_active", False))
        )
        total_count = len(self.sql_mapping_rows)
        new_active = active_count == 0  # ถ้าทั้งหมดปิดอยู่ ให้เปิดทั้งหมด

        action_text = "เปิดใช้งานทั้งหมด" if new_active else "ปิดการใช้งานทั้งหมด"
        if not messagebox.askyesno(
            action_text,
            f"คุณต้องการ{action_text} หรือไม่?\n(จำนวน Mapping ทั้งหมด {total_count} รายการ)",
            parent=self.root,
        ):
            return

        # อัปเดตฐานข้อมูลทีละรายการผ่าน worker
        self._set_mapping_write_in_progress(True)
        self.sql_mapping_status_var.set(
            f"กำลัง{action_text}..."
        )

        def worker():
            try:
                from sync_engine import save_sql_mapping, get_district_db_config
                from sync_engine import load_config

                cfg = load_config()
                district_db = get_district_db_config(cfg)

                updated = 0
                errors = []
                def _show_progress(done, total_items):
                    try:
                        self.root.after(
                            0,
                            lambda d=done, t=total_items: self.sql_mapping_status_var.set(
                                f"กำลัง{action_text}... ({d}/{t} รายการ)"
                            ),
                        )
                    except (tk.TclError, RuntimeError):
                        pass

                for index, row in enumerate(self.sql_mapping_rows, start=1):
                    mapping_id = int(row.get("id"))
                    _show_progress(index - 1, total_count)
                    try:
                        mapping = {
                            "id": mapping_id,
                            "task_code": row.get("task_code", ""),
                            "task_name": row.get("task_name", ""),
                            "district_table": row.get("local_source_table", ""),
                            "host_staging_table": row.get("host_staging_table", ""),
                            "host_procedure_name": row.get("host_procedure_name", ""),
                            "f43_filename": row.get("f43_filename"),
                            "is_active": new_active,
                            "sort_order": int(row.get("sort_order", 0) or 0),
                            "jhcis_extract_sql": row.get("jhcis_extract_sql") or "",
                            "jhcis_excluded_sql": row.get("jhcis_excluded_sql") or "",
                            "jhcis_excluded_source_sha256": row.get(
                                "jhcis_excluded_source_sha256", ""
                            ),
                        }
                        save_sql_mapping(district_db, mapping)
                        updated += 1
                    except Exception as exc:
                        errors.append(f"{row.get('task_code', mapping_id)}: {exc}")
                    _show_progress(index, total_count)

                def _finish():
                    self._set_mapping_write_in_progress(False)
                    if errors:
                        self.sql_mapping_status_var.set(
                            f"{action_text} สำเร็จ {updated}/{total_count} รายการ, "
                            f"ล้มเหลว {len(errors)} รายการ"
                        )
                        messagebox.showerror(
                            f"{action_text} บางส่วนไม่สำเร็จ",
                            "\n".join(errors[:20]),
                            parent=self.root,
                        )
                    else:
                        self.sql_mapping_status_var.set(
                            f"{action_text} สำเร็จทั้ง {total_count} รายการ"
                        )
                        self.toast_manager.show(
                            f"{action_text} แล้ว", "success"
                        )
                    self.sql_mapping_loaded = False
                    self._refresh_sql_mappings(full_refresh=True)
                    self._update_mapping_state_status()

                self.root.after(0, _finish)
            except Exception as exc:
                self.root.after(
                    0, lambda: self._finish_toggle_all_mapping(str(exc))
                )

        threading.Thread(target=worker, daemon=True).start()

    def _finish_toggle_all_mapping(self, error_msg):
        self._set_mapping_write_in_progress(False)
        self.sql_mapping_status_var.set(f"{error_msg}")
        messagebox.showerror(
            "เปิด/ปิดใช้งาน Mapping ทั้งหมดไม่สำเร็จ",
            error_msg,
            parent=self.root,
        )

    def _paste_into_mapping_sql(self, event=None):
        if self.mapping_save_in_progress:
            return "break"
        try:
            clip = self.root.clipboard_get()
        except tk.TclError:
            return "break"
        widget = self.mapping_sql_text
        widget.configure(state=tk.NORMAL)
        try:
            if widget.tag_ranges("sel"):
                widget.delete("sel.first", "sel.last")
        except tk.TclError:
            pass
        widget.insert(tk.INSERT, clip.replace("\r\n", "\n").replace("\r", "\n"))
        widget.see(tk.INSERT)
        return "break"

    def _on_mapping_sql_changed(self, event=None):
        if not self.mapping_sql_text.edit_modified():
            return
        self.mapping_sql_text.edit_modified(False)
        if self.mapping_form_loading:
            return
        self.mapping_full_refresh = None
        self._clear_mapping_comparison()
        if self.mapping_pk_dirty:
            messagebox.showwarning(
                "PK ยังไม่ได้บันทึก",
                "SQL เปลี่ยนแล้ว จึงยกเลิกการเลือก PK ที่ยังไม่ได้บันทึก "
                "กรุณาดึงคอลัมน์และกำหนด PK อีกครั้ง",
                parent=self.root,
            )
            self.mapping_pk_dirty = False
        self._cancel_mapping_column_load()
        self.mapping_test_request_id += 1
        self.btn_test_mapping_sql.configure(state=tk.NORMAL)
        self.mapping_form_dirty = True
        self._apply_mapping_edit_lock(True)
        self.mapping_form_status_var.set("มีการแก้ไขที่ยังไม่ได้บันทึก")
        self.mapping_sql_context_var.set("กำลังแก้ไข SQL — กดบันทึก Mapping เพื่อบันทึก")
        self.mapping_column_defs = []
        self._render_mapping_columns([])
        self.mapping_column_status_var.set(
            "SQL เปลี่ยนแล้ว กรุณาดึงโครงสร้างคอลัมน์ใหม่"
        )
        self._invalidate_generated_mapping_scripts(
            "SQL เปลี่ยน กรุณาสร้างสคริปต์ใหม่"
        )
        self._refresh_mapping_pk_status()

    def _invalidate_generated_mapping_scripts(self, status):
        if self.generated_mapping_scripts is None:
            return
        self.generated_mapping_scripts = None
        self._set_mapping_output_scripts({})
        self.mapping_ddl_status_var.set(status)

    def _render_mapping_standard_reference(self, task_code):
        tree = self.mapping_standard_tree
        for item in tree.get_children():
            tree.delete(item)
        code = str(task_code or "").strip().upper()
        definition = F43_BY_CODE.get(code)
        if definition is None:
            message = (
                f"{code}: ยังไม่มีรายละเอียด schema มาตรฐานในระบบ"
                if code in F43_ADDITIONAL_MAPPING_CODES
                else "ไม่มีข้อมูลอ้างอิงมาตรฐานสำหรับรหัสนี้"
                if code else "เลือก Mapping เพื่อดูคอลัมน์อ้างอิง"
            )
            self.mapping_standard_status_var.set(message)
            return
        for column in definition["columns"]:
            tree.insert("", tk.END, values=(
                column["source_name"], column["standard_type"],
                "Y" if column["primary_key"] else "",
                column["caption"],
            ))
        self.mapping_standard_status_var.set(
            f"{code}: อ้างอิง workbook v{STANDARD_VERSION} "
            f"({len(definition['columns'])} ฟิลด์) — ไม่ใช่ผล SQL หรือ schema ฐานจริง; "
            "บางฟิลด์ยังต้องตรวจสอบ"
        )

    def _render_mapping_columns(self, columns):
        container = self.mapping_column_rows_container
        for child in container.winfo_children():
            child.destroy()
        container.grid_columnconfigure(0, weight=1)
        container.grid_columnconfigure(1, weight=0)
        container.grid_columnconfigure(2, weight=0)
        self.mapping_column_widgets = []

        for column, title in enumerate(("ชื่อคอลัมน์จาก SQL", "Data Type (แนะนำ)", "PK (ตรวจเอง)")):
            ttk.Label(
                container,
                text=title,
                font=FONTS["BUTTON"],
                style="Secondary.TLabel",
                anchor="w",
            ).grid(
                row=0, column=column, sticky=tk.EW,
                padx=Spacing.XS, pady=Spacing.XS
            )

        if not columns:
            ttk.Label(
                container,
                text="ยังไม่มีผล SQL — ตรวจ SQL และกดรีเฟรชคอลัมน์",
                font=FONTS["CAPTION"],
                style="Caption.TLabel",
            ).grid(row=1, column=0, columnspan=3, sticky=tk.W, padx=Spacing.XS)
            return

        task_code = self.sql_mapping_entries["task_code"].get().strip().upper()
        for index, column in enumerate(columns, start=1):
            name = str(column.get("name", "")).strip()
            ttk.Label(
                container,
                text=name,
                font=FONTS["BODY"],
                anchor="w",
            ).grid(
                row=index, column=0, sticky=tk.EW,
                padx=Spacing.XS, pady=Spacing.XXS
            )
            data_type = ttk.Combobox(
                container,
                values=list(SUPPORTED_COLUMN_TYPES),
                state="readonly",
                font=FONTS["BODY"],
            )
            data_type.bind(
                "<<ComboboxSelected>>",
                lambda event: self._on_mapping_column_changed(event.widget.get()),
            )
            data_type.set(
                column.get("type")
                or suggested_column_type(
                    column.get("mysql_type"), column.get("column_size")
                )
            )
            data_type.grid(
                row=index, column=1, sticky=tk.EW,
                padx=Spacing.XS, pady=Spacing.XXS
            )
            default_pk = (
                name.casefold() in {"hospcode", "pcucodeperson", "pid"}
                if task_code == "PERSON"
                else name.casefold() == "id"
            )
            primary_key_var = tk.BooleanVar(
                value=bool(column.get("primary_key", default_pk))
            )
            primary_key = ttk.Checkbutton(
                container,
                text="PK",
                variable=primary_key_var,
                command=self._on_mapping_pk_changed,
            )
            if self.mapping_pk_loading:
                primary_key.configure(state=tk.DISABLED)
            primary_key.grid(
                row=index, column=2, sticky=tk.W,
                padx=Spacing.SM, pady=Spacing.XXS
            )
            self.mapping_column_widgets.append({
                "name": name,
                "type": data_type,
                "primary_key": primary_key,
                "primary_key_var": primary_key_var,
            })

    def _collect_mapping_columns(self):
        return [
            {
                "name": column["name"],
                "type": column["type"].get(),
                "primary_key": bool(column["primary_key_var"].get()),
            }
            for column in self.mapping_column_widgets
        ]

    def _on_mapping_column_changed(self, value=None):
        if value is not None and value not in SUPPORTED_COLUMN_TYPES:
            return
        self.mapping_full_refresh = None
        self._invalidate_generated_mapping_scripts(
            "โครงสร้างคอลัมน์เปลี่ยน กรุณาสร้างสคริปต์ใหม่"
        )

    def _on_mapping_pk_changed(self):
        query = self.mapping_sql_text.get("1.0", "end-1c").strip()
        saved = self.mapping_pk_saved
        selected = [
            column["name"].casefold()
            for column in self.mapping_column_widgets
            if column["primary_key_var"].get()
        ]
        self.mapping_pk_dirty = (
            saved is None or saved["sql_sha256"] != mapping_sql_fingerprint(query)
            or selected != [name.casefold() for name in saved["columns"]]
        )
        self._on_mapping_column_changed()
        self._refresh_mapping_pk_status()

    def _refresh_mapping_pk_status(self):
        if self.mapping_form_id is None:
            text = "บันทึก Mapping ก่อนกำหนด PK"
        elif self.mapping_pk_loading:
            text = "กำลังโหลด PK ล่าสุดจากฐานอำเภอ..."
        elif self.mapping_pk_error:
            text = f"โหลด PK ไม่สำเร็จ: {self.mapping_pk_error}"
        elif self.mapping_pk_saved is None:
            text = "ยังไม่มี PK ที่บันทึกไว้ในฐานอำเภอ"
            if self.mapping_pk_dirty:
                text += " — มีการเปลี่ยนแปลงที่ยังไม่บันทึก"
        else:
            saved = self.mapping_pk_saved["columns"]
            text = "PK ล่าสุดที่บันทึก: " + (", ".join(saved) if saved else "(ไม่มี)")
            query = self.mapping_sql_text.get("1.0", "end-1c").strip()
            if self.mapping_pk_saved["sql_sha256"] != mapping_sql_fingerprint(query):
                text += " — SQL เปลี่ยนแล้ว จึงยังไม่ใช้ PK ชุดนี้"
            elif self.mapping_column_widgets:
                available = {column["name"].casefold() for column in self.mapping_column_widgets}
                missing = [name for name in saved if name.casefold() not in available]
                if missing:
                    text += " — ไม่พบคอลัมน์: " + ", ".join(missing)
                selected = {
                    column["name"].casefold()
                    for column in self.mapping_column_widgets
                    if column["primary_key_var"].get()
                }
                if selected != {name.casefold() for name in saved}:
                    text += " — มีการเปลี่ยนแปลงที่ยังไม่บันทึก"
            if self.mapping_pk_dirty and "ยังไม่บันทึก" not in text:
                text += " — มีการเปลี่ยนแปลงที่ยังไม่บันทึก"
        self.mapping_pk_status_var.set(text)
        busy = self.mapping_pk_loading or self.mapping_pk_saving or self.mapping_save_in_progress
        self.btn_save_mapping_pk.configure(
            state=tk.NORMAL
            if self.mapping_form_id is not None and self.mapping_column_widgets
            and not busy and not self.mapping_pk_error else tk.DISABLED
        )
        self.btn_reload_mapping_pk.configure(
            state=tk.NORMAL if self.mapping_form_id is not None and not busy else tk.DISABLED
        )

    def _apply_saved_mapping_primary_keys(self):
        saved = self.mapping_pk_saved
        query = self.mapping_sql_text.get("1.0", "end-1c").strip()
        if saved is not None and saved["sql_sha256"] == mapping_sql_fingerprint(query):
            names = {name.casefold() for name in saved["columns"]}
            for column in self.mapping_column_widgets:
                column["primary_key_var"].set(column["name"].casefold() in names)
            self._invalidate_generated_mapping_scripts(
                "โหลด PK ล่าสุดแล้ว กรุณาสร้างสคริปต์ใหม่"
            )
        elif not self.mapping_pk_loading:
            suggested = {
                column["name"].casefold(): bool(column["primary_key"])
                for column in self.mapping_column_defs
            }
            for column in self.mapping_column_widgets:
                column["primary_key_var"].set(suggested.get(column["name"].casefold(), False))
        for column in self.mapping_column_widgets:
            column["primary_key"].configure(
                state=tk.DISABLED if self.mapping_pk_loading or self.mapping_save_in_progress
                else tk.NORMAL
            )
        self._refresh_mapping_pk_status()

    def _reload_mapping_primary_keys(self):
        if self.mapping_form_id is None or self.mapping_pk_loading or self.mapping_pk_saving:
            return
        if self.mapping_pk_dirty and not messagebox.askyesno(
            "โหลด PK ล่าสุด",
            "มีการเลือก PK ที่ยังไม่ได้บันทึก ต้องการละทิ้งและโหลดจากฐานอำเภอหรือไม่?",
            parent=self.root,
        ):
            return
        self.mapping_pk_request_id += 1
        self.mapping_pk_loading = True
        self.mapping_pk_error = None
        for column in self.mapping_column_widgets:
            column["primary_key"].configure(state=tk.DISABLED)
        self._refresh_mapping_pk_status()
        self._load_mapping_primary_keys(self.mapping_form_id, self.mapping_pk_request_id)

    def _load_mapping_primary_keys(self, mapping_id, request_id):
        self._refresh_mapping_pk_status()
        try:
            district = get_district_db_config(self.config)
        except (TypeError, ValueError) as error:
            self._finish_mapping_primary_keys_load(mapping_id, request_id, None, error)
            return

        def worker():
            try:
                saved = get_mapping_primary_keys(district, mapping_id)
                error = None
            except Exception as caught_error:
                saved, error = None, caught_error
                log_error(f"โหลด PK ของ Mapping {mapping_id} ไม่สำเร็จ: {error}")
            try:
                self.root.after(
                    0, self._finish_mapping_primary_keys_load,
                    mapping_id, request_id, saved, error,
                )
            except (tk.TclError, RuntimeError) as error:
                log_error(f"แจ้งผลโหลด PK ของ Mapping {mapping_id} ไม่สำเร็จ: {error}")

        try:
            threading.Thread(target=worker, daemon=True).start()
        except RuntimeError as error:
            log_error(f"เริ่มโหลด PK ของ Mapping {mapping_id} ไม่สำเร็จ: {error}")
            self._finish_mapping_primary_keys_load(mapping_id, request_id, None, error)

    def _finish_mapping_primary_keys_load(self, mapping_id, request_id, saved, error):
        if request_id != self.mapping_pk_request_id or mapping_id != self.mapping_form_id:
            return
        self.mapping_pk_loading = False
        self.mapping_pk_saved = saved
        self.mapping_pk_dirty = False
        self.mapping_pk_error = (
            f"{error} — ตรวจสอบตาราง sql_mapping_primary_keys ในฐานอำเภอ"
            if error else None
        )
        self._apply_saved_mapping_primary_keys()
        self._advance_full_mapping_refresh()

    def _save_mapping_primary_keys(self):
        if (
            self.mapping_form_id is None or self.mapping_pk_loading
            or self.mapping_pk_saving or self.mapping_pk_error
            or self.mapping_save_in_progress or not self.mapping_column_widgets
        ):
            return
        mapping_id = self.mapping_form_id
        query = self.mapping_sql_text.get("1.0", "end-1c").strip()
        columns = [
            column["name"] for column in self.mapping_column_widgets
            if column["primary_key_var"].get()
        ]
        try:
            district = get_district_db_config(self.config)
        except (TypeError, ValueError) as error:
            messagebox.showerror("บันทึก PK ไม่สำเร็จ", str(error), parent=self.root)
            return
        self.mapping_pk_saving = True
        self._refresh_mapping_pk_status()

        def worker():
            try:
                saved = save_mapping_primary_keys(district, mapping_id, query, columns)
                error = None
            except Exception as caught_error:
                saved, error = None, caught_error
                log_error(f"บันทึก PK ของ Mapping {mapping_id} ไม่สำเร็จ: {error}")
            try:
                self.root.after(0, self._finish_mapping_primary_keys_save, mapping_id, saved, error)
            except (tk.TclError, RuntimeError) as callback_error:
                log_error(f"แจ้งผลบันทึก PK ของ Mapping {mapping_id} ไม่สำเร็จ: {callback_error}")

        try:
            threading.Thread(target=worker, daemon=True).start()
        except RuntimeError as error:
            log_error(f"เริ่มบันทึก PK ของ Mapping {mapping_id} ไม่สำเร็จ: {error}")
            self._finish_mapping_primary_keys_save(mapping_id, None, error)

    def _finish_mapping_primary_keys_save(self, mapping_id, saved, error):
        self.mapping_pk_saving = False
        if error:
            messagebox.showerror("บันทึก PK ไม่สำเร็จ", str(error), parent=self.root)
        elif mapping_id == self.mapping_form_id:
            self.mapping_pk_saved = saved
            current = [
                column["name"] for column in self.mapping_column_widgets
                if column["primary_key_var"].get()
            ]
            self.mapping_pk_dirty = current != saved["columns"]
            self.toast_manager.show("บันทึก PK ในฐานอำเภอแล้ว", "success")
        else:
            self.toast_manager.show(f"บันทึก PK ของ Mapping {mapping_id} แล้ว", "success")
        self._refresh_mapping_pk_status()

    def _set_mapping_output_scripts(self, scripts):
        for key, output in self.mapping_output_texts.items():
            output.configure(state=tk.NORMAL)
            output.delete("1.0", tk.END)
            if key in scripts:
                output.insert("1.0", scripts[key])
            output.configure(state=tk.DISABLED)

    def _generate_mapping_ddl(self, automatic=False):
        if not automatic:
            self.mapping_full_refresh = None
        mapping = {
            "task_code": self.sql_mapping_entries["task_code"].get().strip(),
            "district_table": self.sql_mapping_entries[
                "local_source_table"
            ].get().strip(),
            "host_staging_table": self.sql_mapping_entries[
                "host_staging_table"
            ].get().strip(),
            "host_procedure_name": self.sql_mapping_entries[
                "host_procedure_name"
            ].get().strip(),
        }
        try:
            generated = generate_mapping_scripts(
                mapping, self._collect_mapping_columns()
            )
        except (TypeError, ValueError) as error:
            self.mapping_ddl_status_var.set(f"สร้างสคริปต์ไม่สำเร็จ: {error}")
            if not automatic:
                messagebox.showerror(
                    "สร้าง SQL ไม่สำเร็จ", str(error), parent=self.root
                )
            return
        self.generated_mapping_scripts = generated
        self._set_mapping_output_scripts(generated["scripts"])
        self.mapping_output_tabs.set("สคริปต์ฝั่งอำเภอ (District Table)")
        self.mapping_ddl_status_var.set(
            ("สร้างอัตโนมัติ — ตรวจสอบ Data Type และ PK ก่อนรัน | "
             if automatic else "สร้างสคริปต์แล้ว — ")
            + f"District: {generated['district_table']} | "
            f"Host: {generated['host_staging_table']} / "
            f"{generated['host_real_table']}"
        )

    def _copy_sql_mapping_query(self):
        query = self.mapping_sql_text.get("1.0", "end-1c")
        if not query.strip():
            self.mapping_form_status_var.set("ไม่มี SQL ให้คัดลอก")
            return
        try:
            self.root.clipboard_clear()
            self.root.clipboard_append(query)
        except (tk.TclError, RuntimeError) as error:
            self.mapping_form_status_var.set(f"คัดลอก SQL ไม่สำเร็จ: {error}")
            log_error(f"คัดลอก SQL Mapping ไม่สำเร็จ: {error}")
            return
        self.mapping_form_status_var.set("คัดลอก SQL JHCIS แล้ว")

    def _clear_mapping_comparison(self):
        self.mapping_comparison_request_id += 1
        tree = self.mapping_comparison_tree
        tree.delete(*tree.get_children())
        self.mapping_comparison_status_var.set(
            "ข้อมูลเปลี่ยนแล้ว กดโหลดและเปรียบเทียบคอลัมน์อีกครั้ง"
        )

    def _advance_full_mapping_refresh(self):
        state = self.mapping_full_refresh
        if not state:
            return
        if (
            state["id"] != self.mapping_form_id or self.mapping_form_dirty
            or self.mapping_pk_dirty
            or state["query"] != self.mapping_sql_text.get("1.0", "end-1c").strip()
        ):
            self.mapping_full_refresh = None
            return
        if state["waiting_metadata"]:
            return
        if state["compare"] and not self.mapping_comparison_busy:
            state["compare"] = False
            self._compare_mapping_columns()
        if state["scripts"] and not self.mapping_pk_loading:
            state["scripts"] = False
            saved = self.mapping_pk_saved
            query = self.mapping_sql_text.get("1.0", "end-1c").strip()
            available = {column["name"].casefold() for column in self.mapping_column_widgets}
            if not self.mapping_column_widgets:
                self.mapping_ddl_status_var.set("ไม่มี metadata SQL จึงยังสร้างสคริปต์ไม่ได้")
            elif self.mapping_pk_error:
                self.mapping_ddl_status_var.set("โหลด PK ไม่สำเร็จ จึงยังสร้างสคริปต์ไม่ได้")
            elif saved is not None and (
                saved["sql_sha256"] != mapping_sql_fingerprint(query)
                or any(name.casefold() not in available for name in saved["columns"])
            ):
                self.mapping_ddl_status_var.set("PK ที่บันทึกไม่ตรงกับ SQL ปัจจุบัน กรุณาตรวจสอบก่อนสร้างสคริปต์")
            else:
                self._generate_mapping_ddl(automatic=True)
        if not state["compare"] and not state["scripts"]:
            self.mapping_full_refresh = None

    def _compare_mapping_columns(self):
        if self.mapping_comparison_busy:
            return
        mapping = {
            "district_table": self.sql_mapping_entries["local_source_table"].get().strip(),
            "host_staging_table": self.sql_mapping_entries["host_staging_table"].get().strip(),
        }
        source = (
            [{"name": column["name"]} for column in self.mapping_column_defs]
            if self.mapping_column_defs and not self.mapping_column_loading else None
        )
        query = self.mapping_sql_text.get("1.0", "end-1c").strip()
        config = copy.deepcopy(self.config)
        mapping_id = self.mapping_form_id
        self._clear_mapping_comparison()
        request_id = self.mapping_comparison_request_id
        self.mapping_comparison_busy = True
        self.btn_compare_mapping_columns.configure(state=tk.DISABLED)
        self.mapping_comparison_status_var.set("กำลังอ่านโครงสร้างตารางแบบอ่านอย่างเดียว...")

        def worker():
            try:
                results = inspect_mapping_column_comparison(mapping, source, config)
                error = None
            except Exception as caught_error:
                results, error = None, caught_error
            try:
                self.root.after(
                    0, self._finish_mapping_column_comparison,
                    request_id, mapping_id, mapping, query, source, config, results, error,
                )
            except (tk.TclError, RuntimeError) as callback_error:
                log_error(f"แสดงผลเปรียบเทียบคอลัมน์ไม่สำเร็จ: {callback_error}")

        try:
            threading.Thread(target=worker, daemon=True).start()
        except RuntimeError as error:
            self.mapping_comparison_busy = False
            self.btn_compare_mapping_columns.configure(state=tk.NORMAL)
            self.mapping_comparison_status_var.set(f"เริ่มเปรียบเทียบไม่สำเร็จ: {error}")
            log_error(f"เริ่มเปรียบเทียบคอลัมน์ Mapping ไม่สำเร็จ: {error}")

    def _finish_mapping_column_comparison(
        self, request_id, mapping_id, mapping, query, source, config, results, error
    ):
        self.mapping_comparison_busy = False
        self.btn_compare_mapping_columns.configure(state=tk.NORMAL)
        current_source = (
            [{"name": column["name"]} for column in self.mapping_column_defs]
            if self.mapping_column_defs and not self.mapping_column_loading else None
        )
        if (
            request_id != self.mapping_comparison_request_id
            or mapping_id != self.mapping_form_id
            or mapping["district_table"] != self.sql_mapping_entries["local_source_table"].get().strip()
            or mapping["host_staging_table"] != self.sql_mapping_entries["host_staging_table"].get().strip()
            or query != self.mapping_sql_text.get("1.0", "end-1c").strip()
            or source != current_source
            or config != self.config
        ):
            self._clear_mapping_comparison()
            self._advance_full_mapping_refresh()
            return
        if error is not None:
            self.mapping_comparison_status_var.set(f"เปรียบเทียบไม่สำเร็จ: {error}")
            log_error(f"เปรียบเทียบคอลัมน์ Mapping ไม่สำเร็จ: {error}")
            self._advance_full_mapping_refresh()
            return
        targets = results["targets"]
        known = [results["source_available"]] + [item["error"] is None for item in targets]
        for row in results["rows"]:
            cells = [
                value if value is not None else ("—" if available else "ไม่ทราบ")
                for value, available in zip(row["values"], known)
            ]
            self.mapping_comparison_tree.insert("", tk.END, values=(*cells, row["status"]))
        details = [
            "เทียบชื่อแบบไม่แยกตัวพิมพ์เล็ก/ใหญ่; — = ไม่มี, ไม่ทราบ = อ่านไม่ได้"
        ]
        if not results["source_available"]:
            details.append("Mapping: ยังไม่มี metadata จาก SQL/JHCIS กรุณารีเฟรชคอลัมน์")
        for item in targets:
            if item["error"] is not None:
                details.append(f"{item['label']} ({item['table']}): {item['error']}")
                log_error(f"เปรียบเทียบคอลัมน์ {item['label']} ไม่สำเร็จ: {item['error']}")
            else:
                details.append(f"{item['label']}: {item['table']} ({len(item['columns'])} คอลัมน์)")
        details.append(
            f"แสดง {len(results['rows'])} รายการ; เทียบชื่อเท่านั้น "
            "ไม่ตรวจชนิดข้อมูลหรือ Host real และไม่ยืนยันว่าซิงค์ได้ครบ"
        )
        self.mapping_comparison_status_var.set("\n".join(details))
        self._advance_full_mapping_refresh()

    def _inspect_mapping_schema(self):
        if not self.mapping_column_defs or self.mapping_column_loading:
            messagebox.showwarning(
                "ยังไม่ได้ตรวจ SQL",
                "กรุณาดึงโครงสร้างคอลัมน์จาก SQL ปัจจุบันก่อน",
                parent=self.root,
            )
            return
        mapping = {
            "district_table": self.sql_mapping_entries["local_source_table"].get().strip(),
            "host_staging_table": self.sql_mapping_entries["host_staging_table"].get().strip(),
        }
        query = self.mapping_sql_text.get("1.0", "end-1c").strip()
        source_columns = [{"name": column["name"]} for column in self.mapping_column_defs]
        config = copy.deepcopy(self.config)
        self.btn_inspect_mapping_schema.configure(state=tk.DISABLED)
        self.mapping_column_status_var.set("กำลังตรวจคอลัมน์แบบอ่านอย่างเดียว...")

        def worker():
            try:
                results = inspect_mapping_columns(mapping, source_columns, config=config)
                error = None
            except Exception as caught_error:
                results, error = None, caught_error
            try:
                self.root.after(
                    0, self._finish_mapping_schema_inspection,
                    mapping, query, source_columns, results, error
                )
            except (tk.TclError, RuntimeError) as callback_error:
                log_error(f"แสดงผลตรวจคอลัมน์ไม่สำเร็จ: {callback_error}")

        try:
            threading.Thread(target=worker, daemon=True).start()
        except RuntimeError as error:
            self.btn_inspect_mapping_schema.configure(state=tk.NORMAL)
            self.mapping_column_status_var.set(f"เริ่มตรวจคอลัมน์ไม่สำเร็จ: {error}")
            log_error(f"เริ่มตรวจคอลัมน์ Mapping ไม่สำเร็จ: {error}")

    def _inspect_mapping_sources(self):
        query = self.mapping_sql_text.get("1.0", "end-1c").strip()
        try:
            validate_read_only_select(query)
        except ValueError as error:
            messagebox.showwarning("SQL ไม่ถูกต้อง", str(error), parent=self.root)
            return
        hospitals = copy.deepcopy(self.config.get("hospitals", []))
        if not hospitals:
            messagebox.showwarning(
                "ไม่มีสถานบริการ", "กรุณาตั้งค่าสถานบริการก่อน", parent=self.root
            )
            return
        jhcis_default = copy.deepcopy(self.config.get("jhcis_default", {}))
        self.btn_inspect_mapping_sources.configure(state=tk.DISABLED)
        self.mapping_column_status_var.set(
            f"กำลังตรวจ SQL กับ {len(hospitals)} สถานบริการ..."
        )

        def worker():
            try:
                results = inspect_jhcis_mapping_sources(hospitals, jhcis_default, query)
                error = None
            except Exception as caught_error:
                results, error = None, caught_error
            try:
                self.root.after(
                    0, self._finish_mapping_source_inspection,
                    query, hospitals, jhcis_default, results, error,
                )
            except (tk.TclError, RuntimeError) as callback_error:
                log_error(f"แสดงผลตรวจ SQL สถานบริการไม่สำเร็จ: {callback_error}")

        try:
            threading.Thread(target=worker, daemon=True).start()
        except RuntimeError as error:
            self.btn_inspect_mapping_sources.configure(state=tk.NORMAL)
            self.mapping_column_status_var.set(f"เริ่มตรวจ SQL ไม่สำเร็จ: {error}")
            log_error(f"เริ่มตรวจ SQL สถานบริการไม่สำเร็จ: {error}")

    def _finish_mapping_source_inspection(
        self, query, hospitals, jhcis_default, results, error
    ):
        self.btn_inspect_mapping_sources.configure(state=tk.NORMAL)
        if (
            query != self.mapping_sql_text.get("1.0", "end-1c").strip()
            or hospitals != self.config.get("hospitals", [])
            or jhcis_default != self.config.get("jhcis_default", {})
        ):
            self.mapping_column_status_var.set(
                "SQL หรือสถานบริการเปลี่ยนระหว่างตรวจ กรุณาตรวจอีกครั้ง"
            )
            return
        if error is not None:
            self.mapping_column_status_var.set(f"ตรวจ SQL ไม่สำเร็จ: {error}")
            log_error(f"ตรวจ SQL สถานบริการไม่สำเร็จ: {error}")
            messagebox.showerror("ตรวจ SQL ไม่สำเร็จ", str(error), parent=self.root)
            return

        details = []
        baseline = None
        passed = 0
        for result in results:
            hospital = result["hospital"]
            label = str(hospital.get("name") or hospital.get("code") or "ไม่ระบุชื่อ")
            if result["error"] is not None:
                details.append(f"{label}: ตรวจไม่สำเร็จ — {result['error']}")
                continue
            columns = result["columns"]
            signature = [
                (str(column["name"]).casefold(), column["mysql_type"], column["column_size"])
                for column in columns
            ]
            if baseline is None:
                baseline = signature
                status = "อ่าน metadata สำเร็จ (แหล่งอ้างอิง)"
            elif signature == baseline:
                status = "metadata ตรงกับแหล่งอ้างอิง"
            else:
                expected = {name: (kind, size) for name, kind, size in baseline}
                actual = {name: (kind, size) for name, kind, size in signature}
                missing = sorted(expected.keys() - actual.keys())
                extra = sorted(actual.keys() - expected.keys())
                changed = sorted(
                    name for name in expected.keys() & actual.keys()
                    if expected[name] != actual[name]
                )
                differences = []
                if missing:
                    differences.append("ขาด " + ", ".join(missing))
                if extra:
                    differences.append("เพิ่ม " + ", ".join(extra))
                if changed:
                    differences.append("ชนิด/ขนาดต่าง " + ", ".join(changed))
                if not differences:
                    differences.append("ลำดับคอลัมน์ต่าง")
                status = "metadata ต่าง — " + "; ".join(differences)
            passed += 1
            details.append(f"{label}: {status} ({len(columns)} คอลัมน์)")
        self.mapping_column_status_var.set(
            f"ตรวจ metadata สำเร็จ {passed}/{len(results)} สถานบริการ"
        )
        messagebox.showinfo(
            "ผลตรวจ SQL หลายสถานบริการ",
            "\n".join(details)
            + "\n\nตรวจเฉพาะ metadata ไม่ได้ตรวจความถูกต้องของค่า "
              "หรือยืนยันว่าใช้ซิงค์ได้ครบทุกฟิลด์",
            parent=self.root,
        )

    def _finish_mapping_schema_inspection(
        self, mapping, query, source_columns, results, error
    ):
        self.btn_inspect_mapping_schema.configure(state=tk.NORMAL)
        if (
            mapping["district_table"]
            != self.sql_mapping_entries["local_source_table"].get().strip()
            or mapping["host_staging_table"]
            != self.sql_mapping_entries["host_staging_table"].get().strip()
            or query != self.mapping_sql_text.get("1.0", "end-1c").strip()
            or source_columns != [
                {"name": column["name"]} for column in self.mapping_column_defs
            ]
        ):
            self.mapping_column_status_var.set(
                "Mapping เปลี่ยนระหว่างตรวจ กรุณาตรวจคอลัมน์อีกครั้ง"
            )
            return
        if error is not None:
            self.mapping_column_status_var.set(f"ตรวจคอลัมน์ไม่สำเร็จ: {error}")
            log_error(f"ตรวจคอลัมน์ Mapping ไม่สำเร็จ: {error}")
            messagebox.showerror("ตรวจคอลัมน์ไม่สำเร็จ", str(error), parent=self.root)
            return
        details = []
        for item in results:
            details.append(
                f"{item['target']} / {item['table']}\n"
                f"ขาดจากตาราง: {', '.join(item['missing']) or '-'}\n"
                f"มีในตารางแต่ไม่อยู่ใน SQL: {', '.join(item['not_in_sql']) or '-'}"
            )
        self.mapping_column_status_var.set("ตรวจคอลัมน์แล้ว (ไม่ได้แก้ฐานข้อมูล)")
        messagebox.showinfo(
            "ผลตรวจคอลัมน์ Mapping",
            "\n\n".join(details)
            + "\n\nเทียบตามชื่อคอลัมน์จริง ไม่ได้ตัดสิน alias หรือชนิดข้อมูล "
              "คอลัมน์ที่ไม่อยู่ใน SQL อาจใช้กับ ZIP หรือระบบอื่น "
              "ไม่ควรลบโดยไม่ตรวจสอบ",
            parent=self.root,
        )

    def _start_automatic_mapping_columns(self, mapping_id, request_id, query):
        if (
            self.mapping_form_id == mapping_id
            and self.mapping_column_request_id == request_id
            and self.mapping_form_dirty
        ):
            self.mapping_column_status_var.set(
                "Mapping มีการแก้ไข — กดรีเฟรชคอลัมน์เพื่อตรวจ SQL ปัจจุบัน"
            )
            return
        if (
            self.mapping_save_in_progress
            or self.mapping_form_id != mapping_id
            or self.mapping_column_request_id != request_id
            or self.mapping_sql_text.get("1.0", "end-1c").strip() != query
        ):
            return
        if self.mapping_column_worker_active:
            self.mapping_column_pending = (mapping_id, request_id, query)
            self.mapping_column_status_var.set("รอการตรวจ SQL ก่อนหน้าเสร็จ...")
            return
        self._extract_mapping_columns()
        if (
            self.mapping_full_refresh
            and self.mapping_full_refresh["id"] == mapping_id
            and not self.mapping_column_loading
        ):
            self.mapping_full_refresh["waiting_metadata"] = False
            self._advance_full_mapping_refresh()

    def _extract_mapping_columns(self):
        if self.mapping_column_worker_active:
            self.mapping_column_status_var.set(
                "กำลังตรวจ SQL ก่อนหน้า กรุณารอแล้วกดรีเฟรชอีกครั้ง"
            )
            return
        if self.mapping_pk_dirty and not messagebox.askyesno(
            "รีเฟรชคอลัมน์",
            "มีการเลือก PK ที่ยังไม่ได้บันทึก ต้องการละทิ้งและดึงคอลัมน์ใหม่หรือไม่?",
            parent=self.root,
        ):
            return
        query = self.mapping_sql_text.get("1.0", "end-1c").strip()
        try:
            validate_read_only_select(query)
        except ValueError as error:
            self.mapping_column_status_var.set(f"SQL ไม่ถูกต้อง: {error}")
            return
        hospital = (
            getattr(self, "mapping_hospital", None)
            or self._get_mapping_hospital()
        )
        if hospital is None:
            self.mapping_column_status_var.set("ไม่พบสถานบริการสำหรับเชื่อมต่อ JHCIS")
            return
        if self.mapping_column_loading:
            return

        self._clear_mapping_comparison()
        self.mapping_pk_dirty = False
        self.mapping_column_tabs.set("ผล SQL จาก JHCIS")
        self.mapping_column_defs = []
        self._render_mapping_columns([])
        self._refresh_mapping_pk_status()
        self._invalidate_generated_mapping_scripts(
            "กำลังดึงโครงสร้างใหม่ กรุณาสร้างสคริปต์อีกครั้ง"
        )
        self.mapping_column_request_id += 1
        request_id = self.mapping_column_request_id
        self.mapping_test_request_id += 1
        hospital = dict(hospital)
        jhcis_default = dict(self.config.get("jhcis_default", {}))
        self.mapping_column_loading = True
        self.mapping_column_worker_active = True
        self.btn_extract_mapping_columns.configure(state=tk.DISABLED)
        self.btn_test_mapping_sql.configure(state=tk.DISABLED)
        self.mapping_column_status_var.set(
            "กำลังอ่าน metadata จาก JHCIS: "
            f"{hospital.get('name') or hospital.get('code') or 'ไม่ระบุชื่อ'}"
        )

        def _inspect():
            try:
                columns = inspect_jhcis_select_columns(
                    hospital, jhcis_default, query
                )
                error = None
            except Exception as caught_error:
                columns = None
                error = caught_error
            try:
                self.root.after(
                    0, self._finish_mapping_column_extraction,
                    request_id, query, columns, error, hospital
                )
            except (tk.TclError, RuntimeError):
                pass

        try:
            threading.Thread(target=_inspect, daemon=True).start()
        except RuntimeError as error:
            self.mapping_column_loading = False
            self.mapping_column_worker_active = False
            self.btn_extract_mapping_columns.configure(state=tk.NORMAL)
            self.btn_test_mapping_sql.configure(state=tk.NORMAL)
            self._apply_mapping_edit_lock()
            self.mapping_column_status_var.set(
                f"เริ่มอ่าน Metadata ไม่สำเร็จ: {error}"
            )
            log_error(f"เริ่มอ่าน Metadata SQL Mapping ไม่สำเร็จ: {error}")

    def _finish_mapping_column_extraction(
        self, request_id, query, columns, error, hospital
    ):
        self.mapping_column_worker_active = False
        pending = self.mapping_column_pending
        self.mapping_column_pending = None
        if pending is not None:
            self.root.after_idle(self._start_automatic_mapping_columns, *pending)
        if request_id != self.mapping_column_request_id:
            return
        self.mapping_column_loading = False
        self._clear_mapping_comparison()
        self.btn_extract_mapping_columns.configure(state=tk.NORMAL)
        self.btn_test_mapping_sql.configure(state=tk.NORMAL)
        self._apply_mapping_edit_lock()
        if query != self.mapping_sql_text.get("1.0", "end-1c").strip():
            self.mapping_column_status_var.set(
                "SQL เปลี่ยนระหว่างอ่าน Metadata กรุณาดึงโครงสร้างใหม่"
            )
            self.mapping_full_refresh = None
            return
        if error is not None:
            self.mapping_column_defs = []
            self._render_mapping_columns([])
            self.mapping_column_status_var.set(
                f"ดึงโครงสร้างไม่สำเร็จ: {error}"
            )
            log_error(
                f"ดึงโครงสร้าง SQL Mapping จาก JHCIS "
                f"({hospital.get('code', '')}) ไม่สำเร็จ: {error}"
            )
            if self.mapping_full_refresh:
                self.mapping_full_refresh["waiting_metadata"] = False
                self._advance_full_mapping_refresh()
            return

        task_code = self.sql_mapping_entries["task_code"].get().strip().upper()
        self.mapping_column_defs = []
        for column in columns or []:
            name = column["name"]
            primary_key = (
                name.casefold() in {"hospcode", "pcucodeperson", "pid"}
                if task_code == "PERSON"
                else name.casefold() == "id"
            )
            self.mapping_column_defs.append({
                "name": name,
                "mysql_type": column.get("mysql_type"),
                "column_size": column.get("column_size"),
                "type": suggested_column_type(
                    column.get("mysql_type"), column.get("column_size")
                ),
                "primary_key": primary_key,
            })
        self._render_mapping_columns(self.mapping_column_defs)
        self._apply_saved_mapping_primary_keys()
        self.mapping_column_status_var.set(
            f"พบ {len(self.mapping_column_defs)} คอลัมน์จาก "
            f"{hospital.get('name') or hospital.get('code') or 'JHCIS'} "
            "— ชนิดข้อมูลและ PK เป็นข้อเสนอแนะ ต้องตรวจสอบเอง"
        )
        self._invalidate_generated_mapping_scripts(
            "ดึงโครงสร้างใหม่แล้ว กรุณาสร้างสคริปต์"
        )
        if self.mapping_full_refresh:
            self.mapping_full_refresh["waiting_metadata"] = False
            self._advance_full_mapping_refresh()

    def _test_sql_mapping_form(self):
        query = self.mapping_sql_text.get("1.0", "end-1c").strip()
        try:
            validate_read_only_select(query)
        except ValueError as error:
            self.mapping_form_status_var.set("Status: ERROR - SQL ไม่ถูกต้อง")
            log_error(f"ทดสอบ SQL Mapping ไม่ผ่านการตรวจสอบ: {error}")
            return
        hospital = (
            getattr(self, "mapping_hospital", None)
            or self._get_mapping_hospital()
        )
        if hospital is None:
            self.mapping_form_status_var.set(
                "Status: ERROR - ไม่มี รพ.สต. สำหรับทดสอบ"
            )
            return
        hospital = dict(hospital)
        jhcis_default = dict(self.config.get("jhcis_default", {}))
        self.mapping_test_request_id += 1
        request_id = self.mapping_test_request_id
        self.btn_test_mapping_sql.configure(state=tk.DISABLED)
        self.mapping_form_status_var.set("กำลังทดสอบ SQL แบบอ่านอย่างเดียว...")

        def _test():
            try:
                preview_person_sql(
                    hospital, jhcis_default, query, max_rows=1
                )
                error = None
            except Exception as caught_error:
                error = caught_error
            try:
                self.root.after(
                    0, self._finish_sql_mapping_test,
                    request_id, hospital, error
                )
            except (tk.TclError, RuntimeError):
                pass

        try:
            threading.Thread(target=_test, daemon=True).start()
        except RuntimeError as error:
            self.btn_test_mapping_sql.configure(state=tk.NORMAL)
            self.mapping_form_status_var.set(
                "Status: ERROR - เริ่มการทดสอบไม่สำเร็จ"
            )
            log_error(f"เริ่มทดสอบ SQL Mapping ไม่สำเร็จ: {error}")

    def _finish_sql_mapping_test(self, request_id, hospital, error):
        if request_id != self.mapping_test_request_id:
            return
        self.btn_test_mapping_sql.configure(state=tk.NORMAL)
        if error is not None:
            self.mapping_form_status_var.set(
                "Status: ERROR - SQL รันไม่ผ่านบน JHCIS"
            )
            log_error(
                f"ทดสอบ SQL Mapping บน JHCIS "
                f"({hospital.get('code', '')}) ไม่สำเร็จ: {error}"
            )
            return
        self.mapping_form_status_var.set(
            f"Status: OK - รันผ่านบน JHCIS "
            f"({hospital.get('name', hospital.get('code', ''))})"
        )

    def _copy_generated_ddl(self, key):
        generated = self.generated_mapping_scripts
        if generated is None:
            self.mapping_ddl_status_var.set("กรุณาสร้างสคริปต์ก่อนคัดลอก")
            return
        script = generated["scripts"][key]
        try:
            self.root.clipboard_clear()
            self.root.clipboard_append(script)
        except (tk.TclError, RuntimeError) as error:
            self.mapping_ddl_status_var.set(f"คัดลอกไม่สำเร็จ: {error}")
            log_error(f"คัดลอก DDL Mapping ไม่สำเร็จ: {error}")
            return
        self.mapping_ddl_status_var.set("คัดลอกสคริปต์ SQL แล้ว")

    def _save_generated_ddl(self, key):
        generated = self.generated_mapping_scripts
        if generated is None:
            self.mapping_ddl_status_var.set("กรุณาสร้างสคริปต์ก่อนบันทึก")
            return
        task_code = (
            self.sql_mapping_entries["task_code"].get().strip().upper()
            or "mapping"
        )
        output_path = filedialog.asksaveasfilename(
            parent=self.root,
            title="บันทึกสคริปต์ SQL",
            initialdir=get_app_dir(),
            initialfile=f"{task_code}_{key}.sql",
            defaultextension=".sql",
            filetypes=(("SQL files", "*.sql"), ("All files", "*.*")),
        )
        if not output_path:
            return
        try:
            with open(output_path, "w", encoding="utf-8") as output_file:
                output_file.write(generated["scripts"][key] + "\n")
        except OSError as error:
            self.mapping_ddl_status_var.set(f"บันทึกไฟล์ไม่สำเร็จ: {error}")
            log_error(f"บันทึก DDL Mapping ไปยังไฟล์ไม่สำเร็จ: {error}")
            messagebox.showerror(
                "บันทึกไฟล์ไม่สำเร็จ", str(error), parent=self.root
            )
            return
        self.mapping_ddl_status_var.set(f"บันทึกสคริปต์แล้ว: {output_path}")

    def _execute_generated_ddl(self, key):
        generated = self.generated_mapping_scripts
        if generated is None:
            self.mapping_ddl_status_var.set("กรุณาสร้างสคริปต์ก่อนดำเนินการ")
            return
        target = "district" if key == "district" else "host"
        target_name = "MySQL อำเภอ" if target == "district" else "Cloud DB"
        warning = (
            "\n\nข้อควรทราบ: Procedure นี้จะลบข้อมูลทั้งหมดใน Host Staging "
            "หลังจากถูกเรียกใช้งาน"
            if key == "host_procedure" else ""
        )
        if not messagebox.askyesno(
            "ยืนยันการสร้างโครงสร้างฐานข้อมูล",
            f"ต้องการรันสคริปต์แท็บนี้กับ {target_name} หรือไม่?\n"
            "คำสั่ง DDL อาจเปลี่ยนแปลงโครงสร้างฐานข้อมูลและ MySQL "
            "อาจ commit คำสั่งโดยอัตโนมัติ"
            f"{warning}",
            parent=self.root,
        ):
            return
        if not self.sync_lock.acquire(blocking=False):
            messagebox.showwarning(
                "กำลังซิงค์ข้อมูล",
                "ไม่สามารถรัน DDL ระหว่างที่มีงานซิงค์ทำงานอยู่ได้",
                parent=self.root,
            )
            return

        statements = generated["statements"][key]
        execute_button = self.mapping_execute_buttons[key]
        execute_button.configure(state=tk.DISABLED)
        self.mapping_ddl_status_var.set(f"กำลังดำเนินการกับ {target_name}...")

        def _execute():
            try:
                config = load_config()
                execute_generated_ddl(target, statements, config)
                error = None
            except Exception as caught_error:
                error = caught_error
            finally:
                self.sync_lock.release()
            try:
                self.root.after(
                    0, self._finish_generated_ddl_execution,
                    key, target_name, error
                )
            except (tk.TclError, RuntimeError):
                pass

        try:
            threading.Thread(target=_execute, daemon=True).start()
        except RuntimeError as error:
            self.sync_lock.release()
            execute_button.configure(state=tk.NORMAL)
            self.mapping_ddl_status_var.set(
                f"เริ่มคำสั่ง SQL ไม่สำเร็จ: {error}"
            )
            log_error(f"เริ่มรัน DDL Mapping ไม่สำเร็จ: {error}")

    def _finish_generated_ddl_execution(self, key, target_name, error):
        self.mapping_execute_buttons[key].configure(state=tk.NORMAL)
        if error is not None:
            self.mapping_ddl_status_var.set(
                f"ดำเนินการกับ {target_name} ไม่สำเร็จ: {error}"
            )
            log_error(f"รัน DDL Mapping กับ {target_name} ไม่สำเร็จ: {error}")
            messagebox.showerror(
                "สร้างโครงสร้างไม่สำเร็จ", str(error), parent=self.root
            )
            return
        self.mapping_ddl_status_var.set(
            f"สร้างโครงสร้างบน {target_name} สำเร็จ"
        )
        self.toast_manager.show(
            f"สร้างโครงสร้างบน {target_name} สำเร็จ", "success"
        )

    def _refresh_sql_mappings(self, full_refresh=False):
        if full_refresh and self.mapping_pk_saving:
            self.sql_mapping_status_var.set("กำลังบันทึก PK กรุณารอแล้วรีเฟรชอีกครั้ง")
            return
        if self.sql_mapping_loading or self.mapping_save_in_progress:
            self.sql_mapping_refresh_pending = True
            self.sql_mapping_full_refresh_pending |= full_refresh
            return
        district_config = dict(self.config.get("district_db", {}))
        self.sql_mapping_request_id += 1
        request_id = self.sql_mapping_request_id
        self.sql_mapping_loading = True
        self.sql_mapping_full_refresh_active = full_refresh
        self.btn_refresh_sql_mappings.configure(state=tk.DISABLED)
        self.sql_mapping_status_var.set("กำลังโหลด sql_mapping...")

        def _load():
            try:
                rows = get_sql_mappings(district_config)
                error = None
            except Exception as caught_error:
                rows = None
                error = caught_error
            try:
                self.root.after(
                    0, self._finish_sql_mapping_refresh, request_id, rows, error,
                    None, full_refresh, district_config,
                )
            except (tk.TclError, RuntimeError):
                pass

        try:
            threading.Thread(target=_load, daemon=True).start()
        except RuntimeError as error:
            self.sql_mapping_loading = False
            self.sql_mapping_full_refresh_active = False
            self.btn_refresh_sql_mappings.configure(state=tk.NORMAL)
            self.sql_mapping_status_var.set(
                f"เริ่มโหลด Mapping ไม่สำเร็จ: {error}"
            )
            log_error(f"เริ่มโหลด sql_mapping ไม่สำเร็จ: {error}")

    def _finish_sql_mapping_refresh(
        self, request_id, rows, error, focus_id=None, full_refresh=False,
        district_config=None,
    ):
        if request_id != self.sql_mapping_request_id:
            return
        self.sql_mapping_loading = False
        self.sql_mapping_full_refresh_active = False
        self.btn_refresh_sql_mappings.configure(state=tk.NORMAL)
        if self.sql_mapping_refresh_pending:
            self.sql_mapping_refresh_pending = False
            full_refresh = full_refresh or self.sql_mapping_full_refresh_pending
            self.sql_mapping_full_refresh_pending = False
            self.root.after_idle(self._refresh_sql_mappings, full_refresh)
            return
        if district_config is not None and district_config != self.config.get("district_db", {}):
            self.sql_mapping_status_var.set(
                "ค่าฐานอำเภอเปลี่ยนระหว่างโหลด กรุณารีเฟรชอีกครั้ง"
            )
            return
        if error is not None:
            self.sql_mapping_loaded = False
            self.sql_mapping_status_var.set(f"โหลด Mapping ไม่สำเร็จ: {error}")
            log_error(f"โหลด sql_mapping ไม่สำเร็จ: {error}")
            return
        if full_refresh:
            if self.mapping_pk_saving:
                self.sql_mapping_status_var.set("กำลังบันทึก PK กรุณารอแล้วรีเฟรชอีกครั้ง")
                return
            defaults = {
                column["name"]: column["type"] for column in self.mapping_column_defs
            }
            custom_types = any(
                column["type"].get() != defaults.get(column["name"])
                for column in self.mapping_column_widgets
            )
            if (
                self.mapping_form_dirty or self.mapping_pk_dirty
                or custom_types
            ) and not messagebox.askyesno(
                "รีเฟรช Mapping",
                "การแก้ไข Mapping, PK, Data Type และสคริปต์ที่ยังไม่ได้บันทึก "
                "หรือสร้างชั่วคราวจะถูกละทิ้ง ต้องการโหลดค่าล่าสุดหรือไม่?",
                parent=self.root,
            ):
                self.sql_mapping_status_var.set("ยกเลิกรีเฟรช คงข้อมูลเดิมไว้")
                return
            self.mapping_form_dirty = False
            self.mapping_pk_dirty = False
            selected = (
                str(self.mapping_form_id) if self.mapping_form_id is not None
                else (str(focus_id) if focus_id is not None else None)
            )
            ids = {str(row["id"]) for row in rows}
            selected_missing = selected is not None and selected not in ids
            if selected not in ids:
                selected = str(rows[0]["id"]) if rows else None
            self._render_sql_mappings(rows, selected)
            if selected is not None and self.mapping_form_id == int(selected):
                query = self.mapping_sql_text.get("1.0", "end-1c").strip()
                self.mapping_full_refresh = {
                    "id": self.mapping_form_id, "waiting_metadata": bool(query),
                    "query": query, "compare": True, "scripts": True,
                }
                self._advance_full_mapping_refresh()
            if selected_missing:
                self.sql_mapping_status_var.set(
                    "ไม่พบ Mapping เดิมในฐานแล้ว — "
                    + ("แสดงรายการแรก" if selected is not None else "ไม่มีรายการ Mapping")
                )
            return
        self._render_sql_mappings(rows, focus_id)

    @staticmethod
    def _mapping_readiness_signature(mapping):
        return tuple(mapping.get(key) for key in (
            "id", "task_code", "is_active", "jhcis_extract_sql",
            "local_source_table", "host_staging_table", "host_procedure_name",
            "jhcis_excluded_sql", "jhcis_excluded_source_sha256",
        ))

    def _mapping_readiness_for_row(self, row):
        if getattr(self, "mapping_readiness_config", None) != getattr(self, "config", None):
            return None
        result = getattr(self, "mapping_readiness_results", {}).get(row["id"])
        if not result or result["signature"] != self._mapping_readiness_signature(row):
            return None
        return result

    def _mapping_readiness_label(self, row):
        result = self._mapping_readiness_for_row(row)
        if result is None:
            return "ยังไม่ตรวจ"
        return {
            "structure_ok": "โครงสร้างครบ*",
            "incomplete": "ไม่ครบ",
            "unknown": "ตรวจไม่ครบ",
        }[result["state"]]

    def _check_all_mapping_readiness(self):
        if self.mapping_readiness_busy:
            return
        if self.mapping_save_in_progress or self.sql_mapping_loading:
            self.mapping_readiness_status_var.set("กำลังบันทึกหรือโหลด Mapping กรุณารอก่อนตรวจ")
            return
        if not self.sql_mapping_loaded:
            self.mapping_readiness_status_var.set("กรุณาโหลดรายการ Mapping ก่อนตรวจ")
            return
        rows = copy.deepcopy(self.sql_mapping_rows)
        config = copy.deepcopy(self.config)
        signatures = {row["id"]: self._mapping_readiness_signature(row) for row in rows}
        self.mapping_readiness_results = {}
        self.mapping_readiness_config = None
        for row in rows:
            if self.sql_mapping_tree.exists(str(row["id"])):
                self.sql_mapping_tree.set(str(row["id"]), "readiness", "ยังไม่ตรวจ")
        self.mapping_readiness_busy = True
        self.btn_check_mapping_readiness.configure(state=tk.DISABLED)
        self.mapping_readiness_status_var.set("กำลังตรวจทุก Mapping และทุก รพ.สต. แบบอ่านโครงสร้าง...")

        def progress(message, current, total):
            try:
                self.root.after(0, self.mapping_readiness_status_var.set, message)
            except (tk.TclError, RuntimeError) as error:
                log_error(f"แสดงความคืบหน้าตรวจ Mapping ไม่สำเร็จ: {error}")

        def worker():
            try:
                latest = get_sql_mappings(get_district_db_config(config))
                if {row["id"]: self._mapping_readiness_signature(row) for row in latest} != signatures:
                    raise ValueError("Mapping ในฐานเปลี่ยนแล้ว กรุณารีเฟรชรายการก่อนตรวจ")
                results = inspect_all_mapping_readiness(latest, config, progress)
                latest = get_sql_mappings(get_district_db_config(config))
                if {row["id"]: self._mapping_readiness_signature(row) for row in latest} != signatures:
                    raise ValueError("Mapping ในฐานเปลี่ยนระหว่างตรวจ กรุณารีเฟรชและตรวจอีกครั้ง")
                error = None
            except Exception as caught_error:
                results, error = None, caught_error
            try:
                self.root.after(0, self._finish_all_mapping_readiness, signatures, config, results, error)
            except (tk.TclError, RuntimeError) as callback_error:
                log_error(f"แสดงผลตรวจสถานะ Mapping ไม่สำเร็จ: {callback_error}")

        try:
            threading.Thread(target=worker, daemon=True).start()
        except RuntimeError as error:
            self.mapping_readiness_busy = False
            self.btn_check_mapping_readiness.configure(state=tk.NORMAL)
            self.mapping_readiness_status_var.set(f"เริ่มตรวจไม่สำเร็จ: {error}")
            log_error(f"เริ่มตรวจสถานะ Mapping ไม่สำเร็จ: {error}")

    def _finish_all_mapping_readiness(self, signatures, config, results, error):
        self.mapping_readiness_busy = False
        self.btn_check_mapping_readiness.configure(state=tk.NORMAL)
        current = {row["id"]: self._mapping_readiness_signature(row) for row in self.sql_mapping_rows}
        if config != self.config or current != signatures:
            self.mapping_readiness_status_var.set("รายการหรือการตั้งค่าเปลี่ยนระหว่างตรวจ กรุณาตรวจใหม่")
            return
        if error is not None:
            self.mapping_readiness_status_var.set(f"ตรวจสถานะไม่สำเร็จ: {error}")
            log_error(f"ตรวจสถานะ Mapping ไม่สำเร็จ: {error}")
            return
        self.mapping_readiness_config = config
        self.mapping_readiness_results = {
            row_id: {**result, "signature": signatures[row_id]}
            for row_id, result in results.items()
        }
        counts = {"structure_ok": 0, "incomplete": 0, "unknown": 0}
        for row in self.sql_mapping_rows:
            result = self.mapping_readiness_results.get(row["id"])
            if result is not None:
                counts[result["state"]] += 1
            if self.sql_mapping_tree.exists(str(row["id"])):
                self.sql_mapping_tree.set(
                    str(row["id"]), "readiness", self._mapping_readiness_label(row)
                )
        self.mapping_readiness_status_var.set(
            f"โครงสร้างครบ {counts['structure_ok']} | ไม่ครบ {counts['incomplete']} | "
            f"ตรวจไม่ครบ {counts['unknown']} — *ยังไม่ตรวจข้อมูลจริง"
        )

    def _show_mapping_readiness_details(self):
        selection = self.sql_mapping_tree.selection()
        if not selection:
            messagebox.showinfo("สถานะ Mapping", "กรุณาเลือก Mapping", parent=self.root)
            return
        row = next((item for item in self.sql_mapping_rows if str(item["id"]) == selection[0]), None)
        result = self._mapping_readiness_for_row(row) if row else None
        if result is None:
            messagebox.showinfo("สถานะ Mapping", "ยังไม่มีผลตรวจปัจจุบัน กรุณาตรวจสถานะอีกครั้ง", parent=self.root)
            return
        details = [
            f"{row.get('task_code', '')}: {self._mapping_readiness_label(row)}",
            "ตรวจเฉพาะโครงสร้างและ metadata แบบอ่านอย่างเดียว ไม่ได้ตรวจข้อมูลจริง "
            "ความถูกต้องทางคลินิก สิทธิ์เขียน หรือการทำงานภายใน Procedure",
            "ผลตรวจอ้างอิง Mapping ที่บันทึกไว้และอาจเปลี่ยนหลังเวลาตรวจ",
        ]
        if self.mapping_form_dirty and self.mapping_form_id == row["id"]:
            details.append("ฟอร์มมีการแก้ไขที่ยังไม่ได้บันทึก ผลตรวจไม่ครอบคลุมการแก้ไขนั้น")
        details.extend(f"ไม่ครบ: {issue}" for issue in result["issues"])
        details.extend(f"ตรวจไม่ได้: {issue}" for issue in result["unknown"])
        window = tk.Toplevel(self.root)
        window.title("รายละเอียดสถานะ Mapping")
        window.transient(self.root)
        window.geometry("760x480")
        frame = ttk.Frame(window)
        frame.pack(fill=tk.BOTH, expand=True, padx=Spacing.SM, pady=Spacing.SM)
        text = tk.Text(frame, wrap=tk.WORD)
        scroll = ttk.Scrollbar(frame, orient=tk.VERTICAL, command=text.yview)
        text.configure(yscrollcommand=scroll.set)
        text.pack(side=tk.LEFT, fill=tk.BOTH, expand=True)
        scroll.pack(side=tk.RIGHT, fill=tk.Y)
        text.insert("1.0", "\n\n".join(details))
        text.configure(state=tk.DISABLED)

    def _render_sql_mappings(self, rows, focus_id=None):
        previous_selection = self.sql_mapping_tree.selection()
        selected_id = (
            str(focus_id) if focus_id is not None
            else (previous_selection[0] if previous_selection else None)
        )
        self.sql_mapping_rows = list(rows)
        self.sql_mapping_loaded = True
        if getattr(self, "mapping_readiness_results", None) and (
            self.mapping_readiness_config != getattr(self, "config", None)
            or any(self._mapping_readiness_for_row(row) is None for row in rows)
            or set(self.mapping_readiness_results) != {row["id"] for row in rows}
        ):
            self.mapping_readiness_results = {}
            self.mapping_readiness_config = None
            self.mapping_readiness_status_var.set("รายการหรือการตั้งค่าเปลี่ยนแล้ว กรุณาตรวจสถานะใหม่")
        for item in self.sql_mapping_tree.get_children():
            self.sql_mapping_tree.delete(item)
        # แถวที่กำลังดำเนินการ = แถวที่โหลดอยู่ในฟอร์ม (mapping_form_id)
        # หรือแถวที่กำลังบันทึก — ไฮไลต์เฉพาะแถวนั้นด้วยสีแดงตัวหนา
        # เพื่อป้องกันการแก้ผิด Mapping โดยดูผิดแถว
        current_id = None
        try:
            if getattr(self, "mapping_form_id", None) is not None:
                current_id = str(self.mapping_form_id)
        except Exception:
            current_id = None
        selected_item = None
        for row in self.sql_mapping_rows:
            mapping_id = str(row["id"])
            is_current = current_id is not None and mapping_id == current_id
            is_active = bool(row.get("is_active"))
            tags = []
            if not is_active:
                tags.append("inactive")
            if is_current:
                tags.append("current_mapping")
            proc_name = str(row.get("host_procedure_name", "") or "")
            proc_display = f"● {proc_name}" if is_current and proc_name else proc_name
            # คอลัมน์แรกแสดงชื่อแฟ้มจริง (f43_filename) ให้ชัดเจน
            # ถ้าแฟ้มนั้นไม่มี f43_filename ให้ใช้ task_code แทน ไม่ให้เซลล์ว่าง
            file_display = str(row.get("f43_filename") or "").strip()
            if not file_display:
                file_display = str(row.get("task_code", "") or "")
            self.sql_mapping_tree.insert(
                "",
                tk.END,
                iid=mapping_id,
                values=(
                    file_display,
                    self._mapping_readiness_label(row),
                    row.get("task_name", ""),
                    row.get("local_source_table", ""),
                    proc_display,
                    "ใช้งาน" if is_active else "ปิดใช้งาน",
                    (
                        "มี SQL — ยังไม่ตรวจ" if str(
                            row.get("jhcis_extract_sql") or ""
                        ).strip()
                        else "ยังไม่มี SQL"
                    ),
                    row.get("sort_order", 0),
                ),
                tags=tuple(tags),
            )
            if selected_id is not None and mapping_id == selected_id:
                selected_item = mapping_id
        self.sql_mapping_tree.tag_configure("inactive", foreground=Colors.TEXT_MUTED)
        self.sql_mapping_tree.tag_configure(
            "current_mapping",
            foreground=Colors.DANGER,
            font=FONTS.get("BODY_BOLD") if isinstance(FONTS, dict) else None,
            background=Colors.DANGER_LIGHT,
        )
        if selected_item is not None:
            self.sql_mapping_tree.selection_set(selected_item)
            self.sql_mapping_tree.focus(selected_item)
            self.sql_mapping_tree.see(selected_item)
            self._on_sql_mapping_selection()
        else:
            current_selection = self.sql_mapping_tree.selection()
            if current_selection:
                self.sql_mapping_tree.selection_remove(*current_selection)
            self._on_sql_mapping_selection()
        self.sql_mapping_status_var.set(f"โหลด Mapping แล้ว {len(rows)} รายการ")

    def _on_sql_mapping_selection(self, event=None):
        selection = self.sql_mapping_tree.selection()
        if self.mapping_save_in_progress:
            current_id = str(self.mapping_form_id) if self.mapping_form_id is not None else None
            if current_id and self.sql_mapping_tree.exists(current_id):
                if selection != (current_id,):
                    self.sql_mapping_tree.selection_set(current_id)
                    self.sql_mapping_tree.focus(current_id)
            elif selection:
                self.sql_mapping_tree.selection_remove(*selection)
            return
        if not selection:
            if not self.mapping_form_dirty and not self.mapping_pk_dirty:
                self._reset_sql_mapping_form()
            return
        mapping_id = int(selection[0])
        mapping = next(
            (
                row for row in self.sql_mapping_rows
                if int(row.get("id", -1)) == mapping_id
            ),
            None,
        )
        if mapping is None:
            return
        if event is not None and mapping_id == self.mapping_form_id:
            return
        if mapping_id == self.mapping_form_id and (self.mapping_form_dirty or self.mapping_pk_dirty):
            return
        if (self.mapping_form_dirty or self.mapping_pk_dirty) and not messagebox.askyesno(
            "ละทิ้งการแก้ไข",
            "มีการแก้ไขที่ยังไม่ได้บันทึก ต้องการละทิ้งและเปิด Mapping อื่นหรือไม่?",
            parent=self.root,
        ):
            if self.mapping_form_id is not None:
                self.sql_mapping_tree.selection_set(str(self.mapping_form_id))
                self.sql_mapping_tree.focus(str(self.mapping_form_id))
            else:
                self.sql_mapping_tree.selection_remove(selection[0])
            return
        self._load_sql_mapping_form(mapping)

    def _on_sql_mapping_double_click(self, event):
        if self.sql_mapping_tree.identify_region(event.x, event.y) == "cell":
            self._on_sql_mapping_selection()

    def _add_sql_mapping(self):
        if (self.mapping_form_dirty or self.mapping_pk_dirty) and not messagebox.askyesno(
            "ละทิ้งการแก้ไข",
            "มีการแก้ไขที่ยังไม่ได้บันทึก ต้องการเริ่ม Mapping ใหม่หรือไม่?",
            parent=self.root,
        ):
            return
        self.sql_mapping_tree.selection_remove(
            *self.sql_mapping_tree.selection()
        )
        self._reset_sql_mapping_form()

    def _edit_sql_mapping(self):
        selection = self.sql_mapping_tree.selection()
        if not selection:
            return
        mapping_id = int(selection[0])
        mapping = next(
            (
                row for row in self.sql_mapping_rows
                if int(row.get("id", -1)) == mapping_id
            ),
            None,
        )
        if mapping is None:
            messagebox.showerror(
                "ไม่พบ Mapping", "โหลดรายการใหม่ก่อนแก้ไข Mapping นี้",
                parent=self.root
            )
            return
        if mapping_id != self.mapping_form_id:
            self._load_sql_mapping_form(mapping)

    def _set_mapping_write_in_progress(self, in_progress):
        self.mapping_save_in_progress = in_progress
        if in_progress:
            if self.sql_mapping_loading and self.sql_mapping_full_refresh_active:
                self.sql_mapping_refresh_pending = True
                self.sql_mapping_full_refresh_pending = True
            self.sql_mapping_full_refresh_active = False
            self._cancel_mapping_column_load()
            self.mapping_test_request_id += 1
            self.sql_mapping_request_id += 1
            self.sql_mapping_loading = False
            # หยุดการกระพริบแถบสถานะระหว่างบันทึก ไม่ให้งานพื้นหลังวนซ้ำโดยไม่จำเป็น
            self._stop_mapping_state_blink()
        state = tk.DISABLED if in_progress else tk.NORMAL
        for entry in self.sql_mapping_entries.values():
            entry.configure(state=state)
        self.sql_mapping_active_switch.configure(state=state)
        self.mapping_sql_text.configure(state=state)
        for button in (
            self.btn_save_sql_mapping, self.btn_add_sql_mapping,
            self.btn_create_default_mappings,
            self.btn_refresh_sql_mappings, self.btn_extract_mapping_columns,
            self.btn_test_mapping_sql, self.btn_inspect_mapping_schema,
            self.btn_inspect_mapping_sources, self.btn_generate_mapping_ddl,
        ):
            button.configure(state=state)
        self.btn_delete_sql_mapping.configure(
            state=tk.DISABLED if in_progress or self.mapping_form_id is None else tk.NORMAL
        )
        for column in self.mapping_column_widgets:
            column["type"].configure(state=tk.DISABLED if in_progress else "readonly")
            column["primary_key"].configure(
                state=tk.DISABLED if in_progress or self.mapping_pk_loading else tk.NORMAL
            )
        self._refresh_mapping_pk_status()
        if not in_progress:
            self._apply_mapping_edit_lock()
        if not in_progress and self.sql_mapping_refresh_pending:
            self.sql_mapping_refresh_pending = False
            full_refresh = self.sql_mapping_full_refresh_pending
            self.sql_mapping_full_refresh_pending = False
            self.root.after_idle(self._refresh_sql_mappings, full_refresh)

    def _create_default_mappings(self):
        if self.mapping_save_in_progress:
            return
        if self.f43_setup_busy:
            messagebox.showwarning(
                "กำลังติดตั้งโครงสร้าง", "กรุณารอให้ Setup F43 เสร็จก่อน",
                parent=self.root,
            )
            return
        if not messagebox.askyesno(
            "ยืนยันสร้าง Mapping เริ่มต้น",
            "เติมรายการที่ขาดตามรายชื่อ 52 ตารางใน workbook v2.4 "
            "โดยไม่แก้ Mapping เดิม และไม่สร้างหรือแก้ตาราง/Procedure\n\n"
            "รายการใหม่ทั้งหมดจะปิดใช้งานไว้ก่อน SQL เริ่มต้นมีเฉพาะ PERSON "
            "แบบเดิมซึ่งยังไม่ใช่มาตรฐานครบถ้วน; รายการอื่นยังไม่มี SQL ดึงตรง\n"
            "ตาราง 44–52 ยังไม่มีรายละเอียด schema ในระบบ "
            "จึงยังไม่พร้อมสำหรับ Setup F43 หรือการตรวจมาตรฐานนำเข้า ZIP\n\n"
            "ต้องการดำเนินการหรือไม่?",
            parent=self.root,
        ):
            return
        try:
            district_config = get_district_db_config(load_config())
        except (TypeError, ValueError) as error:
            messagebox.showerror(
                "ตั้งค่าฐานข้อมูลไม่ถูกต้อง", str(error), parent=self.root
            )
            return

        self._set_mapping_write_in_progress(True)
        self.sql_mapping_status_var.set("กำลังเติม Mapping เริ่มต้น...")

        def worker():
            try:
                result = create_default_mappings(district_config)
                error = None
            except Exception as caught_error:
                result = None
                error = caught_error
                log_error(f"สร้าง Mapping เริ่มต้นไม่สำเร็จ: {error}")
            rows = None
            report_error = None
            if result is not None:
                try:
                    rows = get_sql_mappings(district_config)
                except Exception as caught_error:
                    report_error = caught_error
                    log_error(
                        f"เติม Mapping แล้ว แต่โหลดสถานะ SQL ไม่สำเร็จ: {report_error}"
                    )
            try:
                self.root.after(
                    0, self._finish_create_default_mappings,
                    result, error, rows, report_error,
                )
            except (tk.TclError, RuntimeError):
                pass

        try:
            threading.Thread(target=worker, daemon=True).start()
        except RuntimeError as error:
            self._set_mapping_write_in_progress(False)
            self.sql_mapping_status_var.set(f"เริ่มสร้าง Mapping ไม่สำเร็จ: {error}")
            log_error(f"เริ่มสร้าง Mapping เริ่มต้นไม่สำเร็จ: {error}")
            messagebox.showerror("เริ่มสร้าง Mapping ไม่สำเร็จ", str(error), parent=self.root)

    def _finish_create_default_mappings(self, result, error, rows, report_error):
        self._set_mapping_write_in_progress(False)
        if error is not None:
            self.sql_mapping_status_var.set(f"สร้าง Mapping ไม่สำเร็จ: {error}")
            messagebox.showerror("สร้าง Mapping ไม่สำเร็จ", str(error), parent=self.root)
            return
        if report_error is not None:
            self.sql_mapping_loaded = False
            self.sql_mapping_status_var.set(
                f"เติม Mapping แล้ว แต่โหลดสถานะ SQL ไม่สำเร็จ: {report_error}"
            )
            messagebox.showwarning(
                "เติม Mapping แล้ว",
                f"เติม Mapping แล้ว แต่ตรวจสถานะ SQL ไม่สำเร็จ:\n{report_error}",
                parent=self.root,
            )
            self._refresh_sql_mappings()
            return

        codes = [item["code"] for item in F43_FILES] + list(F43_ADDITIONAL_MAPPING_CODES)
        code_set = set(codes)
        file_rows = [
            row for row in rows
            if str(row.get("task_code") or "").strip().upper() in code_set
        ]
        missing_sql = {
            str(row.get("task_code") or "").strip().upper()
            for row in file_rows if not str(row.get("jhcis_extract_sql") or "").strip()
        }
        active_without_sql = {
            str(row.get("task_code") or "").strip().upper()
            for row in file_rows
            if bool(row.get("is_active"))
            and not str(row.get("jhcis_extract_sql") or "").strip()
        }
        found = {str(row.get("task_code") or "").strip().upper() for row in file_rows}
        not_found = [code for code in codes if code not in found]
        missing = [code for code in codes if code in missing_sql]
        active_missing = [code for code in codes if code in active_without_sql]

        def lines(items):
            return "\n".join(
                ", ".join(items[index:index + 4])
                for index in range(0, len(items), 4)
            ) or "ไม่มี"

        inserted = result["inserted"]
        self._render_sql_mappings(rows)
        self._show_default_mapping_report(
            f"เพิ่ม {len(inserted)} รายการ; คงรายการเดิม {len(result['existing'])} รายการ\n"
            f"รายการที่เพิ่ม:\n{lines(inserted)}\n\n"
            f"แฟ้มที่ยังไม่มี SQL ดึงตรง ({len(missing)}):\n{lines(missing)}\n\n"
            f"ในจำนวนนี้ Mapping ที่เปิดใช้งาน ({len(active_missing)}):\n"
            f"{lines(active_missing)}\n\n"
            + (f"ไม่พบรายการหลังโหลด ({len(not_found)}):\n{lines(not_found)}\n\n"
               if not_found else "")
            + "รายการใหม่ปิดใช้งาน ส่วนรายการเดิมไม่ถูกเปลี่ยน; "
              "การมี SQL ไม่ได้ยืนยันความถูกต้อง และแฟ้ม 44–52 "
              "ยังไม่มี schema มาตรฐานในระบบ"
        )

    def _show_default_mapping_report(self, report):
        window = ttk.Toplevel(self.root)
        window.title("ผลการเติม Mapping เริ่มต้น")
        window.geometry("760x540")
        window.minsize(600, 360)
        window.transient(self.root)
        container = ttk.Frame(window)
        container.pack(fill=tk.BOTH, expand=True, padx=Spacing.MD, pady=Spacing.MD)
        container.columnconfigure(0, weight=1)
        container.rowconfigure(1, weight=1)
        create_heading_label(container, text="ผลการเติม Mapping เริ่มต้น").grid(
            row=0, column=0, sticky=tk.W, pady=(0, Spacing.XS)
        )
        text = ttk.Text(container, wrap=tk.WORD, font=FONTS["BODY"], vbar=False)
        scrollbar = ttk.Scrollbar(container, orient=tk.VERTICAL, command=text.yview)
        text.configure(yscrollcommand=scrollbar.set)
        text.grid(row=1, column=0, sticky=tk.NSEW)
        scrollbar.grid(row=1, column=1, sticky=tk.NS)
        text.insert("1.0", report)
        text.configure(state=tk.DISABLED)
        create_primary_button(container, text="ปิด", command=window.destroy).grid(
            row=2, column=0, sticky=tk.E, pady=(Spacing.SM, 0)
        )
        window.grab_set()

    def _save_sql_mapping_form(self):
        if self.mapping_save_in_progress:
            return
        if self.mapping_pk_dirty and not messagebox.askyesno(
            "PK ยังไม่ได้บันทึก",
            "การบันทึก Mapping จะโหลดข้อมูลใหม่และละทิ้ง PK ที่ยังไม่ได้บันทึก "
            "ต้องการดำเนินการต่อหรือไม่?",
            parent=self.root,
        ):
            return
        entries = self.sql_mapping_entries
        task_code = entries["task_code"].get().strip().upper()
        task_name = entries["task_name"].get().strip()
        form_sql = self.mapping_sql_text.get("1.0", "end-1c").strip()
        try:
            sort_order = int(entries["sort_order"].get().strip() or 0)
            if not task_code or not task_name:
                raise ValueError("กรุณากรอกรหัสงานและชื่อข้อมูล")
            for row in self.sql_mapping_rows:
                if (
                    str(row.get("task_code", "")).strip().upper() == task_code
                    and int(row.get("id", -1)) != int(self.mapping_form_id or -1)
                ):
                    raise ValueError(f"รหัสงาน {task_code} มีอยู่แล้ว")
            if form_sql:
                # ตรวจรูปแบบ SQL ทันทีที่กดบันทึก ไม่รอ worker เชื่อม DB
                # SQL และยังไม่ปิดฟอร์ม/ปุ่ม เพื่อไม่ให้ผู้ใช้เห็นว่าค้าง
                validate_read_only_select(form_sql)
        except ValueError as error:
            self.mapping_form_status_var.set(f"บันทึกไม่สำเร็จ: {error}")
            messagebox.showerror("ข้อมูลไม่ถูกต้อง", str(error), parent=self.root)
            return

        updated_mapping = {
            "id": self.mapping_form_id,
            "task_code": task_code,
            "task_name": task_name,
            "jhcis_extract_sql": form_sql or None,
            "local_source_table": entries["local_source_table"].get().strip(),
            "host_staging_table": entries["host_staging_table"].get().strip(),
            "host_procedure_name": entries["host_procedure_name"].get().strip(),
            "f43_filename": self.mapping_f43_filename,
            "is_active": self.sql_mapping_active_var.get(),
            "sort_order": sort_order,
        }
        try:
            district_config = get_district_db_config(load_config())
        except (TypeError, ValueError) as error:
            self.mapping_form_status_var.set(
                f"อ่านค่าฐานข้อมูลอำเภอไม่สำเร็จ: {error}"
            )
            messagebox.showerror(
                "ตั้งค่าฐานข้อมูลไม่ถูกต้อง", str(error), parent=self.root
            )
            return

        self._set_mapping_write_in_progress(True)
        self.mapping_form_status_var.set("กำลังบันทึก Mapping...")

        def _save():
            try:
                saved_id = save_sql_mapping(district_config, updated_mapping)
                saved = True
            except Exception as caught_error:
                error = caught_error
                saved_id = None
                saved = False
                log_error(f"บันทึก SQL Mapping {task_code} ไม่สำเร็จ: {error}")
            if saved:
                try:
                    rows = get_sql_mappings(district_config)
                    error = None
                except Exception as caught_error:
                    rows = None
                    error = caught_error
                    log_error(
                        f"บันทึก SQL Mapping {task_code} แล้ว "
                        f"แต่โหลดรายการกลับมาไม่สำเร็จ: {error}"
                    )
            try:
                self.root.after(
                    0, self._finish_sql_mapping_form_save,
                    task_code, saved, saved_id, rows, error
                )
            except (tk.TclError, RuntimeError):
                pass

        try:
            threading.Thread(target=_save, daemon=True).start()
        except RuntimeError as error:
            self._set_mapping_write_in_progress(False)
            self.mapping_form_status_var.set(
                f"เริ่มบันทึก Mapping ไม่สำเร็จ: {error}"
            )
            log_error(f"เริ่มบันทึก SQL Mapping ไม่สำเร็จ: {error}")

    def _finish_sql_mapping_form_save(
        self, task_code, saved, saved_id, rows, error
    ):
        self._set_mapping_write_in_progress(False)
        if not saved:
            self.mapping_form_status_var.set(f"บันทึกไม่สำเร็จ: {error}")
            messagebox.showerror(
                "บันทึก Mapping ไม่สำเร็จ", str(error), parent=self.root
            )
            return
        self.mapping_pk_dirty = False
        if error is not None:
            self.mapping_form_dirty = False
            if self.mapping_form_id is None and saved_id:
                self.mapping_form_id = int(saved_id)
            self.btn_delete_sql_mapping.configure(
                state=tk.NORMAL if self.mapping_form_id is not None else tk.DISABLED
            )
            self.sql_mapping_loaded = False
            self.mapping_form_status_var.set(
                f"บันทึกแล้ว แต่โหลดรายการกลับมาไม่สำเร็จ: {error}"
            )
            messagebox.showwarning(
                "บันทึกแล้ว",
                f"บันทึก Mapping แล้ว แต่โหลดรายการกลับมาไม่สำเร็จ:\n{error}",
                parent=self.root,
            )
            self._refresh_sql_mappings()
            return

        saved_row = next(
            (
                row for row in rows
                if str(row.get("task_code", "")).strip().upper() == task_code
            ),
            None,
        )
        if saved_row is None:
            self.mapping_form_dirty = False
            if self.mapping_form_id is None and saved_id:
                self.mapping_form_id = int(saved_id)
            self.btn_delete_sql_mapping.configure(
                state=tk.NORMAL if self.mapping_form_id is not None else tk.DISABLED
            )
            self.sql_mapping_loaded = False
            self.mapping_form_status_var.set(
                "บันทึกแล้ว แต่ไม่พบ Mapping ในรายการที่โหลดกลับมา"
            )
            messagebox.showwarning(
                "ตรวจสอบรายการ",
                "บันทึกแล้ว แต่ไม่พบ Mapping ในรายการที่โหลดกลับมา",
                parent=self.root,
            )
            return
        self.mapping_form_dirty = False
        self._render_sql_mappings(rows, saved_row.get("id"))
        self.mapping_form_status_var.set(f"บันทึก Mapping {task_code} แล้ว")
        self.toast_manager.show(f"บันทึก Mapping {task_code} แล้ว", "success")

    def _delete_sql_mapping_form(self):
        if self.mapping_save_in_progress:
            return
        mapping_id = self.mapping_form_id
        if mapping_id is None:
            self.mapping_form_status_var.set("เลือก Mapping ที่ต้องการลบก่อน")
            return
        stored_mapping = next(
            (
                row for row in self.sql_mapping_rows
                if int(row.get("id", -1)) == mapping_id
            ),
            {},
        )
        task_code = str(stored_mapping.get("task_code", "")).strip()
        unsaved_warning = (
            "\nการแก้ไขที่ยังไม่บันทึกจะถูกละทิ้ง"
            if self.mapping_form_dirty else ""
        )
        if not messagebox.askyesno(
            "ยืนยันการลบ Mapping",
            f"ต้องการลบ Mapping {task_code} หรือไม่?\n"
            "การลบนี้ไม่ลบข้อมูลใน District DB หรือ Cloud DB"
            f"{unsaved_warning}",
            parent=self.root,
        ):
            return
        try:
            district_config = get_district_db_config(load_config())
        except (TypeError, ValueError) as error:
            self.mapping_form_status_var.set(
                f"อ่านค่าฐานข้อมูลอำเภอไม่สำเร็จ: {error}"
            )
            return
        self._set_mapping_write_in_progress(True)
        self.mapping_form_status_var.set("กำลังลบ Mapping...")

        def _delete():
            try:
                delete_sql_mapping(district_config, mapping_id)
                deleted = True
            except Exception as caught_error:
                error = caught_error
                rows = None
                deleted = False
                log_error(f"ลบ SQL Mapping {task_code} ไม่สำเร็จ: {error}")
            if deleted:
                try:
                    rows = get_sql_mappings(district_config)
                    error = None
                except Exception as caught_error:
                    rows = None
                    error = caught_error
                    log_error(
                        f"ลบ SQL Mapping {task_code} แล้ว "
                        f"แต่โหลดรายการกลับมาไม่สำเร็จ: {error}"
                    )
            try:
                self.root.after(
                    0, self._finish_sql_mapping_form_delete,
                    task_code, deleted, rows, error
                )
            except (tk.TclError, RuntimeError):
                pass

        try:
            threading.Thread(target=_delete, daemon=True).start()
        except RuntimeError as error:
            self._set_mapping_write_in_progress(False)
            self.mapping_form_status_var.set(
                f"เริ่มลบ Mapping ไม่สำเร็จ: {error}"
            )
            log_error(f"เริ่มลบ SQL Mapping ไม่สำเร็จ: {error}")

    def _finish_sql_mapping_form_delete(
        self, task_code, deleted, rows, error
    ):
        self._set_mapping_write_in_progress(False)
        if not deleted:
            self.btn_delete_sql_mapping.configure(state=tk.NORMAL)
            self.mapping_form_status_var.set(f"ลบไม่สำเร็จ: {error}")
            messagebox.showerror(
                "ลบ Mapping ไม่สำเร็จ", str(error), parent=self.root
            )
            return
        if error is not None:
            self.mapping_form_dirty = False
            self.sql_mapping_loaded = False
            self.mapping_form_status_var.set(
                f"ลบแล้ว แต่โหลดรายการกลับมาไม่สำเร็จ: {error}"
            )
            self._reset_sql_mapping_form()
            messagebox.showwarning(
                "ลบแล้ว",
                f"ลบ Mapping แล้ว แต่โหลดรายการกลับมาไม่สำเร็จ:\n{error}",
                parent=self.root,
            )
            self._refresh_sql_mappings()
            return
        self.mapping_form_dirty = False
        self._render_sql_mappings(rows)
        self.mapping_form_status_var.set(f"ลบ Mapping {task_code} แล้ว")
        self.toast_manager.show(f"ลบ Mapping {task_code} แล้ว", "success")

    def _open_sql_mapping_editor(self, mapping=None):
        original = dict(mapping or {})
        win = ttk.Toplevel(self.root)
        win.title("เพิ่ม Mapping" if mapping is None else "แก้ไข Mapping")
        win.geometry("900x650")
        win.minsize(760, 560)
        win.transient(self.root)
        win.grab_set()

        form = create_section(win, padding=Spacing.MD)
        form.pack(fill=tk.BOTH, expand=True)
        form.columnconfigure(1, weight=1)
        form.columnconfigure(3, weight=1)
        entry_defs = (
            ("task_code", f"{Icons.MAPPING} รหัสงาน", 0, 0, ""),
            ("task_name", f"{Icons.LIST} ชื่อข้อมูล", 0, 2, ""),
            ("local_source_table", f"{Icons.DATABASE} ตารางต้นทางอำเภอ", 1, 0, "org_person"),
            ("host_staging_table", f"{Icons.CLOUD} ตารางพัก Cloud DB", 1, 2, "store_person"),
            ("host_procedure_name", f"{Icons.CONFIG} Stored Procedure", 2, 0, "sp_merge_person"),
            ("sort_order", f"{Icons.INFO} ลำดับ", 2, 2, "0"),
        )
        entries = {}
        for key, label, row, column, default in entry_defs:
            create_muted_label(form, text=label).grid(
                row=row, column=column, sticky=tk.W, padx=Spacing.SM, pady=VSpacing.SM
            )
            entry = ttk.Entry(form)
            value = original.get(key, default)
            entry.insert(0, "" if value is None else str(value))
            entry.grid(
                row=row, column=column + 1, sticky=tk.EW,
                padx=Spacing.SM, pady=VSpacing.SM, ipady=Spacing.XXS
            )
            entries[key] = entry

        active_var = tk.BooleanVar(
            value=bool(original.get("is_active", True))
        )
        ttk.Checkbutton(form, text=f"{Icons.CHECK} เปิดใช้งาน Mapping", variable=active_var).grid(
            row=2, column=4, sticky=tk.W, padx=Spacing.SM, pady=VSpacing.SM
        )
        create_muted_label(
            form,
            text="SQL SELECT จาก JHCIS (jhcis_extract_sql; ตั้งชื่อคอลัมน์ให้ตรงกับ district_table)"
        ).grid(row=3, column=0, columnspan=5, sticky=tk.W, padx=Spacing.SM, pady=(VSpacing.MD, VSpacing.XS))
        sql_frame = ttk.Frame(form)
        sql_frame.grid(row=4, column=0, columnspan=5, sticky=tk.NSEW, padx=Spacing.SM)
        form.rowconfigure(4, weight=1)
        sql_frame.rowconfigure(0, weight=1)
        sql_frame.columnconfigure(0, weight=1)
        sql_text = ttk.Text(sql_frame, wrap=tk.NONE, font=FONTS["SQL"], vbar=False, hbar=False)
        sql_y_scroll = ttk.Scrollbar(
            sql_frame, orient=tk.VERTICAL, command=sql_text.yview
        )
        sql_x_scroll = ttk.Scrollbar(
            sql_frame, orient=tk.HORIZONTAL, command=sql_text.xview
        )
        sql_text.configure(
            yscrollcommand=sql_y_scroll.set, xscrollcommand=sql_x_scroll.set
        )
        sql_text.insert("1.0", original.get("jhcis_extract_sql") or "")
        sql_text.edit_modified(False)
        sql_text.grid(row=0, column=0, sticky=tk.NSEW)
        sql_y_scroll.grid(row=0, column=1, sticky=tk.NS)
        sql_x_scroll.grid(row=1, column=0, sticky=tk.EW)

        status_var = tk.StringVar(value="")
        tested_sql = {"value": None}
        create_muted_label(form, textvariable=status_var, anchor=tk.W).grid(
            row=5, column=0, columnspan=5, sticky=tk.EW, padx=Spacing.SM, pady=VSpacing.SM
        )
        buttons = ttk.Frame(form)
        buttons.grid(row=6, column=0, columnspan=5, sticky=tk.EW, pady=(VSpacing.MD, 0))

        def clear_test_status(event):
            event.widget.edit_modified(False)
            if (
                tested_sql["value"] is not None
                and sql_text.get("1.0", "end-1c") != tested_sql["value"]
            ):
                tested_sql["value"] = None
                status_var.set("")

        sql_text.bind("<<Modified>>", clear_test_status)

        def copy_mapping_sql():
            sql = sql_text.get("1.0", "end-1c")
            if not sql.strip():
                status_var.set("ไม่มีคำสั่ง SQL ให้คัดลอก")
                messagebox.showwarning(
                    "SQL ว่าง", "กรุณากรอกคำสั่ง SQL ก่อนคัดลอก", parent=win
                )
                return
            try:
                win.clipboard_clear()
                win.clipboard_append(sql)
            except (tk.TclError, RuntimeError) as error:
                status_var.set(f"คัดลอก SQL ไม่สำเร็จ: {error}")
                log_error(f"คัดลอก SQL Mapping ไม่สำเร็จ: {error}")
                messagebox.showerror(
                    "คัดลอกไม่สำเร็จ", str(error), parent=win
                )
                return
            status_var.set("คัดลอก SQL Mapping ไปยังคลิปบอร์ดแล้ว")

        def finish_mapping_test(hospital, query, error):
            if not win.winfo_exists():
                return
            test_button.configure(state=tk.NORMAL)
            sql_text.configure(state=tk.NORMAL)
            tested_sql["value"] = query
            if error is not None:
                status_var.set("Status: ERROR - SQL รันไม่ผ่านบน JHCIS")
                log_error(
                    f"ทดสอบ SQL Mapping {original.get('task_code', '')} "
                    f"บน JHCIS ({hospital.get('code', '')}) ไม่สำเร็จ: {error}"
                )
                return
            status_var.set(
                f"Status: OK - รันผ่านบน JHCIS "
                f"({hospital.get('name', hospital.get('code', ''))})"
            )

        def test_mapping_sql():
            query = sql_text.get("1.0", "end-1c")
            if not query.strip():
                tested_sql["value"] = query
                status_var.set("Status: ERROR - ไม่มีคำสั่ง SQL")
                return
            try:
                validate_read_only_select(query)
            except ValueError as error:
                tested_sql["value"] = query
                status_var.set("Status: ERROR - SQL ไม่ถูกต้อง")
                log_error(
                    f"ทดสอบ SQL Mapping {original.get('task_code', '')} "
                    f"ไม่ผ่านการตรวจสอบ: {error}"
                )
                return

            hospital = self.mapping_hospital or self._get_mapping_hospital()
            if hospital is None:
                tested_sql["value"] = query
                status_var.set("Status: ERROR - ไม่มี รพ.สต. สำหรับทดสอบ")
                return
            hospital = dict(hospital)
            jhcis_default = dict(self.config.get("jhcis_default", {}))
            test_button.configure(state=tk.DISABLED)
            sql_text.configure(state=tk.DISABLED)
            status_var.set("กำลังทดสอบ SQL บน JHCIS...")

            def _test():
                try:
                    preview_person_sql(
                        hospital, jhcis_default, query, max_rows=1
                    )
                    error = None
                except Exception as caught_error:
                    error = caught_error
                try:
                    self.root.after(
                        0, finish_mapping_test, hospital, query, error
                    )
                except (tk.TclError, RuntimeError):
                    pass

            try:
                threading.Thread(target=_test, daemon=True).start()
            except RuntimeError as error:
                test_button.configure(state=tk.NORMAL)
                sql_text.configure(state=tk.NORMAL)
                tested_sql["value"] = query
                status_var.set("Status: ERROR - เริ่มการทดสอบไม่สำเร็จ")
                log_error(f"เริ่มทดสอบ SQL Mapping ไม่สำเร็จ: {error}")

        test_button = create_secondary_button(
            buttons, text=f"{Icons.PLAY} ทดสอบ Mapping", command=test_mapping_sql
        )
        test_button.pack(side=tk.LEFT, padx=Spacing.SM)
        create_ghost_button(
            buttons, text=f"{Icons.COPY} Copy Mapping", command=copy_mapping_sql
        ).pack(side=tk.LEFT, padx=Spacing.SM)
        save_button = create_primary_button(
            buttons, text=f"{Icons.SAVE} บันทึก Mapping"
        )
        save_button.pack(side=tk.LEFT, padx=Spacing.SM)
        create_ghost_button(
            buttons, text=f"{Icons.CLOSE} ยกเลิก", command=win.destroy
        ).pack(side=tk.RIGHT, padx=Spacing.SM)

        def save_mapping():
            form_sql = sql_text.get("1.0", "end-1c").strip()
            try:
                task_code = entries["task_code"].get().strip().upper()
                task_name = entries["task_name"].get().strip()
                sort_order = int(entries["sort_order"].get().strip() or 0)
                if not task_code or not task_name:
                    raise ValueError("กรุณากรอกรหัสงานและชื่อข้อมูล")
                for row in self.sql_mapping_rows:
                    if (
                        str(row.get("task_code", "")).strip().upper() == task_code
                        and int(row.get("id", -1)) != int(original.get("id", -1))
                    ):
                        raise ValueError(f"รหัสงาน {task_code} มีอยู่แล้ว")
                if form_sql:
                    validate_read_only_select(form_sql)
            except ValueError as error:
                status_var.set(f"บันทึกไม่สำเร็จ: {error}")
                messagebox.showerror("ข้อมูลไม่ถูกต้อง", str(error), parent=win)
                return

            updated_mapping = {
                "id": original.get("id"),
                "task_code": task_code,
                "task_name": task_name,
                "jhcis_extract_sql": form_sql or None,
                "local_source_table": entries["local_source_table"].get().strip(),
                "host_staging_table": entries["host_staging_table"].get().strip(),
                "host_procedure_name": entries["host_procedure_name"].get().strip(),
                "is_active": active_var.get(),
                "sort_order": sort_order,
            }
            district_config = dict(self.config.get("district_db", {}))
            save_button.configure(state=tk.DISABLED)
            status_var.set("กำลังบันทึก Mapping...")

            def _save():
                try:
                    save_sql_mapping(district_config, updated_mapping)
                    saved = True
                except Exception as caught_error:
                    rows = None
                    error = caught_error
                    saved = False
                    log_error(f"บันทึก SQL Mapping {task_code} ไม่สำเร็จ: {error}")
                if saved:
                    try:
                        rows = get_sql_mappings(district_config)
                        error = None
                    except Exception as caught_error:
                        rows = None
                        error = caught_error
                        log_error(
                            f"บันทึก SQL Mapping {task_code} แล้ว "
                            f"แต่โหลดรายการกลับมาไม่สำเร็จ: {error}"
                        )
                try:
                    self.root.after(
                        0, self._finish_sql_mapping_save, win, save_button,
                        status_var, saved, rows, error, task_code
                    )
                except (tk.TclError, RuntimeError):
                    pass

            threading.Thread(target=_save, daemon=True).start()

        save_button.configure(command=save_mapping)
        win.bind("<Control-s>", lambda event: save_mapping())

    def _finish_sql_mapping_save(
        self, win, save_button, status_var, saved, rows, error, task_code
    ):
        if not win.winfo_exists():
            return
        save_button.configure(state=tk.NORMAL)
        if not saved:
            status_var.set(f"บันทึกไม่สำเร็จ: {error}")
            messagebox.showerror(
                "บันทึก Mapping ไม่สำเร็จ", str(error), parent=win
            )
            return
        if error is not None:
            self.sql_mapping_loaded = False
            status_var.set(f"บันทึกแล้ว แต่โหลดรายการกลับมาไม่สำเร็จ: {error}")
            win.destroy()
            messagebox.showwarning(
                "บันทึกแล้ว", f"บันทึก Mapping แล้ว แต่โหลดรายการกลับมาไม่สำเร็จ:\n{error}",
                parent=self.root
            )
            return
        saved_row = next(
            (
                row for row in rows
                if str(row.get("task_code", "")).strip().upper() == task_code
            ),
            None,
        )
        if saved_row is None:
            self.sql_mapping_loaded = False
            status_var.set("บันทึกแล้ว แต่ไม่พบ Mapping ในรายการที่โหลดกลับมา")
            win.destroy()
            messagebox.showwarning(
                "ตรวจสอบรายการ", "บันทึกแล้ว แต่ไม่พบ Mapping ในรายการที่โหลดกลับมา",
                parent=self.root
            )
            return
        self._render_sql_mappings(rows, saved_row.get("id") if saved_row else None)
        win.destroy()
        self.toast_manager.show(f"บันทึก Mapping {task_code} แล้ว", "success")

    def _setup_mapping_tab(self, tab):
        self.mapping_tab = tab
        self.mapping_hospital = None
        self.mapping_tables_loaded = False
        self.mapping_table_request_id = 0
        self.mapping_column_request_id = 0

        ttk.Label(
            tab,
            text="เลือกตารางและคอลัมน์จาก JHCIS แล้วแก้ไข SQL ในช่องที่ 3 เพื่อทดสอบผลลัพธ์"
        ).pack(anchor=tk.W, padx=8, pady=(4, 1))
        ttk.Label(
            tab,
            text="Run แบบอ่านอย่างเดียว แสดงผลไม่เกิน 100 แถว ใช้ รพ.สต. ที่เลือกไว้ลำดับแรก "
            "(ถ้าไม่ได้เลือกจะใช้รายการแรก)"
        ).pack(anchor=tk.W, padx=8, pady=(0, 3))

        content = ttk.Frame(tab)
        self.mapping_content = content
        content.pack(fill=tk.BOTH, expand=True, padx=8, pady=2)

        table_frame = ttk.LabelFrame(content, text="1. ตารางทั้งหมดใน JHCIS", padding=6)
        columns_frame = ttk.LabelFrame(content, text="2. คอลัมน์ของตารางที่เลือก", padding=6)
        sql_frame = ttk.LabelFrame(content, text="3. SQL สำหรับดึงข้อมูล", padding=6)
        results_frame = ttk.LabelFrame(content, text="4. ผลลัพธ์เมื่อ Run SQL", padding=6)
        content.rowconfigure(0, weight=1)
        for column_index, pane in enumerate(
            (table_frame, columns_frame, sql_frame, results_frame)
        ):
            content.columnconfigure(
                column_index, weight=1, uniform="mapping_panes"
            )
            pane.grid(row=0, column=column_index, sticky=tk.NSEW, padx=2)

        table_frame.rowconfigure(1, weight=1)
        table_frame.columnconfigure(0, weight=1)
        table_toolbar = ttk.Frame(table_frame)
        table_toolbar.grid(row=0, column=0, columnspan=2, sticky=tk.EW, pady=(0, 2))
        self.jhcis_table_status = create_muted_label(table_toolbar, text="ยังไม่ได้โหลดตาราง")
        self.jhcis_table_status.pack(side=tk.LEFT, fill=tk.X, expand=True)
        self.btn_refresh_jhcis_tables = create_small_button(
            table_toolbar, text=f"{Icons.REFRESH} รีเฟรช", variant="Primary",
            command=self._refresh_jhcis_tables
        )
        self.btn_refresh_jhcis_tables.pack(side=tk.RIGHT)
        self.jhcis_tables = create_treeview(
            table_frame, columns=("table_name",), show="headings", selectmode="browse"
        )
        self.jhcis_tables.heading("table_name", text=f"{Icons.TABLE} ชื่อตาราง")
        self.jhcis_tables.column("table_name", width=200, anchor=tk.W)
        table_scroll = ttk.Scrollbar(
            table_frame, orient=tk.VERTICAL, command=self.jhcis_tables.yview
        )
        table_x_scroll = ttk.Scrollbar(
            table_frame, orient=tk.HORIZONTAL, command=self.jhcis_tables.xview
        )
        self.jhcis_tables.configure(
            yscrollcommand=table_scroll.set, xscrollcommand=table_x_scroll.set
        )
        self.jhcis_tables.grid(row=1, column=0, sticky=tk.NSEW)
        table_scroll.grid(row=1, column=1, sticky=tk.NS)
        table_x_scroll.grid(row=2, column=0, sticky=tk.EW)
        self.jhcis_tables.bind("<<TreeviewSelect>>", self._on_jhcis_table_selected)

        columns_frame.rowconfigure(1, weight=1)
        columns_frame.columnconfigure(0, weight=1)
        self.jhcis_columns_status = create_muted_label(columns_frame, text="เลือกตารางเพื่อดูคอลัมน์")
        self.jhcis_columns_status.grid(row=0, column=0, columnspan=2, sticky=tk.EW, pady=(0, 2))
        self.jhcis_table_columns = create_treeview(
            columns_frame, columns=("column_name", "data_type"),
            show="headings", selectmode="browse"
        )
        self.jhcis_table_columns.heading("column_name", text=f"{Icons.COLUMN} คอลัมน์")
        self.jhcis_table_columns.heading("data_type", text=f"{Icons.INFO} ชนิดข้อมูล")
        self.jhcis_table_columns.column("column_name", width=140, anchor=tk.W)
        self.jhcis_table_columns.column("data_type", width=120, anchor=tk.W)
        columns_scroll = ttk.Scrollbar(
            columns_frame, orient=tk.VERTICAL, command=self.jhcis_table_columns.yview
        )
        columns_x_scroll = ttk.Scrollbar(
            columns_frame, orient=tk.HORIZONTAL, command=self.jhcis_table_columns.xview
        )
        self.jhcis_table_columns.configure(
            yscrollcommand=columns_scroll.set, xscrollcommand=columns_x_scroll.set
        )
        self.jhcis_table_columns.grid(row=1, column=0, sticky=tk.NSEW)
        columns_scroll.grid(row=1, column=1, sticky=tk.NS)
        columns_x_scroll.grid(row=2, column=0, sticky=tk.EW)

        sql_frame.rowconfigure(0, weight=1)
        sql_frame.columnconfigure(0, weight=1)
        self.person_mapping_sql = ttk.Text(
            sql_frame, wrap=tk.NONE, font=FONTS["SQL"], vbar=False, hbar=False
        )
        sql_y_scroll = ttk.Scrollbar(sql_frame, orient=tk.VERTICAL, command=self.person_mapping_sql.yview)
        sql_x_scroll = ttk.Scrollbar(sql_frame, orient=tk.HORIZONTAL, command=self.person_mapping_sql.xview)
        self.person_mapping_sql.configure(
            yscrollcommand=sql_y_scroll.set,
            xscrollcommand=sql_x_scroll.set
        )
        self.person_mapping_sql.grid(row=0, column=0, sticky=tk.NSEW)
        sql_y_scroll.grid(row=0, column=1, sticky=tk.NS)
        sql_x_scroll.grid(row=1, column=0, sticky=tk.EW)

        saved_mapping = self.config.get("person_mapping", {})
        if not isinstance(saved_mapping, dict):
            saved_mapping = {}
        default_mapping = {
            field: str(saved_mapping.get(field, field))
            for field in PERSON_MAPPING_FIELDS
        }
        saved_sql = self.config.get("person_sql")
        if not isinstance(saved_sql, str) or not saved_sql.strip():
            saved_sql = self._generate_person_mapping_sql(default_mapping)
        self.person_mapping_sql.insert("1.0", saved_sql)
        self.person_mapping_sql.edit_modified(False)
        self.person_mapping_sql.bind("<<Modified>>", self._on_person_sql_modified)

        results_frame.rowconfigure(1, weight=1)
        results_frame.columnconfigure(0, weight=1)
        self.person_sql_results_status = ttk.Label(
            results_frame, text="ผลลัพธ์จะแสดงหลังจากกด Run SQL"
        )
        self.person_sql_results_status.grid(
            row=0, column=0, columnspan=2, sticky=tk.EW, pady=(0, 2)
        )
        self.person_sql_results = ttk.Treeview(
            results_frame, columns=(), show="headings"
        )
        results_y_scroll = ttk.Scrollbar(
            results_frame, orient=tk.VERTICAL, command=self.person_sql_results.yview
        )
        results_x_scroll = ttk.Scrollbar(
            results_frame, orient=tk.HORIZONTAL, command=self.person_sql_results.xview
        )
        self.person_sql_results.configure(
            yscrollcommand=results_y_scroll.set, xscrollcommand=results_x_scroll.set
        )
        self.person_sql_results.grid(row=1, column=0, sticky=tk.NSEW)
        results_y_scroll.grid(row=1, column=1, sticky=tk.NS)
        results_x_scroll.grid(row=2, column=0, sticky=tk.EW)

        actions = ttk.Frame(tab)
        actions.pack(fill=tk.X, padx=8, pady=(2, 4))
        self.person_mapping_status = ttk.Label(actions, anchor=tk.W)
        self.person_mapping_status.pack(side=tk.LEFT, fill=tk.X, expand=True)
        self.btn_save_person_mapping = ttk.Button(actions, text="บันทึก Mapping", command=self._save_person_mapping)
        self.btn_save_person_mapping.pack(side=tk.RIGHT, padx=3)
        self.btn_run_person_sql = ttk.Button(
            actions, text="▶ Run SQL", command=self._run_person_mapping_sql
        )
        self.btn_run_person_sql.pack(side=tk.RIGHT, padx=3)
        self.btn_copy_person_mapping_sql = ttk.Button(
            actions, text="คัดลอก SQL", command=self._copy_person_mapping_sql
        )
        self.btn_copy_person_mapping_sql.pack(side=tk.RIGHT, padx=3)
        ttk.Button(
            actions, text="คืนค่า SQL เริ่มต้น", command=self._reset_person_mapping
        ).pack(side=tk.RIGHT, padx=3)
        self.person_mapping_status.config(text="เลือกตารางจากช่องที่ 1 เพื่อโหลดคอลัมน์")

    def _on_main_notebook_tab_changed(self, event=None):
        selected_tab = self.content_notebook.select()
        if selected_tab == str(self.mapping_tab):
            self._auto_refresh_mappings_on_enter()
        if selected_tab == str(self.settings_tab):
            self._refresh_database_settings_fields()
            # โหมดประหยัดทรัพยากร: ไม่ตรวจ DB อัตโนมัติ/วนรีเฟรชเมื่อเข้าหน้านี้
            # ใช้ปุ่มทดสอบหรือปุ่มสถานะสีเองเมื่อต้องการ
        else:
            self._cancel_database_status_refresh()

    def _auto_refresh_mappings_on_enter(self):
        if (
            getattr(self, "mapping_readiness_results", None)
            and self.mapping_readiness_config != self.config
        ):
            self.mapping_readiness_results = {}
            self.mapping_readiness_config = None
            for row in self.sql_mapping_rows:
                if self.sql_mapping_tree.exists(str(row["id"])):
                    self.sql_mapping_tree.set(str(row["id"]), "readiness", "ยังไม่ตรวจ")
            self.mapping_readiness_status_var.set("การตั้งค่าเปลี่ยนแล้ว กรุณาตรวจสถานะใหม่")
        # รีเฟรชอัตโนมัติเฉพาะ "ครั้งแรก" ที่เข้าหน้า Mapping และเมื่อฐานข้อมูลเชื่อมต่อสำเร็จ
        if self.sql_mapping_loaded or self.sql_mapping_loading:
            return
        district_config = dict(self.config.get("district_db", {}))
        self.sql_mapping_status_var.set("กำลังตรวจสอบการเชื่อมต่อฐานข้อมูลอำเภอ...")

        def _check():
            try:
                ok, _message = test_district_connection(district_config)
            except Exception:
                ok = False

            def _apply():
                if ok:
                    self._refresh_sql_mappings()
                else:
                    self.sql_mapping_loaded = False
                    self.sql_mapping_status_var.set(
                        "ยังไม่ได้เชื่อมต่อฐานข้อมูลอำเภอ — ตั้งค่าให้ถูกต้องแล้วเข้าใหม่ หรือกด 'รีเฟรช'"
                    )

            try:
                self.root.after(0, _apply)
            except (tk.TclError, RuntimeError):
                pass

        try:
            threading.Thread(target=_check, daemon=True).start()
        except RuntimeError:
            self.sql_mapping_status_var.set("เริ่มตรวจสอบการเชื่อมต่อไม่สำเร็จ")

    def _get_mapping_hospital(self):
        hospitals = self.config.get("hospitals", [])
        if not hospitals:
            return None
        selected_hospitals = [
            hospital for hospital in hospitals if hospital.get("selected", False)
        ]
        return (selected_hospitals or hospitals)[0]

    def _refresh_jhcis_tables(self):
        hospital = self._get_mapping_hospital()
        if hospital is None:
            self.mapping_tables_loaded = False
            self.mapping_hospital = None
            self.mapping_table_request_id += 1
            self.mapping_column_request_id += 1
            self.btn_refresh_jhcis_tables.configure(state=tk.NORMAL)
            for item in self.jhcis_tables.get_children():
                self.jhcis_tables.delete(item)
            for item in self.jhcis_table_columns.get_children():
                self.jhcis_table_columns.delete(item)
            self.jhcis_table_status.config(text="ยังไม่มีรายชื่อ รพ.สต.")
            self.jhcis_columns_status.config(text="ไม่พบ รพ.สต. สำหรับเชื่อมต่อ")
            return

        hospital = dict(hospital)
        self.mapping_hospital = dict(hospital)
        jhcis_default = dict(self.config.get("jhcis_default", {}))
        self.mapping_table_request_id += 1
        request_id = self.mapping_table_request_id
        self.mapping_column_request_id += 1
        self.mapping_tables_loaded = False
        self.btn_refresh_jhcis_tables.configure(state=tk.DISABLED)
        for item in self.jhcis_tables.get_children():
            self.jhcis_tables.delete(item)
        for item in self.jhcis_table_columns.get_children():
            self.jhcis_table_columns.delete(item)
        self.jhcis_columns_status.config(text="เลือกตารางเพื่อดูคอลัมน์")
        self.jhcis_table_status.config(
            text=f"กำลังโหลดจาก {hospital.get('name', hospital.get('ip', ''))}..."
        )

        def _load():
            try:
                tables = get_jhcis_tables(hospital, jhcis_default)
                error = None
            except Exception as caught_error:
                tables = None
                error = caught_error
            try:
                self.root.after(
                    0, self._finish_jhcis_tables, request_id, hospital, tables, error
                )
            except (tk.TclError, RuntimeError):
                pass

        threading.Thread(target=_load, daemon=True).start()

    def _finish_jhcis_tables(self, request_id, hospital, tables, error):
        if request_id != self.mapping_table_request_id:
            return
        self.btn_refresh_jhcis_tables.configure(state=tk.NORMAL)
        for item in self.jhcis_tables.get_children():
            self.jhcis_tables.delete(item)
        for item in self.jhcis_table_columns.get_children():
            self.jhcis_table_columns.delete(item)

        if error is not None:
            self.mapping_tables_loaded = False
            self.jhcis_table_status.config(text=f"โหลดตารางไม่สำเร็จ: {error}")
            self.jhcis_columns_status.config(text="ไม่สามารถโหลดคอลัมน์ได้")
            log_error(f"[Mapping] โหลดตาราง JHCIS ไม่สำเร็จ: {error}")
            return

        for table_name in tables:
            self.jhcis_tables.insert("", tk.END, values=(table_name,))
        self.mapping_tables_loaded = True
        self.mapping_hospital = dict(hospital)
        hospital_name = hospital.get("name", hospital.get("ip", ""))
        self.jhcis_table_status.config(
            text=f"{len(tables)} ตาราง | {hospital_name}"
        )
        self.jhcis_columns_status.config(text="เลือกตารางเพื่อดูคอลัมน์")

    def _on_jhcis_table_selected(self, event=None):
        selection = self.jhcis_tables.selection()
        if not selection:
            return
        table_name = self.jhcis_tables.item(selection[0], "values")[0]
        hospital = dict(self.mapping_hospital or self._get_mapping_hospital() or {})
        if not hospital:
            self.jhcis_columns_status.config(text="ไม่พบ รพ.สต. สำหรับเชื่อมต่อ")
            return

        jhcis_default = dict(self.config.get("jhcis_default", {}))
        self.mapping_column_request_id += 1
        request_id = self.mapping_column_request_id
        self.jhcis_columns_status.config(text=f"กำลังโหลดคอลัมน์ของ {table_name}...")
        for item in self.jhcis_table_columns.get_children():
            self.jhcis_table_columns.delete(item)

        def _load():
            try:
                columns = get_jhcis_table_columns(
                    hospital, jhcis_default, table_name
                )
                error = None
            except Exception as caught_error:
                columns = None
                error = caught_error
            try:
                self.root.after(
                    0, self._finish_jhcis_table_columns,
                    request_id, table_name, columns, error
                )
            except (tk.TclError, RuntimeError):
                pass

        threading.Thread(target=_load, daemon=True).start()

    def _finish_jhcis_table_columns(self, request_id, table_name, columns, error):
        if request_id != self.mapping_column_request_id:
            return
        selection = self.jhcis_tables.selection()
        if not selection or self.jhcis_tables.item(selection[0], "values")[0] != table_name:
            return
        if error is not None:
            self.jhcis_columns_status.config(text=f"โหลดคอลัมน์ไม่สำเร็จ: {error}")
            log_error(f"[Mapping] โหลดคอลัมน์ {table_name} ไม่สำเร็จ: {error}")
            return

        for column_name, data_type in columns:
            self.jhcis_table_columns.insert(
                "", tk.END, values=(column_name, data_type)
            )
        self.jhcis_columns_status.config(
            text=f"{len(columns)} คอลัมน์ใน {table_name}"
        )

    def _generate_person_mapping_sql(self, mapping):
        select_fields = []
        for field in PERSON_MAPPING_FIELDS:
            source = mapping.get(field, "").strip()
            if not re.fullmatch(r"[A-Za-z_][A-Za-z0-9_]*", source):
                raise ValueError(f"ชื่อคอลัมน์ต้นทางของ {field} ไม่ถูกต้อง")
            select_fields.append(f"    `{source}` AS `{field}`")

        return (
            "SELECT\n"
            + ",\n".join(select_fields)
            + "\nFROM `person`\n"
            + "ORDER BY `d_update`, `pcucodeperson`, `pid`;"
        )

    def _get_person_mapping_sql(self):
        return self.person_mapping_sql.get("1.0", "end-1c").strip()

    def _clear_person_sql_results(self, status="ผลลัพธ์จะแสดงหลังจากกด Run SQL"):
        for item in self.person_sql_results.get_children():
            self.person_sql_results.delete(item)
        self.person_sql_results.configure(columns=())
        self.person_sql_results_status.config(text=status)

    def _on_person_sql_modified(self, event=None):
        if not self.person_mapping_sql.edit_modified():
            return
        self.person_mapping_sql.edit_modified(False)
        self._clear_person_sql_results("SQL ถูกแก้ไข: กด Run SQL เพื่อดูผลลัพธ์ใหม่")
        self.person_mapping_status.config(
            text="SQL มีการแก้ไข: กด Run SQL เพื่อดูผลลัพธ์ใหม่"
        )

    def _reset_person_mapping(self):
        saved_mapping = self.config.get("person_mapping", {})
        if not isinstance(saved_mapping, dict):
            saved_mapping = {}
        mapping = {
            field: str(saved_mapping.get(field, field))
            for field in PERSON_MAPPING_FIELDS
        }
        sql = self._generate_person_mapping_sql(mapping)
        self.person_mapping_sql.delete("1.0", tk.END)
        self.person_mapping_sql.insert("1.0", sql)
        self.person_mapping_sql.edit_modified(False)
        self._clear_person_sql_results()
        self.person_mapping_status.config(text="คืนค่า SQL เริ่มต้นแล้ว")

    def _copy_person_mapping_sql(self):
        sql = self._get_person_mapping_sql()
        if not sql:
            messagebox.showwarning("SQL ว่าง", "กรุณากรอก SQL ก่อนคัดลอก", parent=self.root)
            return
        self.root.clipboard_clear()
        self.root.clipboard_append(sql)
        self.person_mapping_status.config(text="คัดลอก SQL แล้ว")

    def _save_person_mapping(self):
        try:
            sql = self._get_person_mapping_sql()
            validate_read_only_select(sql)
        except ValueError as e:
            messagebox.showerror("SQL ไม่ถูกต้อง", str(e), parent=self.root)
            return

        had_previous_sql = "person_sql" in self.config
        previous_sql = self.config.get("person_sql")
        self.config["person_sql"] = sql
        if not save_config(self.config):
            if had_previous_sql:
                self.config["person_sql"] = previous_sql
            else:
                self.config.pop("person_sql", None)
            messagebox.showerror(
                "บันทึกไม่สำเร็จ", "ไม่สามารถบันทึก SQL Mapping ลง config.json ได้",
                parent=self.root
            )
            return
        messagebox.showinfo(
            "บันทึกสำเร็จ",
            "บันทึก SQL Mapping แล้ว\nSQL นี้ใช้สำหรับทดสอบในแท็บ Mapping เท่านั้น "
            "ยังไม่เปลี่ยนขั้นตอน Manual หรือ Auto-Sync",
            parent=self.root
        )

    def _run_person_mapping_sql(self):
        query = self._get_person_mapping_sql()
        try:
            validate_read_only_select(query)
        except ValueError as error:
            messagebox.showerror("SQL ไม่ถูกต้อง", str(error), parent=self.root)
            return

        hospital = self.mapping_hospital or self._get_mapping_hospital()
        if hospital is None:
            messagebox.showwarning("ไม่มี รพ.สต.", "กรุณาเพิ่มรายชื่อ รพ.สต. ก่อน Run SQL", parent=self.root)
            return
        hospital = dict(hospital)
        jhcis_default = dict(self.config.get("jhcis_default", {}))

        self.btn_run_person_sql.configure(state=tk.DISABLED)
        self.person_mapping_sql.configure(state=tk.DISABLED)
        self._clear_person_sql_results("กำลังรัน SQL...")
        self.person_mapping_status.config(
            text=f"กำลัง Run SQL ที่ {hospital.get('name', hospital.get('ip', ''))}..."
        )

        def _run():
            try:
                result = preview_person_sql(hospital, jhcis_default, query, max_rows=100)
                error = None
            except Exception as caught_error:
                result = None
                error = caught_error

            try:
                self.root.after(
                    0, self._finish_person_sql_preview, hospital, result, error
                )
            except (tk.TclError, RuntimeError):
                pass

        threading.Thread(target=_run, daemon=True).start()

    def _finish_person_sql_preview(self, hospital, result, error):
        self.person_mapping_sql.configure(state=tk.NORMAL)
        self.btn_run_person_sql.configure(state=tk.NORMAL)
        if error is not None:
            self.person_mapping_status.config(text=f"Run SQL ไม่สำเร็จ: {error}")
            self.person_sql_results_status.config(text=f"Run SQL ไม่สำเร็จ: {error}")
            log_error(f"[Mapping SQL] {hospital.get('code', '')} - {error}")
            messagebox.showerror("Run SQL ไม่สำเร็จ", str(error), parent=self.root)
            return

        columns, rows, truncated = result
        result_columns = tuple(f"result_{index}" for index in range(len(columns)))
        self.person_sql_results.configure(columns=result_columns)
        for column_id, column_name in zip(result_columns, columns):
            self.person_sql_results.heading(column_id, text=str(column_name))
            self.person_sql_results.column(
                column_id, width=150, minwidth=80, anchor=tk.W
            )
        for row in rows:
            self.person_sql_results.insert(
                "", tk.END,
                values=tuple("" if value is None else str(value) for value in row)
            )
        suffix = " (แสดงไม่เกิน 100 แถว)" if truncated else ""
        hospital_name = hospital.get("name", hospital.get("ip", ""))
        self.person_sql_results_status.config(
            text=f"{len(columns)} ฟิลด์ | {len(rows)} แถว | {hospital_name}{suffix}"
        )
        self.person_mapping_status.config(
            text=f"Run สำเร็จ: {len(columns)} ฟิลด์, {len(rows)} แถว{suffix}"
        )

    # =====================================================================
    # โหลดและแสดงข้อมูลในตาราง
    # =====================================================================
    def _load_hospitals_to_tree(self):
        self.vpn_indicator_states.clear()
        for item in self.tree.get_children():
            self.tree.delete(item)

        hospitals = self.config.get("hospitals", [])
        total = len(hospitals)
        online_count = 0
        offline_count = 0

        for h in hospitals:
            code = h.get("code", "")
            selected = "✓" if h.get("selected", False) else "✗"
            # ตรวจสอบสถานะ VPN ที่บันทึกไว้ (ถ้ามี)
            vpn_status_text = "⏳ รอตรวจสอบ"
            tag = "default"
            # เริ่มต้นเป็น unknown ก่อน จะอัปเดตเมื่อตรวจสอบ VPN จริง
            self.tree.insert("", tk.END, values=(
                selected, code, h.get("name", ""),
                h.get("ip", ""), vpn_status_text, "-"
            ), tags=(code, "status_unknown"))

            # ไม่นับ offline_count ที่นี่ - จะนับจากสถานะจริงเมื่อ _check_all_vpn รัน
            # เริ่มต้นทุกอย่างเป็น "รอตรวจสอบ" สถานะ pending

        # อัปเดตบัตรสถิติ - เริ่มต้นทุกอย่างเป็น pending (ยกเว้น total)
        self._update_dashboard_stats(total, 0, 0)

        self._update_sync_scope_summary()
        # แท็บ "ส่งเฉพาะที่อัปเดต" ต้องเห็นรายชื่อล่าสุดเสมอ (ไม่ทำระหว่างกำลังส่ง)
        panel = getattr(self, "incremental_panel", None)
        if panel is not None and not panel.is_busy():
            try:
                panel.reload_hospitals()
            except (tk.TclError, RuntimeError):
                pass

    def _update_dashboard_stats(self, total, online, offline):
        """อัปเดตบัตรสถิติและสรุปสถานะบนแดชบอร์ดภาพรวม (ป้องกัน KeyError ถ้าขาด key)"""
        synced = 0  # จะอัปเดตเมื่อมีข้อมูลซิงค์จริง
        pending = max(0, total - online - offline)
        error = 0

        stats = {
            "total": total,
            "online": online,
            "offline": offline,
            "synced": synced,
            "pending": pending,
            "error": error,
        }
        for key, value in stats.items():
            var = self.stat_value_vars.get(key)
            if var is not None:
                var.set(str(value))
            else:
                logging.warning(
                    f"_update_dashboard_stats: ขาด key '{key}' ใน self.stat_value_vars"
                )

        # อัปเดตสี badge ตามสถานะภาพรวม (ตัวหนังสือตัดกับพื้นอัตโนมัติ)
        if offline > 0:
            self.dashboard_status_var.set("⚠️ มีหน่วยบริการออฟไลน์")
            _badge_bg = Colors.WARNING
        elif total > 0 and online == total:
            self.dashboard_status_var.set("✅ ระบบปกติทุกหน่วยบริการ")
            _badge_bg = Colors.SUCCESS
        elif total > 0 and (online > 0 or offline > 0):
            self.dashboard_status_var.set("⏳ กำลังตรวจสอบสถานะ VPN")
            _badge_bg = Colors.INFO
        else:
            self.dashboard_status_var.set("ℹ️ รอตรวจสอบสถานะ")
            _badge_bg = Colors.INFO
        self.dashboard_status_badge.configure(
            background=_badge_bg, foreground=self._best_text_color(_badge_bg)
        )

    def _update_tree_status(self, code, vpn_status, sync_status):
        # ค้นหาแถวตรงด้วย iid=code ก่อน (ไม่วนอ่านทุกแถว) — โหมดประหยัดทรัพยากร
        item = None
        for candidate in (code, str(code)):
            try:
                if self.tree.exists(candidate):
                    item = candidate
                    break
            except (tk.TclError, AttributeError):
                pass
        if item is None:
            for child in self.tree.get_children():
                try:
                    tags0 = self.tree.item(child, "tags")
                except (tk.TclError, IndexError):
                    continue
                if tags0 and tags0[0] == code:
                    item = child
                    break
        if item is None:
            return
        vals = list(self.tree.item(item, "values"))
        tags = [t for t in list(self.tree.item(item, "tags")) if not t.startswith("status_")]
        if "🟢" in vpn_status:
            self.vpn_indicator_states[item] = "online"
            vals[4] = self._vpn_status_text("online")
            tags.append("status_online")
        elif "🔴" in vpn_status:
            self.vpn_indicator_states[item] = "offline"
            vals[4] = self._vpn_status_text("offline")
            tags.append("status_offline")
        elif "ตรวจสอบไม่ได้" in vpn_status:
            self.vpn_indicator_states[item] = "unknown"
            vals[4] = self._vpn_status_text("unknown")
            tags.append("status_unknown")
        else:
            self.vpn_indicator_states.pop(item, None)
            vals[4] = vpn_status
            tags.append("status_unknown")
        vals[5] = sync_status
        self.tree.item(item, values=vals, tags=tuple(tags))
        # โหมดประหยัดทรัพยากร: ไม่มีวงจรกะพริบ VPN อีกต่อไป (สถานะคงที่ อ่านชัดเท่าเดิม)

    def _vpn_status_text(self, state):
        # คงรูปเดิมเสมอ ไม่สลับ 🟢/⚪ ตามเวลา (เลิกกะพริบ)
        if state == "online":
            return "🟢 ออนไลน์"
        if state == "offline":
            return "🔴 ออฟไลน์"
        return "⚪ ตรวจสอบไม่ได้"

    def _on_tree_yscroll(self, first, last):
        self.vsb.set(first, last)

    def _on_tree_scroll(self, *args):
        self.tree.yview(*args)

    def _blink_vpn_indicators(self):
        # โหมดประหยัดทรัพยากร: เลิกกะพริบสถานะ VPN ถาวร — ฟังก์ชันนี้คงไว้กัน
        # reference เก่าเรียกใช้ แต่จะไม่ตั้งเวลา after() วนซ้ำอีก และสถานะเป็นค่าคงที่
        self.vpn_blink_job = None
        self.vpn_blink_phase = False
        return

    def _toggle_all_selection(self):
        all_selected = all(h.get("selected", False) for h in self.config.get("hospitals", []))
        new_val = not all_selected
        updated_config = copy.deepcopy(self.config)
        for h in updated_config.get("hospitals", []):
            h["selected"] = new_val
        if not save_config(updated_config):
            messagebox.showerror(
                "บันทึกไม่สำเร็จ",
                "ไม่สามารถบันทึกสถานะการเลือก รพ.สต. ลง config.json ได้",
                parent=self.root
            )
            return
        self.config.clear()
        self.config.update(updated_config)
        self._load_hospitals_to_tree()

    def _on_tree_click(self, event):
        region = self.tree.identify_region(event.x, event.y)
        if region == "cell":
            column = self.tree.identify_column(event.x)
            if column == "#1":
                item = self.tree.identify_row(event.y)
                if item:
                    code = self.tree.item(item, "tags")[0]
                    updated_config = copy.deepcopy(self.config)
                    for h in updated_config.get("hospitals", []):
                        if h.get("code") == code:
                            h["selected"] = not h.get("selected", False)
                            break
                    if not save_config(updated_config):
                        messagebox.showerror(
                            "บันทึกไม่สำเร็จ",
                            "ไม่สามารถบันทึกสถานะการเลือก รพ.สต. ลง config.json ได้",
                            parent=self.root
                        )
                        return
                    self.config.clear()
                    self.config.update(updated_config)
                    self._load_hospitals_to_tree()

    def _update_auto_status_label(self):
        sched = self.config.get("schedule", {})
        if sched.get("enabled", False):
            times = ", ".join(sched.get("sync_times", []))
            scope = normalize_sync_options(
                self.config.get("sync_options", {})
            )["hospital_scope"]
            mode_txt = "เฉพาะที่ติ๊กเลือก" if scope == "selected_only" else "ทุก รพ.สต."
            self.lbl_auto_status.config(
                text=f"สถานะ Auto: เปิดใช้งาน | เวลา: {times} | โหมด: {mode_txt}"
            )
        else:
            self.lbl_auto_status.config(text="สถานะ Auto: ยังไม่เปิดใช้งาน")

    def _toggle_windows_startup(self):
        enabled = self.start_with_windows_var.get()
        previous = self.start_with_windows
        try:
            _set_windows_startup(enabled)
        except OSError as e:
            self.start_with_windows_var.set(previous)
            messagebox.showerror("ตั้งค่าเริ่มพร้อม Windows ไม่สำเร็จ", str(e))
            return

        self.config["start_with_windows"] = enabled
        if not save_config(self.config):
            self.config["start_with_windows"] = previous
            self.start_with_windows_var.set(previous)
            try:
                _set_windows_startup(previous)
            except OSError as e:
                log_error(f"ไม่สามารถคืนค่าสถานะ Windows Startup ได้: {e}")
                messagebox.showerror(
                    "บันทึกการตั้งค่าไม่สำเร็จ",
                    f"บันทึก config.json ไม่สำเร็จ และคืนค่าสถานะ Startup ไม่ได้:\n{e}"
                )
                return
            messagebox.showerror("บันทึกการตั้งค่าไม่สำเร็จ", "ไม่สามารถบันทึก config.json ได้")
            return

        self.start_with_windows = enabled

    # =====================================================================
    # หน้าต่างจัดการ รพ.สต.
    # =====================================================================
    def _open_hospital_manager(self):
        win = ttk.Toplevel(self.root)
        win.title("จัดการรายชื่อ รพ.สต.")
        win.geometry("900x700")
        win.transient(self.root)
        win.grab_set()

        frm = ttk.Frame(win, padding=10)

        cols = ("code", "name", "ip", "port", "selected")
        tree = ttk.Treeview(frm, columns=cols, show="headings", selectmode="browse")
        tree.heading("code", text="รหัส")
        tree.heading("name", text="ชื่อสถานพยาบาล")
        tree.heading("ip", text="Radmin IP")
        tree.heading("port", text="Port")
        tree.heading("selected", text="เลือก")
        tree.column("code", width=70, anchor="center")
        tree.column("name", width=220, anchor="w")
        tree.column("ip", width=120, anchor="center")
        tree.column("port", width=70, anchor="center")
        tree.column("selected", width=60, anchor="center")

        def refresh_tree():
            for item in tree.get_children():
                tree.delete(item)
            for h in self.config.get("hospitals", []):
                tree.insert("", tk.END, values=(
                    h.get("code", ""), h.get("name", ""), h.get("ip", ""),
                    h.get("port", 3333),
                    "✓" if h.get("selected", False) else "✗"
                ))

        refresh_tree()
        tree.pack(side=tk.LEFT, fill=tk.BOTH, expand=True)
        vsb = ttk.Scrollbar(frm, orient="vertical", command=tree.yview)
        tree.configure(yscrollcommand=vsb.set)
        vsb.pack(side=tk.RIGHT, fill=tk.Y)

        form = ttk.LabelFrame(win, text="เพิ่ม / แก้ไข รพ.สต.", padding=10)
        form.pack(side=tk.BOTTOM, fill=tk.X, padx=10, pady=2)
        frm.pack(side=tk.TOP, fill=tk.BOTH, expand=True)
        form.columnconfigure(0, weight=1)

        hospital_frame = ttk.LabelFrame(form, text="ข้อมูล รพ.สต.", padding=6)
        hospital_frame.grid(row=0, column=0, sticky=tk.EW, padx=3, pady=1)
        for column in (1, 3):
            hospital_frame.columnconfigure(column, weight=1)

        ttk.Label(hospital_frame, text="รหัส:").grid(
            row=0, column=0, sticky=tk.W, padx=4, pady=1
        )
        ent_code = ttk.Entry(hospital_frame, width=10)
        ent_code.grid(row=0, column=1, padx=4, pady=1, sticky=tk.EW, ipady=Spacing.XXS)

        ttk.Label(hospital_frame, text="ชื่อสถานพยาบาล:").grid(
            row=0, column=2, sticky=tk.W, padx=4, pady=1
        )
        ent_name = ttk.Entry(hospital_frame, width=36)
        ent_name.grid(row=0, column=3, padx=4, pady=1, sticky=tk.EW, ipady=Spacing.XXS)

        ttk.Label(hospital_frame, text="IP (VPN):").grid(
            row=1, column=0, sticky=tk.W, padx=4, pady=1
        )
        ent_ip = ttk.Entry(hospital_frame, width=20)
        ent_ip.grid(row=1, column=1, padx=4, pady=1, sticky=tk.EW, ipady=Spacing.XXS)

        ttk.Label(hospital_frame, text="Port JHCIS:").grid(
            row=1, column=2, sticky=tk.W, padx=4, pady=1
        )
        ent_port = ttk.Entry(hospital_frame, width=8)
        ent_port.insert(0, "3333")
        ent_port.grid(row=1, column=3, padx=4, pady=1, sticky=tk.W, ipady=Spacing.XXS)

        jhcis_default = self.config.get("jhcis_default", {})
        database_frame = ttk.LabelFrame(
            form, text="การเชื่อมต่อฐานข้อมูล JHCIS", padding=6
        )
        database_frame.grid(row=1, column=0, sticky=tk.EW, padx=3, pady=1)
        for column in (1, 3):
            database_frame.columnconfigure(column, weight=1)

        ttk.Label(database_frame, text="ชื่อฐานข้อมูล:").grid(
            row=0, column=0, sticky=tk.W, padx=4, pady=1
        )
        ent_database = ttk.Entry(database_frame, width=24)
        ent_database.insert(0, str(jhcis_default.get("database", "jhcisdb")))
        ent_database.grid(row=0, column=1, padx=4, pady=1, sticky=tk.EW, ipady=Spacing.XXS)

        ttk.Label(database_frame, text="User:").grid(
            row=0, column=2, sticky=tk.W, padx=4, pady=1
        )
        ent_user = ttk.Entry(database_frame, width=20)
        ent_user.insert(0, str(jhcis_default.get("user", "")))
        ent_user.grid(row=0, column=3, padx=4, pady=1, sticky=tk.EW, ipady=Spacing.XXS)

        ttk.Label(database_frame, text="Password:").grid(
            row=1, column=0, sticky=tk.W, padx=4, pady=1
        )
        ent_password = ttk.Entry(database_frame, width=24, show="*")
        ent_password.insert(0, str(jhcis_default.get("password", "")))
        ent_password.grid(row=1, column=1, padx=4, pady=1, sticky=tk.EW, ipady=Spacing.XXS)

        var_sel = tk.BooleanVar(value=True)
        chk_sel = ttk.Checkbutton(
            form, text="เลือก รพ.สต. นี้สำหรับการซิงค์", variable=var_sel
        )
        chk_sel.grid(row=2, column=0, sticky=tk.W, padx=5, pady=2)

        btn_frame = ttk.Frame(form)
        btn_frame.grid(row=3, column=0, sticky=tk.EW, pady=4)

        # ตัวแปรเก็บรหัสที่กำลังแก้ไขอยู่ (ใช้แทน ent_code.cget("data_edit") ที่ใช้ไม่ได้กับ ttk.Entry)
        editing_code = {"value": ""}

        def save_hospital():
            code = ent_code.get().strip()
            name = ent_name.get().strip()
            ip = ent_ip.get().strip()
            database = ent_database.get().strip()
            user = ent_user.get().strip()
            password = ent_password.get()
            try:
                port = int(ent_port.get().strip() or 3333)
            except ValueError:
                messagebox.showwarning("Port ไม่ถูกต้อง", "กรุณากรอก Port เป็นตัวเลข")
                return
            if not 1 <= port <= 65535:
                messagebox.showwarning(
                    "Port ไม่ถูกต้อง", "Port ต้องอยู่ระหว่าง 1 ถึง 65535"
                )
                return
            if not code or not name or not ip or not database or not user:
                messagebox.showwarning(
                    "ข้อมูลไม่ครบ",
                    "กรุณากรอกรหัส ชื่อ IP ชื่อฐานข้อมูล และ User ให้ครบถ้วน"
                )
                return
            edit_code = editing_code["value"]
            hospitals = self.config.setdefault("hospitals", [])
            for h in hospitals:
                hospital_code = str(h.get("code", "")).strip()
                if hospital_code == code and hospital_code != edit_code:
                    messagebox.showwarning("คำเตือน", f"รหัส {code} มีอยู่ในระบบแล้ว")
                    return
            hospital = {
                "code": code, "name": name, "ip": ip, "database": database,
                "port": port, "user": user, "password": password,
                "selected": var_sel.get()
            }
            edit_index = None
            if edit_code:
                for i, h in enumerate(hospitals):
                    if str(h.get("code", "")).strip() == edit_code:
                        edit_index = i
                        break
                if edit_index is None:
                    messagebox.showerror("บันทึกไม่สำเร็จ", f"ไม่พบ รพ.สต. รหัส {edit_code} ที่กำลังแก้ไข")
                    return
                previous_hospital = hospitals[edit_index]
                updated_hospital = dict(previous_hospital)
                updated_hospital.update(hospital)
                hospitals[edit_index] = updated_hospital
            else:
                previous_hospital = None
                hospitals.append(hospital)
            if not save_config(self.config):
                if edit_index is None:
                    hospitals.pop()
                else:
                    hospitals[edit_index] = previous_hospital
                messagebox.showerror("บันทึกไม่สำเร็จ", "ไม่สามารถบันทึก config.json ได้ กรุณาตรวจสอบสิทธิ์การเขียนไฟล์")
                return
            editing_code["value"] = ""
            refresh_tree()
            self._load_hospitals_to_tree()
            ent_code.delete(0, tk.END)
            ent_name.delete(0, tk.END)
            ent_ip.delete(0, tk.END)
            ent_port.delete(0, tk.END)
            ent_port.insert(0, "3333")
            ent_database.delete(0, tk.END)
            ent_database.insert(
                0, str(self.config.get("jhcis_default", {}).get("database", "jhcisdb"))
            )
            ent_user.delete(0, tk.END)
            ent_user.insert(0, str(self.config.get("jhcis_default", {}).get("user", "")))
            ent_password.delete(0, tk.END)
            ent_password.insert(
                0, str(self.config.get("jhcis_default", {}).get("password", ""))
            )
            var_sel.set(True)

        def delete_hospital():
            item = tree.focus()
            if not item:
                messagebox.showwarning("คำเตือน", "กรุณาเลือกรายการที่ต้องการลบ")
                return
            code = tree.item(item, "values")[0]
            if messagebox.askyesno("ยืนยัน", f"ลบ รพ.สต. รหัส {code} หรือไม่?"):
                updated_config = copy.deepcopy(self.config)
                updated_config["hospitals"] = [
                    hospital for hospital in updated_config.get("hospitals", [])
                    if hospital.get("code") != code
                ]
                if not save_config(updated_config):
                    messagebox.showerror(
                        "บันทึกไม่สำเร็จ",
                        "ไม่สามารถบันทึกการลบ รพ.สต. ลง config.json ได้",
                        parent=win
                    )
                    return
                self.config.clear()
                self.config.update(updated_config)
                refresh_tree()
                self._load_hospitals_to_tree()

        def populate_hospital_form(hospital, editing=False):
            ent_code.delete(0, tk.END)
            ent_code.insert(0, hospital.get("code", ""))
            ent_name.delete(0, tk.END)
            ent_name.insert(0, hospital.get("name", ""))
            ent_ip.delete(0, tk.END)
            ent_ip.insert(0, hospital.get("ip", ""))
            ent_port.delete(0, tk.END)
            ent_port.insert(0, str(hospital.get("port", 3333)))
            jhcis_default = self.config.get("jhcis_default", {})
            ent_database.delete(0, tk.END)
            ent_database.insert(
                0,
                str(hospital.get("database") or jhcis_default.get("database", "jhcisdb"))
            )
            ent_user.delete(0, tk.END)
            ent_user.insert(
                0, str(hospital.get("user") or jhcis_default.get("user", ""))
            )
            ent_password.delete(0, tk.END)
            password = hospital.get(
                "password", jhcis_default.get("password", "")
            )
            ent_password.insert(0, str(password or ""))
            var_sel.set(bool(hospital.get("selected", False)))
            editing_code["value"] = (
                str(hospital.get("code", "")) if editing else ""
            )

        def on_hospital_selected(event=None, editing=False):
            selection = tree.selection()
            if not selection:
                return
            values = tree.item(selection[0], "values")
            code = str(values[0]).strip()
            hospital = next(
                (
                    hospital for hospital in self.config.get("hospitals", [])
                    if str(hospital.get("code", "")).strip() == code
                ),
                None
            )
            if hospital is None:
                log_error(f"ไม่พบข้อมูล รพ.สต. รหัส {code} ที่เลือกในหน้าต่างจัดการ")
                return
            populate_hospital_form(hospital, editing=editing)

        def edit_hospital():
            selection = tree.selection()
            if not selection:
                messagebox.showwarning("คำเตือน", "กรุณาเลือกรายการที่ต้องการแก้ไข")
                return
            on_hospital_selected(editing=True)

        def test_hospital_db():
            """ทดสอบการเชื่อมต่อฐานข้อมูลลูกข่าย (JHCIS) ของ รพ.สต. ที่เลือก"""
            item = tree.focus()
            if not item:
                messagebox.showwarning("คำเตือน", "กรุณาเลือกรายการ รพ.สต. ที่ต้องการทดสอบการเชื่อมต่อ")
                return
            vals = tree.item(item, "values")
            code = vals[0]
            name = vals[1]
            ip = vals[2]
            try:
                port = get_hospital_port({"port": vals[3]})
            except ValueError:
                messagebox.showerror(
                    "Port ไม่ถูกต้อง", "แก้ไข Port ของ รพ.สต. นี้ให้เป็นตัวเลขก่อนทดสอบ"
                )
                return

            hospital = next(
                (
                    dict(hospital) for hospital in self.config.get("hospitals", [])
                    if str(hospital.get("code", "")).strip() == str(code).strip()
                ),
                None
            )
            if hospital is None:
                messagebox.showerror(
                    "ทดสอบการเชื่อมต่อ",
                    f"ไม่พบการตั้งค่าของ รพ.สต. รหัส {code}",
                    parent=win
                )
                return
            hospital.update({"ip": ip, "port": port, "code": code, "name": name})
            jd = self.config.get("jhcis_default", {})

            def _test():
                try:
                    # ขั้นที่ 1: เช็กพอร์ต VPN
                    vpn_ok = check_vpn_port(ip, port, timeout=3)
                    if not vpn_ok:
                        self.root.after(0, lambda: messagebox.showerror(
                            "ทดสอบการเชื่อมต่อฐานข้อมูลลูกข่าย",
                            f"รพ.สต. {name} (รหัส: {code})\nIP: {ip}:{port}\n\n"
                            f"❌ ไม่สามารถเชื่อมต่อพอร์ต VPN ({port}) ได้\n"
                            f"กรุณาตรวจสอบว่า Radmin VPN เชื่อมต่ออยู่และ IP ถูกต้อง"
                        ))
                        return

                    # ขั้นที่ 2: ลองเชื่อมต่อฐานข้อมูล MySQL
                    conn = get_jhcis_connection(hospital, jd)
                    conn.close()

                    self.root.after(0, lambda: messagebox.showinfo(
                        "ทดสอบการเชื่อมต่อฐานข้อมูลลูกข่าย",
                        f"รพ.สต. {name} (รหัส: {code})\nIP: {ip}:{port}\n\n"
                        f"✅ เชื่อมต่อฐานข้อมูลลูกข่ายสำเร็จแล้ว"
                    ))
                    log_info(f"[Test DB] รพ.สต. {code} {name} ({ip}:{port}) - เชื่อมต่อสำเร็จ")

                except Error as e:
                    self.root.after(0, lambda: messagebox.showerror(
                        "ทดสอบการเชื่อมต่อฐานข้อมูลลูกข่าย",
                        f"รพ.สต. {name} (รหัส: {code})\nIP: {ip}:{port}\n\n"
                        f"⚠️ เชื่อมต่อพอร์ต VPN ได้ แต่เชื่อมต่อฐานข้อมูลไม่สำเร็จ:\n{str(e)}"
                    ))
                    log_error(f"[Test DB] รพ.สต. {code} {name} ({ip}:{port}) - Database Error: {str(e)}")
                except Exception as e:
                    self.root.after(0, lambda: messagebox.showerror(
                        "ทดสอบการเชื่อมต่อฐานข้อมูลลูกข่าย",
                        f"รพ.สต. {name} (รหัส: {code})\nIP: {ip}:{port}\n\n"
                        f"❌ เกิดข้อผิดพลาด:\n{str(e)}"
                    ))
                    log_error(f"[Test DB] รพ.สต. {code} {name} ({ip}:{port}) - Exception: {str(e)}")

            threading.Thread(target=_test, daemon=True).start()

        tree.bind("<<TreeviewSelect>>", on_hospital_selected)
        create_primary_button(btn_frame, text=f"{Icons.SAVE} บันทึก", command=save_hospital).pack(side=tk.LEFT, padx=Spacing.SM)
        create_secondary_button(btn_frame, text=f"{Icons.EDIT} แก้ไข", command=edit_hospital).pack(side=tk.LEFT, padx=Spacing.SM)
        create_danger_button(btn_frame, text=f"{Icons.DELETE} ลบ", command=delete_hospital).pack(side=tk.LEFT, padx=Spacing.SM)
        create_secondary_button(btn_frame, text=f"{Icons.VPN} ทดสอบเชื่อมต่อ DB", command=test_hospital_db).pack(side=tk.LEFT, padx=Spacing.SM)
        create_ghost_button(btn_frame, text=f"{Icons.CLOSE} ปิด", command=win.destroy).pack(side=tk.RIGHT, padx=Spacing.SM)

        for entry in (ent_code, ent_name, ent_ip, ent_port, ent_database, ent_user, ent_password):
            entry.bind("<Return>", lambda _event: save_hospital())
        win.wait_window(win)

    def _open_district_sync(self):
        if self.district_sync_window is not None and self.district_sync_window.exists():
            self.district_sync_window.show()
            return
        self.district_sync_window = DistrictSyncWindow(self)

    def _collect_hostatom_db_settings(self):
        hostatom_db = {
            "host": self.entry_hostatom_host.get().strip(),
            "database": self.entry_hostatom_db.get().strip(),
            "user": self.entry_hostatom_user.get().strip(),
            "password": self.entry_hostatom_pass.get().strip(),
        }
        try:
            hostatom_db["port"] = int(self.entry_hostatom_port.get().strip() or 3306)
            hostatom_db["batch_size"] = int(
                self.entry_hostatom_batch_size.get().strip() or 500
            )
        except ValueError as error:
            raise ValueError("Port และ Batch Size ต้องเป็นตัวเลข") from error
        if not 1 <= hostatom_db["port"] <= 65535:
            raise ValueError("Port ต้องอยู่ระหว่าง 1 ถึง 65535")
        if hostatom_db["batch_size"] <= 0:
            raise ValueError("Batch Size ต้องมากกว่า 0")
        if not hostatom_db["host"] or not hostatom_db["database"] or not hostatom_db["user"]:
            raise ValueError("กรุณากรอก Host, Database และ User ให้ครบ")
        return hostatom_db

    def _save_hostatom_db_settings(self):
        try:
            hostatom_db = self._collect_hostatom_db_settings()
        except ValueError as error:
            messagebox.showerror("ค่าตั้งค่าไม่ถูกต้อง", str(error), parent=self.root)
            return

        updated_config = dict(self.config)
        updated_config["hostatom_db"] = hostatom_db
        if not save_config(updated_config):
            messagebox.showerror(
                "บันทึกไม่สำเร็จ",
                "ไม่สามารถบันทึกการตั้งค่า Host DB ลง config.json ได้",
                parent=self.root
            )
            return

        database_changed = self.config.get("hostatom_db") != hostatom_db
        self.config.clear()
        self.config.update(updated_config)
        if database_changed:
            self._clear_mapping_comparison()
        self.hostatom_db_status_var.set("บันทึกการตั้งค่า Host DB แล้ว")
        self._check_database_connections_automatically()
        self.toast_manager.show("บันทึกการตั้งค่า Host DB แล้ว", "success")

    def _test_hostatom_database(self):
        try:
            hostatom_db = self._collect_hostatom_db_settings()
        except ValueError as error:
            messagebox.showerror("ค่าตั้งค่าไม่ถูกต้อง", str(error), parent=self.root)
            return

        self.btn_test_hostatom_db.configure(state=tk.DISABLED)
        self.hostatom_db_status_var.set("กำลังทดสอบการเชื่อมต่อ...")

        def _test():
            try:
                success, result_message = test_hostatom_connection(hostatom_db)
            except Exception as error:
                success, result_message = False, str(error)
            try:
                self.root.after(
                    0, self._finish_hostatom_db_test, success, result_message
                )
            except (tk.TclError, RuntimeError):
                pass

        threading.Thread(target=_test, daemon=True).start()

    def _finish_hostatom_db_test(self, success, result_message):
        self.btn_test_hostatom_db.configure(state=tk.NORMAL)
        if not hasattr(self, "_db_conn_state"):
            self._db_conn_state = {"district": None, "cloud": None}
        self._db_conn_state["cloud"] = bool(success)
        self._paint_db_conn_button("district_to_cloud")
        self.hostatom_db_status_var.set(
            "เชื่อมต่อ Cloud DB สำเร็จ" if success
            else "ทดสอบการเชื่อมต่อไม่สำเร็จ"
        )
        if success:
            self.toast_manager.show("เชื่อมต่อ Cloud DB สำเร็จ", "success")
        else:
            log_error(f"[Host DB Test] {result_message}")
            messagebox.showerror(
                "ทดสอบ Cloud DB ไม่สำเร็จ", result_message, parent=self.root
            )

    # =====================================================================
    # หน้าตั้งค่าแจ้งเตือน (Telegram / LINE)
    # =====================================================================
    def _test_notification_async(self, window, button, telegram, line):
        if not telegram and not line:
            messagebox.showwarning(
                "คำเตือน", "กรุณาเปิดใช้งานและกรอกข้อมูลอย่างน้อย 1 ช่องทาง",
                parent=window,
            )
            return

        results_queue = queue.Queue()
        button.configure(state=tk.DISABLED)

        def worker():
            try:
                from notifier import send_telegram_message, send_line_message
                msg = "🔔 ทดสอบการแจ้งเตือนจาก SAHARose Sync Master\nระบบทำงานปกติดีครับ"
                results = []
                if telegram:
                    ok, message = send_telegram_message(*telegram, msg)
                    results.append(f"Telegram: {'สำเร็จ' if ok else 'ล้มเหลว'} ({message})")
                if line:
                    ok, message = send_line_message(*line, msg)
                    results.append(f"LINE: {'สำเร็จ' if ok else 'ล้มเหลว'} ({message})")
                results_queue.put((results, None))
            except Exception as error:
                results_queue.put((None, error))

        def poll():
            try:
                results, error = results_queue.get_nowait()
            except queue.Empty:
                window.after(100, poll)
                return
            button.configure(state=tk.NORMAL)
            if error is not None:
                log_error(f"ทดสอบการแจ้งเตือนล้มเหลว: {type(error).__name__}")
                messagebox.showerror(
                    "ทดสอบไม่สำเร็จ",
                    f"เกิดข้อผิดพลาดในการทดสอบ ({type(error).__name__})",
                    parent=window,
                )
            else:
                messagebox.showinfo("ผลการทดสอบ", "\n".join(results), parent=window)

        try:
            threading.Thread(target=worker, daemon=True).start()
        except RuntimeError as error:
            button.configure(state=tk.NORMAL)
            log_error(f"เริ่มเธรดทดสอบการแจ้งเตือนไม่สำเร็จ: {error}")
            messagebox.showerror("ทดสอบไม่สำเร็จ", str(error), parent=window)
            return
        window.after(100, poll)

    def _open_notification_settings(self):
        win = ttk.Toplevel(self.root)
        win.title("ตั้งค่าแจ้งเตือน")
        win.geometry("500x420")
        win.transient(self.root)
        win.grab_set()

        btn_frame = ttk.Frame(win, padding=(15, 5))
        btn_frame.pack(side=tk.BOTTOM, fill=tk.X)
        frm = ttk.ScrollableFrame(win, padding=15)
        frm.pack(fill=tk.BOTH, expand=True)

        notif = self.config.get("notification", {})

        ttk.Label(frm, text="Telegram Bot", font=FONTS["H3"]).pack(anchor=tk.W, pady=(5, 0))
        var_tg = tk.BooleanVar(value=notif.get("telegram_enabled", False))
        ttk.Checkbutton(frm, text="เปิดใช้งาน Telegram", variable=var_tg).pack(anchor=tk.W)

        ttk.Label(frm, text="Bot Token:").pack(anchor=tk.W, pady=(2, 0))
        ent_tg_token = ttk.Entry(frm, width=50)
        ent_tg_token.insert(0, notif.get("telegram_bot_token", ""))
        ent_tg_token.pack(fill=tk.X, pady=1, ipady=Spacing.XXS)

        ttk.Label(frm, text="Chat ID:").pack(anchor=tk.W, pady=(2, 0))
        ent_tg_chat = ttk.Entry(frm, width=30)
        ent_tg_chat.insert(0, notif.get("telegram_chat_id", ""))
        ent_tg_chat.pack(fill=tk.X, pady=1, ipady=Spacing.XXS)

        ttk.Separator(frm, orient="horizontal").pack(fill=tk.X, pady=5)

        ttk.Label(frm, text="LINE Messaging API", font=FONTS["H3"]).pack(anchor=tk.W, pady=(5, 0))
        var_line = tk.BooleanVar(value=notif.get("line_enabled", False))
        ttk.Checkbutton(frm, text="เปิดใช้งาน LINE", variable=var_line).pack(anchor=tk.W)

        ttk.Label(frm, text="Channel Token:").pack(anchor=tk.W, pady=(2, 0))
        ent_line_tok = ttk.Entry(frm, width=50)
        ent_line_tok.insert(0, notif.get("line_channel_token", ""))
        ent_line_tok.pack(fill=tk.X, pady=1, ipady=Spacing.XXS)

        ttk.Label(frm, text="User ID:").pack(anchor=tk.W, pady=(2, 0))
        ent_line_user = ttk.Entry(frm, width=30)
        ent_line_user.insert(0, notif.get("line_user_id", ""))
        ent_line_user.pack(fill=tk.X, pady=1, ipady=Spacing.XXS)

        def save_notif():
            updated_config = copy.deepcopy(self.config)
            updated_config["notification"] = {
                "telegram_enabled": var_tg.get(),
                "telegram_bot_token": ent_tg_token.get().strip(),
                "telegram_chat_id": ent_tg_chat.get().strip(),
                "line_enabled": var_line.get(),
                "line_channel_token": ent_line_tok.get().strip(),
                "line_user_id": ent_line_user.get().strip()
            }
            if not save_config(updated_config):
                messagebox.showerror(
                    "บันทึกไม่สำเร็จ",
                    "ไม่สามารถบันทึกการตั้งค่าการแจ้งเตือนลง config.json ได้",
                    parent=win
                )
                return
            self.config.clear()
            self.config.update(updated_config)
            self.toast_manager.show("บันทึกการตั้งค่าการแจ้งเตือนแล้ว", "success")
            win.destroy()

        def test_notif():
            tg_token, tg_chat = ent_tg_token.get().strip(), ent_tg_chat.get().strip()
            line_token, line_user = ent_line_tok.get().strip(), ent_line_user.get().strip()
            telegram = (tg_token, tg_chat) if var_tg.get() and tg_token and tg_chat else None
            line = (line_token, line_user) if var_line.get() and line_token and line_user else None
            self._test_notification_async(win, btn_test_notif, telegram, line)

        btn_test_notif = create_secondary_button(
            btn_frame, text=f"{Icons.BELL} ทดสอบส่งข้อความ", command=test_notif
        )
        btn_test_notif.pack(side=tk.LEFT, padx=Spacing.SM)
        create_primary_button(btn_frame, text=f"{Icons.SAVE} บันทึก", command=save_notif).pack(side=tk.LEFT, padx=Spacing.SM)
        create_ghost_button(btn_frame, text=f"{Icons.CLOSE} ยกเลิก", command=win.destroy).pack(side=tk.RIGHT, padx=Spacing.SM)

        for entry in (ent_tg_token, ent_tg_chat, ent_line_tok, ent_line_user):
            entry.bind("<Return>", lambda _event: save_notif())
        win.wait_window(win)

    # =====================================================================
    # ตั้งค่าฐานข้อมูลอำเภอ
    # =====================================================================
    def _get_saved_district_db_settings(self):
        entered_settings = self._collect_district_db_settings()
        saved_settings = get_district_db_config(load_config())
        saved_settings = {
            "host": str(saved_settings.get("host", "")).strip(),
            "port": int(saved_settings["port"]),
            "database": str(saved_settings.get("database", "")).strip(),
            "user": str(saved_settings.get("user", "")).strip(),
            "password": str(saved_settings.get("password", "")).strip(),
        }
        if entered_settings != saved_settings:
            raise ValueError(
                "ค่าบนหน้าจอยังไม่ตรงกับ district_db ใน config.json "
                "กรุณาบันทึกการตั้งค่าก่อนทดสอบเชื่อมต่อ"
            )
        return saved_settings

    def _collect_district_db_settings(self):
        district_db = {
            "host": self.entry_district_host.get().strip(),
            "database": self.entry_district_db.get().strip(),
            "user": self.entry_district_user.get().strip(),
            "password": self.entry_district_pass.get().strip(),
        }
        try:
            district_db["port"] = int(self.entry_district_port.get().strip())
        except ValueError as error:
            raise ValueError("Port ต้องเป็นตัวเลข") from error
        if not 1 <= district_db["port"] <= 65535:
            raise ValueError("Port ต้องอยู่ระหว่าง 1 ถึง 65535")
        if not district_db["host"] or not district_db["database"] or not district_db["user"]:
            raise ValueError("กรุณากรอก Host, Database และ User ให้ครบ")
        return district_db

    def _save_district_db_settings(self):
        try:
            district_db = self._collect_district_db_settings()
        except ValueError as error:
            messagebox.showerror("ค่าตั้งค่าไม่ถูกต้อง", str(error), parent=self.root)
            return

        updated_config = dict(self.config)
        updated_config["district_db"] = district_db
        if not save_config(updated_config):
            messagebox.showerror(
                "บันทึกไม่สำเร็จ",
                "ไม่สามารถบันทึกการตั้งค่าฐานข้อมูลอำเภอลง config.json ได้",
                parent=self.root
            )
            return

        database_changed = self.config.get("district_db") != district_db
        self.config.clear()
        self.config.update(updated_config)
        if database_changed:
            self._clear_mapping_comparison()
        self.district_db_status_var.set("บันทึกการตั้งค่าฐานข้อมูลอำเภอแล้ว")
        self._check_database_connections_automatically()
        self.toast_manager.show("บันทึกการตั้งค่าฐานข้อมูลอำเภอแล้ว", "success")

    def _test_district_database(self):
        try:
            district_db = self._get_saved_district_db_settings()
        except (TypeError, ValueError) as error:
            messagebox.showerror("ค่าตั้งค่าไม่ถูกต้อง", str(error), parent=self.root)
            return

        self.btn_test_district_db.configure(state=tk.DISABLED)
        self.district_db_status_var.set("กำลังทดสอบการเชื่อมต่อ...")

        def _test():
            success, result_message = test_district_connection(district_db)
            try:
                self.root.after(
                    0, self._finish_district_db_test, success, result_message
                )
            except (tk.TclError, RuntimeError):
                pass

        threading.Thread(target=_test, daemon=True).start()

    def _finish_district_db_test(self, success, result_message):
        self.btn_test_district_db.configure(state=tk.NORMAL)
        if not hasattr(self, "_db_conn_state"):
            self._db_conn_state = {"district": None, "cloud": None}
        self._db_conn_state["district"] = bool(success)
        self._paint_db_conn_button("jhcis_to_district")
        self.district_db_status_var.set(
            "เชื่อมต่อฐานข้อมูลอำเภอสำเร็จ" if success
            else "ทดสอบการเชื่อมต่อไม่สำเร็จ"
        )
        if success:
            self.toast_manager.show("เชื่อมต่อฐานข้อมูลอำเภอสำเร็จ", "success")
        else:
            log_error(f"[District DB Test] {result_message}")
            messagebox.showerror(
                "ทดสอบฐานข้อมูลอำเภอไม่สำเร็จ",
                result_message,
                parent=self.root
            )

    def _check_database_connections_automatically(self):
        if self.database_status_check_running:
            return

        checks = []
        for label, variable, collect_settings, test_connection in (
            (
                "ฐานข้อมูลอำเภอ",
                self.district_db_status_var,
                self._get_saved_district_db_settings,
                test_district_connection,
            ),
            (
                "Cloud DB",
                self.hostatom_db_status_var,
                self._collect_hostatom_db_settings,
                test_district_sync_hostatom_connection,
            ),
        ):
            try:
                settings = collect_settings()
                settings_error = None
            except ValueError as error:
                settings = None
                settings_error = str(error)
            checks.append((label, variable, settings, settings_error, test_connection))

        self.database_status_check_running = True
        self.btn_test_district_db.configure(state=tk.DISABLED)
        self.btn_test_hostatom_db.configure(state=tk.DISABLED)
        for _, variable, _, _, _ in checks:
            variable.set("กำลังตรวจสอบการเชื่อมต่อ...")

        def _check():
            results = []
            for label, _, settings, settings_error, test_connection in checks:
                if settings_error is not None:
                    results.append((False, settings_error, True))
                    log_error(f"[{label} Auto Check] {settings_error}")
                    continue
                try:
                    success, result_message = test_connection(settings)
                except Exception as error:
                    success, result_message = False, str(error)
                if not success:
                    log_error(f"[{label} Auto Check] {result_message}")
                results.append((success, result_message, False))
            try:
                self.root.after(0, self._finish_automatic_database_check, results)
            except (tk.TclError, RuntimeError):
                pass

        try:
            threading.Thread(target=_check, daemon=True).start()
        except RuntimeError as error:
            self.database_status_check_running = False
            self.btn_test_district_db.configure(state=tk.NORMAL)
            self.btn_test_hostatom_db.configure(state=tk.NORMAL)
            message = f"เริ่มตรวจสอบการเชื่อมต่อไม่สำเร็จ: {error}"
            self.district_db_status_var.set(message)
            self.hostatom_db_status_var.set(message)
            if not hasattr(self, "_db_conn_state"):
                self._db_conn_state = {"district": None, "cloud": None}
            self._db_conn_state["district"] = False
            self._db_conn_state["cloud"] = False
            self._paint_all_db_conn_buttons()
            log_error(f"[Database Auto Check] {error}")

    def _finish_automatic_database_check(self, results):
        self.database_status_check_running = False
        self.btn_test_district_db.configure(state=tk.NORMAL)
        self.btn_test_hostatom_db.configure(state=tk.NORMAL)
        checked_at = datetime.now().strftime("%H:%M:%S")
        status_vars = (self.district_db_status_var, self.hostatom_db_status_var)
        if not hasattr(self, "_db_conn_state"):
            self._db_conn_state = {"district": None, "cloud": None}
        _conn_keys = ("district", "cloud")
        for variable, (success, _, invalid_settings), _key in zip(status_vars, results, _conn_keys):
            self._db_conn_state[_key] = bool(success)
            if success:
                status = f"🟢 เชื่อมต่อสำเร็จ · ตรวจล่าสุด {checked_at}"
            elif invalid_settings:
                status = f"⚠️ กรุณาตรวจสอบการตั้งค่า · ตรวจล่าสุด {checked_at}"
            else:
                status = f"🔴 เชื่อมต่อไม่สำเร็จ · ตรวจล่าสุด {checked_at}"
            variable.set(status)
        self._paint_all_db_conn_buttons()

    def _schedule_database_status_refresh(self):
        # โหมดประหยัดทรัพยากร: เลิกวนรีเฟรชสถานะ DB ทุก 60 วินาทีถาวร
        # คงฟังก์ชันไว้กัน reference เก่า และยกเลิก job ที่อาจค้างอยู่เท่านั้น
        self._cancel_database_status_refresh()
        self.database_status_check_job_id = None

    def _run_scheduled_database_status_refresh(self):
        # โหมดประหยัดทรัพยากร: ไม่ตรวจ DB และไม่ตั้งเวลารอบถัดไปอีก
        self.database_status_check_job_id = None
        return

    def _cancel_database_status_refresh(self):
        if self.database_status_check_job_id is None:
            return
        try:
            self.root.after_cancel(self.database_status_check_job_id)
        except (tk.TclError, RuntimeError):
            pass
        self.database_status_check_job_id = None

    # =====================================================================
    # ตัวช่วยตั้งค่าครั้งแรก: บังคับตรวจสอบการเชื่อมต่อทุกระบบ
    # =====================================================================
    def _toggle_appearance(self):
        target = "flatly" if self.theme.style.theme.mode == "dark" else "darkly"
        self._change_theme(target)

    def _on_theme_selected(self, event=None):
        self._change_theme(self.theme_var.get())

    def _refresh_theme_tree_tags(self, parent):
        if isinstance(parent, ttk.Treeview):
            parent.tag_configure("editable", foreground=Colors.TEXT_PRIMARY)
            parent.tag_configure("readonly", foreground=Colors.TEXT_MUTED)
            parent.tag_configure("inactive", foreground=Colors.TEXT_MUTED)
            # คงไฮไลต์แถว Mapping ปัจจุบันไว้หลังสลับธีม
            try:
                parent.tag_configure(
                    "current_mapping",
                    foreground=Colors.DANGER,
                    font=FONTS.get("BODY_BOLD") if isinstance(FONTS, dict) else None,
                    background=Colors.DANGER_LIGHT,
                )
            except Exception:
                pass
        for child in parent.winfo_children():
            self._refresh_theme_tree_tags(child)

    def _apply_ui_theme(self, theme):
        self.theme.set_theme(theme)
        self._setup_styles()
        self._refresh_theme_tree_tags(self.root)
        # ทาสีปุ่มสถานะเชื่อมต่อใหม่ให้เข้ากับธีมที่สลับ
        self._paint_all_db_conn_buttons()

    def _restore_ui_theme(self, theme):
        try:
            self._apply_ui_theme(theme)
        except (tk.TclError, ValueError) as error:
            log_error(f"คืนธีมเดิมไม่สำเร็จ: {error}")
            self.theme_var.set(self.theme.current_theme)
            return str(error)
        self.theme_var.set(theme)
        return None

    def _change_theme(self, target):
        previous = self.theme.current_theme
        if target == previous:
            return
        try:
            self._apply_ui_theme(target)
        except (tk.TclError, ValueError) as error:
            log_error(f"เปลี่ยนธีมไม่สำเร็จ: {error}")
            rollback_error = self._restore_ui_theme(previous)
            detail = str(error)
            if rollback_error:
                detail += f"\nคืนธีมเดิมไม่สำเร็จ: {rollback_error}"
            messagebox.showerror("เปลี่ยนธีมไม่สำเร็จ", detail, parent=self.root)
            return

        updated = dict(self.config)
        updated["ui_theme"] = target
        updated["appearance_mode"] = self.theme.style.theme.mode
        if not save_config(updated):
            rollback_error = self._restore_ui_theme(previous)
            detail = "ไม่สามารถบันทึกการตั้งค่าธีมได้ กรุณาตรวจสอบบันทึกข้อผิดพลาด"
            if rollback_error:
                detail += f"\nคืนธีมเดิมไม่สำเร็จ: {rollback_error}"
            messagebox.showerror(
                "เปลี่ยนธีมไม่สำเร็จ", detail, parent=self.root,
            )
            return
        self.config.clear()
        self.config.update(updated)
        self.theme_var.set(target)
        self.toast_manager.show(f"เปลี่ยนธีมเป็น {target} แล้ว", "info")

    def _restart_app(self):
        try:
            if getattr(sys, "frozen", False):
                command = [sys.executable]
            else:
                command = [sys.executable, os.path.abspath(__file__)]
            subprocess.Popen(command, cwd=get_app_dir())
        except Exception as error:
            log_error(f"เปิดโปรแกรมใหม่ไม่สำเร็จ: {error}")
        self._on_closing()

    def _open_first_run_setup(self):
        win = getattr(self, "_first_run_win", None)
        if win is not None:
            try:
                if win.winfo_exists():
                    win.lift()
                    win.focus_force()
                    return
            except tk.TclError:
                pass
        win = ttk.Toplevel(self.root)
        self._first_run_win = win
        win.title("เริ่มต้นใช้งาน - ตรวจสอบการเชื่อมต่อระบบ")
        win.geometry("620x480")
        win.transient(self.root)
        try:
            win.resizable(False, False)
        except tk.TclError:
            pass
        win.protocol("WM_DELETE_WINDOW", self._close_first_run_setup)
        win.lift()
        win.focus_force()

        create_title_label(win, "🚀 ยินดีต้อนรับสู่ SAHARose Sync Master").pack(
            pady=(Spacing.MD, VSpacing.XXS)
        )
        create_muted_label(
            win, text="ระบบจะตรวจสอบการเชื่อมต่อทั้งหมดโดยอัตโนมัติก่อนเริ่มใช้งาน"
        ).pack()

        self._fr_district_var = tk.StringVar(value="• ยังไม่ได้ตรวจสอบ")
        self._fr_cloud_var = tk.StringVar(value="• ยังไม่ได้ตรวจสอบ")
        self._fr_vpn_var = tk.StringVar(value="• ยังไม่ได้ตรวจสอบ")

        def _row(title, var, btn_text, btn_cmd):
            card = create_card_section(win, title=title, padding=Spacing.MD)
            card.pack(fill=tk.X, padx=Spacing.MD, pady=(VSpacing.SM, VSpacing.XXS))
            create_muted_label(card, textvariable=var, width=58).pack(
                side=tk.LEFT, fill=tk.X, expand=True
            )
            ttk.Button(card, text=btn_text, command=btn_cmd).pack(
                side=tk.RIGHT, padx=Spacing.XS
            )

        _row("1️⃣ ฐานข้อมูลอำเภอ (District MySQL)",
             self._fr_district_var, "เปิดตั้งค่า",
             lambda: self._first_run_goto_settings())
        _row("2️⃣ Cloud DB (Host DB Remote MySQL)",
             self._fr_cloud_var, "เปิดตั้งค่า",
             lambda: self._first_run_goto_settings())
        _row("3️⃣ Radmin VPN (รายชื่อ รพ.สต.)",
             self._fr_vpn_var, "จัดการ รพ.สต.",
             self._open_hospital_manager)

        self._fr_hint_var = tk.StringVar(
            value="สถานะ: 🟢 สำเร็จ · 🔴 ไม่สำเร็จ · ⚠️ ยังไม่ได้ตั้งค่า"
        )
        create_muted_label(win, textvariable=self._fr_hint_var).pack(
            anchor=tk.W, padx=Spacing.MD, pady=(VSpacing.XS, 0)
        )

        buttons = ttk.Frame(win)
        buttons.pack(fill=tk.X, padx=Spacing.MD, pady=Spacing.MD)
        create_secondary_button(
            buttons, text=f"{Icons.REFRESH} ตรวจสอบใหม่",
            command=self._run_first_run_checks
        ).pack(side=tk.LEFT, padx=Spacing.SM)
        create_ghost_button(
            buttons, text="ตั้งค่าทีหลัง",
            command=self._close_first_run_setup
        ).pack(side=tk.RIGHT, padx=Spacing.SM)
        self._fr_start_btn = create_primary_button(
            buttons, text="เริ่มใช้งาน", command=self._finish_first_run
        )
        self._fr_start_btn.pack(side=tk.RIGHT, padx=Spacing.SM)

        self._run_first_run_checks()

    def _first_run_goto_settings(self):
        try:
            self.root.deiconify()
            self.root.lift()
        except tk.TclError:
            pass
        self.content_notebook.select(self.settings_tab)
        win = getattr(self, "_first_run_win", None)
        if win is not None:
            try:
                win.lift()
            except tk.TclError:
                pass

    def _close_first_run_setup(self):
        win = getattr(self, "_first_run_win", None)
        if win is not None:
            try:
                win.destroy()
            except tk.TclError:
                pass
        self._first_run_win = None

    def _finish_first_run(self):
        district_ok = bool(getattr(self, "_fr_district_ok", False))
        cloud_ok = bool(getattr(self, "_fr_cloud_ok", False))
        if district_ok and cloud_ok:
            updated = dict(self.config)
            updated["setup_completed"] = True
            if save_config(updated):
                self.config.clear()
                self.config.update(updated)
            self.toast_manager.show("พร้อมใช้งานแล้ว · ผ่านการตรวจสอบการเชื่อมต่อ", "success")
            self._close_first_run_setup()
            return
        pending = []
        if not district_ok:
            pending.append("1️⃣ ฐานข้อมูลอำเภอ")
        if not cloud_ok:
            pending.append("2️⃣ Cloud DB (Host DB)")
        messagebox.showwarning(
            "การเชื่อมต่อยังไม่ครบ",
            "ระบบเหล่านี้ยังเชื่อมต่อไม่สำเร็จ:\n- " + "\n- ".join(pending)
            + "\n\nกรุณาเปิดตั้งค่าให้ถูกต้อง แล้วกด 'ตรวจสอบใหม่'",
            parent=getattr(self, "_first_run_win", None) or self.root,
        )

    def _run_first_run_checks(self):
        dist_var = getattr(self, "_fr_district_var", None)
        cloud_var = getattr(self, "_fr_cloud_var", None)
        vpn_var = getattr(self, "_fr_vpn_var", None)
        if dist_var is None or cloud_var is None or vpn_var is None:
            return
        for var in (dist_var, cloud_var, vpn_var):
            var.set("⏳ กำลังตรวจสอบ...")
        start_btn = getattr(self, "_fr_start_btn", None)
        if start_btn is not None:
            try:
                start_btn.configure(state=tk.DISABLED)
            except tk.TclError:
                pass

        def _check():
            # 1) District DB
            try:
                district_db = get_district_db_config(load_config())
                district_ok, district_msg = test_district_connection(district_db)
            except (ValueError, TypeError) as error:
                district_ok, district_msg = False, str(error)
            except Exception as error:
                district_ok, district_msg = False, str(error)

            # 2) Cloud DB
            try:
                hostatom_db = dict(self.config.get("hostatom_db", {}))
                cloud_ok, cloud_msg = test_district_sync_hostatom_connection(hostatom_db)
            except (ValueError, TypeError) as error:
                cloud_ok, cloud_msg = False, str(error)
            except Exception as error:
                cloud_ok, cloud_msg = False, str(error)

            # 3) VPN (parallel)
            hospitals = list(self.config.get("hospitals", []))
            online = 0

            def _vpn(host):
                if not host.get("ip"):
                    return False
                try:
                    return check_vpn_port(
                        host.get("ip"), get_hospital_port(host), timeout=1.5
                    )
                except (TypeError, ValueError, OSError):
                    return False

            try:
                from concurrent.futures import ThreadPoolExecutor, as_completed
                workers = max(1, min(8, len(hospitals)))
                with ThreadPoolExecutor(max_workers=workers) as pool:
                    futures = [pool.submit(_vpn, host) for host in hospitals]
                    for future in as_completed(futures):
                        if future.result():
                            online += 1
            except Exception:
                for host in hospitals:
                    if _vpn(host):
                        online += 1

            vpn_ok = online > 0
            vpn_msg = f"{online}/{len(hospitals)} แห่งออนไลน์"

            try:
                self.root.after(
                    0, self._finish_first_run_checks,
                    (district_ok, district_msg),
                    (cloud_ok, cloud_msg),
                    (vpn_ok, vpn_msg),
                )
            except (tk.TclError, RuntimeError):
                pass

        threading.Thread(target=_check, daemon=True).start()

    def _finish_first_run_checks(self, district, cloud, vpn):
        start_btn = getattr(self, "_fr_start_btn", None)
        if start_btn is not None:
            try:
                start_btn.configure(state=tk.NORMAL)
            except tk.TclError:
                pass
        self._fr_district_ok = bool(district[0])
        self._fr_cloud_ok = bool(cloud[0])
        self._fr_vpn_ok = bool(vpn[0])
        # ซิงค์ปุ่มสถานะเชื่อมต่อในกล่องการไหลข้อมูลให้ตรงกับผลตรวจครั้งแรก
        if not hasattr(self, "_db_conn_state"):
            self._db_conn_state = {"district": None, "cloud": None}
        self._db_conn_state["district"] = self._fr_district_ok
        self._db_conn_state["cloud"] = self._fr_cloud_ok
        self._paint_all_db_conn_buttons()
        dist_var = getattr(self, "_fr_district_var", None)
        cloud_var = getattr(self, "_fr_cloud_var", None)
        vpn_var = getattr(self, "_fr_vpn_var", None)
        if dist_var is not None:
            dist_var.set(
                ("🟢 เชื่อมต่อสำเร็จ" if district[0] else "🔴 " + district[1])
            )
        if cloud_var is not None:
            cloud_var.set(
                ("🟢 เชื่อมต่อสำเร็จ" if cloud[0] else "🔴 " + cloud[1])
            )
        if vpn_var is not None:
            vpn_var.set(("🟢 " if vpn[0] else "🔴 ") + vpn[1])
        hint = getattr(self, "_fr_hint_var", None)
        if hint is not None:
            hint.set(
                "พร้อมเริ่มใช้งาน — กด 'เริ่มใช้งาน'" if (district[0] and cloud[0])
                else "ยังมีระบบที่ยังไม่พร้อม กรุณาแก้ไขการตั้งค่าแล้วกด 'ตรวจสอบใหม่'"
            )
    # =====================================================================
    # ตรวจสอบสถานะ VPN ทั้งหมด
    # =====================================================================
    def _check_all_vpn(self):
        if self.vpn_check_running:
            return
        hospitals = [
            (h.get("code", ""), h.get("ip", ""), h.get("port", 3333))
            for h in self.config.get("hospitals", [])
        ]
        self.vpn_check_running = True
        self.btn_check_vpn.config(state=tk.DISABLED)
        self.status_var.set("กำลังตรวจสอบสถานะ VPN...")
        self._queue_process_monitor(
            f"เริ่มตรวจสอบ VPN ของสถานบริการ {len(hospitals)} แห่ง"
        )

        def _check():
            for code, ip, port_value in hospitals:
                try:
                    port = get_hospital_port({"port": port_value})
                    ok = check_vpn_port(ip, port, timeout=2)
                    status = "🟢 ออนไลน์" if ok else "🔴 ออฟไลน์"
                    self._queue_process_monitor(
                        f"[{code}] VPN {ip}:{port} {status}",
                        logging.INFO if ok else logging.WARNING,
                    )
                except (TypeError, ValueError, OSError) as error:
                    log_error(
                        f"[{code}] ตรวจสอบ VPN {ip}:{port_value} ไม่สำเร็จ: {error}"
                    )
                    status = "⚠️ ตรวจสอบไม่ได้"
                try:
                    self.root.after(
                        0,
                        lambda c=code, s=status: self._update_tree_status(c, s, "-")
                    )
                except (tk.TclError, RuntimeError):
                    return
            try:
                self.root.after(0, lambda: self._check_vpn_finished())
            except (tk.TclError, RuntimeError):
                pass

        threading.Thread(target=_check, daemon=True).start()

    def _check_vpn_finished(self):
        self.vpn_check_running = False
        self.btn_check_vpn.config(state=tk.NORMAL)
        self.status_var.set("ตรวจสอบ VPN เรียบร้อยแล้ว")
        self._queue_process_monitor("ตรวจสอบ VPN เสร็จสิ้น")
        # อัปเดตสถิติหลังตรวจสอบ VPN เสร็จ
        self._update_dashboard_stats_after_vpn_check()

    def _update_dashboard_stats_after_vpn_check(self):
        """นับสถานะ VPN จาก tree และอัปเดต dashboard stats"""
        total = 0
        online = 0
        offline = 0
        for item in self.tree.get_children():
            total += 1
            tags = self.tree.item(item, "tags")
            if "status_online" in tags:
                online += 1
            elif "status_offline" in tags:
                offline += 1
        self._update_dashboard_stats(total, online, offline)

    # =====================================================================
    # เปิดหน้าตั้งค่า Auto-Schedule
    # =====================================================================
    def _open_auto_schedule(self):
        win = ttk.Toplevel(self.root)
        win.title("ตั้งค่า Auto-Schedule")
        win.geometry("500x450")
        win.transient(self.root)
        win.grab_set()

        btn_frame = ttk.Frame(win, padding=(15, 5))
        btn_frame.pack(side=tk.BOTTOM, fill=tk.X)
        frm = ttk.ScrollableFrame(win, padding=15)
        frm.pack(fill=tk.BOTH, expand=True)

        sched = self.config.get("schedule", {})

        var_enabled = tk.BooleanVar(value=sched.get("enabled", False))
        ttk.Checkbutton(frm, text="เปิดใช้งานการซิงค์อัตโนมัติ (Auto-Sync)", variable=var_enabled).pack(anchor=tk.W, pady=(0, 5))

        ttk.Label(frm, text="ช่วงเวลาซิงค์ (HH:MM) - เพิ่มได้หลายรอบ:").pack(anchor=tk.W)

        list_times = ttk.Listbox(frm, height=6, width=20, font=FONTS["BODY"])
        list_times.pack(fill=tk.X, pady=1)
        for t in sched.get("sync_times", ["12:00", "16:30"]):
            list_times.insert(tk.END, t)

        time_btn_frame = ttk.Frame(frm)
        time_btn_frame.pack(fill=tk.X, pady=2)

        ent_new_time = ttk.Entry(time_btn_frame, width=10)
        ent_new_time.pack(side=tk.LEFT, padx=2, ipady=Spacing.XXS)

        def add_time():
            t = ent_new_time.get().strip()
            if not t:
                return
            try:
                datetime.strptime(t, "%H:%M")
            except ValueError:
                messagebox.showwarning("คำเตือน", "รูปเวลาต้องเป็น HH:MM เช่น 12:00")
                return
            list_times.insert(tk.END, t)
            ent_new_time.delete(0, tk.END)

        def remove_time():
            sel = list_times.curselection()
            if sel:
                list_times.delete(sel[0])

        ttk.Button(time_btn_frame, text="เพิ่ม", command=add_time).pack(side=tk.LEFT, padx=2)
        ttk.Button(time_btn_frame, text="ลบ", command=remove_time).pack(side=tk.LEFT, padx=2)
        ent_new_time.bind("<Return>", lambda _event: add_time())

        ttk.Label(frm, text="ขอบเขตการทำงาน:").pack(anchor=tk.W, pady=(5, 0))
        current_scope = normalize_sync_options(
            self.config.get("sync_options", {})
        )["hospital_scope"]
        var_mode = tk.StringVar(
            value="selected" if current_scope == "selected_only" else "all_online"
        )
        ttk.Radiobutton(frm, text="ส่งเฉพาะ รพ.สต. ที่ติ๊กเลือกไว้", variable=var_mode, value="selected").pack(anchor=tk.W)
        ttk.Radiobutton(frm, text="ส่งทุก รพ.สต. (ที่ออฟไลน์จะถูกข้ามพร้อมแจ้งผล)", variable=var_mode, value="all_online").pack(anchor=tk.W)
        ttk.Label(frm, text="Auto-Schedule ส่งข้อมูลแบบ Full Sync (ทั้งหมด) เสมอ").pack(anchor=tk.W, pady=(2, 0))

        var_notify = tk.BooleanVar(value=sched.get("notify_on_auto", True))
        ttk.Checkbutton(frm, text="ส่งแจ้งเตือนเข้า Telegram/LINE เมื่อซิงค์อัตโนมัติเสร็จ", variable=var_notify).pack(anchor=tk.W, pady=(5, 0))

        def save_schedule():
            times = list_times.get(0, tk.END)
            if not times:
                messagebox.showwarning("คำเตือน", "กรุณากำหนดเวลาซิงค์อย่างน้อย 1 รอบ")
                return
            for t in times:
                try:
                    datetime.strptime(t, "%H:%M")
                except ValueError:
                    messagebox.showwarning("คำเตือน", f"รูปเวลาไม่ถูกต้อง: {t}")
                    return

            updated_config = copy.deepcopy(self.config)
            updated_config["schedule"] = {
                "enabled": var_enabled.get(),
                "sync_times": list(times),
                "target_mode": var_mode.get(),
                "notify_on_auto": var_notify.get()
            }
            # ขอบเขตจริงที่ Auto ใช้ คือ sync_options.hospital_scope — ต้องอัปเดตให้ตรงกัน
            updated_options = normalize_sync_options(
                updated_config.get("sync_options", {})
            )
            updated_options["hospital_scope"] = (
                "selected_only" if var_mode.get() == "selected" else "all"
            )
            updated_config["sync_options"] = updated_options
            if not save_config(updated_config):
                messagebox.showerror(
                    "บันทึกไม่สำเร็จ",
                    "ไม่สามารถบันทึกตารางเวลาอัตโนมัติลง config.json ได้",
                    parent=win
                )
                return
            self.config.clear()
            self.config.update(updated_config)
            try:
                self.hospital_scope_var.set(updated_config["sync_options"]["hospital_scope"])
            except (tk.TclError, AttributeError):
                pass
            self._update_sync_scope_summary()
            self._update_auto_status_label()

            if var_enabled.get() and schedule:
                if not self._restart_scheduler():
                    return
            elif not var_enabled.get():
                self._stop_scheduler()

            self.toast_manager.show("บันทึกตารางเวลาอัตโนมัติแล้ว", "success")
            win.destroy()

        ttk.Button(btn_frame, text="บันทึกตารางเวลา", command=save_schedule).pack(side=tk.LEFT, padx=5)
        ttk.Button(btn_frame, text="ยกเลิก", command=win.destroy).pack(side=tk.RIGHT, padx=5)

        win.wait_window(win)

    # =====================================================================
    # ระบบ Auto-Schedule Background Thread
    # =====================================================================
    def _start_scheduler(self):
        if self.schedule_running:
            return True
        stop_event = threading.Event()
        scheduler = schedule.Scheduler()
        times = tuple(self.config.get("schedule", {}).get("sync_times", []))

        def run_if_active():
            if not stop_event.is_set():
                self._auto_sync_job()

        try:
            for sync_time in times:
                scheduler.every().day.at(sync_time).do(run_if_active)
        except (ValueError, schedule.ScheduleValueError) as error:
            log_error(f"ตั้งเวลา Auto-Scheduler ไม่สำเร็จ: {error}")
            messagebox.showerror("ตั้งเวลาไม่สำเร็จ", str(error), parent=self.root)
            return False
        worker = threading.Thread(
            target=self._scheduler_loop, args=(scheduler, stop_event), daemon=True
        )
        self.schedule_stop = stop_event
        self.schedule_running = True
        self.schedule_thread = worker
        try:
            worker.start()
        except RuntimeError as error:
            self.schedule_running = False
            stop_event.set()
            log_error(f"เริ่ม Auto-Scheduler ไม่สำเร็จ: {error}")
            messagebox.showerror("เริ่ม Auto-Scheduler ไม่สำเร็จ", str(error), parent=self.root)
            return False
        log_info("เริ่มต้น Auto-Scheduler แล้ว")
        log_info(f"ตั้งเวลาซิงค์อัตโนมัติแล้ว: {', '.join(times)}")
        return True

    def _stop_scheduler(self):
        self.schedule_stop.set()
        self.schedule_running = False
        log_info("หยุด Auto-Scheduler แล้ว")

    def _restart_scheduler(self):
        self._stop_scheduler()
        return self._start_scheduler()

    def _scheduler_loop(self, scheduler, stop_event):
        while not stop_event.is_set():
            scheduler.run_pending()
            stop_event.wait(1)

    def _auto_sync_job(self):
        if not self.sync_lock.acquire(blocking=False):
            log_info("[Auto] มีการซิงค์อยู่แล้ว ข้ามรอบนี้")
            return
        try:
            threading.Thread(target=self._do_auto_sync, daemon=True).start()
        except RuntimeError as error:
            self.sync_lock.release()
            log_error(f"[Auto] เริ่มเธรดซิงค์ไม่สำเร็จ: {error}")
            try:
                self.root.after(
                    0, self.status_var.set, "เริ่มซิงค์อัตโนมัติไม่สำเร็จ"
                )
            except (tk.TclError, RuntimeError):
                pass

    def _set_sync_action_buttons(self, state):
        for button_name in (
            "btn_sync_manual", "btn_jhcis_to_district", "btn_district_to_cloud"
        ):
            button = getattr(self, button_name, None)
            if button is not None:
                button.configure(state=state)

    def _db_conn_green_pair(self):
        """คู่สีเขียวสำหรับกะพริบเบา ๆ (bg หลัก/จังหวะสลับ) ตามโหมดธีมปัจจุบัน"""
        if Colors.BG_PRIMARY == "#FFFFFF":
            return Colors.SUCCESS_LIGHT, "#D3E9D9"
        return "#1F4D2E", "#25603A"

    def _paint_db_conn_button(self, stage):
        """ทาสีปุ่มสถานะเชื่อมต่อของขั้นนั้น: เขียว=สำเร็จ (สีคงที่), แดง=ไม่เชื่อมต่อ"""
        buttons = getattr(self, "data_flow_conn_buttons", None) or {}
        variables = getattr(self, "data_flow_conn_vars", None) or {}
        states = getattr(self, "_db_conn_state", {}) or {}
        button = buttons.get(stage)
        variable = variables.get(stage)
        if button is None or variable is None:
            return
        key = "district" if stage == "jhcis_to_district" else "cloud"
        ok = states.get(key)
        if ok:
            # โหมดประหยัดทรัพยากร: สีเขียวคงที่ ไม่สลับจังหวะกะพริบ
            bg_main, _bg_alt = self._db_conn_green_pair()
            bg = bg_main
            label = "🟢 เชื่อมต่อฐาน" + ("อำเภอสำเร็จ" if key == "district" else " Cloud DB สำเร็จ")
        else:
            bg = Colors.DANGER
            label = "🔴 เชื่อมต่อฐาน" + ("อำเภอไม่สำเร็จ" if key == "district" else " Cloud DB ไม่สำเร็จ")
        fg = self._best_text_color(bg)
        if variable.get() != label:
            variable.set(label)
        try:
            button.configure(background=bg, foreground=fg, activebackground=bg, activeforeground=fg)
        except tk.TclError:
            pass
        # โหมดประหยัดทรัพยากร: ไม่เริ่มวงจรกะพริบปุ่มเชื่อมต่ออีกต่อไป

    def _paint_all_db_conn_buttons(self):
        for _stage in ("jhcis_to_district", "district_to_cloud"):
            self._paint_db_conn_button(_stage)

    def _ensure_db_conn_blink(self):
        """โหมดประหยัดทรัพยากร: เลิกวงจรกะพริบปุ่มเชื่อมต่อถาวร (คงฟังก์ชันไว้กัน reference เก่า)"""
        if getattr(self, "_db_conn_blink_job", None) is not None:
            try:
                self.root.after_cancel(self._db_conn_blink_job)
            except (tk.TclError, RuntimeError, AttributeError):
                pass
            self._db_conn_blink_job = None
        self._db_conn_blink_phase = False
        return

    def _blink_db_conn_buttons(self):
        # โหมดประหยัดทรัพยากร: ไม่กะพริบและไม่ตั้งเวลาวนซ้ำอีกต่อไป
        self._db_conn_blink_job = None
        self._db_conn_blink_phase = False
        return

    def _set_data_flow_status(self, stage, text, running=False, progress=None):
        """อัปเดตสถานะและแถบความคืบหน้าของการไหลข้อมูล"""
        self.data_flow_status_vars[stage].set(text)
        progress_bar = self.data_flow_progress_bars[stage]
        # โหมดประหยัดทรัพยากร: ไม่ใช้แถบวิ่ง indeterminate อีกต่อไป —
        # คง determinate ไว้เสมอ อัปเดตเฉพาะ value เมื่อมี progress จริง ไม่ปลุกวาดจอต่อเนื่อง
        try:
            progress_bar.configure(mode="determinate")
        except Exception:
            pass
        if not running:
            try:
                progress_bar.stop()
            except Exception:
                pass
        if progress is not None:
            try:
                progress_bar.configure(value=min(max(progress, 0), 100))
            except Exception:
                pass

    def _queue_data_flow_status(self, stage, text, detail=None):
        # รวมการอัปเดตผ่านคิวเดียว ปลุก UI ครั้งเดียวต่อรอบ (ไม่ตั้ง after(0) ทุกข้อความ)
        try:
            kind = "status"
            self._data_flow_queue.put((kind, stage, text, False, None))
            if getattr(self, "_data_flow_after_id", None) is None:
                self._data_flow_after_id = self.root.after(250, self._drain_data_flow_queue)
        except (tk.TclError, RuntimeError, AttributeError):
            pass
        # แนบบล็อกตัวเลขละเอียดเดียวกันเข้ากล่องประมวลผลหลัก
        if detail:
            try:
               _queue = self._queue_process_monitor
            except Exception:
               _queue = None
            if _queue is not None:
                try:
                    _queue(text, detail=detail)
                except Exception:
                    pass

    def _queue_data_flow_state(self, stage, text, running=False, progress=None):
        try:
            self._data_flow_queue.put(("state", stage, text, running, progress))
            if getattr(self, "_data_flow_after_id", None) is None:
                self._data_flow_after_id = self.root.after(250, self._drain_data_flow_queue)
        except (tk.TclError, RuntimeError, AttributeError):
            pass

    def _drain_data_flow_queue(self):
        self._data_flow_after_id = None
        try:
            if not self.root.winfo_exists():
                return
        except (tk.TclError, RuntimeError):
            return
        _handled = 0
        while _handled < 80:
            try:
                kind, stage, text, running, progress = self._data_flow_queue.get_nowait()
            except queue.Empty:
                break
            _handled += 1
            try:
                if kind == "status":
                    self.data_flow_status_vars[stage].set(text)
                elif kind == "hospital":
                    self._set_hospital_flow_status(stage, text)
                else:
                    self._set_data_flow_status(stage, text, running, progress)
            except (KeyError, tk.TclError, RuntimeError):
                pass
        if not self._data_flow_queue.empty() and getattr(self, "_data_flow_after_id", None) is None:
            try:
                self._data_flow_after_id = self.root.after(250, self._drain_data_flow_queue)
            except (tk.TclError, RuntimeError, AttributeError):
                pass

    def _queue_hospital_flow_status(self, code, text):
        try:
            self._data_flow_queue.put(("hospital", code, text, False, None))
            if getattr(self, "_data_flow_after_id", None) is None:
                self._data_flow_after_id = self.root.after(250, self._drain_data_flow_queue)
        except (tk.TclError, RuntimeError, AttributeError):
            pass

    def _set_hospital_flow_status(self, code, text):
        # ค้นหาแถวแบบตรง (iid เก็บตรงตัว) ไม่ต้องวนอ่านทุกแถวเมื่อสถานะอัปเดตบ่อย
        tree = getattr(self, "tree", None)
        if tree is not None:
            for item in (code, str(code)):
                try:
                    if tree.exists(item):
                        values = list(tree.item(item, "values"))
                        if len(values) > 5 and values[5] != text:
                            values[5] = text
                            tree.item(item, values=values)
                        return
                except (tk.TclError, AttributeError):
                    pass
        for item in self.tree.get_children():
            tags = self.tree.item(item, "tags")
            if tags and tags[0] == code:
                values = list(self.tree.item(item, "values"))
                if len(values) > 5 and values[5] != text:
                    values[5] = text
                    self.tree.item(item, values=values)
                return

    def _start_data_flow(self, stage, operation, initial_status):
        if not self.sync_lock.acquire(blocking=False):
            messagebox.showwarning(
                "กำลังทำงาน",
                "มีการซิงค์ข้อมูลอื่นทำงานอยู่ กรุณารอให้เสร็จก่อน",
                parent=self.root
            )
            return

        self._set_sync_action_buttons(tk.DISABLED)
        self._set_data_flow_status(stage, initial_status, running=True)
        self.status_var.set(initial_status)
        self._queue_process_monitor(f"เริ่มงาน: {initial_status}")

        def _worker():
            try:
                success, summary, details = operation()
            except Exception as error:
                success = False
                summary = f"ล้มเหลว: {error}"
                details = [str(error)]
                log_error(f"[Data Flow:{stage}] {error}")
            finally:
                self.sync_lock.release()
            try:
                self.root.after(
                    0, self._finish_data_flow, stage, success, summary, details
                )
            except (tk.TclError, RuntimeError):
                pass

        try:
            threading.Thread(target=_worker, daemon=True).start()
        except RuntimeError as error:
            self.sync_lock.release()
            summary = f"เริ่มงานไม่สำเร็จ: {error}"
            self._set_data_flow_status(stage, summary)
            self._set_sync_action_buttons(tk.NORMAL)
            log_error(f"[Data Flow:{stage}] เริ่ม thread ไม่สำเร็จ: {error}")
            self._show_sync_result_popup(
                "เริ่มงานไม่สำเร็จ", summary, [str(error)], False
            )

    def _finish_data_flow(self, stage, success, summary, details):
        self._set_data_flow_status(stage, summary)
        self._set_sync_action_buttons(tk.NORMAL)
        self.status_var.set(summary)
        self._queue_process_monitor(
            f"{'สำเร็จ' if success else 'สิ้นสุดโดยมีข้อผิดพลาด'}: {summary}",
            logging.INFO if success else logging.ERROR,
        )
        self._show_sync_result_popup(
            "ผลการไหลข้อมูล", summary, details, success
        )

    def _show_sync_result_popup(self, title, summary, details, success):
        window = ttk.Toplevel(self.root)
        window.title(title)
        window.geometry("900x600")
        window.minsize(680, 400)
        window.transient(self.root)
        container = ttk.Frame(window)
        container.pack(fill=tk.BOTH, expand=True, padx=Spacing.MD, pady=Spacing.MD)
        container.columnconfigure(0, weight=1)
        container.rowconfigure(2, weight=1)

        create_heading_label(container, text=title).grid(
            row=0, column=0, sticky=tk.W, pady=(0, Spacing.XXS)
        )
        create_muted_label(
            container,
            text=(
                f"{summary}\n"
                f"เวลา: {datetime.now().strftime('%Y-%m-%d %H:%M:%S')}"
            ),
            wraplength=820,
            justify=tk.LEFT,
        ).grid(row=1, column=0, sticky=tk.W, pady=(0, Spacing.XS))

        text = ttk.Text(
            container, wrap=tk.WORD, font=FONTS["BODY"], state=tk.NORMAL, vbar=False
        )
        scrollbar = ttk.Scrollbar(
            container, orient=tk.VERTICAL, command=text.yview
        )
        text.configure(yscrollcommand=scrollbar.set)
        text.grid(row=2, column=0, sticky=tk.NSEW)
        scrollbar.grid(row=2, column=1, sticky=tk.NS)
        if details:
            text.insert(tk.END, "\n".join(str(detail) for detail in details))
        else:
            text.insert(tk.END, "ไม่มีรายละเอียดเพิ่มเติม")
        text.configure(state=tk.DISABLED)

        button_factory = create_success_button if success else create_warning_button
        button_factory(
            container, text="ปิด", command=window.destroy
        ).grid(row=3, column=0, sticky=tk.E, pady=(Spacing.SM, 0))
        window.grab_set()

    # =====================================================================
    # Sync Options (ประหยัดแบนด์วิดท์)
    # =====================================================================
    def _read_sync_options_from_ui(self):
        sync_mode = str(self.sync_mode_var.get()).strip().lower()
        if sync_mode not in ("incremental", "full"):
            sync_mode = "full"
        try:
            incremental_days = int(float(self.incremental_days_var.get().strip()))
        except (TypeError, ValueError):
            incremental_days = 3
        incremental_days = max(1, min(365, incremental_days))
        hospital_scope = str(self.hospital_scope_var.get()).strip().lower()
        if hospital_scope not in ("selected_only", "all"):
            hospital_scope = "selected_only"
        self.incremental_days_var.set(str(incremental_days))
        return {
            "sync_mode": sync_mode,
            "incremental_days": incremental_days,
            "hospital_scope": hospital_scope,
        }

    def _on_sync_option_change(self, *_args):
        try:
            options = self._read_sync_options_from_ui()
        except (tk.TclError, AttributeError):
            return False
        previous_options = normalize_sync_options(
            self.config.get("sync_options", {})
        )
        updated_config = copy.deepcopy(self.config)
        updated_config["sync_options"] = options
        if not save_config(updated_config):
            self.sync_mode_var.set(previous_options["sync_mode"])
            self.incremental_days_var.set(str(previous_options["incremental_days"]))
            self.hospital_scope_var.set(previous_options["hospital_scope"])
            self._update_sync_scope_summary()
            messagebox.showerror(
                "บันทึกการตั้งค่าไม่สำเร็จ",
                "ไม่สามารถบันทึกขอบเขตการซิงค์ลง config.json ได้",
                parent=self.root,
            )
            return False
        self.config.clear()
        self.config.update(updated_config)
        mode_label = (
            "Incremental" if options["sync_mode"] == "incremental" else "Full"
        )
        scope_label = (
            "เฉพาะที่เลือก" if options["hospital_scope"] == "selected_only" else "ทั้งหมด"
        )
        log_info(
            f"[Sync Options] บันทึก: โหมด {mode_label} | "
            f"ย้อนหลัง {options['incremental_days']} วัน | ขอบเขต {scope_label}"
        )
        self._update_sync_scope_summary()
        if hasattr(self, "lbl_auto_status"):
            self._update_auto_status_label()
        return True

    def _update_sync_scope_summary(self):
        summary_var = getattr(self, "sync_scope_summary_var", None)
        if summary_var is None:
            return
        hospitals = self.config.get("hospitals", [])
        selected_count = sum(
            bool(hospital.get("selected", False)) for hospital in hospitals
        )
        scope = (
            self.hospital_scope_var.get()
            if hasattr(self, "hospital_scope_var")
            else "selected_only"
        )
        if scope == "all":
            summary_var.set(
                f"กำหนดส่งทุกสถานบริการ: {len(hospitals)} แห่ง"
            )
            displayed_hospitals = hospitals
        else:
            summary_var.set(
                f"เลือกไว้ {selected_count} / {len(hospitals)} สถานบริการ"
            )
            displayed_hospitals = [
                hospital for hospital in hospitals
                if hospital.get("selected", False)
            ]
        hospital_list = getattr(self, "sync_scope_hospital_list", None)
        if hospital_list is not None:
            lines = [
                f"{str(hospital.get('code') or '').strip() or '(ไม่มีรหัส)'} - "
                f"{str(hospital.get('name') or '').strip() or '(ไม่มีชื่อ)'}"
                for hospital in displayed_hospitals
            ]
            hospital_list.configure(state=tk.NORMAL)
            hospital_list.delete("1.0", tk.END)
            hospital_list.insert(
                "1.0", "\n".join(lines) if lines else "ไม่มีสถานบริการในขอบเขต"
            )
            hospital_list.configure(state=tk.DISABLED)

    def _on_hospital_scope_change(self):
        if self.sync_lock.locked():
            self.hospital_scope_var.set(normalize_sync_options(
                self.config.get("sync_options", {})
            )["hospital_scope"])
            self._update_sync_scope_summary()
            messagebox.showwarning(
                "กำลังทำงาน",
                "รอให้งานซิงค์ปัจจุบันเสร็จก่อนเปลี่ยนขอบเขตสถานบริการ",
                parent=self.root,
            )
            return
        if self.hospital_scope_var.get() == "selected_only":
            if self._open_sync_hospital_selector():
                return
            previous_scope = normalize_sync_options(
                self.config.get("sync_options", {})
            )["hospital_scope"]
            self.hospital_scope_var.set(previous_scope)
            self._update_sync_scope_summary()
            return
        self._on_sync_option_change()

    def _ensure_sync_scope_ready(self):
        hospitals = self.config.get("hospitals", [])
        if not hospitals:
            messagebox.showwarning(
                "ยังไม่มีสถานบริการ",
                "เพิ่มรายชื่อ รพ.สต. ก่อนเริ่มส่งข้อมูล",
                parent=self.root,
            )
            return False
        scope = normalize_sync_options(
            self.config.get("sync_options", {})
        )["hospital_scope"]
        if scope == "selected_only" and not any(
            hospital.get("selected", False) for hospital in hospitals
        ):
            return self._open_sync_hospital_selector()
        return True

    def _open_sync_hospital_selector(self):
        if self.sync_lock.locked():
            messagebox.showwarning(
                "กำลังทำงาน",
                "รอให้งานซิงค์ปัจจุบันเสร็จก่อนเลือกสถานบริการ",
                parent=self.root,
            )
            return False

        hospitals = self.config.get("hospitals", [])
        if not hospitals:
            messagebox.showwarning(
                "ยังไม่มีสถานบริการ",
                "เพิ่มรายชื่อ รพ.สต. ก่อนเลือกสถานบริการสำหรับส่งข้อมูล",
                parent=self.root,
            )
            return False

        window = ttk.Toplevel(self.root)
        window.title("เลือก รพ.สต. ที่จะส่ง")
        window.geometry("720x560")
        window.minsize(560, 420)
        window.transient(self.root)
        window.grab_set()
        container = ttk.Frame(window)
        container.pack(fill=tk.BOTH, expand=True, padx=Spacing.MD, pady=Spacing.MD)
        container.columnconfigure(0, weight=1)
        container.rowconfigure(2, weight=1)

        create_heading_label(
            container, text="เลือกสถานบริการสำหรับ Full Sync"
        ).grid(row=0, column=0, sticky=tk.W, pady=(0, Spacing.XXS))
        create_muted_label(
            container,
            text=(
                "เลือกได้หลายแห่ง; รายการนี้จะบันทึกเป็นสถานะเลือกในภาพรวม "
                "และใช้กับ Auto-Schedule เมื่อกำหนดขอบเขตเป็นสถานบริการที่เลือก"
            ),
            wraplength=650,
            justify=tk.LEFT,
        ).grid(row=1, column=0, sticky=tk.W, pady=(0, Spacing.XS))

        list_frame = ttk.Frame(container)
        list_frame.grid(row=2, column=0, sticky=tk.NSEW)
        list_frame.rowconfigure(0, weight=1)
        list_frame.columnconfigure(0, weight=1)
        columns = ("selected", "code", "name")
        tree = ttk.Treeview(
            list_frame,
            columns=columns,
            show="headings",
            selectmode="browse",
            height=12,
        )
        for column, title, width in (
            ("selected", "เลือก", 65),
            ("code", "รหัส รพ.สต.", 120),
            ("name", "ชื่อสถานบริการ", 420),
        ):
            tree.heading(column, text=title)
            tree.column(
                column,
                width=width,
                minwidth=60,
                anchor=tk.CENTER if column == "selected" else tk.W,
                stretch=column == "name",
            )
        scrollbar = ttk.Scrollbar(
            list_frame, orient=tk.VERTICAL, command=tree.yview
        )
        tree.configure(yscrollcommand=scrollbar.set)
        tree.grid(row=0, column=0, sticky=tk.NSEW)
        scrollbar.grid(row=0, column=1, sticky=tk.NS)

        selected_indexes = {
            index for index, hospital in enumerate(hospitals)
            if hospital.get("selected", False)
        }
        for index, hospital in enumerate(hospitals):
            tree.insert(
                "",
                tk.END,
                iid=str(index),
                values=(
                    "✓" if index in selected_indexes else "✗",
                    hospital.get("code", ""),
                    hospital.get("name", ""),
                ),
            )

        selection_var = tk.StringVar(value="")

        def update_selection_count():
            selection_var.set(
                f"เลือกแล้ว {len(selected_indexes)} / {len(hospitals)} แห่ง"
            )

        def toggle_selection(event):
            if tree.identify_region(event.x, event.y) != "cell":
                return
            if tree.identify_column(event.x) != "#1":
                return
            row_id = tree.identify_row(event.y)
            if not row_id:
                return
            index = int(row_id)
            if index in selected_indexes:
                selected_indexes.remove(index)
            else:
                selected_indexes.add(index)
            values = list(tree.item(row_id, "values"))
            values[0] = "✓" if index in selected_indexes else "✗"
            tree.item(row_id, values=values)
            update_selection_count()

        tree.bind("<Button-1>", toggle_selection)
        update_selection_count()

        toolbar = ttk.Frame(container)
        toolbar.grid(row=3, column=0, sticky=tk.EW, pady=(Spacing.XS, 0))
        create_small_button(
            toolbar,
            text="เลือกทั้งหมด",
            variant="Secondary",
            command=lambda: set_all_selected(True),
        ).pack(side=tk.LEFT, padx=(0, Spacing.XS))
        create_small_button(
            toolbar,
            text="ยกเลิกทั้งหมด",
            variant="Ghost",
            command=lambda: set_all_selected(False),
        ).pack(side=tk.LEFT)
        create_muted_label(toolbar, textvariable=selection_var).pack(
            side=tk.RIGHT
        )

        result = {"saved": False}

        def set_all_selected(selected):
            selected_indexes.clear()
            if selected:
                selected_indexes.update(range(len(hospitals)))
            for index in range(len(hospitals)):
                tree.item(
                    str(index),
                    values=(
                        "✓" if selected else "✗",
                        hospitals[index].get("code", ""),
                        hospitals[index].get("name", ""),
                    ),
                )
            update_selection_count()

        def save_selection():
            if not selected_indexes:
                messagebox.showwarning(
                    "ยังไม่ได้เลือกสถานบริการ",
                    "เลือก รพ.สต. อย่างน้อย 1 แห่ง หรือกดยกเลิก",
                    parent=window,
                )
                return
            updated_config = copy.deepcopy(self.config)
            for index, hospital in enumerate(
                updated_config.get("hospitals", [])
            ):
                hospital["selected"] = index in selected_indexes
            options = self._read_sync_options_from_ui()
            options["hospital_scope"] = "selected_only"
            updated_config["sync_options"] = options
            if not save_config(updated_config):
                messagebox.showerror(
                    "บันทึกไม่สำเร็จ",
                    "ไม่สามารถบันทึกสถานบริการที่เลือกลง config.json ได้",
                    parent=window,
                )
                return
            self.config.clear()
            self.config.update(updated_config)
            self.hospital_scope_var.set("selected_only")
            self._load_hospitals_to_tree()
            if hasattr(self, "lbl_auto_status"):
                self._update_auto_status_label()
            self._queue_process_monitor(
                f"กำหนดขอบเขตส่งเฉพาะสถานบริการที่เลือก "
                f"{len(selected_indexes)} / {len(hospitals)} แห่ง"
            )
            result["saved"] = True
            window.destroy()

        actions = ttk.Frame(container)
        actions.grid(row=4, column=0, sticky=tk.EW, pady=(Spacing.SM, 0))
        create_primary_button(
            actions,
            text="ใช้สถานบริการที่เลือก",
            command=save_selection,
        ).pack(side=tk.RIGHT, padx=(Spacing.XS, 0))
        create_ghost_button(
            actions,
            text="ยกเลิก",
            command=window.destroy,
        ).pack(side=tk.RIGHT)
        window.wait_window(window)
        return result["saved"]

    def _start_jhcis_to_district(self):
        if not self._ensure_sync_scope_ready():
            return
        if not self._on_sync_option_change():
            return
        config_snapshot = copy.deepcopy(self.config)
        self._start_data_flow(
            "jhcis_to_district",
            lambda: self._perform_jhcis_to_district(config=config_snapshot),
            "กำลังดึงทุก Mapping จาก JHCIS เข้า ฐานอำเภอ..."
        )

    @staticmethod
    def _full_sync_hospitals(config, sync_options):
        hospitals = [
            dict(hospital) for hospital in config.get("hospitals", [])
            if sync_options["hospital_scope"] == "all"
            or hospital.get("selected", False)
        ]
        if not hospitals:
            raise ValueError("กรุณาเลือก รพ.สต. ลูกข่ายอย่างน้อย 1 แห่ง")
        for hospital in hospitals:
            code = hospital.get("code")
            if code is None or not str(code).strip():
                raise ValueError(
                    f"สถานบริการ {hospital.get('name', '')} ไม่มีรหัส รพ.สต. "
                    "กรุณากำหนดรหัสก่อนส่งข้อมูล"
                )
        return hospitals

    def _perform_jhcis_to_district(self, config=None, mappings=None):
        if config is None:
            config = load_config()
        district_db = get_district_db_config(config)
        jhcis_default = dict(config.get("jhcis_default", {}))
        hostatom_db = dict(config.get("hostatom_db", {}))
        sync_options = normalize_sync_options(
            {**config.get("sync_options", {}), "sync_mode": "full"}
        )
        hospitals = self._full_sync_hospitals(config, sync_options)

        if mappings is None:
            mappings = get_sql_mappings(district_db)
        mappings = [row for row in mappings if bool(row.get("is_active"))]
        if not mappings:
            raise ValueError("ไม่พบ Mapping ที่เปิดใช้งานใน sql_mapping")

        batch_size = int(hostatom_db.get("batch_size", 500))
        if batch_size <= 0:
            raise ValueError("Batch Size ต้องมากกว่า 0")
        # Event สำหรับสั่งหยุดจากปุ่มแดงในกล่องประมวลผล (งานรอบนี้)
        if getattr(self, "sync_cancel_event", None) is None:
            self.sync_cancel_event = threading.Event()

        valid_mappings = []
        details = []
        unconfigured_mappings = []
        invalid_mappings = []
        for mapping in mappings:
            task_code = str(mapping.get("task_code", "")).strip()
            if not str(mapping.get("jhcis_extract_sql") or "").strip():
                unconfigured_mappings.append(task_code)
                details.append(
                    f"{task_code}: ข้าม JHCIS เพราะยังไม่มี jhcis_extract_sql"
                )
                continue
            try:
                validate_read_only_select(mapping.get("jhcis_extract_sql"))
            except ValueError as error:
                details.append(
                    f"{task_code}: ไม่สามารถดึงข้อมูลได้ - {error}"
                )
                invalid_mappings.append(task_code)
                continue
            valid_mappings.append(mapping)
        if not valid_mappings:
            if invalid_mappings:
                return (
                    False,
                    "ไม่มี SQL JHCIS ที่พร้อมใช้งาน; ตรวจสอบ Mapping ที่ผิดรูปแบบ",
                    details,
                )
            return (
                True,
                "ข้ามการดึง JHCIS เนื่องจากยังไม่มี SQL ต้นทาง "
                f"({len(unconfigured_mappings)} Mapping); "
                "จะส่งข้อมูลที่มีในฐานอำเภอขึ้น Cloud ต่อ",
                details,
            )

        total_jobs = len(valid_mappings) * len(hospitals)
        completed_jobs = 0
        success_jobs = 0
        total_rows = 0
        for mapping in valid_mappings:
            task_code = str(mapping.get("task_code", "")).strip()
            for hospital in hospitals:
                hospital_name = hospital.get("name", hospital.get("code", ""))
                self._queue_data_flow_status(
                    "jhcis_to_district",
                    f"กำลังดึง {task_code} จาก {hospital_name} "
                    f"({completed_jobs + 1}/{total_jobs})"
                )

                def report_progress(message, current, total, detail=None):
                    self._queue_data_flow_status("jhcis_to_district", message, detail=detail)

                try:
                    result = sync_jhcis_to_district(
                        mapping,
                        hospital,
                        jhcis_default,
                        district_db,
                        batch_size=batch_size,
                        progress_callback=report_progress,
                        sync_options=sync_options,
                        cancel_event=getattr(self, "sync_cancel_event", None)
                    )
                    if result.get("cancelled"):
                        details.append(
                            f"{hospital_name} / {task_code}: ยกเลิกโดยผู้ใช้ "
                            f"(บันทึกแล้ว {result['count']} แถว)"
                        )
                        self._queue_data_flow_status(
                            "jhcis_to_district",
                            f"ยกเลิกโดยผู้ใช้ที่ {task_code} — หยุดการส่งข้อมูลที่เหลือ"
                        )
                        return (False, "ยกเลิกโดยผู้ใช้", details)
                    success_jobs += 1
                    total_rows += result["count"]
                    status = (
                        f"JHCIS→อำเภอ {task_code}: สำเร็จ "
                        f"{result['count']} แถว"
                    )
                    if result.get("excluded_count") is not None:
                        status += f"; คัดออก {result['excluded_count']} แถว"
                except Exception as error:
                    status = f"JHCIS→อำเภอ {task_code}: ล้มเหลว - {error}"
                    log_error(
                        f"[Data Flow] {hospital_name} / {task_code}: {error}"
                    )
                details.append(f"{hospital_name} / {task_code}: {status}")
                self._queue_hospital_flow_status(
                    str(hospital.get("code", "")), status
                )
                completed_jobs += 1

        summary = (
            f"JHCIS → ฐานอำเภอ: สำเร็จ {success_jobs}/{total_jobs} งาน, "
            f"รวม {total_rows} แถว"
        )
        if unconfigured_mappings:
            summary += (
                f"; ข้าม {len(unconfigured_mappings)} Mapping "
                "ที่ยังไม่มี SQL ต้นทาง JHCIS"
            )
        return (
            success_jobs == total_jobs and not invalid_mappings,
            summary,
            details
        )

    def _start_district_to_cloud(self):
        if not self._ensure_sync_scope_ready():
            return
        if not self._on_sync_option_change():
            return
        config_snapshot = copy.deepcopy(self.config)
        self._start_data_flow(
            "district_to_cloud",
            lambda: self._perform_district_to_cloud(config=config_snapshot),
            "กำลังส่งทุก Mapping จากฐานอำเภอไป Host DB..."
        )

    def _perform_district_to_cloud(self, config=None, mappings=None):
        saved_config = load_config() if config is None else config
        district_db = get_district_db_config(saved_config)
        config = {
            "district_db": district_db,
            "hostatom_db": dict(saved_config.get("hostatom_db", {})),
        }
        sync_options = normalize_sync_options(
            {**saved_config.get("sync_options", {}), "sync_mode": "full"}
        )
        hospitals = self._full_sync_hospitals(saved_config, sync_options)
        selected_hospcodes = None
        if sync_options["hospital_scope"] == "selected_only":
            selected_hospcodes = [
                str(hospital["code"]).strip() for hospital in hospitals
            ]
        if mappings is None:
            mappings = get_sql_mappings(district_db)
        mappings = [row for row in mappings if bool(row.get("is_active"))]
        if not mappings:
            raise ValueError("ไม่พบ Mapping ที่เปิดใช้งานใน sql_mapping")

        details = []
        success_jobs = 0
        total_rows = 0
        for index, mapping in enumerate(mappings, start=1):
            task_code = str(mapping.get("task_code", "")).strip()
            self._queue_data_flow_status(
                "district_to_cloud",
                f"กำลังส่ง {task_code} จากฐานอำเภอไป Host DB "
                f"({index}/{len(mappings)})"
            )

            def report_progress(message, current, total, detail=None):
                self._queue_data_flow_status("district_to_cloud", message, detail=detail)

            try:
                result = run_sync_task(
                    mapping, config=config, progress_callback=report_progress,
                    sync_options=sync_options, selected_hospcodes=selected_hospcodes
                )
                success_jobs += 1
                total_rows += result.get("count", 0)
                details.append(f"{task_code}: {result.get('message', 'สำเร็จ')}")
            except Exception as error:
                details.append(f"{task_code}: ล้มเหลว - {error}")
                log_error(f"[Data Flow] ฐานอำเภอ → Host DB / {task_code}: {error}")

        summary = (
            f"ฐานอำเภอ → Host DB: สำเร็จ {success_jobs}/{len(mappings)} งาน, "
            f"รวม {total_rows} แถว"
        )
        return success_jobs == len(mappings), summary, details

    def _do_auto_sync(self):
        try:
            self.root.after(0, lambda: self.status_var.set("กำลังซิงค์อัตโนมัติ..."))
            log_info("[Auto] เริ่มซิงค์อัตโนมัติ")
            config = load_config()
            district_db = get_district_db_config(config)
            mappings = [
                row for row in get_sql_mappings(district_db)
                if bool(row.get("is_active"))
            ]
            if not mappings:
                raise ValueError("ไม่พบ Mapping ที่เปิดใช้งานใน sql_mapping")

            jhcis_result = self._perform_jhcis_to_district(
                config=config, mappings=mappings
            )
            if jhcis_result[0]:
                cloud_result = self._perform_district_to_cloud(
                    config=config, mappings=mappings
                )
            else:
                cloud_result = (
                    False,
                    "ข้ามขั้นตอน Cloud เนื่องจาก JHCIS → ฐานอำเภอล้มเหลว",
                    [],
                )
            msg_lines = [
                f"📊 {APP_NAME} v{APP_VERSION} - สรุปผลการซิงค์อัตโนมัติ",
                f"เวลา: {datetime.now().strftime('%Y-%m-%d %H:%M:%S')}",
                f"Active Mapping: {len(mappings)} รายการ",
                f"JHCIS → ฐานอำเภอ: {jhcis_result[1]}",
                f"ฐานอำเภอ → Cloud: {cloud_result[1]}",
            ]
            summary = "\n".join(msg_lines)
            log_info(f"[Auto] {summary}")
            completed = jhcis_result[0] and cloud_result[0]
            final_status = (
                "ซิงค์อัตโนมัติสำเร็จ"
                if completed else "ซิงค์อัตโนมัติเสร็จโดยมีงานล้มเหลว"
            )
            self.root.after(0, lambda text=final_status: self.status_var.set(text))
            send_notification(config, summary, is_auto=True)

        except Exception as e:
            err = f"[Auto] เกิดข้อผิดพลาด: {str(e)}"
            log_error(err)
            self.root.after(0, lambda: self.status_var.set("ซิงค์อัตโนมัติล้มเหลว"))
        finally:
            self.sync_lock.release()

    # =====================================================================
    # Manual Sync
    # =====================================================================
    def _manual_sync(self):
        if not self._ensure_sync_scope_ready():
            return
        if not self._on_sync_option_change():
            return
        hospitals = self.config.get("hospitals", [])
        if not hospitals:
            messagebox.showwarning("คำเตือน", "ยังไม่มีรายชื่อ รพ.สต. ในระบบ")
            return
        if not self.sync_lock.acquire(blocking=False):
            messagebox.showwarning("คำเตือน", "มีการทำงานอยู่ในระบบ กรุณารอสักครู่")
            return

        config_snapshot = copy.deepcopy(self.config)
        self._set_sync_action_buttons(tk.DISABLED)
        first_status = "ขั้นตอนที่ 1/2: กำลังดึงข้อมูล JHCIS เข้า ฐานอำเภอ..."
        self._set_data_flow_status("jhcis_to_district", first_status, running=True)
        self._set_data_flow_status(
            "district_to_cloud",
            "รอขั้นตอน JHCIS → ฐานอำเภอ",
        )
        self.status_var.set("กำลัง Full Sync ทุก Mapping (ขั้นตอนที่ 1/2)...")
        self._queue_process_monitor(
            "เริ่ม Full Sync: ทุก Mapping จาก JHCIS → ฐานอำเภอ → Host DB"
        )

        def _sync_pipeline():
            jhcis_result = (
                False,
                "ขั้นตอน JHCIS → ฐานอำเภอ ยังไม่เริ่ม",
                [],
            )
            cloud_result = (
                False,
                "ข้ามขั้นตอนฐานอำเภอ → Host DB เนื่องจากขั้นตอนแรกไม่สำเร็จ",
                [],
            )
            try:
                config = config_snapshot
                district_db = get_district_db_config(config)
                mappings = [
                    row for row in get_sql_mappings(district_db)
                    if bool(row.get("is_active"))
                ]
                if not mappings:
                    raise ValueError("ไม่พบ Mapping ที่เปิดใช้งานใน sql_mapping")

                try:
                    jhcis_result = self._perform_jhcis_to_district(
                        config=config,
                        mappings=mappings,
                    )
                except Exception as error:
                    jhcis_result = (
                        False,
                        f"JHCIS → ฐานอำเภอล้มเหลว: {error}",
                        [str(error)],
                    )
                    log_error(f"[Full Sync] JHCIS → ฐานอำเภอล้มเหลว: {error}")

                self._queue_data_flow_state(
                    "jhcis_to_district",
                    jhcis_result[1],
                )
                if jhcis_result[0]:
                    cloud_status = "ขั้นตอนที่ 2/2: กำลังส่งทุก Mapping จากฐานอำเภอไป Host DB..."
                    self._queue_data_flow_state(
                        "district_to_cloud",
                        cloud_status,
                        running=True,
                    )
                    try:
                        cloud_result = self._perform_district_to_cloud(
                            config=config,
                            mappings=mappings,
                        )
                    except Exception as error:
                        cloud_result = (
                            False,
                            f"ฐานอำเภอ → Host DB ล้มเหลว: {error}",
                            [str(error)],
                        )
                        log_error(
                            f"[Full Sync] ฐานอำเภอ → Host DB ล้มเหลว: {error}"
                        )
                else:
                    cloud_result = (
                        False,
                        "ข้ามขั้นตอนฐานอำเภอ → Host DB เนื่องจาก JHCIS → ฐานอำเภอไม่สำเร็จ",
                        [],
                    )
                self._queue_data_flow_state(
                    "district_to_cloud",
                    cloud_result[1],
                )

                overall_success = jhcis_result[0] and cloud_result[0]
                notification = "\n".join((
                    f"{APP_NAME} v{APP_VERSION} - สรุป Full Sync ทุก Mapping",
                    f"ผลรวม: {'สำเร็จ' if overall_success else 'ไม่สำเร็จ'}",
                    f"ขั้นตอนที่ 1: {jhcis_result[1]}",
                    f"ขั้นตอนที่ 2: {cloud_result[1]}",
                ))
                try:
                    send_notification(self.config, notification, is_auto=False)
                except Exception as error:
                    log_error(f"[Full Sync] ส่งการแจ้งเตือนไม่สำเร็จ: {error}")
                    self._queue_process_monitor(
                        f"ส่งการแจ้งเตือนไม่สำเร็จ: {error}",
                        logging.ERROR,
                    )
            except Exception as error:
                jhcis_result = (
                    False,
                    f"เตรียมขั้นตอน JHCIS → ฐานอำเภอไม่สำเร็จ: {error}",
                    [str(error)],
                )
                cloud_result = (
                    False,
                    "ข้ามขั้นตอนฐานอำเภอ → Host DB เนื่องจากขั้นตอนแรกไม่สำเร็จ",
                    [],
                )
                log_error(f"[Full Sync] เตรียม pipeline ไม่สำเร็จ: {error}")
                self._queue_data_flow_state(
                    "jhcis_to_district",
                    jhcis_result[1],
                )
                self._queue_data_flow_state(
                    "district_to_cloud",
                    cloud_result[1],
                )
            finally:
                self.sync_lock.release()
            try:
                self.root.after(
                    0,
                    self._manual_sync_finished,
                    jhcis_result,
                    cloud_result,
                )
            except (tk.TclError, RuntimeError):
                pass

        try:
            threading.Thread(target=_sync_pipeline, daemon=True).start()
        except RuntimeError as error:
            self.sync_lock.release()
            self._set_data_flow_status(
                "jhcis_to_district",
                f"เริ่มซิงค์ไม่สำเร็จ: {error}",
            )
            self._set_data_flow_status(
                "district_to_cloud",
                "ไม่ได้เริ่ม เนื่องจากไม่สามารถเริ่มงานซิงค์ได้",
            )
            self._set_sync_action_buttons(tk.NORMAL)
            self.status_var.set("เริ่ม Full Sync ไม่สำเร็จ")
            log_error(f"เริ่มเธรด Full Sync ไม่สำเร็จ: {error}")
            messagebox.showerror(
                "เริ่มซิงค์ไม่สำเร็จ", str(error), parent=self.root
            )

    def _manual_sync_finished(self, jhcis_result, cloud_result):
        overall_success = jhcis_result[0] and cloud_result[0]
        self._set_data_flow_status("jhcis_to_district", jhcis_result[1])
        self._set_data_flow_status("district_to_cloud", cloud_result[1])
        result_text = "สำเร็จ" if overall_success else "ไม่สำเร็จ"
        summary = f"Full Sync ทุก Mapping {result_text}"
        self.status_var.set(summary)
        self._queue_process_monitor(
            f"{summary}; ขั้นตอน 1: {jhcis_result[1]}; "
            f"ขั้นตอน 2: {cloud_result[1]}",
            logging.INFO if overall_success else logging.ERROR,
        )
        self._set_sync_action_buttons(tk.NORMAL)

        detail_lines = [
            f"ขั้นตอนที่ 1 — JHCIS → ฐานอำเภอ: {jhcis_result[1]}",
            *jhcis_result[2],
            f"ขั้นตอนที่ 2 — ฐานอำเภอ → Host DB: {cloud_result[1]}",
            *cloud_result[2],
        ]
        self._show_sync_result_popup(
            "ผลการ Full Sync", summary, detail_lines, overall_success
        )

    # =====================================================================
    # ปิดโปรแกรม
    # =====================================================================
    def _on_closing(self):
        panel = getattr(self, "incremental_panel", None)
        if self.sync_lock.locked() or (panel is not None and panel.is_busy()):
            messagebox.showwarning(
                "กำลังซิงค์",
                "มีงานซิงค์กำลังทำงานอยู่ กรุณารอให้เสร็จก่อนปิดโปรแกรม"
            )
            return
        if self.district_sync_window is not None:
            self.district_sync_window.shutdown()
        self._stop_scheduler()
        self._cancel_database_status_refresh()
        if self._process_monitor_after_id is not None:
            self.root.after_cancel(self._process_monitor_after_id)
            self._process_monitor_after_id = None
        # หยุดตัวระบายคิวทั้งหมดและวงจรกะพริบ ไม่ให้งานค้างหลังปิดหน้าต่าง
        for _attr in ("_import_event_after_id", "_data_flow_after_id", "_db_conn_blink_job"):
            _job = getattr(self, _attr, None)
            if _job is not None:
                try:
                    self.root.after_cancel(_job)
                except (tk.TclError, RuntimeError):
                    pass
                setattr(self, _attr, None)
        if self._process_monitor_handler is not None:
            logging.getLogger().removeHandler(self._process_monitor_handler)
            self._process_monitor_handler.close()
            self._process_monitor_handler = None
        for job in (self.vpn_blink_job,):
            if job is not None:
                self.root.after_cancel(job)
        self.root.destroy()


def main():
    # In windowed (--noconsole) builds sys.stdout/sys.stderr are None. A stray
    # print() or Tkinter's own error report would then raise and kill the whole
    # process, so redirect them to a file before anything else runs.
    if getattr(sys, "frozen", False) and (sys.stdout is None or sys.stderr is None):
        try:
            console_sink = open(
                os.path.join(get_app_dir(), "gui_errors.log"), "a",
                encoding="utf-8", buffering=1,
            )
        except OSError:
            console_sink = open(os.devnull, "w", encoding="utf-8")
        if sys.stdout is None:
            sys.stdout = console_sink
        if sys.stderr is None:
            sys.stderr = console_sink

    # Configure logging first (must be done after chdir in frozen mode)
    setup_logging()

    root = tk.Tk()
    root.withdraw()

    def _report_callback_exception(exc, val, tb):
        # A callback error must never terminate the windowed application.
        import traceback
        detail = "".join(traceback.format_exception(exc, val, tb))
        try:
            log_error(f"[GUI Callback Error] {val}. Details: {detail}")
        except Exception:
            pass
        try:
            print(detail, file=sys.stderr)
        except Exception:
            pass

    root.report_callback_exception = _report_callback_exception
    app = JHCISPersonSyncApp(root)
    root.update_idletasks()
    root.deiconify()
    root.mainloop()


if __name__ == "__main__":
    try:
        main()
    except Exception as e:
        import traceback
        error_log = os.path.join(get_app_dir(), "startup_error.log")
        with open(error_log, "w", encoding="utf-8") as f:
            f.write(f"Startup error at {datetime.now()}:\n")
            f.write(traceback.format_exc())
        # Also try to show error in a message box if tkinter is available
        try:
            import tkinter.messagebox as mb
            mb.showerror(
                "เริ่มโปรแกรมไม่สำเร็จ",
                f"เกิดข้อผิดพลาดขณะเริ่มโปรแกรม:\n\n{e}\n\n"
                f"บันทึกรายละเอียดไว้ที่ {error_log}",
            )
        except:
            pass
        sys.exit(1)