"""Bounded, background-only inspection of the TapTap daily menu."""
from dataclasses import dataclass
from difflib import SequenceMatcher
import re, time
from client import Stop,gui,con,api,down,ROOT,threading,win32process
from bg_pointer import (Aligned, identify, menu, stable, confirm, under_pointer,
    packed, badge, covered, unchanged, POPUPS, is_gift, cv2, np, TIERS)
from vision import lit_gift,same_spot,Page,words,exploring
from sequence import guarded

class SurveyCancel(threading.Event):
    reason = ''

    def clear(self):
        super().clear()
        self.reason=''

    def observe(self,f9,front,hwnd):
        if self.is_set():return True
        if f9:self.reason='按下 F9，后台已停止'
        elif not front:self.reason='无法核实前台窗口，后台已停止'
        elif front==hwnd:self.reason='游戏切到前台，后台已停止'
        else:return False
        self.set()
        return True

def checked(c):
    a,p=identify(c)
    menu(p)
    stable(c,a,p)
    return a,p

def red_tiers(a):
    return [tier for tier,y in TIERS if lit_gift(a,y)]

def points(p):
    values={int(w.s) for w in p.items if 330<=w.x<=425 and 786<=w.y<=843 and
            w.score>=.52 and re.fullmatch(r'[0-9]{1,3}',w.s) and (int(w.s)<=100 or int(w.s) in range(110,171,10))}
    return next(iter(values)) if len(values)==1 else None

@dataclass(frozen=True)
class Entry:
    title:str
    current:int
    total:int
    benefit:str
    state:str
    y:int
    def describe(self):
        return f'{self.title}  {self.current}/{self.total}'+('  '+self.benefit if self.benefit else '')+('  '+self.state if self.state else '')

def entries(p):
    for title,n,m,y in sorted(p.rows(),key=lambda r:r[3]):
        if title=='任务' or len(title)<3 or y<372: continue
        amount=next((v.s for v in p.items if 1280<=v.x<=1390 and abs(y-42-v.y)<=22
                     and re.fullmatch(r'[+＋](?:10|20|30|40|50|60|80|100)',v.s)), '')
        label=p.find('进行中','前往','领取','已领取','已完成',region=(1470,y-67,1615,y-16),minimum=.51)
        yield Entry(title,n,m,amount,label.s if label else '',y)

def merge(rows,new):
    for w in new:
        for i,old in enumerate(rows):
            if (old.current,old.total)!=(w.current,w.total):continue
            if old.title==w.title or (min(len(old.title),len(w.title))>=7 and SequenceMatcher(None,old.title,w.title).ratio()>=.90):
                item=max([w,old],key=lambda x:len(x.title))
                rows[i]=Entry(item.title,item.current,item.total,old.benefit or w.benefit,old.state or w.state,w.y)
                break
        else: rows.append(w)

def mask(a):
    # Exclude the clock, footer, badge flare and pulsing menu decorations.
    return cv2.cvtColor(a[300:848,515:1640],cv2.COLOR_BGR2GRAY)

def differences(before,after):
    d=cv2.absdiff(mask(before),mask(after))
    return int(np.count_nonzero(d>29))

def moved(a,b,p,q):
    old={e.title:e.y for e in entries(p)}
    displacement=[e.y-old[e.title] for e in entries(q) if e.title in old]
    if any(abs(d)>=10 for d in displacement):return True
    return differences(a,b)>1400 and not displacement

def native_controls(c):
    # Count native child buttons only. Do not call them, collect titles, or inspect other apps.
    controls=[]
    def visit(h,items):
        if gui.IsWindowVisible(h) and win32process.GetWindowThreadProcessId(h)[1]==c.pid:
            if gui.GetClassName(h).lower()=='button':items.append(h)
        return True
    gui.EnumChildWindows(c.hwnd,visit,controls)
    return len(controls)

class Survey(Aligned):
    def arrow(self,key):
        # There is intentionally no Enter/Space/Tab route.
        vk={'下':con.VK_DOWN,'上':con.VK_UP,'左':con.VK_LEFT,'右':con.VK_RIGHT}[key]
        self.verify()
        bits=1|(api.MapVirtualKey(vk,0)<<16)|(1<<24)
        try:
            self.post(con.WM_KEYDOWN,vk,bits)
            self.sleep(.082)
        finally:self.post(con.WM_KEYUP,vk,bits|(3<<30),True)
        self.sleep(.5)
    def wheel(self,up,steps):
        if not 1<=steps<=12: raise Stop('滚动次数超出限制')
        x,y=self.aim((1000,542))
        loc=packed(x+self.box[0],y+self.box[1])
        for _ in range(steps):
            self.post(con.WM_MOUSEWHEEL,((120 if up else -120)&65535)<<16,loc)
            self.sleep(.092)
        self.sleep(.8)
    def hover_sample(self,point):
        # Only movement: even when an action label lights up this path never presses a button.
        with under_pointer(self,point) as (xy,check):
            for offset in (-3,0):
                check()
                self.post(con.WM_MOUSEMOVE,0,packed(xy[0]+offset,xy[1]))
                self.sleep(.095)
            result=[]
            for _ in range(3):
                self.sleep(.075)
                check()
                result.append(self.frames.next(self.check,.85))
            check()
        return result

def region(a,point):
    x,y=point
    return a[y-42:y+42,x-102:x+102]

def response(baseline,samples,point):
    # Select changes present in each frame and absent from the idle animation.
    base=[region(a,point).astype(np.int16) for a in baseline]
    lo=np.minimum.reduce(base)
    hi=np.maximum.reduce(base)
    maps=[]
    for a in samples:
        r=region(a,point).astype(np.int16)
        maps.append(np.maximum(lo-r,r-hi).max(axis=2)>30)
    change=np.logical_and.reduce(maps)
    if point[0]==327:change[8:76,68:136]=False  # exclude the animated inner gift glow
    return int(change.sum())

def sample(c,n=4):
    out=[]
    for _ in range(n):
        c.sleep(.13)
        out.append(c.grab())
    return out

def check_labels(c,a,p):
    # Compare actual label pixels. Earlier checks sampled the blank interior of the rows.
    pts=[w.point for w in p.items if w.s in ('前往','进行中','领取','已领取') and
         1470<=w.x<=1615 and 348<=w.y<=780 and w.score>=.55]
    if len(pts)<2 or not covered(gui.GetForegroundWindow()):
        c.log('缺少可对照按钮或未完全遮挡，跳过位移检测')
        return False
    first,last=pts[0],pts[-1]
    if abs(first[1]-last[1])<110:return False
    baseline=sample(c)
    samples=[]
    for point in (first,last):
        stable(c,a,p)
        samples.append(c.hover_sample(point))
        c.sleep(.26)
    scores=[[response(baseline,group,point) for point in (first,last)] for group in samples]
    c.log('两处文字按钮的持续变化像素  '+str(scores))
    yes=scores[0][0]>max(150,3*scores[1][0]) and scores[1][1]>max(150,3*scores[0][1])
    c.log('已核实高亮跟随两个按钮' if yes else '未核实按钮高亮跟随，不沿用失败的鼠标点击')
    return yes

def navigation(c,a,p):
    # Only navigate a positively recognized daily list. No key accepts a dialog.
    for key in ('下','上','左','右'):
        stable(c,a,p)
        before=sample(c,3)
        c.arrow(key)
        after=sample(c,3)
        b,q=checked(c)
        pixels=differences(before[-1],b)
        tier_delta=[response(before,after,(327,y)) for _,y in TIERS]
        c.log(f'方向键 {key}  列表变化 {pixels} 像素  档位变化 {tier_delta}')
        if moved(a,b,p,q):
            c.log('方向键导致列表滚动，未作选择确认')
            break
        if pixels>160 or max(tier_delta)>260:
            c.log('检测到可能的菜单焦点变化，保留画面核实，不发送确认')
            return b,q,True
        a,p=b,q
    return b,q,False

def scan_list(c,a,p,rows):
    # First find the top, then walk down and restore the top. Wheel messages are
    # limited to a single checked menu. Never try to return after a state change.
    origin=a
    top_limit=8
    for direction,limit in [('找顶部',top_limit),('向下',15),('回顶部',12)]:
        previous=0
        hits=0
        for i in range(limit):
            stable(c,a,p)
            if direction=='回顶部' and differences(origin,a)<500:
                c.log('已核实任务列表回到顶部')
                return a,p
            steps=1 if i==0 else max(1,min(10,round(168/max(1,previous)))) if previous else 3
            if direction=='回顶部':steps=12
            c.wheel(direction!='向下',steps)
            b,q=checked(c)
            new=list(entries(q))
            merge(rows,new)
            delta=differences(a,b)
            yold={e.title:e.y for e in entries(p)}
            diffs=[abs(yold[e.title]-e.y) for e in new if e.title in yold]
            previous=round(max(diffs or [0])/steps)
            shift=moved(a,b,p,q)
            c.log(f'{direction} {i+1}  滚动 {steps} 格  单格约 {previous} 像素  列表变化 {delta} 像素  累计识别 {len(rows)} 项')
            a,p=b,q
            if not shift:
                hits+=1
                if hits>=2 or direction!='向下':break
            else:hits=0
        if direction=='找顶部':
            origin=a
            if hits==0:raise Stop('未确认顶部，结束巡检')
            first=list(entries(p))
            merge(first,rows)
            rows[:]=first
        if direction=='向下':
            if differences(origin,a)<500:
                c.log('列表未移出起始页，未确认翻页')
                return a,p
            c.log('连续两次未见更多内容，尝试复位' if hits>=2 else '达到滚动限制，尝试复位')
    if differences(origin,a)<500: c.log('已核实任务列表回到顶部')
    else:c.log('未确认完全复位，停止滚动')
    return a,p

def recommendation(rows,count):
    # Only include complete, unambiguous matches. Never dispatch game actions here.
    if count is None or not 0<=count<100:return []
    route=[]
    total=0
    for name,target,value in [('揭发并击败敌人1次',1,40),('释放3次绝技',3,20),('获取3个采集物',3,20)]:
        found=[e for e in rows if e.title==name]
        if len(found)!=1:continue
        e=found[0]
        if (e.total!=target or not 0<=e.current<target or e.state!='进行中'
            or e.benefit.replace('＋','+')!='+'+str(value)):continue
        route.append(f'{len(route)+1}. {name}（{e.current}/{target}）  +{value}')
        total+=value
        if count+total>=100:break
    if not route:return []
    return ['', '建议路线（尚未执行）',*route,
            f'完成并领取以上任务后，足迹预计从 {count} 增至 {min(count+total,100)}。']

def report(rows,count,gifts,outcome):
    lines=['白银之城  /  城中漫游',time.strftime('%Y-%m-%d %H:%M:%S'),
           '起始足迹  '+(str(count) if count is not None else '未识别'),
           '起始亮起档位  '+('、'.join(map(str,gifts)) or '未检测到'),'',
           '本轮识别的任务（画面文字识别，可能漏项）']
    lines.extend(e.describe() for e in rows)
    lines.extend(recommendation(rows,count))
    lines.extend(['',outcome])
    return '\n'.join(lines)+'\n'

def run(c,inspect_only=False):
    rows=[]
    count=None
    gifts=[]
    result='未确认结果'
    try:
        c.verify()
        a,p=identify(c)
        if p is None:
            if not exploring(c.grab()):raise Stop('探索画面已变化')
            c.key('F2')
            a,p=checked(c)
        menu(p)
        stable(c,a,p)
        count,gifts=points(p),red_tiers(a)
        merge(rows,entries(p))
        c.log(f'起始足迹 {count}  红点档位 {gifts}  原生按钮 {native_controls(c)}')
        follows=False
        if inspect_only:
            c.log('仅巡检任务列表，不发送点击、方向键或确认键，不平移窗口')
        else:
            follows=check_labels(c,a,p)
            a,p=checked(c)
        if follows and p.daily_button(a):
            w=p.daily_button(a)
            a,p,w=confirm(c,w.point)
            c.align_reward(a,p,w)
            b,q=identify(c)
            if q and q.any(*POPUPS):
                result='出现奖励提示，已停止。请核对奖励'
                return
            menu(q)
            if is_gift(w) and badge(b,w.y)<10 and badge(stable(c,b,q),w.y)<10:
                result='原档位红点连续两次消失。请核对奖励'
                return
            result='点击后没有确切领取证据，未重复尝试'
            return
        a,p=scan_list(c,a,p,rows)
        if inspect_only:
            c.check()
            result='巡检结束。未点击、未领取、未消耗材料。'
            for line in recommendation(rows,count):
                if line:c.log(line)
            return
        a,p,changed=navigation(c,a,p)
        if changed:
            result='方向键改变了页面焦点，未盲按确认'
            return
        result='巡检结束。未确认可用的奖励选择方式，无点击、无消费。'
    except Stop as exc:
        result=str(exc)
    finally:
        c.log(result)
        if rows:
            path=ROOT/'日常巡检.txt'
            tmp=path.with_suffix('.tmp')
            tmp.write_text(report(rows,count,gifts,result),encoding='utf-8-sig')
            if path.exists():
                try:
                    prev=ROOT/'上次日常巡检.txt'
                    prev.write_bytes(path.read_bytes())
                except OSError:pass
            tmp.replace(path)
            c.log(f'已保存 {len(rows)} 项，详见日常巡检.txt')
