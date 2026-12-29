"""Game-only Windows Graphics Capture. Never sample the composed desktop."""
import sys
from client import ROOT,Stop,cv2,threading,time,gui,matches,open_game_window,rect,down,con,win32process,permission_issue

class WindowFrames:
    def __init__(self, hwnd, size):
        lib=str(ROOT/'capture_lib')
        if lib not in sys.path: sys.path.append(lib)
        from windows_capture import WindowsCapture
        self.size=size
        self.serial=0
        self.stamp=None
        self.problem=''
        self.image=None
        self.ready=threading.Event()
        self.lock=threading.Lock()
        self.capture=WindowsCapture(window_hwnd=hwnd,cursor_capture=False)
        self.capture.frame_handler=self.receive
        self.capture.closed_handler=self.closed
        self.control=self.capture.start_free_threaded()

    def closed(self):
        self.problem='游戏停止提供窗口画面'
        self.ready.set()

    def receive(self,frame,control):
        try:
            if (frame.width,frame.height)!=self.size:
                raise Stop('后台画面与客户区尺寸不符。请使用 16∶9 无边框模式')
            with self.lock:
                if self.stamp is not None and frame.timespan<=self.stamp: return
                self.stamp=frame.timespan
                self.serial+=1
                if self.image is None:
                    self.image=frame.frame_buffer.copy()
                self.ready.set()
        except Exception as exc:
            self.problem=str(exc)
            self.ready.set()
            control.stop()

    def next(self,check,timeout=3.5):
        deadline=time.monotonic()+timeout
        with self.lock:
            self.image=None
            self.ready.clear()
        while True:
            check()
            if self.problem: raise Stop(self.problem)
            remaining=deadline-time.monotonic()
            if remaining<=0: raise Stop('后台没有新画面，已停止。保持游戏窗口展开，可被遮挡')
            if self.ready.wait(min(.05,remaining)):
                with self.lock:
                    if self.problem: raise Stop(self.problem)
                    image=self.image
                if image is not None: break
        check()
        if time.monotonic()>=deadline:raise Stop('后台没有新画面，已停止。保持游戏窗口展开，可被遮挡')
        if image[::12,::12,:3].std()<3: raise Stop('后台画面全黑或不可读，已停止')
        return cv2.resize(cv2.cvtColor(image,cv2.COLOR_BGRA2BGR),(1920,1080))

    def close(self):
        if self.control is not None:
            control,self.control=self.control,None
            if not control.is_finished(): control.stop()
            self.capture.frame_handler=None
            self.capture.closed_handler=None

class Reader:
    def __init__(self,cancel,log,timeout=150):
        self.cancel,self.log=cancel,log
        self.limit=time.monotonic()+timeout
        self.hwnd=open_game_window()
        if not self.hwnd: raise Stop('需打开唯一的白银之城窗口，不能最小化。可让其他窗口遮住游戏')
        self.pid=win32process.GetWindowThreadProcessId(self.hwnd)[1]
        self.box=rect(self.hwnd)
        self.size=self.box[2]-self.box[0],self.box[3]-self.box[1]
        self.check()
        self.frames=WindowFrames(self.hwnd,self.size)
    def __enter__(self): return self
    def __exit__(self,*args): self.frames.close()
    def check(self):
        if self.cancel.is_set(): raise Stop(getattr(self.cancel,'reason','') or '后台已停止')
        if down(con.VK_F9): raise Stop('按下 F9，后台已停止')
        if time.monotonic()>self.limit: raise Stop('后台检查超时，已停止')
        front=gui.GetForegroundWindow()
        if not front: raise Stop('无法核实前台窗口，已停止')
        if not matches(self.hwnd) or win32process.GetWindowThreadProcessId(self.hwnd)[1]!=self.pid or rect(self.hwnd)!=self.box:
            raise Stop('游戏已最小化、移动、关闭或重启，停止后台任务')
        if win32process.GetWindowThreadProcessId(front)[1]==self.pid:
            raise Stop('游戏处于前台，后台模式已停止。请在其他窗口使用时运行')
    def sleep(self,sec):
        end=time.monotonic()+sec
        while True:
            self.check()
            left=end-time.monotonic()
            if left<=0: return
            self.cancel.wait(min(left,.055))
    def grab(self,timeout=3.5): return self.frames.next(self.check,timeout)

def diagnose(log=print):
    from tasks import daily_preview
    with Reader(threading.Event(),log,30) as c:
        a=c.grab()
        c.sleep(.5)
        b=c.grab()
        log(f'后台取帧成功 {c.size}，收到 {c.frames.serial} 帧。')
        log('画面发生变化' if (a!=b).any() else '画面内容相同')
        msg,point=daily_preview(b)
        c.check()
        log(msg)
        log(permission_issue(c.hwnd) or '窗口权限检查通过')
if __name__=='__main__':
    try: diagnose()
    except Stop as exc: print(str(exc))
