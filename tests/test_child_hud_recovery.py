import unittest
from unittest.mock import patch

from tests import test_vine_title_acceptance as fixture


# 复用的夹具缺少 OK 运行库时逐类跳过（夹具模块本身不再整体跳过）。
@unittest.skipIf(fixture._MISSING, fixture._MISSING or '')
class HudRecoveryTests(unittest.TestCase):
    def run_case(self, change, recover=True):
        case = fixture.T57AutoEntryTests()
        self.addCleanup(case.doCleanups)
        case.setUp()
        adapter, client, _, _ = case._t63_wired_chain()
        title, stale, fresh = object(), object(), object()
        observed = []
        host_stop = change.pop('host_stop', False)

        def hud(frame, features):
            observed.append(frame)
            if frame is stale:
                client.state.update(change)
                if recover:
                    client.on_window_info = lambda c: setattr(c, 'on_window_info', restore)
            return frame in (stale, fresh)

        def restore(c):
            c.state['foreground'] = True
            c.on_window_info = None

        with (patch.object(fixture.rt, '_auto_entry_world_hud', side_effect=hud),
              patch.object(fixture.rt, '_f10_pressed', side_effect=lambda: host_stop and stale in observed)):
            result = case.run_worker([title, None, stale, fresh],
                                     lambda f: fixture.static_title_boxes() if f is title else [],
                                     timeout=6, hud_timeout=2)
        self.assertEqual(len(case.click_calls()), 1)
        self.assertEqual(client.clear_calls, 0)
        self.assertIn(stale, observed)
        return result, adapter._ok_auto_entry_last_trace, fresh in observed

    def test_loss_after_probe_requires_fresh_confirmation(self):
        ok, trace, fresh = self.run_case(dict(foreground=False))
        self.assertTrue(ok, trace)
        self.assertTrue(fresh)
        self.assertEqual(trace['hud_foreground_wait_stage'], 'after_hud_probe')

    def test_persistent_loss_expires_without_accepting_stale_frame(self):
        ok, trace, fresh = self.run_case(dict(foreground=False), recover=False)
        self.assertFalse(ok)
        self.assertFalse(fresh)
        self.assertEqual(trace['code'], 'hud_unconfirmed_readonly')

    def test_identity_change_and_emergency_stop_override_confirmation(self):
        for change, code in [(dict(game_pid=99123, foreground=False), 'identity_changed'),
                             (dict(hwnd=99124, foreground=False), 'identity_changed'),
                             (dict(session=99125), 'identity_changed'),
                             (dict(host_stop=True), 'stopped'),
                             (dict(safety_stop=True), 'stopped'),
                             (dict(down=[fixture.rt.F10_VK]), 'stopped')]:
            with self.subTest(change=change):
                ok, trace, fresh = self.run_case(change)
                self.assertFalse(ok)
                self.assertFalse(fresh)
                self.assertEqual(trace['code'], code)
