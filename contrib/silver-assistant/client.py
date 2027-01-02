"""Windows client boundary. No background input and no changes to game files."""
import ctypes as ct
from ctypes import wintypes as wt
import os, time, threading
from pathlib import Path
import win32api as api, win32gui as gui, win32process, win32con as con
import numpy as np
import cv2
from PIL import ImageGrab
U=ct.windll.user32
try: U.SetProcessDpiAwarenessContext(ct.c_void_p(-4))
except Exception: U.SetProcessDPIAware()
ROOT=Path(__file__).resolve().parent
GAME=Path(os.environ.get('SILVER_PALACE_HOME') or (ROOT/'game'))
GAME_EXE=GAME/'SilverPalace/Binaries/Win64/SilverPalaceClient-Win64-Shipping.exe'
START='taptap://taptap.com/app?app_id=754910&auto_launch=true&ch_src=desktop---&game_type=pc&platform=pc'
class Stop(Exception): pass

def matches(hwnd):
    if not hwnd or gui.IsIconic(hwnd) or not gui.IsWindowVisible(hwnd): return False
    try:
        pid=win32process.GetWindowThreadProcessId(hwnd)[1]
        k=ct.windll.kernel32
        k.OpenProcess.restype=wt.HANDLE
        h=k.OpenProcess(0x1000,False,pid)
        if not h: return False
        try:
            buf=ct.create_unicode_buffer(2048)
            n=wt.DWORD(len(buf))
            if not k.QueryFullProcessImageNameW(wt.HANDLE(h),0,buf,ct.byref(n)): return False
            p=Path(buf.value)
            return p.name.lower()==GAME_EXE.name.lower() and os.path.samefile(p,GAME_EXE)
        finally: k.CloseHandle(wt.HANDLE(h))
    except (OSError,api.error): return False

def rect(hwnd):
    x,y=gui.ClientToScreen(hwnd,(0,0))
    _,_,w,h=gui.GetClientRect(hwnd)
    if w<960 or h<540 or abs(w/h-16/9)>.045:
        raise Stop('请将游戏设为 16∶9 窗口或无边框，至少 960×540')
    return (x,y,x+w,y+h)

def down(key):
    return bool(api.GetAsyncKeyState(key)&0x8000)

class Client:
    def __init__(self,cancel,preview,log,timeout=180):
        self.cancel,self.preview,self.log=cancel,preview,log
        self.hwnd=gui.GetForegroundWindow()
        if not matches(self.hwnd): raise Stop('请切到白银之城游戏画面后按 F8。启动器不能执行任务')
        if not preview:
            error=permission_issue(self.hwnd)
            if error: raise Stop(error)
        self.box=rect(self.hwnd)
        self.limit=time.monotonic()+timeout
        self.check()
    def check(self):
        if self.cancel.is_set() or down(con.VK_F9): raise Stop('已停止')
        if time.monotonic()>self.limit: raise Stop('达到时间上限，已停止')
        if gui.GetForegroundWindow()!=self.hwnd or not matches(self.hwnd) or rect(self.hwnd)!=self.box:
            raise Stop('游戏失去焦点或窗口变化，已停止')
    def sleep(self,sec):
        end=time.monotonic()+sec
        while True:
            self.check()
            left=end-time.monotonic()
            if left<=0: return
            self.cancel.wait(min(left,.06))
    def grab(self):
        self.check()
        img=np.asarray(ImageGrab.grab(bbox=self.box,all_screens=True))
        self.check()
        if img[::12,::12].std()<3: raise Stop('画面不可读，请使用无边框窗口')
        return cv2.resize(cv2.cvtColor(img,cv2.COLOR_RGB2BGR),(1920,1080))
    def pos(self,xy):
        x,y,r,b=self.box
        return round(x+xy[0]*(r-x)/1920),round(y+xy[1]*(b-y)/1080)
    def fire(self,key,hold=.052,xy=None):
        self.check()
        if self.preview: raise Stop('预览完成，未发送任何输入')
        if any(down(k) for k in (con.VK_MENU,con.VK_CONTROL,con.VK_LWIN,con.VK_RWIN)):
            raise Stop('请松开 Alt、Ctrl 和 Windows 键后重试')
        if xy is not None:
            p=self.pos(xy)
            if gui.GetAncestor(gui.WindowFromPoint(p),con.GA_ROOT)!=self.hwnd: raise Stop('目标被遮挡')
            api.SetCursorPos(p)
            self.sleep(.09)
            if max(abs(a-b) for a,b in zip(api.GetCursorPos(),p))>4: raise Stop('鼠标偏离目标')
        self.check()
        if key=='向下滚动':
            if xy!=(1030,566) or gui.GetAncestor(gui.WindowFromPoint(api.GetCursorPos()),con.GA_ROOT)!=self.hwnd:
                raise Stop('日常列表被遮挡，停止翻页')
            api.mouse_event(con.MOUSEEVENTF_WHEEL,0,0,-240,0)
            return
        if key in ('左键','右键'):
            btn=2 if key=='左键' else 8
            if gui.GetAncestor(gui.WindowFromPoint(api.GetCursorPos()),con.GA_ROOT)!=self.hwnd:
                raise Stop('鼠标不在游戏窗口内')
            try:
                api.mouse_event(btn,0,0)
                self.sleep(hold)
            finally: api.mouse_event(btn*2,0,0)
        else:
            vk={'F2':113,'Esc':27,'Shift':16,'C':67,'E':69,'Q':81,'1':49,'2':50,'3':51,'4':52,'W':87}[key]
            scan=api.MapVirtualKey(vk,0)
            try:
                api.keybd_event(vk,scan,0,0)
                self.sleep(hold)
            finally: api.keybd_event(vk,scan,con.KEYEVENTF_KEYUP,0)

def readimg(file):
    return cv2.imdecode(np.fromfile(str(file),np.uint8),cv2.IMREAD_COLOR)
def saveimg(file,img):
    cv2.imencode('.png',img)[1].tofile(str(file))


def elevated(hwnd):
    import win32security as sec
    pid=win32process.GetWindowThreadProcessId(hwnd)[1]
    try:
        p=api.OpenProcess(0x1000,False,pid)
        token=sec.OpenProcessToken(p,8)
        return bool(sec.GetTokenInformation(token,sec.TokenElevation))
    except api.error: return None

def permission_issue(hwnd):
    admin=elevated(hwnd)
    if admin is None:
        return '无法确认游戏窗口权限，已停止输入。可用预览检查画面。'
    if admin and not ct.windll.shell32.IsUserAnAdmin():
        return '游戏是管理员权限，助手是普通权限。未执行任务。请关闭助手并核对使用说明。'
    return ''

def open_game_window():
    found=[]
    def visit(hwnd,result):
        if matches(hwnd):
            result.append(hwnd)
        return True
    gui.EnumWindows(visit,found)
    return found[0] if len(found)==1 else None
