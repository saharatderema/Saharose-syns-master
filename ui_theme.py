#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
SAHARose Sync Master - UI Design System
"""

import tkinter as tk
import tkinter.font as tkfont
from tkinter import ttk
from typing import Dict, Any
import logging
import ttkbootstrap as bootstrap

_appearance_mode = "dark"


class Colors:
    # ใช้เป็นสีข้อความบนปุ่มสีเข้ม/แถบสี (ต้องเป็นสีขาวเสมอทั้ง 2 ธีม)
    ON_ACCENT = "#FFFFFF"

    # ===== Light theme (ค่าเริ่มต้น) — โทน iOS ขาวล้วน: เบา ใส โมเดิร์น =====
    # พื้นหลังขาว #FFFFFF, การ์ดขาวขอบจาง, ตัวหนังสือ #1D1D1F,
    # สีหลักน้ำเงิน iOS #0071E3, เส้นขอบจางแบบ separator
    PRIMARY = "#0071E3"
    PRIMARY_HOVER = "#0066CC"
    PRIMARY_LIGHT = "#EAF3FF"
    PRIMARY_STRONG = "#005BB5"
    SECONDARY = "#86868B"
    SECONDARY_HOVER = "#6E6E73"
    SECONDARY_LIGHT = "#F2F2F7"
    SUCCESS = "#248A3D"
    SUCCESS_LIGHT = "#E6F4EA"
    SUCCESS_STRONG = "#1E7A34"
    WARNING = "#B25F00"
    WARNING_LIGHT = "#FFF3E0"
    WARNING_STRONG = "#8A4B00"
    DANGER = "#D70015"
    DANGER_HOVER = "#B80012"
    DANGER_LIGHT = "#FDECEA"
    DANGER_STRONG = "#A50011"
    INFO = "#0080C8"
    INFO_LIGHT = "#E0F2F7"
    INFO_STRONG = "#00629A"
    TEAL = "#0E7C86"
    TEAL_HOVER = "#0A6570"
    TEAL_LIGHT = "#E0F2F4"
    TEAL_STRONG = "#09545C"
    ORANGE = "#E86A00"
    ORANGE_HOVER = "#C75A00"
    ORANGE_LIGHT = "#FFF0E2"
    ORANGE_STRONG = "#9A4A00"
    WHITE = "#FFFFFF"
    GRAY_50 = "#FAFAFC"
    GRAY_100 = "#F5F5F7"
    GRAY_200 = "#E5E5EA"
    GRAY_300 = "#D1D1D6"
    GRAY_400 = "#AEAEB2"
    GRAY_500 = "#8E8E93"
    GRAY_600 = "#6C6C70"
    GRAY_700 = "#48484A"
    GRAY_800 = "#2C2C2E"
    GRAY_900 = "#1D1D1F"
    GRAY_950 = "#000000"
    BG_PRIMARY = "#FFFFFF"
    BG_SECONDARY = WHITE
    BG_TERTIARY = "#F5F5F7"
    BG_INVERSE = GRAY_900
    BORDER_LIGHT = GRAY_200
    BORDER_MEDIUM = GRAY_300
    BORDER_STRONG = GRAY_400
    TEXT_PRIMARY = GRAY_900
    TEXT_SECONDARY = "#6E6E73"
    TEXT_MUTED = "#86868B"
    TEXT_INVERSE = WHITE
    TEXT_LINK = PRIMARY

    # Status Colors
    STATUS_ONLINE = SUCCESS
    STATUS_OFFLINE = DANGER
    STATUS_WARNING = WARNING
    STATUS_PENDING = INFO
    STATUS_SYNCING = PRIMARY
    STATUS_IDLE = GRAY_400

    # ===== Dark theme — โทน iOS Dark: พื้นดำ #000000, การ์ด #1C1C1E, เส้นขอบ #38383A =====
    _DARK = {
        "PRIMARY": "#0A84FF", "PRIMARY_HOVER": "#409CFF",
        "PRIMARY_LIGHT": "#0A2A4A", "PRIMARY_STRONG": "#7FB8FF",
        "SECONDARY": "#98989D", "SECONDARY_HOVER": "#AEAEB2",
        "SECONDARY_LIGHT": "#2C2C2E",
        "SUCCESS": "#30D158", "SUCCESS_LIGHT": "#0F3D22", "SUCCESS_STRONG": "#7DE49A",
        "WARNING": "#FF9F0A", "WARNING_LIGHT": "#4A2E00", "WARNING_STRONG": "#FFC266",
        "DANGER": "#FF453A", "DANGER_HOVER": "#FF6961",
        "DANGER_LIGHT": "#4A1614", "DANGER_STRONG": "#FFA39E",
        "INFO": "#64D2FF", "INFO_LIGHT": "#0B3546", "INFO_STRONG": "#9BE4FF",
        "TEAL": "#40C8E0", "TEAL_HOVER": "#6FD8EC",
        "TEAL_LIGHT": "#0B3B42", "TEAL_STRONG": "#9AE8F5",
        "ORANGE": "#FF9F0A", "ORANGE_HOVER": "#FFB340",
        "ORANGE_LIGHT": "#4A2E00", "ORANGE_STRONG": "#FFC266",
        "WHITE": "#1C1C1E",
        "GRAY_50": "#1C1C1E", "GRAY_100": "#2C2C2E", "GRAY_200": "#38383A",
        "GRAY_300": "#48484A", "GRAY_400": "#636366", "GRAY_500": "#98989D",
        "GRAY_600": "#AEAEB2", "GRAY_700": "#C7C7CC", "GRAY_800": "#E5E5EA",
        "GRAY_900": "#F5F5F7", "GRAY_950": "#FFFFFF",
        "BG_PRIMARY": "#000000", "BG_SECONDARY": "#1C1C1E",
        "BG_TERTIARY": "#2C2C2E", "BG_INVERSE": "#F5F5F7",
        "BORDER_LIGHT": "#2C2C2E", "BORDER_MEDIUM": "#38383A",
        "BORDER_STRONG": "#48484A",
        "TEXT_PRIMARY": "#F5F5F7", "TEXT_SECONDARY": "#AEAEB2",
        "TEXT_MUTED": "#98989D", "TEXT_INVERSE": "#000000",
        "TEXT_LINK": "#0A84FF",
    }

    _LIGHT = {
        "PRIMARY": "#0071E3", "PRIMARY_HOVER": "#0066CC",
        "PRIMARY_LIGHT": "#EAF3FF", "PRIMARY_STRONG": "#005BB5",
        "SECONDARY": "#86868B", "SECONDARY_HOVER": "#6E6E73",
        "SECONDARY_LIGHT": "#F2F2F7",
        "SUCCESS": "#248A3D", "SUCCESS_LIGHT": "#E6F4EA", "SUCCESS_STRONG": "#1E7A34",
        "WARNING": "#B25F00", "WARNING_LIGHT": "#FFF3E0", "WARNING_STRONG": "#8A4B00",
        "DANGER": "#D70015", "DANGER_HOVER": "#B80012",
        "DANGER_LIGHT": "#FDECEA", "DANGER_STRONG": "#A50011",
        "INFO": "#0080C8", "INFO_LIGHT": "#E0F2F7", "INFO_STRONG": "#00629A",
        "TEAL": "#0E7C86", "TEAL_HOVER": "#0A6570",
        "TEAL_LIGHT": "#E0F2F4", "TEAL_STRONG": "#09545C",
        "ORANGE": "#E86A00", "ORANGE_HOVER": "#C75A00",
        "ORANGE_LIGHT": "#FFF0E2", "ORANGE_STRONG": "#9A4A00",
        "WHITE": "#FFFFFF",
        "GRAY_50": "#FAFAFC", "GRAY_100": "#F5F5F7", "GRAY_200": "#E5E5EA",
        "GRAY_300": "#D1D1D6", "GRAY_400": "#AEAEB2", "GRAY_500": "#8E8E93",
        "GRAY_600": "#6C6C70", "GRAY_700": "#48484A", "GRAY_800": "#2C2C2E",
        "GRAY_900": "#1D1D1F", "GRAY_950": "#000000",
        "BG_PRIMARY": "#FFFFFF", "BG_SECONDARY": "#FFFFFF",
        "BG_TERTIARY": "#F5F5F7", "BG_INVERSE": "#1D1D1F",
        "BORDER_LIGHT": "#E5E5EA", "BORDER_MEDIUM": "#D1D1D6",
        "BORDER_STRONG": "#AEAEB2",
        "TEXT_PRIMARY": "#1D1D1F", "TEXT_SECONDARY": "#6E6E73",
        "TEXT_MUTED": "#86868B", "TEXT_INVERSE": "#FFFFFF",
        "TEXT_LINK": "#0071E3",
    }

    @classmethod
    def apply_mode(cls, mode):
        palette = cls._DARK if (mode or "").lower() == "dark" else cls._LIGHT
        for name, value in palette.items():
            setattr(cls, name, value)
        cls.STATUS_ONLINE = cls.SUCCESS
        cls.STATUS_OFFLINE = cls.DANGER
        cls.STATUS_WARNING = cls.WARNING
        cls.STATUS_PENDING = cls.INFO
        cls.STATUS_SYNCING = cls.PRIMARY
        cls.STATUS_IDLE = cls.GRAY_400


class Typography:
    FONT_FAMILY_SANS = "Leelawadee UI"
    FONT_FAMILY_MONO = "Consolas"
    FONT_FAMILY_THAI = FONT_FAMILY_SANS
    FONT_FAMILY_BASE = FONT_FAMILY_SANS
    FONT_FAMILY_MONO_BASE = FONT_FAMILY_MONO
    SIZE_XS = 9
    SIZE_SM = 10
    SIZE_BASE = 10
    SIZE_LG = 11
    SIZE_XL = 12
    SIZE_2XL = 12
    SIZE_3XL = 16
    SIZE_4XL = 20
    WEIGHT_NORMAL = "normal"
    WEIGHT_MEDIUM = "bold"
    WEIGHT_BOLD = "bold"

    @classmethod
    def configure(cls, root: tk.Tk):
        setup_default_fonts(root)

    @classmethod
    def get_font(
        cls, size: int, weight: str = WEIGHT_NORMAL, family: str = None
    ) -> tkfont.Font:
        fam = family or cls.FONT_FAMILY_BASE
        return tkfont.Font(family=fam, size=size, weight=weight)

    CAPTION = (FONT_FAMILY_BASE, SIZE_XS, WEIGHT_NORMAL)
    LABEL = (FONT_FAMILY_BASE, SIZE_SM, WEIGHT_MEDIUM)
    BODY = (FONT_FAMILY_BASE, SIZE_BASE, WEIGHT_NORMAL)
    BODY_BOLD = (FONT_FAMILY_BASE, SIZE_BASE, WEIGHT_BOLD)
    BODY_LG = (FONT_FAMILY_BASE, SIZE_LG, WEIGHT_NORMAL)
    SUBHEADING = (FONT_FAMILY_BASE, SIZE_XL, WEIGHT_MEDIUM)
    HEADING = (FONT_FAMILY_BASE, SIZE_2XL, WEIGHT_BOLD)
    TITLE = (FONT_FAMILY_BASE, SIZE_3XL, WEIGHT_BOLD)
    HERO = (FONT_FAMILY_BASE, SIZE_4XL, WEIGHT_BOLD)
    MONO_SM = (FONT_FAMILY_MONO_BASE, SIZE_SM, WEIGHT_NORMAL)
    MONO_BASE = (FONT_FAMILY_MONO_BASE, SIZE_BASE, WEIGHT_NORMAL)
    MONO_LG = (FONT_FAMILY_MONO_BASE, SIZE_LG, WEIGHT_NORMAL)


FONT_SPECS = {
    "H1": (16, "bold"),
    "H2": (12, "bold"),
    "H3": (12, "bold"),
    "BODY": (10, "normal"),
    "BODY_BOLD": (10, "bold"),
    "CAPTION": (9, "normal"),
    "BUTTON": (10, "bold"),
}
FONTS: Dict[str, tkfont.Font] = {}


class Spacing:
    BASE = 8
    NONE = 0
    XXXS = 4
    XXS = 8
    XS = 8
    SM = 16
    MD = 24
    LG = 32
    XL = 40
    XXL = 48
    XXXL = 64
    XXXXL = 80
    PAGE_PADDING = 24
    SECTION_GAP = 24
    CARD_PADDING = 24
    BUTTON_GAP = 16
    FORM_GAP = 16
    CONTENT_MAX_WIDTH = 1200  # Max content width for readability


class VSpacing:
    """Compact vertical gaps; input padding remains unchanged for Thai text."""

    BASE = 4
    NONE = 0
    XXXS = 2
    XXS = 4
    XS = 4
    SM = 8
    MD = 12
    LG = 16
    XL = 20
    XXL = 24
    XXXL = 32
    XXXXL = 40
    PAGE_PADDING = 12
    SECTION_GAP = 12
    CARD_PADDING = 12
    BUTTON_GAP = 8
    FORM_GAP = 8


def setup_default_fonts(root: tk.Tk) -> str:
    try:
        installed_fonts = {
            family.casefold(): family for family in tkfont.families(root)
        }
    except tk.TclError:
        installed_fonts = {}

    default_family = tkfont.nametofont(
        "TkDefaultFont", root=root
    ).actual("family")
    family = next(
        (
            installed_fonts[name.casefold()]
            for name in ("Sarabun", "Prompt", "Leelawadee UI", "Tahoma", "Segoe UI")
            if name.casefold() in installed_fonts
        ),
        installed_fonts.get("segoe ui", default_family),
    )
    default_mono = tkfont.nametofont(
        "TkFixedFont", root=root
    ).actual("family")
    mono_family = next(
        (
            installed_fonts[name.casefold()]
            for name in ("Cascadia Mono", "Consolas", "Courier New")
            if name.casefold() in installed_fonts
        ),
        default_mono,
    )
    FONTS.clear()
    FONTS.update({
        name: tkfont.Font(root=root, family=family, size=size, weight=weight)
        for name, (size, weight) in FONT_SPECS.items()
    })
    FONTS.update({
        "BODY_LG": tkfont.Font(root=root, family=family, size=11, weight="normal"),
        "HERO": tkfont.Font(root=root, family=family, size=20, weight="bold"),
        "MONO": tkfont.Font(root=root, family=mono_family, size=10, weight="normal"),
        "MONO_CAPTION": tkfont.Font(root=root, family=mono_family, size=9, weight="normal"),
        "SQL": tkfont.Font(
            root=root, family=family, size=10, weight="normal"
        ),
    })

    Typography.FONT_FAMILY_SANS = family
    Typography.FONT_FAMILY_THAI = family
    Typography.FONT_FAMILY_BASE = family
    Typography.FONT_FAMILY_MONO = mono_family
    Typography.FONT_FAMILY_MONO_BASE = mono_family
    Typography.SIZE_XS = 9
    Typography.SIZE_SM = 10
    Typography.SIZE_BASE = 10
    Typography.SIZE_LG = 11
    Typography.SIZE_XL = 12
    Typography.SIZE_2XL = 12
    Typography.SIZE_3XL = 16
    Typography.SIZE_4XL = 20
    Typography.CAPTION = FONTS["CAPTION"]
    Typography.LABEL = FONTS["BUTTON"]
    Typography.BODY = FONTS["BODY"]
    Typography.BODY_BOLD = FONTS["BODY_BOLD"]
    Typography.BODY_LG = FONTS["BODY_LG"]
    Typography.SUBHEADING = FONTS["H3"]
    Typography.HEADING = FONTS["H2"]
    Typography.TITLE = FONTS["H1"]
    Typography.HERO = FONTS["HERO"]
    Typography.MONO_SM = FONTS["MONO_CAPTION"]
    Typography.MONO_BASE = FONTS["MONO"]
    Typography.MONO_LG = FONTS["MONO"]

    _configure_font_styles(root)
    return family


def _configure_font_styles(root):
    root.option_add("*Font", FONTS["BODY"])
    style = ttk.Style(root)
    style.configure("TButton", font=FONTS["BUTTON"])
    style.configure("TLabel", font=FONTS["BODY"])
    style.configure("TEntry", font=FONTS["BODY"], padding=(8, 8))
    style.configure("TCheckbutton", font=FONTS["BODY"])
    style.configure("TRadiobutton", font=FONTS["BODY"])
    style.configure("Treeview", font=FONTS["BODY"], rowheight=30)
    style.configure("Treeview.Heading", font=FONTS["H3"])


def get_font(role: str) -> tkfont.Font:
    try:
        return FONTS[role.upper()]
    except KeyError as error:
        raise ValueError(f"Unknown font role: {role}") from error


class Icons:
    HOME = "🏠"
    SETTINGS = "⚙️"
    DATABASE = "🗄️"
    SERVER = "🖥️"
    CLOUD = "☁️"
    NETWORK = "🌐"
    VPN = "🔒"
    PLAY = "▶️"
    PAUSE = "⏸️"
    STOP = "⏹️"
    REFRESH = "🔄"
    SYNC = "🔄"
    DOWNLOAD = "⬇️"
    UPLOAD = "⬆️"
    SEARCH = "🔍"
    FILTER = "🔎"
    ADD = "➕"
    EDIT = "✏️"
    DELETE = "🗑️"
    COPY = "📋"
    EXPORT = "📤"
    IMPORT = "📥"
    PRINT = "🖨️"
    SAVE = "💾"
    SUCCESS = "✅"
    ERROR = "❌"
    WARNING = "⚠️"
    INFO = "ℹ️"
    PENDING = "⏳"
    LOADING = "⏳"
    ONLINE = "🟢"
    OFFLINE = "🔴"
    CHECK = "✓"
    CROSS = "✗"
    TABLE = "📊"
    CHART = "📈"
    LIST = "📋"
    ROW = "📄"
    COLUMN = "📑"
    MAPPING = "🔗"
    PIPELINE = "🔧"
    CLOCK = "🕐"
    CALENDAR = "📅"
    SCHEDULE = "⏰"
    TIMER = "⏱️"
    CHEVRON_RIGHT = "▶"
    CHEVRON_DOWN = "▼"
    CHEVRON_LEFT = "◀"
    CHEVRON_UP = "▲"
    DOTS = "⋯"
    MORE = "⋮"
    CLOSE = "✕"
    MINIMIZE = "—"
    MAXIMIZE = "□"
    EXPAND = "⤢"
    COLLAPSE = "⤡"
    HOSPITAL = "🏥"
    CLINIC = "🏥"
    PATIENT = "👤"
    DOCTOR = "👨‍⚕️"
    MEDICAL = "🩺"
    PRESCRIPTION = "💊"
    LAB = "🧪"
    VACCINE = "💉"
    BELL = "🔔"
    BELL_OFF = "🔕"
    TELEGRAM = "📱"
    LINE = "💬"
    EMAIL = "📧"
    FOLDER = "📁"
    FILE = "📄"
    SQL = "💾"
    LOG = "📝"
    CONFIG = "🔧"



class ThemeManager:
    def __init__(self, root: tk.Tk, theme=None):
        self.root = root
        default_theme = "darkly" if _appearance_mode == "dark" else "flatly"
        self.style = bootstrap.Style(theme=default_theme)
        self._current_theme = default_theme
        self._custom_styles = {}
        self.error = None
        Typography.configure(self.root)
        try:
            self.set_theme(theme or default_theme)
        except (tk.TclError, ValueError) as error:
            self.error = f"ไม่สามารถใช้ธีม {theme}: {error}"
            logging.error(self.error)
            self.set_theme(default_theme)

    def _setup_base_theme(self):
        self.root.configure(background=Colors.BG_PRIMARY)
        _configure_font_styles(self.root)
        # ตารางสไตล์ iOS: พื้นการ์ดขาว/ดำอ่อน, เส้นคั่นจาง, หัวตารางเทาอ่อน
        self.style.configure("Treeview", font=FONTS["BODY"], rowheight=28,
                             background=Colors.BG_SECONDARY, fieldbackground=Colors.BG_SECONDARY,
                             foreground=Colors.TEXT_PRIMARY, borderwidth=0)
        self.style.configure("Compact.Treeview", font=FONTS["BODY"], rowheight=28,
                             background=Colors.BG_SECONDARY, fieldbackground=Colors.BG_SECONDARY,
                             foreground=Colors.TEXT_PRIMARY, borderwidth=0)
        self.style.configure("Treeview.Heading", font=FONTS["H3"],
                             background=Colors.BG_TERTIARY, foreground=Colors.TEXT_SECONDARY,
                             relief="flat", padding=(8, 4))
        self.style.configure("Compact.Treeview.Heading", font=FONTS["BUTTON"],
                             background=Colors.BG_TERTIARY, foreground=Colors.TEXT_SECONDARY,
                             relief="flat", padding=(8, 4))
        self.style.map("Treeview", background=[("selected", Colors.PRIMARY_LIGHT)],
                       foreground=[("selected", Colors.PRIMARY_STRONG)])
        self.style.layout("Treeview", [("Treeview.treearea", {"sticky": "nswe"})])
        # แถบเลื่อนเรียบแบบ iOS: แท่งเทาจางบนรางใส พื้นหลังเดียวกับหน้าจอ
        self.style.configure("Vertical.TScrollbar", width=10, borderwidth=0, relief="flat",
                             background=Colors.GRAY_300, troughcolor=Colors.BG_PRIMARY,
                             arrowcolor=Colors.TEXT_MUTED)
        self.style.configure("Horizontal.TScrollbar", height=10, borderwidth=0, relief="flat",
                             background=Colors.GRAY_300, troughcolor=Colors.BG_PRIMARY,
                             arrowcolor=Colors.TEXT_MUTED)
        # ช่องกรอกแบบ iOS: พื้นขาว/การ์ด, ขอบจาง, ตัวหนังสือเข้ม
        for _entry_style in ("TEntry", "TCombobox", "TSpinbox"):
            try:
                self.style.configure(_entry_style, fieldbackground=Colors.BG_SECONDARY,
                                     foreground=Colors.TEXT_PRIMARY,
                                     bordercolor=Colors.BORDER_MEDIUM, lightcolor=Colors.BORDER_MEDIUM,
                                     darkcolor=Colors.BORDER_MEDIUM, padding=(6, 4))
            except tk.TclError:
                pass
        # ปุ่มหลักและปุ่มรองแบบ iOS: มน เรียบ สีน้ำเงิน #0071E3 / เทาจาง
        self.style.configure("TButton", padding=(12, 5), relief="flat")
        self.style.configure("Primary.TButton", background=Colors.PRIMARY,
                             foreground=Colors.ON_ACCENT, padding=(14, 6), relief="flat")
        self.style.map("Primary.TButton",
                       background=[("active", Colors.PRIMARY_HOVER), ("disabled", Colors.GRAY_300)],
                       foreground=[("disabled", Colors.TEXT_MUTED)])
        self.style.configure("Secondary.TButton", background=Colors.BG_TERTIARY,
                             foreground=Colors.TEXT_PRIMARY, padding=(12, 5), relief="flat")
        self.style.map("Secondary.TButton",
                       background=[("active", Colors.GRAY_200), ("disabled", Colors.BG_TERTIARY)],
                       foreground=[("disabled", Colors.TEXT_MUTED)])
        self.style.configure("Success.TButton", background=Colors.SUCCESS,
                             foreground=Colors.ON_ACCENT, padding=(14, 6), relief="flat")
        self.style.configure("Danger.TButton", background=Colors.DANGER,
                             foreground=Colors.ON_ACCENT, padding=(14, 6), relief="flat")
        self.style.configure("Warning.TButton", background=Colors.WARNING,
                             foreground=Colors.ON_ACCENT, padding=(14, 6), relief="flat")
        self.style.configure("Info.TButton", background=Colors.INFO,
                             foreground=Colors.ON_ACCENT, padding=(14, 6), relief="flat")
        self.style.configure("Teal.TButton", background=Colors.TEAL,
                             foreground=Colors.ON_ACCENT, padding=(14, 6), relief="flat")
        self.style.configure("Orange.TButton", background=Colors.ORANGE,
                             foreground=Colors.ON_ACCENT, padding=(14, 6), relief="flat")
        self.style.configure("Ghost.TButton", background=Colors.BG_SECONDARY,
                             foreground=Colors.PRIMARY, padding=(12, 5), relief="flat")
        try:
            self.style.configure("TNotebook", background=Colors.BG_PRIMARY, borderwidth=0)
            self.style.configure("TNotebook.Tab", font=FONTS["BODY"], padding=(16, 5),
                                 background=Colors.GRAY_100, foreground=Colors.TEXT_SECONDARY)
            self.style.map("TNotebook.Tab",
                           background=[("selected", Colors.BG_SECONDARY)],
                           foreground=[("selected", Colors.TEXT_PRIMARY)])
        except tk.TclError:
            pass
        for name, (foreground, font_role) in _LABEL_STYLES.items():
            self.style.configure(name, foreground=foreground, font=FONTS[font_role])
        for name, (background, _radius, _border) in _FRAME_STYLES.items():
            self.style.configure(name, background=background)
            if name.endswith(".TLabelframe"):
                self.style.configure(
                    f"{name}.Label", background=background,
                    foreground=Colors.TEXT_PRIMARY, font=FONTS["H3"],
                )
        self.style.configure("Section.TFrame", background=Colors.BG_PRIMARY)

    def get_style(self, style_name: str) -> Dict[str, Any]:
        return self._custom_styles.get(style_name, {})
    
    def register_style(self, name: str, **kwargs):
        self.style.configure(name, **kwargs)
        self._custom_styles[name] = kwargs
    
    def apply_to_widget(self, widget: tk.Widget, style_name: str):
        widget.configure(style=style_name)
    
    def set_theme(self, theme: str):
        self.style.theme_use(theme)
        apply_appearance_mode(self.style.theme.mode)
        self._setup_base_theme()
        for name, options in self._custom_styles.items():
            self.style.configure(name, **options)
        self._current_theme = theme
        pending = [self.root]
        while pending:
            widget = pending.pop()
            pending.extend(widget.winfo_children())
            if isinstance(widget, TkListbox):
                widget._update_theme()
            elif isinstance(widget, ZebraTreeview):
                widget._update_stripe_color()

    def available_themes(self):
        return sorted(set(self.style.theme_names()) | {"flatly", "darkly"})
    
    @property
    def current_theme(self) -> str:
        return self._current_theme


def _build_style_tables():
    global _LABEL_STYLES, _FRAME_STYLES
    _LABEL_STYLES = {
        "Heading.TLabel": (Colors.TEXT_PRIMARY, "H3"),
        "Title.TLabel": (Colors.TEXT_PRIMARY, "H1"),
        "Hero.TLabel": (Colors.TEXT_PRIMARY, "HERO"),
        "Muted.TLabel": (Colors.TEXT_MUTED, "BODY"),
        "Secondary.TLabel": (Colors.TEXT_SECONDARY, "BODY"),
        "Caption.TLabel": (Colors.TEXT_MUTED, "CAPTION"),
        "Success.TLabel": (Colors.SUCCESS, "BODY"),
        "Warning.TLabel": (Colors.WARNING, "BODY"),
        "Danger.TLabel": (Colors.DANGER, "BODY"),
        "Info.TLabel": (Colors.INFO, "BODY"),
        "SidebarHeader.TLabel": (Colors.PRIMARY, "H2"),
        "SidebarCaption.TLabel": (Colors.TEXT_MUTED, "CAPTION"),
        "Statusbar.TLabel": (Colors.TEXT_SECONDARY, "CAPTION"),
        "Toast.TLabel": (Colors.TEXT_SECONDARY, "BODY"),
        "Toast.Success.TLabel": (Colors.SUCCESS_STRONG, "BODY"),
        "Toast.Warning.TLabel": (Colors.WARNING_STRONG, "BODY"),
        "Toast.Error.TLabel": (Colors.DANGER_STRONG, "BODY"),
        "Toast.Info.TLabel": (Colors.PRIMARY_STRONG, "BODY"),
    }

    _FRAME_STYLES = {
        "App.TFrame": (Colors.BG_PRIMARY, 0, 0),
        "Content.TFrame": (Colors.BG_PRIMARY, 0, 0),
        "Sidebar.TFrame": (Colors.BG_SECONDARY, 0, 0),
        "Statusbar.TFrame": (Colors.BG_SECONDARY, 0, 0),
        "Card.TFrame": (Colors.BG_SECONDARY, 12, 1),
        "Card.TLabelframe": (Colors.BG_SECONDARY, 12, 1),
        "Elevated.TFrame": (Colors.BG_SECONDARY, 12, 0),
        "Section.TLabelframe": (Colors.BG_PRIMARY, 0, 0),
        "Neutral.TFrame": (Colors.GRAY_100, 8, 0),
        "Success.TFrame": (Colors.SUCCESS_LIGHT, 8, 0),
        "Warning.TFrame": (Colors.WARNING_LIGHT, 8, 0),
        "Danger.TFrame": (Colors.DANGER_LIGHT, 8, 0),
        "Info.TFrame": (Colors.INFO_LIGHT, 8, 0),
    }


_build_style_tables()


def apply_appearance_mode(mode):
    """สลับธีม Light/Dark และอัปเดตสีทั้งหมด (ควรเรียกก่อนสร้าง Widget)."""
    global _appearance_mode
    mode = (mode or "dark").lower()
    _appearance_mode = "dark" if mode == "dark" else "light"
    Colors.apply_mode(mode)
    _build_style_tables()


class BootstrapButton(bootstrap.Button):
    def __init__(self, master=None, **kwargs):
        style_name = kwargs.pop("style", None)
        variants = {
            "Primary.TButton": "primary",
            "Small.Primary.TButton": "primary",
            "Large.Primary.TButton": "primary",
            "Secondary.TButton": "secondary-outline",
            "Small.Secondary.TButton": "secondary-outline",
            "Ghost.TButton": "primary-outline",
            "Small.TButton": "secondary-outline",
            "Danger.TButton": "danger-outline",
            "Small.Danger.TButton": "danger-outline",
            "Success.TButton": "success",
            "Small.Success.TButton": "success",
            "Warning.TButton": "warning",
            "Teal.TButton": "info",
            "Orange.TButton": "warning",
            "Info.TButton": "info",
        }
        kwargs.setdefault("bootstyle", variants.get(style_name, "secondary-outline"))
        height = kwargs.pop("height", None)
        if height is not None:
            kwargs.setdefault("padding", (10, max(4, (height - 24) // 2)))
        super().__init__(master, **kwargs)


class BootstrapLabelFrame(bootstrap.LabelFrame):
    def __init__(self, master=None, **kwargs):
        padding = kwargs.get("padding", 12)
        if isinstance(padding, (int, float)):
            kwargs["padding"] = (padding, int(padding / 2))
        elif isinstance(padding, (tuple, list)) and len(padding) in (1, 2):
            vertical = padding[1] if len(padding) == 2 else padding[0]
            kwargs["padding"] = (padding[0], int(vertical / 2))
        kwargs.setdefault("style", "Card.TLabelframe")
        super().__init__(master, **kwargs)


class BootstrapScrollbar(bootstrap.Scrollbar):
    def __init__(self, master=None, orient=tk.VERTICAL, **kwargs):
        orientation = kwargs.pop("orientation", orient)
        kwargs.setdefault("bootstyle", "round")
        super().__init__(master, orient=orientation, **kwargs)


class ScrollableFrame(bootstrap.ScrolledFrame):
    def __init__(self, master=None, **kwargs):
        for option in (
            "fg_color", "corner_radius", "border_width", "border_color",
            "scrollbar_button_color", "scrollbar_button_hover_color",
        ):
            kwargs.pop(option, None)
        kwargs.setdefault("bootstyle", "round")
        super().__init__(master, **kwargs)

    def yview_scroll(self, units, what):
        self._canvas.yview_scroll(units, what)


class Tabview(bootstrap.Notebook):
    def __init__(self, master=None, **kwargs):
        kwargs.pop("corner_radius", None)
        super().__init__(master, **kwargs)
        self._tabs_by_name = {}

    def add(self, name):
        if name in self._tabs_by_name:
            raise ValueError(f"Duplicate tab: {name}")
        frame = bootstrap.Frame(self)
        super().add(frame, text=name)
        self._tabs_by_name[name] = frame
        return frame

    def set(self, name):
        self.select(self._tabs_by_name[name])


class ThemedToplevel(bootstrap.Toplevel):
    def __init__(self, master=None, **kwargs):
        super().__init__(master=master, **kwargs)


class ScrolledText(bootstrap.ScrolledText):
    def __init__(self, master=None, **kwargs):
        height = kwargs.get("height")
        if isinstance(height, (int, float)) and height >= 100:
            kwargs["height"] = max(1, int(height / 24))
        for option in ("fg_color", "border_color", "corner_radius", "border_width"):
            kwargs.pop(option, None)
        kwargs.setdefault("font", FONTS["BODY"])
        kwargs.setdefault("bootstyle", "round")
        kwargs.setdefault("hbar", kwargs.get("wrap") == tk.NONE)
        super().__init__(master, **kwargs)

    def bind(self, sequence=None, func=None, add=None):
        if sequence == "<<Modified>>" and "_text" in self.__dict__:
            return self.text.bind(sequence, func, add)
        return super().bind(sequence, func, add)


class ZebraTreeview(ttk.Treeview):
    _stripe_tag = "__zebra_odd"

    def __init__(self, master=None, **kwargs):
        super().__init__(master, **kwargs)
        self._stripe_job = None
        self._update_stripe_color()
        self.bind("<<ThemeChanged>>", self._update_stripe_color, add="+")

    def _update_stripe_color(self, event=None):
        # แถวสลับสีแบบ iOS: สลับขาว/เทาอ่อนจางมาก (dark: การ์ดเข้มขึ้นเล็กน้อย)
        self.tag_configure(self._stripe_tag, background=Colors.GRAY_50)

    def _schedule_stripes(self):
        # หลังแทรก/ลบจำนวนมาก ให้จัดแถบเฉพาะแถวที่เห็นผล (กัน O(n²) ตอนโหลดรายการ)
        if self._stripe_job is None:
            self._stripe_job = self.after_idle(self._update_stripes)

    def _update_stripes(self):
        self._stripe_job = None
        parents = [""]
        while parents:
            parent = parents.pop()
            children = self.get_children(parent)
            for index, item in enumerate(children):
                parents.append(item)
                current = tuple(self.item(item, "tags"))
                without = tuple(t for t in current if t != self._stripe_tag)
                desired = without + ((self._stripe_tag,) if index % 2 else ())
                if desired != current:
                    self.item(item, tags=desired)

    def insert(self, parent, index, iid=None, **kwargs):
        item = super().insert(parent, index, iid=iid, **kwargs)
        # จัดแถบเฉพาะแถวที่เพิ่งแทรกทันที (เลิกสแกนทั้งต้นไม้ทุกครั้ง)
        # ตำแหน่งแถวหาได้จากลำดับลูกของ parent — ถูก O(1) ต่อแถวโดยเฉลี่ยเมื่อแทรกท้าย
        try:
            siblings = self.get_children(parent)
            pos = siblings.index(item) if item in siblings else -1
        except (tk.TclError, ValueError):
            pos = -1
        if pos > 0:
            current = tuple(kwargs.get("tags", ()) or ())
            if self._stripe_tag not in current:
                new_tags = current + (self._stripe_tag,)
                try:
                    self.item(item, tags=new_tags)
                except tk.TclError:
                    pass
        return item

    def delete(self, *items):
        super().delete(*items)
        self._schedule_stripes()

    def move(self, item, parent, index):
        super().move(item, parent, index)
        self._schedule_stripes()

    def detach(self, *items):
        super().detach(*items)
        self._schedule_stripes()


class TkListbox(tk.Listbox):
    def __init__(self, master=None, **kwargs):
        kwargs.setdefault("font", FONTS["BODY"])
        kwargs.setdefault("background", Colors.WHITE)
        kwargs.setdefault("foreground", Colors.TEXT_PRIMARY)
        kwargs.setdefault("selectbackground", Colors.PRIMARY_LIGHT)
        kwargs.setdefault("selectforeground", Colors.PRIMARY_STRONG)
        kwargs.setdefault("exportselection", False)
        super().__init__(master, **kwargs)
        self.bind("<<ThemeChanged>>", self._update_theme, add="+")

    def _update_theme(self, event=None):
        self.configure(
            background=Colors.WHITE,
            foreground=Colors.TEXT_PRIMARY,
            selectbackground=Colors.PRIMARY_LIGHT,
            selectforeground=Colors.PRIMARY_STRONG,
        )


class _Widgets:
    def __init__(self):
        self.Frame = bootstrap.Frame
        self.LabelFrame = BootstrapLabelFrame
        self.Label = bootstrap.Label
        self.Button = BootstrapButton
        self.Entry = bootstrap.Entry
        self.Combobox = bootstrap.Combobox
        self.Checkbutton = bootstrap.Checkbutton
        self.Radiobutton = bootstrap.Radiobutton
        self.Separator = bootstrap.Separator
        self.Scrollbar = BootstrapScrollbar
        self.ScrollableFrame = ScrollableFrame
        self.Tabview = Tabview
        self.Toplevel = ThemedToplevel
        self.Listbox = TkListbox
        self.Text = ScrolledText
        self.Progressbar = bootstrap.Progressbar
        self.Style = ttk.Style
        self.Treeview = ZebraTreeview
        self.Notebook = ttk.Notebook


widgets = _Widgets()


class ContentStack(bootstrap.Frame):
    """Responsive single-page container with a Notebook-compatible select API."""

    def __init__(self, master, **kwargs):
        super().__init__(master, **kwargs)
        self._pages = []
        self._current_page = None
        self.rowconfigure(0, weight=1)
        self.columnconfigure(0, weight=1)

    def add(self, page: tk.Widget, text: str = ""):
        self._pages.append((page, text))
        page.grid(row=0, column=0, sticky=tk.NSEW)
        if self._current_page is None:
            self._current_page = page
        else:
            page.grid_remove()

    def select(self, page=None):
        if page is None:
            return str(self._current_page) if self._current_page is not None else ""
        target = next(
            (
                widget for widget, _ in self._pages
                if widget == page or str(widget) == str(page)
            ),
            None,
        )
        if target is None:
            raise ValueError("ไม่พบหน้าที่ต้องการแสดง")
        if target != self._current_page:
            if self._current_page is not None:
                self._current_page.grid_remove()
            target.grid()
            self._current_page = target
        self.event_generate("<<NotebookTabChanged>>", when="tail")
        return str(self._current_page)


class TabbedPages(bootstrap.Frame):
    """แท็บหัวเรื่องแบบปุ่มใหญ่ + พื้นที่เนื้อหา (สลับหน้าด้วย grid_remove).

    แต่ละแท็บกำหนดสีเน้น (accent) ได้ เพื่อแยกโซนงานให้ผู้ใช้เห็นชัด
    """

    def __init__(self, master, on_change=None, **kwargs):
        super().__init__(master, **kwargs)
        self._on_change = on_change
        self._tabs = {}
        self._order = []
        self._current = None
        self.columnconfigure(0, weight=1)
        self.rowconfigure(2, weight=1)

        self._header = bootstrap.Frame(self)
        self._header.grid(row=0, column=0, sticky="ew")
        self._rule = bootstrap.Separator(self, orient=tk.HORIZONTAL, bootstyle="primary")
        self._rule.grid(row=1, column=0, sticky="ew", pady=(4, 8))
        # ขนาดพื้นที่เนื้อหาต้องไม่ขึ้นกับหน้าที่แสดงอยู่ ไม่งั้นแท็บที่สูงกว่า
        # จะดันกล่องด้านล่างให้ขยับเมื่อสลับแท็บ — ปิด propagate ให้ grid กำหนดขนาดเอง
        self._body = bootstrap.Frame(self, width=1, height=1)
        self._body.grid_propagate(False)
        self._body.grid(row=2, column=0, sticky="nsew")
        self._body.rowconfigure(0, weight=1)
        self._body.columnconfigure(0, weight=1)

    def add(self, key, text, accent=None):
        page = bootstrap.Frame(self._body)
        page.grid(row=0, column=0, sticky="nsew")
        index = len(self._order)
        button = bootstrap.Button(
            self._header, text=text, padding=(10, 10),
            command=lambda selected=key: self.select(selected),
        )
        button.grid(
            row=0, column=index, sticky="ew", padx=(0 if index == 0 else 8, 0)
        )
        self._header.columnconfigure(index, weight=1, uniform="tabs")
        self._tabs[key] = (
            button, page, "warning" if accent == Colors.ORANGE else "primary"
        )
        self._order.append(key)
        if self._current is None:
            self._current = key
        else:
            page.grid_remove()
        self._paint()
        return page

    def current(self):
        return self._current

    def select(self, key):
        if key not in self._tabs:
            raise ValueError(f"ไม่พบแท็บ: {key}")
        changed = key != self._current
        if changed:
            self._tabs[self._current][1].grid_remove()
            self._tabs[key][1].grid()
            self._current = key
        self._paint()
        if changed and self._on_change is not None:
            self._on_change(key)
        return key

    def _paint(self):
        for key, (button, _page, accent) in self._tabs.items():
            if key == self._current:
                button.configure(bootstyle=accent)
                self._rule.configure(bootstyle=accent)
            else:
                button.configure(bootstyle="secondary-outline")


class SidebarNavigation(bootstrap.Frame):
    def __init__(self, master, content_stack: ContentStack, pages):
        super().__init__(master, style="Sidebar.TFrame", width=236)
        self.content_stack = content_stack
        self.pages = list(pages)
        self.buttons = []
        self.grid_propagate(False)
        self.rowconfigure(2, weight=1)

        bootstrap.Label(
            self,
            text="SAHARose",
            font=FONTS["H2"],
            style="SidebarHeader.TLabel",
        ).grid(row=0, column=0, sticky=tk.W, padx=8)
        bootstrap.Label(
            self,
            text="SYNC MASTER",
            font=FONTS["CAPTION"],
            style="SidebarCaption.TLabel",
        ).grid(row=1, column=0, sticky=tk.W, padx=8, pady=(0, 10))

        menu = bootstrap.Frame(self, style="Sidebar.TFrame")
        menu.grid(row=2, column=0, sticky=tk.NSEW)
        for icon, label, page in self.pages:
            button = bootstrap.Button(
                menu,
                text=f"{icon}   {label}",
                padding=(10, 8),
                command=lambda selected=page: self.content_stack.select(selected),
            )
            button.pack(fill=tk.X, pady=1)
            self.buttons.append((button, page))

        bootstrap.Label(
            self,
            text="ระบบจัดการและซิงค์ข้อมูล",
            font=FONTS["CAPTION"],
            style="SidebarCaption.TLabel",
            wraplength=200,
        ).grid(row=3, column=0, sticky=tk.SW, padx=8, pady=(8, 0))
        self.content_stack.bind(
            "<<NotebookTabChanged>>", self._sync_selected_state, add="+"
        )
        self._sync_selected_state()

    def _sync_selected_state(self, event=None):
        selected = self.content_stack.select()
        for button, page in self.buttons:
            button.configure(bootstyle="primary" if str(page) == selected else "secondary-outline")


class ToastManager:
    def __init__(self, root: tk.Tk, variable: tk.StringVar, label: ttk.Label):
        self.root = root
        self.variable = variable
        self.label = label
        self._after_id = None
        self._generation = 0

    def show(self, message: str, tone: str = "info", duration_ms: int = 4000):
        styles = {
            "success": "Toast.Success.TLabel",
            "warning": "Toast.Warning.TLabel",
            "error": "Toast.Error.TLabel",
            "info": "Toast.Info.TLabel",
        }
        self._generation += 1
        generation = self._generation
        if self._after_id is not None:
            try:
                self.root.after_cancel(self._after_id)
            except tk.TclError:
                pass
        self.label.configure(style=styles.get(tone, styles["info"]))
        self.variable.set(message)
        self._after_id = self.root.after(
            duration_ms, self._clear, generation
        )

    def _clear(self, generation: int):
        if generation != self._generation:
            return
        self.variable.set("")
        self.label.configure(style="Toast.TLabel")
        self._after_id = None



def create_card(parent: tk.Widget, **kwargs) -> ttk.Frame:
    kwargs.setdefault("style", "Card.TFrame")
    return bootstrap.Frame(parent, **kwargs)

def create_elevated_card(parent: tk.Widget, **kwargs) -> ttk.Frame:
    kwargs.setdefault("style", "Elevated.TFrame")
    return bootstrap.Frame(parent, **kwargs)

def create_section(parent: tk.Widget, title: str = None, **kwargs) -> ttk.LabelFrame:
    if title:
        return BootstrapLabelFrame(
            parent, text=title, style="Section.TLabelframe", **kwargs
        )
    return bootstrap.Frame(parent, style="Section.TFrame", **kwargs)

def create_card_section(parent: tk.Widget, title: str = None, **kwargs) -> ttk.LabelFrame:
    if title:
        return BootstrapLabelFrame(
            parent, text=title, style="Card.TLabelframe", **kwargs
        )
    return bootstrap.Frame(parent, style="Card.TFrame", **kwargs)

def create_primary_button(parent: tk.Widget, text: str, command=None, **kwargs) -> ttk.Button:
    return BootstrapButton(parent, text=text, command=command, style="Primary.TButton", **kwargs)

def create_secondary_button(parent: tk.Widget, text: str, command=None, **kwargs) -> ttk.Button:
    return BootstrapButton(parent, text=text, command=command, style="Secondary.TButton", **kwargs)

def create_ghost_button(parent: tk.Widget, text: str, command=None, **kwargs) -> ttk.Button:
    return BootstrapButton(parent, text=text, command=command, style="Ghost.TButton", **kwargs)

def create_danger_button(parent: tk.Widget, text: str, command=None, **kwargs) -> ttk.Button:
    return BootstrapButton(parent, text=text, command=command, style="Danger.TButton", **kwargs)

def create_success_button(parent: tk.Widget, text: str, command=None, **kwargs) -> ttk.Button:
    return BootstrapButton(parent, text=text, command=command, style="Success.TButton", **kwargs)

def create_warning_button(parent: tk.Widget, text: str, command=None, **kwargs) -> ttk.Button:
    return BootstrapButton(parent, text=text, command=command, style="Warning.TButton", **kwargs)

def create_small_button(parent: tk.Widget, text: str, variant: str = "Secondary", command=None, **kwargs) -> ttk.Button:
    style_map = {"Primary": "Small.Primary.TButton", "Secondary": "Small.Secondary.TButton", "Danger": "Small.Danger.TButton", "Success": "Small.Success.TButton", "Ghost": "Small.TButton"}
    return BootstrapButton(parent, text=text, command=command, style=style_map.get(variant, "Small.Secondary.TButton"), **kwargs)

def create_large_button(parent: tk.Widget, text: str, variant: str = "Primary", command=None, **kwargs) -> ttk.Button:
    style_map = {"Primary": "Large.Primary.TButton"}
    return BootstrapButton(parent, text=text, command=command, style=style_map.get(variant, "Large.Primary.TButton"), **kwargs)

def create_heading_label(parent: tk.Widget, text: str, **kwargs) -> ttk.Label:
    return bootstrap.Label(parent, text=text, style="Heading.TLabel", **kwargs)

def create_title_label(parent: tk.Widget, text: str, **kwargs) -> ttk.Label:
    return bootstrap.Label(parent, text=text, style="Title.TLabel", **kwargs)

def create_muted_label(parent: tk.Widget, text: str = None, textvariable=None, **kwargs) -> ttk.Label:
    return bootstrap.Label(parent, text=text, textvariable=textvariable, style="Muted.TLabel", **kwargs)

def create_caption_label(parent: tk.Widget, text: str, **kwargs) -> ttk.Label:
    return bootstrap.Label(parent, text=text, style="Caption.TLabel", **kwargs)

def create_status_label(parent: tk.Widget, text: str, status: str = "default", **kwargs) -> ttk.Label:
    style_map = {"success": "Success.TLabel", "warning": "Warning.TLabel", "danger": "Danger.TLabel", "error": "Danger.TLabel", "info": "Info.TLabel", "pending": "Info.TLabel", "online": "Success.TLabel", "offline": "Danger.TLabel"}
    return bootstrap.Label(parent, text=text, style=style_map.get(status.lower(), "Muted.TLabel"), **kwargs)

def create_teal_button(parent: tk.Widget, text: str, command=None, **kwargs) -> ttk.Button:
    return BootstrapButton(parent, text=text, command=command, style="Teal.TButton", **kwargs)

def create_orange_button(parent: tk.Widget, text: str, command=None, **kwargs) -> ttk.Button:
    return BootstrapButton(parent, text=text, command=command, style="Orange.TButton", **kwargs)

def create_info_button(parent: tk.Widget, text: str, command=None, **kwargs) -> ttk.Button:
    return BootstrapButton(parent, text=text, command=command, style="Info.TButton", **kwargs)

def create_treeview(parent: tk.Widget, columns: list, show: str = "headings", compact: bool = False, **kwargs) -> ttk.Treeview:
    style = "Compact.Treeview" if compact else "Treeview"
    return ZebraTreeview(parent, columns=columns, show=show, style=style, **kwargs)

def create_progressbar(parent: tk.Widget, variant: str = "default", **kwargs) -> ttk.Progressbar:
    kwargs.setdefault("bootstyle", "primary" if variant == "default" else variant)
    return bootstrap.Progressbar(parent, **kwargs)

def add_tooltip(widget: tk.Widget, text: str):
    tooltip = None
    def show_tooltip(event):
        nonlocal tooltip
        if tooltip: return
        x = widget.winfo_rootx() + 20
        y = widget.winfo_rooty() + widget.winfo_height() + 5
        tooltip = tk.Toplevel(widget)
        tooltip.wm_overrideredirect(True)
        tooltip.wm_geometry(f"+{x}+{y}")
        lbl = tk.Label(
            tooltip, text=text, background=Colors.BG_INVERSE,
            foreground=Colors.TEXT_INVERSE, font=FONTS["CAPTION"],
            padx=6, pady=4,
        )
        lbl.pack()
    def hide_tooltip(event):
        nonlocal tooltip
        if tooltip: tooltip.destroy(); tooltip = None
    widget.bind("<Enter>", show_tooltip)
    widget.bind("<Leave>", hide_tooltip)

def center_window(window: tk.Tk, width: int = None, height: int = None):
    window.update_idletasks()
    if width is None: width = window.winfo_width()
    if height is None: height = window.winfo_height()
    screen_width = window.winfo_screenwidth()
    screen_height = window.winfo_screenheight()
    width = min(width, max(320, screen_width - 40))
    height = min(height, max(240, screen_height - 60))
    x = max(0, (screen_width - width) // 2)
    y = max(0, (screen_height - height) // 2)
    window.geometry(f"{width}x{height}+{x}+{y}")

def init_theme(root: tk.Tk, theme=None) -> ThemeManager:
    return ThemeManager(root, theme)


if __name__ == "__main__":
    root = tk.Tk()
    setup_default_fonts(root)
    root.title("SAHARose UI Theme Demo")
    root.geometry("900x700")
    
    theme = init_theme(root)
    
    main_frame = widgets.Frame(root, padding=Spacing.LG)
    main_frame.pack(fill=tk.BOTH, expand=True)
    
    create_title_label(main_frame, "SAHARose Sync Master - UI Theme Demo").pack(anchor=tk.W, pady=(0, VSpacing.XS))
    create_muted_label(main_frame, "Design System Components Showcase").pack(anchor=tk.W, pady=(0, VSpacing.XXL))
    
    create_heading_label(main_frame, "Buttons").pack(anchor=tk.W, pady=(0, VSpacing.SM))
    btn_frame = widgets.Frame(main_frame)
    btn_frame.pack(fill=tk.X, pady=(0, VSpacing.LG))
    
    create_primary_button(btn_frame, f"{Icons.PLAY} Primary").pack(side=tk.LEFT, padx=(0, Spacing.SM))
    create_secondary_button(btn_frame, f"{Icons.SETTINGS} Secondary").pack(side=tk.LEFT, padx=(0, Spacing.SM))
    create_ghost_button(btn_frame, f"{Icons.SEARCH} Ghost").pack(side=tk.LEFT, padx=(0, Spacing.SM))
    create_danger_button(btn_frame, f"{Icons.DELETE} Danger").pack(side=tk.LEFT, padx=(0, Spacing.SM))
    create_success_button(btn_frame, f"{Icons.SUCCESS} Success").pack(side=tk.LEFT, padx=(0, Spacing.SM))
    create_warning_button(btn_frame, f"{Icons.WARNING} Warning").pack(side=tk.LEFT, padx=(0, Spacing.SM))
    create_small_button(btn_frame, f"{Icons.EDIT} Small", variant="Primary").pack(side=tk.LEFT, padx=(0, Spacing.SM))
    create_small_button(btn_frame, f"{Icons.DELETE} Small Danger", variant="Danger").pack(side=tk.LEFT, padx=(0, Spacing.SM))
    
    create_heading_label(main_frame, "Cards").pack(anchor=tk.W, pady=(0, VSpacing.SM))
    card_frame = widgets.Frame(main_frame)
    card_frame.pack(fill=tk.X, pady=(0, VSpacing.LG))


    card1 = create_card(card_frame)
    card1.pack(side=tk.LEFT, fill=tk.BOTH, expand=True, padx=(0, Spacing.SM))
    widgets.Label(card1, text="Card Title", font=FONTS["H3"]).pack(anchor=tk.W, padx=Spacing.MD, pady=(VSpacing.MD, VSpacing.XS))
    widgets.Label(card1, text="Card content goes here with some description text.", style="Muted.TLabel").pack(anchor=tk.W, padx=Spacing.MD, pady=(0, VSpacing.SM))
    create_primary_button(card1, f"{Icons.SAVE} Action").pack(anchor=tk.W, padx=Spacing.MD, pady=(0, VSpacing.MD))
    
    card2 = create_card(card_frame)
    card2.pack(side=tk.LEFT, fill=tk.BOTH, expand=True, padx=(Spacing.SM, 0))
    widgets.Label(card2, text="Elevated Card", font=FONTS["H3"]).pack(anchor=tk.W, padx=Spacing.MD, pady=(VSpacing.MD, VSpacing.XS))
    widgets.Label(card2, text="Elevated card with more visual prominence.", style="Muted.TLabel").pack(anchor=tk.W, padx=Spacing.MD, pady=(0, VSpacing.SM))
    create_secondary_button(card2, f"{Icons.SETTINGS} Configure").pack(anchor=tk.W, padx=Spacing.MD, pady=(0, VSpacing.MD))
    
    create_heading_label(main_frame, "Status Labels").pack(anchor=tk.W, pady=(0, VSpacing.SM))
    status_frame = widgets.Frame(main_frame)
    status_frame.pack(fill=tk.X, pady=(0, VSpacing.LG))
    
    create_status_label(status_frame, f"{Icons.ONLINE} Online", "online").pack(side=tk.LEFT, padx=(0, Spacing.MD))
    create_status_label(status_frame, f"{Icons.OFFLINE} Offline", "offline").pack(side=tk.LEFT, padx=(0, Spacing.MD))
    create_status_label(status_frame, f"{Icons.WARNING} Warning", "warning").pack(side=tk.LEFT, padx=(0, Spacing.MD))
    create_status_label(status_frame, f"{Icons.ERROR} Error", "danger").pack(side=tk.LEFT, padx=(0, Spacing.MD))
    create_status_label(status_frame, f"{Icons.INFO} Info", "info").pack(side=tk.LEFT, padx=(0, Spacing.MD))
    create_status_label(status_frame, f"{Icons.PENDING} Pending", "pending").pack(side=tk.LEFT, padx=(0, Spacing.MD))
    
    create_heading_label(main_frame, "Progress Bars").pack(anchor=tk.W, pady=(0, VSpacing.SM))
    prog_frame = widgets.Frame(main_frame)
    prog_frame.pack(fill=tk.X, pady=(0, VSpacing.LG))
    
    pb1 = create_progressbar(prog_frame, variant="default", value=65, maximum=100)
    pb1.pack(fill=tk.X, pady=(0, VSpacing.SM))
    widgets.Label(prog_frame, text="Default Progress: 65%", style="Caption.TLabel").pack(anchor=tk.W)


    pb2 = create_progressbar(prog_frame, variant="success", value=100, maximum=100)
    pb2.pack(fill=tk.X, pady=(VSpacing.SM, VSpacing.XS))
    widgets.Label(prog_frame, text="Success Progress: 100%", style="Caption.TLabel").pack(anchor=tk.W)
    
    pb3 = create_progressbar(prog_frame, variant="warning", value=75, maximum=100)
    pb3.pack(fill=tk.X, pady=(VSpacing.SM, VSpacing.XS))
    widgets.Label(prog_frame, text="Warning Progress: 75%", style="Caption.TLabel").pack(anchor=tk.W)
    
    pb4 = create_progressbar(prog_frame, variant="danger", value=30, maximum=100)
    pb4.pack(fill=tk.X, pady=(VSpacing.SM, VSpacing.XS))
    widgets.Label(prog_frame, text="Danger Progress: 30%", style="Caption.TLabel").pack(anchor=tk.W)
    
    create_heading_label(main_frame, "Form Inputs").pack(anchor=tk.W, pady=(0, VSpacing.SM))
    input_frame = widgets.Frame(main_frame)
    input_frame.pack(fill=tk.X, pady=(0, VSpacing.LG))
    
    widgets.Label(input_frame, text="Text Input:", style="Label.TLabel").grid(row=0, column=0, sticky=tk.W, pady=VSpacing.XS)
    entry = widgets.Entry(input_frame, width=30)
    entry.grid(row=0, column=1, sticky=tk.EW, padx=(Spacing.SM, 0), pady=VSpacing.XS, ipady=Spacing.XXS)
    entry.insert(0, "Sample input...")
    
    widgets.Label(input_frame, text="Combobox:", style="Label.TLabel").grid(row=1, column=0, sticky=tk.W, pady=VSpacing.XS)
    combo = widgets.Combobox(input_frame, values=["Option 1", "Option 2", "Option 3"], width=28, state="readonly")
    combo.grid(row=1, column=1, sticky=tk.EW, padx=(Spacing.SM, 0), pady=VSpacing.XS)
    combo.current(0)
    
    input_frame.columnconfigure(1, weight=1)
    
    create_heading_label(main_frame, "Data Table (Treeview)").pack(anchor=tk.W, pady=(0, VSpacing.SM))
    tree_frame = widgets.Frame(main_frame)
    tree_frame.pack(fill=tk.BOTH, expand=True, pady=(0, VSpacing.LG))
    
    tree = create_treeview(tree_frame, columns=("col1", "col2", "col3", "col4"), show="headings")
    tree.heading("col1", text=f"{Icons.HOSPITAL} Hospital")
    tree.heading("col2", text=f"{Icons.PATIENT} Patients")
    tree.heading("col3", text=f"{Icons.SYNC} Last Sync")
    tree.heading("col4", text=f"{Icons.INFO} Status")
    tree.column("col1", width=200)
    tree.column("col2", width=100, anchor=tk.CENTER)
    tree.column("col3", width=150, anchor=tk.CENTER)
    tree.column("col4", width=120, anchor=tk.CENTER)
    
    sample_data = [
        ("รพ.สต.ตูหยง", "1,234", "2026-11-23 10:30", "Online"),
        ("รพ.สต.สะกอม", "987", "2026-11-23 10:25", "Online"),
        ("รพ.สต.ทุ่งโดน", "2,156", "2026-11-23 09:45", "Warning"),
        ("รพ.สต.หนองไผ่", "543", "2026-11-22 16:30", "Offline"),
    ]
    for row in sample_data:
        tags = ()
        if row[3] == "Offline":
            tags = ("danger",)
        elif row[3] == "Warning":
            tags = ("warning",)
        tree.insert("", tk.END, values=row, tags=tags)
    
    tree.tag_configure("danger", foreground=Colors.DANGER)
    tree.tag_configure("warning", foreground=Colors.WARNING)
    
    y_scroll = widgets.Scrollbar(tree_frame, orient=tk.VERTICAL, command=tree.yview)
    tree.configure(yscrollcommand=y_scroll.set)
    tree.pack(side=tk.LEFT, fill=tk.BOTH, expand=True)
    y_scroll.pack(side=tk.RIGHT, fill=tk.Y)
    
    center_window(root)
    root.mainloop()
