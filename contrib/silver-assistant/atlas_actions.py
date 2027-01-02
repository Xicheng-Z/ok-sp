"""Explicit local operations. The map supplies data, never commands."""
from dataclasses import replace
from atlas_store import DATA,SIMPLE,progress,mark
from atlas_walk import go,remember
from client import Stop
from vision import words,Page,exploring,same_spot,score

def path_for(m,points):
    if not m.walkable: raise Stop('该类型仅供查图')
    if not isinstance(points,list) or len(points)>12: raise Stop('每段最多 12 个途经点')
    for pair in points:
        if not isinstance(pair,(list,tuple)) or len(pair)!=2 or any(type(n)!=int for n in pair) or not (0<=pair[0]<6144 and 0<=pair[1]<4096):
            raise Stop('途经点不在底图内')
    return [replace(m,x=x,y=y) for x,y in points]+[m]

def walk_path(c,m,loc,points):
    path=path_for(m,points)
    if sum(p.dist(q.x,q.y) for p,q in zip(path,path[1:]))>650: raise Stop('路线过长，请拆成两段')
    if any(p.dist(q.x,q.y)>250 for p,q in zip(path,path[1:])):raise Stop('相邻途经点太远')
    for j,p in enumerate(path):
        if len(path)>1:c.log(f'第 {j+1} / {len(path)} 段')
        pos=go(c,p,loc,waypoint=(p!=m or j<len(path)-1))
    return pos

def chest_prompt(p,m):
    p.guard()
    if m.item not in SIMPLE or p.any('是否','确认','确定','花费','消耗','支付','钥匙','对话','战斗','交谈','解锁','挑战','兑换','开启条件','购买'):
        return
    keys=[w for w in p.items if w.s=='F' and w.score>=.83 and 914<=w.x<=1180 and 450<=w.y<=699]
    labels={verb+n for n in (m.name,'宝箱') for verb in ('打开','开启')}
    targets=[w for w in p.items if w.score>=.87 and w.s in labels]
    if len(keys)==len(targets)==1:
        k,t=keys[0],targets[0]
        if abs(t.y-k.y)<16 and 26<=t.x-k.x<=255:return (k,t)

def receipt(p):
    p.guard()
    return p.find('已获得','获得奖励','恭喜获得','获得物品',region=(755,90,1160,420),minimum=.8) and p.find(
        '点击空白区域关闭','点击空白处关闭','点击空白处继续','点击任意处关闭',region=(465,790,1550,1040),minimum=.7)

def open_once(c,m,loc):
    if m.item not in SIMPLE or not m.walkable:raise Stop('仅支持基础、精工、珍藏宝箱')
    if progress().get(m.id)!='到附近':raise Stop('进度未满足一次交互条件')
    prior=None
    for _ in range(2):
        a=c.grab()
        if not exploring(a) or loc.fix(a).distance(m)>7:raise Stop('未保持在目标附近')
        # Inspect a small region first. Read the full UI only when the prompt matches.
        found=chest_prompt(Page(words(a,(895,408,1480,742),1.8)),m)
        if not found:raise Stop('未读到唯一的 F 和开箱提示，未交互。请检查高度或前置机关')
        if prior and any(x.s!=y.s or abs(x.x-y.x)+abs(x.y-y.y)>7 for x,y in zip(prior,found)):
            raise Stop('交互提示变化')
        prior=found
    full=Page(words(a))
    full.guard()
    if full.any('消耗','购买','确认','使用钥匙','花费','已获得','是否','需要钥匙','领取','对话','获得物品','获得奖励'):
        raise Stop('画面中有其他操作提示，未按键')
    b=c.grab()
    if not exploring(b) or loc.fix(b).distance(m)>7 or not all(same_spot(a,b,w.point,12 if i==0 else 36,11) for i,w in enumerate(prior)):
        raise Stop('开箱前画面变化')
    c.guard_pointer()
    mark(m.id,'操作待定')
    c.tap('F')
    c.hold(1.)
    for _ in range(2):
        _,p=c.read()
        if not receipt(p):
            mark(m.id,'待核验')
            return '已发送一次 F，未见稳定奖励回执。请手动核验，暂停重试'
    mark(m.id,'已确认')
    return '两帧均有奖励回执，已记为完成。停在回执页'

def preselect(c):
    from tasks import book_target,BOOK,check_role,book_page
    for i in range(2):
        a,p=c.read()
        check_role(a,p)
        book_page(p)
        if p.any('确认使用','自动升级','立即使用','是否','确认消耗','材料溢出','经验溢出','一键升级','快速升级'):
            raise Stop('可能直接升级或存在确认弹窗，未预选')
        if not BOOK.exists():raise Stop('请先标定普通经验材料')
        (x,y),t=book_target(a,p)
        confirm=p.find('升级','确认升级','确定','确认','提升等级',region=(80,500,1860,1054),minimum=.75)
        if not confirm or (abs(confirm.x-x)<118 and abs(confirm.y-y)<82):
            raise Stop('未核实独立的升级确认按钮，未预选')
        now=(x,y,confirm.s)
        if i and old!=now: raise Stop('材料或升级按钮有变化，已取消')
        old=now
    def verify(b):
        if not same_spot(a,b,confirm.point,30,15):raise Stop('确认按钮发生变化，未预选')
        if score(b[y-25:y+25,x-26:x+26],t)<.94: raise Stop('图标已变化，未预选')
    c.press_ui(a,(x,y),'预选普通经验材料 × 1',verify)
    return '已发一次预选点击。请回游戏核对角色、材料数量与盎司，每次升级由你确认'

def operate(c,op,at,ident,points):
    if op=='book':return preselect(c)
    from atlas_cv import Locator
    if op not in ('walk','locate','liquid','chest'):raise Stop('不支持的任务')
    loc=Locator()
    if op=='locate':
        f=loc.stable(c)
        remember(f)
        return f'地面 {f.x:.0f}, {f.y:.0f}   匹配点 {f.count}   误差 {f.error:.2f} px'
    m=at.db[ident]
    if op=='liquid' and not can_hold(m):raise Stop('该点不支持液银试抓')
    if op=='chest' and m.item not in SIMPLE:raise Stop('选中的点不支持自动开箱')
    walk_path(c,m,loc,points)
    if op=='liquid':return hold_once(c,m,loc)
    if op=='chest':return open_once(c,m,loc)
    return f'{m.id} 已到平面附近，请核对高度。未发送交互键'


def can_hold(m):
    return m.walkable and m.item in SIMPLE|{'explore_grid','explore_doorlock','explore_wallgame','explore_cell'}

def near_for_hold(m,a,loc):
    if not can_hold(m):
        raise Stop('仅用于地面普通箱和解谜点')
    if progress().get(m.id) in ('操作待定','待核验','已确认'):raise Stop('请先核验上次结果')
    pos=loc.fix(a)
    if pos.distance(m)>8:raise Stop('请先接近至 8 图像素内，并对准目标')
    return pos

def check_view(a,b):
    # Check the object and two neighbouring regions just before holding the button.
    for x,y,w,h in [(960,520,155,105),(1240,460,122,152),(954,290,175,73)]:
        t=a[y-h:y+h,x-w:x+w]
        other=b[y-h:y+h,x-w:x+w]
        if t.std()<12 or score(other,t)<.89:raise Stop('镜头或目标区域不稳定，未尝试抓取')

def hold_once(c,m,loc):
    pos=loc.stable(c)
    preview=c.grab()
    if near_for_hold(m,preview,loc).distance(pos)>2:raise Stop('位置不稳定')
    for i in range(2):
        c.hold(.16)
        a=c.grab()
        if near_for_hold(m,a,loc).distance(pos)>2:raise Stop('位置不稳定')
        check_view(preview,a)
    c.guard_pointer()
    mark(m.id,'操作待定')
    try:
        c.button('L',True)
        for i in range(11):
            c.hold(.12)
            if not exploring(c.grab()):break
    finally:c.button('L',False)
    mark(m.id,'待核验')
    return '已尝试一次液银抓取。未自动拖拽，结果待核验'
