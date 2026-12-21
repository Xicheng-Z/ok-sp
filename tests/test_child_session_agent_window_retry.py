import sys
import unittest
from types import SimpleNamespace
from unittest.mock import Mock, patch

from src import child_session_agent as wrapper


class FocusRetryTests(unittest.TestCase):
    def test_retry_veto_persists_even_after_input_clears(self):
        for reason in ("manual_input", "manual_state_unknown", "safety_stop_latched"):
            with self.subTest(reason=reason):
                agent = SimpleNamespace(_ok_stop_latch=False)
                gui = SimpleNamespace(SetForegroundWindow=Mock())
                native = wrapper._focus_policy_input(object, agent)
                with patch.dict(sys.modules, {"win32gui": gui}), patch.object(
                    wrapper, "_manual_pressed", return_value=False
                ) as pressed:
                    native._clear(7, None, None)
                    agent._ok_stop_latch = reason == "safety_stop_latched"
                    pressed.return_value = reason == "manual_input"
                    if reason == "manual_state_unknown":
                        pressed.side_effect = OSError("input unavailable")
                    native._clear(7, None, None)
                    agent._ok_stop_latch = False
                    pressed.side_effect = None
                    pressed.return_value = False
                    native._clear(7, None, None)
                gui.SetForegroundWindow.assert_called_once_with(7)
                self.assertEqual(native.blocked_reason, reason)
