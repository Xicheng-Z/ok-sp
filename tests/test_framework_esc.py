import sys
import unittest
from types import SimpleNamespace
from unittest.mock import Mock, patch

from src.daily_flow.actions import LeaseBusy, acquire_window_lease


@unittest.skipUnless(sys.platform == 'win32', '需要 Windows OK 运行环境')
class FrameworkEscTest(unittest.TestCase):
    def setUp(self):
        from ok import og
        from src.tasks.BaseSPTask import BaseSPTask
        from src.windows import SPInteraction
        from src import estate_live as live

        self.executor = SimpleNamespace(scene=None, paused=False, check_enabled=Mock(),
                                        reset_scene=Mock(), is_executor_thread=lambda: True)
        self.task = self.executor.current_task = BaseSPTask(executor=self.executor, app=None)
        self.enterContext(patch.object(og, 'executor', self.executor))
        self.window = SimpleNamespace(hwnd=123, top_hwnd=123, visible_monitors=[],
                                      get_top_window_cords=lambda x, y: (x, y))
        self.window.top_offset_x = self.window.top_offset_y = 0
        self.capture = Mock(spec=live.WindowsGraphicsCaptureMethod, hwnd_window=self.window, capture_hwnd=123)
        self.host = self.executor.interaction = SPInteraction(self.capture, self.window)
        self.post = self.enterContext(patch('win32gui.PostMessage'))
        self.key_state = self.enterContext(patch('win32api.GetAsyncKeyState', return_value=0))
        identity = live.Window(123, 1, 1., 'game.exe', 'game', live.GAME_CLASS, (1920, 1080))
        self.enterContext(patch.object(live, '_selected', identity))
        self.enterContext(patch.object(live.Window, 'identify', return_value=identity))
        self.enterContext(patch.object(live, 'integrity', return_value=1))
        self.enterContext(patch.object(live, 'LOCK')).exists.return_value = False

    def test_stop_and_stale_capture_block_messages(self):
        self.key_state.return_value = 0x8000
        with self.assertRaisesRegex(RuntimeError, 'F10'):
            self.task.send_key('esc')
        self.key_state.return_value = 0
        self.capture.capture_hwnd = 456
        with self.assertRaisesRegex(RuntimeError, 'WGC'):
            self.task.click(50, 60)
        self.post.assert_not_called()

    def test_framework_key_click_and_scroll(self):
        import win32con as wm
        self.assertTrue(self.task.send_key('esc', interval=2))
        self.assertFalse(self.task.send_key('esc', interval=2))
        with (patch('win32gui.ClientToScreen', return_value=(50, 60)),
              patch('win32gui.ScreenToClient', return_value=(50, 60)),
              patch('win32gui.IsWindow', return_value=True)):
            self.task.click(50, 60)
            self.host.scroll(50, 60, 1)
        messages = (wm.WM_ACTIVATE, wm.WM_KEYDOWN, wm.WM_KEYUP, wm.WM_MOUSEMOVE,
                    wm.WM_LBUTTONDOWN, wm.WM_LBUTTONUP, wm.WM_MOUSEWHEEL)
        self.assertEqual([c.args[:2] for c in self.post.call_args_list], [(123, m) for m in messages])

    def test_release_stays_on_original_window(self):
        import win32con

        def pause(hwnd, message, *args):
            if message == win32con.WM_KEYDOWN:
                self.executor.paused = True
                self.window.top_hwnd = 456

        self.post.side_effect = pause
        self.task.send_key('esc')
        self.assertEqual(self.post.call_args.args[:2], (123, win32con.WM_KEYUP))

    def test_reject_before_dispatch(self):
        with self.assertRaises(RuntimeError):
            self.host.send_key_down('esc')
        with acquire_window_lease(), self.assertRaises(LeaseBusy):
            self.host.send_key('esc')
        with self.assertRaises(ValueError):
            self.host.click(1920, 100)
        self.executor.paused = True
        with self.assertRaises(RuntimeError):
            self.host.send_key('esc')
        self.executor.paused = False
        self.executor.is_executor_thread = lambda: False
        with self.assertRaises(RuntimeError):
            self.host.send_key('esc')
        self.post.assert_not_called()

    def test_switch_before_press(self):
        def switch(*args):
            self.executor.interaction = None

        self.post.side_effect = switch
        with self.assertRaisesRegex(RuntimeError, '会话已切换'):
            self.task.send_key('esc')
        self.post.assert_called_once()

    def test_foreground_uses_same_window_messages(self):
        import win32con as wm
        with (patch('win32gui.GetForegroundWindow', return_value=123),
              patch('win32gui.GetCursorPos', return_value=(50, 60)),
              patch('win32gui.WindowFromPoint', return_value=123),
              patch('win32gui.ClientToScreen', return_value=(50, 60)),
              patch('win32gui.ScreenToClient', return_value=(50, 60)),
              patch('win32gui.IsWindow', return_value=True), acquire_window_lease()):
            self.capture.get_abs_cords.return_value = (50, 60)
            native = self.host.foreground_input()
            native.point = (50, 60)
            native.click(name='menu')
            native.scroll(50, 60, -1)
            native.send_key('esc')
            native.press('left')
            native.release('left')
        messages = (wm.WM_ACTIVATE, wm.WM_MOUSEMOVE, wm.WM_LBUTTONDOWN, wm.WM_LBUTTONUP,
                    wm.WM_MOUSEWHEEL, wm.WM_KEYDOWN, wm.WM_KEYUP,
                    wm.WM_ACTIVATE, wm.WM_LBUTTONDOWN, wm.WM_LBUTTONUP)
        self.assertEqual([c.args[:2] for c in self.post.call_args_list], [(123, m) for m in messages])

    def test_background_combat_uses_window_messages_and_releases_after_stop(self):
        import win32con as wm
        from concurrent.futures import ThreadPoolExecutor
        from src.daily_flow.modules.combat import _controller

        with (acquire_window_lease() as lease, patch('win32gui.GetForegroundWindow', return_value=999),
              patch('win32gui.GetCursorPos') as cursor, patch('pynput.mouse.Controller') as mouse,
              patch('win32gui.ClientToScreen', return_value=(960, 540)),
              patch('win32gui.ScreenToClient', return_value=(960, 540)),
              patch('win32gui.IsWindow', return_value=True), ThreadPoolExecutor(1) as timer):
            native = self.host.background_input(lease)
            for button in ('left', 'e'):
                self.key_state.return_value = 0
                device, code = _controller(native, native.check)(button)
                device.press(code)
                self.key_state.return_value = 0x8000
                with self.assertRaisesRegex(RuntimeError, 'F10'):
                    native.check()
                timer.submit(device.release, code).result()
            cursor.assert_not_called()
            mouse.assert_not_called()
            self.assertEqual(self.window.visible_monitors, [self.host])
        messages = (wm.WM_ACTIVATE, wm.WM_LBUTTONDOWN, wm.WM_LBUTTONUP,
                    wm.WM_ACTIVATE, wm.WM_KEYDOWN, wm.WM_KEYUP)
        self.assertEqual([c.args[:2] for c in self.post.call_args_list], [(123, m) for m in messages])

    def test_background_qte_releases_f(self):
        import win32con as wm
        with acquire_window_lease() as lease, patch('win32gui.GetForegroundWindow', return_value=999):
            native = self.host.background_input(lease)
            native.activity_keys(('f',), 2.2, native.check, lambda: True)
        self.assertEqual([c.args[1] for c in self.post.call_args_list],
                         [wm.WM_ACTIVATE, wm.WM_KEYDOWN, wm.WM_KEYUP])

    def test_background_window_and_manual_input_guards(self):
        with acquire_window_lease() as lease:
            native = self.host.background_input(lease)
            self.key_state.side_effect = lambda key: 0 if key == 0x79 else 0x8000
            with patch('win32gui.GetForegroundWindow', return_value=999):
                self.assertFalse(native._wait_keys_clear(retries=0))
            with patch('win32gui.GetForegroundWindow', return_value=123):
                with self.assertRaisesRegex(RuntimeError, '按键或鼠标持续按下'):
                    native._wait_keys_clear(retries=0)
            self.capture.capture_hwnd = 456
            with self.assertRaisesRegex(RuntimeError, 'WGC'):
                native.press('e')
            self.capture.capture_hwnd = 123
            with patch('src.estate_live.Window.identify', return_value=None):
                with self.assertRaisesRegex(RuntimeError, '发生变化'):
                    native.press('left')
        with self.assertRaises(RuntimeError):
            native.press('e')
        self.post.assert_not_called()

    def test_child_uses_agent_only(self):
        from src.child_session_runtime import ChildSessionAdapter
        child = self.executor.interaction = object.__new__(ChildSessionAdapter)
        driver = Mock()
        driver.hwnd_window.visible_monitors = [driver]
        driver.send_reward_esc.side_effect = lambda guard: guard()
        child.foreground_input = Mock(return_value=driver)
        self.assertTrue(self.task.send_key('esc', interval=2))
        self.assertFalse(self.task.send_key('esc', interval=2))
        driver.send_reward_esc.assert_called_once()
        driver.on_destroy.assert_called_once()
        self.assertEqual(driver.hwnd_window.visible_monitors, [])
        self.post.assert_not_called()
