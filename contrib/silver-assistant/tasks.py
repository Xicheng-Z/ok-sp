from vision import *
from collections import Counter
from time import monotonic

def click(c,a,w):
    c.log(f'目标  {w.s}  ({w.x}, {w.y})')
    if c.preview: raise Stop('仅预览。未点击按钮')
    if not same_spot(a,c.grab(),w.point,38,14): raise Stop('目标已经变化，已停止')
    c.fire('左键',xy=w.point)
    c.sleep(1.15)

def scan(c,a):
    page=Page(words(a))
    c.check()
    page.guard()
    return page

def daily(c):
    a=c.grab()
    if exploring(a):
        c.log('探索界面  →  F2 打开待办事项')
        c.fire('F2')
        c.sleep(1.7)
    seen=Counter()
    done=0
    gifts=0
    pages=set()
    for i in range(24):
        a=c.grab()
        p=scan(c,a)
        w=p.daily_button(a)
        if p.any('确认','确定','是否','验证码','登录账号'): raise Stop('遇到确认或登录提示，已停止')
        if p.any('获得奖励','获得物品','恭喜获得','获得道具','奖励详情'):
            if not (done or gifts): raise Stop('先关闭已打开的奖励弹窗，再重新运行')
            w=p.find('点击空白处关闭','点击任意处关闭','点击空白处继续','点击空白区域关闭','点击继续','点击空白处退出')
            if not w: raise Stop('请手动关闭奖励弹窗后再按 F8')
        if not w:
            if p.daily:
                rows=list(p.rows())
                sig=tuple((title,cur,total,round(y/20)) for title,cur,total,y in rows)
                summary=f'本轮点击任务领取 {done} 次、档位礼包 {gifts} 次。'
                if not rows: return summary+'未读到完整任务行，已停止。'
                if sig in pages: return summary+'列表未继续变化，已停止。'
                c.log('可见项目  '+'  '.join(f'{title} {cur}/{total}' for title,cur,total,y in rows))
                if any(cur==total and p.find('领取',region=(1470,y-67,1615,y-16),minimum=.51)
                       for _,cur,total,y in rows): return summary+'领取图案不匹配，已停止。'
                if c.preview or len(pages)>=6: return summary+'结束检查。'
                if not same_spot(a,c.grab(),(610,rows[0][3]),68,16):
                    raise Stop('日常列表发生变化，已停止翻页')
                pages.add(sig)
                c.log('检查下方任务  ·  第 '+str(len(pages))+' 次滚动')
                c.fire('向下滚动',xy=(1030,566))
                c.sleep(.85)
                continue
            raise Stop('未确认城中漫游，请打开日常页按 F7 检查')
        if w.s.endswith('档礼包'):
            if seen[w.s]: raise Stop(w.s+'仍亮着，停止重复点击。')
            seen[w.s]+=1
            fresh=c.grab()
            if not lit_gift(fresh,w.y) or not same_spot(a,fresh,(378,815),52,29):
                raise Stop('礼包或足迹已变化，已停止')
            click(c,a,w)
            gifts+=1
            continue
        row=next(((title,total) for title,cur,total,y in p.rows() if cur==total and 16<=y-w.y<=67),None)
        key=(w.s,row) if w.s=='领取' else (w.s,w.x//25,w.y//25)
        seen[key]+=1
        if seen[key]>(1 if w.s=='领取' else 2): raise Stop('该任务仍然显示可领取，已停止重复点击')
        if w.s=='领取':
            c.log(f'完成进度  {row[0]}  {row[1]}/{row[1]}')
            fresh=c.grab()
            if not same_spot(a,fresh,(615,w.y+42),72,16):
                raise Stop('任务进度已变化，请重新识别')
        click(c,a,w)
        if '领取' in w.s: done+=1
    return '已达到单次操作上限'

def battle(c,seconds,strict,rotate,follow):
    start=monotonic()
    a=c.grab()
    if not combat_hud(a): raise Stop('未识别战斗界面。请先进入战斗，在战斗中按 F7 可校准图标')
    if strict and not hp_bar(a): raise Stop('没找到红色敌方血条。请靠近敌人或检查血条颜色')
    c.log('识别到战斗界面  ·  左键普攻 / E 技能 / Q 绝技'+(' / 轮换角色' if rotate else ''))
    if c.preview: return '战斗预览结束，未发送输入'
    due={'E':0.,'Q':1.6,'换人':9.}
    slot=2
    turns=0
    while monotonic()-start<seconds:
        if turns:
            a=c.grab()
            if (strict and not hp_bar(a)) or not combat_hud(a):
                c.log('战斗标识暂时消失，暂停输入，检查是否还有下一波')
                stable=world=0
                for _ in range(10):
                    c.sleep(.4)
                    a=c.grab()
                    world=world+1 if exploring(a) else 0
                    if world>=3:
                        if follow: return daily(c)
                        return '已返回探索，停止出招'
                    if world or not hp_bar(a) or not combat_hud(a):
                        stable=0
                        continue
                    stable+=1
                    if stable>=2:
                        c.log('再次确认战斗图标和敌方血条，继续出招')
                        break
                else: return '未再次发现战斗，已停手'
        if monotonic()-start>=seconds: break
        turns+=1
        dt=monotonic()-start
        if rotate and dt>=due['换人']:
            key=str(slot)
            slot=slot%4+1
            due['换人']=dt+9
        elif dt>=due['Q']:
            key='Q'
            due['Q']=dt+5.2
        elif dt>=due['E']:
            key='E'
            due['E']=dt+3.7
        else: key='左键'
        fresh=c.grab()
        if exploring(fresh) or (strict and not hp_bar(fresh)): continue
        c.fire(key,.065)
        c.sleep(.13)
    return '达到本轮战斗时长上限'

# Recipes store only local visual samples selected explicitly in the assistant.
RECIPE=ROOT/'daily_steps'
def steps(): return sorted(RECIPE.glob('step_*.npz'))
def learn_step(a,x,y):
    if not (96<=x<=1824 and 40<=y<=1040): raise Stop('请点在按钮中央，离屏幕边缘远一点')
    if exploring(a): raise Stop('请只记录菜单中的日常按钮')
    t=a[y-32:y+32,x-86:x+86]
    if t.std()<17: raise Stop('图片太模糊，换个位置')
    RECIPE.mkdir(exist_ok=True)
    n=len(steps())+1
    if n>20: raise Stop('每条路线最多记录 20 步')
    np.savez(RECIPE/f'step_{n:02d}.npz',pos=[x,y],patch=t,
             scene=cv2.resize(cv2.cvtColor(a,cv2.COLOR_BGR2GRAY),(96,54)))
    return n
def route(c):
    files=steps()
    if not files: raise Stop('尚未记录流程，请先在游戏菜单按 F7')
    for i,f in enumerate(files):
        with np.load(f,allow_pickle=False) as d:
            x,y=map(int,d['pos'])
            target,scene=d['patch'],d['scene']
        a=c.grab()
        if exploring(a): raise Stop('请先手动打开录制的第一个菜单')
        page=scan(c,a)
        if page.any('角色身份','潜质突破','角色升级','升级材料','确认','购买','确定','扫荡','消耗品使用','兑换商品','合成','开始挑战','升级材料','分解','补充精力','是否'):
            raise Stop('流程遇到确认或资源操作，交给你处理')
        here=cv2.resize(cv2.cvtColor(a,cv2.COLOR_BGR2GRAY),(96,54))
        if score(here,scene)<.74 or score(a[y-32:y+32,x-86:x+86],target)<.89:
            raise Stop(f'第 {i+1} 步与记录不符，请检查画面')
        click(c,a,Word('日常步骤 '+str(i+1),x,y))
    return f'已执行 {len(files)} 个记录的步骤，请检查结果'



BOOK=ROOT/'ordinary.npz'
def role_info(a,p):
    # Read the small cap separately so the right-hand equipment level can't be used.
    if not p.find('角色身份',region=(45,15,340,120),minimum=.57): return None
    name=next((w.s.lstrip('·•.。-') for w in p.items
               if 110<=w.x<=620 and 65<=w.y<=104 and w.score>=.55),'当前角色')
    current=next((int(w.s) for w in p.items if 253<=w.x<=370 and 265<=w.y<=343
                  and re.fullmatch('[1-9][0-9]?',w.s)),None)
    caps=words(a,(365,318,408,353),1.5)
    cap=next((int(w.s.strip('/／')) for w in caps
              if re.fullmatch('[/／]?[1-9][0-9]',w.s) and w.score>=.58),None)
    return name,current,cap

def check_role(a,p):
    info=role_info(a,p)
    if not info: return
    name,level,cap=info
    desc=f'{name} {level}/{cap}' if level and cap else name
    if p.any('潜质突破') or (level and cap and level>=cap):
        raise Stop(desc+' 已达到当前等级上限。已停止，不会突破或换人')
    if not p.any('角色升级','升级材料','经验材料','自动添加','一键添加'):
        raise Stop(desc+' 已选中，请打开经验材料页再预览')

def book_page(p):
    p.guard()
    if p.any('潜质突破','角色突破','确认突破'):
        raise Stop('当前是突破页面，不会选材或突破')
    if p.any('动机升级','动机强化','手法升级','行装强化','行装升级','升格','共感升级','突破材料','材料不足','已满级','已达上限','等级已满'):
        raise Stop('不是可选经验材料的角色升级页')
    if not (p.any('角色升级','搭档升级','角色等级','角色经验') and
            p.any('一键添加','自动选择','自动添加','经验','升级消耗','放入','选择材料','升级材料')):
        raise Stop('请先手动选角色，打开能看到普通经验材料的升级页')

def learn_book(a,x,y):
    if not (60<=x<=1860 and 145<=y<=950): raise Stop('请点在经验材料图标中心')
    p=Page(words(a))
    check_role(a,p)
    book_page(p)
    if any(abs(t.x-x)<82 and abs(t.y-y)<36 and len(t.s)>1 and not t.s.isnumeric() for t in p.items):
        raise Stop('点击位置包含文字按钮，请点图标正中间')
    t=a[y-25:y+25,x-26:x+26]
    if t.std()<19: raise Stop('图案不够清楚')
    np.savez(BOOK,pos=[x,y],patch=t)

def book_target(a,p):
    check_role(a,p)
    book_page(p)
    if not BOOK.exists(): raise Stop('请先在升级页按 F7 标记一次普通经验材料')
    with np.load(BOOK,allow_pickle=False) as d:
        x,y=map(int,d['pos'])
        t=d['patch']
    if not (60<=x<=1860 and 145<=y<=950) or t.shape!=(50,52,3) or t.std()<19:
        raise Stop('材料记录有误，请重新校准')
    if score(a[y-25:y+25,x-26:x+26],t)<.91:
        raise Stop('普通经验材料图标不匹配，已停止。请核对已选数量')
    if any(abs(w.x-x)<92 and abs(w.y-y)<40 and re.search('确认|确定|升级|添加|突破|使用|购买|消耗',w.s) for w in p.items):
        raise Stop('当前位置可能是确认按钮，已停止')
    return (x,y),t

def book_preview(a,count):
    try:
        point,_=book_target(a,Page(words(a)))
        return f'普通经验材料 × {count}  ·  仅预览，未选材。升级由你确认。',point
    except Stop as ex:
        return str(ex),None

def train(c,count):
    if not 1<=count<=10: raise Stop('预选数量必须在 1 至 10 之间')
    for i in range(count):
        a=c.grab()
        p=scan(c,a)
        (x,y),t=book_target(a,p)
        c.log(f'普通经验材料  {i+1} / {count}')
        if c.preview: return '已定位材料。预览未选择，升级由你确认'
        if score(c.grab()[y-25:y+25,x-26:x+26],t)<.91: raise Stop('画面已变化')
        c.fire('左键',xy=(x,y))
        c.sleep(.48)
    return f'已点击普通材料 {count} 次。请在游戏内核对数量、等级和盎司，手动确认'


def daily_preview(a):
    if exploring(a):
        return '探索界面已识别。实际执行将按 F2 打开待办事项。',None
    p=Page(words(a))
    try:
        w=p.daily_button(a)
    except Stop as ex:
        return str(ex),None
    if w and w.s=='领取':
        row=next((f'{title}  {cur}/{total}' for title,cur,total,y in p.rows() if cur==total and 16<=y-w.y<=67),'')
        return f'{row}    ·    下一步将点击「领取」。仅预览，未操作。',w.point
    if w: return '下一步将点击「'+w.s+'」。请核对标记，点截图关闭。',w.point
    if p.daily: return '已识别城中漫游，当前页未发现可领目标。运行时将检查下方任务。',None
    return '未确认日常页面。请打开 F2 的城中漫游再预览。',None
