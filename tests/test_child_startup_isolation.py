import unittest
from unittest.mock import patch

from src import child_startup_isolation as isolation
from src import child_startup_preview as startup


class IsolationTests(unittest.TestCase):
    def test_sample_routes_and_late_events(self):
        delays = {'Run': 0, 'folder': 0, 'MSIX': 0, 'task': 3}
        pending = set(delays)
        self.assertEqual(isolation.scheduled(delays, 7, 7, {7}, 0, pending, {'Run'}), ['folder', 'MSIX'])
        self.assertEqual(isolation.scheduled(delays, 7, 7, {7}, 2.99, pending), [])
        self.assertEqual(isolation.scheduled(delays, 7, 7, {7}, 3, pending), ['task'])
        self.assertEqual(isolation.scheduled(delays, 7, 7, {7}, 4, pending), [])
        for origin, current in [(8, 8), (8, 7), (7, 9), (None, None), (7, None)]:
            pending = set(delays)
            self.assertEqual(isolation.scheduled(delays, origin, current, {7}, 5, pending), [])
            self.assertFalse(pending)
        self.assertIn('其他会话 0/4', isolation.sample_summary(7, [8], {7}))

    def test_manifest_identity(self):
        sample = '{"package":"Test.Package","id":"TranslucentTB","exe":"TranslucentTB.exe"}'
        self.assertEqual(list(isolation.parse_packages(sample)), [
            ('Test.Package / TranslucentTB', 'TranslucentTB.exe')])
        with self.assertRaises(ValueError):
            list(isolation.parse_packages('{"package":"Test","id":"","exe":""}'))

    def test_inventory_is_separate_from_post_launch_cleanup(self):
        try:
            from ok.child_session import win_api
            import win32ts
        except ImportError:
            self.skipTest('requires ok-script on Windows')
        with (patch.object(win_api, 'current_session_id', return_value=1),
              patch.object(win32ts, 'WTSGetActiveConsoleSessionId', return_value=1),
              patch.object(startup, '_run_names', return_value=[]),
              patch.object(startup, '_folder_names', return_value=[]),
              patch.object(startup, '_task_names', return_value=[]),
              patch.object(isolation, 'packages', return_value=[('Test / sample', 'sample.exe')]) as scan):
            self.assertEqual(startup.preview(), ([], []))
            scan.assert_not_called()
            self.assertEqual(startup.preview(include_packages=True), ([('MSIX', 'Test / sample', 'sample.exe')], []))
            scan.side_effect = OSError()
            self.assertIn('MSIX', startup.preview(include_packages=True)[1][0])

class ManagedDispatchTests(unittest.TestCase):
    def test_recheck_each_launch_and_cancel_delayed(self):
        entries = dict(run=0, folder=0, task=3, msix=0)
        pending = set(entries)
        calls = []
        with patch.object(isolation, 'login_history', side_effect=[(7, [], {7}), (9, [], {7, 9})]):
            isolation.dispatch_managed(entries, 7, 0, pending, calls.append)
        self.assertEqual(calls, ['run'])
        self.assertFalse(pending)

    def test_no_retry_after_history_failure(self):
        pending = {'task'}
        with patch.object(isolation, 'login_history', side_effect=OSError()), self.assertRaises(OSError):
            isolation.dispatch_managed({'task': 3}, 7, 0, pending, self.fail)
        self.assertFalse(pending)

    def test_replay_all_four_sources_only_current_console_once(self):
        entries = dict(run=0, folder=0, task=3, msix=0)
        for origin in (7, 8, 5, None):
            pending = set(entries)
            calls = []
            with patch.object(isolation, 'login_history', return_value=(7, [8], {5, 7})):
                for elapsed in (0, 2, 3, 4):
                    isolation.dispatch_managed(entries, origin, elapsed, pending, calls.append)
                    if elapsed < 3:
                        self.assertNotIn('task', calls)
            self.assertCountEqual(calls, list(entries) if origin == 7 else [])
            self.assertFalse(pending)
