import unittest
import threading
from unittest.mock import MagicMock, patch

import main
from main import JHCISPersonSyncApp
from sync_engine import run_sync_task


class ProjectVenvLauncherTests(unittest.TestCase):
    def test_external_python_forwards_arguments_and_exit_code(self):
        with patch("main.os.path.isfile", return_value=True), \
             patch("main.os.path.samefile", return_value=False), \
             patch("main.sys.argv", ["main.py", "--example"]), \
             patch("main.subprocess.call", return_value=7) as run:
            self.assertEqual(main._run_with_project_venv(), 7)
        command = run.call_args.args[0]
        self.assertTrue(command[0].endswith("python.exe") if main.os.name == "nt"
                        else command[0].endswith("python"))
        self.assertEqual(command[1], main.os.path.abspath(main.__file__))
        self.assertEqual(command[2:], ["--example"])

    def test_active_project_venv_does_not_restart(self):
        with patch("main.os.path.isfile", return_value=True), \
             patch("main.os.path.samefile", return_value=True), \
             patch("main.subprocess.call") as run:
            self.assertIsNone(main._run_with_project_venv())
        run.assert_not_called()

    @unittest.skipUnless(main.os.name == "nt", "Windows pythonw launcher")
    def test_pythonw_handoff_preserves_windowed_interpreter(self):
        with patch("main.os.path.isfile", return_value=True), \
             patch("main.os.path.samefile", return_value=False), \
             patch("main.sys.executable", r"C:\Python\pythonw.exe"), \
             patch("main.subprocess.call", return_value=0) as run:
            self.assertEqual(main._run_with_project_venv(), 0)
        self.assertTrue(run.call_args.args[0][0].endswith(r"Scripts\pythonw.exe"))

    def test_missing_venv_keeps_current_interpreter(self):
        with patch("main.os.path.isfile", return_value=False), \
             patch("main.subprocess.call") as run:
            self.assertIsNone(main._run_with_project_venv())
        run.assert_not_called()

    def test_failure_to_start_venv_returns_error(self):
        with patch("main.os.path.isfile", return_value=True), \
             patch("main.os.path.samefile", return_value=False), \
             patch("main.subprocess.call", side_effect=OSError("cannot start")), \
             patch("main.sys.stderr") as stderr:
            self.assertEqual(main._run_with_project_venv(), 1)
        self.assertIn("cannot start", "".join(call.args[0] for call in stderr.write.call_args_list))

    def test_windowed_handoff_failure_is_visible(self):
        with patch("main.os.path.isfile", return_value=True), \
             patch("main.os.path.samefile", return_value=False), \
             patch("main.subprocess.call", side_effect=OSError("cannot start")), \
             patch("main.sys.stderr", None), \
             patch("tkinter.messagebox.showerror") as error:
            self.assertEqual(main._run_with_project_venv(), 1)
        error.assert_called_once()
        self.assertIn("cannot start", error.call_args.args[1])


class NotificationUiTests(unittest.TestCase):
    def test_notification_network_call_runs_off_ui_thread(self):
        app = object.__new__(JHCISPersonSyncApp)
        window, button = MagicMock(), MagicMock()
        release = threading.Event()
        worker_threads = []
        real_thread = threading.Thread
        ui_thread = threading.get_ident()
        call_threads = []

        def thread_factory(*, target, daemon):
            thread = real_thread(target=target, daemon=daemon)
            worker_threads.append(thread)
            return thread

        def send(*_args):
            call_threads.append(threading.get_ident())
            if not release.wait(5):
                raise TimeoutError("test worker was not released")
            return True, "ok"

        with patch("main.threading.Thread", side_effect=thread_factory), \
             patch("notifier.send_telegram_message", side_effect=send), \
             patch("main.messagebox.showinfo") as show:
            try:
                app._test_notification_async(window, button, ("token", "chat"), None)
            finally:
                release.set()
            worker_threads[0].join(timeout=5)
            self.assertFalse(worker_threads[0].is_alive())
            self.assertEqual(len(call_threads), 1)
            self.assertNotEqual(call_threads[0], ui_thread)
            show.assert_not_called()
            window.after.call_args.args[1]()
            show.assert_called_once()

    def test_notification_result_is_applied_by_ui_callback(self):
        app = object.__new__(JHCISPersonSyncApp)
        window = MagicMock()
        button = MagicMock()

        def thread_factory(*, target, daemon):
            thread = MagicMock()
            thread.start.side_effect = target
            return thread

        with patch("main.threading.Thread", side_effect=thread_factory), \
             patch("notifier.send_telegram_message", return_value=(True, "ok")) as send, \
             patch("main.messagebox.showinfo") as show:
            app._test_notification_async(window, button, ("token", "chat"), None)
            send.assert_called_once()
            show.assert_not_called()
            self.assertEqual(button.configure.call_args.kwargs["state"], "disabled")
            window.after.call_args.args[1]()
            show.assert_called_once()
            self.assertEqual(button.configure.call_args.kwargs["state"], "normal")

    def test_notification_without_channel_does_not_start_worker(self):
        app = object.__new__(JHCISPersonSyncApp)
        with patch("main.threading.Thread") as thread, \
             patch("main.messagebox.showwarning") as warn:
            app._test_notification_async(MagicMock(), MagicMock(), None, None)
        thread.assert_not_called()
        warn.assert_called_once()

    def test_notification_worker_failure_is_reported_without_credentials(self):
        app = object.__new__(JHCISPersonSyncApp)
        window, button = MagicMock(), MagicMock()

        def thread_factory(*, target, daemon):
            thread = MagicMock()
            thread.start.side_effect = target
            return thread

        with patch("main.threading.Thread", side_effect=thread_factory), \
             patch("notifier.send_telegram_message", side_effect=ValueError("token")), \
             patch("main.log_error"), patch("main.messagebox.showerror") as error:
            app._test_notification_async(window, button, ("token", "chat"), None)
            window.after.call_args.args[1]()
        self.assertEqual(button.configure.call_args.kwargs["state"], "normal")
        error.assert_called_once()
        self.assertNotIn("token", error.call_args.args[1])


class ThemePreferenceTests(unittest.TestCase):
    def test_save_failure_does_not_claim_success_or_offer_restart(self):
        app = object.__new__(JHCISPersonSyncApp)
        app.config = {"appearance_mode": "light"}
        app.root = MagicMock()
        app.toast_manager = MagicMock()
        app.theme = MagicMock()
        app.theme.current_theme = "flatly"
        app.theme.style.theme.mode = "light"
        app.theme_var = MagicMock()
        app._apply_ui_theme = MagicMock()
        with patch("main.save_config", return_value=False), \
             patch("main.messagebox.showerror") as error, \
             patch("main.messagebox.askyesno") as restart:
            app._toggle_appearance()
        self.assertEqual(app.config["appearance_mode"], "light")
        error.assert_called_once()
        restart.assert_not_called()
        app.toast_manager.show.assert_not_called()
        self.assertEqual(
            [call.args[0] for call in app._apply_ui_theme.call_args_list],
            ["darkly", "flatly"],
        )

    def test_theme_change_persists_without_restart(self):
        app = object.__new__(JHCISPersonSyncApp)
        app.config = {"appearance_mode": "light", "other": 1}
        app.theme = MagicMock()
        app.theme.current_theme = "flatly"
        app.theme.style.theme.mode = "dark"
        app.theme_var = MagicMock()
        app.toast_manager = MagicMock()
        app._apply_ui_theme = MagicMock()
        with patch("main.save_config", return_value=True) as save:
            app._change_theme("darkly")
        save.assert_called_once_with(
            {"appearance_mode": "dark", "other": 1, "ui_theme": "darkly"}
        )
        self.assertEqual(app.config["ui_theme"], "darkly")
        app._apply_ui_theme.assert_called_once_with("darkly")


class SchedulerUiTests(unittest.TestCase):
    def setUp(self):
        self.app = object.__new__(JHCISPersonSyncApp)
        self.app.root = MagicMock()
        self.app.config = {"schedule": {"sync_times": ["12:00"]}}
        self.app.schedule_running = False
        self.app.schedule_stop = threading.Event()
        self.app._auto_sync_job = MagicMock()

    def test_restart_stops_old_jobs_without_waiting_on_ui_thread(self):
        with patch("main.threading.Thread") as thread, \
             patch("main.time.sleep") as sleep, patch("main.log_info"):
            self.app._start_scheduler()
            old_scheduler, old_stop = thread.call_args.kwargs["args"]
            self.app._restart_scheduler()
            new_scheduler, new_stop = thread.call_args.kwargs["args"]
            old_scheduler.jobs[0].job_func()
            self.app._auto_sync_job.assert_not_called()
            new_scheduler.jobs[0].job_func()
            self.app._auto_sync_job.assert_called_once()
            self.assertTrue(old_stop.is_set())
            self.assertFalse(new_stop.is_set())
            self.assertIsNot(old_scheduler, new_scheduler)
            sleep.assert_not_called()

    def test_invalid_schedule_is_reported_without_starting_worker(self):
        self.app.config["schedule"]["sync_times"] = ["invalid"]
        with patch("main.threading.Thread") as thread, \
             patch("main.log_error"), patch("main.messagebox.showerror") as error:
            self.app._start_scheduler()
        thread.assert_not_called()
        error.assert_called_once()
        self.assertFalse(self.app.schedule_running)


class FullSyncFlowTests(unittest.TestCase):
    def setUp(self):
        self.app = object.__new__(JHCISPersonSyncApp)
        self.app._queue_data_flow_status = MagicMock()
        self.app._queue_hospital_flow_status = MagicMock()
        self.config = {
            "district_db": {},
            "jhcis_default": {},
            "hostatom_db": {"batch_size": 10},
            "sync_options": {"sync_mode": "incremental", "hospital_scope": "selected_only"},
            "hospitals": [
                {"code": "001", "name": "One", "selected": True},
                {"code": "002", "name": "Two", "selected": False},
            ],
        }
        self.mappings = [
            {"task_code": "ONE", "jhcis_extract_sql": "SELECT pid FROM person", "is_active": 1},
            {"task_code": "TWO", "jhcis_extract_sql": "SELECT pid FROM person", "is_active": 1},
            {"task_code": "SKIP", "jhcis_extract_sql": None, "is_active": 1},
            {"task_code": "OFF", "jhcis_extract_sql": "SELECT pid FROM person", "is_active": 0},
        ]

    def test_scope_display_tracks_selected_all_and_empty_hospitals(self):
        self.app.config = self.config
        self.app.sync_scope_summary_var = MagicMock()
        self.app.sync_scope_hospital_list = MagicMock()
        self.app.hospital_scope_var = MagicMock()
        self.app.hospital_scope_var.get.return_value = "selected_only"

        self.app._update_sync_scope_summary()
        hospital_list = self.app.sync_scope_hospital_list
        self.assertEqual(hospital_list.insert.call_args.args[1], "001 - One")

        self.app.hospital_scope_var.get.return_value = "all"
        self.app._update_sync_scope_summary()
        self.assertEqual(hospital_list.insert.call_args.args[1], "001 - One\n002 - Two")

        self.app.hospital_scope_var.get.return_value = "selected_only"
        self.config["hospitals"][0]["selected"] = False
        self.app._update_sync_scope_summary()
        self.assertEqual(hospital_list.insert.call_args.args[1], "ไม่มีสถานบริการในขอบเขต")

    @patch("main.get_district_db_config", return_value={})
    @patch("main.sync_jhcis_to_district", return_value={"count": 3})
    def test_first_stage_uses_active_configured_mappings_and_selected_hospitals(
        self, sync_jhcis, _district_config
    ):
        success, summary, details = self.app._perform_jhcis_to_district(
            config=self.config, mappings=self.mappings
        )
        self.assertTrue(success)
        self.assertIn("สำเร็จ 2/2", summary)
        self.assertIn("ข้าม 1 Mapping", summary)
        self.assertTrue(any("SKIP" in detail for detail in details))
        self.assertEqual([c.args[0]["task_code"] for c in sync_jhcis.call_args_list], ["ONE", "TWO"])
        self.assertTrue(all(c.args[1]["code"] == "001" for c in sync_jhcis.call_args_list))
        self.assertTrue(all(c.kwargs["sync_options"]["sync_mode"] == "full" for c in sync_jhcis.call_args_list))

    @patch("main.get_district_db_config", return_value={})
    @patch("main.sync_jhcis_to_district", return_value={"count": 3, "excluded_count": 2})
    def test_first_stage_includes_excluded_count_in_hospital_details(
        self, _sync_jhcis, _district_config
    ):
        success, _, details = self.app._perform_jhcis_to_district(
            config=self.config, mappings=self.mappings[:1]
        )
        self.assertTrue(success)
        self.assertIn("คัดออก 2 แถว", details[0])

    @patch("main.get_district_db_config", return_value={})
    @patch("main.run_sync_task", return_value={"count": 2, "message": "OK"})
    def test_cloud_stage_uses_all_active_mappings_and_selected_codes(self, run_task, _district_config):
        success, summary, _details = self.app._perform_district_to_cloud(
            config=self.config, mappings=self.mappings
        )
        self.assertTrue(success)
        self.assertIn("สำเร็จ 3/3", summary)
        self.assertEqual([c.args[0]["task_code"] for c in run_task.call_args_list], ["ONE", "TWO", "SKIP"])
        self.assertTrue(all(c.kwargs["selected_hospcodes"] == ["001"] for c in run_task.call_args_list))
        self.assertTrue(all(c.kwargs["sync_options"]["sync_mode"] == "full" for c in run_task.call_args_list))

    @patch("main.get_district_db_config", return_value={})
    @patch("main.run_sync_task", return_value={"count": 0})
    def test_cloud_all_scope_does_not_apply_selection_filter(self, run_task, _district_config):
        self.config["sync_options"]["hospital_scope"] = "all"
        self.app._perform_district_to_cloud(config=self.config, mappings=self.mappings)
        self.assertTrue(all(c.kwargs["selected_hospcodes"] is None for c in run_task.call_args_list))

    @patch("main.get_district_db_config", return_value={})
    @patch("main.run_sync_task")
    def test_cloud_rejects_missing_code_even_when_other_hospitals_have_codes(self, run_task, _district_config):
        self.config["hospitals"][1].update(code="", selected=True)
        with self.assertRaisesRegex(ValueError, "รหัส"):
            self.app._perform_district_to_cloud(config=self.config, mappings=self.mappings)
        run_task.assert_not_called()

    @patch("main.get_district_db_config", return_value={})
    @patch("main.sync_jhcis_to_district", return_value={"count": 1})
    def test_first_stage_all_scope_uses_every_configured_hospital(self, sync_jhcis, _district_config):
        self.config["sync_options"]["hospital_scope"] = "all"
        self.app._perform_jhcis_to_district(config=self.config, mappings=self.mappings[:1])
        self.assertEqual([c.args[1]["code"] for c in sync_jhcis.call_args_list], ["001", "002"])

    @patch("main.get_district_db_config", return_value={})
    @patch("main.sync_jhcis_to_district")
    def test_first_stage_rejects_missing_code_before_transfers(self, sync_jhcis, _district_config):
        self.config["hospitals"][1].update(code="", selected=True)
        with self.assertRaisesRegex(ValueError, "รหัส"):
            self.app._perform_jhcis_to_district(config=self.config, mappings=self.mappings)
        sync_jhcis.assert_not_called()

    def test_full_pipeline_runs_second_stage_only_after_first_succeeds(self):
        class ImmediateThread:
            def __init__(self, target, daemon):
                self.target = target

            def start(self):
                self.target()

        for first_ok in (True, False):
            with self.subTest(first_ok=first_ok):
                app = object.__new__(JHCISPersonSyncApp)
                app.config = self.config
                app.sync_lock = threading.Lock()
                app.root = MagicMock()
                app.root.after.side_effect = lambda _delay, fn, *args: fn(*args)
                app.status_var = MagicMock()
                app._ensure_sync_scope_ready = MagicMock(return_value=True)
                app._on_sync_option_change = MagicMock(return_value=True)
                app._set_sync_action_buttons = MagicMock()
                app._set_data_flow_status = MagicMock()
                app._queue_data_flow_state = MagicMock()
                app._queue_process_monitor = MagicMock()
                app._manual_sync_finished = MagicMock()
                app._perform_jhcis_to_district = MagicMock(return_value=(first_ok, "first", []))
                app._perform_district_to_cloud = MagicMock(return_value=(True, "second", []))

                with patch("main.threading.Thread", ImmediateThread), \
                        patch("main.get_district_db_config", return_value={}), \
                        patch("main.get_sql_mappings", return_value=self.mappings), \
                        patch("main.send_notification"):
                    app._manual_sync()

                first_args = app._perform_jhcis_to_district.call_args.kwargs
                self.assertEqual([m["task_code"] for m in first_args["mappings"]], ["ONE", "TWO", "SKIP"])
                if first_ok:
                    second_args = app._perform_district_to_cloud.call_args.kwargs
                    self.assertIs(first_args["config"], second_args["config"])
                    self.assertIs(first_args["mappings"], second_args["mappings"])
                else:
                    app._perform_district_to_cloud.assert_not_called()
                self.assertFalse(app.sync_lock.locked())
                app._manual_sync_finished.assert_called_once()


class SelectedHospitalFilterTests(unittest.TestCase):
    def setUp(self):
        self.mapping = {
            "task_code": "TEST",
            "district_table": "org_test",
            "host_staging_table": "store_test",
            "host_procedure_name": "merge_test",
        }
        self.config = {"district_db": {}, "hostatom_db": {}}
        self.connection = MagicMock()
        self.columns_cursor = MagicMock()
        self.connection.cursor.return_value = self.columns_cursor
        self.columns_cursor.description = [("pid",)]
        self.report_patch = patch("sync_engine._dynamic_report")
        self.report_patch.start()
        self.addCleanup(self.report_patch.stop)
        self.error_patch = patch("sync_engine.log_error")
        self.error_patch.start()
        self.addCleanup(self.error_patch.stop)

    def test_selected_scope_without_hospital_column_fails_before_host_connection(self):
        with patch("sync_engine.get_district_db_config", return_value={}), \
                patch("sync_engine.get_district_connection", return_value=self.connection), \
                patch("sync_engine.get_district_sync_hostatom_connection") as host:
            with self.assertRaisesRegex(ValueError, "hospcode"):
                run_sync_task(self.mapping, config=self.config, selected_hospcodes=["001"])
        host.assert_not_called()

    def test_empty_selected_scope_fails_before_database_connection(self):
        with patch("sync_engine.get_district_db_config", return_value={}), \
                patch("sync_engine.get_district_connection") as district:
            with self.assertRaises(ValueError):
                run_sync_task(self.mapping, config=self.config, selected_hospcodes=[])
        district.assert_not_called()

    def test_blank_selected_code_fails_before_database_connection(self):
        with patch("sync_engine.get_district_db_config", return_value={}), \
                patch("sync_engine.get_district_connection") as district:
            with self.assertRaises(ValueError):
                run_sync_task(self.mapping, config=self.config, selected_hospcodes=["001", " "])
        district.assert_not_called()

    def test_selected_codes_filter_both_count_and_read_queries(self):
        count_cursor = MagicMock()
        count_cursor.fetchone.return_value = (0,)
        source_cursor = MagicMock()
        source_cursor.description = [("HOSPCODE",), ("pid",)]
        source_cursor.fetchmany.return_value = []
        self.columns_cursor.description = source_cursor.description
        self.connection.cursor.side_effect = [self.columns_cursor, count_cursor, source_cursor]
        host_connection = MagicMock()
        host_cursor = MagicMock()
        host_cursor.fetchone.return_value = (1,)
        host_cursor.description = source_cursor.description
        host_connection.cursor.side_effect = [host_cursor, MagicMock(), MagicMock()]

        with patch("sync_engine.get_district_db_config", return_value={}), \
                patch("sync_engine.get_district_connection", return_value=self.connection), \
                patch("sync_engine.get_district_sync_hostatom_connection", return_value=host_connection):
            run_sync_task(self.mapping, config=self.config, selected_hospcodes=[" 001 ", "002"])

        expected_params = ("001", "002")
        for cursor in (count_cursor, source_cursor):
            sql, params = cursor.execute.call_args.args
            self.assertIn("WHERE `HOSPCODE` IN (%s, %s)", sql)
            self.assertEqual(params, expected_params)


if __name__ == "__main__":
    unittest.main()
