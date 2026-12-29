import os
from unittest import TestCase
from unittest.mock import Mock,patch
import session_start as s
from session_start import Game,Link,Startup

class SessionStartTests(TestCase):
    def setUp(self):
        game_file=patch.object(s,'GAME_EXE',Mock(is_file=Mock(return_value=True)))
        game_file.start()
        self.addCleanup(game_file.stop)
        self.now=0
        self.launch=Mock()
        self.l=Link(Mock(),self.launch,lambda:self.now)
        self.game=Game('ready',320,120,True)
    def test_one_request_only(self):
        l=self.l
        l.request(Game('absent'))
        self.now=10
        l.request(Game('absent'))
        self.launch.assert_called_once_with(s.START)
        self.assertIsNone(l.step(Game('loading'),True))
        self.assertIsNone(l.step(self.game,False))
        self.assertEqual(l.step(self.game,True),'read')
        self.assertIsNone(l.step(self.game,True))
    def test_minimized_or_present(self):
        for state in ['launcher','loading','unknown','ready']:
            self.l.request(Game(state))
        self.launch.assert_not_called()
    def test_cancel_wait(self):
        self.l.request(Game('loading'),'test')
        self.l.cancel(True)
        self.assertIsNone(self.l.step(self.game,True))
        self.l.request(self.game,'test')
        self.assertIsNone(self.l.step(self.game,False))
        self.assertEqual(self.l.step(self.game,True),'test')
        self.assertIsNone(self.l.step(self.game,True))
    def test_new_process_only_preview(self):
        self.l.request(self.game,'run')
        self.assertEqual(self.l.step(self.game,True),'run')
        self.assertIsNone(self.l.step(Game('absent'),True))
        self.launch.assert_not_called()
        self.assertEqual(self.l.step(Game('ready',322,150),True),'read')
        self.assertIsNone(self.l.step(Game('ready',322,150),True))
    def test_timeout(self):
        self.l.request(self.game,'test')
        self.now=181
        self.assertIsNone(self.l.step(self.game,True))
        self.assertIsNone(self.l.step(self.game,True))
        self.assertIsNone(self.l.pending)
    def test_fail_closed(self):
        self.launch.side_effect=OSError('test')
        self.l.request(Game('absent'),'test')
        self.assertIsNone(self.l.pending)
        self.assertRaises(ValueError,self.l.request,self.game,'other')
    def test_admin_fixed_options(self):
        with patch.object(s.api,'ShellExecute') as call:
            self.assertRaises(ValueError,s.request_admin,'other')
            call.assert_not_called()
            s.request_admin('test')
            self.assertEqual(call.call_args.args[1],'runas')
            self.assertTrue(call.call_args.args[3].endswith('--approved-test'))
    def test_handles(self):
        tag='.Test'+str(os.getpid())
        a=Startup(tag)
        b=Startup(tag)
        c=Startup(tag)
        try:
            self.assertTrue(a.begin())
            self.assertFalse(b.begin())
            self.assertTrue(a.show.take())
            self.assertFalse(a.show.take())
            self.assertFalse(b.begin(True))
            self.assertTrue(a.test.take())
            self.assertFalse(a.test.take())
            self.assertTrue(c.handoff())
            c.ready.notify()
            self.assertTrue(a.ready.take())
            a.close()
            self.assertFalse(b.begin(True))
            self.assertTrue(c.test.take())
            self.assertFalse(b.begin())
            self.assertTrue(c.show.take())
            c.close()
            self.assertTrue(b.begin())
        finally:
            a.close()
            b.close()
            c.close()
    def test_survey_wakes_only_survey(self):
        tag='.SurveyTest'+str(os.getpid())
        a=Startup(tag)
        b=Startup(tag)
        owner=Startup(tag)
        try:
            with patch.object(s,'relay_start') as launch:
                self.assertFalse(s.relay_survey(Mock(),tag))
                self.assertTrue(a.begin(survey=True))
                self.assertFalse(b.begin(survey=True))
                self.assertTrue(a.survey.take())
                self.assertFalse(a.show.take())
                self.assertFalse(a.test.take())
                self.assertTrue(owner.handoff())
                a.close()
                self.assertTrue(s.relay_survey(Mock(),tag))
                self.assertTrue(owner.survey.take())
                self.assertFalse(owner.survey.take())
                self.assertFalse(owner.show.take())
                self.assertFalse(owner.test.take())
                launch.assert_called_once()
        finally:
            a.close()
            b.close()
            owner.close()
    def test_survey_waits_without_foreground_switch(self):
        sequence=Mock(side_effect=[Game('absent'),Game('loading'),self.game,self.game])
        front=Mock(side_effect=[False,False,False,True])
        with patch.object(s.ct.windll.shell32,'IsUserAnAdmin',return_value=0):
            result=s.wait_for_survey(Mock(),lambda:False,front,read_game=sequence,sleep=Mock(),link=self.l)
        self.assertEqual(result,self.game)
        self.launch.assert_called_once_with(s.START)
        self.assertIsNone(self.l.pending)
    def test_survey_respects_stop_and_privilege(self):
        with patch.object(s.ct.windll.shell32,'IsUserAnAdmin',return_value=1):
            self.assertIsNone(s.wait_for_survey(Mock(),lambda:False,Mock(),read_game=lambda:Game('absent'),link=self.l))
        self.launch.assert_not_called()
        self.assertIsNone(s.wait_for_survey(Mock(),Mock(side_effect=[False,True]),Mock(),read_game=lambda:self.game,link=self.l))
        self.launch.assert_not_called()
    def test_survey_cold_start(self):
        with patch.object(s,'Instance') as instance,patch.object(s.subprocess,'Popen') as start:
            instance.return_value.exists.return_value=True
            self.assertFalse(s.open_survey_panel(Mock()))
            start.assert_not_called()
            instance.return_value.exists.return_value=False
            self.assertTrue(s.open_survey_panel(Mock()))
            self.assertEqual(start.call_args.args[0][-1],'--survey')
            self.assertEqual(start.call_args.args[0][1:3],['-E','-s'])
        with patch.object(s.api,'ShellExecute') as call:
            s.request_admin('survey')
            self.assertTrue(call.call_args.args[3].endswith('--approved-survey'))
