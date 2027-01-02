"""在真实 OK 窗口跟踪对象上检查远程桌面策略，不接管系统前台。"""
import os
import unittest
from types import SimpleNamespace
from unittest.mock import Mock, patch

try:
    import pywintypes
    from ok.device.capture_methods.child_session import ChildSessionWindow
    from ok.device.capture_methods.hwnd_window import HwndWindow
    from src import estate_live, windows
except ImportError as error:
    raise unittest.SkipTest(f'需要 Windows 和 OK 运行库：{error}')


class RemoteDesktopFocusTests(unittest.TestCase):
    def test_remote_pause_and_resume_keep_host_policy_separate_from_child(self):
        from src.daily_flow.window_retry import INTERRUPTIONS, WindowRetry, blocked
        INTERRUPTIONS.clear()
        self.addCleanup(INTERRUPTIONS.clear)
        app = self.app()
        dm = app.device_manager
        host = dm.hwnd_window
        windows.respect_remote_desktop_focus(app)
        dm.hwnd_window = object.__new__(ChildSessionWindow)
        windows.respect_remote_desktop_focus(app)
        self.assertNotIn('_should_keep_on_top', vars(dm.hwnd_window))
        dm.hwnd_window = host
        now = 0.

        def sleep(seconds):
            nonlocal now
            self.assertFalse(host._should_keep_on_top())
            now += seconds

        task = SimpleNamespace(sleep=sleep, info_set=Mock())
        dm.executor.current_task = task
        retry = WindowRetry(task, clock=lambda: now)
        retry.pause(blocked('切窗', probe=lambda: '失焦' if now < 1 else None))
        self.assertEqual(now, 3.)
        self.assertFalse(host._should_keep_on_top())

    def app(self, *, remote=True, headless=False):
        executor = SimpleNamespace(paused=False, current_task=None, current_job=None)
        window = object.__new__(HwndWindow)
        window.frame_width = window.frame_height = 0
        dm = SimpleNamespace(in_child_session=remote, hwnd_window=window, executor=executor,
                             get_preferred_device=lambda: {'device': 'windows'})
        window.device_manager = dm
        return SimpleNamespace(device_manager=dm, should_init_task_manager_headless=lambda: headless)

    def test_idle_running_and_reconnected_desktop_leave_focus_to_player(self):
        app = self.app()
        dm = app.device_manager
        window = dm.hwnd_window
        self.assertTrue(window._should_keep_on_top())  # 3.0.26 空闲时也抢前台
        windows.respect_remote_desktop_focus(app)
        self.assertFalse(window._should_keep_on_top())
        dm.executor.current_task = SimpleNamespace(paused=False)
        self.assertFalse(window._should_keep_on_top())
        dm.executor.current_task = None
        dm.executor.current_job = object()
        dm.executor.paused = True
        self.assertFalse(window._should_keep_on_top())
        with patch.object(window, 'do_update_window_size'):
            window.update_window('SilverPalace', 'game.exe', 1280, 720)
        self.assertFalse(window._should_keep_on_top())
        self.assertTrue(dm.in_child_session)
        self.assertIs(window.bring_to_front.__func__, HwndWindow.bring_to_front)
        self.assertIs(window.is_foreground.__func__, HwndWindow.is_foreground)
        self.assertTrue(self.app().device_manager.hwnd_window._should_keep_on_top())

    def test_console_headless_and_agent_windows_are_untouched(self):
        for app in (self.app(remote=False), self.app(headless=True)):
            windows.respect_remote_desktop_focus(app)
            self.assertNotIn('_should_keep_on_top', vars(app.device_manager.hwnd_window))
        app = self.app()
        app.device_manager.hwnd_window = object.__new__(ChildSessionWindow)
        windows.respect_remote_desktop_focus(app)
        self.assertNotIn('_should_keep_on_top', vars(app.device_manager.hwnd_window))

    def test_optional_reclaim_respects_assistant_and_unknown_foreground(self):
        live = object.__new__(estate_live.LiveInput)
        live.hwnd_window = self.app().device_manager.hwnd_window
        live.target = 100
        live._check_binding = Mock()
        with patch.object(estate_live.win32api, 'GetAsyncKeyState', return_value=0), \
                patch.object(estate_live.win32gui, 'GetForegroundWindow', return_value=200) as foreground, \
                patch.object(estate_live.win32process, 'GetWindowThreadProcessId') as pid, \
                patch('src.game_start.focus_window') as focus:
            pid.return_value = (1, os.getpid())
            self.assertFalse(live._reclaim_foreground())
            self.assertFalse(live._reclaim_foreground(force_top=True))
            pid.side_effect = pywintypes.error(1400, 'GetWindowThreadProcessId', 'invalid')
            self.assertFalse(live._reclaim_foreground())
            foreground.return_value = 0
            self.assertFalse(live._reclaim_foreground())
            focus.assert_not_called()
            # 其他进程的临时弹窗仍可按用户主动打开的设置恢复。
            foreground.side_effect = [200, 100]
            pid.side_effect = None
            pid.return_value = (1, os.getpid() + 1)
            self.assertTrue(live._reclaim_foreground())
            focus.assert_called_once_with(100)

    def test_remote_initial_foreground_never_steals_from_assistant_for_live_assist(self):
        app = self.app()
        live = object.__new__(estate_live.LiveInput)
        live.hwnd_window = app.device_manager.hwnd_window
        live.target = 100
        live._check_binding = Mock()
        app.device_manager.executor.current_task = SimpleNamespace(live_assist=True)
        with patch.object(estate_live.win32gui, 'GetForegroundWindow', return_value=200) as foreground, \
                patch.object(estate_live.win32process, 'GetWindowThreadProcessId', return_value=(1, os.getpid())), \
                patch.object(estate_live.win32gui, 'SetForegroundWindow') as set_fg, \
                patch('src.game_start.focus_window') as focus:
            with self.assertRaisesRegex(RuntimeError, '不在前台'):
                live._wait_initial_foreground()
            foreground.return_value = 0
            with self.assertRaisesRegex(RuntimeError, '不在前台'):
                live._wait_initial_foreground()
            set_fg.assert_not_called()
            focus.assert_not_called()
        # 普通一次性任务从助手界面启动时仍允许切到游戏前台。
        app.device_manager.executor.current_task = SimpleNamespace(live_assist=False)
        state = {'fg': 200}

        def set_fg_ok(hwnd):
            state['fg'] = hwnd

        with patch.object(estate_live.win32gui, 'GetForegroundWindow', side_effect=lambda: state['fg']), \
                patch.object(estate_live.win32process, 'GetWindowThreadProcessId', return_value=(1, os.getpid())), \
                patch.object(estate_live.win32gui, 'SetForegroundWindow', side_effect=set_fg_ok) as set_fg:
            live._wait_initial_foreground()
            set_fg.assert_called_once_with(100)

    def test_remote_assist_blocks_focus_loss_between_lease_on_run_and_legacy_bind(self):
        from src.tasks import AssistTask

        class DummyAssist(AssistTask.Assist):
            def __init__(self, executor):
                self._executor = executor
                self.info = {}
                self.engaged = 0

            executor = property(lambda self: self._executor)
            picture = seen = lambda self, *_: True

            def info_set(self, key, value):
                self.info[key] = value

            def engage(self, native, lease):
                self.engaged += 1
                return '完'

        app = self.app()
        dm = app.device_manager
        dm.hwnd_window.hwnd = 100
        state = {'fg': 100}
        legacy_calls = []

        def legacy_foreground():
            legacy_calls.append(1)
            return SimpleNamespace(hwnd_window=SimpleNamespace(visible_monitors=[]))

        def switch_to_assistant_on_run():
            state['fg'] = 200

        executor = SimpleNamespace(
            method=SimpleNamespace(hwnd_window=dm.hwnd_window),
            interaction=SimpleNamespace(on_run=switch_to_assistant_on_run, foreground_input=legacy_foreground),
            pause=Mock(),
        )
        task = DummyAssist(executor)
        with patch.object(AssistTask, 'player_idle', return_value=5), \
                patch.object(AssistTask, 'f10_down', return_value=False), \
                patch('win32gui.GetForegroundWindow', side_effect=lambda: state['fg']), \
                patch('win32gui.SetForegroundWindow') as set_fg:
            self.assertEqual((task.run(), task.run()), (False, False))
            self.assertEqual((legacy_calls, task.engaged), ([], 0))
            # 即使一直停在前台，远程桌面下也不放行不支持 no_steal_focus 的旧驱动。
            state['fg'] = 100
            executor.interaction.on_run = lambda: None
            self.assertEqual((task.run(), task.run()), (False, True))
            self.assertEqual((legacy_calls, task.engaged), ([], 0))
            self.assertIn('先让开', task.info['状态'])
            set_fg.assert_not_called()
