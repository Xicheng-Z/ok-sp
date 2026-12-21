import os
import sys
import unittest
from itertools import chain, repeat
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest.mock import Mock, call, patch

import numpy as np

from src import child_session_agent as agent
from src import launcher
from src.daily_flow.window_retry import WindowTemporarilyBlocked


class LauncherTests(unittest.TestCase):
    def test_running_game_skips_launcher(self):
        with (
            patch.object(launcher, "game_running", return_value=True),
            patch.object(launcher, "_launcher_control") as control,
        ):
            launcher.start_game()
            control.assert_not_called()

    def test_cold_start_opens_once_and_waits_for_ready(self):
        missing = {"launcher_found": False}
        ready = {"launcher_found": True, "hwnd": 7, "startable": True}
        with (
            patch.object(launcher, "game_running", return_value=False),
            patch.object(launcher, "launcher_path", return_value=Path("Launcher.exe")),
            patch.object(launcher.subprocess, "Popen") as spawn,
            patch.object(launcher.time, "sleep"),
            patch.object(launcher, "restore", return_value=False),
            patch.object(launcher, "_launcher_control") as control,
        ):
            control.side_effect = [
                missing,
                missing,
                dict(ready, startable=False),
                ready,
                {"invoked": True},
            ]
            launcher.start_game()
            spawn.assert_called_once()
            self.assertEqual(control.call_args_list, [call()] * 4 + [call(invoke=True)])

    def test_unsigned_launcher_rejected_from_every_source(self):
        with TemporaryDirectory() as folder:
            path = Path(folder) / "Launcher.exe"
            path.touch()
            cache = Path(folder) / "cached.txt"
            for source in ("override", "registry", "cache"):
                if source == "cache":
                    cache.write_text(str(path), encoding="utf8")
                with (
                    self.subTest(source=source),
                    patch.dict(
                        os.environ,
                        OK_SP_LAUNCHER_PATH=str(path) if source == "override" else "",
                    ),
                    patch.object(launcher, "CACHE", cache),
                    patch.object(
                        launcher,
                        "_registered_paths",
                        return_value=[path] if source == "registry" else [],
                    ),
                    patch.object(launcher, "_official", return_value=False) as verify,
                    self.assertRaises(RuntimeError),
                ):
                    launcher.launcher_path()
                verify.assert_called_once_with(path)

    def test_stop_or_overlay_after_move_prevents_mouse_down(self):
        point = (420, 320)
        for reason in ("F10", "covered"):
            gui, user32 = Mock(), Mock()
            gui.GetForegroundWindow.return_value = 7
            gui.GetCursorPos.return_value = point
            gui.WindowFromPoint.side_effect = [7, 8 if reason == "covered" else 7]
            with (
                self.subTest(reason=reason),
                patch.dict(sys.modules, win32api=Mock(), win32gui=gui, win32con=Mock()),
                patch.object(agent, "ctypes", Mock(windll=Mock(user32=user32))),
                patch.object(agent, "_root_window", side_effect=int),
                patch.object(
                    agent, "_pressed_vks", side_effect=[set(), {agent.F10_VK}]
                ),
                patch.object(agent.time, "sleep"),
                self.assertRaisesRegex(RuntimeError, reason),
            ):
                agent._click_launcher_button(7, point)
            user32.mouse_event.assert_not_called()

    def test_running_game_skips_login_outside_title_screen(self):
        task, interaction = Mock(), Mock()
        driver = interaction.foreground_input.return_value
        driver.size = (2560, 1440)
        driver.hwnd_window.visible_monitors = [driver]
        task.executor._last_frame_time = 1
        task.next_frame.return_value = np.zeros((1440, 2560, 3), np.uint8)
        with (
            patch(
                "src.child_session_runtime._title_entry_snapshot", return_value=False
            ) as title,
            patch("src.child_session_runtime._task_start_page") as home,
        ):
            launcher.enter_game(interaction, task, already_running=True)
        self.assertEqual(title.call_args.args[0].shape[:2], (1080, 1920))
        home.assert_not_called()
        driver.click_client.assert_not_called()
        task.sleep.assert_not_called()

    def test_existing_game_preserves_later_launch_in_same_session(self):
        import threading
        from src import child_session_runtime as rt
        status = {"session": 31, "agent": {"exists": True}}
        tab = Mock(_status=status, _disposed=False, _starting=False, _agent_ready=True,
                   settings={}, _ok_user_connect=True, _launch_generation=1,
                   _ok_consent_generation=1, _ok_explicit_task_start=False,
                   _ok_autostart_session=31, _ok_autostart_thread=threading.current_thread())
        client = tab.device_manager.child_session_client.return_value
        client.call.return_value = {"exists": True}
        with patch.object(rt, "_run_auto_entry_for_session", return_value=True), \
             patch.object(rt, "start_game_via_launcher") as launch:
            rt._run_auto_launch_game(tab, 31, client, {}, "game.exe")
            launch.assert_not_called()
        with patch("ok.og") as og, patch.object(rt.threading, "Thread") as thread:
            og.app.start_controller.starting = False
            self.assertFalse(rt.maybe_auto_start_child_game(tab, status))
            status["agent"]["exists"] = False
            self.assertTrue(rt.maybe_auto_start_child_game(tab, status))
            self.assertFalse(rt.maybe_auto_start_child_game(tab, status))
            thread.return_value.start.assert_called_once_with()

    def test_login_does_not_accept_two_overlays(self):
        from src.daily_flow.modules.reward_ui import HOME, OVERLAY
        task, interaction = Mock(), Mock()
        driver = interaction.foreground_input.return_value
        driver.hwnd_window.visible_monitors = [driver]
        driver.size = (1280, 720)
        task.executor._last_frame_time = 0
        def capture():
            task.executor._last_frame_time += 1
            return np.zeros((720, 1280, 3), np.uint8)
        task.next_frame.side_effect = capture
        with patch("src.child_session_runtime._task_start_page",
                   side_effect=[OVERLAY, OVERLAY, HOME, HOME]) as page:
            launcher.enter_game(interaction, task, already_running=False)
        self.assertEqual(page.call_count, 4)
        driver.click_client.assert_not_called()

    def test_login_recovers_focus_retries_title_and_confirms_home(self):
        task, interaction = Mock(), Mock()
        driver = interaction.foreground_input.return_value
        driver.hwnd_window.visible_monitors = [driver]
        driver.size = (1280, 720)
        task.executor._last_frame_time = 0

        def capture():
            task.executor._last_frame_time += 1
            return np.zeros((720, 1280, 3), np.uint8)

        task.next_frame.side_effect = capture
        driver.click_client.side_effect = lambda action, point, guard: guard()
        driver.check.side_effect = chain(
            [WindowTemporarilyBlocked("focus")], repeat(None)
        )

        def elapsed():
            return sum(c.args[0] for c in task.sleep.call_args_list)

        with (
            patch.object(launcher.time, "monotonic", side_effect=elapsed),
            patch(
                "src.child_session_runtime._title_entry_snapshot", return_value=True
            ) as title,
            patch(
                "src.child_session_runtime._task_start_page",
                side_effect=lambda *_: "reward_home" if elapsed() >= 35 else None,
            ) as home,
        ):
            launcher.enter_game(interaction, task, already_running=False)
        for check in (title, home):
            for args, _ in check.call_args_list:
                self.assertEqual(args[0].shape[:2], (1080, 1920))
        self.assertEqual(driver.click_client.call_count, 2)
        self.assertEqual(driver.hwnd_window.visible_monitors, [])
