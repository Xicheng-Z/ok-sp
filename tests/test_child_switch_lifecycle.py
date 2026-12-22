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
