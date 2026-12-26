"""历练星芒与活动长按：宿主机 LiveInput 和子会话 ChildInputBase 的公共输入契约。"""
import importlib.util
import threading
import time
import unittest
from types import SimpleNamespace
from unittest.mock import patch

import win32con

import src.estate_live as live
from src import child_session_runtime as rt


def _pointer_controller(events):
    def controller(key):
        class Device:
            def press(self, code):
                events.append(("press", code))
            def release(self, code):
                events.append(("release", code))
        return Device(), key
    return controller


class LiveActivityTests(unittest.TestCase):
    def setUp(self):
        self.events = []
        self.scan = object.__new__(live.LiveInput)
        self.scan.size = (1920, 1080)
        self.scan.target = 77
        self.scan.hwnd_window = SimpleNamespace(hwnd=77)
        self.scan.capture = SimpleNamespace(hwnd_window=self.scan.hwnd_window)
        self.scan.point = None
        self.scan.is_background = False
        self.scan._post = None
        self.scan.acting = False
        self.scan._wait_keys_clear = lambda guard=None: None
        self.scan._key_controller = _pointer_controller(self.events)
        self.scan.check = lambda: self.events.append(("check", None))

    def test_live_long_w_shift_uses_release_predicate_and_releases_both_keys(self):
        with patch.object(live.win32api, "GetAsyncKeyState", return_value=0):
            self.scan.activity_keys(("w", "shift"), 6.0, lambda: None, release_when=lambda: True)
        self.assertEqual([e for e in self.events if e[0] == "press"], [("press", "w"), ("press", "shift")])
        self.assertEqual([e for e in self.events if e[0] == "release"], [("release", "shift"), ("release", "w")])
        self.assertFalse(self.scan.acting)

    def test_live_activity_keys_rejects_long_shift_without_release_predicate_or_over_six_seconds(self):
        for seconds, release_when in ((1.0, None), (6.01, lambda: True)):
            with self.subTest(seconds=seconds, release_when=release_when):
                with self.assertRaisesRegex(RuntimeError, "不支持的操作"):
                    self.scan.activity_keys(("w", "shift"), seconds, lambda: None, release_when=release_when)
        self.assertEqual(self.events, [])

    def test_live_tap_during_hold_only_allows_short_f_or_digit_click_and_checks_manual_keys(self):
        with patch.object(live.win32api, "GetAsyncKeyState", return_value=0):
            self.scan.activity_tap_during_hold("f", lambda: None)
        self.assertIn(("press", "f"), self.events)
        self.assertIn(("release", "f"), self.events)
        self.assertIn(("check", None), self.events)
        self.events.clear()
        for key, down_time in (("w", .06), ("f", .07), ("1", True), ("2", 0.0)):
            with self.subTest(key=key, down_time=down_time):
                with self.assertRaisesRegex(RuntimeError, "不支持的并发活动点按"):
                    self.scan.activity_tap_during_hold(key, lambda: None, down_time=down_time)
        self.assertEqual(self.events, [])

    def test_live_tap_refuses_manual_f_down_before_any_press(self):
        with patch.object(live.win32api, "GetAsyncKeyState", side_effect=lambda vk: 0x8000 if vk == 70 else 0):
            with self.assertRaisesRegex(RuntimeError, "手动按键"):
                self.scan.activity_tap_during_hold("f", lambda: None)
        self.assertEqual([e for e in self.events if e[0] in ("press", "release")], [])

    def test_live_sweep_refuses_background_post_mode_before_any_input(self):
        scan = object.__new__(live.LiveInput)
        scan.size = (1920, 1080)
        scan.is_background = True
        scan._post = object()
        scan.target = 77
        scan.hwnd_window = SimpleNamespace(hwnd=77)
        scan.capture = SimpleNamespace(hwnd_window=scan.hwnd_window)
        scan.point = None
        with self.assertRaisesRegex(RuntimeError, "后台输入模式不支持历练连续对中"):
            scan.training_aim_sweep("right", lambda: None, lambda: None, max_seconds=.2)

    def test_live_sweep_availability_is_false_for_background_or_post_input(self):
        self.assertTrue(self.scan.training_aim_sweep_available())
        self.scan._post = object()
        self.assertFalse(self.scan.training_aim_sweep_available())
        self.scan._post = None
        self.scan.is_background = True
        self.assertFalse(self.scan.training_aim_sweep_available())


@unittest.skipUnless(importlib.util.find_spec("ok"), "需要 ok-script")
class ChildTrainingInputTests(unittest.TestCase):
    def setUp(self):
        from tests.test_child_session_runtime import make_adapter
        self.adapter, self.client, self.window = make_adapter()
        self.addCleanup(self.adapter.on_destroy)
        self.addCleanup(rt.INTERRUPTIONS.clear)
        self.driver = self.adapter.foreground_input()

    def _inputs(self):
        return [cmd for cmd, _ in self.client.calls
                if cmd in ("key_down", "key_up", "mouse_down", "mouse_up", "click", "swipe")]

    def test_child_sweep_moves_relative_without_buttons_and_stops_from_parallel_observer(self):
        seen = []

        def observe():
            x = self.client.state["cursor_client"][0]
            seen.append(x)
            return ("centered", x) if x >= 50 else None

        result = self.driver.training_aim_sweep("right", lambda: None, observe,
                                                 max_seconds=1.0, speed=2000.0)
        self.assertIsNotNone(result)
        self.assertEqual(result[0], "centered")
        self.assertGreaterEqual(result[1], 50)
        self.assertTrue(seen)
        self.assertEqual(self.driver.point, None)
        absolute = [kw for cmd, kw in self.client.calls if cmd == "move"]
        self.assertEqual(absolute[0], {"x": 40, "y": 540})
        relative = [kw for cmd, kw in self.client.calls if cmd == "move_relative"]
        self.assertTrue(relative)
        self.assertTrue(all(0 < kw["dx"] <= 20 and kw["dy"] == 0 for kw in relative))
        self.assertEqual(self._inputs(), [])

    def test_child_reports_sweep_available_when_foreground_input_driver_is_ready(self):
        self.assertTrue(self.driver.training_aim_sweep_available())

    def test_child_sweep_left_moves_only_negative_steps_from_far_right_start(self):
        def observe():
            x = self.client.state["cursor_client"][0]
            return ("centered", x) if x <= 1870 else None

        result = self.driver.training_aim_sweep("left", lambda: None, observe,
                                                 max_seconds=1.0, speed=2000.0)
        self.assertIsNotNone(result)
        self.assertLessEqual(result[1], 1870)
        absolute = [kw for cmd, kw in self.client.calls if cmd == "move"]
        self.assertEqual(absolute[0], {"x": 1880, "y": 540})
        relative = [kw for cmd, kw in self.client.calls if cmd == "move_relative"]
        self.assertTrue(relative)
        self.assertTrue(all(-20 <= kw["dx"] < 0 and kw["dy"] == 0 for kw in relative))
        self.assertEqual(self._inputs(), [])

    def test_child_sweep_occluded_start_stops_before_relative_movement(self):
        self.client.state["point_clear"] = False
        before = list(self.client.state["cursor_client"])
        with self.assertRaises((RuntimeError, rt.InputNotSent)):
            self.driver.training_aim_sweep("right", lambda: None, lambda: None, max_seconds=.2)
        commands = [cmd for cmd, _ in self.client.calls]
        self.assertNotIn("move_relative", commands)
        self.assertEqual(self.client.state["cursor_client"], before)
        self.assertEqual(self._inputs(), [])

    def test_child_sweep_guard_error_in_worker_is_raised_and_stops_input(self):
        calls = [0]

        def guard():
            calls[0] += 1
            if calls[0] >= 3:
                raise RuntimeError("窗口打断")

        with self.assertRaisesRegex(RuntimeError, "窗口打断"):
            self.driver.training_aim_sweep("right", guard, lambda: None, max_seconds=.3, speed=500.0)
        self.assertLess(sum(abs(kw["dx"]) for cmd, kw in self.client.calls if cmd == "move_relative"), 100)
        self.assertEqual(self._inputs(), [])

    def test_child_sweep_parameter_errors_send_nothing(self):
        for kwargs in (dict(speed=0), dict(speed=4001), dict(max_seconds=16.0), dict(max_seconds=True)):
            with self.subTest(kwargs=kwargs):
                with self.assertRaisesRegex(RuntimeError, "速度无效|参数或画面尺寸不明"):
                    self.driver.training_aim_sweep("right", lambda: None, lambda: None, **kwargs)
        self.assertEqual(self._inputs(), [])
        self.assertNotIn("move", [cmd for cmd, _ in self.client.calls])
        self.assertNotIn("move_relative", [cmd for cmd, _ in self.client.calls])

    def test_child_tap_during_hold_presses_f_once_and_releases_it(self):
        self.driver.activity_tap_during_hold("f", lambda: None)
        downs = [(cmd, kw["key"]) for cmd, kw in self.client.calls if cmd == "key_down"]
        ups = [(cmd, kw["key"]) for cmd, kw in self.client.calls if cmd == "key_up"]
        self.assertEqual(downs, [("key_down", "f")])
        self.assertEqual(ups, [("key_up", "f")])

    def test_child_tap_during_hold_rejects_other_keys_and_unsupported_timings(self):
        for key, down_time in (("w", .06), ("f", .07), ("1", True), ("2", 0.0)):
            with self.subTest(key=key, down_time=down_time):
                with self.assertRaisesRegex(RuntimeError, "不支持的并发活动点按"):
                    self.driver.activity_tap_during_hold(key, lambda: None, down_time=down_time)
        self.assertEqual(self._inputs(), [])

    def test_child_long_w_shift_uses_release_predicate_and_releases_both_keys(self):
        self.driver.activity_keys(("w", "shift"), 6.0, lambda: None, release_when=lambda: True)
        downs = [kw["key"] for cmd, kw in self.client.calls if cmd == "key_down"]
        ups = [kw["key"] for cmd, kw in self.client.calls if cmd == "key_up"]
        self.assertEqual(downs, ["w", "shift"])
        self.assertEqual(ups, ["shift", "w"])
        self.assertEqual(self.client.state["down"], [])
        self.assertEqual(self.client.owned, set())

    def test_child_long_w_shift_rejects_missing_predicate_or_over_six_seconds(self):
        for seconds, release_when in ((1.0, None), (6.01, lambda: True)):
            with self.subTest(seconds=seconds, release_when=release_when):
                with self.assertRaisesRegex(RuntimeError, "不支持的操作"):
                    self.driver.activity_keys(("w", "shift"), seconds, lambda: None, release_when=release_when)
        self.assertEqual(self._inputs(), [])


if __name__ == "__main__":
    unittest.main()
