from unittest import TestCase
from unittest.mock import Mock,patch
import tab_check as t
from vision import Word,Page
from client import np,con,Stop

def scene(title):
    a=np.full((1080,1920,3),34,np.uint8)
    x,y=t.TARGET[title]
    a[y-22:y+22,x-95:x+95]=160
    if title==t.TRAIN:a[350:658,575:1300]=98
    q=Page([Word(title,150,79),Word('城中漫游',376,240),Word('历练',665,240),
            Word('希尔伯特旅馆',965,240),Word('释放3次绝技',620,503),Word('进度0/3',602,577)])
    return a,q

class TabTests(TestCase):
    def setUp(self):
        self.a,self.p=scene(t.DAILY)
        self.b,self.q=scene(t.TRAIN)
        self.c=Mock()
        self.c.click_tab.return_value=True
    def test_badge_not_press(self):
        f=self.a.copy()
        f[205:228,771:816]=245
        self.assertFalse(t.press_evidence(self.a,f))
        f[218:226,570:758]=212
        self.assertTrue(t.press_evidence(self.a,f))
    def test_title_and_marker_required(self):
        self.assertTrue(t.labels(self.a,self.p,t.DAILY))
        self.assertTrue(t.labels(self.b,self.q,t.TRAIN))
        self.assertRaises(Stop,t.labels,self.a,self.q,t.TRAIN)
        for label in ['是否购买','使用道具','确认','获得奖励','升级材料','验证码']:
            page=Page(self.p.items+[Word(label,600,570)])
            self.assertRaises(Stop,t.labels,self.a,page,t.DAILY)
    def run_sequence(self,frames):
        with patch.object(t,'identify',side_effect=frames),patch.object(t.gui,'GetForegroundWindow',return_value=1),patch.object(t.api,'GetCursorPos',return_value=(800,540)):
            return t.run_tabs(self.c)
    def test_pressed_not_success(self):
        result=self.run_sequence([(self.a,self.p)]*3)
        self.assertIn('没有切页',result)
        self.c.click_tab.assert_called_once()
        self.c.key.assert_not_called()
    def test_round_trip(self):
        a,b=(self.a,self.p),(self.b,self.q)
        result=self.run_sequence([a,a,b,b,b,a,a])
        self.assertIn('双向切换',result)
        self.assertEqual([k.args[1:] for k in self.c.click_tab.call_args_list],[(t.DAILY,t.TRAIN),(t.TRAIN,t.DAILY)])
    def test_no_follow_up_if_glow_only(self):
        false=self.b.copy()
        false[285:]=self.a[285:]
        a=(self.a,self.p)
        self.assertRaises(Stop,self.run_sequence,[a,a,(false,self.q)])
        self.c.click_tab.assert_called_once()
    def test_page_must_persist(self):
        a=(self.a,self.p)
        with patch.object(t,'words',return_value=[]):
            self.assertRaises(Stop,self.run_sequence,[a,a,(self.b,self.q),a])
        self.c.click_tab.assert_called_once()
    def test_release_after_cancel(self):
        c=object.__new__(t.TabCheck)
        c.hwnd=109
        c.guard_pointer=Mock()
        c.hold=Mock(side_effect=[None,None,Stop('F9')])
        c.frames=Mock()
        c.frames.next.return_value=self.a
        c.size=(1920,1080)
        c.log=Mock()
        with patch.object(t,'capture_state',return_value=(False,False)),patch.object(t.gui,'WindowFromPoint',return_value=444),patch.object(t.gui,'ClientToScreen',return_value=(665,240)),patch.object(t.Background,'post') as post:
            self.assertRaisesRegex(Stop,'F9',c.click_tab,self.a,t.DAILY,t.TRAIN)
            self.assertEqual([k.args[1] for k in post.call_args_list], [con.WM_MOUSEMOVE,con.WM_MOUSEMOVE,con.WM_LBUTTONDOWN,con.WM_LBUTTONUP])
            self.assertIs(post.call_args.args[-1],True)
    def test_other_targets_rejected(self):
        c=object.__new__(t.TabCheck)
        for other in ['前往','领取','20档礼包','登录账号']:
            self.assertRaises(Stop,c.click_tab,self.a,t.DAILY,other)
    def test_pointer_guard(self):
        self.assertTrue(t.empty_area((700,416)))
        for point in [(327,687),(1544,703),(1770,60),(665,240)]:
            self.assertFalse(t.empty_area(point))
