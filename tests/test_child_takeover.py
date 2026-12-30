import os
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch,Mock


@unittest.skipUnless(os.name=='nt','Windows only')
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

    def test_partial_rollback(self):
        t=self.t
        entries=[dict(row=['Run',str(i),'sample.exe']) for i in range(3)]
        with patch.object(t,'transition',side_effect=[None,OSError(),None,None]) as action:
            with self.assertRaises(OSError):
                t.apply(entries)
            self.assertTrue(t.restore())
            self.assertEqual([c.args[1] for c in action.call_args_list],[0,1,1,0])
            self.assertFalse(t.journal_path().exists())

    def test_msix_user_change_same_value(self):
        t=self.t
        original={'values':{'State':[2,4]},'stamp':10}
        applied={'values':{'State':[0,4]},'stamp':11}
        item=dict(row=['MSIX','App / Id','app.exe'],original=original,applied=applied)
        with patch.object(t,'key'),patch.object(t.guard,'read',return_value=dict(applied,stamp=12)),patch.object(t.winreg,'SetValueEx') as write:
            with self.assertRaises(ValueError):
                t.transition(item,0,True)
            write.assert_not_called()
        enabled = {'values': {'State': [2, 4], 'UserEnabledStartupOnce': [1, 4]}, 'stamp': 13}
        with patch.object(t,'key'),patch.object(t.guard,'read',return_value=enabled),patch.object(t.winreg,'SetValueEx') as write:
            t.transition(item,0,True)
            write.assert_not_called()
