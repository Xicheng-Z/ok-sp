import os
import unittest
from unittest.mock import patch, Mock

@unittest.skipUnless(os.name == 'nt', 'Windows only')
class GuardTests(unittest.TestCase):
    def setUp(self):
        from src import child_msix_lab as lab
        self.lab = lab

    def test_real_packages_rejected(self):
        for family in ('28017CharlesMilette.TranslucentTB_test', 'OkSpLab.Probe.B'+'a'*32+'_'+'a'*13,
                       '../outside', '', 'OkSpLab.Probe.C'+'g'*32+'_'+'a'*13):
            with self.assertRaises(ValueError):
                self.lab.sample(family)

    def test_disconnect_is_not_logoff(self):
        import win32ts
        with (patch.object(self.lab.win_api, 'current_session_id', return_value=1),
              patch.object(self.lab.win_api, 'child_session_id', return_value=None) as child,
              patch.object(win32ts, 'WTSGetActiveConsoleSessionId', return_value=1),
              patch.object(win32ts, 'WTSEnumerateSessions') as sessions):
            sessions.return_value = [dict(SessionId=9, State=4)]
            self.assertFalse(self.lab.idle())
            sessions.return_value = [dict(SessionId=1, State=0)]
            child.return_value = 9
            self.assertFalse(self.lab.idle())
            child.return_value = None
            self.assertTrue(self.lab.idle())

    def test_no_restore_after_external_change(self):
        original = dict(State=[2,4], UserEnabledStartupOnce=[1,4])
        target = dict(original, State=[0,4])
        saved = dict(identity='sample', original=dict(values=original), applied=dict(values=target,stamp=22))
        with (patch.object(self.lab,'identity',return_value='sample'),
              patch.object(self.lab.winreg,'OpenKey'),patch.object(self.lab.winreg,'SetValueEx') as write,
              patch.object(self.lab.protocol,'read_json',return_value=saved),
              patch.object(self.lab,'read') as read):
            for values, stamp in [(target,23), (dict(target,Note=[1,4]),22), (dict(target,State=[1,4]),22)]:
                read.return_value = dict(values=values, stamp=stamp)
                self.assertEqual(self.lab.change('sample',None,True),'conflict')
            read.return_value = dict(values=original,stamp=24)
            self.assertEqual(self.lab.change('sample',None,True),'unchanged')
            write.assert_not_called()
