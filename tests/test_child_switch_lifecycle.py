import sys
import unittest
from types import SimpleNamespace
from unittest.mock import Mock, patch

from tests.optional_deps import missing

_MISSING = missing("ok.device.capture_methods.child_session")
# 按缺失依赖逐类跳过；测试入口按模块名加载，模块级 SkipTest 会被当成失败。
if not _MISSING:
    from ok.device.capture_methods.child_session import ChildSessionCaptureMethod
    from src import child_session_runtime as rt
    from tests.test_child_session_runtime import FakeClient, FakeWindow


@unittest.skipIf(_MISSING, _MISSING or "")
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

    def test_restarted_agent_with_same_game_pid_keeps_reservations_but_not_entered(self):
        for changed in ({"agent_pid": 13}, {"session": 3}, {"session": 3, "agent_pid": 13}):
            with self.subTest(changed=changed):
                self.client = FakeClient()
                self.dm.set_capture("ChildSession")
                self.dm.do_start()
                new = self._round_trip_with_new_agent(**changed)
                # 只有放行动作的 entered_pid 需要同一 session 和 agent；
                # 阻止重复点击的预留总是保留（例如提权重启 agent、游戏进程不变）。
                self.assertIsNone(new._ok_title_entered_pid)
                self.assertEqual(new._ok_title_clicked_pid, 4242)
                self.assertEqual(new._ok_title_wake_clicked_pid, 4242)
                task = SimpleNamespace(next_frame=Mock(return_value=None))
                with patch.object(rt, "_task_needs_title_entry", return_value=True), \
                        patch.object(rt, "_observe_title", return_value={"recognized": True}), \
                        patch.object(rt, "_wait_pending_title_click", return_value="home") as pending, \
                        patch.object(rt, "_wait_title_prompt_ready",
                                     side_effect=AssertionError("fresh title click flow")) as fresh:
                    self.assertTrue(rt.ensure_title_entered(new, task))
                pending.assert_called_once()
                fresh.assert_not_called()
                self.assertNotIn("click", self.client.names())
                self.assertEqual(new._ok_title_entered_pid, 4242)

    def test_same_session_and_agent_restores_title_state_after_new_client(self):
        new = self._round_trip_with_new_agent()
        self.assertEqual(new._ok_title_entered_pid, 4242)
        self.assertEqual(new._ok_title_clicked_pid, 4242)
        self.assertEqual(new._ok_title_wake_clicked_pid, 4242)

    def test_unknown_agent_identity_keeps_reservations_but_not_entered(self):
        for fail_on in ("new", "old"):
            with self.subTest(fail_on=fail_on):
                self.client = FakeClient()
                self.dm.set_capture("ChildSession")
                self.dm.do_start()
                old = self.dm.interaction
                old._ok_title_entered_pid = 4242
                old._ok_title_clicked_pid = 4242
                old._ok_title_clicked_hwnd = 101
                old._ok_title_prompt_seen_pid = 4242
                if fail_on == "old":
                    self.client.fail_cmd = "ok_probe"
                self.dm.set_capture("WGC")
                self.dm.do_start()
                self.client = FakeClient()
                if fail_on == "new":
                    self.client.fail_cmd = "ok_probe"
                self.dm.set_capture("ChildSession")
                self.dm.do_start()
                new = self.dm.interaction
                self.assertIsNot(new, old)
                self.assertIsNone(new._ok_title_entered_pid)
                self.assertEqual(new._ok_title_clicked_pid, 4242)
                self.assertEqual(new._ok_title_clicked_hwnd, 101)
                self.assertEqual(new._ok_title_prompt_seen_pid, 4242)

    def _retry_on_loading_frame(self, *, game_pid, wait=True):
        adapter = self.dm.interaction
        adapter._ok_title_wake_clicked_pid = 88
        adapter._ok_title_wake_clicked_hwnd = 101
        # 唤醒点击后任务被中断；切换截图方式往返仍保留唤醒预留。
        for mode in ("WGC", "ChildSession"):
            self.dm.set_capture(mode)
            self.dm.do_start()
        adapter = self.dm.interaction
        self.assertEqual(adapter._ok_title_wake_clicked_pid, 88)
        self.client.state["game_pid"] = game_pid
        task = SimpleNamespace(next_frame=Mock(return_value=None))
        loading = {"state": "not_title", "recognized": False}
        with patch.object(rt, "_task_needs_title_entry", return_value=True), \
                patch.object(rt, "_observe_title", return_value=loading), \
                patch.object(rt, "_wait_after_title_click", return_value="home") as confirm:
            result = rt.ensure_title_entered(adapter, task, wait=wait)
        self.assertNotIn("click", self.client.names())
        return adapter, result, confirm

    def test_retry_after_interrupted_wake_waits_for_two_frame_confirmation_on_loading_frame(self):
        adapter, result, confirm = self._retry_on_loading_frame(game_pid=88)
        self.assertTrue(result)
        confirm.assert_called_once()
        self.assertEqual(confirm.call_args.kwargs["expected_pid"], 88)
        self.assertEqual(confirm.call_args.kwargs["expected_hwnd"], 101)
        self.assertEqual(adapter._ok_title_entered_pid, 88)

    def _wake_retry(self, task, wait_effect):
        adapter = self.dm.interaction
        adapter._ok_title_wake_clicked_pid = 88
        loading = {"state": "not_title", "recognized": False}
        with patch.object(rt, "_task_needs_title_entry", return_value=True), \
                patch.object(rt, "_observe_title", return_value=loading), \
                patch.object(rt, "_wait_after_title_click", side_effect=wait_effect) as confirm:
            try:
                return adapter, rt.ensure_title_entered(adapter, task), confirm, None
            except RuntimeError as exc:
                return adapter, None, confirm, exc

    def test_wake_retry_timeout_reports_that_no_new_input_was_sent(self):
        for code, message in (("timeout", rt.TITLE_RPC_ACK_NOT_ACCEPTANCE_MESSAGE),
                              ("title_persisted", rt.TITLE_STILL_ON_TITLE_MESSAGE),
                              ("returned_to_title", rt.TITLE_RETURNED_TO_TITLE_MESSAGE)):
            with self.subTest(code=code):
                def wait(adapter, task, **kwargs):
                    adapter._ok_title_last_trace = {"code": code}
                    raise RuntimeError(message)
                task = SimpleNamespace(next_frame=Mock(return_value=None))
                adapter, _, _, exc = self._wake_retry(task, wait)
                self.assertIsNotNone(exc)
                self.assertIn("唤醒点击", str(exc))
                self.assertIn("未发送新输入", str(exc))
                self.assertNotIn("RPC", str(exc))
                self.assertIsNone(adapter._ok_title_entered_pid)
                self.assertNotIn("click", self.client.names())

    def test_wake_retry_keeps_safety_stop_message(self):
        def wait(adapter, task, **kwargs):
            adapter._ok_title_last_trace = {"code": "safety_stop"}
            raise RuntimeError("F10 紧急停止")
        task = SimpleNamespace(next_frame=Mock(return_value=None))
        _, _, _, exc = self._wake_retry(task, wait)
        self.assertEqual(str(exc), "F10 紧急停止")

    def test_wake_retry_respects_pause_before_waiting(self):
        task = SimpleNamespace(next_frame=Mock(return_value=None),
                               executor=SimpleNamespace(blocked_by_pause=lambda: True))
        adapter, result, confirm, exc = self._wake_retry(task, AssertionError("must not wait"))
        self.assertIsNone(exc)
        self.assertFalse(result)
        confirm.assert_not_called()
        self.assertIsNone(adapter._ok_title_entered_pid)

    def test_retry_after_wake_on_other_game_process_keeps_old_behaviour(self):
        adapter, result, confirm = self._retry_on_loading_frame(game_pid=99)
        self.assertFalse(result)
        confirm.assert_not_called()
        self.assertIsNone(adapter._ok_title_entered_pid)

    def test_retry_after_wake_with_unknown_game_process_stops(self):
        adapter = self.dm.interaction
        adapter._ok_title_wake_clicked_pid = 88
        self.client.state["game_pid"] = 0
        task = SimpleNamespace(next_frame=Mock(return_value=None))
        with patch.object(rt, "_task_needs_title_entry", return_value=True), \
                patch.object(rt, "_observe_title", return_value={"recognized": False}), \
                patch.object(rt, "_wait_after_title_click", side_effect=AssertionError("must not wait")):
            with self.assertRaises(RuntimeError):
                rt.ensure_title_entered(adapter, task)
        self.assertNotIn("click", self.client.names())

    def _busy(self):
        import ok
        ok.og.executor = SimpleNamespace(current_task=object(), current_job=None, _exclusive_owner=None)
        self.addCleanup(delattr, ok.og, "executor")
        alert = self.enterContext(patch("ok.core.notifications.alert_error"))
        refresh = self.enterContext(patch.object(rt, "_switch_refresh_ui", create=True))
        return alert, refresh

    @unittest.skipIf(missing("PySide6", "ok.ui.qt.shell.connection"), "需要 OK 界面模块")
    def test_busy_capture_pick_in_upstream_slot_shows_message_and_reverts_without_switching(self):
        from ok.ui.qt.shell.connection import ConnectionPopover
        alert, refresh = self._busy()
        adapter = self.dm.interaction
        seq = self.dm._ok_switch_seq
        popover = SimpleNamespace(_capture_names=["WGC", "ChildSession"], _refresh_device_state=Mock(),
                                  changed=SimpleNamespace(emit=Mock()))
        # 上游槽函数没有 try/except：这里不能抛出，且要走到刷新以恢复卡片选中项。
        ConnectionPopover._on_capture_picked(popover, 0)
        popover._refresh_device_state.assert_called_once_with()
        self.assertEqual(self.dm.config["capture"], "ChildSession")
        self.assertEqual(self.dm._ok_switch_seq, seq)
        self.assertIs(self.dm.interaction, adapter)
        alert.assert_called_once()
        self.assertIn("任务运行中", alert.call_args.args[0])
        refresh.assert_called_once_with()

    @unittest.skipIf(missing("PySide6", "ok.ui.qt.shell.connection"), "需要 OK 界面模块")
    def test_busy_interaction_pick_in_upstream_slot_shows_message_and_refreshes(self):
        from ok.ui.qt.shell.connection import ConnectionPopover
        alert, refresh = self._busy()
        dm = SimpleNamespace(config={"capture": "WGC", "interaction": "PostMessage"}, handler=Mock(),
                             set_interaction=Mock(), set_capture=Mock())
        original = dm.set_interaction
        rt._install_switch_guards(dm)
        import ok
        ok.og.device_manager = dm
        popover = SimpleNamespace(_interaction_names=["Pynput"], changed=SimpleNamespace(emit=Mock()))
        ConnectionPopover._on_interaction_picked(popover, 0)
        original.assert_not_called()
        self.assertEqual(dm._ok_switch_seq, 0)
        alert.assert_called_once()
        refresh.assert_called_once_with()

    def test_refresh_ui_reloads_connection_popover_selection(self):
        with patch("ok.core.events.communicate") as communicate:
            getattr(rt, "_switch_refresh_ui", lambda: None)()
        communicate.adb_devices.emit.assert_called_once_with(True)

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
