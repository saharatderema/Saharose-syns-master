import os
import subprocess
import sys
import unittest


class BootstrapThemeTests(unittest.TestCase):
    def test_startup_shows_window_after_layout_and_before_warnings(self):
        script = """
import copy
import sys
import tkinter as tk
from unittest.mock import patch
import main
import incremental_window

config = {
    "setup_completed": True, "start_with_windows": False,
    "ui_theme": sys.argv[1], "appearance_mode": "light",
    "hospitals": [], "schedule": {"enabled": False},
    "district_sync_schedule": {"enabled": False},
}
real_tk = tk.Tk
real_center = main.center_window
real_init_theme = main.init_theme
real_app = main.JHCISPersonSyncApp
state = {"warnings": []}

def create_root():
    try:
        root = real_tk()
    except tk.TclError:
        sys.exit(77)
    state["root"] = root
    loop = root.mainloop
    def run_loop():
        root.update_idletasks()
        assert root.winfo_viewable()
        assert root.winfo_width() > 200
        root.after(200, root.quit)
        loop()
    root.mainloop = run_loop
    return root

def center(root, *args):
    real_center(root, *args)
    assert not root.winfo_viewable(), "window mapped before UI construction"

def init_theme(root, *args):
    theme = real_init_theme(root, *args)
    theme.error = "test theme warning"
    return theme

def create_app(root):
    app = real_app(root)
    state["app"] = app
    assert not root.winfo_viewable(), "window mapped before UI layout"
    return app

def warning(kind):
    def record(*args, **kwargs):
        state["warnings"].append((kind, state["root"].winfo_viewable()))
    return record

with patch.object(main.tk, "Tk", side_effect=create_root), \\
     patch.object(main, "center_window", side_effect=center), \\
     patch.object(main, "init_theme", side_effect=init_theme), \\
     patch.object(main, "JHCISPersonSyncApp", side_effect=create_app), \\
     patch.object(main, "winreg", object()), \\
     patch.object(main, "_set_windows_startup", side_effect=OSError("test startup warning")), \\
     patch.object(main, "setup_logging"), \\
     patch.object(main, "load_config", return_value=copy.deepcopy(config)), \\
     patch.object(incremental_window, "load_config", return_value=copy.deepcopy(config)), \\
     patch.object(real_app, "_check_all_vpn"), \\
     patch.object(real_app, "_check_database_connections_automatically"), \\
     patch.object(real_app, "_auto_refresh_mappings_on_enter"), \\
     patch.object(incremental_window.IncrementalSyncPanel, "refresh_vpn_async"), \\
     patch.object(main.messagebox, "showerror", side_effect=warning("error")), \\
     patch.object(main.messagebox, "showwarning", side_effect=warning("warning")):
    main.main()
    assert state["warnings"] == [("error", 1), ("warning", 1)], state["warnings"]
    state["app"]._on_closing()
"""
        for theme in ("flatly", "bootstrap-dark"):
            with self.subTest(theme=theme):
                result = subprocess.run(
                    [sys.executable, "-c", script, theme],
                    cwd=os.path.dirname(os.path.dirname(os.path.abspath(__file__))),
                    capture_output=True, text=True, timeout=30,
                )
                if result.returncode == 77:
                    self.skipTest("Tk display is unavailable")
                self.assertEqual(result.returncode, 0, result.stderr)

    def test_startup_theme_survives_font_setup(self):
        script = """
import sys
import tkinter as tk
from ui_theme import (
    apply_appearance_mode, create_progressbar, widgets, init_theme, Colors,
    setup_default_fonts,
)

mode, expected = sys.argv[1:]
apply_appearance_mode(mode)
try:
    root = tk.Tk()
except tk.TclError:
    sys.exit(77)
root.withdraw()
try:
    setup_default_fonts(root)
    theme = init_theme(root)
    assert theme.style.theme_use() == expected, theme.style.theme_use()
    setup_default_fonts(root)
    assert theme.style.theme_use() == expected, theme.style.theme_use()
    assert int(theme.style.lookup("Treeview", "rowheight")) == 30
    assert int(theme.style.lookup("Compact.Treeview", "rowheight")) == 30
    for orientation in ("vertical", "horizontal"):
        bar = widgets.Scrollbar(root, orient=orientation)
        bar.set(0.25, 0.75)
        assert bar.get() == (0.25, 0.75)
        assert "Round." in bar.cget("style")
    times = widgets.Listbox(root, height=6, width=20)
    times.insert(tk.END, "12:00", "17:00")
    times.selection_set(1)
    assert times.get(*times.curselection()) == "17:00"
    times.delete(times.curselection()[0])
    assert times.get(0, tk.END) == ("12:00",)
    next_theme = "darkly" if expected == "flatly" else "flatly"
    theme.set_theme(next_theme)
    root.update()
    assert times.cget("background") == Colors.WHITE
    theme.set_theme(expected)
    root.update()
    assert times.cget("background") == Colors.WHITE
    checked = tk.BooleanVar(value=False)
    check = widgets.Checkbutton(root, variable=checked)
    check.invoke()
    assert checked.get()
    check.state(["disabled"])
    check.invoke()
    assert checked.get()
    selected = tk.StringVar(value="one")
    radio = widgets.Radiobutton(root, variable=selected, value="two")
    radio.invoke()
    assert selected.get() == "two"
    text = tk.StringVar(value="before")
    entry = widgets.Entry(root, textvariable=text)
    entry.delete(0, tk.END)
    entry.insert(0, "after")
    assert text.get() == "after"
    amount = tk.DoubleVar(value=25)
    progress = create_progressbar(root, variable=amount, maximum=100)
    amount.set(50)
    assert float(progress.cget("value")) == 50
    progress_without_variable = create_progressbar(root, maximum=100)
    progress_without_variable.configure(maximum=200, value=80)
    assert float(progress_without_variable.cget("maximum")) == 200
    assert float(progress_without_variable.cget("value")) == 80
    tree = widgets.Treeview(root)
    first = tree.insert("", "end", tags=("inactive",))
    second = tree.insert("", "end")
    third = tree.insert("", "end")
    root.update_idletasks()
    assert tree._stripe_tag not in tree.item(first, "tags")
    assert tree._stripe_tag in tree.item(second, "tags")
    tree.delete(first)
    root.update_idletasks()
    assert tree._stripe_tag not in tree.item(second, "tags")
    assert tree._stripe_tag in tree.item(third, "tags")
finally:
    root.destroy()
"""
        for mode, expected in (("light", "flatly"), ("dark", "darkly")):
            with self.subTest(mode=mode):
                result = subprocess.run(
                    [sys.executable, "-c", script, mode, expected],
                    cwd=os.path.dirname(os.path.dirname(os.path.abspath(__file__))),
                    capture_output=True,
                    text=True,
                    timeout=30,
                )
                if result.returncode == 77:
                    self.skipTest("Tk display is unavailable")
                self.assertEqual(result.returncode, 0, result.stderr)

    def test_mapping_readiness_details_window(self):
        script = """
import sys
import tkinter as tk
from unittest.mock import MagicMock
from main import JHCISPersonSyncApp
try:
    root = tk.Tk()
except tk.TclError:
    sys.exit(77)
root.withdraw()
try:
    app = object.__new__(JHCISPersonSyncApp)
    app.root = root
    app.config = {}
    app.mapping_readiness_config = {}
    app.mapping_form_dirty = False
    app.sql_mapping_tree = MagicMock()
    app.sql_mapping_tree.selection.return_value = ("1",)
    row = {"id": 1, "task_code": "TEST"}
    app.sql_mapping_rows = [row]
    app.mapping_readiness_results = {
        1: {"state": "incomplete", "issues": ["ไม่มี SQL"], "unknown": [],
            "signature": app._mapping_readiness_signature(row)}
    }
    app._show_mapping_readiness_details()
    root.update()
    window = next(child for child in root.winfo_children() if isinstance(child, tk.Toplevel))
    texts = [widget for frame in window.winfo_children()
             for widget in frame.winfo_children() if isinstance(widget, tk.Text)]
    assert len(texts) == 1
    assert "ไม่มี SQL" in texts[0].get("1.0", "end")
    assert "ไม่ได้ตรวจข้อมูลจริง" in texts[0].get("1.0", "end")
finally:
    root.destroy()
"""
        result = subprocess.run(
            [sys.executable, "-c", script],
            cwd=os.path.dirname(os.path.dirname(os.path.abspath(__file__))),
            capture_output=True, text=True, timeout=30,
        )
        if result.returncode == 77:
            self.skipTest("Tk display is unavailable")
        self.assertEqual(result.returncode, 0, result.stderr)

    def test_application_navigation_mapping_and_theme_state(self):
        script = """
import copy
import sys
import threading
import time
import tkinter as tk
from unittest.mock import patch
import sync_engine
with patch.object(sync_engine, "setup_logging"):
    import main
    import incremental_window
    import district_sync_ui

try:
    root = tk.Tk()
except tk.TclError:
    sys.exit(77)
config = {
    "setup_completed": True, "start_with_windows": False,
    "ui_theme": "darkly", "appearance_mode": "dark",
    "hospitals": [], "schedule": {"enabled": False, "sync_times": ["12:00"]},
    "district_sync_schedule": {"enabled": False},
}
with patch.object(main, "load_config", return_value=copy.deepcopy(config)), \\
     patch.object(incremental_window, "load_config", return_value=copy.deepcopy(config)), \\
     patch.object(main, "_set_windows_startup"), \\
     patch.object(main.JHCISPersonSyncApp, "_check_all_vpn"), \\
     patch.object(main.JHCISPersonSyncApp, "_auto_refresh_mappings_on_enter"), \\
     patch.object(main.JHCISPersonSyncApp, "_check_database_connections_automatically"), \\
     patch.object(incremental_window.IncrementalSyncPanel, "refresh_vpn_async"), \\
     patch.object(district_sync_ui.DistrictSyncWindow, "_refresh_mappings"), \\
     patch.object(main, "save_config", return_value=True) as save:
    app = main.JHCISPersonSyncApp(root)
    root.update()
    assert app.theme.current_theme == "darkly"
    compare_button = app.btn_compare_mapping_columns
    assert compare_button.cget("style") == "danger.TButton"
    assert app.theme.style.lookup(compare_button.cget("style"), "background") == app.theme.style.colors.danger
    assert len(app.content_notebook._pages) == 6
    for page, _ in app.content_notebook._pages:
        app.content_notebook.select(page)
        root.update()
        assert app.content_notebook.select() == str(page)
    app.content_notebook.select(app.content_notebook._pages[2][0])
    for tab in ("full", "update"):
        app.control_tabs.select(tab)
        root.update()
        assert app.control_tabs.current() == tab
    root.geometry("960x620")
    app.content_notebook.select(app.settings_tab)
    root.update()
    selector = app.theme_selector
    assert selector.winfo_width() > 1
    assert selector.winfo_rootx() + selector.winfo_width() <= root.winfo_rootx() + root.winfo_width()
    app.content_notebook.select(app.content_notebook._pages[1][0])
    root.update()
    app.mapping_sql_text.delete("1.0", "end")
    app.mapping_sql_text.insert("1.0", "SELECT pid FROM person")
    root.update()
    assert app.mapping_form_dirty
    app._render_mapping_columns([{"name": "id", "type": "VARCHAR(255)", "primary_key": False}])
    column = app.mapping_column_widgets[0]
    column["primary_key"].invoke()
    assert app._collect_mapping_columns()[0]["primary_key"]
    app.generated_mapping_scripts = {"test": "test"}
    column["type"].set(column["type"].cget("values")[0])
    column["type"].event_generate("<<ComboboxSelected>>")
    root.update()
    assert app.generated_mapping_scripts is None
    app.mapping_sql_text.edit_modified(False)
    selected = app.content_notebook.select()
    app._change_theme("flatly")
    root.update()
    assert app.theme.current_theme == "flatly"
    assert app.theme.style.lookup(compare_button.cget("style"), "background") == app.theme.style.colors.danger
    assert app.content_notebook.select() == selected
    assert app.mapping_sql_text.get("1.0", "end-1c") == "SELECT pid FROM person"
    assert save.call_args.args[0]["ui_theme"] == "flatly"
    save.return_value = False
    with patch.object(main.messagebox, "showerror") as error:
        app._change_theme("darkly")
        error.assert_called_once()
    assert app.theme.current_theme == "flatly"
    assert app.config["ui_theme"] == "flatly"

    def wait_for(predicate):
        deadline = time.monotonic() + 8
        def poll():
            if predicate() or time.monotonic() >= deadline:
                root.quit()
            else:
                root.after(10, poll)
        root.after(10, poll)
        root.mainloop()
        assert predicate(), "timed out waiting for mapping operation"

    query = "SELECT pid, seq FROM person"
    stored = {"sql_sha256": main.mapping_sql_fingerprint(query), "columns": ["pid"]}
    def read_pk(_district, _mapping_id):
        return copy.deepcopy(stored)
    def save_pk(_district, _mapping_id, sql, columns):
        stored.update(sql_sha256=main.mapping_sql_fingerprint(sql), columns=list(columns))
        return copy.deepcopy(stored)
    metadata = [
        {"name": "pid", "mysql_type": "VAR_STRING", "column_size": 30},
        {"name": "seq", "mysql_type": "VAR_STRING", "column_size": 30},
    ]
    mapping = {
        "id": 7, "task_code": "TEST", "jhcis_extract_sql": query,
        "district_table": "org_test", "host_staging_table": "store_test",
        "host_procedure_name": "sp_merge_test",
    }
    with patch.object(main, "get_district_db_config", return_value={}), \\
         patch.object(main, "get_mapping_primary_keys", side_effect=read_pk) as load_pk, \\
         patch.object(main, "save_mapping_primary_keys", side_effect=save_pk) as write_pk, \\
         patch.object(main, "inspect_jhcis_select_columns", return_value=metadata), \\
         patch.object(app, "_get_mapping_hospital", return_value={"code": "001"}) as hospital:
        app._load_sql_mapping_form(mapping)
        wait_for(lambda: not app.mapping_pk_loading and len(app.mapping_column_widgets) == 2)
        assert [c["primary_key_var"].get() for c in app.mapping_column_widgets] == [True, False]
        assert "pid" in app.mapping_pk_status_var.get()
        comparison = {
            "source_available": True,
            "targets": [
                {"label": "District", "table": "org_test", "columns": ["PID"], "error": None},
                {"label": "Host staging", "table": "store_test", "columns": None, "error": "offline"},
            ],
            "rows": [
                {"values": ["pid", "PID", None], "status": "ตรวจไม่ครบ"},
                {"values": ["seq", None, None], "status": "ตรวจไม่ครบ"},
            ],
        }
        updated_mapping = dict(mapping, task_name="DB updated")
        with patch.object(main, "get_sql_mappings", return_value=[updated_mapping]), \\
             patch.object(main, "inspect_mapping_column_comparison", return_value=comparison) as compare, \\
             patch.object(main, "log_error"):
            app._reset_sql_mapping_form()
            assert not app.sql_mapping_tree.selection()
            app.btn_refresh_sql_mappings.invoke()
            wait_for(lambda: not app.sql_mapping_loading
                     and app.mapping_full_refresh is None
                     and not app.mapping_column_loading and not app.mapping_comparison_busy
                     and app.generated_mapping_scripts is not None)
            assert app.sql_mapping_tree.selection() == ("7",)
            assert app.sql_mapping_entries["task_name"].get() == "DB updated"
            assert [c["primary_key_var"].get() for c in app.mapping_column_widgets] == [True, False]
            assert "ตรวจสอบ Data Type และ PK ก่อนรัน" in app.mapping_ddl_status_var.get()
            assert len(app.mapping_comparison_tree.get_children()) == 2
            assert compare.call_args.args[1] == [{"name": "pid"}, {"name": "seq"}]
            app._unlock_mapping_for_edit()
            app.sql_mapping_entries["task_name"].delete(0, "end")
            app.sql_mapping_entries["task_name"].insert(0, "unsaved")
            with patch.object(main.messagebox, "askyesno", return_value=False):
                app.btn_refresh_sql_mappings.invoke()
                wait_for(lambda: not app.sql_mapping_loading)
            assert app.sql_mapping_entries["task_name"].get() == "unsaved"
            assert app.mapping_form_dirty
            with patch.object(main.messagebox, "askyesno", return_value=True):
                app.btn_refresh_sql_mappings.invoke()
                wait_for(lambda: not app.sql_mapping_loading
                         and app.mapping_full_refresh is None
                         and not app.mapping_column_loading and not app.mapping_comparison_busy
                         and app.generated_mapping_scripts is not None)
            assert app.sql_mapping_entries["task_name"].get() == "DB updated"
            dtype = app.mapping_column_widgets[0]["type"]
            original_type = dtype.get()
            dtype.set("TEXT")
            dtype.event_generate("<<ComboboxSelected>>")
            root.update()
            with patch.object(main.messagebox, "askyesno", return_value=False) as confirm:
                app.btn_refresh_sql_mappings.invoke()
                wait_for(lambda: not app.sql_mapping_loading)
                confirm.assert_called_once()
            assert app.mapping_column_widgets[0]["type"].get() == "TEXT"
            with patch.object(main, "get_sql_mappings", side_effect=RuntimeError("district offline")):
                app.btn_refresh_sql_mappings.invoke()
                wait_for(lambda: not app.sql_mapping_loading)
            assert app.mapping_column_widgets[0]["type"].get() == "TEXT"
            assert "district offline" in app.sql_mapping_status_var.get()
            with patch.object(main.messagebox, "askyesno", return_value=True):
                app.btn_refresh_sql_mappings.invoke()
                wait_for(lambda: not app.sql_mapping_loading
                         and app.mapping_full_refresh is None
                         and not app.mapping_column_loading and not app.mapping_comparison_busy
                         and app.generated_mapping_scripts is not None)
            assert app.mapping_column_widgets[0]["type"].get() == original_type
            started, release_refresh = threading.Event(), threading.Event()
            def slow_refresh(*args):
                started.set()
                assert release_refresh.wait(5)
                return [updated_mapping]
            with patch.object(main, "get_sql_mappings", side_effect=slow_refresh), \\
                 patch.object(main.messagebox, "askyesno", return_value=False):
                app.btn_refresh_sql_mappings.invoke()
                assert started.wait(5)
                app._unlock_mapping_for_edit()
                app.sql_mapping_entries["task_name"].delete(0, "end")
                app.sql_mapping_entries["task_name"].insert(0, "edited during refresh")
                release_refresh.set()
                wait_for(lambda: not app.sql_mapping_loading)
                assert app.sql_mapping_entries["task_name"].get() == "edited during refresh"
            with patch.object(main.messagebox, "askyesno", return_value=True):
                app.btn_refresh_sql_mappings.invoke()
                wait_for(lambda: not app.sql_mapping_loading
                         and app.mapping_full_refresh is None
                         and not app.mapping_column_loading and not app.mapping_comparison_busy
                         and app.generated_mapping_scripts is not None)
            load_pk.side_effect = RuntimeError("PK unavailable")
            app.btn_refresh_sql_mappings.invoke()
            wait_for(lambda: not app.sql_mapping_loading and app.mapping_full_refresh is None
                     and not app.mapping_column_loading and not app.mapping_comparison_busy
                     and "โหลด PK ไม่สำเร็จ" in app.mapping_ddl_status_var.get())
            assert app.generated_mapping_scripts is None
            assert len(app.mapping_comparison_tree.get_children()) == 2
            load_pk.side_effect = read_pk
            stored["sql_sha256"] = main.mapping_sql_fingerprint("SELECT old FROM person")
            app.btn_refresh_sql_mappings.invoke()
            wait_for(lambda: not app.sql_mapping_loading and app.mapping_full_refresh is None
                     and not app.mapping_column_loading and not app.mapping_comparison_busy
                     and "PK ที่บันทึกไม่ตรง" in app.mapping_ddl_status_var.get())
            assert app.generated_mapping_scripts is None
            stored["sql_sha256"] = main.mapping_sql_fingerprint(query)
            app.btn_refresh_sql_mappings.invoke()
            wait_for(lambda: not app.sql_mapping_loading
                     and app.mapping_full_refresh is None
                     and not app.mapping_column_loading and not app.mapping_comparison_busy
                     and app.generated_mapping_scripts is not None)
            hospital.return_value = None
            offline = dict(comparison, source_available=False, rows=[
                {"values": [None, "PID", None], "status": "ตรวจไม่ครบ"}
            ])
            with patch.object(main, "inspect_mapping_column_comparison", return_value=offline) as offline_compare:
                app.btn_refresh_sql_mappings.invoke()
                wait_for(lambda: not app.sql_mapping_loading
                         and app.mapping_full_refresh is None
                         and not app.mapping_comparison_busy
                         and "ไม่มี metadata" in app.mapping_ddl_status_var.get())
                assert offline_compare.call_args.args[1] is None
                assert app.generated_mapping_scripts is None
                assert "ไม่พบสถานบริการ" in app.mapping_column_status_var.get()
            hospital.return_value = {"code": "001"}
            with patch.object(main, "inspect_jhcis_select_columns", side_effect=RuntimeError("JHCIS offline")), \\
                 patch.object(main, "inspect_mapping_column_comparison", return_value=offline) as offline_compare:
                app.btn_refresh_sql_mappings.invoke()
                wait_for(lambda: not app.sql_mapping_loading
                         and app.mapping_full_refresh is None
                         and not app.mapping_column_loading and not app.mapping_comparison_busy
                         and "JHCIS offline" in app.mapping_column_status_var.get())
                assert offline_compare.call_args.args[1] is None
                assert app.generated_mapping_scripts is None
            app.btn_refresh_sql_mappings.invoke()
            wait_for(lambda: not app.sql_mapping_loading
                     and app.mapping_full_refresh is None
                     and not app.mapping_column_loading and not app.mapping_comparison_busy
                     and app.generated_mapping_scripts is not None)
            empty_mapping = dict(updated_mapping, jhcis_extract_sql="")
            with patch.object(main, "get_sql_mappings", return_value=[empty_mapping]), \\
                 patch.object(main, "inspect_mapping_column_comparison", return_value=offline):
                app.btn_refresh_sql_mappings.invoke()
                wait_for(lambda: not app.sql_mapping_loading
                         and app.mapping_full_refresh is None and not app.mapping_pk_loading
                         and not app.mapping_comparison_busy)
                assert "pid" in app.mapping_pk_status_var.get()
                assert "SQL เปลี่ยน" in app.mapping_pk_status_var.get()
                assert app.generated_mapping_scripts is None
            app.btn_refresh_sql_mappings.invoke()
            wait_for(lambda: not app.sql_mapping_loading
                     and app.mapping_full_refresh is None
                     and not app.mapping_column_loading and not app.mapping_comparison_busy
                     and app.generated_mapping_scripts is not None)
            replacement = dict(updated_mapping, id=8)
            with patch.object(main, "get_sql_mappings", return_value=[replacement]):
                app.btn_refresh_sql_mappings.invoke()
                wait_for(lambda: not app.sql_mapping_loading and app.mapping_form_id == 8
                         and app.mapping_full_refresh is None
                         and not app.mapping_column_loading and not app.mapping_comparison_busy)
                assert app.sql_mapping_tree.selection() == ("8",)
                assert "ไม่พบ Mapping เดิม" in app.sql_mapping_status_var.get()
            with patch.object(main, "get_sql_mappings", return_value=[]):
                app.btn_refresh_sql_mappings.invoke()
                wait_for(lambda: not app.sql_mapping_loading and app.mapping_form_id is None)
                assert not app.sql_mapping_tree.get_children()
                assert "ไม่มีรายการ" in app.sql_mapping_status_var.get()
            app.btn_refresh_sql_mappings.invoke()
            wait_for(lambda: not app.sql_mapping_loading and app.mapping_form_id == 7
                     and app.mapping_full_refresh is None
                     and not app.mapping_column_loading and not app.mapping_comparison_busy
                     and app.generated_mapping_scripts is not None)
        with patch.object(main, "inspect_mapping_column_comparison", return_value=comparison) as compare, \\
             patch.object(main, "log_error"):
            app._compare_mapping_columns()
            wait_for(lambda: not app.mapping_comparison_busy)
            rows = [app.mapping_comparison_tree.item(i, "values")
                    for i in app.mapping_comparison_tree.get_children()]
            assert rows == [("pid", "PID", "ไม่ทราบ", "ตรวจไม่ครบ"),
                            ("seq", "—", "ไม่ทราบ", "ตรวจไม่ครบ")]
            assert "offline" in app.mapping_comparison_status_var.get()
            root.update()
            app.mapping_work_area._canvas.yview_moveto(1)
            root.update()
            canvas = app.mapping_work_area._canvas
            tree = app.mapping_comparison_tree
            assert canvas.winfo_rooty() <= tree.winfo_rooty()
            assert tree.winfo_rooty() + tree.winfo_height() <= canvas.winfo_rooty() + canvas.winfo_height()
            assert compare.call_args.args[0] == {
                "district_table": "org_test", "host_staging_table": "store_test"
            }
            original_config = copy.deepcopy(app.config)
            host_settings = {"host": "example", "database": "host", "user": "test",
                             "password": "", "port": 3306, "batch_size": 500}
            district_settings = {"host": "example", "database": "district", "user": "test",
                                 "password": "", "port": 3306}
            with patch.object(app, "_collect_hostatom_db_settings", return_value=host_settings), \\
                 patch.object(app, "_collect_district_db_settings", return_value=district_settings), \\
                 patch.object(app, "_check_database_connections_automatically"), \\
                 patch.object(main.messagebox, "showerror"):
                save.return_value = False
                app._save_hostatom_db_settings()
                assert app.mapping_comparison_tree.get_children()
                save.return_value = True
                app._save_hostatom_db_settings()
                assert not app.mapping_comparison_tree.get_children()
                app._compare_mapping_columns()
                wait_for(lambda: not app.mapping_comparison_busy)
                app._save_hostatom_db_settings()
                assert app.mapping_comparison_tree.get_children()
                app._save_district_db_settings()
                assert not app.mapping_comparison_tree.get_children()
            app.config.clear()
            app.config.update(original_config)
        release = threading.Event()
        def delayed_comparison(*args):
            assert release.wait(5)
            return comparison
        with patch.object(main, "inspect_mapping_column_comparison", side_effect=delayed_comparison):
            app._compare_mapping_columns()
            app._unlock_mapping_for_edit()
            app.sql_mapping_entries["host_staging_table"].insert("end", "_changed")
            release.set()
            wait_for(lambda: not app.mapping_comparison_busy)
            assert not app.mapping_comparison_tree.get_children()
            assert "ข้อมูลเปลี่ยน" in app.mapping_comparison_status_var.get()
            app.sql_mapping_entries["host_staging_table"].delete(0, "end")
            app.sql_mapping_entries["host_staging_table"].insert(0, "store_test")
        app.mapping_column_widgets[0]["primary_key"].invoke()
        app.mapping_column_widgets[1]["primary_key"].invoke()
        with patch.object(main.messagebox, "askyesno", return_value=False):
            app._reload_mapping_primary_keys()
        assert [c["primary_key_var"].get() for c in app.mapping_column_widgets] == [False, True]
        app._save_mapping_primary_keys()
        wait_for(lambda: not app.mapping_pk_saving)
        write_pk.assert_called_once()
        assert stored["columns"] == ["seq"]
        app._load_sql_mapping_form(mapping)
        wait_for(lambda: not app.mapping_pk_loading and len(app.mapping_column_widgets) == 2)
        assert [c["primary_key_var"].get() for c in app.mapping_column_widgets] == [False, True]
        assert "seq" in app.mapping_pk_status_var.get()
        hospital.return_value = None
        app._load_sql_mapping_form(mapping)
        wait_for(lambda: not app.mapping_pk_loading)
        assert "seq" in app.mapping_pk_status_var.get()
        hospital.return_value = {"code": "001"}
        changed = dict(mapping, jhcis_extract_sql="SELECT pid, seq FROM other")
        app._load_sql_mapping_form(changed)
        wait_for(lambda: not app.mapping_pk_loading and len(app.mapping_column_widgets) == 2)
        assert [c["primary_key_var"].get() for c in app.mapping_column_widgets] == [False, False]
        assert "SQL เปลี่ยน" in app.mapping_pk_status_var.get()
        load_pk.side_effect = RuntimeError("no PK table")
        with patch.object(main, "log_error"):
            app._load_sql_mapping_form(mapping)
            wait_for(lambda: not app.mapping_pk_loading)
        assert "no PK table" in app.mapping_pk_status_var.get()
        assert str(app.btn_save_mapping_pk.cget("state")) == "disabled"

    district = district_sync_ui.DistrictSyncWindow(app)
    root.update()
    assert district.exists()

    def check_modal(opener, parent, expected_button, check_time=False):
        failures = []
        def inspect():
            windows = [w for w in parent.winfo_children() if isinstance(w, tk.Toplevel)]
            try:
                win = windows[-1]
                win.update_idletasks()
                pending = [win]
                buttons = []
                while pending:
                    widget = pending.pop()
                    pending.extend(widget.winfo_children())
                    if widget.winfo_class() == "TButton" and expected_button in widget.cget("text"):
                        buttons.append(widget)
                assert buttons, expected_button
                assert buttons[0].winfo_ismapped(), expected_button
                assert buttons[0].winfo_rooty() + buttons[0].winfo_height() <= win.winfo_rooty() + win.winfo_height(), expected_button
                if check_time:
                    entries = []
                    lists = []
                    pending = [win]
                    while pending:
                        widget = pending.pop()
                        pending.extend(widget.winfo_children())
                        if widget.winfo_class() == "TEntry":
                            entries.append(widget)
                        elif isinstance(widget, tk.Listbox):
                            lists.append(widget)
                    assert len(entries) == len(lists) == 1
                    entries[0].insert(0, "13:23")
                    entries[0].focus_force()
                    entries[0].event_generate("<Return>")
                    win.update()
                    assert "13:23" in lists[0].get(0, tk.END)
            except Exception as error:
                failures.append(error)
            finally:
                if windows:
                    windows[-1].destroy()
        root.after(100, inspect)
        opener()
        if failures:
            raise failures[0]

    check_modal(app._open_notification_settings, root, "บันทึก")
    check_modal(app._open_auto_schedule, root, "บันทึก", check_time=True)
    check_modal(app._open_hospital_manager, root, "บันทึก")
    check_modal(district._open_db_settings, district.win, "บันทึก")
    check_modal(district._open_schedule_settings, district.win, "บันทึก", check_time=True)
    app.config["district_db"] = {
        "host": "old-district", "port": 3306, "database": "district",
        "user": "test", "password": "",
    }
    app.config["hostatom_db"] = {
        "host": "old-host", "port": 3306, "database": "host",
        "user": "test", "password": "", "batch_size": 500,
    }
    app.mapping_comparison_tree.insert("", "end", values=("pid", "pid", "pid", "ครบ"))
    failures = []
    def save_district_modal():
        windows = [w for w in district.win.winfo_children() if isinstance(w, tk.Toplevel)]
        try:
            window = windows[-1]
            pending = [window]
            entries, buttons = [], []
            while pending:
                widget = pending.pop()
                pending.extend(widget.winfo_children())
                if widget.winfo_class() == "TEntry":
                    entries.append(widget)
                elif widget.winfo_class() == "TButton" and "บันทึก" in widget.cget("text"):
                    buttons.append(widget)
            entry = next(widget for widget in entries if widget.get() == "old-district")
            entry.delete(0, "end")
            entry.insert(0, "new-district")
            buttons[0].invoke()
        except Exception as error:
            failures.append(error)
            if windows:
                windows[-1].destroy()
    with patch.object(sync_engine, "save_config", return_value=True), \\
         patch.object(district, "_refresh_mappings"), \\
         patch.object(app, "_refresh_database_settings_fields"):
        root.after(100, save_district_modal)
        district._open_db_settings()
    assert not failures, failures
    assert app.config["district_db"]["host"] == "new-district"
    assert not app.mapping_comparison_tree.get_children()
    with patch.object(app, "_run_first_run_checks"):
        app._open_first_run_setup()
        root.update()
        assert app._fr_start_btn.winfo_ismapped()
        app._close_first_run_setup()
    district.shutdown()
    app._stop_scheduler()
    root.destroy()
"""
        result = subprocess.run(
            [sys.executable, "-c", script],
            cwd=os.path.dirname(os.path.dirname(os.path.abspath(__file__))),
            capture_output=True,
            text=True,
            timeout=60,
        )
        if result.returncode == 77:
            self.skipTest("Tk display is unavailable")
        self.assertEqual(result.returncode, 0, result.stderr)


if __name__ == "__main__":
    unittest.main()
