import sys
import unittest
from types import SimpleNamespace
from unittest.mock import Mock, patch

from tests.optional_deps import missing

_MISSING = missing("ok.device.capture_methods.child_session")
if _MISSING:
    raise unittest.SkipTest(_MISSING)

from ok.device.capture_methods.child_session import ChildSessionCaptureMethod
from src import child_session_runtime as rt
from tests.test_child_session_runtime import FakeClient, FakeWindow


class ChildSwitchLifecycleTests(unittest.TestCase):
    def setUp(self):
        self.client = FakeClient()
        self.dm = SimpleNamespace(config={"capture": "ChildSession"}, handler=Mock(),
                                  uses_child_session=lambda: True, do_start=self.start,
                                  set_capture=lambda mode: self.dm.config.update(capture=mode))
        self.enterContext(patch("ok.og", SimpleNamespace(device_manager=self.dm)))
        rt._install_switch_guards(self.dm)
        self.start()

    def start(self):
        if getattr(self, "reuse", False):
            return
        if self.dm.config["capture"] == "ChildSession":
            capture = ChildSessionCaptureMethod.__new__(ChildSessionCaptureMethod)
            capture.hwnd_window = FakeWindow()
            self.dm.capture_method = capture
            self.dm.interaction = rt.ChildSessionAdapter(capture, client=self.client)
        else:
            self.dm.capture_method = self.dm.interaction = object()

    def test_host_round_trip_keeps_pending_reservations(self):
        adapter = self.dm.interaction
        adapter._ok_title_clicked_pid = 123
        adapter._ok_title_clicked_hwnd = 456
        adapter._ok_title_wake_clicked_pid = 123
        for mode in ("WGC", "ChildSession"):
            self.dm.set_capture(mode)
            self.dm.do_start()
        current = self.dm.interaction
        self.assertIsNot(current, adapter)
        self.assertEqual(current._ok_title_clicked_pid, 123)
        self.assertEqual(current._ok_title_clicked_hwnd, 456)
        self.assertEqual(current._ok_title_wake_clicked_pid, 123)
        self.assertIsNone(current._ok_title_entered_pid)

    def _round_trip_with_new_agent(self, **state):
        old = self.dm.interaction
        old._ok_title_entered_pid = 4242
        old._ok_title_clicked_pid = 4242
        old._ok_title_wake_clicked_pid = 4242
        self.client.state["game_pid"] = 4242
        self.dm.set_capture("WGC")
        self.dm.do_start()
        # 宿主模式期间子会话或 agent 重启：新 client、新游戏，游戏 PID 数字恰好相同。
        self.client = FakeClient()
        self.client.state.update(game_pid=4242, **state)
        self.dm.set_capture("ChildSession")
        self.dm.do_start()
        new = self.dm.interaction
        self.assertIsNot(new, old)
        self.assertIsNot(new.client, old.client)
        return new

    def test_restarted_agent_with_same_game_pid_does_not_inherit_title_state(self):
        for changed in ({"agent_pid": 13}, {"session": 3}, {"session": 3, "agent_pid": 13}):
            with self.subTest(changed=changed):
                self.client = FakeClient()
                self.dm.set_capture("ChildSession")
                self.dm.do_start()
                new = self._round_trip_with_new_agent(**changed)
                self.assertIsNone(new._ok_title_entered_pid)
                self.assertIsNone(new._ok_title_clicked_pid)
                self.assertIsNone(new._ok_title_wake_clicked_pid)
                # 未继承旧状态时，标题准备必须重新读取画面，而不是直接跳过。
                task = SimpleNamespace(next_frame=Mock(side_effect=AssertionError("title prep ran")))
                with patch.object(rt, "_task_needs_title_entry", return_value=True):
                    with self.assertRaisesRegex(AssertionError, "title prep ran"):
                        rt.ensure_title_entered(new, task)
                task.next_frame.assert_called_once_with()

    def test_same_session_and_agent_restores_title_state_after_new_client(self):
        new = self._round_trip_with_new_agent()
        self.assertEqual(new._ok_title_entered_pid, 4242)
        self.assertEqual(new._ok_title_clicked_pid, 4242)
        self.assertEqual(new._ok_title_wake_clicked_pid, 4242)

    def test_unknown_agent_identity_does_not_restore_title_state(self):
        old = self.dm.interaction
        old._ok_title_entered_pid = 4242
        self.dm.set_capture("WGC")
        self.dm.do_start()
        self.client = FakeClient()
        self.client.fail_cmd = "ok_probe"
        self.dm.set_capture("ChildSession")
        self.dm.do_start()
        self.assertIsNone(self.dm.interaction._ok_title_entered_pid)

    def test_queued_switch_blocks_input_but_allows_release(self):
        driver = self.dm.interaction.foreground_input()
        self.dm.set_capture("WGC")
        self.assertFalse(self.dm.interaction.should_capture())
        with self.assertRaises(RuntimeError):
            driver._call("click", x=11, y=22)
        self.assertNotIn("click", self.client.names())
        driver._call("key_up", key="w")
        self.assertEqual(self.client.names()[-1], "key_up")

    def test_same_adapter_after_coalescing_rejects_old_driver(self):
        driver = self.dm.interaction.foreground_input()
        self.dm.set_capture("WGC")
        self.dm.set_capture("ChildSession")
        self.reuse = True
        self.dm.do_start()
        self.assertTrue(self.dm.interaction.should_capture())
        with self.assertRaises(RuntimeError):
            driver.check()
