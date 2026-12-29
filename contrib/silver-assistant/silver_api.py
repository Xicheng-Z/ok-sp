"""Local Python task queue. No open network socket on import."""
import copy,json,threading,time,math
from dataclasses import asdict
from atlas_store import Atlas,WORLD,DATA,progress,write_json,SIMPLE
from party_plan import roster,plans,manual,explain,MODES,validate
from atlas_job import launch,STATE,CANCEL,game
from client import Stop
from atlas_actions import path_for,can_hold
import win32event

VERSION='2.3.1'
TASKS={'Status':None,'Map':None,'Team':None,'Locate':'locate','Inspect':'inspect','WolfSource':'wolves','Walk':'walk',
       'Chest':'chest','ChestRun':'chests','Puzzle':'puzzle','Liquid':'liquid','SelectBook':'book','Daily':'daily','Claim':'claim','Fight':'fight','Train':'train'}
UNFINISHED={'待核验':'pending_review','目标未达':'incomplete'}
READ_ONLY={'Status','Map','Team','Locate'}
KEYS={'Map':{'x','y','query','kind','zone','layer','limit','hide_done','route'},
      'Team':{'mode','core','levels','team'},'Walk':{'id','via'},'Chest':{'id','via'},'ChestRun':{'count','ids'},'Puzzle':{'id'},'Liquid':{'id','via'},
      'Train':{'character','max_level','allow_blue'}}
def check(value,why):
    if not value:raise ValueError(why)
def prepare(at,name,p):
    check(isinstance(name,str) and name in TASKS,'未知任务')
    check(isinstance(p,dict),'params 必须为对象')
    allowed=KEYS.get(name,set())|({'commit'} if name not in READ_ONLY else set())
    check(all(k in allowed for k in p),'不支持的参数')
    for k in ('commit','hide_done','route'):
        if k in p:check(type(p[k]) is bool,k+' 必须为布尔值')
    if name=='ChestRun':
        from chest_run import validate as validate_chests
        validate_chests(at,p.get('count',3),p.get('ids',[]))
    if name=='Puzzle':
        from atlas_guide import is_puzzle
        ident=p.get('id')
        check(type(ident)==str and ident in at.db and is_puzzle(at.db[ident]),'需要地图上的解谜点或游戏锁箱编号')
        if p.get('commit'):
            check(at.db[ident].walkable,'仅已核实的地面点支持寻路')
            check(progress().get(ident) not in ('已确认','操作待定','待核验'),'已处理或需要核验')
    if name in ('Walk','Chest','Liquid'):
        ident=p.get('id')
        if name=='Walk' and isinstance(ident,str) and ident.startswith('PIN_'):at.resolve_walk(ident)
        check(type(ident)==str and ident in at.db,'未知点位')
        m=at.db[ident]
        path_for(m,p.get('via',[]))
        check(name!='Chest' or (m.item in SIMPLE and m.walkable),'此点无法用 F 开箱')
        check(name!='Liquid' or can_hold(m),'此点不支持液银试抓')
        check(progress().get(ident) not in ('已确认','操作待定','待核验'),'此点已处理或需要核验')
    if name=='Train':
        who=p.get('character')
        check(isinstance(who,str) and who in roster(),'请指定当前选中的已拥有角色')
        check(type(p.get('max_level'))==int and 1<=p['max_level']<=99,'请指定目标等级')
    if name=='Train' and 'allow_blue' in p:
        check(type(p['allow_blue']) is bool and p['character']=='厄什栗' and p['max_level']==41,'蓝色经验书只适用于厄什栗 41 级任务')
    if name=='Team':
        levels=validate(p['levels']) if 'levels' in p else roster()
        if 'team' in p:
            check(isinstance(p['team'],list) and all(type(x)==str for x in p['team']),'team 需要四个角色名')
            manual(levels,p['team'])
        else:
            check(p.get('mode',MODES[0]) in MODES and p.get('core','不限') in ['不限',*levels],'用途或必带角色不在名单中')
    if name=='Map':
        for k in ('query','kind','zone','layer'):
            if k in p:check(type(p[k]) is str and len(p[k])<=80,'地图筛选参数错误')
        for k in ('x','y'):
            if k in p:check(type(p[k]) in (int,float) and 0<=p[k]<(6144 if k=='x' else 4096),'坐标应在地图内')
        check(('x' in p)==('y' in p),'请同时指定 x 和 y')
        check(type(p.get('limit',10)) is int and 1<=p.get('limit',10)<=100,'每页 1 到 100 个点')
        check(p.get('layer','surface') in ['全部',*at.layers],'楼层不存在')
def get_json(path):
    if not path.is_file():return None
    return json.loads(path.read_text(encoding='utf8'))
def snapshot():
    g=game()
    return dict(version=VERSION,game=g.state,last_fix=get_json(WORLD/'上次定位.json'),last_task=get_json(STATE),
                training=get_json(DATA/'厄什栗断点.json'),chests=get_json(WORLD/'宝箱巡查.json'),
                puzzle=get_json(WORLD/'机关寻路.json'),
                completed=sum(s=='已确认' for s in progress().values()),tasks=list(TASKS))
def process(at,name,p,cancel,control,notify):
    prepare(at,name,p)
    if name=='Status':return snapshot()
    if name=='Team':
        levels=validate(p['levels']) if 'levels' in p else roster()
        if 'team' in p:return dict(teams=[p['team']],advice=manual(levels,p['team']))
        mode=p.get('mode',MODES[0]);core=p.get('core','不限')
        return dict(teams=plans(levels,mode,core),advice=explain(levels,mode,core))
    if name=='Map':
        f=get_json(WORLD/'上次定位.json') or {}
        x,y=p.get('x',f.get('x',0)),p.get('y',f.get('y',0))
        done=progress()
        hidden={i for i,s in done.items() if s=='已确认'} if p.get('hide_done') else ()
        rows=at.around(x,y,p.get('kind','全部'),p.get('zone','全部'),p.get('layer','surface'),hidden,p.get('query',''),p.get('route',False))
        from atlas_guide import terrain
        return dict(available=at.available,revision=WORLD.name,total=len(rows),points=[dict(id=m.id,z=m.z,terrain=terrain(at,m) if m.kind in ('宝箱','解谜') else None,name=m.name,x=m.x,y=m.y,zone=m.zone,layer=m.floor,
             code=m.code,note=m.note,walkable=m.walkable,state=done.get(m.id,''),pin=m.pin,seq=m.seq) for m in rows[:p.get('limit',10)]])
    if name=='Puzzle':
        from atlas_guide import details
        guide=details(at,at.db[p['id']],progress())
        if p.get('commit') is not True:
            data=dict(preview=True,task=name,action='未发送输入',puzzle=guide)
            if guide['can_walk']:
                from chest_run import point,itinerary
                import chest_routes as paths
                last=get_json(WORLD/'上次定位.json') or {}
                x,y=last.get('x'),last.get('y')
                if type(x) in (int,float) and type(y) in (int,float) and 0<=x<6144 and 0<=y<4096:
                    f,m=point(x,y),at.db[p['id']]
                    d=f.distance(m)
                    path=itinerary(f,m,paths.failed()) if d<=720 else []
                    data['route']=dict(source='上次定位',at=last.get('at'),start=[x,y],distance=round(d,2),
                        within_range=d<=720,waypoints=[[q.x,q.y] for q in path])
            return data
    if name=='ChestRun' and p.get('commit') is not True:
        from chest_run import eligible,FINAL
        done=progress()
        ids=p.get('ids',[])
        scope=[at.db[k] for k in ids] if ids else [m for m in at.db.values() if m.kind=='宝箱']
        available=[m for m in scope if eligible(m)]
        return dict(preview=True,task=name,action='未发送输入',count=p.get('count',3),total=len(scope),supported=len(available),
                    excluded=len(scope)-len(available),unconfirmed=sum(done.get(m.id) not in FINAL for m in available))
    if name not in READ_ONLY:
        if p.get('commit') is not True:return dict(preview=True,task=name,target=p.get('id',p.get('character','')),action='未发送输入')
        if not control:raise PermissionError('此实例没有启用控制权限')
    if cancel.is_set():raise Stop('任务已取消')
    ident=p.get('id',p.get('character',''))
    args=[p['max_level']] if name=='Train' else p.get('via',[])
    if name=='Train' and p.get('allow_blue'):args.append(True)
    if name=='ChestRun':args=[p.get('count',3),p.get('ids',[])]
    ticket,h=launch(TASKS[name],ident,args)
    try:
        stopping=False
        while win32event.WaitForSingleObject(h,160)==win32event.WAIT_TIMEOUT:
            if cancel.is_set() and not stopping:
                write_json(CANCEL,ticket)
                stopping=True
            info=get_json(STATE) or {}
            if info.get('ticket')==ticket:notify(info.get('result',''))
    finally:h.Close()
    data=get_json(STATE) or {}
    if data.get('ticket')!=ticket:raise Stop('任务未启动或已有其他任务在运行')
    if data.get('stage') not in UNFINISHED and data.get('stage')!='结束':
        raise Stop(data.get('result','任务停止'))
    if data['stage'] in UNFINISHED:data['goal_met']=False
    if name=='ChestRun':
        results=get_json(WORLD/'宝箱巡查.json') or {}
        if results.get('ticket')==ticket:
            data['chests']=results
            if results.get('pending'):data['stage']='待核验'
            data['goal_met']=data['stage']=='结束' and results.get('phase')=='达到目标'
        else:data['goal_met']=False
        if not data['goal_met'] and data['stage']=='结束':data['stage']='目标未达'
    if name=='Puzzle':
        data['puzzle']=details(at,at.db[p['id']],progress())
        result=get_json(WORLD/'机关寻路.json') or {}
        if result.get('ticket')==ticket:data['navigation']=result
    if name=='Locate':data['fix']=get_json(WORLD/'上次定位.json')
    return data

class Asst:
    def __init__(self,callback=None,*,control=False):
        self.at=Atlas()
        self.callback=callback
        self.control=control is True
        self.lock=threading.RLock()
        self.cancel=threading.Event()
        self.seq=0
        self.active=False
        self.jobs={}
        self.thread=None
    @staticmethod
    def get_version():return VERSION
    def connect(self):return game().state=='ready'
    def append_task(self,type_name,params=None):
        p=copy.deepcopy({} if params is None else params)
        prepare(self.at,type_name,p)
        with self.lock:
            if self.active:raise RuntimeError('请等待本轮任务结束')
            if len(self.jobs)>=128:
                self.jobs={i:j for i,j in self.jobs.items() if j['state']=='queued'}
            check(len(self.jobs)<128,'队列已满')
            self.seq+=1
            self.jobs[self.seq]=dict(id=self.seq,task=type_name,params=p,state='queued')
            return self.seq
    def set_task_params(self,task_id,params):
        with self.lock:
            j=self.jobs.get(task_id)
            if not j or self.active or j['state']!='queued':return False
            prepare(self.at,j['task'],params)
            j['params']=copy.deepcopy(params)
            return True
    def start(self):
        with self.lock:
            order=[j['id'] for j in self.jobs.values() if j['state']=='queued']
            if self.active or not order:return False
            self.cancel.clear()
            self.active=True
            self.thread=threading.Thread(target=self._work,args=(order,),daemon=False)
            self.thread.start()
            return True
    def stop(self):
        with self.lock:
            self.cancel.set()
            for j in self.jobs.values():
                if j['state']=='queued':j['state']='cancelled'
            return True
    def running(self):
        with self.lock:return self.active
    def wait(self,timeout=None):
        t=self.thread
        if t and t!=threading.current_thread():t.join(timeout)
        return not self.running()
    def result(self,i):
        with self.lock:
            if type(i)!=int or i not in self.jobs:raise ValueError('任务编号不存在')
            return copy.deepcopy(self.jobs[i])
    def status(self):
        with self.lock:return dict(running=self.active,jobs=[{k:v for k,v in j.items() if k in ('id','task','state','message')} for j in self.jobs.values()])
    def _work(self,ids):
        try:
            for i in ids:
                with self.lock:
                    if self.cancel.is_set():break
                    j=self.jobs[i]
                    j['state']='running'
                def notify(msg):
                    with self.lock:j['message']=msg[:180]
                try:
                    data=process(self.at,j['task'],j['params'],self.cancel,self.control,notify)
                    with self.lock:
                        state=UNFINISHED.get(data.get('stage'),'done')
                        if self.cancel.is_set() and state!='pending_review':state='cancelled'
                        j.update(result=data,state=state)
                        if state in UNFINISHED.values():
                            j['message']=data.get('result',data['stage'])[:196]
                            self.cancel.set()
                except Exception as e:
                    with self.lock:
                        j.update(state='cancelled' if self.cancel.is_set() else 'failed',message=str(e)[:196])
                        self.cancel.set()
                if self.callback:
                    try:self.callback(self.result(i))
                    except Exception:pass
        finally:
            with self.lock:
                for i in ids:
                    if self.jobs[i]['state']=='queued':self.jobs[i]['state']='cancelled'
                self.active=False
