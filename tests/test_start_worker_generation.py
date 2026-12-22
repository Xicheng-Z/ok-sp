import unittest
from types import SimpleNamespace
from unittest.mock import Mock, patch

from src import child_session_runtime as rt
from tests.optional_deps import missing

WIN_API = missing('ok.child_session.win_api')


@unittest.skipIf(WIN_API, WIN_API)
class StartWorkerGenerationTests(unittest.TestCase):
    def setUp(self):
        self.status = {"session": 31, "agent": {"exists": True}}
        dm = Mock()
        self.client = dm.child_session_client.return_value
        self.client.call.return_value = {"exists": True}
        self.tab = SimpleNamespace(_status=self.status, _agent_ready=True, device_manager=dm,
                                   view=SimpleNamespace(is_connected=True), _launch_generation=4,
                                   _ok_user_connect=True, _ok_consent_generation=4)
        og = self.enterContext(patch("ok.og"))
        og.app.start_controller.starting = False
        self.enterContext(patch("ok.child_session.win_api.child_session_id", return_value=31))
        self.entry = self.enterContext(patch.object(rt, "_run_auto_entry_for_session"))
        self.launch = self.enterContext(patch.object(rt, "start_game_via_launcher"))

    def dispatch(self):
        with patch.object(rt.threading, "Thread") as thread:
            self.assertTrue(rt.maybe_auto_start_child_game(self.tab, self.status))
            self.tab._ok_autostart_thread = rt.threading.current_thread()
            return thread.call_args.kwargs["target"]

    def test_reconnected_before_thread_runs(self):
        run = self.dispatch()
        self.tab._launch_generation = self.tab._ok_consent_generation = 5
        run()
        self.client.call.assert_not_called()
        self.entry.assert_not_called()
        self.launch.assert_not_called()
        self.assertFalse(self.tab._ok_autostart_running)

    def test_stop_during_probe(self):
        def probe(method):
            self.tab._ok_user_connect = False
            return {"exists": False}
        self.client.call.side_effect = probe
        self.dispatch()()
        self.launch.assert_not_called()
        self.entry.assert_not_called()

    def test_task_grant_survives_consumption_not_stop(self):
        self.tab._ok_user_connect = False
        self.tab._ok_explicit_task_start = True
        self.dispatch()()
        self.assertFalse(self.tab._ok_explicit_task_start)
        token = self.entry.call_args.kwargs["authorization"]
        controller = rt._AutoLaunchController(self.tab, 31, self.client, token)
        self.assertFalse(controller._cancelled())
        self.tab._ok_stop_epoch = 1
        self.assertTrue(controller._cancelled())
        self.assertTrue(rt._auto_entry_cancelled(self.tab, 31, token))


if __name__ == "__main__":
    unittest.main()
