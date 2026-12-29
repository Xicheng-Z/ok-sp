from contextlib import nullcontext
from unittest import TestCase
from unittest.mock import Mock,patch,call
from test_tab_check import scene
import compat_tabs as m
import background
import menu_shield
from vision import Word,Page
from client import con,Stop

class CompatTests(TestCase):
    def setUp(self):
        self.c=c=object.__new__(m.CompatCheck)
        self.a,self.p=scene(m.DAILY)
        self.b,self.q=scene(m.TRAIN)
        c.hwnd=88
        c.pid=45
        c.size=(1920,1080)
        c.box=(0,0,1920,1080)
        c.owner=(77,66)
        c.anchor=(940,550)
        c.over=77
        c.frames=Mock()
        c.log=Mock()
        c.verify=Mock()
        c.post=Mock()
        c.hold=Mock()
    def test_owner_change_stops(self):
        with patch.object(m,'foreground_state',return_value=(77,67)):
            self.assertRaisesRegex(Stop,'焦点',self.c.guard_pointer)
        self.c.post.assert_not_called()
    def test_pointer_change_stops(self):
        with patch.object(m,'foreground_state',return_value=self.c.owner),patch.object(m.api,'GetCursorPos',return_value=(939,550)):
            self.assertRaisesRegex(Stop,'指针',self.c.guard_pointer)
        self.c.post.assert_not_called()
    def test_only_scoped_notifications(self):
        c=self.c
        c.guard_pointer=Mock()
        with patch.object(m,'same_game',return_value=True),patch.object(m.gui,'GetForegroundWindow',return_value=77),patch.object(m.win32process,'GetWindowThreadProcessId',return_value=(12,13)),patch.object(m.gui,'SendMessageTimeout',return_value=(1,0)) as send,patch.object(m,'capture_state',return_value=(False,True)):
            with self.assertRaisesRegex(Stop,'F9'):
                with c.interval():raise Stop('F9')
            self.assertEqual([x.args[:4] for x in send.call_args_list],[(88,con.WM_ACTIVATE,con.WA_ACTIVE,0),(88,con.WM_ACTIVATE,con.WA_INACTIVE,0)])
    def test_race_game_gains_focus(self):
        with patch.object(m,'same_game',return_value=True),patch.object(m.gui,'GetForegroundWindow',return_value=88),patch.object(m.win32process,'GetWindowThreadProcessId',return_value=(12,45)),patch.object(m.gui,'SendMessageTimeout') as send:
            self.assertRaisesRegex(Stop,'前台',self.c.notify_menu,False)
            send.assert_not_called()
    def test_missing_capture_cleanup(self):
        c=self.c
        c.guard_pointer=Mock()
        c.interval=lambda:nullcontext()
        c.frames.next.side_effect=[self.a,Stop('F9')]
        with patch.object(m,'align',return_value=nullcontext()),patch.object(m.gui,'WindowFromPoint',return_value=77),patch.object(m.gui,'ClientToScreen',return_value=(940,550)):
            self.assertRaisesRegex(Stop,'F9',c.click_tab,self.a,m.DAILY,m.TRAIN)
        events=[x.args[0] for x in c.post.call_args_list]
        self.assertEqual(events,[con.WM_MOUSEMOVE,con.WM_LBUTTONDOWN,con.WM_LBUTTONUP])
        self.assertTrue(c.post.call_args.args[-1])
    def test_restore_on_failed_gesture(self):
        c=self.c
        c.guard_pointer=Mock()
        with patch.object(menu_shield.api,'GetSystemMetrics',side_effect=[1,1920,1080]),patch.object(menu_shield,'at_box',return_value=True),patch.object(menu_shield.ct.windll.user32,'IsZoomed',return_value=0),patch.object(menu_shield,'preserve_game',return_value=nullcontext()),patch.object(menu_shield,'move_only'),patch.object(menu_shield,'restore') as reset,patch.object(menu_shield,'same_game',return_value=True):
            with self.assertRaisesRegex(Stop,'cancel'):
                with menu_shield.align(c,self.a,(665,240)):raise Stop('cancel')
            reset.assert_called_once_with(c,(0,0,1920,1080))
            self.assertIsNone(c.placement)
            self.assertEqual(c.box,(0,0,1920,1080))
    def test_reject_popup_before_click(self):
        c=self.c
        c.begin=Mock()
        c.click_tab=Mock()
        page=Page(self.p.items+[Word('确认升级',900,500)])
        with patch.object(m,'identify',return_value=(self.a,page)):
            self.assertRaises(Stop,m.run_compat,c)
        c.click_tab.assert_not_called()
        c.begin.assert_not_called()
    def test_unchanged_empty_focus_is_known(self):
        with patch.object(m.gui,'GetForegroundWindow',return_value=41),patch.object(m,'_thread_state',return_value=Mock(active=41,focus=None)):
            self.assertEqual(m.foreground_state(),(41,None))
        with patch.object(m.gui,'GetForegroundWindow',return_value=41),patch.object(m,'_thread_state',return_value=Mock(active=None,focus=None)):
            self.assertRaises(Stop,m.foreground_state)
    def test_focus_appears_while_waiting(self):
        self.c.sleep=Mock()
        with patch.object(m,'foreground_state',side_effect=[(89,None),(89,24)]):
            self.assertRaisesRegex(Stop,'变化',self.c.begin)
        self.c.post.assert_not_called()
