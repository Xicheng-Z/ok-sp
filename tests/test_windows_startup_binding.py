"""Regression: follow the packaged app entry through normal window binding."""
import os
from pathlib import Path
import sys
from types import SimpleNamespace
import unittest
from unittest.mock import Mock, patch

if sys.platform != 'win32':
    raise unittest.SkipTest('Windows framework required')

import main
from src import estate_live as live, windows
from src.config import GAME_CLASS, GAME_EXE, build_config


class WindowsStartupBindingTest(unittest.TestCase):
    def test_packaged_main_opens_directly_without_window_probe_binding_or_dialog(self):
        app = Mock()
        try:
            with patch.object(sys, 'argv', ['main.py']), patch.dict(os.environ, {'OK_SP_GAME_EXE': ''}), \
                 patch('pyappify.is_package_install', return_value=True), \
                 patch('pyappify.install_portable_launcher') as install, \
                 patch.object(windows, 'choose', side_effect=AssertionError('ordinary launch must not show dialog')) as choose, \
                 patch.object(windows.win32_window, 'find_all_visible_windows', side_effect=AssertionError('must not enumerate host windows')), \
                 patch.object(windows, 'connect_game', side_effect=AssertionError('must not bind host game')), \
                 patch.object(live, '_selected', None), patch.object(main, 'create_app', return_value=app) as create:
                main.main()
                self.assertEqual(live._selected, None)
                self.assertEqual(sys.argv, ['main.py'])
            choose.assert_not_called()
            install.assert_called_once()
            app.start.assert_called_once()
            config = create.call_args.args[0]
            self.assertEqual(config['windows']['capture_method'], ['WGC'])
            self.assertEqual(config['windows']['interaction'], [windows.地产前台键鼠])
            self.assertEqual(config['child_session'], {'resolution': (1920, 1080)})
            self.assertFalse(config['windows']['start_exe'])
            self.assertIn(['src.tasks.TrainingTask', 'TrainingTask'], config['onetime_tasks'])
        finally:
            os.chdir(Path(__file__).resolve().parent.parent)
class CliChildSessionDefaultTests(unittest.TestCase):
    """Pure-stub main() routing: no real GUI/Start/agent/config/process operations."""

    def run_main(self, argv, *, env=None, choose=None, connect=None, from_env=None):
        argv = list(argv)
        chosen = Mock(return_value={"onetime_tasks": [["src.tasks.AutoEstateTask", "GameEstateTask"]], "route": "choose"}) if choose is None else choose
        connected = Mock(return_value={"onetime_tasks": [["src.tasks.AutoEstateTask", "GameEstateTask"]], "route": "child"}) if connect is None else connect
        env_config = Mock(return_value={"onetime_tasks": [["src.tasks.AutoEstateTask", "GameEstateTask"]], "route": "env"}) if from_env is None else from_env
        app = Mock()
        create = Mock(return_value=app)
        environment = {"OK_SP_GAME_EXE": ""}
        if env:
            environment.update(env)
        try:
            with patch.object(sys, "argv", argv), patch.dict(os.environ, environment), \
                 patch("pyappify.is_package_install", return_value=False), \
                 patch.object(main.os, "chdir"), \
                 patch.object(main, "create_app", create), \
                 patch.object(main, "config_from_env", env_config), \
                 patch.object(windows, "choose", chosen), \
                 patch.object(windows, "connect_child_session", connected):
                try:
                    main.main()
                finally:
                    remaining_argv = list(sys.argv)
        finally:
            self.last_argv = list(remaining_argv)
        return {"argv": remaining_argv, "choose": chosen, "connect": connected, "env": env_config, "create": create, "app": app}

    def task_names(self, config):
        return [name for _, name in config["onetime_tasks"]]

    def test_gui_without_flags_opens_same_main_directly_no_dialog_or_host_window(self):
        r = self.run_main(["main.py"])
        r["choose"].assert_not_called()
        r["connect"].assert_not_called()
        r["env"].assert_not_called()
        config = r["create"].call_args.args[0]
        self.assertEqual(r["argv"], ["main.py"])
        r["app"].start.assert_called_once_with()
        self.assertEqual(config["windows"]["capture_method"], ["WGC"])
        self.assertEqual(config["windows"]["interaction"], [windows.地产前台键鼠])
        self.assertEqual(config["child_session"], {"resolution": (1920, 1080)})
        self.assertNotIn("_ok_initial_capture", config)
        self.assertEqual(self.task_names(config), [
            "DailyUnifiedTask", "GameEstateTask", "CoffeeTask", "VineTask", "RidingTask", "CombatTask", "TrainingTask", "HotelTask"])
    def test_upstream_lists_both_once_and_host_only_legacy_config_has_no_child(self):
        from ok.device.DeviceManager import DeviceManager
        def manager(cfg, capture):
            dm = DeviceManager.__new__(DeviceManager)
            dm.windows_capture_config = cfg['windows']
            dm.child_session_config = cfg.get('child_session')
            dm.device_dict = {'pc': {'device': 'windows', 'imei': 'pc'}}
            dm.config = {'preferred': 'pc', 'capture': capture, 'interaction': ''}
            dm._temp_capture = None
            dm._temp_interaction = None
            return dm
        unified = windows.connect_unified()
        dm = manager(unified, 'windows')
        self.assertEqual(dm.available_capture_methods({'device': 'windows'}), ['WGC', 'ChildSession'])
        self.assertEqual(len(dm.available_capture_methods({'device': 'windows'})), len(set(dm.available_capture_methods({'device': 'windows'}))) )
        self.assertEqual(dm.available_interaction_methods({'device': 'windows'}), ['地产前台键鼠'])
        # Re-applying configure() must not re-introduce a duplicate or change configured lists.
        before = list(unified['windows']['capture_method'])
        windows.configure(unified)
        self.assertEqual(unified['windows']['capture_method'], before)
        self.assertEqual(dm.available_capture_methods({'device': 'windows'}), ['WGC', 'ChildSession'])
        dm_child = manager(unified, 'ChildSession')
        self.assertEqual(dm_child.available_interaction_methods({'device': 'windows'}), ['ChildSession'])
        self.assertEqual(dm_child.available_capture_methods({'device': 'windows'}), ['WGC', 'ChildSession'])
        # Explicit legacy host-only config still offers no ChildSession.
        ordinary = windows.connect_host_only()
        dm2 = manager(ordinary, 'WGC')
        self.assertEqual(dm2.available_capture_methods({'device': 'windows'}), ['WGC'])
        self.assertNotIn('ChildSession', dm2.available_interaction_methods({'device': 'windows'}))

    def test_default_task_flags_use_direct_unified_config_while_tools_and_env_unchanged(self):
        r = self.run_main(['main.py', '--combat', '--activities', '--combat'])
        r['choose'].assert_not_called()
        r['connect'].assert_not_called()
        self.assertEqual(r['argv'], ['main.py'])
        self.assertEqual(self.task_names(r['create'].call_args.args[0]), ['CombatTask'])
        cfg = windows.connect_unified()
        windows.configure(cfg)
        self.assertEqual(cfg['windows']['capture_method'], ['WGC'])
        self.assertEqual(cfg['child_session'], {'resolution': (1920, 1080)})
        # build_config itself remains host-only for env/tools/diagnostics.
        legacy = build_config(GAME_EXE, GAME_CLASS, 'SilverPalace')
        self.assertNotIn('child_session', legacy)

    def test_explicit_child_session_uses_unified_config_and_consumes_duplicates(self):
        r = self.run_main(["main.py", "--child-session", "--child-session", "--activities", "--activities"])
        r["connect"].assert_called_once_with()
        r["choose"].assert_not_called()
        config = r["create"].call_args.args[0]
        self.assertEqual(r["argv"], ["main.py"])
        self.assertEqual(self.task_names(config), ["CoffeeTask", "VineTask", "RidingTask"])

    def test_explicit_no_child_session_uses_original_choose_and_consumes_flag(self):
        for extra, expected in (([], "full"), (["--combat"], "combat"), (["--activities"], "activities")):
            with self.subTest(extra=extra):
                r = self.run_main(["main.py", "--no-child-session", "--no-child-session"] + extra)
                r["choose"].assert_called_once_with(allow_child_session=False)
                r["connect"].assert_not_called()
                r["env"].assert_not_called()
                config = r["create"].call_args.args[0]
                self.assertEqual(config["route"], "choose")
                self.assertEqual(r["argv"], ["main.py"])
                names = self.task_names(config)
                if expected == "full":
                    self.assertIn("CombatTask", names)
                    self.assertIn("CoffeeTask", names)
                elif expected == "combat":
                    self.assertEqual(names, ["CombatTask"])
                else:
                    self.assertEqual(names, ["CoffeeTask", "VineTask", "RidingTask"])

    def test_conflicting_child_session_flags_rejected_before_any_route_or_app(self):
        choose = Mock(side_effect=AssertionError("must not choose"))
        connect = Mock(side_effect=AssertionError("must not connect"))
        env_config = Mock(side_effect=AssertionError("must not read env route"))
        for argv in (["main.py", "--child-session", "--no-child-session"],
                     ["main.py", "--no-child-session", "--child-session", "--tools", "--activities"]):
            with self.subTest(argv=argv):
                with self.assertRaisesRegex(RuntimeError, "--no-child-session"):
                    self.run_main(argv, choose=choose, connect=connect, from_env=env_config)
                self.assertEqual(self.last_argv, ["main.py"])
        choose.assert_not_called(); connect.assert_not_called(); env_config.assert_not_called()

    def test_explicit_child_session_still_rejects_tools_env_headless_and_hyphen_h(self):
        cases = [
            (["main.py", "--child-session", "--tools"], {}, "只读诊断入口"),
            (["main.py", "--child-session"], {"OK_SP_GAME_EXE": "SilverPalaceClient-Win64-Shipping.exe"}, "只读诊断入口"),
            (["main.py", "--child-session", "-h"], {}, "需要图形界面"),
            (["main.py", "--child-session", "--headless"], {}, "需要图形界面"),
            (["main.py", "--child-session", "--tools", "--headless"], {}, "只读诊断入口"),
        ]
        for argv, env, message in cases:
            with self.subTest(argv=argv, env=env):
                choose = Mock(side_effect=AssertionError("must not choose"))
                connect = Mock(side_effect=AssertionError("must not connect"))
                env_config = Mock(side_effect=AssertionError("must not config env"))
                with self.assertRaisesRegex(RuntimeError, message):
                    self.run_main(argv, env=env, choose=choose, connect=connect, from_env=env_config)
                choose.assert_not_called(); connect.assert_not_called(); env_config.assert_not_called()
                self.assertNotIn("--child-session", self.last_argv)
                self.assertNotIn("--tools", self.last_argv)
                for flag in ("-h", "--headless"):
                    if flag in argv:
                        self.assertIn(flag, self.last_argv)

    def test_tools_env_and_headless_default_keep_original_routes(self):
        r = self.run_main(["main.py", "--tools", "--tools", "--combat"])
        r["choose"].assert_called_once_with(tools=True)
        r["connect"].assert_not_called(); r["env"].assert_not_called()
        self.assertEqual(r["create"].call_args.args[0]["route"], "choose")
        self.assertEqual(r["argv"], ["main.py"])
        r = self.run_main(["main.py", "--activities"], env={"OK_SP_GAME_EXE": "SilverPalaceClient-Win64-Shipping.exe"})
        r["env"].assert_called_once_with()
        r["choose"].assert_not_called(); r["connect"].assert_not_called()
        self.assertEqual(r["create"].call_args.args[0]["route"], "env")
        self.assertEqual(r["argv"], ["main.py"])
        for flag in ("-h", "--headless"):
            with self.subTest(flag=flag):
                r = self.run_main(["main.py", flag, "--no-child-session", "--activities"])
                r["choose"].assert_not_called()
                r["connect"].assert_not_called(); r["env"].assert_not_called()
                config = r["create"].call_args.args[0]
                self.assertNotIn('child_session', config)
                self.assertEqual(config['windows']['capture_method'], ['WGC'])
                self.assertFalse(config['windows']['start_exe'])
                self.assertEqual(r["argv"], ["main.py", flag])
                self.assertEqual(self.task_names(config), ["CoffeeTask", "VineTask", "RidingTask"])

    def test_explicit_no_child_with_tools_or_env_stays_on_original_paths(self):
        r = self.run_main(["main.py", "--no-child-session", "--tools"])
        r["choose"].assert_called_once_with(tools=True)
        r["connect"].assert_not_called(); r["env"].assert_not_called()
        self.assertEqual(r["argv"], ["main.py"])
        r = self.run_main(["main.py", "--no-child-session"], env={"OK_SP_GAME_EXE": "SilverPalaceClient-Win64-Shipping.exe"})
        r["env"].assert_called_once_with()
        r["choose"].assert_not_called(); r["connect"].assert_not_called()
        self.assertEqual(r["argv"], ["main.py"])

    def test_elevation_receives_original_task_flags(self):
        for flag in ("--combat", "--activities"):
            args = [flag, "--task=Task Name", "--no-child-session", flag]
            with self.subTest(flag=flag), patch("main.ensure_task_admin") as admin, patch("src.launcher.connect_task", return_value=None):
                result = self.run_main(["main.py", *args])
                admin.assert_called_once_with(args)
                self.assertEqual(result["argv"], ["main.py", "--task=Task Name"])

    def test_plain_headless_never_chooses_a_window(self):
        result = self.run_main(["main.py", "--headless"])
        result["choose"].assert_not_called()
        self.assertNotIn("child_session", result["create"].call_args.args[0])

    def test_unrelated_runtime_args_are_preserved_while_project_flags_are_consumed(self):
        with patch("main.ensure_task_admin"), patch("src.launcher.connect_task", return_value=None) as task:
            r = self.run_main(["main.py", "--no-child-session", "--headless", "--debug", "-t", "TaskName"])
        task.assert_called_once_with()
        r["choose"].assert_not_called()
        r["connect"].assert_not_called()
        self.assertEqual(r["argv"], ["main.py", "--headless", "--debug", "-t", "TaskName"])

    def test_explicit_child_route_with_combat_and_activities_flags_registration_contract(self):
        r = self.run_main(["main.py", "--child-session", "--combat", "--activities", "--combat"])
        r["connect"].assert_called_once_with()
        r["choose"].assert_not_called()
        self.assertEqual(r["argv"], ["main.py"])
        self.assertEqual(self.task_names(r["create"].call_args.args[0]), ["CombatTask"])

class ChooseDialogOffscreenTests(unittest.TestCase):
    """Real Qt widgets under offscreen platform; all host/game/start seams mocked."""

    def setUp(self):
        self.env = patch.dict(os.environ, {"QT_QPA_PLATFORM": "offscreen", "OK_SP_GAME_EXE": ""})
        self.env.start()
        self.addCleanup(self.env.stop)

    def _buttons(self, dialog):
        from PySide6.QtWidgets import QPushButton
        return {button.text(): button for button in dialog.findChildren(QPushButton)}

    def _labels(self, dialog):
        from PySide6.QtWidgets import QLabel
        return [label.text() for label in dialog.findChildren(QLabel)]

    def _run_choose(self, action, *, windows_found=None, tools=False, allow_child_session=True,
                    connect_game=None, connect_child=None, request_start=None, instrument=False):
        from PySide6.QtCore import QTimer
        from PySide6.QtWidgets import QApplication, QDialog
        observed = {}
        orig_exec = QDialog.exec
        def exec_with_action(dialog):
            def click():
                try:
                    action(dialog, observed)
                except Exception as exc:
                    observed["action_error"] = exc
                    dialog.reject()
                finally:
                    observed["finished"] = True
            QTimer.singleShot(0, click)
            return orig_exec(dialog)
        patches = [
            patch.object(windows.win32_window, "find_all_visible_windows", return_value=list(windows_found or [])),
            patch.object(windows.win32gui, "GetClassName", return_value=GAME_CLASS),
            patch.object(windows, "connect_game", connect_game if connect_game is not None else Mock(side_effect=AssertionError("connect_game not expected"))),
            patch.object(windows, "connect_child_session", connect_child if connect_child is not None else Mock(side_effect=AssertionError("child not expected"))),
            patch.object(QDialog, "exec", exec_with_action),
        ]
        if instrument:
            fakes = self._install_qt_instruments(patches)
            observed.update(fakes)
        from contextlib import ExitStack
        with ExitStack() as stack:
            for item in patches:
                stack.enter_context(item)
            # request_start is imported inside choose from src.game_start.
            if request_start is not None:
                with patch("src.game_start.request_start", request_start):
                    result = windows.choose(tools=tools, allow_child_session=allow_child_session)
            else:
                with patch("src.game_start.request_start", side_effect=AssertionError("request_start not expected")):
                    result = windows.choose(tools=tools, allow_child_session=allow_child_session)
        self.assertNotIn("action_error", observed)
        return result, observed

    def _install_qt_instruments(self, patches):
        instances = {"locks": [], "timers": [], "elapsed": []}
        class FakeSignal:
            def __init__(self): self.callback = None
            def connect(self, callback): self.callback = callback
        class FakeLock:
            def __init__(self, path):
                self.path = path; self.locked = False; self.unlocks = 0; self.try_count = 0
                instances["locks"].append(self)
            def setStaleLockTime(self, value): pass
            def tryLock(self, timeout=0):
                self.try_count += 1
                if self.locked: return False
                self.locked = True; return True
            def isLocked(self): return self.locked
            def unlock(self):
                if self.locked: self.locked = False; self.unlocks += 1
                return True
        class FakeTimer:
            def __init__(self, parent=None):
                self.timeout = FakeSignal(); self.active = False; self.starts = 0; self.stops = 0
                instances["timers"].append(self)
            def start(self, ms): self.active = True; self.starts += 1
            def stop(self):
                if self.active or self.stops == 0: self.stops += 1
                self.active = False
        class FakeElapsed:
            def __init__(self): self.value = 0; self.running = False; instances["elapsed"].append(self)
            def start(self): self.running = True; self.value = 0
            def elapsed(self): return self.value
        patches.extend([
            patch("PySide6.QtCore.QLockFile", FakeLock),
            patch("PySide6.QtCore.QTimer", FakeTimer),
            patch("PySide6.QtCore.QElapsedTimer", FakeElapsed),
        ])
        return instances

    def test_offscreen_detected_game_shows_child_option_foreground_default_and_child_click_skips_host(self):
        row = (100, "SilverPalace ", GAME_EXE, "C:/mock/bin/" + GAME_EXE)
        child = Mock(return_value={"route": "child", "child_session": {"resolution": (1920, 1080)}})
        connect_game = Mock(side_effect=AssertionError("detection/child click must not bind host game"))
        def click_child(dialog, observed):
            buttons = self._buttons(dialog)
            observed["texts"] = sorted(buttons)
            observed["foreground_default"] = buttons["连接前台游戏"].isDefault()
            observed["child_default"] = buttons["子会话启动"].isDefault()
            observed["foreground_tooltip"] = buttons["连接前台游戏"].toolTip()
            self.assertIn("已检测到游戏窗口", " ".join(self._labels(dialog)))
            buttons["子会话启动"].click()
        result, observed = self._run_choose(click_child, windows_found=[row], connect_game=connect_game, connect_child=child)
        self.assertEqual(result, {"route": "child", "child_session": {"resolution": (1920, 1080)}})
        child.assert_called_once_with()
        connect_game.assert_not_called()
        self.assertTrue(observed["foreground_default"])
        self.assertFalse(observed["child_default"])
        for text in ("离线截图…", "自动地产 · 独立窗口", "启动游戏（TapTap）", "连接前台游戏", "子会话启动"):
            self.assertIn(text, observed["texts"])
        self.assertNotIn("重试连接", observed["texts"])
        self.assertIn("重新验证", observed["foreground_tooltip"])


    def test_choose_preserves_existing_application(self):
        from PySide6.QtWidgets import QApplication
        existing = QApplication.instance()
        app = existing or QApplication([])
        try:
            for _ in range(2):
                result, _ = self._run_choose(lambda dialog, observed: dialog.reject(), windows_found=[])
                self.assertIsNone(result)
                self.assertIs(QApplication.instance(), app)
        finally:
            if existing is None and QApplication.instance() is app:
                app.shutdown()

    def test_offscreen_detected_game_cancel_returns_none_without_binding_or_starting(self):
        row = (100, "SilverPalace ", GAME_EXE, "C:/mock/bin/" + GAME_EXE)
        connect_game = Mock(side_effect=AssertionError("cancel must not bind/connect"))
        child = Mock(side_effect=AssertionError("cancel must not choose child session"))
        def cancel(dialog, observed):
            observed["texts"] = sorted(self._buttons(dialog))
            dialog.reject()
        result, observed = self._run_choose(cancel, windows_found=[row], connect_game=connect_game, connect_child=child)
        self.assertIsNone(result)
        self.assertIn("子会话启动", observed["texts"])
        self.assertIn("连接前台游戏", observed["texts"])
        connect_game.assert_not_called(); child.assert_not_called()

    def test_offscreen_detected_game_foreground_click_revalidates_and_failure_stays_then_cancel_none(self):
        row = (100, "SilverPalace ", GAME_EXE, "C:/mock/bin/" + GAME_EXE)
        success = {"route": "foreground", "child_session": None}
        connect_game = Mock(side_effect=[RuntimeError("窗口已变化，请重试"), success])
        def click_foreground_twice(dialog, observed):
            button = self._buttons(dialog)["连接前台游戏"]
            button.click()
            self.assertEqual(button.isDefault(), True)
            observed["status_after_failure"] = " ".join(self._labels(dialog))
            # Failed revalidation must not accept/close the dialog.
            self.assertTrue(dialog.isVisible())
            self.assertEqual(connect_game.call_count, 1)
            button.click()
        result, observed = self._run_choose(click_foreground_twice, windows_found=[row], connect_game=connect_game)
        self.assertEqual(result, success)
        self.assertEqual(connect_game.call_count, 2)
        self.assertIn("窗口已变化，请重试", observed["status_after_failure"])
        # Starting detected game must not invoke connect_game before the first click.
        # Fresh-connect test asserts only the two on-click calls: no initial bind happened before click (count checked in action).

    def test_offscreen_no_game_shows_child_and_retry_default_cancel_does_not_launch(self):
        connect_game = Mock(side_effect=AssertionError("cancel/initial detection must not connect"))
        child = Mock(side_effect=AssertionError("cancel must not select child session"))
        def cancel(dialog, observed):
            buttons = self._buttons(dialog)
            observed["texts"] = sorted(buttons)
            observed["retry_default"] = buttons["重试连接"].isDefault()
            self.assertIn("未找到白银之城", " ".join(self._labels(dialog)))
            dialog.reject()
        result, observed = self._run_choose(cancel, windows_found=[], connect_game=connect_game, connect_child=child)
        self.assertIsNone(result)
        self.assertIn("重试连接", observed["texts"])
        self.assertIn("子会话启动", observed["texts"])
        self.assertIn("启动游戏（TapTap）", observed["texts"])
        self.assertTrue(observed["retry_default"])
        connect_game.assert_not_called(); child.assert_not_called()

    def test_offscreen_no_game_child_click_returns_child_without_host_window(self):
        child = Mock(return_value={"route": "child"})
        connect_game = Mock(side_effect=AssertionError("child button must not require/revalidate host window"))
        def click_child(dialog, observed):
            buttons = self._buttons(dialog)
            self.assertFalse(buttons["子会话启动"].isDefault())
            buttons["子会话启动"].click()
        result, _ = self._run_choose(click_child, windows_found=[], connect_game=connect_game, connect_child=child)
        self.assertEqual(result, {"route": "child"})
        child.assert_called_once_with(); connect_game.assert_not_called()

    def test_offscreen_tools_and_host_only_no_child_button(self):
        connect_game = Mock(return_value={"route": "diagnostics", "child_session": None})
        def click_diag(dialog, observed):
            buttons = self._buttons(dialog)
            observed["texts"] = sorted(buttons)
            buttons["窗口诊断（只读）"].click()
        result, observed = self._run_choose(click_diag, windows_found=[], tools=True, connect_game=connect_game)
        self.assertEqual(result["route"], "diagnostics")
        self.assertNotIn("子会话启动", observed["texts"])
        self.assertNotIn("启动游戏（TapTap）", observed["texts"])
        self.assertIn("窗口诊断（只读）", observed["texts"])
        connect_game.assert_called_once_with(diagnostics=True)
        # Explicit GUI --no-child-session passes allow_child_session=False.
        child = Mock(side_effect=AssertionError("must be hidden"))
        def cancel(dialog, observed):
            observed["texts"] = sorted(self._buttons(dialog))
            dialog.reject()
        result, observed = self._run_choose(cancel, windows_found=[], allow_child_session=False, connect_game=Mock(), connect_child=child)
        self.assertIsNone(result)
        self.assertNotIn("子会话启动", observed["texts"])
        self.assertIn("重试连接", observed["texts"])

    def test_offscreen_taptap_lock_timer_cleanup_no_repeat_and_timeout_release(self):
        child = Mock(return_value={"route": "child"})
        request_start = Mock(return_value="已请求启动 TapTap。")
        def start_then_cancel(dialog, observed):
            buttons = self._buttons(dialog)
            start = buttons["启动游戏（TapTap）"]
            start.click()
            self.assertFalse(start.isEnabled())
            # Repeated click on disabled TapTap must not call request_start again.
            start.click()
            self.assertTrue(observed["locks"][0].locked)
            self.assertTrue(observed["timers"][0].active)
            self.assertEqual(request_start.call_count, 1)
            self.assertEqual(observed["timers"][0].starts, 1)
            dialog.reject()
        result, observed = self._run_choose(start_then_cancel, windows_found=[], connect_game=Mock(side_effect=AssertionError("must not poll/connect")), connect_child=child, request_start=request_start, instrument=True)
        self.assertIsNone(result)
        self.assertEqual(request_start.call_count, 1)
        self.assertFalse(observed["locks"][0].locked)
        self.assertFalse(observed["timers"][0].active)
        self.assertGreaterEqual(observed["locks"][0].unlocks, 1)
        self.assertGreaterEqual(observed["timers"][0].stops, 1)
        # Timeout releases lock and stops timer; finish cleanup is idempotent.
        request_start2 = Mock(return_value="已请求启动 TapTap。")
        def start_then_timeout(dialog, observed):
            buttons = self._buttons(dialog)
            buttons["启动游戏（TapTap）"].click()
            timer = observed["timers"][0]; lock = observed["locks"][0]; elapsed = observed["elapsed"][0]
            self.assertTrue(lock.locked); self.assertTrue(timer.active)
            elapsed.value = 120001
            timer.timeout.callback()
            observed["status_timeout"] = " ".join(self._labels(dialog))
            self.assertFalse(timer.active)
            self.assertFalse(lock.locked)
            # Simulate a second timeout callback after cleanup; no duplicate unlock/start.
            timer.timeout.callback()
            dialog.reject()
        result2, observed2 = self._run_choose(start_then_timeout, windows_found=[], connect_game=Mock(side_effect=AssertionError("must not connect")), connect_child=child, request_start=request_start2, instrument=True)
        self.assertIsNone(result2)
        self.assertEqual(request_start2.call_count, 1)
        self.assertIn("超时", observed2["status_timeout"])
        self.assertFalse(observed2["locks"][0].locked)
        self.assertGreaterEqual(observed2["locks"][0].unlocks, 1)

    def test_offscreen_taptap_start_failure_releases_lock_and_does_not_repeat(self):
        request_start = Mock(side_effect=OSError("TapTap launch unavailable"))
        def start_fail(dialog, observed):
            start = self._buttons(dialog)["启动游戏（TapTap）"]
            start.click()
            self.assertFalse(start.isEnabled())
            start.click()
            observed["status"] = " ".join(self._labels(dialog))
            dialog.reject()
        result, observed = self._run_choose(start_fail, windows_found=[], connect_game=Mock(), connect_child=Mock(), request_start=request_start, instrument=True)
        self.assertIsNone(result)
        self.assertEqual(request_start.call_count, 1)
        self.assertIn("TapTap launch unavailable", observed["status"])
        self.assertFalse(observed["locks"][0].locked)
