"""Reversible test of a game window's daily/training tab pair, without desktop input."""
import time
from client import Stop,api,con,gui,cv2,np,down,ct,win32process
from bg_pointer import client_point,BUTTONS,distance
from bg_probe import identify,menu,POPUPS
from background import Background,packed
from daily_survey import Survey,checked
from sequence import guarded
from vision import Page,words,exploring

DAILY='城中漫游'
TRAIN='历练'
TARGET={DAILY:(376,240),TRAIN:(665,240)}

def _thread_state(tid):
    from ctypes import wintypes as wt
    class Info(ct.Structure):
        _fields_=[('size',wt.DWORD),('flags',wt.DWORD),('active',wt.HWND),
                  ('focus',wt.HWND),('capture',wt.HWND),('menu',wt.HWND),
                  ('move',wt.HWND),('caret',wt.HWND),('rc',wt.RECT)]
    info=Info()
    info.size=ct.sizeof(info)
    if not ct.windll.user32.GetGUIThreadInfo(tid,ct.byref(info)):raise Stop('无法确认窗口状态')
    return info

def capture_state(c):
    tid,pid=win32process.GetWindowThreadProcessId(c.hwnd)
    if pid!=c.pid:raise Stop('游戏窗口已更换')
    info=_thread_state(tid)
    return (info.capture==c.hwnd,info.focus==c.hwnd)

def press_evidence(a,b,name=TRAIN):
    # Exclude the pulsing 新 and reward badges.
    x0=TARGET[name][0]-110
    delta=cv2.absdiff(a[203:274,x0:x0+215],b[203:274,x0:x0+215]).max(axis=2)>28
    y,x=np.nonzero(delta)
    if len(x)<200 or x.max()-x.min()<120:return False
    return bool(delta[:,:110].sum()>60 and delta[:,110:].sum()>60 and change(a,b)<6500)

def brightness(a,name):
    x,y=TARGET[name]
    return float(a[y-23:y+23,x-80:x+80].mean())

def marker(a):
    d=brightness(a,DAILY)-brightness(a,TRAIN)
    if d>38:return DAILY
    if d< -38:return TRAIN

def labels(a,p,expected):
    if p is None:raise Stop('已离开菜单')
    guarded(p)
    if p.any(*POPUPS,'关闭弹窗','确认','是否','确定','立即使用','升级材料','退出游戏'):
        raise Stop('出现对话框，停止页签验证')
    if expected==DAILY:menu(p)
    head=p.find(expected,region=(60,56,284,117),minimum=.55)
    if not head:
        head=Page(words(a,(55,22,305,118),1.7)).find(expected,region=(60,56,284,117),minimum=.55)
    if not head or marker(a)!=expected:raise Stop('页面标题与页签高亮未能互相印证')
    for name,(x,y) in TARGET.items():
        if not any(name in w.s and abs(w.x-x)<=48 and abs(w.y-y)<=16 and w.score>=.54 for w in p.items):
            raise Stop('页签文字不完整，未点击')
    if not p.find('希尔伯特旅馆',region=(830,209,1080,270),minimum=.6):
        raise Stop('未核实第三个页签的位置')
    return True

def empty_area(point):
    x,y=point
    return ((545<=x<=1280 and 316<=y<=804) or (70<=x<=1580 and 109<=y<=168)
            or (100<=x<=1600 and 942<=y<=998))

def change(a,b):
    patch=cv2.absdiff(a[302:815,535:1420],b[302:815,535:1420])
    return int((patch.max(axis=2)>35).sum())

def different(a,b):
    d=cv2.absdiff(a[208:271,260:758],b[208:271,260:758])
    return int(np.count_nonzero(d.max(axis=2)>28))

def steady(a,b,expected):
    if marker(b)!=expected or different(a,b)>1800 or change(a,b)>7000:
        raise Stop('页签或内容发生变化，停止操作')

class TabCheck(Survey):
    def point(self,xy):
        return client_point(xy,self.size)
    def guard_pointer(self):
        self.verify()
        if gui.GetForegroundWindow()!=self.front:raise Stop('前台窗口变化，已停止')
        if any(down(k) for k in BUTTONS):raise Stop('检测到实体鼠标按键，停止测试')
        cur=api.GetCursorPos()
        if distance(cur,self.anchor)>3:raise Stop('检测到指针移动，已停止')
        x,y=gui.ScreenToClient(self.hwnd,cur)
        pos=round(x*1920/self.size[0]),round(y*1080/self.size[1])
        if not empty_area(pos):raise Stop('指针对应的游戏区域不是列表空白或边距，未点击')
    def hold(self,seconds):
        until=time.monotonic()+seconds
        while time.monotonic()<until:
            self.guard_pointer()
            time.sleep(max(0,min(.018,until-time.monotonic())))
    def click_tab(self,a,source,dest):
        if (source,dest) not in ((DAILY,TRAIN),(TRAIN,DAILY)):
            raise Stop('只允许在两个已核实的页签之间切换')
        self.guard_pointer()
        x,y=self.point(TARGET[dest])
        lp=packed(x,y)
        if capture_state(self)!=(False,False):
            raise Stop('点击前游戏已有鼠标捕获或焦点，已停止')
        for offset in (-4,0):
            self.guard_pointer()
            Background.post(self,con.WM_MOUSEMOVE,0,packed(x+offset,y))
            self.hold(.06)
        b=self.frames.next(self.check,.65)
        steady(a,b,source)
        self.guard_pointer()
        hidden=gui.WindowFromPoint(gui.ClientToScreen(self.hwnd,(x,y)))!=self.hwnd
        self.log(f'仅测试一次 {source} → {dest}，目标被遮挡 {hidden}')
        self.guard_pointer()
        Background.post(self,con.WM_LBUTTONDOWN,con.MK_LBUTTON,lp)
        try:
            self.hold(.18)
            held=self.frames.next(self.check,.45)
            capture,focus=capture_state(self)
            self.guard_pointer()
        finally:
            Background.post(self,con.WM_LBUTTONUP,0,lp,True)
        self.hold(.20)
        released=capture_state(self)
        feedback=press_evidence(b,held,dest)
        self.log(f'{dest}按压反馈 {feedback}，按住时捕获 {capture}，松开后捕获 {released[0]}')
        if focus or released!=(False,False):raise Stop('游戏焦点或鼠标捕获未恢复，立即停止')
        self.hold(1.15)
        return feedback and capture

def validate_switch(c,source,dest):
    c.guard_pointer()
    a,p=identify(c)
    labels(a,p,source)
    feedback=c.click_tab(a,source,dest)
    c.guard_pointer()
    b,q=identify(c)
    visible=marker(b)
    if visible==source:
        labels(b,q,source)
        steady(a,b,source)
        c.log(f'松开后仍在{source}，内容变化 {change(a,b)} 像素')
        return False,feedback
    if visible!=dest or change(a,b)<15000:
        raise Stop('未能核实新页面，保留画面，不重试')
    labels(b,q,dest)
    c.hold(.28)
    second,page=identify(c)
    labels(second,page,dest)
    c.guard_pointer()
    if change(a,second)<15000:raise Stop('页面未持续切换，已停止')
    return True,feedback

def run_tabs(c):
    c.verify()
    c.front=gui.GetForegroundWindow()
    c.anchor=api.GetCursorPos()
    c.guard_pointer()
    a,p=identify(c)
    if p is None:
        if not exploring(c.grab()):raise Stop('未复核到探索页')
        c.key('F2')
        a,p=checked(c)
    labels(a,p,DAILY)
    c.log('只测历练页签。未切换时停止，不点任务和奖励')
    switched,feedback=validate_switch(c,DAILY,TRAIN)
    if not switched:
        return ('已核实按压和松开，但没有切页' if feedback else '没有确认按压或切页')+'，已停止'
    c.log('已确认进入历练，复核后返回城中漫游')
    back,_=validate_switch(c,TRAIN,DAILY)
    if not back:return '单向切换有效，返回未确认，停止'
    return '已核实后台左键双向切换，已回到城中漫游'
