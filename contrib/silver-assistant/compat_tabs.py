"""Background menu clicks. Compare the public MaaFramework Win32 message sequence.
Independent implementation. No desktop pointer movement, input blocking or hooks.
References and test cases are recorded in the local background-click report.
"""
from contextlib import contextmanager
from client import Stop,gui,api,con,down,win32process
from tab_check import (TabCheck,checked,labels,capture_state,_thread_state,identify,exploring,
                       DAILY,TRAIN,TARGET,steady,press_evidence,validate_switch,BUTTONS)
from background import packed
from bg_pointer import same_game,unchanged,stable,menu,is_gift
from menu_shield import align

def foreground_state():
    current=gui.GetForegroundWindow()
    status=_thread_state(0)
    # A successful query can legitimately report no focused child (e.g. the
    # taskbar). Keep that exact value in the snapshot; any change still stops.
    if not current or status.active!=current:raise Stop('当前键盘焦点无法核实')
    return current,status.focus

class CompatCheck(TabCheck):
    placement=None
    stop_at_popup=True
    owner=None
    def begin(self):
        self.verify()
        self.owner=foreground_state()
        if self.owner[1] is None:
            self.sleep(.3)
            if foreground_state()!=self.owner:raise Stop('前台焦点仍在变化，停止验证')
            self.log('已核实前台稳定且无焦点控件，若焦点变化将立即停止')
        self.front=self.owner[0]
        if any(win32process.GetWindowThreadProcessId(h)[1]==self.pid for h in self.owner if h):
            raise Stop('真实前台或输入焦点属于游戏，停止验证')
        self.anchor=api.GetCursorPos()
        self.over=gui.WindowFromPoint(self.anchor)
        if not self.over or win32process.GetWindowThreadProcessId(self.over)[1]==self.pid:raise Stop('要求桌面指针位于遮挡游戏的窗口上')
        self.guard_pointer()
    def guard_pointer(self):
        self.verify()
        if foreground_state()!=self.owner:raise Stop('检测到前台或键盘焦点变化，已停止')
        if api.GetCursorPos()!=self.anchor or any(down(k) for k in BUTTONS):
            raise Stop('指针移动或实体鼠标按下，已停止')
        if gui.WindowFromPoint(self.anchor)!=self.over:raise Stop('指针下方的窗口已变化')
        if self.placement:self.placement()
        if any(down(k) for k in (con.VK_MENU,con.VK_SHIFT,con.VK_CONTROL)):
            raise Stop('检测到修饰键，已停止')
    def notify_menu(self,active):
        if active:self.guard_pointer()
        if not same_game(self):raise Stop('游戏已退出，取消窗口通知')
        front=gui.GetForegroundWindow()
        if front and win32process.GetWindowThreadProcessId(front)[1]==self.pid:
            raise Stop('游戏已处于前台，停止后台通知')
        try:
            ok,_=gui.SendMessageTimeout(self.hwnd,con.WM_ACTIVATE,con.WA_ACTIVE if active else con.WA_INACTIVE,
                                       0,con.SMTO_ABORTIFHUNG|con.SMTO_BLOCK|0x20,450)
        except gui.error as exc:raise Stop('游戏未接收窗口通知') from exc
        if not ok:raise Stop('游戏窗口通知超时')
    @contextmanager
    def interval(self):
        self.guard_pointer()
        if capture_state(self)[0]:raise Stop('游戏已有鼠标捕获，停止验证')
        try:
            self.notify_menu(True)
            self.hold(.05)
            yield
        finally:
            if same_game(self) and gui.GetForegroundWindow()!=self.hwnd:
                self.notify_menu(False)
        self.hold(.18)
        state=capture_state(self)
        self.log('已核实前台、键盘焦点及桌面指针位置未变')
        if state[0]:raise Stop('游戏还在捕获鼠标，未继续')
    def click_tab(self,a,source,dest):
        if (source,dest) not in ((DAILY,TRAIN),(TRAIN,DAILY)):raise Stop('只允许校验相邻页签')
        self.guard_pointer()
        return self._click(a,TARGET[dest],dest,lambda b:steady(a,b,source))

    def align_reward(self,a,p,w):
        # Called only by the explicitly chosen reward pass, never the tab test.
        menu(p)
        if not (is_gift(w) or w.s=='领取') or p.daily_button(a)!=w:
            raise Stop('未核实免费领取目标')
        if self.owner is None:self.begin()
        self.guard_pointer()
        fresh=stable(self,a,p)
        unchanged(a,fresh,p,w)
        self._click(a,w.point,w.s,lambda b:unchanged(a,b,p,w))

    def _click(self,a,point,name,validate):
        self.guard_pointer()
        x,y=self.point(point)
        lp=packed(x,y)
        with self.interval(),align(self,a,point):
            self.post(con.WM_MOUSEMOVE,con.MK_LBUTTON,lp)
            self.hold(.012)
            b=self.frames.next(self.check,.5)
            validate(b)
            self.guard_pointer()
            if gui.WindowFromPoint(gui.ClientToScreen(self.hwnd,(x,y)))==self.hwnd:
                raise Stop('目标未被遮挡，未点击')
            self.log(f'目标已遮挡并对齐，向后台游戏发送一次左键「{name}」')
            self.guard_pointer()
            self.post(con.WM_LBUTTONDOWN,con.MK_LBUTTON,lp)
            try:
                self.hold(.095)
                held=self.frames.next(self.check,.5)
                captured,_=capture_state(self)
            finally:
                self.post(con.WM_LBUTTONUP,0,lp,True)
            self.hold(.28)
            pressed=press_evidence(b,held,name) if name in TARGET else False
            if capture_state(self)[0]:raise Stop('捕获未解除，停止测试')
            self.log(f'按住时捕获 {captured}，松开后捕获已解除，继续核实画面')
        self.hold(1.0)
        return captured and pressed

def run_compat(c):
    c.verify()
    a,p=identify(c)
    if p is None:
        if not exploring(c.grab()):raise Stop('探索页已变化')
        c.key('F2')
        a,p=checked(c)
    labels(a,p,DAILY)
    c.begin()
    c.log('只验证城中漫游与历练页签，不点任务或奖励')
    switched,_=validate_switch(c,DAILY,TRAIN)
    if not switched:return '未能切页，未重复操作'
    c.log('已确认切到历练，复核后返回')
    back,_=validate_switch(c,TRAIN,DAILY)
    if back:return '已核实后台双向切页，返回城中漫游'
    return '只完成了一次切换，返回未确认'
