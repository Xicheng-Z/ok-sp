"""A worker can run bounded game tasks. The main GUI stays unelevated."""
import sys,json,time,threading,subprocess,re,uuid
from pathlib import Path
from atlas_store import WORLD,DATA,ROOT,Atlas,write_json
from session_start import game,Instance
from client import ct,api,con,gui,Stop,down

STATE=DATA/'任务摘要.json'
CANCEL=DATA/'停止请求.json'
OPS={'puzzle','chests','wolves','requirements','train','daily','claim','fight','inspect','liquid','book','walk','chest','locate'}

def launch(op,ident,points):
    if op not in OPS:raise Stop('不支持的操作')
    from win32com.shell import shell,shellcon
    g=game()
    if g.state!='ready':raise Stop('请展开唯一的白银之城窗口，允许其他窗口遮住游戏')
    if Instance('survey').exists() or Instance('surveyRequest').exists(): raise Stop('另一项后台任务尚未结束')
    elevated=op!='locate' and not ct.windll.shell32.IsUserAnAdmin()
    if elevated and g.admin is None: raise Stop('不能核实游戏权限')
    ticket=uuid.uuid4().hex
    args=['-E','-s',str(ROOT/'atlas_job.py'),op,ident or '-',json.dumps(points,separators=(',',':')),ticket,str(g.pid)]
    exe=str(Path(sys.executable).with_name('pythonw.exe'))
    proc=shell.ShellExecuteEx(fMask=shellcon.SEE_MASK_NOCLOSEPROCESS,lpVerb='runas' if elevated and g.admin else 'open',
        lpFile=exe,lpParameters=subprocess.list2cmdline(args),lpDirectory=str(ROOT),nShow=con.SW_SHOWNORMAL)
    return ticket,proc['hProcess']

def outcome(op,ident,ticket,exc=None):
    # Check durable state even on exceptions between input and receipt.
    if op=='train':
        from growth import TrainingPending,GoalUnmet,training_pending
        if isinstance(exc,TrainingPending) or training_pending(ident):return '待核验'
        if isinstance(exc,GoalUnmet):return '目标未达'
    if op in ('chest','liquid','chests'):
        from atlas_store import progress
        states=progress()
        if op=='chests':
            path=WORLD/'宝箱巡查.json'
            d=json.loads(path.read_text('utf8')) if path.is_file() else {}
            if d.get('pending') or any(states.get(k) in ('待核验','操作待定') for k in d.get('uncertain',[])):
                return '待核验'
            if exc is None and (d.get('ticket')!=ticket or d.get('phase')!='达到目标'):
                return '目标未达'
        elif states.get(ident) in ('待核验','操作待定') or (exc is None and states.get(ident)!='已确认'):
            return '待核验'
    return '停止' if exc is not None else '结束'

def worker(op,ident,encoded,ticket,pid):
    if op not in OPS or not re.fullmatch('[a-f0-9]{32}',ticket):return
    from daily_survey import SurveyCancel
    from today_run import DailyRun
    from atlas_actions import operate
    stop=SurveyCancel()
    done=threading.Event()
    lock=Instance('survey')
    def report(msg,stage='执行中'):
        write_json(STATE,dict(ticket=ticket,op=op,target=ident,stage=stage,result=msg[:160],time=time.strftime('%m-%d %H:%M:%S')))
    def cancelled():
        if CANCEL.exists():
            try:return json.loads(CANCEL.read_text('utf8'))==ticket
            except (ValueError,OSError):return True
        return False
    def watch():
        while not done.wait(.05):
            if cancelled():
                stop.reason='用户停止任务'
                stop.set()
                return
            if stop.observe(down(con.VK_F9),gui.GetForegroundWindow(),g.hwnd):return
    if not lock.claim(False):return
    try:
        report('正在检查游戏窗口')
        g=game()
        if g.state!='ready' or g.pid!=int(pid):raise Stop('游戏发生变化，请重试')
        if op!='locate' and (g.admin is None or (g.admin and not ct.windll.shell32.IsUserAnAdmin())):
            raise Stop('没有得到所需权限')
        at=Atlas()
        points=json.loads(encoded)
        if op=='puzzle':
            from atlas_guide import is_puzzle
            from chest_run import approach_puzzle
            if points!=[] or ident not in at.db or not is_puzzle(at.db[ident]) or not at.db[ident].walkable:
                raise Stop('无效的机关寻路参数')
        elif op=='chests':
            from chest_run import validate,collect
            if ident!='-' or type(points)!=list or len(points)!=2:raise Stop('无效的巡查参数')
            validate(at,*points)
            if not any(m.kind=='宝箱' for m in at.db.values()):raise Stop('当前地图未载入宝箱点位，未操作')
        elif op=='train':
            from party_plan import roster
            if ident not in roster() or not isinstance(points,list) or (len(points)!=1 and not (ident=='厄什栗' and len(points)==2 and points[0]==41 and points[1] is True)) or type(points[0])!=int or not 1<=points[0]<=99:
                raise Stop('必须提供合法角色和目标等级')
        elif op in ('book','locate','inspect','wolves','requirements','daily','claim','fight'):
            if ident!='-' or points!=[]:raise Stop('参数不正确')
        elif op=='walk':at.resolve_walk(ident)
        elif ident not in at.db:raise Stop('未找到地图编号')
        def action(c):
            if c.pid!=g.pid or c.hwnd!=g.hwnd: raise Stop('窗口已变化')
            if op=='puzzle':return approach_puzzle(c,at,at.db[ident],ticket)
            if op=='chests':return collect(c,at,*points,ticket=ticket)
            if op in ('inspect','wolves','requirements','train','daily','claim','fight'):
                from growth import begin_idle,inspect
                if op not in ('train','wolves'):begin_idle(c)
                else:c.begin()
                if op=='inspect':return inspect(c)
                if op=='wolves':
                    from growth import wolf_source
                    return wolf_source(c)
                if op=='requirements':
                    from growth import requirements
                    return requirements(c)
                if op=='train':
                    from growth import check_training,train
                    check_training(ident,points[0])
                    if ident=='厄什栗' and points[0]==41:
                        from ash_flow import run
                        return run(c,ident,points[0],allow_blue=len(points)==2)
                    return train(c,ident,points[0])
                from game_tasks import fight,daily
                return fight(c) if op=='fight' else daily(c,op=='claim')
            if op!='locate':c.begin()
            return operate(c,op,at,ident,points)
        if op in ('train','wolves','chests','puzzle'):
            from resumable import run_resumable,TaskReader
            result=run_resumable(g,cancelled,report,action,TaskReader,timeout=1800 if op=='chests' else 480 if op=='puzzle' else 960 if op=='train' else 160)
        else:
            if cancelled():raise Stop('任务已取消')
            if stop.observe(down(con.VK_F9),gui.GetForegroundWindow(),g.hwnd):raise Stop(stop.reason)
            threading.Thread(target=watch,daemon=True).start()
            with DailyRun(stop,report,timeout=150) as c:result=action(c)
        report(result,outcome(op,ident,ticket))
    except Exception as exc:
        try:stage=outcome(op,ident,ticket,exc)
        except Exception:stage='停止'
        report(str(exc) or type(exc).__name__,stage)
    finally:
        done.set()
        lock.close()

if __name__=='__main__' and len(sys.argv)==6:
    worker(*sys.argv[1:])
