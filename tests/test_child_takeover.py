import importlib.util
import os
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch


@unittest.skipUnless(os.name == 'nt' and importlib.util.find_spec('ok'), '需要 Windows 和 ok-script')
class LiveTakeover(unittest.TestCase):
    def setUp(self):
        from src import child_takeover as t
        self.t=t
        self.root=Path(self.enterContext(tempfile.TemporaryDirectory()))
        self.enterContext(patch.object(t,'ROOT',self.root))
        self.enterContext(patch.object(t.guard,'idle',return_value=True))

    def test_unsupported_or_protected_rejected(self):
        t=self.t
        for row in [['Run','ctfmon','ctfmon.exe'],['登录任务','task','powershell.exe'],
                    ['自定义','foo','demo.exe']]:
            t.guard.save(self.root/'selection.json',dict(version=1,rows=[row]))
            with self.assertRaises(ValueError):
                t.selected()
        with self.assertRaises(ValueError):
            t.link(('启动文件夹','../redirect.lnk','demo.exe'))

    def test_no_selection_no_worker(self):
        with patch.object(self.t,'launch') as start:
            self.assertIsNone(self.t.begin([]))
            start.assert_not_called()

    def test_normal_worker_requires_approved_current_selection(self):
        from types import SimpleNamespace
        from ok.child_session import protocol
        t = self.t
        rows = [('Run', 'Demo', 'Demo.exe')]
        t.guard.save(self.root / 'selection.json', dict(version=1, rows=[list(rows[0])]))
        tab = SimpleNamespace(settings={})
        with patch.object(t, 'launch') as launch:
            with self.assertRaises(ValueError):
                t.begin(rows, tab)
            launch.assert_not_called()
            tab.settings['startup_isolation'] = True
            launch.return_value.poll.return_value = None
            with patch.object(t, 'wait_for_ready'), patch.object(t, 'read_backup'), patch.object(t, 'verify'):
                token = t.begin(rows, tab)
        request = self.root / (token + '.request')
        self.assertEqual(protocol.read_json(request), {'approved': [list(rows[0])]})
        with (patch('win32api.OpenProcess'), patch.object(t, 'prepare') as prepare,
              patch.object(t, 'selected', return_value=[('Run', 'Other', 'Other.exe')])):
            with self.assertRaisesRegex(ValueError, 'selection changed'):
                t.supervise(123, token)
            prepare.assert_not_called()

    def test_restore_waits_and_keeps_conflicts(self):
        t=self.t
        rows=[dict(row=[kind,'demo','app.exe'],started=True) for kind in ('Run','登录任务')]
        t.backup(rows)
        self.assertNotIn('app.exe',t.journal_path().read_text())
        with patch.object(t,'transition',side_effect=[OSError(),None]) as mutate:
            t.guard.idle.return_value=False
            self.assertFalse(t.restore())
            mutate.assert_not_called()
            t.guard.idle.return_value=True
            self.assertFalse(t.restore())
            self.assertTrue(t.read_backup()[0]['done'])
            dest=t.archive_conflicts()
            self.assertTrue((dest/'pending.json').is_file())

    def test_normal_authorized_shortcut_restored_after_disconnect(self):
        from ok.child_session import win_api
        from types import SimpleNamespace
        t = self.t
        item = self.root / 'sample.lnk'
        data = bytes.fromhex('4c0000000114020000000000c000000000000046') + b'test'
        item.write_bytes(data)
        row = ['启动文件夹', item.name, 'Demo.exe']
        t.guard.save(self.root / 'selection.json', dict(version=1, rows=[row]))
        tab = SimpleNamespace(settings={'startup_isolation': True})
        with patch.object(t, 'launch') as launch:
            launch.return_value.poll.return_value = None
            with patch.object(t, 'wait_for_ready'), patch.object(t, 'read_backup'), patch.object(t, 'verify'):
                token = t.begin(t.selected(), tab)

        def connected():
            self.assertFalse(item.exists())
            self.assertTrue(t.journal_path().exists())
            self.assertEqual(t.held(0).read_bytes(), data)
            t.connected(token)
            t.release(token)
            return 7

        with (patch.object(t, 'link', return_value=item),
              patch.object(t, 'check_link', return_value=t.guard.fingerprint(item)),
              patch('win32api.OpenProcess'), patch('win32event.WaitForSingleObject', return_value=258),
              patch.object(win_api, 'child_session_id', side_effect=connected), patch.object(t.time, 'sleep')):
            t.supervise(123, token)
        self.assertEqual(item.read_bytes(), data)
        self.assertFalse(t.held(0).exists())
        self.assertFalse(t.journal_path().exists())

    def test_portable_worker_imports_before_validating_request(self):
        import subprocess
        import sys
        # 无效令牌在打开锁文件或执行任何接管操作前即被拒绝。
        result = subprocess.run([sys.executable, '-I', '-B', '-X', 'utf8', self.t.__file__, '0', 'invalid'],
                                cwd=self.root, stdout=subprocess.PIPE, stderr=subprocess.STDOUT,
                                encoding='utf8', errors='replace', timeout=30)
        self.assertNotEqual(result.returncode, 0)
        self.assertIn('badly formed hexadecimal UUID', result.stdout)

    def test_partial_rollback(self):
        t=self.t
        entries=[dict(row=['Run',str(i),'sample.exe']) for i in range(3)]
        def fail_after_write(entry, index, restore=False):
            entry['started'] = True
            if index == 1 and not restore:
                raise OSError()

        with patch.object(t, 'transition', side_effect=fail_after_write) as action:
            with self.assertRaises(OSError):
                t.apply(entries)
            self.assertTrue(t.restore())
            self.assertEqual([c.args[1] for c in action.call_args_list],[0,1,1,0])
            self.assertFalse(t.journal_path().exists())

    def test_user_removed_run_before_apply_is_not_recreated(self):
        t = self.t
        entry = dict(row=['Run', 'demo', 'sample.exe'], original=['sample.exe', 1])
        with (patch.object(t, 'key'), patch.object(t, 'run_value', return_value=None),
              patch('winreg.DeleteValue') as delete, patch('winreg.SetValueEx') as write):
            with self.assertRaisesRegex(ValueError, 'Run 已变化'):
                t.apply([entry])
            self.assertTrue(t.restore())
            delete.assert_not_called()
            write.assert_not_called()

    def test_user_disabled_logon_task_before_apply_stays_disabled(self):
        from types import SimpleNamespace

        t = self.t
        xml = '<Task><Settings><Enabled>true</Enabled></Settings></Task>'
        entry = dict(row=['登录任务', 'demo', 'sample.exe'], xml=xml)
        task = SimpleNamespace(Xml=xml.replace('true', 'false'), Enabled=False)
        with patch.object(t, 'task_for', return_value=task):
            with self.assertRaisesRegex(ValueError, '任务状态变化'):
                t.apply([entry])
            self.assertTrue(t.restore())
            self.assertFalse(task.Enabled)

    def test_mixed_batch_only_restores_our_changes(self):
        t = self.t
        values = {'first': ['sample.exe', 1]}
        entries = [dict(row=['Run', name, 'sample.exe'], original=['sample.exe', 1])
                   for name in ('first', 'removed')]

        def write(key, name, reserved, kind, value):
            values[name] = [value, kind]

        with (patch.object(t, 'key'), patch.object(t, 'run_value', side_effect=lambda key, name: values.get(name)),
              patch('winreg.DeleteValue', side_effect=lambda key, name: values.pop(name)),
              patch('winreg.SetValueEx', side_effect=write)):
            with self.assertRaisesRegex(ValueError, 'Run 已变化'):
                t.apply(entries)
            self.assertEqual(values, {})
            self.assertTrue(t.restore())
            self.assertEqual(values, {'first': ['sample.exe', 1]})

    def test_interrupted_intent_never_recreates_missing_run(self):
        t = self.t
        entry = dict(row=['Run', 'demo', 'sample.exe'], original=['sample.exe', 1])
        with patch.object(t, 'transition', side_effect=SystemExit):
            with self.assertRaises(SystemExit):
                t.apply([entry])
        pending, = t.read_backup()
        self.assertTrue(pending['intent'])
        self.assertNotIn('started', pending)
        with (patch.object(t, 'key'), patch.object(t, 'run_value', return_value=None) as read,
              patch('winreg.SetValueEx') as write):
            self.assertFalse(t.restore())
            self.assertTrue(t.journal_path().exists())
            write.assert_not_called()
            read.return_value = entry['original']
            self.assertTrue(t.restore())
            write.assert_not_called()

    def test_legacy_started_is_not_proof_of_run_deletion(self):
        from ok.child_session import protocol
        t = self.t
        entry = dict(row=['Run', 'demo', 'sample.exe'], original=['sample.exe', 1], started=True)
        t.backup([entry])
        old = protocol.read_json(t.journal_path())
        t.guard.save(t.journal_path(), dict(old, version=1))
        with (patch.object(t, 'key'), patch.object(t, 'run_value', return_value=None),
              patch('winreg.SetValueEx') as write):
            self.assertFalse(t.restore())
            write.assert_not_called()

    def test_interrupted_msix_write_without_snapshot_stays_pending(self):
        t = self.t
        entry = dict(row=['MSIX', 'App / Id', 'app.exe'], original={'values': {'State': [2, 4]}, 'stamp': 10})
        disabled = {'values': {'State': [0, 4]}, 'stamp': 11}
        with (patch.object(t, 'key'), patch.object(t.guard, 'read', side_effect=[entry['original'], SystemExit()]),
              patch('winreg.SetValueEx') as write):
            with self.assertRaises(SystemExit):
                t.apply([entry])
            write.assert_called_once()
        with (patch.object(t, 'key'), patch.object(t.guard, 'read', return_value=disabled) as read,
              patch('winreg.SetValueEx') as write):
            self.assertFalse(t.restore())
            self.assertNotIn('applied', t.read_backup()[0])
            read.return_value = dict(disabled, stamp=12)
            self.assertFalse(t.restore())
            write.assert_not_called()
            read.return_value = entry['original']
            self.assertTrue(t.restore())
            write.assert_not_called()

    def test_interrupted_task_write_does_not_enable_user_disabled_task(self):
        from types import SimpleNamespace
        t = self.t
        xml = '<Task><Settings><Enabled>true</Enabled></Settings></Task>'
        t.backup([dict(row=['登录任务', 'demo', 'sample.exe'], xml=xml, intent=True)])
        task = SimpleNamespace(Xml=xml, Enabled=False)
        with patch.object(t, 'task_for', return_value=task):
            self.assertFalse(t.restore())
            self.assertFalse(task.Enabled)

    def test_worker_waits_for_cancel_and_final_session_teardown(self):
        from ok.child_session import win_api
        t = self.t
        token = 'a' * 32
        t.guard.save(t.ROOT/(token + '.request'), [])
        events = []
        def observe():
            events.append('poll')
            if len(events) == 1:
                # WTS 已经短暂报告过子会话，RDP 仍未完成。
                return 7
            if len(events) == 3:
                t.release(token)
            return None
        def ready(_):
            (t.ROOT/'game-size.json').touch()
        with (patch.object(t.isolation, 'TAKEOVER', True), patch.object(t, 'selected', return_value=[]),
              patch.object(t, 'verify', side_effect=ready), patch('win32api.OpenProcess'),
              patch('win32event.WaitForSingleObject', side_effect=[258] * 4),
              patch.object(win_api, 'child_session_id', side_effect=observe),
              patch.object(t.time, 'sleep'), patch.object(t, 'restore_all', side_effect=lambda: events.append('restore'))):
            t.guard.idle.side_effect = [True, False, True, True]
            t.supervise(123, token)
        self.assertEqual(events, ['poll', 'poll', 'poll', 'restore'])
        self.assertEqual(t.guard.idle.call_count, 4)

    def test_confirmed_login_can_recover_on_logoff_without_callback(self):
        from ok.child_session import win_api
        t = self.t
        token = 'b' * 32
        t.guard.save(t.ROOT/(token + '.request'), [])
        def ready(_):
            t.journal_path().touch()
            t.connected(token)
        with (patch.object(t.isolation, 'TAKEOVER', True), patch.object(t, 'selected', return_value=[]),
              patch.object(t, 'verify', side_effect=ready), patch('win32api.OpenProcess'),
              patch('win32event.WaitForSingleObject', side_effect=[258] * 3),
              patch.object(win_api, 'child_session_id', side_effect=[7, None]),
              patch.object(t.time, 'sleep'), patch.object(t, 'restore_all') as restore):
            t.guard.idle.side_effect = [False, True, True, True]
            t.supervise(123, token)
            restore.assert_called_once()
        self.assertFalse((t.ROOT/(token + '.connected')).exists())

    def test_archive_retry_reuses_first_directory(self):
        t = self.t
        rows = [dict(row=['启动文件夹', name, 'app.exe'], started=True) for name in ('a.lnk', 'b.lnk')]
        t.backup(rows)
        t.guard.save(t.ROOT/'result.json', dict(conflicts=['a.lnk', 'b.lnk']))
        for i in range(2):
            t.held(i).write_text(str(i))
        rename = Path.rename
        def interrupt(path, dest):
            if path == t.held(1):
                raise PermissionError()
            return rename(path, dest)
        with patch.object(Path, 'rename', interrupt), self.assertRaises(PermissionError):
            t.archive_conflicts()
        dest = t.archive_conflicts()
        self.assertEqual(list(t.ROOT.glob('conflict-*')), [dest])
        self.assertTrue((dest/'pending.json').is_file())
        for i in range(2):
            self.assertEqual((dest/t.held(i).name).read_text(), str(i))

    def test_msix_user_change_same_value(self):
        t=self.t
        original={'values':{'State':[2,4]},'stamp':10}
        applied={'values':{'State':[0,4]},'stamp':11}
        item=dict(row=['MSIX','App / Id','app.exe'],original=original,applied=applied)
        with patch.object(t,'key'),patch.object(t.guard,'read',return_value=dict(applied,stamp=12)),patch('winreg.SetValueEx') as write:
            with self.assertRaises(ValueError):
                t.transition(item,0,True)
            write.assert_not_called()
        enabled = {'values': {'State': [2, 4], 'UserEnabledStartupOnce': [1, 4]}, 'stamp': 13}
        with patch.object(t,'key'),patch.object(t.guard,'read',return_value=enabled),patch('winreg.SetValueEx') as write:
            t.transition(item,0,True)
            write.assert_not_called()
