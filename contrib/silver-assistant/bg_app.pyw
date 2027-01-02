"""Separate entry point for the background-only daily experiment."""
import ctypes as ct
from ctypes import wintypes
import sys, time, queue, threading, traceback
from background import Background,run_daily,Stop,ROOT,permission_issue
from client import open_game_window
import tkinter as tk
from tkinter import ttk

CHECK='--check' in sys.argv
PROBE='--probe' in sys.argv
from bg_pointer import Aligned
from compat_tabs import CompatCheck,run_compat as mouse_probe
from client import down,con,gui,api
from session_start import Startup,Link,game,request_admin,relay_start,Instance,new_ticket,valid_ticket
from daily_survey import Survey,SurveyCancel,run as inspect_daily
APPROVED=next((mode for mode in ('test','run','survey') if '--approved-'+mode in sys.argv),None)
TICKET=next((arg[9:] for arg in sys.argv if arg.startswith('--ticket=')),None)
SURVEY=APPROVED=='survey' or (APPROVED is None and '--survey' in sys.argv)
PROBE=(PROBE or APPROVED=='test') and not SURVEY
ADMIN=bool(ct.windll.shell32.IsUserAnAdmin())

class Handoff:
    """A new window may only act after the requesting window grants this round."""
    def __init__(self,mode,target,ticket=None):
        self.child=ticket is not None
        self.ticket=ticket if self.child else new_ticket()
        if not valid_ticket(self.ticket):raise Stop('本次授权已失效')
        self.mode,self.target=mode,target
        tag=f'handoff.{self.ticket}.{mode}.{target.pid}.{target.hwnd}'
        self.ready=Instance(tag+'.ready')
        self.grant=Instance(tag+'.grant')
        self.registered=False
        self.clean=False
        self.finish=threading.Event()
        self.watching=threading.Event()
        self.thread=None

    def _watch_f9(self):
        # Queue even a short tap while ShellExecute or Tk blocks the UI thread.
        user=ct.windll.user32
        try:
            self.registered=user.RegisterHotKey(None,1,0,con.VK_F9)
            if not self.registered:return
            self.watching.set()
            msg=wintypes.MSG()
            while True:
                done=self.finish.wait(.01)
                if user.PeekMessageW(ct.byref(msg),None,con.WM_HOTKEY,con.WM_HOTKEY,con.PM_REMOVE):
                    return
                if done:break
        finally:
            if self.registered:user.UnregisterHotKey(None,1)
            self.watching.set()
        self.clean=True  # Registered, no queued F9, and shut down on request.

    def begin(self):
        if self.child:
            self.grant.attach()
            self.ready.notify()
            return
        if not self.ready.claim(False) or not self.grant.claim(False):
            raise Stop('授权轮次冲突')
        self.thread=threading.Thread(target=self._watch_f9,daemon=True)
        self.thread.start()
        if not self.watching.wait(1) or not self.registered or not self.thread.is_alive() or down(con.VK_F9):
            raise Stop('无法确保 F9 停止，已取消本次授权')
        request_admin(self.mode,self.ticket)

    def step(self,cancelled):
        if not valid_ticket(self.ticket) or down(con.VK_F9):
            raise Stop('已停止或授权超时')
        if self.child:
            # The parent closes ready after setting grant, or without it on cancel.
            waiting=self.ready.exists()
            if not self.grant.take():
                if not waiting:raise Stop('发起端已关闭或取消')
                return False
        else:
            if not self.thread.is_alive():raise Stop('F9 停止或监听中断')
            if not self.ready.take():return False
        fg=gui.GetForegroundWindow()
        if game()!=self.target or not fg or fg==self.target.hwnd:
            raise Stop('游戏或焦点变化，已取消授权')
        if not self.child:
            self.finish.set()
            self.thread.join(.3)
            if not self.clean:raise Stop('F9 停止或监听中断')
        if cancelled() or not valid_ticket(self.ticket) or down(con.VK_F9):raise Stop('已停止或授权超时')
        if not self.child:self.grant.notify()
        return True

    def close(self):
        self.finish.set()
        self.ready.close()
        self.grant.close()
        if self.thread and self.thread.is_alive():self.thread.join(.3)

def write_log(s):
    if CHECK: return
    try:
        file=ROOT/'后台记录.txt'
        if file.exists() and file.stat().st_size>512000: file.replace(ROOT/'上次后台记录.txt')
        with file.open('a',encoding='utf8') as stream:
            stream.write(time.strftime('%Y-%m-%d %H:%M:%S  ')+s+'\n')
    except OSError: pass

class Panel:
    def __init__(self,root,session):
        self.session=session
        self.link=Link(self.line)
        self.authorizing=None
        self.next_scan=time.monotonic()+2
        self.last_probe=-100
        self.root=root
        self.q=queue.Queue()
        self.cancel=SurveyCancel()
        self.busy=False
        self.closing=False
        self.timer=None
        root.title('银城助手  ·  后台日常  1.9')
        root.configure(bg='#f4f5f2')
        root.option_add('*Font',('Microsoft YaHei UI',10))
        root.resizable(True,True)
        root.minsize(740,450)
        if (SURVEY or PROBE) and not CHECK:root.state('iconic')
        top=tk.Frame(root,bg='#112437',padx=22,pady=16)
        top.pack(fill='x')
        tk.Label(top,text='城中漫游   /   后台日常',fg='#f0d395',bg='#112437',
                 font=('Microsoft YaHei UI',14,'bold')).pack(side='left')
        self.state=tk.StringVar(value='就绪')
        tk.Label(top,textvariable=self.state,bg='#112437',fg='white').pack(side='right')
        area=tk.Frame(root,bg='#f4f5f2',padx=20,pady=16)
        area.pack(expand=True)
        tk.Label(area,text='后台左键验证' if PROBE else '日常巡检与奖励',bg='#f4f5f2',fg='#132a43',
                 font=('Microsoft YaHei UI',16,'bold')).pack(anchor='w',pady=(0,8))
        for s in ['游戏保持展开，停在探索或城中漫游。巡检只翻看任务，结果保存在「日常巡检.txt」。',
                  '验证只切换页签。鼠标停在挡住游戏的其他窗口上，移开鼠标或按 F9 可停止点击。']:
            tk.Label(area,text=s,bg='#f4f5f2',fg='#223b50').pack(anchor='w',pady=1)
        bar=tk.Frame(area,bg='#f4f5f2')
        bar.pack(fill='x',pady=12)
        self.test=ttk.Button(bar,text='联动启动 / 检测',command=lambda:self.request('read'))
        self.test.pack(side='left')
        self.inspect=ttk.Button(bar,text='巡检一轮',command=lambda:self.request('survey'))
        self.inspect.pack(side='left',padx=(6,0))
        self.probe=ttk.Button(bar,text='验证后台左键',command=lambda:self.request('test'))
        self.probe.pack(side='left',padx=6)
        self.go=tk.Button(bar,text='后台领取一轮',bg='#116458',fg='white',relief='flat',padx=22,pady=5,
                          command=lambda:self.request('run'))
        self.go.pack(side='right')
        self.stop=ttk.Button(bar,text='停止  F9',state='disabled',command=self.stop_now)
        self.stop.pack(side='right',padx=8)
        self.out=tk.Text(area,width=64,height=9,padx=10,pady=8,wrap='word',
                         font=('Microsoft YaHei UI',9),state='disabled',bg='white',fg='#162d42',relief='flat')
        self.out.pack(fill='x')
        tk.Label(area,text='实验功能   ·   未确认响应会停手   ·   自动操作可能影响游戏账号',
                 font=('Microsoft YaHei UI',9),bg='#f4f5f2',fg='#536677').pack(anchor='w',pady=(8,0))
        self.line('后台版 1.9 已启动，最小化可保留会话，关闭窗口即退出。')
        self.line('当前权限  '+('管理员' if ADMIN else '普通用户'))
        if not CHECK:
            if APPROVED:
                self.state.set('等待原窗口确认')
                self.stop.configure(state='normal')
                self.authorizing=Handoff(APPROVED,game(),TICKET)
                try:self.authorizing.begin()
                except Exception:
                    self.end_handoff()
                    raise
            else:
                self.timer=root.after(300,lambda:self.request('survey' if SURVEY else 'test' if PROBE else 'read'))
        root.protocol('WM_DELETE_WINDOW',self.close)
        root.after(80,self.poll)
    def line(self,s):
        write_log(s)
        self.out.configure(state='normal')
        self.out.insert('end',time.strftime('%H:%M:%S   ')+s+'\n')
        self.out.see('end')
        self.out.configure(state='disabled')
    def request(self,action):
        if self.busy or self.closing or self.authorizing: return
        if action=='test' and time.monotonic()-self.last_probe<20:
            self.line('测试间隔过短，未重复点击')
            return
        self.no_timer()
        self.link.cancel()
        g=game()
        if g.state=='absent' and ADMIN:
            self.line('等待普通入口通过 TapTap 启动游戏，避免用高权限启动游戏')
            from session_start import Game
            g=Game('loading')
        self.link.request(g,action)
        if self.link.pending:
            self.state.set('等待后台游戏')
            self.stop.configure(state='normal')
            self.next_scan=0

    def stop_now(self,reason='点击停止，后台已停止'):
        self.no_timer()
        self.link.cancel(manual=True)
        self.cancel.reason=reason
        self.cancel.set()
        if self.authorizing:
            child=self.authorizing.child
            self.end_handoff()
            self.line(reason)
            if child:
                self.close()
                return
        if not self.busy:
            self.state.set('已停止')
            self.stop.configure(state='disabled')
            self.line('已取消本轮，等待下次请求')

    def ready(self,mode,g):
        if mode!='read':
            if g.admin is None:
                self.line('无法核实游戏权限，改为只读检查')
                mode='read'
            elif g.admin and not ADMIN:
                self.line('游戏需要管理员权限。由 Windows 请求确认本次会话。')
                self.state.set('等待 Windows 确认')
                try:
                    self.cancel.clear()
                    self.authorizing=Handoff(mode,g)
                    self.authorizing.begin()
                except (OSError,api.error,Stop,ValueError) as e:
                    self.end_handoff()
                    self.line(str(e) if isinstance(e,Stop) else '没有获得管理员权限，保留只读助手，本轮未发送输入。')
                    self.state.set('只读就绪')
                    self.stop.configure(state='disabled')
                return
        if mode=='test':
            self.last_probe=time.monotonic()
            self.line('仅测试历练和城中漫游之间切换，未确认就停手，不点奖励。')
            self.state.set('准备测试')
            self.timer=self.root.after(2400,lambda:self.start(False,True,target=g))
        else:
            self.start(mode=='read',surveying=(mode=='survey'),target=g)

    def end_handoff(self):
        if self.authorizing:
            self.authorizing.close()
            self.authorizing=None

    def check_session(self):
        auth=self.authorizing
        if auth:
            try:
                if self.closing or self.cancel.is_set():raise Stop('已取消本轮授权')
                if not auth.step(self.cancel.is_set):return
            except Exception as e:
                self.stop_now('授权已取消  '+str(e))
                return
            self.end_handoff()
            if auth.child:
                self.link.seen=auth.target.pid
                self.ready(auth.mode,auth.target)
            else:
                self.line('已交给获准的助手，本次会话可重复使用')
                self.close()
            return
        show=self.session.show.take()
        test=self.session.test.take()
        survey=self.session.survey.take()
        if survey:
            if self.busy or self.timer or self.link.pending:
                self.line('已有任务在执行，本轮不再启动巡检')
            else:
                self.line('复用当前助手会话，开始一次无点击巡检')
                self.request('survey')
        elif show or test:
            if self.busy or self.timer or (self.link.pending and not test):
                self.line('已有任务在执行，重复启动已合并')
            else:
                self.line('复用当前助手会话')
                if not test and self.root.state()=='iconic':self.root.deiconify()
                self.request('test' if test else 'read')
        if not self.busy and not self.timer and time.monotonic()>=self.next_scan:
            self.next_scan=time.monotonic()+(1 if self.link.pending else 4)
            g=game()
            waiting=bool(self.link.pending)
            fg=gui.GetForegroundWindow()
            mode=self.link.step(g,bool(fg and fg!=g.hwnd))
            if mode:self.ready(mode,g)
            elif waiting and not self.link.pending:
                self.state.set('等待结束')
                self.stop.configure(state='disabled')

    def no_timer(self):
        if self.timer:
            self.root.after_cancel(self.timer)
            self.timer=None
    def start(self,preview,testing=False,surveying=False,target=None):
        self.no_timer()
        if self.busy or self.closing: return
        self.busy=True
        self.cancel.clear()
        self.go.configure(state='disabled')
        self.test.configure(state='disabled')
        self.probe.configure(state='disabled')
        self.inspect.configure(state='disabled')
        self.stop.configure(state='normal')
        self.state.set('巡检中' if surveying else '定位测试' if testing else '检测中' if preview else '执行中')
        self.line('开始一次后台巡检，不点击、不领取' if surveying else '开始鼠标定位测试' if testing else '正在检测后台画面' if preview else '开始一轮后台日常')
        threading.Thread(target=self.worker,args=(preview,testing,surveying,target),daemon=False).start()
    def worker(self,preview,testing,surveying=False,target=None):
        lock=Instance('survey')
        try:
            if not lock.claim(False):raise Stop('已有后台任务运行，未发送操作')
            with (Survey if surveying else Aligned if preview and not testing else CompatCheck)(self.cancel,self.q.put,timeout=230 if surveying else 150) as c:
                try:
                    if target and (c.pid,c.hwnd)!=(target.pid,target.hwnd):
                        raise Stop('游戏窗口已变化，未发送操作')
                    if surveying:
                        inspect_daily(c,inspect_only=True)
                    else:self.q.put(mouse_probe(c) if testing else run_daily(c,preview))
                finally: self.q.put(f'收到 {c.frames.serial} 帧游戏画面')
        except Stop as e: self.q.put(str(e))
        except Exception as e:
            self.q.put('后台任务中止  '+str(e))
            try: (ROOT/'后台错误.log').write_text(traceback.format_exc(),encoding='utf8')
            except OSError: pass
        finally:
            lock.close()
            self.q.put(None)
    def poll(self):
        if not CHECK and not self.closing:
            if (self.timer or self.busy or self.link.pending or self.authorizing) and down(con.VK_F9):
                if not self.cancel.is_set() or not self.busy: self.stop_now('按下 F9，后台已停止')
            try:
                if not self.closing:self.check_session()
            except Exception as e:
                self.link.cancel(True)
                self.next_scan=time.monotonic()+15
                self.line('联动检查失败  '+str(e))
        while not self.q.empty():
            s=self.q.get_nowait()
            if s is not None: self.line(s)
            else:
                self.busy=False
                self.go.configure(state='normal')
                self.test.configure(state='normal')
                self.probe.configure(state='normal')
                self.inspect.configure(state='normal')
                self.stop.configure(state='disabled')
                self.state.set('已结束')
        if self.closing and not self.busy: self.root.destroy()
        else: self.root.after(80,self.poll)
    def close(self):
        self.end_handoff()
        self.no_timer()
        self.cancel.set()
        self.closing=True
        self.root.withdraw()

def main():
    session=Startup()
    try:
        if not CHECK:
            if APPROVED:
                if not ADMIN or not valid_ticket(TICKET) or not session.handoff():return
            elif not session.begin(PROBE,SURVEY):
                relay_start(write_log)
                write_log('已向现有会话发送'+('巡检' if SURVEY else '鼠标测试' if PROBE else '打开')+'请求')
                return
        root=tk.Tk()
        if CHECK: root.withdraw()
        panel=Panel(root,session)
        if CHECK:
            root.update_idletasks()
            print('BG GUI OK',root.winfo_reqwidth(),root.winfo_reqheight())
            root.after(30,panel.close)
        root.mainloop()
    finally: session.close()

if __name__=='__main__':
    try:main()
    except Exception as e:
        if CHECK:raise
        write_log('启动失败  '+str(e))
