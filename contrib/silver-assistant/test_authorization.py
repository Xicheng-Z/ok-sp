"""Exercise the real session-local events without UAC, keyboard input or a game."""
from importlib.machinery import SourceFileLoader
from importlib.util import module_from_spec,spec_from_loader
from pathlib import Path
import queue
from unittest import TestCase
from unittest.mock import Mock,patch
import session_start as s

def load_panel():
    loader=SourceFileLoader('authorization_panel',str(Path(__file__).with_name('bg_app.pyw')))
    m=module_from_spec(spec_from_loader(loader.name,loader))
    loader.exec_module(m)
    return m

class AuthorizationTests(TestCase):
    @classmethod
    def setUpClass(cls):
        cls.m=load_panel()

    def setUp(self):
        m=self.m
        self.target=s.Game('ready',123,456,True)
        self.enterContext(patch.object(m,'ADMIN',False))
        self.enterContext(patch.object(m,'CHECK',False))
        self.shell=self.enterContext(patch.object(s.api,'ShellExecute'))
        self.read=self.enterContext(patch.object(m,'game',return_value=self.target))
        self.front=self.enterContext(patch.object(m.gui,'GetForegroundWindow',return_value=999))
        self.down=self.enterContext(patch.object(m,'down',return_value=False))
        user=m.ct.windll.user32
        self.register=self.enterContext(patch.object(user,'RegisterHotKey',return_value=1))
        self.release=self.enterContext(patch.object(user,'UnregisterHotKey'))
        self.peek=self.enterContext(patch.object(user,'PeekMessageW',return_value=0))

    def panel(self):
        m=self.m
        p=m.Panel.__new__(m.Panel)
        p.busy=p.closing=False
        p.timer=p.authorizing=None
        p.next_scan=float('inf')
        p.q=queue.Queue()
        p.root,p.line,p.state,p.stop,p.start=Mock(),Mock(),Mock(),Mock(),Mock()
        p.session=Mock()
        for event in (p.session.show,p.session.survey,p.session.test):
            event.take.return_value=False
        p.link=s.Link(p.line)
        p.cancel=m.SurveyCancel()
        self.addCleanup(p.end_handoff)
        return p

    def pair(self,mode='run'):
        p=self.panel()
        p.ready(mode,self.target)
        self.assertIsNotNone(p.authorizing)
        ticket=p.authorizing.ticket
        self.assertIn('--ticket='+ticket,self.shell.call_args.args[3])
        c=self.panel()
        c.authorizing=self.m.Handoff(mode,self.target,ticket)
        c.authorizing.begin()
        c.check_session()
        c.start.assert_not_called()
        return p,c

    def test_only_original_parent_can_grant_once(self):
        p,c=self.pair()
        p.check_session()
        self.assertTrue(p.closing)
        self.release.assert_called_once()
        with patch.object(self.m,'ADMIN',True):
            c.check_session()
            c.check_session()
        c.start.assert_called_once_with(False,surveying=False,target=self.target)
        self.assertIsNone(c.authorizing)

    def test_cancel_or_close_revokes_even_after_ready(self):
        for what in ('stop_now','close'):
            p,c=self.pair()
            getattr(p,what)()
            c.check_session()
            self.assertTrue(c.closing)
            c.start.assert_not_called()

    def test_short_tap_between_polls(self):
        p,c=self.pair()
        self.peek.return_value=1  # WM_HOTKEY queued, physical key already up.
        p.poll()
        c.poll()
        self.assertTrue(c.closing)
        c.start.assert_not_called()
        self.assertTrue(p.cancel.is_set())

    def test_f9_cancels_while_link_has_no_pending_action(self):
        p,c=self.pair()
        self.assertIsNone(p.link.pending)
        self.down.return_value=True
        p.poll()
        self.down.return_value=False
        c.poll()
        self.assertTrue(p.cancel.is_set())
        self.assertTrue(c.closing)
        c.start.assert_not_called()

    def test_expired_ready_and_expired_grant_are_both_rejected(self):
        for granted in (False,True):
            p,c=self.pair()
            deadline=int(c.authorizing.ticket.split('.')[0])
            if granted:p.check_session()
            with patch.object(s.time,'monotonic_ns',return_value=deadline):
                if not granted:p.check_session()
                c.check_session()
            c.start.assert_not_called()
            self.assertTrue(c.closing)

    def test_old_round_cannot_join_new_request(self):
        p,c=self.pair()
        p.stop_now()
        again,new=self.pair('survey')
        self.assertNotEqual(c.authorizing.ticket,new.authorizing.ticket)
        again.check_session()
        with patch.object(self.m,'ADMIN',True):
            c.check_session()
            new.check_session()
        c.start.assert_not_called()
        new.start.assert_called_once_with(False,surveying=True,target=self.target)

    def test_window_changed_after_consent(self):
        p,c=self.pair()
        p.check_session()
        self.read.return_value=s.Game('ready',999,123,True)
        c.check_session()
        c.start.assert_not_called()
        self.assertTrue(c.closing)

    def test_unavailable_stop_key_and_bad_ticket_fail_closed(self):
        self.register.return_value=0
        p=self.panel()
        p.ready('run',self.target)
        self.assertIsNone(p.authorizing)
        with self.assertRaises(ValueError):s.request_admin('run','--other-option')
        self.shell.assert_not_called()
        with patch.object(self.m,'ADMIN',True),patch.object(self.m,'APPROVED','run'),\
                patch.object(self.m,'TICKET',None),patch.object(self.m.tk,'Tk') as tk:
            self.m.main()
            tk.assert_not_called()
