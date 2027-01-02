from unittest import TestCase
from unittest.mock import patch,Mock
from types import SimpleNamespace
from background import *
from bg_capture import WindowFrames
import numpy as np
import time

class Fake:
    def __init__(self):
        self.img=np.zeros((1080,1920,3),np.uint8)
        self.events=[]
        self.log=Mock()
    def grab(self): return self.img.copy()
    def dispatch(self,*args): self.events.append(args)
    def check(self):pass

def dummy():
    c=object.__new__(Background)
    c.hwnd=222
    c.pid=444
    c.size=(1536,864)
    c.box=(100,200,1636,1064)
    c.cancel=threading.Event()
    c.limit=time.monotonic()+15
    return c

class BackgroundTests(TestCase):
    def test_no_hotkey_repeat(self):
        c=Fake()
        with patch('background.exploring',return_value=True):
            self.assertRaisesRegex(Stop,'F2 后仍在探索',run_daily,c)
        self.assertEqual(c.events,[('F2',)])
    def test_cancel(self):
        c=dummy()
        c.cancel.set()
        with patch.object(gui,'PostMessage') as post:
            self.assertRaisesRegex(Stop,'已停止',c.dispatch,'F2')
            post.assert_not_called()
    def test_preview_permission(self):
        c=dummy()
        c.check=Mock()
        with patch('background.permission_issue',return_value='denied'),patch.object(gui,'PostMessage') as post:
            self.assertRaisesRegex(Stop,'权限',c.dispatch,'点击',(327,687))
            self.assertFalse(post.called)
    def test_regain_foreground(self):
        c=dummy()
        with patch('bg_capture.down',return_value=False),patch('bg_capture.matches',return_value=True),patch('bg_capture.rect',return_value=c.box),patch.object(gui,'GetForegroundWindow',return_value=c.hwnd),patch.object(win32process,'GetWindowThreadProcessId',return_value=(1,c.pid)):
            self.assertRaisesRegex(Stop,'游戏处于前台',c.check)
    def test_scoped_messages(self):
        c=dummy()
        c.check=Mock()
        c.sleep=Mock()
        with patch.object(gui,'PostMessage') as post,patch.object(gui,'IsWindow',return_value=True),patch.object(win32process,'GetWindowThreadProcessId',return_value=(1,c.pid)),patch('background.permission_issue',return_value=''),patch.object(api,'SetCursorPos',side_effect=AssertionError),patch.object(api,'mouse_event',side_effect=AssertionError),patch.object(api,'keybd_event',side_effect=AssertionError):
            c.dispatch('点击',(327,687))
            c.dispatch('滚动',(1030,566))
            c.dispatch('F2')
            self.assertTrue(all(call.args[0]==222 for call in post.call_args_list))
            self.assertEqual([call.args[1] for call in post.call_args_list],[con.WM_MOUSEMOVE,con.WM_LBUTTONDOWN,con.WM_LBUTTONUP,con.WM_MOUSEMOVE,con.WM_MOUSEWHEEL,con.WM_KEYDOWN,con.WM_KEYUP])
            self.assertEqual(post.call_args_list[1].args[3],packed(262,550))
            self.assertEqual(post.call_args_list[4].args[3],packed(924,653))
            c.sleep.side_effect=Stop('cancel')
            self.assertRaises(Stop,c.dispatch,'F2')
            self.assertEqual(post.call_args.args[1],con.WM_KEYUP)
    def test_frozen_frame(self):
        f=object.__new__(WindowFrames)
        f.lock=threading.Lock()
        f.ready=threading.Event()
        f.size=(24,10)
        f.stamp=None
        f.image=None
        f.problem=''
        f.serial=0
        fr=SimpleNamespace(width=24,height=10,timespan=123,frame_buffer=np.full((10,24,4),99,np.uint8))
        f.receive(fr,Mock())
        f.receive(fr,Mock())
        self.assertEqual(f.serial,1)
        self.assertRaisesRegex(Stop,'没有新画面',f.next,lambda:None,.05)
from vision import Word


class LocalTransportTests(TestCase):
    def test_native_message_only_receiver(self):
        # The test receiver has no screen surface or focus and exists only on this thread.
        import os
        events=[]
        def receive(h,m,w,l):
            if m in (con.WM_MOUSEMOVE,con.WM_LBUTTONDOWN,con.WM_LBUTTONUP,
                     con.WM_MOUSEWHEEL,con.WM_KEYDOWN,con.WM_KEYUP):
                events.append((m,w,l))
                return 0
            return gui.DefWindowProc(h,m,w,l)
        wc=gui.WNDCLASS()
        wc.hInstance=api.GetModuleHandle(None)
        wc.lpszClassName='BackgroundUnitTest'+str(os.getpid())
        wc.lpfnWndProc=receive
        atom=gui.RegisterClass(wc)
        try:
            hwnd=gui.CreateWindowEx(0,atom,'',0,0,0,0,0,-3,0,wc.hInstance,None)
            try:
                c=dummy()
                c.hwnd=hwnd
                c.pid=os.getpid()
                c.check=Mock()
                c.sleep=Mock()
                with patch('background.permission_issue',return_value=''):
                    c.dispatch('F2')
                    c.dispatch('点击',(327,687))
                    c.dispatch('滚动',(1030,566))
                gui.PumpWaitingMessages()
                self.assertEqual([e[0] for e in events],[con.WM_KEYDOWN,con.WM_KEYUP,con.WM_MOUSEMOVE,con.WM_LBUTTONDOWN,con.WM_LBUTTONUP,con.WM_MOUSEMOVE,con.WM_MOUSEWHEEL])
                self.assertEqual(events[1][2]>>30&3,3)
                self.assertEqual(events[3][2],packed(262,550))
                self.assertEqual((events[-1][1]>>16)&65535,(-240)&65535)
            finally: gui.DestroyWindow(hwnd)
        finally: gui.UnregisterClass(wc.lpszClassName,wc.hInstance)
