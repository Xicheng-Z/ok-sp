"""OK_SP_CHILD_GAME_PATH 配错时不得中止本机模式启动，只在选用 ChildSession 时报错。"""
import os
import tempfile
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import Mock, patch

from src import child_session_runtime as rt
from src.config import GAME_EXE


def manager():
    original = Mock(return_value=None)
    dm = SimpleNamespace(child_session_config={'resolution': (1920, 1080)}, get_exe_path=original,
                         config={'capture': 'WGC'})
    dm.get_preferred_capture = lambda: dm.config['capture']
    dm.set_capture = Mock(side_effect=lambda capture: dm.config.update(capture=capture))
    return dm, original


class ChildGamePathTest(unittest.TestCase):
    def setUp(self):
        self.enterContext(patch.object(rt, 'install'))
        self.enterContext(patch.object(rt, '_ok_switch_busy', return_value=None))
        self.alert = self.enterContext(patch.object(rt, '_switch_user_message', create=True))

    def test_invalid_path_does_not_abort_native_startup(self):
        for bad in ('C:/missing/' + GAME_EXE, __file__):
            with self.subTest(path=bad), patch.dict(os.environ, {'OK_SP_CHILD_GAME_PATH': bad}):
                dm, original = manager()
                rt.prepare_device_manager(dm)
                self.assertIs(dm.get_exe_path, original)
                self.assertIn('OK_SP_CHILD_GAME_PATH', dm._ok_child_game_path_error)
                dm.set_capture('WGC')
                self.alert.assert_not_called()

    def test_invalid_path_errors_when_child_session_is_selected(self):
        with patch.dict(os.environ, {'OK_SP_CHILD_GAME_PATH': 'C:/missing/' + GAME_EXE}):
            dm, _ = manager()
            rt.prepare_device_manager(dm)
        with self.assertRaisesRegex(RuntimeError, 'OK_SP_CHILD_GAME_PATH'):
            rt.activate_initial_capture(dm, 'ChildSession')
        dm.set_capture('ChildSession')
        self.alert.assert_called_once()
        self.assertIn('OK_SP_CHILD_GAME_PATH', self.alert.call_args.args[0])

    def _restored(self, capture, own_path=None):
        """默认图形入口：已保存的激活方式由 OK 的 do_start 恢复，不经过 set_capture。"""
        with patch.dict(os.environ, {'OK_SP_CHILD_GAME_PATH': 'C:/missing/' + GAME_EXE}):
            dm, original = manager()
            original.return_value = own_path
            dm.config['capture'] = capture
            dm.handler = Mock()
            dm.do_start = Mock()
            dm.uses_child_session = lambda: dm.config['capture'] == 'ChildSession'
            dm.get_preferred_device = lambda: {'device': 'windows'}
            dm.capture_method = object()
            rt.prepare_device_manager(dm)
        return dm

    def test_saved_child_session_alerts_once_when_first_activated(self):
        log = self.enterContext(patch.object(rt, '_runtime_log', create=True))
        dm = self._restored('ChildSession')
        dm.do_start()
        dm.do_start()
        self.alert.assert_called_once()
        self.assertIn('OK_SP_CHILD_GAME_PATH', self.alert.call_args.args[0])
        log.assert_not_called()

    def test_saved_native_capture_is_untouched(self):
        dm = self._restored('WGC')
        dm.do_start()
        self.alert.assert_not_called()

    def test_ok_own_game_path_wins_and_logs_that_setting_was_ignored(self):
        log = self.enterContext(patch.object(rt, '_runtime_log', create=True))
        dm = self._restored('ChildSession', own_path='D:/Game/' + GAME_EXE)
        dm.do_start()
        self.assertEqual(dm.get_exe_path({'device': 'windows'}), 'D:/Game/' + GAME_EXE)
        log.assert_called_once()
        self.assertIn('已忽略', log.call_args.args[0])

    def test_valid_path_is_used_as_fallback(self):
        with tempfile.TemporaryDirectory() as folder:
            game = Path(folder, GAME_EXE)
            game.write_bytes(b'')
            with patch.dict(os.environ, {'OK_SP_CHILD_GAME_PATH': str(game)}):
                dm, original = manager()
                rt.prepare_device_manager(dm)
            self.assertIsNone(getattr(dm, '_ok_child_game_path_error', None))
            self.assertEqual(dm.get_exe_path({'device': 'windows'}), str(game))
            original.assert_called_once()
            self.assertTrue(rt.activate_initial_capture(dm, 'ChildSession'))
            self.alert.assert_not_called()


if __name__ == '__main__':
    unittest.main()
