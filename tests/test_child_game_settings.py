"""离线验证子会话分辨率恢复和自动进入的短时失焦处理。"""
import importlib.util
from pathlib import Path
from tempfile import TemporaryDirectory
from types import SimpleNamespace
from unittest import TestCase, skipUnless
from unittest.mock import Mock, patch

from src import child_game_settings as settings, child_title


def config(size=(1280, 720)):
    return (b'\xef\xbb\xbf[Other]\r\nResolutionSizeX=99\r\n[/Script/Engine.GameUserSettings]\r\n'
            + b''.join(f'{key}={size[i%2]}\r\n'.encode() for i, key in enumerate(settings.KEYS))
            + b'FullscreenMode=2\r\n[Other2]\r\nValue=10\r\n')


@skipUnless(importlib.util.find_spec('ok'), '需要 ok-script 的备份读写接口')
class SettingsTests(TestCase):
    def setUp(self):
        tmp = TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name).resolve(strict=True)
        from src.config import GAME_EXE
        self.ini = self.root / 'Saved/Config/WindowsClient/GameUserSettings.ini'
        self.exe = self.root / 'Binaries/Win64' / GAME_EXE
        self.ini.parent.mkdir(parents=True)
        self.exe.parent.mkdir(parents=True)
        self.exe.touch()
        self.ini.write_bytes(config())
        self.probe = dict(session=4, game_path=str(self.exe))
        self.enterContext(patch.dict(settings.os.environ))
        settings.os.environ.pop('OK_SP_CHILD_GAME_PATH', None)
        self.enterContext(patch.object(settings.guard, 'idle', return_value=True))
        self.running = self.enterContext(patch.object(settings, 'game_running', return_value=False))
        self.options = dict(backup_resolution=True, game_fullscreen=True, desktop_size='720p')

    def begin(self):
        settings.save_before(self.root, self.exe, self.options, 4)
        settings.mark(self.root, self.probe)

    def test_device_path_survives_environment_change(self):
        self.ini.write_bytes(config((1920, 1080)))
        settings.save_before(self.root, str(self.exe), self.options, 4)
        settings.os.environ['OK_SP_CHILD_GAME_PATH'] = str(self.root / 'other.exe')
        settings.mark(self.root, self.probe)
        self.ini.write_bytes(config())
        settings.restore(self.root)
        self.assertEqual(self.ini.read_bytes(), config((1920, 1080)))

    def test_changed_executable_preserves_configuration_and_backup(self):
        self.ini.write_bytes(config((1920, 1080)))
        self.begin()
        self.exe.rename(self.exe.with_suffix('.old'))
        self.exe.touch()
        self.ini.write_bytes(config())
        with self.assertRaises(ValueError):
            settings.restore(self.root)
        self.assertEqual(self.ini.read_bytes(), config())
        self.assertTrue((self.root / 'game-size.json').exists())

    def test_legacy_backup_requires_matching_environment(self):
        from ok.child_session import protocol

        self.ini.write_bytes(config((1920, 1080)))
        self.begin()
        pending = self.root / 'game-size.json'
        record = protocol.read_json(pending)
        del record['game'], record['identity']
        settings.guard.save(pending, record)
        self.ini.write_bytes(config())
        with self.assertRaises(ValueError):
            settings.restore(self.root)
        self.assertTrue(pending.exists())
        settings.os.environ['OK_SP_CHILD_GAME_PATH'] = str(self.exe)
        settings.restore(self.root)
        self.assertEqual(self.ini.read_bytes(), config((1920, 1080)))

    def test_hardlinked_ini_is_rejected(self):
        (self.root / 'second.ini').hardlink_to(self.ini)
        with self.assertRaisesRegex(ValueError, '链接数'):
            self.begin()
        self.assertFalse((self.root / 'game-size.json').exists())

    def test_redirected_directory_is_rejected_before_resolution(self):
        import stat
        original = Path.lstat

        def redirected(path):
            if path == self.ini.parent:
                return SimpleNamespace(st_file_attributes=stat.FILE_ATTRIBUTE_REPARSE_POINT)
            return original(path)

        with patch.object(Path, 'lstat', redirected):
            with self.assertRaisesRegex(ValueError, '重解析点'):
                self.begin()

    def test_missing_ini_has_a_distinct_error(self):
        self.ini.unlink()
        with self.assertRaisesRegex(ValueError, '不存在'):
            self.begin()

    def test_resolved_name_needs_same_file_identity(self):
        other = self.root / 'different.ini'
        other.write_bytes(config())
        with patch.object(Path, 'resolve', return_value=other):
            with self.assertRaisesRegex(ValueError, '身份'):
                self.begin()

    def test_backup_retry_requires_identical_unarmed_record(self):
        self.ini.write_bytes(config((1920, 1080)))
        settings.save_before(self.root, self.exe, self.options, 4)
        pending = self.root/'game-size.json'
        original = pending.read_bytes()
        settings.save_before(self.root, self.exe, self.options, 4)
        with self.assertRaises(ValueError):
            settings.save_before(self.root, self.exe, self.options, 5)
        self.ini.write_bytes(config())
        with self.assertRaises(ValueError):
            settings.save_before(self.root, self.exe, self.options, 4)
        self.assertEqual(pending.read_bytes(), original)
        pending.unlink()
        with self.assertRaises(ValueError):
            settings.mark(self.root, self.probe)

    def test_same_session_restart_keeps_confirmed_backup_and_restores_first_size(self):
        original = config((1920, 1080))
        self.ini.write_bytes(original)
        self.begin()
        pending = self.root/'game-size.json'
        confirmed = pending.read_bytes()
        for size in ((1920, 1080), (1280, 720)):
            self.ini.write_bytes(config(size))
            settings.save_before(self.root, self.exe, self.options, 4)
            self.assertEqual(pending.read_bytes(), confirmed)
            self.assertTrue(settings.mark(self.root, self.probe))
        settings.restore(self.root)
        self.assertEqual(self.ini.read_bytes(), original)
        self.assertFalse(pending.exists())

    def test_restart_refuses_changed_session_target_or_configuration(self):
        self.ini.write_bytes(config((1920, 1080)))
        self.begin()
        pending = self.root/'game-size.json'
        confirmed = pending.read_bytes()
        for session, desktop, size in [(5, '720p', (1280, 720)), (4, '1080p', (1920, 1080)),
                                       (4, '720p', (1600, 900))]:
            with self.subTest(session=session, desktop=desktop, size=size):
                self.ini.write_bytes(config(size))
                with self.assertRaises(ValueError):
                    settings.save_before(self.root, self.exe, dict(self.options, desktop_size=desktop), session)
                self.assertEqual(pending.read_bytes(), confirmed)

    def test_restart_rejects_replaced_files_even_with_same_contents(self):
        self.begin()
        for path in (self.ini, self.exe):
            with self.subTest(path=path.name):
                old = path.with_suffix('.old')
                path.rename(old)
                path.write_bytes(old.read_bytes())
                with self.assertRaises(ValueError):
                    settings.save_before(self.root, self.exe, self.options, 4)
                old.replace(path)

    def test_ini_replaced_after_restart_preflight_blocks_resize(self):
        self.ini.write_bytes(config((1920, 1080)))
        self.begin()
        self.ini.write_bytes(config())
        settings.save_before(self.root, self.exe, self.options, 4)
        pending = self.root/'game-size.json'
        confirmed = pending.read_bytes()
        self.ini.rename(self.ini.with_suffix('.old'))
        self.ini.write_bytes(config())
        with self.assertRaisesRegex(ValueError, '身份'):
            settings.mark(self.root, self.probe)
        self.assertEqual(pending.read_bytes(), confirmed)
        with self.assertRaisesRegex(ValueError, '身份'):
            settings.restore(self.root)
        self.assertEqual(self.ini.read_bytes(), config())
        self.assertEqual(pending.read_bytes(), confirmed)

    def test_retry_after_restore_replace_only_finishes_cleanup(self):
        original = config((1920, 1080))
        self.ini.write_bytes(original)
        self.begin()
        self.ini.write_bytes(config())
        save = settings.guard.save

        def fail_result(path, data):
            if path.name == 'game-size-result.json':
                raise OSError('result write failed')
            save(path, data)

        with patch.object(settings.guard, 'save', fail_result), self.assertRaises(OSError):
            settings.restore(self.root)
        self.assertEqual(self.ini.read_bytes(), original)
        identity = settings._identity(self.ini)
        settings.restore(self.root)
        self.assertEqual(settings._identity(self.ini), identity)
        self.assertFalse((self.root/'game-size.json').exists())

    def test_retry_before_restore_replace_still_accepts_original_file(self):
        original = config((1920, 1080))
        self.ini.write_bytes(original)
        self.begin()
        self.ini.write_bytes(config())
        replace = settings.os.replace

        def interrupt(src, dst):
            if Path(dst) == self.ini:
                raise OSError('interrupted')
            return replace(src, dst)

        with patch.object(settings.os, 'replace', interrupt), self.assertRaises(OSError):
            settings.restore(self.root)
        self.assertEqual(self.ini.read_bytes(), config())
        settings.restore(self.root)
        self.assertEqual(self.ini.read_bytes(), original)
        self.assertFalse((self.root/'game-size.json').exists())

    def test_restore_retry_rejects_subsequent_edit_or_replacement(self):
        original = config((1920, 1080))
        self.ini.write_bytes(original)
        self.begin()
        self.ini.write_bytes(config())
        pending = self.root/'game-size.json'
        unlink = Path.unlink

        def interrupt(path, *args, **kwargs):
            if path == pending:
                raise OSError('cleanup failed')
            return unlink(path, *args, **kwargs)

        with patch.object(Path, 'unlink', interrupt), self.assertRaises(OSError):
            settings.restore(self.root)
        self.assertEqual(self.ini.read_bytes(), original)
        self.ini.write_bytes(config((1600, 900)))
        with self.assertRaises(ValueError):
            settings.restore(self.root)
        self.assertEqual(self.ini.read_bytes(), config((1600, 900)))
        self.ini.rename(self.ini.with_suffix('.other'))
        self.ini.write_bytes(original)
        with self.assertRaises(ValueError):
            settings.restore(self.root)
        self.assertTrue(pending.exists())

    def test_restart_requires_confirmation_and_no_prior_conflict(self):
        from ok.child_session import protocol
        self.begin()
        pending = self.root/'game-size.json'
        confirmed = protocol.read_json(pending)
        for field in ('ready', 'changed', 'identity'):
            record = confirmed.copy()
            if field == 'changed':
                record[field] = True
            else:
                del record[field]
            settings.guard.save(pending, record)
            with self.subTest(field=field), self.assertRaises(ValueError):
                settings.save_before(self.root, self.exe, self.options, 4)
            self.assertEqual(protocol.read_json(pending), record)

    def test_disabled_does_not_back_up(self):
        self.options['backup_resolution'] = False
        settings.save_before(self.root, self.exe, self.options, 4)
        self.assertFalse((self.root/'game-size.json').exists())

    def test_preserve_other_settings(self):
        self.ini.write_bytes(config((1920, 1080)))
        self.begin()
        self.ini.write_bytes(config().replace(b'Value=10', b'Value=25'))
        settings.restore(self.root)
        self.assertEqual(self.ini.read_bytes(), config((1920, 1080)).replace(b'Value=10', b'Value=25'))
        self.assertFalse((self.root/'game-size.json').exists())

    def test_manual_edit_before_stop(self):
        self.begin()
        self.ini.write_bytes(config((1600, 900)))
        settings.restore(self.root)
        self.assertEqual(self.ini.read_bytes(), config((1600, 900)))

    def test_manual_window_size_survives_logout_after_same_session_restart(self):
        self.ini.write_bytes(config((1920, 1080)))
        self.begin()
        self.ini.write_bytes(config())
        self.begin()
        # 游戏只改当前和上次确认的分辨率，期望尺寸仍为 1920×1080。
        edited = config((1920, 1080)).replace(b'SizeX=1920', b'SizeX=1600').replace(
            b'SizeY=1080', b'SizeY=900')
        self.ini.write_bytes(edited)
        settings.restore(self.root)
        self.assertEqual(self.ini.read_bytes(), edited)
        self.assertFalse((self.root / 'game-size.json').exists())

    def test_edit_after_disconnect(self):
        self.begin()
        self.ini.write_bytes(config((2560, 1440)))
        settings.restore(self.root)
        self.assertEqual(self.ini.read_bytes(), config((2560, 1440)))

    def test_game_restarted(self):
        self.begin()
        self.running.return_value = True
        settings.restore(self.root)
        self.assertEqual(self.ini.read_bytes(), config())

    def test_crash_restores_previous_size(self):
        self.ini.write_bytes(config((1600, 900)))
        self.begin()
        self.ini.write_bytes(config())
        settings.restore(self.root)
        self.assertEqual(self.ini.read_bytes(), config((1600, 900)))

    def test_unconfirmed_launch(self):
        settings.save_before(self.root, self.exe, self.options, 4)
        with self.assertRaises(ValueError):
            settings.mark(self.root, dict(self.probe, session=5))
        settings.restore(self.root)
        self.assertEqual(self.ini.read_bytes(), config())

    def test_invalid_config(self):
        for data in (config()+config(), b'', config().replace(b'ResolutionSizeX', b'Missing')):
            with self.assertRaises(ValueError):
                settings.fields(data)


class FocusTests(TestCase):
    def setUp(self):
        self.entry = child_title.TitleEntry(Mock(), Mock(), SimpleNamespace(pressed=False))
        self.entry.loading_probe = True
        self.entry.driver = Mock()
        self.entry.record = lambda key: key == '_ok_title_started_pid'
        self.entry.card = SimpleNamespace(sent=False)
        self.entry.last = ('wake', (960, 660))

    def test_wait_and_discard_frame(self):
        self.entry.driver._call.side_effect = [{}, {'launcher_in_front': True}, {'foreground': True}]
        self.assertTrue(self.entry.loading_interrupted())
        self.entry.adapter.hwnd_window.bring_to_front.assert_called_once()
        self.assertIsNone(self.entry.last)
        self.entry.driver._require_front.assert_called_once()

    def test_interruption_during_wait(self):
        self.entry.driver._call.side_effect = [{}, {'down': [1]}]
        self.entry.driver._forbid_manual.side_effect = [None, RuntimeError('manual')]
        with self.assertRaisesRegex(RuntimeError, 'manual'):
            self.entry.loading_interrupted()
        self.entry.adapter.hwnd_window.bring_to_front.assert_not_called()

    def test_after_title_stays_strict(self):
        self.entry.record = lambda key: True
        self.entry.check = Mock()
        self.assertFalse(self.entry.loading_interrupted())
        self.entry.check.assert_called_once()
        self.entry.driver._call.assert_not_called()
