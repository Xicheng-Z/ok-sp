"""Restart from a verified game frame after a temporary input interruption."""
import time,threading
from client import Stop,gui,con,down
from daily_survey import SurveyCancel
from session_start import game

# None of these messages denotes a game decision. Unknown errors fail closed.
TRANSIENT=('前台窗口','游戏切到前台','游戏处于前台','游戏已处于前台','真实前台或输入焦点','前台或键盘焦点',
           '指针移动或实体鼠标','指针位置未重合','窗口遮挡发生变化','窗口遮挡已改变','后台没有新画面','检测到修饰键','指针下方的窗口','桌面指针','焦点变化','前台焦点','键盘焦点','指针或遮挡窗口不稳定',
           '未找到稳定的后台操作时段','当前键盘焦点','没有可用的前台窗口','无法核实前台','游戏窗口已最小化')
def recoverable(exc):
    message=str(exc)
    return isinstance(exc,Stop) and not any(t in message for t in ('F9','用户停止','复位失败','未恢复','恢复失败','目标窗口变化','撤销','取消任务')) and any(t in message for t in TRANSIENT)

def run_resumable(g,cancelled,log,work,reader,*,timeout=900,max_restarts=42):
    # A separate event ties F9 and explicit stop to the whole run, even between attempts.
    end=time.monotonic()+timeout
    killed=threading.Event()
    done=threading.Event()
    active=[None]
    def watch():
        while not done.wait(.045):
            should_stop=down(con.VK_F9) or cancelled()
            if should_stop:killed.set()
            s=active[0]
            if s is not None:
                if killed.is_set():
                    s.reason='用户停止任务或按下 F9'
                    s.set()
                else:s.observe(False,gui.GetForegroundWindow(),g.hwnd)
    thread=threading.Thread(target=watch,daemon=True)
    thread.start()
    try:
        restarts=0
        waiting=False
        while time.monotonic()<end:
            if killed.is_set() or cancelled() or down(con.VK_F9):raise Stop('用户停止任务或按下 F9')
            front=gui.GetForegroundWindow()
            if not gui.IsWindow(g.hwnd):raise Stop('原游戏窗口关闭，保存进度。本次未重新启动游戏')
            if not front or front==g.hwnd or gui.IsIconic(g.hwnd):
                if not waiting:log('游戏在前台或窗口暂不可用，等待恢复后台。按 F9 彻底停止')
                waiting=True
                killed.wait(.45)
                continue
            current=game()
            if current.pid!=g.pid or current.hwnd!=g.hwnd:raise Stop('游戏实例已变化，未向新进程发送动作')
            event=SurveyCancel()
            active[0]=event
            try:
                with reader(event,log,timeout=max(1,end-time.monotonic())) as c:
                    if c.pid!=g.pid or c.hwnd!=g.hwnd:raise Stop('游戏窗口变化')
                    if not waiting:log('核实后台窗口，等候鼠标稳定')
                    waiting=False
                    return work(c)
            except Stop as e:
                if not recoverable(e) or killed.is_set() or cancelled():raise
                restarts+=1
                if restarts>max_restarts:raise Stop('反复中断，已保留任务记录') from e
                log('已暂停，稳定后重新读图。'+str(e)[:48])
                waiting=True
                killed.wait(.65)
            finally:active[0]=None
        raise Stop('本轮等待超时，进度已留在本机')
    finally:
        done.set()
        thread.join(1)

from today_run import DailyRun
from compat_tabs import CompatCheck
from client import api
from vision import words,Page,same_spot
class TaskReader(DailyRun):
    """Only aligned menu clicks depend on desktop pointer position.
    Scene input is sent to the original game HWND, with no global device events.
    """
    aligning=False
    def begin(self):
        # Initial input wait is performed at the point of use.
        self.verify()
    def guard_pointer(self):
        if self.aligning or self.placement:
            super().guard_pointer()
        else:
            self.verify()
    def _anchor(self):
        deadline=time.monotonic()+20
        last=None
        while time.monotonic()<deadline:
            self.check()
            pt=api.GetCursorPos()
            key=pt,gui.GetForegroundWindow(),gui.WindowFromPoint(pt)
            if key!=last or key[-1] in (0,self.hwnd) or any(down(n) for n in (1,2,4,16,17,18)):
                start=time.monotonic()
                last=key
            elif time.monotonic()-start>.39:
                return CompatCheck.begin(self)
            self.sleep(.07)
        raise Stop('指针或遮挡窗口不稳定，暂停点击')
    def press_ui(self,a,xy,name,check=None):
        self.aligning=True
        try:
            self._anchor()
            # A long background pause invalidates a previous decision, even if the button stayed still.
            b=self.grab()
            if not same_spot(a,b,xy,60,21):raise Stop('按钮外观不够稳定，未点击'+name)
            if check:check(b)
            return super().press_ui(b,xy,name,check)
        finally:self.aligning=False
    def hold(self,seconds):
        if self.placement or (self.aligning and seconds<.95):return super().hold(seconds)
        return self.sleep(seconds)

    on_commit=None
    def tracked(self,before,action):
        if self.on_commit:raise Stop('已有待确认的操作')
        self.on_commit=before
        try:return action()
        finally:self.on_commit=None
    def post(self,msg,wp,lp,release=False):
        if msg==con.WM_LBUTTONDOWN and self.on_commit:
            self.guard_pointer()
            before=self.on_commit
            self.on_commit=None
            before()
        return super().post(msg,wp,lp,release)
