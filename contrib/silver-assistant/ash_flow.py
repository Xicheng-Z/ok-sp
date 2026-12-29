"""Checkpointed, local job for 厄什栗. A decision uses both stage and current UI."""
import json,math,time,uuid
from functools import lru_cache
from client import Stop,cv2,np
from atlas_store import DATA,write_json,Point
from atlas_cv import Locator
from atlas_walk import remember
from vision import exploring,words,Page,score,same_spot
from growth import (CLAW,FLUID,ensure,observe,decide,counts,cost_screen,reselect,
    material,entry,trial_map,check_prompt,travel_btn,fight_count,entrance,
    classify,find_recipe,craft_one,promote)
FILE=DATA/'厄什栗断点.json'
WOLF=(3495,641)
FIRE=(3081,931)
@lru_cache(maxsize=1)
def locator():return Locator()

class Journal:
    def __init__(self,goal=41,file=None):
        self.file=file or FILE
        self.data=json.loads(self.file.read_text('utf8')) if self.file.exists() else {}
        if self.data:
            ensure(self.data.get('format')==1 and self.data.get('character')=='厄什栗','断点格式不匹配')
            ensure(self.data.get('goal')==goal or self.data['phase']=='done','已有其他养成目标，保留未完成的断点')
            if self.data['phase']=='done' and goal!=self.data['goal']:self.data={}
        if not self.data:
            self.data=dict(format=1,job=uuid.uuid4().hex,goal=goal,character='厄什栗',phase='inspect',history=[],
                           payments=0,energy=0,wolf_groups=0,created=time.time(),pending=None)
            self.save()
    def save(self):
        self.data['updated']=time.time()
        write_json(self.file,self.data)
    def move(self,stage,reason,**kwargs):
        d=self.data
        d.update(kwargs)
        d['phase']=stage
        d['history']=(d['history']+[dict(at=int(time.time()),stage=stage,note=reason)])[-96:]
        self.save()
    def before(self,kind,**kwargs):
        ensure(self.data.get('pending') is None,'上一笔操作尚未核对，禁止重复')
        if kind=='trial':
            ensure(self.data['energy']+30<=60,'本轮已达 60 精力上限')
            self.data['energy']+=30
            self.data['payments']+=1
        self.move('verify_'+kind,'已记录操作意图，等待结果',pending={'kind':kind,'time':time.time(),**kwargs})
    def clear(self,stage,reason,**kwargs):
        self.move(stage,reason,pending=None,**kwargs)

def heading(a):
    return Page(words(a,(1310,0,1918,287),1.4))
def map_kind(q):
    q.guard()
    if q.find('狼人聚集区',region=(1354,14,1717,112),minimum=.64) and q.any('狼人聚集的区域','充满敌意的狼人'):return 'wolf'
    if q.find('燃烧实验',region=(1350,14,1700,111),minimum=.64):return 'fire'
def map_verify(a,kind):
    q=Page(words(a,(1300,0,1919,1036),1.3))
    quick=q.find('快速移动',region=(1400,944,1898,1040),minimum=.70) if kind=='fire' else None
    ensure(map_kind(q)==kind and (q.any('追踪') or quick),'未核实材料追踪页')
    if kind=='fire':ensure(trial_map(q,fast=bool(quick)),'未核实燃烧实验单次费用')
    else:ensure(not q.any('消耗','购买','兑换','付费'),'非免费狼人来源')
    w=quick or q.find('前往',region=(1350,941,1617,1040),minimum=.61)
    ensure(w,'未确认前往按钮')
    return w

def world_point(x,y):
    return Point('ASH-ROUTE','explore_pin','材料路线','莫戈街',x,y,None,'surface','','',False,'',0,'')
def travel(c,j,kind):
    a=c.grab()
    if exploring(a):
        j.move(kind+'_path','重新读取小地图')
        return
    prompt=check_prompt(a)
    if prompt and j.data.get('destination') and j.data.get('view')==kind:
        travel_btn(c,a,prompt,True)
        j.move(kind+'_path','已确认免费移动，等候载入',step=0)
        return
    if prompt:
        travel_btn(c,a,prompt,False)
        c.hold(.55)
        a=c.grab()
    if not map_kind(heading(a)) and j.data.get('destination'):
        for _ in range(15):
            c.hold(.7)
            a=c.grab()
            if exploring(a):
                j.move(kind+'_path','已在载入后回到游戏世界')
                return
            if check_prompt(a):return
            if map_kind(heading(a)):break
    p=map_verify(a,kind)
    l=locator()
    f=l.map_center(a)
    b=c.grab()
    p2=map_verify(b,kind)
    ensure(f.distance(l.map_center(b))<4 and abs(p2.y-p.y)<5,'材料地图不稳定')
    if kind=='fire':ensure(math.dist((f.x,f.y),FIRE)<11,'燃烧实验位置与预期不符')
    else:ensure(2910<f.x<4100 and 360<f.y<1170,'目标不在已探索的临河区附近')
    j.move(kind+'_travel',f'已核实 {kind} 坐标 {f.x},{f.y}',destination=[f.x,f.y],view=kind)
    c.press_ui(b,p2.point,'前往'+('狼人聚集区' if kind=='wolf' else '燃烧实验'),
               lambda img:ensure(same_spot(b,img,(1484,62),57,14),'地图标题变化'))
    c.hold(1.25)
    a=c.grab()
    prompt=check_prompt(a)
    if prompt:travel_btn(c,a,prompt,True)
    elif p2.s=='快速移动':read_world(c)
    else:ensure(exploring(a),'未见免费快速移动提示')
    j.move(kind+'_path','已确认免费移动，等待场景',step=0)
    c.hold(1.8)

# Street corners, checked against the local map. The minimap controls every step.
FOUNTAIN=[(3344,734),(3374,715),(3402,740),(3446,737),(3467,728),(3491,724),(3511,706),(3512,681),(3502,651),(3495,641)]
WEST=[(3308,948),(3300,875),(3310,790),(3333,730),(3364,681),(3399,622),(3430,580),(3462,552),(3471,567),(3469,588),(3468,609),(3484,629)]
NORTH=[(3827,448),(3780,442),(3716,422),(3655,424),(3600,445),(3554,466),(3508,510),(3462,552),(3471,567),(3469,588),(3468,609),(3484,629)]
RIVER=[(3463,541),(3529,480),(3579,441),(3621,421),(3616,367),(3604,333),(3608,295),(3614,263),(3631,234),(3650,223),(3685,222),(3685,250),(3712,257),(3718,284),(3712,306),(3680,328),(3652,307),(3645,277)]
PARK=[(3213,948),(3160,961),(3118,945)]
def path_to(pos,goal,kind):
    pt=(pos.x,pos.y)
    if kind=='wolf' and tuple(goal)==RIVER[-1]:
        if 3627<pos.x<3646 and 252<pos.y<271:return RIVER[7:]
        line=WEST[:8]+RIVER
        dist,index=min((math.dist(pt,p),i) for i,p in enumerate(line))
        ensure(dist<92,'未能定位河岸路线')
        return line[index:]
    if math.dist(pt,goal)<28:return [goal]
    if kind=='wolf' and pos.x<3459 and pos.x>3414 and pos.y>563 and pos.y<623:return WEST[6:]+[goal]
    if kind=='wolf' and math.dist(WOLF,goal)<24:
        candidates=[(math.dist(pt,p),line[i:]) for line in (WEST,NORTH) for i,p in enumerate(line)]
        dist,line=min(candidates,key=lambda x:x[0])
        ensure(dist<130,'狼人路线起点距离过远，未盲走')
        return list(line)+[goal]
    if kind=='fire' and 3080<pos.x<3275 and 900<pos.y<1020:
        return [p for p in PARK if p[0]<pos.x-4]+[goal]
    ensure(math.dist(pt,goal)<170,'当前不在已核实的步行范围内')
    return [goal]
def read_world(c):
    for i in range(38):
        a=c.grab()
        if exploring(a):return a
        c.hold(.55)
    raise Stop('等待进入地面场景超时')
def step_over(c,keys):
    from client import con,api
    c.world()
    ensure(keys in ('W','A','S','D','WA','WD','SA','SD'),'方向不可用')
    held=[]
    try:
        for k in [*keys,' ']:
            code=ord(k)
            bits=1|(api.MapVirtualKey(code,0)<<16)
            c.guard_pointer()
            c.post(con.WM_KEYDOWN,code,bits)
            held.append((code,bits))
            if k!=' ':c.hold(.075)
        c.hold(.18)
        code,bits=held.pop()
        c.post(con.WM_KEYUP,code,bits|(3<<30),True)
        c.hold(.78)
    finally:
        for code,bits in reversed(held):c.post(con.WM_KEYUP,code,bits|(3<<30),True)
    c.hold(.68)
def walk(c,j,kind):
    read_world(c)
    here=reliable(c)
    if kind=='wolf' and 3238<here.x<3295 and 915<here.y<982:
        c.world()
        c.tap('2',.1)
        c.hold(.85)
        here=reliable(c,here)
    dest=j.data['destination']
    ensure(len(dest)==2 and all(isinstance(t,(int,float)) for t in dest),'地图记录不符')
    if kind=='fire':ensure(math.dist(FIRE,dest)<12,'燃烧实验坐标不符')
    elif math.dist(WOLF,dest)<24 and j.data['wolf_groups'] and here.x<3520 and 525<here.y<990:
        dest=list(WOLF)
        j.move('wolf_path','按广场西侧入口接近喷泉',destination=dest)
    elif math.dist(WOLF,dest)<24 and not j.data['wolf_groups'] and 3220<here.x<3540 and 425<here.y<995:
        dest=list(RIVER[-1])
        j.move('wolf_path','河岸改走北侧狼人标记',destination=dest)
    else:ensure(math.dist(WOLF,dest)<175 or tuple(dest)==RIVER[-1],'未校准此区的狼人入口')
    if kind=='wolf' and tuple(dest)==WOLF and j.data['wolf_groups']:
        line=WEST[:3]+FOUNTAIN
        if 3460<here.x<3478 and 705<here.y<720:line=[(3469,713),(3463,731)]+FOUNTAIN[5:]
        dist,i=min((math.dist((here.x,here.y),p),idx) for idx,p in enumerate(line))
        ensure(dist<145,'不在喷泉入口附近')
        route=line[i:]
    else:route=path_to(here,dest,kind)
    stuck=0
    for step in range(68):
        remember(here)
        while len(route)>1 and math.dist((here.x,here.y),route[0])<9:route.pop(0)
        goal=world_point(*route[0])
        d=here.distance(goal)
        left=math.dist((here.x,here.y),dest)
        if left<6.5 or (left<12 and kind=='fire' and entrance(c)):break
        if kind=='wolf' and left<79 and c.direction(c.grab()):break
        c.log(f'{kind} 位置 {here.x:.0f},{here.y:.0f}，距区域 {left:.0f} 图像素')
        key=here.direction(goal)
        sec=max(.11,min(1.12,(d-4)/18))
        if stuck>=3:
            keys=['D','SD','S','SA','A','WA','W','WD']
            key=keys[(keys.index(key)+(2 if stuck==3 else -2))%8]
            sec=.77 if stuck==3 else 1.38
        if stuck in (1,2) or (3240<here.x<3293 and 923<here.y<981 and kind=='wolf' and stuck==0):
            step_over(c,key)
        else:c.walk(key,sec)
        try:new=reliable(c,here)
        except Stop:
            if kind=='wolf' and left<100 and not exploring(c.grab()):
                j.move('wolf_fight','区域内进入战斗',at=[here.x,here.y]);return
            raise
        ensure(new.distance(here)<57,'位置发生异常跳变')
        if new.distance(goal)>d-1.4:
            stuck+=1
            if stuck>=5:raise Stop(f'道路受阻，已保留当前位置 {new.x:.0f},{new.y:.0f}')
        else:stuck=0
        here=new
        remember(here)
    else:raise Stop('已达到本段步数上限')
    remember(here)
    j.move('wolf_scan' if kind=='wolf' else 'fire_gate','已到地图标记附近',at=[here.x,here.y])
def advance(c,j):
    for _ in range(54):
        stage=j.data['phase']
        c.log('断点 '+stage)
        if stage in ('wolf_travel','fire_travel'):travel(c,j,stage.split('_')[0])
        elif stage in ('wolf_path','fire_path'):walk(c,j,stage.split('_')[0])
        elif stage=='wolf_scan':scan_wolves(c,j)
        elif stage=='wolf_fight':wild_combat(c,j)
        elif stage=='trial_reward':pay_trial(c,j)
        elif stage=='receipt':receipt(c,j)
        elif stage=='claim_trial':claim_trial(c,j)
        elif stage=='fire_gate':gate(c,j)
        elif stage=='verify_trial':settlement(c,j)
        elif stage in ('inspect','verify_stock','verify_wolf','verify_promote','verify_xp','verify_craft'):inspect_role(c,j)
        elif stage in ('claw','fluid','synthesis','plant','promote','experience'):source(c,j,stage)
        elif stage=='xp_confirm':xp_confirm(c,j)
        elif stage=='xp_materials':prepare_xp(c,j)
        elif stage=='done':return j.data['history'][-1]['note']
        else:raise Stop('保存进度 '+stage)
    raise Stop('本轮已达阶段上限，保留断点')
def run(c,who,goal,allow_blue=False):
    ensure(who=='厄什栗' and goal==41,'仅校准厄什栗 41 级目标')
    j=Journal(goal)
    j.allow_blue=allow_blue
    if j.data['phase']=='done':
        ensure(j.data.get('pending') is None and j.data.get('level',0)>=goal,'完成断点不完整')
        return j.data['history'][-1]['note']+'（已完成，未重复操作）'
    a=c.grab()
    if j.data['phase']=='wolf_path' and not exploring(a) and hud(a):
        j.move('wolf_fight','恢复路线中途触发的战斗')
    if j.data['phase'] in ('xp_materials','xp_confirm') and (exploring(a) or not xp_page(Page(words(a,(1310,17,1909,1042))))):
        j.move('inspect','经验预览已关闭，重新核对当前角色')
    if j.data['phase']=='inspect' and not exploring(a) and map_kind(heading(a)) in ('wolf','fire'):
        c.esc()
        c.hold(.8)
    return advance(c,j)

def hud(a):
    if exploring(a):return False
    p=Page(words(a,(1440,455,1917,1030),1.25))
    if p.any('购买','消耗','确认','升级','点击','兑换'):return False
    return bool(p.any('闪避','锁定','冲刺','对决','防御','攻击','切换目标','瞄准','战技') or (p.any('Q') and p.any('E')))
def attack(c,n):
    if n%5==0:c.tap('Q',.08)
    elif n%3==0:c.tap('E',.09)
    if n%7==6:c.tap(str((3,4,1,2)[(n//7)%4]),.085)
    c.button('L',True)
    try:c.hold(.53)
    finally:c.button('L',False)
    c.hold(.085)
def wild_combat(c,j):
    entered=False
    for _ in range(7):
        a=c.grab()
        if exploring(a):
            if j.data.get('wild_active'):
                j.move('verify_wolf','野外重新出现探索界面，复核掉落',wild_active=False,wolf_groups=j.data['wolf_groups']+1)
                return
            j.move('wolf_scan','恢复野外定位')
            return
        if hud(a):
            entered=True
            break
        c.hold(.45)
    ensure(entered,'未核实狼人交战界面')
    j.move('wolf_fight','区域内检测到战斗，保持输出',wild_active=True)
    lost=0
    for i in range(115):
        a=c.grab()
        if exploring(a):
            c.hold(.48)
            if exploring(c.grab()):
                c.hold(1.8)
                j.move('verify_wolf','已返回野外，等待入账',wild_active=False,wolf_groups=j.data['wolf_groups']+1)
                return
        if i%5==0 or lost:
            if not hud(a):
                lost+=1
                if lost>9:break
                c.hold(.35)
                continue
            lost=0
        attack(c,i)
    raise Stop('本段输出结束，保存战斗检查点')
def scan_wolves(c,j):
    a=c.grab()
    if not exploring(a):
        j.move('wolf_fight','检测到场景变化，等待核实战斗')
        return
    here=reliable(c)
    ensure(math.dist((here.x,here.y),j.data['destination'])<103,'偏离狼人聚集区，停止探查')
    if math.dist(WOLF,j.data['destination'])<23:
        for x,y in ((3482,629),(3495,610),(3470,630),(3524,630),(3567,625)):
            target=world_point(x,y)
            for _ in range(5):
                if not exploring(c.grab()):
                    j.move('wolf_fight','喷泉旁遭遇狼人，确认战斗')
                    return
                if here.distance(target)<7:break
                c.walk(here.direction(target),max(.12,min(.82,(here.distance(target)-3)/18)))
                if not exploring(c.grab()):
                    j.move('wolf_fight','狼人已靠近，等待交战界面')
                    return
                try:here=reliable(c,here)
                except Stop:
                    if not exploring(c.grab()):
                        j.move('wolf_fight','喷泉附近进入战斗')
                        return
                    raise
        ensure(here.distance(world_point(*WOLF))<109,'到达巡查边界')
    for _ in range(8):
        v=c.ring(3)
        if not v:break
        if v[0] and v[2]<108:
            direction=('W','WD','D','SD','S','SA','A','WA')[round(v[1]/45)%8]
            c.walk(direction,.4)
            if not exploring(c.grab()):break
        else:break
    if exploring(c.grab()):
        # Use the game's camera mode; only expose an actually verified hostile marker.
        if c.ring(3) and c.lens(0):c.hold(1.6)
    if not exploring(c.grab()):
        j.move('wolf_fight','附近进入遭遇战')
        return
    raise Stop('区域内没有核实到可交战对象，保留位置')

def panel(a):
    return Page(words(a,(1405,10,1910,1038),1.5))
def gate(c,j):
    a=c.grab()
    if exploring(a):
        ensure(entrance(c),'没有识别到燃烧实验入口')
        c.tap('F',.09)
        c.hold(1.85)
        a=c.grab()
    w,e=entry(panel(a))
    b=c.grab()
    w2,e2=entry(panel(b))
    ensure(e==e2 and abs(w2.y-w.y)<4,'精力读数或入口变化')
    def valid(img):
        ensure(same_spot(b,img,(1540,124),75,15) and same_spot(b,img,(1670,932),62,14) and
               same_spot(b,img,(1681,53),45,13),'关卡、精力或花费变化')
    c.tracked(lambda:j.before('trial',energy_before=e,stock=j.data['stock']),
              lambda:c.press_ui(b,w2.point,'燃烧实验·单次30精力',valid))
    c.hold(2.1)

def trial_fight(c,j,a,n):
    title=a[260:282,81:205].copy()
    if n==0 and not j.data.get('advanced'):
        c.tap('W',.46)
        j.move('verify_trial','已接近第一组敌人',advanced=True)
    for i in range(125):
        a=c.grab()
        if score(a[253:290,74:212],title)<.69 or i%7==0:
            n=fight_count(a)
            if n is None:
                for _ in range(8):
                    c.hold(.42)
                    n=fight_count(c.grab())
                    if n!=None:break
            if n==None or n>=7:break
            if n!=j.data.get('kills'):
                j.move('verify_trial',f'燃烧实验战斗 {n}/7',kills=n)
                c.log('已击败 %d/7'%n)
        if i%4==0:c.tap('Q',.09)
        if i%3==0:c.tap('E',.09)
        if i%7==5:c.tap(str([3,4,1,2][(i//7)%4]),.09)
        c.button('L',True)
        try:c.hold(.45)
        finally:c.button('L',False)
        c.hold(.12)
    else:raise Stop('战斗超时，保留战斗进度')
    c.hold(1.2)

def settlement(c,j):
    ensure((j.data.get('pending') or {}).get('kind')=='trial','缺少本轮历练记录')
    for _ in range(5):
        a=c.grab()
        if exploring(a):
            j.move('claim_trial','已回到大世界，检查历练奖励')
            return
        n=fight_count(a)
        if n!=None and n<7:
            trial_fight(c,j,a,n)
            continue
        a,p=c.read()
        p.guard()
        if p.any('历练完成','历练成功','挑战成功','战斗胜利') and p.any('获得奖励','奖励详情','获得物品','获得道具'):
            ensure(not p.any('消耗精力','确认消耗','付费'),'未确认免费退出')
            close=p.find('退出历练','离开历练','返回大世界',region=(180,680,1810,1044),minimum=.76)
            if close:
                c.press_ui(a,close.point,'离开已结算历练')
                read_world(c)
                j.move('verify_stock','已离开历练，检查原液余量')
                return
        c.hold(.7)
    raise Stop('未核实胜利与结算界面，不重复进场')

@lru_cache(maxsize=3)
def near_map(x,y):
    from atlas_store import BASE
    l=object.__new__(Locator)
    l.det=cv2.SIFT_create(contrastThreshold=.017)
    l.mask=locator().mask
    a=cv2.imdecode(np.fromfile(BASE/'assets/map.webp',np.uint8),0)
    x0=max(0,x-300)
    y0=max(0,y-300)
    patch=a[y0:y+300,x0:x+300]
    kp,desc=l.det.detectAndCompute(cv2.resize(patch,None,fx=.73,fy=.73),None)
    l.xy=np.float32([k.pt for k in kp])/.73+np.float32([x0,y0])
    l.matcher=cv2.BFMatcher(cv2.NORM_L2)
    l.matcher.add([desc])
    l.matcher.train()
    return l
def reliable(c,prior=None):
    try:return locator().stable(c)
    except Stop as e:
        if str(e)!='没有获得连续稳定的地面定位，未继续':raise
        if prior is None:
            from atlas_cv import Fix
            d=json.loads((DATA/'上次定位.json').read_text('utf8'))
            prior=Fix(**{k:d[k] for k in Fix.__annotations__})
        local=near_map(round(prior.x/120)*120,round(prior.y/120)*120)
        f=local.stable(c)
        ensure(f.distance(prior)<57,'与上次定位距离不符')
        return f

def choose(stock,d):
    need=decide('厄什栗',40,40,41,stock)
    if need=='claw' and d.get('craft_check')!=d['wolf_groups']:return 'synthesis'
    if need=='claw' and stock[0]<4 and d['energy']<60:return 'fluid'
    return need
def verify_result(d,lvl,cap,stock):
    prev=d.get('pending')
    if not prev:return
    k=prev['kind']
    if k=='trial':
        ensure(stock and stock[0]>prev['stock'][0],'原液数量未增加，本次不重复进场')
    elif k=='craft':
        ensure(stock and stock[2]>prev['stock'][2],'合成数量未增加，不重复扣料')
    elif k=='promote':ensure(cap>=50,'上限没有提升，保留突破核验记录')
    elif k=='xp':ensure(lvl>=d['goal'],'未确认升级，保留经验书核验记录')
    else:raise Stop('未识别的待核对操作')

def inspect_role(c,j):
    d=j.data
    if d.get('pending') and d['pending']['kind'] in ('craft','promote','xp'):
        a,p=c.read()
        if d['pending']['kind'] in ('promote','xp') and xp_page(p):
            c.esc()
            c.hold(1.2)
            a,p=c.read()
        from growth import claw_receipt
        if d['pending']['kind']=='craft' and claw_receipt(a):
            c.esc()
            c.hold(.65)
        elif p.any('合成成功','突破成功','升级成功','已获得','获得物品') and not p.any('是否','支付','购买','确认消耗'):
            p.guard()
            c.esc()
            c.hold(.55)
    try:a,p,lvl,cap=reselect(c,'厄什栗')
    except Stop as e:
        if '选中的是' not in str(e):raise
        a,p,k=observe(c)
        ensure(k=='role' and p.any('角色身份') and p.any('查看手法'),'未确认角色栏')
        # The four party portraits are the first four tabs. Only view a tab;
        # a fresh name/level check is required before any material operation.
        for x in (609,852,732,488):
            ensure(k=='role' and p.any('角色身份'),'已离开角色列表')
            c.press_ui(a,(x,58),'核实队伍角色头像')
            c.hold(.65)
            a,p,k=observe(c)
            if any(w.s.lstrip('·•.。-').split('·')[0]=='厄什栗' and 74<w.x<590 and 58<w.y<126 for w in p.items):
                a,p,lvl,cap=reselect(c,'厄什栗')
                break
        else:raise Stop('当前队伍未找到厄什栗，未操作材料')
    stage=decide('厄什栗',lvl,cap,41)
    stock=None
    if stage=='read_cost':
        a,p,stock=cost_screen(c,a,p)
        prev=d.get('pending')
        if prev and prev['kind']=='craft' and 3<=(prev.get('owned') or 0)<6:d['craft_check']=d['wolf_groups']
        stage=choose(stock,d)
    if stock and d.get('pending') and d['pending']['kind']=='trial' and stock[0]==d['pending']['stock'][0] and not d['pending'].get('claimed'):
        j.move('claim_trial','原液尚未入账，回到历练检查领奖')
        return
    verify_result(d,lvl,cap,stock)
    msg=f'厄什栗 {lvl}/{cap}'
    if stock:msg+='  原液、槲寄生、爪牙 '+str(stock)
    j.clear(stage,msg,level=lvl,cap=cap,stock=stock,advanced=False,kills=None)
    c.log(msg)
    if stage=='done':
        from party_plan import roster
        write_json(DATA/'阵容.json',{**roster(),'厄什栗':lvl})
    elif stage in ('synthesis','fluid','claw','promote'):
        from_cost(c,j,a,p,stock)
    elif stage=='experience':upgrade(c,j,a,p,lvl,cap)

def from_cost(c,j,a,p,stock):
    d=j.data
    stage=d['phase']
    if stage=='fluid':
        ensure(d['energy']<60 and stock[0]<4,'缺少原液或预算条件不匹配')
        material(c,a,FLUID)
        j.move('fire_travel','已选择精馏高温原液的来源',view=None)
    elif stage=='claw':
        ensure(d['wolf_groups']<5,'本轮已核实五组狼人，停止重复追踪')
        c.press_ui(a,(1642,820),'查看铁血爪牙的狼人来源')
        c.hold(.65)
        wolf_link(c,j)
    elif stage=='synthesis':
        np.save(DATA/'爪牙图标.npy',a[791:851,1610:1674],allow_pickle=False)
        icon=material(c,a,CLAW)
        b,q=find_recipe(c,icon)
        ensure(b is not None,'没有识别爪牙图标')
        recipe(c,j,b,q)
    elif stage=='promote':
        c.tracked(lambda:j.before('promote',stock=stock),lambda:promote(c,a,p,stock))
def wolf_link(c,j):
    from growth import inspect_wolf_source
    ensure('已确认' in inspect_wolf_source(c,j.data['stock'][2]),'没有狼人追踪入口')
    j.move('wolf_travel','来源已确认',view=None)
def recipe(c,j,a,p):
    ensure(p.find(CLAW,region=(860,123,1500,219)),'未确认蓝色爪牙配方')
    from growth import fraction
    owned=next((fraction(w.s,3) for w in p.items if 1150<w.x<1300 and 762<w.y<820 and fraction(w.s,3)!=None),None)
    made=c.tracked(lambda:j.before('craft',stock=j.data['stock'],owned=owned),lambda:craft_one(c,a,p))
    if not made:
        j.move('inspect','低阶材料不足或配方未核实',craft_check=j.data['wolf_groups'])
def source(c,j,stage):
    if stage=='plant':raise Stop('槲寄生已不足，保留材料记录')
    a=c.grab()
    if not exploring(a):
        if stage in ('claw','fluid'):
            kind='wolf' if stage=='claw' else 'fire'
            if map_kind(heading(a))==kind:
                j.move(kind+'_travel','地图已经打开，继续核对来源',view=None)
                return
        a,p,k=observe(c)
        if stage in ('synthesis','fluid','claw') and k=='promotion' and tuple(j.data.get('stock') or ())==counts(a):
            return from_cost(c,j,a,p,counts(a))
        if stage=='fluid' and k=='item' and p.any(FLUID):
            from growth import item_link
            item_link(c,FLUID,None)
            j.move('fire_travel','确认原液获取途径',view=None)
            return
        if stage=='synthesis' and k=='synthesis' and p.find('珍稀的铁血爪牙',region=(860,123,1500,219)):
            roi=a[463:551,1508:1600].astype(np.int16)
            ensure(((roi[:,:,0]>roi[:,:,2]*1.28)&(roi[:,:,0]>58)).sum()>120,'没有蓝色爪牙配方标记')
            c.press_ui(a,(1551,509),'核对蓝色配方')
            c.hold(.6)
            b,q,k=observe(c)
            ensure(k=='synthesis','配方选择未生效')
            return recipe(c,j,b,q)
        if stage=='synthesis' and k in ('item','synthesis') and (DATA/'爪牙图标.npy').is_file():
            from growth import item_link
            icon=np.load(DATA/'爪牙图标.npy',allow_pickle=False)
            if k=='item':item_link(c,CLAW,icon)
            if k!='synthesis' or not p.find(CLAW,region=(860,123,1500,219)):
                a,p=find_recipe(c,icon)
                ensure(a is not None,'没有核实低阶配方')
            return recipe(c,j,a,p)
        if stage=='claw' and k=='item' and p.any(CLAW):
            return wolf_link(c,j)
        if stage=='synthesis' and k=='synthesis' and p.find(CLAW,region=(860,123,1500,219)):
            return recipe(c,j,a,p)
    inspect_role(c,j)

def return_to_field(c):
    for _ in range(7):
        a=c.grab()
        if exploring(a):return
        a,p,k=observe(c)
        if k in ('promotion','menu','role'):
            c.esc()
            c.hold(.63)
        elif k=='unknown':c.hold(.65)
        else:raise Stop('不是已核实的菜单或角色页')
    raise Stop('无法核实野外画面')
def claim_trial(c,j):
    ensure(j.data['pending']['kind']=='trial','没有历练记录')
    a=c.grab()
    if not exploring(a):
        q=Page(words(a,(421,250,1488,841)))
        if q.any('放弃奖励') and q.any('领取奖励'):
            j.move('trial_reward','恢复已打开的领奖页')
            return
    return_to_field(c)
    here=reliable(c)
    ensure(math.dist((here.x,here.y),FIRE)<105,'已离开燃烧实验')
    for _ in range(10):
        a=c.grab()
        msg=Page(words(a,(794,275,1559,827),1.4))
        msg.guard()
        if msg.any('领取','奖励','结算','开启历练'):break
        goal=world_point(*FIRE)
        if here.distance(goal)<5:break
        c.walk(here.direction(goal),max(.095,min(.87,(here.distance(goal)-3)/18)))
        here=reliable(c,here)
    j.move('claim_trial','回到历练场确认交互',at=[here.x,here.y])
    def can_claim(img):
        q=Page(words(img,(865,419,1477,743),1.8))
        q.guard()
        return exploring(img) and q.find('领取奖励',region=(988,438,1348,679),minimum=.57) and not q.any('交谈','开启历练','购买')
    ensure(can_claim(a) and can_claim(c.grab()),'未见前一场的领取奖励，不重新进场')
    c.tap('F',.09)
    c.hold(1.25)
    j.move('trial_reward','已打开燃烧实验领奖入口')

def single_reward(a,z):
    import re
    q=Page(words(a,(395,193,1545,872),z))
    q.guard()
    ensure(q.find('领取奖励',region=(468,244,680,356)) and q.any('可消耗精力领取对应奖励') and
           q.find('放弃奖励',region=(622,715,948,828),minimum=.61),'不是燃烧实验精力结算页')
    pay=q.find('领取奖励',region=(1011,708,1310,820),minimum=.71)
    ensure(pay and not q.any('补充','购买','额外','道具','付费','兑换'),'领取按钮不明确')
    rows=[''.join(w.s for w in q.items if abs(w.y-y)<23 and 683<w.x<1132) for y in (480,616)]
    ensure(all('消耗' in s and '获取' in s for s in rows) and re.findall(r'\d+',rows[0])==['30'] and
           re.findall(r'\d+',rows[1])==['60','2'],'无法区分单次和双倍奖励')
    def selected(y):
        b=a[y-24:y+24,1287:1340].astype(np.int16)
        return int(((b[:,:,2]>175)&(b[:,:,1]>132)&(b[:,:,0]<160)).sum())
    ensure(selected(480)>72 and selected(613)<12,'未选中单次 30 精力')
    return pay
def pay_trial(c,j):
    from growth import fraction
    d=j.data
    rec=d['pending']
    ensure(rec and rec['kind']=='trial' and not rec.get('claimed') and 0<d['energy']<=60,'本场已提交领奖或超出预算')
    a=c.grab()
    w=single_reward(a,1.)
    b=c.grab()
    w2=single_reward(b,1.6)
    ensure(abs(w.y-w2.y)<4,'领奖窗口正在移动')
    e=next((fraction(w.s.rstrip('+'),240) for w in words(b,(1520,1,1905,103),1.65) if '/240' in w.s and w.score>.69),None)
    ensure(e and e>=rec['energy_before'] and 30<=e<=240,'领取前的精力已变化，暂停核对')
    def valid(img):
        ensure(all(same_spot(b,img,pt,38,16) for pt in [(1313,480),(1313,613),(815,481),(1786,62)]),'精力或选项变化')
    def record():
        j.move('receipt','已提交单倍奖励，核实到账',pending={**rec,'claimed':True,'before_payment':e})
    c.tracked(record,lambda:c.press_ui(b,w2.point,'只领单倍奖励，消耗30现有精力',valid))
    c.hold(1.6)
def receipt(c,j):
    ensure(j.data.get('pending') and j.data['pending'].get('claimed'),'没有待核对的领取记录')
    a,p=c.read()
    p.guard()
    if p.any('历练成功') and p.any('退出历练'):
        end=exit_only(p)
        other=exit_only(Page(words(a,(425,134,1445,1049),1.6)))
        ensure(abs(end.x-other.x)<5,'退出按钮不稳定')
        c.press_ui(a,end.point,'退出已结算历练',lambda b:ensure(same_spot(a,b,(960,244),65,18),'历练回执变化'))
        read_world(c)
    elif p.any('已获得','获得奖励','历练完成') and p.any('点击空白区域关闭','点击任意位置','点击空白处关闭'):
        c.esc()
        c.hold(.65)
    elif not exploring(a):
        ensure(classify(p) in ('menu','role','promotion'),'仍需核对历练回执，不重复点击')
    j.move('verify_stock','已领取，核实突破材料')

def exit_only(p):
    p.guard()
    close=p.find('退出历练',region=(525,951,894,1036),minimum=.68)
    ensure(close and p.find('历练成功',region=(810,167,1105,277)) and p.find('再来一次',region=(1005,954,1410,1034)),
           '未能区分退出与再来一次')
    return close

def upgrade(c,j,a,p,lvl,cap):
    from growth import single_label
    ensure(lvl==40 and cap==50,'只支持 40 突破后升 41')
    w=single_label(p,['角色升级','搭档升级','升级','提升等级','等级提升','潜质升级','提升阅历','阅历提升'],(212,925,641,1035))
    j.move('xp_materials','已确认厄什栗 40/50，查看升级预览')
    c.press_ui(a,w.point,'查看普通角色经验书')
    c.hold(1.1)

def xp_page(p):
    p.guard()
    return bool(p.any('消耗材料') and p.find('自动置入',region=(1310,684,1893,785),minimum=.59) and
                p.find('提升阅历',region=(1315,933,1900,1045),minimum=.61) and
                not p.any('突破','行装','动机','一键添加','兑换','购买','补充','替代'))
def prepare_xp(c,j):
    a,p=c.read()
    if classify(p)=='role' or exploring(a):
        return inspect_role(c,j)
    ensure(xp_page(p) and j.data.get('level')==40 and j.data.get('cap')==50,'缺少厄什栗突破复核')
    for _ in range(28):
        a,q,taken,exp=xp_status(c,j)
        ensure(exp==taken[0]*2000+taken[1]*5000,'经验值和书本数量不匹配')
        target=xp_plan(j.owned,j.allow_blue)
        ensure(all(n<=lim for n,lim in zip(taken,target)),'当前选择超过计划')
        if taken==target:
            j.move('xp_confirm','已预选恰好 50000 经验，复核目标',books=list(taken))
            return
        i=0 if taken[0]<target[0] else 1
        if j.allow_blue and target[1] and taken[0]==1 and taken[1]==0:i=1
        ensure(i==0 or j.allow_blue,'没有蓝色经验书授权')
        ensure(q.any('2729') and q.any('304') and q.any('414'),'厄什栗当前属性未核实')
        dest=(1408 if i==0 else 1524,827)
        c.log(f'已选绿色 {taken[0]}/{target[0]} 蓝色 {taken[1]}/{target[1]} 阅历 {exp}')
        c.press_ui(a,dest,'选择一本'+('绿色入门书' if not i else '蓝色进阶书'),
                   lambda b:ensure(same_spot(a,b,(1422,151),32,19) and same_spot(a,b,(1648,869),41,12),'升级预览变化'))
        c.hold(.22)
    raise Stop('经验材料预选达到上限')

def xp_plan(owned,allow_blue):
    # Prefer the lowest rarity, then solve exactly without overfilling.
    for blue in range(min(10,owned[1] if allow_blue else 0)+1):
        n=50000-5000*blue
        if n%2000==0 and n//2000<=owned[0]:return (n//2000,blue,0,0)
    raise Stop('获准的经验书不够凑满 50000，不选用其他等级')
def book_counts(q):
    import re
    taken=[];owned=[]
    for x in (1433,1549,1660,1781):
        pair=next((re.fullmatch(r'(\d{1,4})[/／](\d{1,5})',w.s) for w in q.items
                   if abs(w.x-x)<40 and abs(w.y-872)<17 and '/' in w.s and w.score>.57),None)
        if not pair:return
        n,total=map(int,pair.groups())
        if n>total:return
        taken.append(n)
        owned.append(total)
    return tuple(taken),tuple(owned)
def xp_status(c,j):
    import re
    a=c.grab()
    q=Page(words(a,(1310,17,1909,1042)))
    ensure(xp_page(q),'未能确认当前经验预览')
    info=book_counts(q)
    if not info:info=book_counts(Page(words(a,(1330,778,1868,902),1.61)))
    ensure(info,'未看清四档已选经验材料')
    taken,owned=info
    ensure(taken[2:]==(0,0) and (j.allow_blue or taken[1]==0),'选中了未获准材料')
    exp=next((int(w.s[1:]) for w in q.items if re.fullmatch(r'\+\d+',w.s) and 1720<w.x<1900 and 106<w.y<151),None)
    if sum(taken)==0:exp=0
    ensure(exp is not None and q.find('0/50000',region=(1733,139,1896,189),minimum=.59),'当前经验或预计增加值不清晰')
    green=a[862:885,1368:1448].mean(axis=(0,1))
    blue=a[862:885,1484:1564].mean(axis=(0,1))
    ensure(green[1]>max(green[0],green[2])+6 and blue[0]>blue[1]+5 and blue[1]>blue[2]+2,'经验材料顺序变化')
    j.owned=owned
    return a,q,taken,exp

def xp_bill(p,books,allow):
    ensure(xp_page(p),'离开角色升级页')
    info=book_counts(p)
    ensure(info and tuple(books)==info[0]==xp_plan(info[1],allow),'经验书和计划不一致')
    ensure(p.find('40>41','40＞41','40→41',region=(1360,105,1555,177),minimum=.7) and
           p.find('+50000',region=(1770,110,1897,165),minimum=.70) and
           p.find('0/50000',region=(1733,139,1896,189),minimum=.67),'预览目标不是 40 升 41')
    ensure(all(p.find(s,region=(1627,y-16,1732,y+16),minimum=.52) for s,y in [('2729',215),('304',251),('414',289)]),
           '角色基础属性与厄什栗不符')
    ensure(p.find('12,000','12000',region=(1590,900,1765,947),minimum=.72) and
           any(1580<w.x<1747 and 20<w.y<96 and w.s.replace(',','').isdigit() and int(w.s.replace(',',''))>=12000 and w.score>.66 for w in p.items),
           '升级费用或余额不符')
    return p.find('提升阅历',region=(1378,945,1883,1037),minimum=.71)
def xp_confirm(c,j):
    d=j.data
    ensure(d.get('level')==40 and d.get('cap')==50 and d['character']=='厄什栗' and d['goal']==41,'角色断点异常')
    a,q,taken,exp=xp_status(c,j)
    if sum(taken)==0:
        j.move('xp_materials','选书已重置，重新核对')
        return
    w=xp_bill(q,d['books'],j.allow_blue)
    b=c.grab()
    w2=xp_bill(Page(words(b,(1310,17,1909,1042),1.5)),d['books'],j.allow_blue)
    ensure(w and w2 and exp==50000 and abs(w2.y-w.y)<3,'升级前复核未通过')
    def valid(img):
        ensure(all(same_spot(b,img,pt,37,13) for pt in ((1468,151),(1660,925),(1427,872),(1550,872),(1658,872),(1782,872),(1830,137),(1684,215))),'角色等级、材料或费用发生变化')
    c.tracked(lambda:j.before('xp',books=taken,cost=12000),lambda:c.press_ui(b,w2.point,'厄什栗提升阅历至41级',valid))
    c.hold(2.6)
