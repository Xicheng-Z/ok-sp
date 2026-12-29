"""Offline background chest route. Progress is committed only after a receipt."""
import json,time,math,re,os,zipfile,tempfile
from client import Stop,cv2,np
from atlas_store import DATA,SIMPLE,mark,progress,write_json
from atlas_walk import remember
from atlas_cv import Fix
from ash_flow import reliable,step_over,return_to_field,attack
from vision import exploring,Page,words,same_spot,score
from growth import ensure
import chest_routes as paths
from atlas_guide import terrain,sort_penalty,pending_gate,bearings

STATE=DATA/'宝箱巡查.json'
FINAL={'已确认','操作待定','待核验'}
class Blocked(Exception):pass
class MissingPrompt(Blocked):pass

def checkpoint(report):
    write_json(DATA/'机关寻路.json' if report.get('mode')=='puzzle' else STATE,report)

def eligible(m):return m.walkable and m.item in SIMPLE
def validate(at,count,ids):
    if type(count)!=int or not 1<=count<=293:raise ValueError('巡查数量须为 1 至 293')
    if type(ids)!=list or len(ids)>293 or any(type(k)!=str or k not in at.db or not eligible(at.db[k]) for k in ids):
        raise ValueError('只能巡查已核实的地面基础、精工和珍藏宝箱')
    if len(ids)!=len(set(ids)):raise ValueError('点位不能重复')

def hud(a):
    if exploring(a):return False
    q=Page(words(a,(1450,390,1917,1020),1.35))
    if q.any('确认','购买','使用道具','支付','进入历练','消耗','领奖','继续','领取','选项','点击'):return False
    return q.any('闪避','化解') and q.any('锁定','简化模式','对决','切换目标')
def position(c,old=None,*,walk_only=False):
    a=c.grab()
    if not exploring(a):
        for _ in range(7):
            if exploring(a):break
            if hud(a):
                if walk_only:raise Stop('寻路中遇敌，已停止。未攻击或触发机关')
                combat(c)
                old=None
                break
            c.hold(.45)
            a=c.grab()
    f=reliable(c,old)
    if old:ensure(f.distance(old)<65,'位置跳变，暂停并保存进度')
    remember(f)
    return f

def combat(c):
    c.log('遇敌，清理战斗后重定位')
    wait=0
    for n in range(135):
        a=c.grab()
        if exploring(a):
            c.hold(.7)
            if exploring(c.grab()):return
        if n%3==0 or wait:
            if not hud(a):
                wait+=1
                ensure(wait<11,'战斗画面已改变，停止输出')
                c.hold(.35)
                continue
            wait=0
        attack(c,n)
    raise Stop('战斗时间过长，暂停巡查')

def point(x,y):return Fix(x,y,0,1,0,0)
STAIRS=[(3328,741),(3304,739),(3309,722),(3306,703),(3290,683),(3279,665),(3283,633),(3285,610)]
ALLEY=[(3548,622),(3522,636),(3504,647),(3512,680),(3516,703),(3554,715),(3594,723),(3635,748),(3648,798),(3640,848),(3630,888),(3615,912),(3595,911)]
def nearest(f,line):
    dist,i=min((math.hypot(f.x-x,f.y-y),i) for i,(x,y) in enumerate(line))
    if dist>72:return []
    return [point(*p) for p in line[i:-1]]
def route(f,m):
    if f.distance(m)<20:return [m]
    custom=paths.saved(f,m)
    if custom:return custom
    # Reuse the stairway in reverse when leaving the terrace towards the east.
    if m.x>=3345 and f.x<=3318 and f.y<730:
        stair=STAIRS[::-1]
        dist,i=min((math.hypot(f.x-x,f.y-y),i) for i,(x,y) in enumerate(stair))
        if dist<=19 and i<len(stair)-1:
            return [point(*p) for p in stair[i:]]+[m]
    if m.id in ('FC0302','BC0307'):
        line=[(3443,855),(3478,832),(3515,813),(3509,785),(3501,753),(3443,745),(3392,737),(3355,733)]+STAIRS[:-2]
        line+=(STAIRS[-2:] if m.id=='FC0302' else [(3240,672),(3210,661)])
        if 3313<f.x<3350 and 641<f.y<722:
            return [point(3327,721)]+[point(*xy) for xy in line[8:-1]]+[m]
        return nearest(f,line)+[m]
    if m.id=='BC0414':return nearest(f,ALLEY)+[m]
    if m.id=='BC0412':
        north=[(3636,846),(3641,789),(3627,747),(3584,737),(3544,748),(3505,758),(3509,787),(3515,813),(3480,829),(3445,842),(3436,865)]
        if f.x>=3600 and f.y>=775:line=north[:]
        elif f.x<3585 and f.y>805:line=north[7:]
        else:line=ALLEY[:5]+north[4:]
        return nearest(f,line)+[m]
    if m.id=='BC0410' and 3450<f.x<3515 and 590<f.y<676:return [point(3518,639),m]
    return [m]

class Collision(Exception):
    def __init__(self,f,goal,why):
        self.f=f
        self.goal=goal
        super().__init__(why)

def itinerary(f,m,blocks):
    line=route(f,m)
    if paths.obstructed(f,line,blocks):return paths.plan(f,m,blocks)
    # An approach might end before the target. Join long gaps using the grid.
    result=[]
    src=f
    for goal in line:
        if math.hypot(goal.x-src.x,goal.y-src.y)>80 or (len(line)==1 and f.distance(m)>50):
            segment=paths.plan(src,goal,blocks)
            if not segment:return []
            result.extend(segment)
        else:result.append(goal)
        src=goal
    return result

def continuing_side(report,f,m,blocks):
    # Only resume the unwalked suffix if the latest fix is still near the checkpoint.
    pts=report.get('remaining_side')
    if not pts or report.get('target')!=m.id or report.get('mode')=='puzzle':return []
    if not isinstance(pts,list) or len(pts)>24:return []
    if any(type(p)!=list or len(p)!=2 or any(type(v) not in (int,float) for v in p)
           or not (0<=p[0]<6144 and 0<=p[1]<4096) or m.dist(*p)>85 for p in pts):return []
    if m.dist(*pts[-1])>1 or f.distance(m)>85 or math.dist([f.x,f.y],pts[0])>58:return []
    line=[point(*p) for p in pts[:-1]]+[m]
    if paths.obstructed(f,line,blocks):return []
    return line

def travel(c,m,f,report):
    blocks=paths.failed()
    line=continuing_side(report,f,m,blocks)
    if not line:
        report.pop('remaining_side',None)
        line=itinerary(f,m,blocks)
    for attempt in range(report.get('target_reroutes',0),3):
        if not line:raise Blocked('没有可避开已知障碍的地面路线')
        try:return follow(c,m,f,report,line)
        except Collision as e:
            report.pop('remaining_side',None)
            f=e.f
            blocks=paths.remember_wall(f,e.goal,m.id)
            report['collisions']=report.get('collisions',0)+1
            if attempt<2:
                report['target_reroutes']=attempt+1
                report['reroutes']=report.get('reroutes',0)+1
            checkpoint(report)
            if attempt==2:raise Blocked('两次改道后仍受阻，跳过该点') from e
            c.log(f'{m.id} {e}，已记下障碍，重新寻路 {attempt+1}/2')
            line=paths.plan(f,m,blocks)
    raise Blocked('超过绕行次数')

def follow(c,m,f,report,line):
    keys=['D','SD','S','SA','A','WA','W','WD']
    for idx,goal in enumerate(line):
        if report.get('remaining_side'):
            report['remaining_side']=[[p.x,p.y] for p in line[idx:]]
            checkpoint(report)
        last=goal==m
        best=f.distance(goal)
        misses=0
        trail=[]
        for i in range(60):
            d=f.distance(goal)
            if d<=(5.6 if last else 4.5 if 3299<goal.x<3313 else 9):break
            if last and d<11.5 and eligible(m) and prompt(c.grab(),m):return f
            gap=f.distance(m)
            if 14<=gap<=55:report['approach']=[f.x,f.y]
            if last and d<12 and any(p==[round(f.x),round(f.y)] for p in trail[-4:-1]) and misses>=2:
                raise Blocked('在目标附近重复绕圈，可能存在楼层差')
            k=f.direction(goal)
            sec=max(.095,min(1.12,(d-2.8)/18))
            if misses:
                if misses>8:raise Collision(f,goal,'跳跃与左右绕行未能通过')
                offset=[0,0,2,1,0,-2,-2,-1,0][misses]
                if d<16 and misses>=3:raise Collision(f,goal,'近处高差或障碍')
                k=keys[(keys.index(k)+offset)%8]
                sec=.74 if offset else min(sec,.77)
            desc='短跳' if misses==1 and d>14 else '绕行' if misses else '前进'
            c.log(f'{m.id} {f.x:.0f},{f.y:.0f} → {goal.x:.0f},{goal.y:.0f}  {desc} {k} 剩 {d:.0f}')
            if desc=='短跳':step_over(c,k)
            else:c.walk(k,sec)
            f=position(c,f,walk_only=True) if report.get('mode')=='puzzle' else position(c,f)
            report['steps']=report.get('steps',0)+1
            nd=f.distance(goal)
            trail.append([round(f.x),round(f.y)])
            if nd<best-1.25:
                misses=0
                best=nd
            else:misses+=1
            report['last']=[f.x,f.y]
            report['trail']=trail[-12:]
            checkpoint(report)
        else:raise Blocked('本段超过最大步数')
    return f
def prompt(a,m,zoom=1.6):
    if not exploring(a):return
    return read_prompt(a[410:742,895:1470],m,zoom)
def read_prompt(crop,m,zoom):
    if not eligible(m):return
    from client import ROOT
    q=Page(words(crop,(0,0,575,332),zoom))
    q.guard()
    candidates=[w for w in q.items if w.s in ('开启宝箱','打开宝箱','开启'+m.name,'打开'+m.name) and w.score>=.7]
    if len(candidates)!=1 or len([w for w in q.items if len(w.s)>1])!=1:return
    target=candidates[0]
    if not (165<=target.x<=270 and 46<=target.y<=266):return
    with np.load(ROOT/'chest_key.npz',allow_pickle=False) as t:
        if score(crop[target.y-24:target.y+24,19:84],t['key'])<.84:return
        if target.s=='开启宝箱' and score(crop[target.y-20:target.y+20,147:277],t['label'])<.78:return
    return target.s,(target.x+895,target.y+410)
def candidates(at,ids,done,f):
    base=[at.db[k] for k in ids] if ids else sorted(at.db.values(),key=lambda p:p.dist(f.x,f.y))
    result=[m for m in base if eligible(m) and done.get(m.id) not in FINAL and m.dist(f.x,f.y)<=720]
    if not ids:
        result.sort(key=lambda m:m.dist(f.x,f.y)+(400 if done.get(m.id)=='受阻' else 0)+sort_penalty(at,m,done))
    return result
def resume_report(at,count,ids,ticket):
    d=json.loads(STATE.read_text('utf8')) if STATE.exists() else {}
    resolving=bool(d.get('pending'))
    if resolving:
        key=d['pending']
        ensure(key in at.db and eligible(at.db[key]),'待核验的目标编号无效')
        m=at.db[key]
        state=progress().get(key)
        if state=='已确认':
            if key not in d['opened']:d['opened'].append(key)
            d['pending']=None
        elif state in ('操作待定','待核验'):
            if not replay(m,d):
                mark(key,'待核验')
                d['skipped'][key]='缺少稳定回执，不重试'
                d.setdefault('uncertain',[]).append(key)
                d['pending']=None
        else:
            d['pending']=None
        write_json(STATE,d)
    resume=d.get('goal')==count and d.get('ids')==ids and (resolving or d.get('phase') in ('寻路','核对交互','核对奖励','已确认','暂停'))
    if not resume and d.get('ticket')!=ticket:
        d=dict(goal=count,ids=ids,opened=[],skipped={},phase='找箱',target='',uncertain=[],reroutes=0)
    d['ticket']=ticket
    d.setdefault('uncertain',[])
    write_json(STATE,d)
    return d

def replay(m,d):
    file=DATA/'开箱凭据'/(m.id+'.npz')
    if not file.exists():return False
    try:
        with file.open('rb') as src,np.load(src,allow_pickle=False) as z:
            if 'ticket' not in z or str(z['ticket'])!=d['ticket']:return False
            right,prompt_crop=z['right'],z['prompt']
    except (OSError,EOFError,ValueError,KeyError,TypeError,zipfile.BadZipFile):
        return False
    if right.shape!=(4,545,377,3) or prompt_crop.shape!=(4,332,575,3):return False
    frames=[]
    for a,b in zip(right,prompt_crop):
        frame=np.zeros((1080,1920,3),np.uint8)
        frame[263:808,1540:1917]=a
        frame[410:742,895:1470]=b
        frames.append(frame)
    if not proof(frames) or read_prompt(prompt_crop[-1],m,1.6):return False
    record(m,d,frames)
    return True

def budget(d):
    return d['goal']-len(d['opened'])-len(d.get('uncertain',[]))
def collect(c,at,count,ids,ticket):
    validate(at,count,ids)
    c.begin()
    d=resume_report(at,count,ids,ticket)
    if budget(d)>0:
        if not exploring(c.grab()):
            if hud(c.grab()):combat(c)
            else:return_to_field(c)
        f=position(c)
    for _ in range(len(at.db)):
        if budget(d)<=0:break
        options=[m for m in candidates(at,ids,progress(),f) if m.id not in d['skipped'] and m.id not in d['opened']]
        if not options:break
        m=next((p for p in options if p.id==d['target'] and d['phase'] in ('寻路','核对交互')),options[0])
        if d.get('target')!=m.id:
            d.pop('remaining_side',None)
            d.update(approach=None,alternate=None,target_reroutes=0)
        d.update(target=m.id,phase='寻路',last=[f.x,f.y],terrain=terrain(at,m))
        write_json(STATE,d)
        try:
            f=travel(c,m,f,d)
            d.pop('remaining_side',None)
            ensure(progress().get(m.id) not in FINAL,'巡查期间目标已被标记，不操作')
            mark(m.id,'到附近')
            d.update(phase='核对交互',last=[f.x,f.y])
            write_json(STATE,d)
            try:verify_chest(c,m,f,d)
            except MissingPrompt:
                f=retry_entrance(c,at,m,f,d)
                verify_chest(c,m,f,d)
            if budget(d)>0:f=position(c)
        except Blocked as e:
            d.pop('remaining_side',None)
            if progress().get(m.id) not in FINAL:mark(m.id,'受阻')
            why=str(e)
            gate=pending_gate(d['terrain'],progress())
            if gate and gate not in why:why+='，请核对附近机关 '+gate
            elif d['terrain']['other_heights']:why+='，附近存在高度差'
            d['skipped'][m.id]=why
            c.log(m.id+' '+why)
            write_json(STATE,d)
            f=position(c)
    d.update(phase='达到目标' if len(d['opened'])>=count else '本段结束')
    write_json(STATE,d)
    return f"已核实 {len(d['opened'])}/{count}，跳过 {len(d['skipped'])} 个，待核验 {len(d['uncertain'])} 个。"+' '.join(d['opened'])

def retry_entrance(c,at,m,f,d):
    h=d['terrain']
    gate=pending_gate(h,progress())
    if gate:raise Blocked('没有开箱提示，附近机关 '+gate+' 尚未核实')
    if d.get('alternate') or d.get('target_reroutes',0)>=2:
        raise Blocked('缺少 F 提示，本轮不再改道')
    if f.distance(m)>10 or not (d.get('approach') or h['similar_heights']):
        raise Blocked('没有稳定的来向记录或已偏离目标')
    # Never move away from an actionable prompt, a conversation, or a selection menu.
    for _ in range(2):
        a=c.grab()
        ensure(exploring(a),'场景已改变，停止换侧')
        q=Page(words(a,(895,410,1470,742),1.6))
        q.guard()
        if any(w.score>=.65 and (len(w.s)>1 or w.s.upper()=='F') for w in q.items):
            raise Blocked('附近还有其他交互提示，未尝试绕行')
        c.hold(.18)
    f=position(c,f)
    line,origin=paths.alternate(f,m,d.get('approach'),bearings(at,m,h),paths.failed())
    if not line:raise Blocked('未找到其他可尝试的接近方向')
    d['remaining_side']=[[p.x,p.y] for p in line]
    d['alternate']=origin
    d['target_reroutes']=d.get('target_reroutes',0)+1
    d['reroutes']=d.get('reroutes',0)+1
    d.setdefault('alternates',{})[m.id]=origin
    d['phase']='寻路'
    write_json(STATE,d)
    c.log(m.id+' 未见开箱提示，换侧接近一次，参考 '+origin)
    try:f=follow(c,m,f,d,line)
    except Collision as e:
        paths.remember_wall(e.f,e.goal,m.id)
        raise Blocked('备用入口受阻') from e
    d.pop('remaining_side',None)
    d.update(phase='核对交互',last=[f.x,f.y])
    write_json(STATE,d)
    return f

def opening(c,m,f):
    ensure(f.distance(m)<12 and progress().get(m.id) not in FINAL,'宝箱状态有变化')
    a=c.grab()
    first=prompt(a,m)
    if not first:return False
    for _ in range(12):
        if not icon_rows(a):break
        c.hold(.5)
        a=c.grab()
    else:raise Stop('仍有上次奖励提示，未重复交互')
    p=Page(words(a,(0,0,1919,1039)))
    p.guard()
    ensure(not p.any('是否','消耗','钥匙','花费','领取','交谈','确认','兑换','已获得','解锁','需要支付','打开商店'),'存在其他交互提示')
    b=c.grab()
    second=prompt(b,m,2.3)
    if not second or first[0]!=second[0] or math.dist(first[1],second[1])>4:return False
    f=position(c,f)
    fresh=c.grab()
    if f.distance(m)>=12 or not exploring(fresh):return False
    x,y=second[1]
    if not same_spot(b,fresh,(x,y),47,13) or not same_spot(b,fresh,(945,y),15,15):return False
    return True
def verify_chest(c,m,f,d):
    if not opening(c,m,f):raise MissingPrompt('未核实 F 开箱提示')
    ensure(budget(d)>0 and not d.get('pending'),'本轮开箱次数已达上限或有未核对操作')
    ensure(progress().get(m.id) not in FINAL,'刚刚已核验或已发送 F')
    d.update(phase='核对奖励',pending=m.id,pending_at=time.time())
    write_json(STATE,d)
    mark(m.id,'操作待定')
    c.tap('F')
    frames=[]
    start=time.monotonic()
    for t in (1.75,2.4,3.1,3.9):
        c.hold(max(t-(time.monotonic()-start),0))
        frames.append(c.grab())
    folder=DATA/'开箱凭据'
    folder.mkdir(exist_ok=True,parents=True)
    cache=tempfile.NamedTemporaryFile(dir=folder,delete=False)
    try:
        with cache:
            np.savez_compressed(cache,right=np.stack([a[263:808,1540:1917] for a in frames]),
                                prompt=np.stack([a[410:742,895:1470] for a in frames]),ticket=d['ticket'])
        os.replace(cache.name,folder/(m.id+'.npz'))
    finally:
        if os.path.exists(cache.name):os.unlink(cache.name)
    record(m,d,frames)
    c.log(m.id+' 已核实开箱回执')

def icon_rows(a):
    from client import ROOT
    strip=a[265:802,1606:1684]
    found={}
    with np.load(ROOT/'chest_key.npz',allow_pickle=False) as refs:
        for name,key in [('晶体','gem'),('盎司','coin'),('声望','rep')]:
            t=refs[key]
            _,conf,_,(x,y)=cv2.minMaxLoc(cv2.matchTemplate(strip,t,cv2.TM_CCOEFF_NORMED))
            if conf>.76:found[name]=y+265+t.shape[0]//2
    return found
def toast(a):
    icons=icon_rows(a)
    q=Page(words(a,(1540,265,1916,802),1.75))
    rows={}
    for w in q.items:
        if w.x<1630:continue
        y=next((yy for yy in rows if abs(yy-w.y)<12),w.y)
        rows[y]=rows.get(y,'')+w.s
    result={}
    for y,line in sorted(rows.items()):
        qty=re.search(r'[xX×](\d{1,6})$',line)
        if qty:
            n=int(qty[1])
            for k,v in icons.items():
                if abs(y-v)<12 and n>0:result[k]=n
            for k,names in {'晶体':['反应釜晶体','反应金晶体','反应釜','反应金'],'盎司':['盎司','益司'],'声望':['声望']}.items():
                if any(text in line for text in names) and n>0:result[k]=n
    if '晶体' in icons and '盎司' in icons and '声望' in icons and 35<icons['盎司']-icons['晶体']<51 and icons['声望']-icons['盎司']>35:
        result['图标组合']=1
    return result
def proof(frames):
    seen={}
    for a in frames:
        data=toast(a)
        if len(data)<2 or not ('晶体' in data or '图标组合' in data):continue
        shared=dict(seen.items()&data.items())
        if len(shared)>=2 and ('晶体' in shared or '图标组合' in shared):
            shared.pop('图标组合',None)
            return shared
        seen=data
    return None
def record(m,d,frames):
    ensure(d.get('pending')==m.id and progress().get(m.id) in ('操作待定','待核验'),'未匹配待核验操作')
    evidence=proof(frames)
    if not evidence or read_prompt(frames[-1][410:742,895:1470],m,1.6):
        mark(m.id,'待核验')
        raise Stop(m.id+' 缺少两帧一致的奖励证据，保留待核验，不重复开箱')
    log=DATA/'开箱记录.json'
    old=json.loads(log.read_text('utf8')) if log.is_file() else {}
    write_json(log,{**old,m.id:{'证据':'双帧奖励回执','at':int(time.time()),**evidence}})
    d.setdefault('receipts',{})[m.id]=evidence
    d['pending']=None
    d['opened'].append(m.id)
    d.update(phase='达到目标' if len(d['opened'])>=d['goal'] else '已确认')
    mark(m.id,'已确认')
    write_json(STATE,d)


def approach_puzzle(c,at,m,ticket):
    """Walk only. No F, combat, puzzle input, or changes to the chest job."""
    from atlas_guide import is_puzzle
    ensure(is_puzzle(m) and m.walkable,'只有已核实的地面机关或游戏锁箱可寻路')
    ensure(progress().get(m.id) not in FINAL,'已处理或有未核实的交互')
    c.begin()
    file=DATA/'机关寻路.json'
    d=json.loads(file.read_text('utf8')) if file.is_file() else {}
    if d.get('mode')!='puzzle' or d.get('target')!=m.id or d.get('phase')!='寻路':
        d=dict(mode='puzzle',target=m.id,phase='寻路',steps=0,reroutes=0,target_reroutes=0)
    d.update(ticket=ticket,terrain=terrain(at,m))
    f=position(c,walk_only=True)
    ensure(f.distance(m)<=720,'目标距离超过 720 地图像素，请先接近对应区域')
    d['last']=[f.x,f.y]
    checkpoint(d)
    try:
        f=travel(c,m,f,d)
        ensure(f.distance(m)<=7,'未稳定接近机关，已停止')
        ensure(progress().get(m.id) not in FINAL,'目标状态已改变')
        mark(m.id,'到附近')
        d.update(phase='到附近',last=[f.x,f.y])
        checkpoint(d)
        return m.id+' 已到平面附近。没有自动触发机关或核实解谜结果'
    except Blocked as e:
        if progress().get(m.id) not in FINAL:mark(m.id,'受阻')
        d.update(phase='受阻',reason=str(e))
        checkpoint(d)
        raise Stop(str(e)) from e
