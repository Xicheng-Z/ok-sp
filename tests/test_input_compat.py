"""只核对发给谁、发了几次和怎样松开。游戏有没有响应要另行实测。"""
from contextlib import nullcontext
import importlib.util
import unittest
from types import SimpleNamespace
from unittest.mock import Mock, call, patch

from src import child_session_runtime as child
from src.daily_flow.window_retry import INTERRUPTIONS, blocked
from tests.child_agent_fakes import FakeAgentClient

try:
    from src import estate_live as live
    from ok.device.interaction_methods import post_message
except ImportError:
    live = None


@unittest.skipUnless(importlib.util.find_spec('ok'), '需要 OK 的子会话协议')
class ChildInputTests(unittest.TestCase):
    def setUp(self):
        self.enterContext(patch('ok.og', SimpleNamespace()))
        self.enterContext(patch.object(child, '_f10_pressed', return_value=False))
        self.enterContext(patch.object(child, 'LOCK')).exists.return_value = False
        self.client = FakeAgentClient()
        window = SimpleNamespace(hwnd=0, visible_monitors=[])
        capture = SimpleNamespace(hwnd_window=window, client=self.client)
        self.driver = child.ChildSessionAdapter(capture).foreground_input()
        self.addCleanup(self.driver.on_destroy)
        self.client.calls.clear()

    def test_unsupported_actions_refused_before_guard_or_command(self):
        guard = Mock()
        for keys, seconds, callback in ((('1',), .06, None), (('f',), 2.2, guard)):
            with self.subTest(keys=keys), self.assertRaisesRegex(RuntimeError, '不支持的操作'):
                self.driver.activity_keys(keys, seconds, guard, callback)
            guard.assert_not_called()
            self.assertEqual(self.client.calls, [])

    def test_short_w_and_esc_each_go_to_child_once(self):
        for key in ('w', 'esc'):
            self.driver.activity_keys((key,), .06, self.driver.check)
        self.assertEqual([(cmd, args['key']) for cmd, args in self.client.calls if cmd != 'ok_probe'],
                         [('key_down', 'w'), ('key_up', 'w'), ('key_down', 'esc'), ('key_up', 'esc')])
        self.assertFalse(self.client.owned)

    def test_w_and_a_together_go_to_child_and_both_come_up(self):
        self.driver.activity_keys(('w', 'a'), .18, self.driver.check, lambda: False)
        sent = [(cmd, args['key']) for cmd, args in self.client.calls if cmd != 'ok_probe']
        self.assertEqual(sorted(sent), [('key_down', 'a'), ('key_down', 'w'), ('key_up', 'a'), ('key_up', 'w')])
        self.assertFalse(self.client.owned)

    def test_turn_only_moves_and_recenters(self):
        self.driver.view_turn(-300, self.driver.check)
        self.assertEqual([(cmd, args) for cmd, args in self.client.calls if cmd != 'ok_probe'],
                         [('move_relative', dict(dx=-300, dy=0)), ('move', dict(x=960, y=540))])


@unittest.skipIf(live is None, '需要 Windows 和 OK 输入库')
class DesktopInputTests(unittest.TestCase):
    def setUp(self):
        self.addCleanup(INTERRUPTIONS.clear)
        self.driver = driver = object.__new__(live.LiveInput)
        driver.target, driver.size = 101, (1920, 1080)
        driver.hwnd_window = SimpleNamespace(hwnd=101, top_hwnd=101, top_offset_x=0, top_offset_y=0,
                                             visible_monitors=[])
        driver.capture = SimpleNamespace(capture_hwnd=101, get_abs_cords=lambda x, y: (x, y))
        driver.identity = self.enterContext(patch.object(live.Window, 'identify')).return_value
        self.enterContext(patch('ok.og', SimpleNamespace()))
        self.enterContext(patch.object(live, '_reclaim_enabled', return_value=False))
        self.foreground = self.enterContext(patch.object(live.win32gui, 'GetForegroundWindow', return_value=101))
        self.state = self.enterContext(patch.object(live.win32api, 'GetAsyncKeyState', return_value=0))
        self.front = Mock()
        self.controller = self.enterContext(patch.object(live.PynputInteraction, '_key_controller'))
        self.controller.return_value = self.front, 'w'
        driver._post = self.back = Mock()

    def test_only_selected_sender_even_after_lost_reply(self):
        for background in (False, True):
            for lost in (False, True):
                with self.subTest(background=background, lost=lost):
                    self.driver.is_background = background
                    self.front.reset_mock()
                    self.back.reset_mock()
                    error = OSError('回执丢失') if lost else None
                    self.front.press.side_effect = self.back.send_key_down.side_effect = error
                    with self.assertRaises(OSError) if lost else nullcontext():
                        self.driver.activity_keys(('w',), .1, self.driver.check, lambda: True)
                    self.assertEqual(self.front.method_calls, [] if background else [call.press('w'), call.release('w')])
                    if background:
                        self.back.send_key_down.assert_called_once_with('w', activate=False)
                        self.back.send_key_up.assert_called_once_with('w')
                    else:
                        self.assertEqual(self.back.method_calls, [])

    def test_one_sender_per_desktop_call_no_fallback_on_timeout(self):
        for method, args in (('move', (400, 300)), ('click', (400, 300)), ('scroll', (400, 300, -1)),
                             ('mouse_down', (400, 300)), ('mouse_up', ()), ('send_key', ('esc',))):
            for background in (False, True):
                with (self.subTest(method=method, background=background),
                      patch.object(live.PynputInteraction, method) as front):
                    self.driver.is_background = background
                    back = getattr(self.back, method)
                    selected, other = (back, front) if background else (front, back)
                    selected.side_effect = TimeoutError
                    with self.assertRaises(TimeoutError):
                        getattr(self.driver, method)(*args)
                    selected.assert_called_once()
                    other.assert_not_called()

    def test_focus_loss_releases_original_foreground_key(self):
        def interrupt():
            self.foreground.return_value = 202
            self.controller.return_value = Mock(), 'w'
            self.driver.check()

        with self.assertRaisesRegex(RuntimeError, '不在前台'):
            self.driver.activity_keys(('w',), .3, self.driver.check, interrupt)
        self.assertEqual(self.front.method_calls, [call.press('w'), call.release('w')])
        self.assertEqual(self.back.method_calls, [])

    def key_targets(self, reason):
        driver = self.driver
        driver.is_background = True
        driver._post = post_message.PostMessageInteraction(driver.capture, driver.hwnd_window)
        wm = post_message.win32con
        targets = []

        def send(hwnd, message, *args):
            if message in (wm.WM_KEYDOWN, wm.WM_KEYUP):
                targets.append((hwnd, message))

        def interrupt():
            if reason == '遮挡':
                raise blocked('目标被遮挡，停止点击。')
            if reason == '异常':
                raise RuntimeError('回调异常')
            if reason == 'F10':
                self.state.return_value = 0x8000
            elif reason == 'WGC':
                driver.capture.capture_hwnd = 202
                driver._post = self.back
            elif reason == '发生变化':
                driver.hwnd_window.top_hwnd = 202
            driver.check()

        with (patch.object(post_message.win32gui, 'PostMessage', send),
              patch.object(post_message.win32api, 'MapVirtualKey', return_value=17),
              patch.object(post_message.win32api, 'VkKeyScan', return_value=87),
              self.assertRaisesRegex(RuntimeError, reason)):
            driver.activity_keys(('w',), .3, driver.check, interrupt)
        self.assertFalse(driver.acting)
        self.assertEqual(self.back.method_calls, [])
        self.assertEqual([message for hwnd, message in targets], [wm.WM_KEYDOWN, wm.WM_KEYUP])
        return [hwnd for hwnd, message in targets]

    def test_interruptions_release_on_original_window(self):
        for reason in ('遮挡', '异常', 'WGC', 'F10'):
            with self.subTest(reason=reason):
                self.driver.capture.capture_hwnd = self.driver.target
                self.assertEqual(self.key_targets(reason), [101, 101])

    @unittest.expectedFailure
    def test_rebuilt_top_window_must_not_receive_key_up(self):
        # #411：同一个发送器里的窗口被原地替换。修复后去掉预期失败标记。
        self.assertEqual(self.key_targets('发生变化'), [101, 101])

    def test_view_turn_never_clicks_even_with_background_selected(self):
        import win32con
        for background in (False, True):
            self.driver.is_background = background
            with (patch.object(live.win32gui, 'ClientToScreen', side_effect=lambda hwnd, pt: pt),
                  patch.object(live.win32gui, 'WindowFromPoint', return_value=101),
                  patch.object(live.win32api, 'mouse_event') as event,
                  patch.object(live.win32api, 'SetCursorPos') as center,
                  patch.object(live.PynputInteraction, 'click') as click,
                  patch.object(live.PynputInteraction, 'mouse_down') as down):
                self.driver.view_turn(300, self.driver.check)
                event.assert_called_once_with(win32con.MOUSEEVENTF_MOVE, 300, 0, 0, 0)
                center.assert_called_once_with((960, 540))
                click.assert_not_called()
                down.assert_not_called()
                self.assertEqual(self.back.method_calls, [])
