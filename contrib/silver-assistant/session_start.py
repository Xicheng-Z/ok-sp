"""User initiated, single-session startup for the local TapTap companion."""
from dataclasses import dataclass
from pathlib import Path
import os,sys,time,subprocess,re,secrets
import win32event as evt, win32security as sec
import psutil
from client import (api,ct,gui,con,START,ROOT,GAME_EXE,open_game_window,elevated,win32process)

def identity():
    tok=sec.OpenProcessToken(api.GetCurrentProcess(),con.TOKEN_QUERY)
    sid=sec.GetTokenInformation(tok,sec.TokenUser)[0]
    return sec.ConvertSidToStringSid(sid)
BASE='Local\\SilverPalaceCompanion.'+identity()+'.'

class Instance:
    """Only a wake-up event. No file paths, code, command lines or hardware input."""
    def __init__(self,kind='panel'):
        self.name=BASE+kind
        self.handle=None
    def claim(self,signal=True):
        self.handle=evt.CreateEvent(None,False,False,self.name)
        if api.GetLastError()==183:
            if signal: evt.SetEvent(self.handle)
            self.close()
            return False
        return True
    def attach(self):
        self.handle=evt.OpenEvent(con.SYNCHRONIZE,False,self.name)
    def exists(self):
        try: h=evt.OpenEvent(con.SYNCHRONIZE,False,self.name)
        except api.error as e: return e.winerror==5
        h.Close()
        return True
    def notify(self):
        h=evt.OpenEvent(evt.EVENT_MODIFY_STATE,False,self.name)
        try:evt.SetEvent(h)
        finally:h.Close()
    def take(self):
        return self.handle is not None and evt.WaitForSingleObject(self.handle,0)==evt.WAIT_OBJECT_0
    def close(self):
        if self.handle is not None:
            self.handle.Close()
            self.handle=None

@dataclass(frozen=True)
class Game:
    state:str
    pid:int=0
    hwnd:int=0
    admin:bool|None=None

def game():
    hwnd=open_game_window()
    if hwnd:
        pid=win32process.GetWindowThreadProcessId(hwnd)[1]
        return Game('ready',pid,hwnd,elevated(hwnd))
    # Only the verified client window may receive input. A name match can only
    # inhibit a duplicate launch while the client is loading or minimized.
    try:
        names={(p.info['name'] or '').casefold() for p in psutil.process_iter(['name'])}
    except (OSError,psutil.Error): return Game('unknown')
    if GAME_EXE.name.casefold() in names or 'silverpalaceclient.exe' in names:
        return Game('loading')
    if 'silverpalacelaunchercn.exe' in names: return Game('launcher')
    return Game('absent')

class Link:
    """One TapTap request per explicit launch. Closing a game never restarts it."""
    def __init__(self,log,launch=None,clock=time.monotonic):
        self.log=log
        self.launch=launch if launch is not None else os.startfile
        self.clock=clock
        self.last=-1000
        self.seen=None
        self.pending=None
        self.due=0
        self.last_state=''
        self.skip=False
    def request(self,g,action='read'):
        self.skip=False
        if action not in ('read','test','run','survey'): raise ValueError('unknown mode')
        now=self.clock()
        if g.state=='absent':
            if now-self.last>=180:
                if not GAME_EXE.is_file():
                    self.log('本机客户端路径不存在，没有请求启动')
                    return
                self.last=now
                try: self.launch(START)
                except OSError as e:
                    self.log('TapTap 启动请求失败  '+str(e))
                    return
                self.log('已通过 TapTap 请求一次启动，等待游戏窗口')
            else: self.log('已有启动请求，三分钟内不会重复打开游戏')
        elif g.state=='unknown':
            self.log('无法确认游戏进程，未请求重复启动')
            return
        elif g.state=='launcher':
            self.log('游戏启动器已运行，等待客户端，不重复启动')
        elif g.state=='loading':
            self.log('已检测到游戏进程，等待加载或还原最小化的游戏窗口')
        else: self.log('复用已打开的白银之城，未启动第二份')
        self.pending=action
        self.due=now+180
        self.last_state=''
    def cancel(self,manual=False):
        self.skip=manual
        self.pending=None
        self.due=0
    def step(self,g,background,busy=False):
        if busy:return
        now=self.clock()
        if self.pending and now>=self.due:
            self.log('等待游戏超时，已停止本轮')
            self.cancel()
            self.seen=g.pid or self.seen
            return
        if g.state!='ready':
            if g.state=='absent':self.seen=None
            return
        if g.pid!=self.seen:
            self.seen=g.pid
            if self.skip:
                self.skip=False
                return
            if not self.pending:
                self.pending='read'
                self.due=now+180
                self.log('发现新游戏进程，自动检查一次后台画面')
        if not self.pending:return
        if not background:
            if self.last_state!='front':
                self.log('等待游戏处于后台。不会把游戏切到前台，F9 可取消')
                self.last_state='front'
            return
        action=self.pending
        self.cancel()
        return action

# A probe in 1.7 could click a reward. Never relay the 1.9 tab-only test to that build.
PANEL_SUFFIX='.tabs19'

class Startup:
    """Session-local wakeups, with a one-time handoff after Windows consent."""
    def __init__(self,suffix=PANEL_SUFFIX):
        self.show=Instance('panel'+suffix)
        self.test=Instance('test'+suffix)
        self.survey=Instance('surveyAction'+suffix)
        self.ready=Instance('ready'+suffix)
        self.owner=Instance('owner'+suffix)
    def begin(self,probe=False,survey=False):
        if not self.show.claim(signal=not (probe or survey)):
            if survey:self.survey.notify()
            elif probe:self.test.notify()
            return False
        if not self.test.claim(False) or not self.ready.claim(False) or not self.survey.claim(False):
            self.close()
            return False
        return True
    def handoff(self):
        if not self.owner.claim(False):return False
        self.show.attach()
        self.test.attach()
        self.survey.attach()
        return True
    def close(self):
        for h in (self.show,self.test,self.survey,self.ready,self.owner): h.close()

def relay_start(log):
    # A plain second invocation can request the game without inheriting admin
    # rights from a running, authorized session.
    if ct.windll.shell32.IsUserAnAdmin() or not Instance('owner'+PANEL_SUFFIX).exists(): return
    if game().state!='absent': return
    if not GAME_EXE.is_file(): return
    from time import time
    last=ROOT/'上次启动请求.txt'
    try:
        if last.exists() and time()-last.stat().st_mtime<180: return
        last.write_text(str(int(time())),encoding='ascii')
        os.startfile(START)
        log('普通启动入口已请求 TapTap 打开白银之城')
    except OSError as e: log('联动请求失败  '+str(e))

def open_survey_panel(log):
    # A 1.7 session can stay open. Do not send a survey as an older action.
    if Instance('panel'+PANEL_SUFFIX).exists():return False
    panel=ROOT/'bg_app.pyw'
    exe=Path(sys.executable).with_name('pythonw.exe')
    if not exe.is_file() or not panel.is_file():raise FileNotFoundError('助手文件不完整')
    subprocess.Popen([str(exe),'-E','-s',str(panel),'--survey'],cwd=ROOT,
                     creationflags=subprocess.CREATE_NO_WINDOW)
    log('启动最小化的后台助手，本轮只巡检')
    return True

def relay_survey(log,suffix=PANEL_SUFFIX):
    # A pre-defined survey has no click path, parameters, or executable payload.
    wake=Instance('surveyAction'+suffix)
    if not wake.exists():return False
    try:
        wake.notify()
        relay_start(log)
        log('已转交现有助手进行一次无点击巡检')
    except api.error:
        log('现有助手未接收巡检请求，停止本次任务')
    return True

def wait_for_survey(log,cancelled,background,*,read_game=game,sleep=time.sleep,link=None):
    # Standalone compatibility with a pre-1.8 assistant. Do not launch from
    # an elevated process, start a second client, or retry on cancellation.
    if cancelled():return
    g=read_game()
    if g.state=='absent' and ct.windll.shell32.IsUserAnAdmin():
        log('高权限入口不拉起游戏，未执行巡检')
        return
    controller=link if link is not None else Link(log)
    controller.request(g,'survey')
    while controller.pending:
        if cancelled():
            log('按下 F9，已取消等待')
            return
        if controller.step(g,background(g))=='survey':return g
        if not controller.pending:return
        sleep(.35)
        g=read_game()

def new_ticket():
    return f'{time.monotonic_ns()+20_000_000_000}.{secrets.token_hex(16)}'

def valid_ticket(ticket):
    if not isinstance(ticket,str) or not re.fullmatch(r'[0-9]{1,20}\.[0-9a-f]{32}',ticket):
        return False
    return 0 < int(ticket.split('.')[0])-time.monotonic_ns() <= 20_000_000_000

def request_admin(action,ticket=None):
    """Start only this app through the normal Windows consent UI."""
    if action not in ('test','run','survey'):raise ValueError('unsupported')
    if ticket is None:ticket=new_ticket()
    if not valid_ticket(ticket):raise ValueError('invalid or expired handoff')
    exe=Path(sys.executable).with_name('pythonw.exe')
    script=ROOT/'bg_app.pyw'
    if not exe.is_file() or not script.is_file(): raise FileNotFoundError('助手文件不完整')
    args=subprocess.list2cmdline(['-E','-s',str(script),'--ticket='+ticket,'--approved-'+action])
    return api.ShellExecute(0,'runas',str(exe),args,str(ROOT),con.SW_SHOWNORMAL)
