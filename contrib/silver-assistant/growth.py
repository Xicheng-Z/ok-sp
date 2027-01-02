"""Screen-verified actions on the active character only."""
import time,re
from client import ROOT,Stop,gui,api,down,con
from vision import Page,words,exploring,same_spot
from tasks import role_info

def begin_idle(c,timeout=90):
    until=time.monotonic()+timeout
    stable=None
    while time.monotonic()<until:
        c.check()
        pt=api.GetCursorPos()
        under=gui.WindowFromPoint(pt)
        key=pt,under,gui.GetForegroundWindow()
        if not under or under==c.hwnd or any(down(k) for k in (con.VK_LBUTTON,con.VK_RBUTTON,con.VK_MBUTTON)):
            stable=None
        elif stable!=key:
            stable=key
            t=time.monotonic()
        elif time.monotonic()-t>1.35:
            c.begin()
            return
        c.sleep(.14)
    raise Stop('未找到稳定的后台操作时段，未点击')
def ensure(value,reason):
    if not value:raise Stop(reason)
def selected(c):
    a=c.grab()
    if exploring(a):
        c.esc()
        c.hold(1.4)
        a=c.grab()
    p=Page(words(a,(210,320,1660,683),1.3))
    p.guard()
    w=p.find('角色',region=(610,430,725,512),minimum=.62)
    if w and p.any('地图') and p.any('背包'):
        c.press_ui(a,w.point,'查看所选角色')
        c.hold(1.42)
    a,p=c.read()
    p.guard()
    info=role_info(a,p)
    if not (info and info[1] and info[2] and info[0]!='当前角色'):
        c.hold(.45)
        a,p=c.read()
        p.guard()
        info=role_info(a,p)
    ensure(info and info[1] and info[2] and info[0]!='当前角色','未核实选中角色和等级')
    return a,p,info
def inspect(c):
    a,p,(name,lvl,cap)=selected(c)
    return f'{name} 等级 {lvl}/{cap}  '+('需要先检查突破条件' if lvl>=cap else '可检查普通经验材料')

def requirements(c):
    a,p,(name,lvl,cap)=selected(c)
    ensure(lvl==cap,'当前未到等级上限')
    w=p.find('潜质突破',region=(215,928,630,1035),minimum=.75)
    ensure(w and not p.any('材料消耗','所需材料','确认突破','是否消耗'),'未核实角色详情入口')
    c.press_ui(a,w.point,'查看潜质突破要求')
    c.hold(1.1)
    b,q=c.read()
    q.guard()
    return name+f' {lvl}/{cap} '+q.text[:110]


import cv2,numpy as np
from atlas_store import DATA,write_json
from background import packed
from vision import score
from tasks import book_page,book_target,BOOK

CLAW='完整的铁血爪牙'
FLUID='精馏高温原液'
COST=30000
BILL=(4,10,5)
def classify(p):
    p.guard()
    if p.any('确认消耗','一键合成','自动购买','体力恢复','补充精力','确认兑换','使用凭证'):return 'stop'
    if p.any('道具详情') and p.any('获得途径'):return 'item'
    if p.any('材料合成') and p.any('所需材料','合成数量'):return 'synthesis'
    if p.any('消耗材料') and p.any('40/40') and p.any('40/50') and p.any('潜质突破'):return 'promotion'
    if p.any('角色身份') and p.any('查看手法','战技输出'):return 'role'
    if p.any('角色升级','搭档升级') and p.any('升级材料','自动添加','选择材料','一键添加'):return 'level'
    if p.any('燃烧实验') and p.any('潜质探索','推荐等级','开始挑战'):return 'trial'
    if p.any('背包') and p.any('地图') and p.any('角色'):return 'menu'
    return 'unknown'

def fraction(text,need=None):
    match=re.fullmatch(r'(\d{1,5})[/／](\d{1,4})',text.strip().replace(' ',''))
    if not match:return None
    n,d=map(int,match.groups())
    return n if d and (need is None or need==d) else None

def counts(a):
    import vision
    if vision.engine is None:
        from rapidocr_onnxruntime import RapidOCR
        vision.engine=RapidOCR(use_angle_cls=False)
    out=[]
    for (l,r),need in zip(((1419,1460),(1505,1582),(1650,1691)),BILL):
        im=a[861:884,l:r]
        b,g,red=cv2.split(im.astype(np.int16))
        deficit=(red>135)&(red>g*1.7)
        mask=deficit|(im.min(axis=2)>150)
        imgs=[]
        for view in (im,cv2.cvtColor(np.uint8(mask)*255,cv2.COLOR_GRAY2BGR)):
            for k in (0,2,4):
                f=cv2.copyMakeBorder(view,k,k,k+2,k+2,cv2.BORDER_REPLICATE)
                imgs.append(cv2.resize(f,None,fx=3,fy=3))
        hits=vision.engine.text_recognizer(imgs)[0]
        ns=[fraction(t,need) for t,conf in hits if conf>.59 and fraction(t,need)!=None]
        ensure(len(ns)>=2 and len(set(ns))==1,'第 %d 种材料余量不清楚'%(len(out)+1))
        ensure((ns[0]<need)==(deficit.sum()>22),'数量与缺料提示不一致')
        out.append(ns[0])
    return tuple(out)
def decide(name,lvl,cap,goal,stock=None):
    ensure(0<lvl<=cap<=99 and 1<=goal<=99,'等级异常')
    if lvl>=goal:return 'done'
    if lvl<cap:return 'experience'
    if name!='厄什栗' or cap!=40:return 'unknown_cap'
    if stock is None:return 'read_cost'
    ensure(len(stock)==3 and all(type(n)==int and n>=0 for n in stock),'材料数量错误')
    if stock[2]<5:return 'claw'
    if stock[1]<10:return 'plant'
    if stock[0]<4:return 'fluid'
    return 'promote'

def single_label(p,labels,box):
    l,t,r,b=box
    hits=[w for w in p.items if w.s in labels and w.score>=.70 and l<=w.x<=r and t<=w.y<=b]
    ensure(len(hits)==1,'未核实唯一按钮 '+' / '.join(labels))
    return hits[0]
def observe(c):
    a,p=c.read()
    if p.any('材料合成') and p.any('所需材料') and p.find('材料不足',region=(1030,939,1364,1038)):
        # Reading an unavailable recipe is allowed. Never submit it.
        other=Page([w for w in p.items if w.s!='材料不足'])
        other.guard()
        return a,p,'synthesis'
    p.guard()
    if p.any('消耗材料','潜质突破') and p.any('生命值','40/50') and not p.any('查看手法'):
        p=Page(p.items+words(a,(1315,713,1900,1044),2)+words(a,(1315,190,1900,293),1.6))
    return a,p,classify(p)
def reselect(c,who):
    for _ in range(8):
        a,p,state=observe(c)
        if state=='unknown' and not exploring(a):
            c.hold(.55)
            continue
        c.log('养成识别 '+state)
        if state in ('synthesis','item','promotion'):
            if state=='item':ensure(p.any(CLAW,FLUID),'当前是其他物品')
            c.esc()
            continue
        a,p,info=selected(c)
        name,lvl,cap=info
        ensure(name.split('·')[0]==who or (who=='侦探' and name in ('海基','雾宁','侦探·海基','侦探·雾宁')),f'选中的是 {name}，需要 {who}，不会换人')
        return a,p,lvl,cap
    raise Stop('未能返回当前角色界面')
def cost_screen(c,a,p):
    btn=single_label(p,['潜质突破'],(210,928,631,1034))
    ensure(not p.any('消耗材料','所需材料','确认突破'),'当前不是角色详情')
    c.press_ui(a,btn.point,'检查突破条件')
    c.hold(1.1)
    frame,q,state=observe(c)
    ensure(state=='promotion','未核实 40 级突破面板')
    stock=counts(frame)
    return frame,q,stock

def material(c,a,item):
    x=1642 if item==CLAW else 1408
    icon=a[791:851,x-32:x+32].copy()
    c.press_ui(a,(x,820),'核对 '+item)
    c.hold(.5)
    return item_link(c,item,icon)
def item_link(c,item,icon):
    for i in range(2):
        b=c.grab()
        p=Page(words(b,(380,153,1510,1004),1.4))
        ensure(classify(p)=='item' and p.any(item),'道具名或来源不符')
        if item==CLAW:
            w=p.find('合成',region=(828,550,1000,741),minimum=.61)
            alt=Page(words(b,(802,482,1440,770),2.3)).find('合成',region=(828,550,1000,741),minimum=.61)
            ensure(w and alt and abs(w.y-alt.y)<=4 and p.any('狼人'),'合成来源不明')
            c.press_ui(b,w.point,'查看合成清单')
            c.hold(1)
            return icon
        if p.any('燃烧实验'):
            w=next((w for w in p.items if '燃烧实验' in w.s and 830<w.x<1420 and 533<w.y<747),None)
            ensure(w,'未核实燃烧实验入口')
            c.press_ui(b,w.point,'查看燃烧实验')
            c.hold(1.4)
            return icon
        if i==0:c.wheel(False,7)
    raise Stop('未看到可用副本，未兑换材料')

def best_recipe(a,icon):
    base=cv2.cvtColor(a[117:1005,27:472],cv2.COLOR_BGR2GRAY)
    template=cv2.cvtColor(icon,cv2.COLOR_BGR2GRAY)
    best=(0,None)
    for scale in (.88,1.,1.12,1.22,1.30,1.39,1.45,1.51,1.6):
        t=cv2.resize(template,None,fx=scale,fy=scale)
        _,s,_,(x,y)=cv2.minMaxLoc(cv2.matchTemplate(base,t,cv2.TM_CCOEFF_NORMED))
        if s>best[0]:best=s,(x+t.shape[1]//2+27,y+t.shape[0]//2+117)
    return best

def find_recipe(c,icon):
    peak=0
    with np.load(ROOT/'recipe_title.npz',allow_pickle=False) as d:title=d['title']
    prev=None
    for step in range(10):
        a=c.grab()
        ensure(score(a[32:104,88:240],title)>.85,'已离开合成清单')
        s,pt=best_recipe(a,icon)
        peak=max(peak,s)
        c.log(f'第 {step+1} 屏配方匹配 {s:.2f}')
        if s>.73 and pt and any(abs(pt[0]-x)<24 for x in (104,249,392)):
            c.press_ui(a,pt,'按图标核对爪牙配方')
            c.hold(.4)
            b,q,state=observe(c)
            if state=='synthesis' and q.find('珍稀的铁血爪牙',region=(872,125,1482,210)):
                # The lower icon is the blue recipe. Confirm the blue ring before changing tabs.
                roi=b[463:551,1508:1600].astype(np.int16)
                ensure(((roi[:,:,0]>roi[:,:,2]*1.28)&(roi[:,:,0]>58)).sum()>120,'没有蓝色配方标记')
                c.press_ui(b,(1551,509),'检查蓝色爪牙配方')
                c.hold(.6)
                b,q,state=observe(c)
            ensure(state=='synthesis' and q.find(CLAW,region=(872,125,1482,210)),'配方标题和目标不符，未合成')
            return b,q
        if prev is not None and score(a[165:930,37:467],prev)>.994:break
        prev=a[165:930,37:467]
        c.guard_pointer()
        x,y=c.aim((261,704))
        for _ in range(14):
            c.guard_pointer()
            c.post(con.WM_MOUSEWHEEL,(-120&65535)<<16,packed(x+c.box[0],y+c.box[1]))
            c.hold(.075)
        c.hold(.65)
    return None,round(peak,2)

def craft_one(c,a,p):
    if p.any('材料不足'):return False
    p.guard()
    ensure(p.find(CLAW,region=(856,130,1512,214)),'合成目标不符')
    ensure(any(re.fullmatch('合成数量[:：]1',w.s) for w in p.items) and not p.any('消耗','购买','兑换','替代','自动选择'),'未确认单件无额外消耗合成')
    owned=next((fraction(w.s,3) for w in p.items if 1150<w.x<1300 and 762<w.y<820 and fraction(w.s,3)!=None),None)
    if owned is None or owned<3:return False
    btn=(1043,954,1360,1028)
    w=Page(words(a,(909,653,1593,1050),1.46)).find('合成',region=btn,minimum=.61)
    alt=Page(words(a,(909,653,1593,1050),2))
    other=alt.find('合成',region=btn,minimum=.61)
    ensure(w and other and abs(w.y-other.y)<4 and alt.any('合成数量：1','合成数量:1') and
           any(fraction(z.s,3)==owned and 762<z.y<820 for z in alt.items),'未复核单件合成按钮与余量')
    title=p.find(CLAW,region=(856,130,1512,214))
    c.press_ui(a,w.point,'用低阶材料合成一份爪牙',lambda b:ensure(same_spot(a,b,title.point,70,15),'配方变化'))
    c.hold(.8)
    b,q,k=observe(c)
    if not (q.any(CLAW) and q.any('已获得','合成成功','获得物品')):
        ensure(claw_receipt(b) or claw_receipt(c.grab()),'合成后未核实回执，不重试')
    c.esc()
    return True

def promote(c,a,p,stock):
    ensure(stock[0]>=4 and stock[1]>=10 and stock[2]>=5,'突破材料不足')
    ensure(p.any('40/40') and p.any('40/50') and not p.any('替代','购买','兑换','补充','自动合成'),'突破目标变化')
    ensure(p.find('30,000','30000','消耗30,000',region=(1595,900,1735,952),minimum=.74),'突破花费不明')
    balance=next((int(w.s.replace(',','')) for w in p.items if 1600<w.x<1740 and 25<w.y<101 and w.s.replace(',','').isdigit() and w.score>.80),0)
    if not balance:
        vals=[]
        for z in (1.6,2.1):
            vals.append(next((int(w.s.replace(',','')) for w in words(a,(1525,8,1795,117),z)
                if 1600<w.x<1740 and 25<w.y<101 and w.s.replace(',','').isdigit() and w.score>.67),0))
        if vals[0]==vals[1]:balance=vals[0]
    ensure(balance>=COST,'盎司不足或无法核实')
    w=single_label(Page(words(a,(1315,906,1900,1045),2)),['潜质突破'],(1370,946,1870,1041))
    b,q,state=observe(c)
    ensure(state=='promotion' and counts(b)==stock and q.any('30,000','30000'),'材料或盎司变化')
    c.press_ui(b,w.point,'厄什栗 40 级突破',lambda img:ensure(same_spot(b,img,(1651,926),54,11),'费用变化'))
    c.hold(2.1)
    _,q,state=observe(c)
    ensure((q.any('突破成功','已突破','40/50') or (q.any('自动置入') and q.any('提升阅历'))) and state!='promotion','突破未见回执，停止复核')


# The generic route can consume one normal book per run. This is a ceiling,
# not an inferred price. The calibrated 40 -> 41 route requires the exact bill.
XP_LIMIT=12000

class GoalUnmet(Stop):
    """A verified step ended below the requested level."""

class TrainingPending(Stop):
    """There may be an outstanding payment or item operation."""

def _checkpoint(path):
    import json
    try:
        record=json.loads(path.read_text('utf8'))
    except FileNotFoundError:
        return {}
    except (ValueError,OSError) as exc:
        raise TrainingPending(path.name+' 无法读取，请核验原记录') from exc
    if not isinstance(record,dict) or not isinstance(record.get('character'),str):
        raise TrainingPending(path.name+' 记录不完整，请先核验')
    return record

def _training_records(who):
    # Read only. Creating Journal() here would initialize or reset the file.
    general=_checkpoint(DATA/'养成记录.json')
    special=_checkpoint(DATA/'厄什栗断点.json') if who=='厄什栗' else {}
    if special and (special.get('format')!=1 or special['character']!=who or
                    special.get('goal')!=41 or 'pending' not in special or not isinstance(special.get('phase'),str)):
        raise TrainingPending('厄什栗断点不完整，请先核验')
    if special:
        phase=special['phase']
        pending=special['pending']
        expected={'verify_craft':'craft','verify_promote':'promote','verify_xp':'xp',
                  'verify_trial':'trial','claim_trial':'trial','trial_reward':'trial',
                  'receipt':'trial','verify_stock':'trial'}.get(phase)
        if expected or pending is not None:
            if not expected or not isinstance(pending,dict) or pending.get('kind')!=expected:
                raise TrainingPending('厄什栗断点的待核验操作与任务步骤不符')
    return general,special

def _trial_pending(record):
    return bool(record.get('submitted') and record.get('settled') is not True)

def training_pending(who):
    try:
        general,special=_training_records(who)
    except TrainingPending:
        return True
    return (general.get('pending') is not None or _trial_pending(general) or
            special.get('pending') is not None)

def check_training(who,goal):
    """Only the original route can reconcile its own unsettled operations."""
    general,special=_training_records(who)
    dedicated=who=='厄什栗' and goal==41
    if special.get('pending') is not None:
        if not dedicated:
            raise TrainingPending('厄什栗 41 级断点有操作待核验，请先核对原任务')
    if general.get('pending') is not None or _trial_pending(general):
        # The generic route has one shared journal. Other characters must not overwrite it.
        if dedicated or general['character']!=who or general.get('target')!=goal:
            raise TrainingPending('养成记录有操作待核验，请先核对原角色和目标')
    return general

def _submit(c,run,kind,action,**details):
    def record():
        if run.get('pending') is not None:
            raise TrainingPending('上一次消耗尚未核验')
        run['pending']=dict(kind=kind,**details)
        write_json(DATA/'养成记录.json',run)
    return c.tracked(record,action)

def _verified(run):
    run['pending']=None
    write_json(DATA/'养成记录.json',run)

def _level_result(who,after,goal):
    if after<goal:
        raise GoalUnmet(f'{who} 已升至 {after} 级，目标 {goal} 级未达，本轮不追加消耗')
    return f'{who} 已升至 {after} 级'

def _verify_pending(c,run):
    """Re-read a same-target receipt without retrying the pending action."""
    who=run['character']
    pending=run['pending']
    a,p,lvl,cap=reselect(c,who)
    kind=pending['kind']
    if kind=='xp':
        ensure((lvl,cap)==(pending['level'],pending['cap']),'未核实上次升级结果，不重试')
        _verified(run)
        return _level_result(who,lvl,run['target'])
    if kind=='promote':
        ensure((lvl,cap)==(40,50),'未核实上次突破结果，不重试')
    elif kind=='craft':
        ensure((lvl,cap)==(40,40),'上次合成结果不明')
        _,_,stock=cost_screen(c,a,p)
        ensure(stock[2]==pending['before']+1,'上次合成后数量不符，不重试')
    else:
        raise TrainingPending('未知养成记录，请核验')
    _verified(run)
    raise GoalUnmet(f'{who} 上次操作已核实，尚未达到 {run["target"]} 级，本轮不追加消耗')

def level_preview(p,lvl,cap,target):
    arrows=[w for w in p.items if re.search('[→＞>]',w.s)]
    ensure(len(arrows)==1 and arrows[0].score>=.70,'升级预览缺失或不唯一')
    m=re.fullmatch(r'([1-9][0-9]?)(?:[/／]([1-9][0-9]?))?[→＞>]([1-9][0-9]?)(?:[/／]([1-9][0-9]?))?',arrows[0].s)
    ensure(m and int(m[1])==lvl and int(m[3])==target==lvl+1<=cap and
           (m[2],m[4]) in ((None,None),(str(cap),str(cap))),'升级预览的起始、目标等级或上限不符')
    return arrows[0]

def ounce_bill(p,*,exact=None):
    # Price and balance occupy separate rows. Never assemble a number from OCR fragments.
    def amount(row,pattern,minimum):
        ensure(len(row)==1 and row[0].score>=minimum,'盎司费用或余额缺失、不清晰或不唯一')
        m=re.fullmatch(pattern,row[0].s)
        ensure(m,'盎司金额格式不明确')
        return int(m[1].replace(',',''))
    number=r'([1-9][0-9]{0,8}|[1-9][0-9]{0,2}(?:,[0-9]{3}){1,2})'
    balance=[w for w in p.items if 1580<=w.x<=1747 and 20<=w.y<=96]
    fees=[w for w in p.items if 1500<=w.x<=1800 and 900<=w.y<=950 and w.s!='消耗']
    total=amount(balance,r'(?:盎司[:：]?)?'+number,.66)
    if exact is None:
        ensure(all(w in balance or w in fees for w in p.items if '盎司' in w.s),'存在其他盎司读数')
        # In the generic layout the currency must be explicit in the cost field.
        pattern=r'(?:消耗盎司|盎司消耗|盎司)[:：]?'+number
        if len(fees)==1 and fees[0].s.endswith('盎司'):
            pattern=r'(?:消耗[:：]?)?'+number+'盎司'
    else:
        # Calibrated Ash panel uses an icon and a bare number in this row.
        pattern=number
    fee=amount(fees,pattern,.72)
    ensure(fee<=total and (fee<=XP_LIMIT if exact is None else fee==exact),'盎司不足或升级费用超限')
    return fee,total

def experience_preview(q,who,lvl,cap,target):
    ensure(classify(q)=='level' and q.any(who) and not q.any('溢出','突破','材料不足','购买','消耗道具','高级经验','特级经验'),'材料选择未核实，未升级')
    ensure(q.any('普通经验','普通角色经验'),'未核实普通经验材料标签')
    selected=[v for v in q.items if re.fullmatch(r'[×xX]\d+',v.s)]
    ensure(len(selected)==1 and selected[0].s[1:]=='1' and selected[0].score>=.70,'材料份数不明确')
    ensure(not q.any('银币','付费','兑换','晶体','消耗精力'),'升级费用未核实')
    level=level_preview(q,lvl,cap,target)
    fee,total=ounce_bill(q)
    action=single_label(q,['升级','确认升级'],(130,730,1870,1045))
    return action,level,selected[0],fee,total

def experience(c,who,a,p,lvl,cap,goal,run):
    ensure(BOOK.is_file(),'未标定普通经验材料，不使用一键添加')
    w=single_label(p,['角色升级','升级','提升等级'],(212,925,641,1035))
    c.press_ui(a,w.point,'查看升级材料')
    c.hold(1.2)
    from atlas_actions import preselect
    a,p,k=observe(c)
    ensure(k=='level' and p.any(who) and not p.any('已选材料','一键升级','立即升级'),'无法确认升级角色或存在已选材料')
    ensure(not any(re.fullmatch(r'[×xX][1-9]\d*',w.s) for w in p.items),'存在已选物品')
    preselect(c)
    target=min(goal,cap,lvl+1)
    _,q,_=observe(c)
    first=experience_preview(q,who,lvl,cap,target)
    b,q,_=observe(c)
    action,level,book,fee,total=experience_preview(q,who,lvl,cap,target)
    ensure((fee,total)==first[3:] and all(u.s==v.s and abs(u.y-v.y)<4 and abs(u.x-v.x)<4
        for u,v in zip(first,(action,level,book))),'升级预览发生变化，未提交')
    def valid(img):
        ensure(all(same_spot(b,img,pt,w,14) for pt,w in
                   ((level.point,76),(book.point,26),((1650,925),142),((1663,62),78))),
               '等级、材料、费用或余额发生变化')
    _submit(c,run,'xp',lambda:c.press_ui(b,action.point,'普通经验材料升级',valid),
            cost=fee,level=target,cap=cap)
    c.hold(1.5)
    _,_,after,new_cap=reselect(c,who)
    ensure((after,new_cap)==(target,cap),'未确认新等级，不重试')
    _verified(run)
    return _level_result(who,after,goal)

def train(c,who,goal):
    last=check_training(who,goal)
    ensure((who,goal)!=('厄什栗',41),'厄什栗 41 级需要专用断点流程')
    if last.get('pending') is not None:
        return _verify_pending(c,last)
    run={'character':who,'target':goal,'events':[]}
    def emit(text):
        run['events'].append(text)
        write_json(DATA/'养成记录.json',run)
        c.log(text)
    snapshot=DATA/'养成记录.json'
    if _trial_pending(last):
        # Pending payments do not expire with the travel cache.
        run=last
        a,p=c.read()
        if exploring(a) or p.any('角色身份','消耗材料') or (p.any('地图') and p.any('角色') and p.any('背包')):
            return reconcile(c,emit,who,goal,run)
        ensure(0<=time.time()-last.get('entered_at',0)<330,'之前的历练已超出有效时间，未重新进入')
        return encounter(c,emit,who,goal,run)
    if (last.get('character')==who and last.get('target')==goal and not last.get('settled') and
            last.get('events') and '燃烧实验' in last['events'][-1] and 0<=time.time()-snapshot.stat().st_mtime<=1200):
        a,p=c.read()
        if ((p.any('燃烧实验') and not p.any('道具详情')) or travel_prompt(p) or
                (p.any('思维图钉') and check_prompt(a)) or (exploring(a) and 'destination' in last)):
            run=last
            return trial(c,emit,who,goal,run)
    prior=None
    missing_claw=False
    for step in range(7):
        a,p,lvl,cap=reselect(c,who)
        if (run.get('pending') or {}).get('kind')=='promote':
            ensure((lvl,cap)==(40,50),'突破后未核实新上限')
            _verified(run)
        if prior is not None:
            ensure((lvl,cap)==(40,40),'角色等级变化，无法核对已提交合成')
        phase=decide(who,lvl,cap,goal)
        emit(f'{who} {lvl}/{cap}，目标 {goal}')
        if phase=='done':return '已达到目标等级，未继续消耗'
        if phase=='experience':return experience(c,who,a,p,lvl,cap,goal,run)
        ensure(phase=='read_cost','尚未校准此角色的突破配方')
        a,p,stock=cost_screen(c,a,p)
        emit('库存 '+', '.join(f'{n}/{d}' for n,d in zip(stock,BILL)))
        if prior is not None:
            ensure(stock[2]==prior+1,'爪牙数量未按预期增加，停止')
            _verified(run)
        phase=decide(who,lvl,cap,goal,stock)
        if phase=='claw' and not missing_claw:
            icon=material(c,a,CLAW)
            b,q=find_recipe(c,icon)
            if b is not None and _submit(c,run,'craft',lambda:craft_one(c,b,q),before=stock[2]):
                prior=stock[2]
                emit('合成回执已核实，返回角色页复查数量')
                continue
            emit('没有可核实的爪牙配方或低阶材料不足，来源为狼人'+(f'，图标匹配 {q}' if b is None else ''))
            missing_claw=True
            prior=None
            continue
        if stock[0]<4:
            run['fluid_before']=stock[0]
            emit('缺少精馏高温原液，查找燃烧实验')
            material(c,a,FLUID)
            return trial(c,emit,who,goal,run)
        if phase=='claw':raise Stop('爪牙不足，暂未核实狼人位置，不盲走')
        if phase=='plant':raise Stop('缺少金枝槲寄生')
        if phase=='promote':
            _submit(c,run,'promote',lambda:promote(c,a,p,stock),cost=COST)
            emit('已收到突破回执')
            prior=None
            continue
    raise Stop('达到单轮养成上限')

def trial_map(p,fast=False):
    p.guard()
    if not (p.find('燃烧实验',region=(1360,14,1670,113),minimum=.63) and p.any('可获得奖励','获得奖励：') and p.any('快速移动' if fast else '追踪')):return False
    cost=next((w.s for w in p.items if '消耗精力' in w.s and 1450<w.x<1820 and 866<w.y<963),None)
    return bool(cost and re.findall('[0-9]+',cost)==['30'] and not p.any('购买','补充','兑换','多倍','次数不足','付费'))
def travel_prompt(p):
    text='是否快速移动到距离最近的思维图钉处并追踪目标'
    return any(w.s.rstrip('?？')==text and 680<w.x<1200 and 450<w.y<586 and w.score>.7 for w in p.items) and p.find('提示',region=(805,310,1120,466),minimum=.60) and not p.any('消耗','花费','充值','购买','兑换','补充','恢复','付费')
def check_prompt(a):
    for z in (1.6,1.24,2):
        p=Page(words(a,(476,277,1499,800),z))
        if travel_prompt(p) and p.find('取消',region=(697,598,913,695),minimum=.54) and p.find('确认',region=(1040,598,1267,695),minimum=.54):return p
    return None
def travel_btn(c,a,p,confirm):
    ensure(travel_prompt(p),'未核实免费追踪提示')
    w=p.find('确认' if confirm else '取消',region=(1040,598,1267,695) if confirm else (697,598,913,695),minimum=.54)
    ensure(w and check_prompt(c.grab()),'前往按钮不稳定')
    c.press_ui(a,w.point,'前往最近图钉' if confirm else '返回目标地图核对坐标',
               lambda b:ensure(same_spot(a,b,(955,530),215,14),'传送提示变化'))
    c.hold(1.2)
def entrance(c):
    a=c.grab()
    if not exploring(a):return False
    p=Page(words(a,(914,399,1488,731),1.85))
    p.guard()
    if p.any('交谈','购买','兑换','拾取'):return False
    title=Page(words(a,(464,98,1491,375),2))
    return bool(title.any('燃烧实验') and title.any('潜质探索') and p.find('开启历练',region=(964,403,1330,709),minimum=.60))
def approach(c,loc,point,emit):
    from atlas_store import Point
    from atlas_walk import go
    m=Point('TRIAL-FIRE','explore_pin','燃烧实验','丰草区',*point,None,'surface','','',False,'',0,'')
    if not entrance(c):
        emit('燃烧实验已追踪，按小地图核对位置')
        go(c,m,loc,limit=22,waypoint=True)
    ensure(entrance(c) and entrance(c),'燃烧实验未见唯一交互提示，已停在附近')
    c.tap('F')
    c.hold(1.65)
def trial(c,emit,who,goal,run):
    from atlas_cv import Locator
    loc=Locator()
    a,p,state=observe(c)
    if travel_prompt(p) or check_prompt(a):
        prompt=check_prompt(a)
        ensure(prompt,'传送提示未通过第二次核对')
        travel_btn(c,a,prompt,False)
        a,p,state=observe(c)
    if trial_map(p):
        f=loc.map_center(a)
        b,q=c.read()
        ensure(trial_map(q) and loc.map_center(b).distance(f)<3,'燃烧实验地图或费用变化')
        ensure(abs(f.x-3081)<12 and abs(f.y-931)<12,'燃烧实验目标与实测位置不符')
        run['destination']=[f.x,f.y]
        emit(f'燃烧实验目标 {f.x},{f.y}，精力预算 30')
        btn=q.find('前往',region=(1351,943,1618,1042),minimum=.6)
        ensure(btn,'找不到燃烧实验前往入口')
        c.press_ui(b,btn.point,'前往燃烧实验')
        emit('燃烧实验已请求前往')
        c.hold(1.2)
        a=c.grab()
        prompt=check_prompt(a)
        ensure(prompt and check_prompt(c.grab()),'未识别免费快速移动，未确认')
        travel_btn(c,a,prompt,True)
        emit('燃烧实验已确认免费移动，等待场景加载')
        for _ in range(40):
            c.hold(.65)
            a=c.grab()
            if exploring(a):break
        ensure(exploring(a),'未完成快速移动，暂停燃烧实验')
        c.hold(2)
    if exploring(a):
        ensure('destination' in run and len(run['destination'])==2 and abs(run['destination'][0]-3081)<12 and abs(run['destination'][1]-931)<12,'燃烧实验坐标不符')
        approach(c,loc,run['destination'],emit)
        a,p,state=observe(c)
    ensure(p.any('燃烧实验') and not p.any('道具详情'),'未核实副本入口')
    emit('燃烧实验入口已到达，核实单次挑战')
    return challenge(c,a,p,emit,who,goal,run)

def entry(p):
    p.guard()
    ensure(p.find('燃烧实验·三阶','燃烧实验·二阶','燃烧实验·一阶',region=(1442,93,1768,155),minimum=.72) and p.any('奖励预览'),'没有核实已解锁的燃烧实验')
    ensure(not p.any('付费','自动补充','双倍','多倍','购买','兑换','次数不足','扫荡','使用道具','补充精力'),'有额外消耗或多倍提示')
    cost=next((w.s for w in p.items if 1550<w.x<1810 and 904<w.y<958 and '消耗' in w.s and w.score>.71),'')
    ensure(re.findall('[0-9]+',cost)==['30'],'精力花费不是单次 30')
    energy=next((fraction(w.s.rstrip('+'),240) for w in p.items if 1580<w.x<1775 and 27<w.y<88 and w.score>.7 and '/240' in w.s),None)
    ensure(energy!=None and 30<=energy<=240,'没有核实现有精力')
    return single_label(p,['进入历练'],(1480,961,1888,1035)),energy

def challenge(c,a,p,emit,who,goal,run):
    ensure(not run.get('submitted'),'本轮已请求进入一次，不能重复')
    w,energy=entry(p)
    b=c.grab()
    q=Page(words(b,(1405,10,1910,1038),1.5))
    w2,energy2=entry(q)
    ensure(abs(w2.y-w.y)<=3 and energy2==energy and same_spot(a,b,(1562,124),89,16),'关卡或精力变化')
    run['submitted']=True
    run['entered_at']=time.time()
    run['energy_before']=energy
    emit(f'燃烧实验精力 {energy}，仅允许一场，预算 30')
    def valid(img):
        ensure(same_spot(b,img,(1540,124),75,15) and same_spot(b,img,(1670,932),62,14),'关卡或花费变化')
    c.press_ui(b,w2.point,'进入已核实的燃烧实验',valid)
    c.hold(2.1)
    return encounter(c,emit,who,goal,run)

def fight_count(a):
    if exploring(a):return None
    p=Page(words(a,(0,77,1199,413),1.4))
    if not any(re.search(r'\d{1,2}[:：]\d\d',w.s) and 862<w.x<1080 for w in p.items):return None
    for w in p.items:
        m=re.search(r'击败所有敌人[：:]?(\d)[/／]7',w.s)
        if m and 77<w.x<340:return int(m[1])
def encounter(c,emit,who,goal,run):
    ensure(run.get('submitted'),'未核实已进入的关卡')
    started=False
    for j in range(8):
        a=c.grab()
        n=fight_count(a)
        if n!=None:
            started=True
            break
        c.hold(.35)
    if not started or n==7:return settle(c,emit,who,goal,run)
    title=a[260:282,81:205].copy()
    emit(f'燃烧实验已开战 {n}/7')
    c.tap('W',.46)
    for i in range(125):
        a=c.grab()
        if score(a[253:290,74:212],title)<.69 or i%9==0:
            n=fight_count(a)
            if n is None:
                for _ in range(10):
                    c.hold(.4)
                    n=fight_count(c.grab())
                    if n is not None:break
                if n is None:break
            if n>=7:break
            emit(f'燃烧实验战斗进度 {n}/7')
        if i%4==0:c.tap('Q',.09)
        if i%3==0:c.tap('E',.09)
        if i%7==5:c.tap(str([3,4,1,2][(i//7)%4]),.09)
        c.button('L',True)
        try:c.hold(.45)
        finally:c.button('L',False)
        c.hold(.12)
    emit('燃烧实验战斗画面变化，检查结果')
    return settle(c,emit,who,goal,run)

def settle(c,emit,who,goal,run):
    a,p,state=observe(c)
    if exploring(a):return reconcile(c,emit,who,goal,run)
    if p.any('历练完成','历练成功','挑战成功','战斗胜利') and p.any('获得奖励','奖励详情','获得物品','获得道具'):
        ensure(not p.any('消耗精力','确认消耗','付费'),'不代点不明消费')
        close=p.find('退出历练','离开历练','返回大世界',region=(180,680,1810,1044),minimum=.76)
        if close:
            c.press_ui(a,close.point,'离开已结算历练')
            for _ in range(22):
                c.hold(.75)
                if exploring(c.grab()):return reconcile(c,emit,who,goal,run)
    raise Stop('没有可核实的结算或返回入口，禁止重复进场')
def reconcile(c,emit,who,goal,run):
    ensure(run.get('submitted') and not run.get('settled'),'不重复结算')
    emit('燃烧实验已离开战斗，复核角色与库存')
    a,p,lvl,cap=reselect(c,who)
    if lvl>=goal:
        run['settled']=True
        emit(f'{who} 已达目标 {lvl}')
        return f'{who} 已达目标 {lvl}'
    if lvl<cap:
        run['settled']=True
        emit(f'{who} 核实为 {lvl}/{cap}')
        return experience(c,who,a,p,lvl,cap,goal,run)
    ensure(who=='厄什栗' and lvl==cap==40,'无法确认本轮配方')
    a,p,stock=cost_screen(c,a,p)
    # Legacy entries do not store the initial count, but only entered when below four.
    ensure(stock[0]>run.get('fluid_before',3),'未核实原液增加，保留历练记录，不重复进场')
    run['stock_after']=list(stock)
    run['settled']=True
    emit('本轮结束后复查库存 '+', '.join(f'{n}/{d}' for n,d in zip(stock,BILL)))
    if decide(who,lvl,cap,goal,stock)=='promote':
        _submit(c,run,'promote',lambda:promote(c,a,p,stock),cost=COST)
        a,p,lvl,cap=reselect(c,who)
        ensure((lvl,cap)==(40,50),'突破后未确认新上限')
        _verified(run)
        return experience(c,who,a,p,lvl,cap,goal,run)
    missing='，'.join(f'{k}缺 {d-n}' for k,d,n in zip((FLUID,'金枝槲寄生',CLAW),BILL,stock) if d>n)
    raise Stop('本轮已核对库存。'+missing+'。未重复扣精力')

def wolf_source(c):
    """No spending or combat. Only follow a named source with an explicit travel affordance."""
    a,p,state=observe(c)
    if state=='item' and p.any(CLAW):return inspect_wolf_source(c)
    a,p,lvl,cap=reselect(c,'厄什栗')
    ensure(lvl==cap==40,'此检查仅用于厄什栗 40 级突破')
    a,p,stock=cost_screen(c,a,p)
    if stock[2]>=5:return '铁血爪牙足够，不追踪狼人'
    c.press_ui(a,(1642,820),'检查铁血爪牙的大世界来源')
    c.hold(.85)
    return inspect_wolf_source(c,stock[2])
def inspect_wolf_source(c,owned=None):
    b=c.grab()
    q=Page(words(b,(380,153,1510,1004),1.4))
    ensure(classify(q)=='item' and q.any(CLAW) and q.any('狼人') and q.any('大世界击败'),'未确认狼人来源')
    w=next((t for t in q.items if '狼人' in t.s and 550<t.y<746),None)
    ensure(w,'未确认狼人行')
    y=w.y
    # Require both a navigation chevron (same as known recipe link) and a clickable row background.
    craft=q.find('合成',region=(830,508,1120,730),minimum=.6)
    ensure(craft and abs(craft.y-y)>42,'无法比较物品来源')
    ref=b[craft.y-16:craft.y+16,1371:1405]
    target=b[y-20:y+20,1367:1409]
    linked=ref.std()>20 and score(target,ref)>.85
    evidence={'source':'狼人','owned':owned,'need':5,'link':bool(linked),'observed':time.time()}
    write_json(DATA/'狼人来源.json',evidence)
    if not linked:
        c.esc()
        return '爪牙来源为大世界狼人，没有可核实的追踪箭头，未打开交换或购买'
    c.press_ui(b,w.point,'查看狼人来源地图')
    c.hold(1.8)
    a,p,state=observe(c)
    if p.any('狼人') and p.any('追踪','前往','追猎','追击'):
        return '已确认狼人追踪页，未消耗资源'
    raise Stop('未确认狼人追踪页，未进入战斗')

def claw_receipt(a):
    t=DATA/'爪牙图标.npy'
    if not t.exists():return False
    p=Page(words(a,(237,23,1618,1035),1.4))
    p.guard()
    icon=np.load(t,allow_pickle=False)
    return bool(p.any('已获得') and p.any('点击空白区域关闭') and icon.shape==(60,64,3) and
                score(a[488:648,849:1074],cv2.resize(icon,None,fx=1.23,fy=1.23))>.88)
