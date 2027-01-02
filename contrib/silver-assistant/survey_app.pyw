"""One explicit background survey. No persistent worker, no hooks, no arbitrary inputs."""
import sys,time,threading,traceback,subprocess
from pathlib import Path
from session_start import game,Instance,relay_survey,wait_for_survey,open_survey_panel
from client import api,ct,con,ROOT,Stop,down,gui
from daily_survey import Survey,SurveyCancel,run

def log(s):
    stamp=time.strftime('%Y-%m-%d %H:%M:%S')
    with (ROOT/'后台记录.txt').open('a',encoding='utf8') as f:
        f.write(f'{stamp}  巡检  {s}\n')

def main():
    if '--check' in sys.argv:
        print('Survey entry OK')
        return
    if set(sys.argv[1:])-{'--once','--position','--tabs','--compat','--daily-once'}: return
    daily='--daily-once' in sys.argv
    compat='--compat' in sys.argv
    tabs='--tabs' in sys.argv or compat
    position='--position' in sys.argv
    consent='--once' in sys.argv
    if sum((tabs,position,daily))>1:return
    if not consent and not position:
        if not daily and not tabs and (relay_survey(log) or open_survey_panel(log)):return
        waiting=Instance('surveyWait')
        if not waiting.claim(False):return
        try:
            if Instance('survey').exists() or Instance('surveyRequest').exists():
                log('已有后台任务或待确认请求，未重复执行')
                return
            def background(g):
                front=gui.GetForegroundWindow()
                return bool(front and front!=g.hwnd)
            g=wait_for_survey(log,lambda:down(con.VK_F9),background)
            if g is None:return
        finally: waiting.close()
    else:g=game()
    if g.state!='ready':
        log('请保持唯一游戏窗口展开，不会重新拉起游戏')
        return
    if g.admin is None or not gui.GetForegroundWindow() or gui.GetForegroundWindow()==g.hwnd:
        log('权限或后台状态无法确认，已停止')
        return
    if g.admin and not ct.windll.shell32.IsUserAnAdmin():
        if consent:
            log('未获得所需权限，结束')
            return
        pending=Instance('surveyRequest')
        if not pending.claim(False):return
        try:
            log('本次独立检查需通过 Windows 权限确认，未获准不会启动')
            path=Path(__file__).resolve()
            params=subprocess.list2cmdline(['-E','-s',str(path),'--once']+(['--daily-once'] if daily else ['--position'] if position else ['--compat'] if compat else ['--tabs'] if tabs else []))
            api.ShellExecute(0,'runas',str(Path(sys.executable).with_name('pythonw.exe')),params,str(ROOT),con.SW_SHOWNORMAL)
        except (OSError,api.error):log('未获得授权，已取消，不重试')
        finally:pending.close()
        return
    lock=Instance('survey')
    if not lock.claim(False): return
    log('开始本次日常，F9 停止' if daily else '开始窗口通知对照验证，F9 停止' if compat else '开始后台页签验证，F9 停止' if tabs else '开始坐标分区验证，F9 停止' if position else '开始一次后台巡检，F9 停止')
    cancel=SurveyCancel()
    done=threading.Event()
    def watch():
        while not done.wait(.05):
            if cancel.observe(down(con.VK_F9),gui.GetForegroundWindow(),g.hwnd):return
    t=threading.Thread(target=watch,daemon=True)
    t.start()
    try:
        reader=Survey
        if daily:
            from today_run import DailyRun,execute
            reader=DailyRun
        elif tabs:
            from compat_tabs import CompatCheck,run_compat
            reader=CompatCheck
        elif position:
            from wheel_location import SpatialSurvey,route
            reader=SpatialSurvey
        with reader(cancel,log,timeout=230) as c:
            if c.pid!=g.pid or c.hwnd!=g.hwnd: raise Stop('游戏窗口已变化')
            if daily:log(execute(c))
            elif tabs:log(run_compat(c))
            elif position: log(route(c))
            else: run(c,inspect_only=True)
            log(f'结束，收到 {c.frames.serial} 帧')
    except Stop as exc:log(str(exc))
    finally:
        done.set()
        t.join(1)
        lock.close()
if __name__=='__main__':
    try:main()
    except Exception as exc:
        if '--check' in sys.argv:raise
        log('中断  '+str(exc))
        (ROOT/'巡检错误.log').write_text(traceback.format_exc(),encoding='utf8')
