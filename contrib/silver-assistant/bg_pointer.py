"""Match game client and desktop coordinates without moving the physical cursor."""
from contextlib import contextmanager
import time
from client import gui,api,con,down,rect,win32process,Stop,ct
from bg_probe import Direct,menu,identify,stable,packed,open_daily,POPUPS
from background import reward_key
from vision import same_spot,lit_gift,TIERS,cv2,np,CLAIM,score

FLAGS=con.SWP_NOSIZE|con.SWP_NOZORDER|con.SWP_NOOWNERZORDER|con.SWP_NOACTIVATE
BUTTONS=(con.VK_LBUTTON,con.VK_RBUTTON,con.VK_MBUTTON,con.VK_XBUTTON1,con.VK_XBUTTON2)

def distance(a,b):
    return max(abs(x-y) for x,y in zip(a,b))

def client_point(point,size):
    x,y=point
    if not (0<x<1920 and 0<y<1080): raise Stop('目标不在游戏内')
    return round(x*size[0]/1920),round(y*size[1]/1080)

def shifted_box(cursor,point,size):
    x,y=cursor
    px,py=client_point(point,size)
    return (x-px,y-py,x-px+size[0],y-py+size[1])

def covered(front):
    if not front or gui.IsIconic(front) or not gui.IsWindowVisible(front): return False
    if api.GetSystemMetrics(con.SM_CMONITORS)!=1: return False
    work=api.GetMonitorInfo(api.MonitorFromPoint((0,0)))['Work']
    l,t,r,b=gui.GetWindowRect(front)
    x,y,u,v=work
    if not (l<=x and t<=y and r>=u and b>=v): return False
    ex=gui.GetWindowLong(front,con.GWL_EXSTYLE)
    return not (ex & (con.WS_EX_LAYERED|con.WS_EX_TRANSPARENT))

def cursor_safe(front,pt):
    if any(down(k) for k in BUTTONS): return False
    root=gui.GetAncestor(gui.WindowFromPoint(pt),con.GA_ROOT)
    if root!=front: return False
    return True

def wait_still(c,timeout=18):
    until=time.monotonic()+timeout
    candidate=None
    noticed=False
    since=time.monotonic()
    while time.monotonic()<until:
        c.check()
        front=gui.GetForegroundWindow()
        pointer=api.GetCursorPos()
        if covered(front) and cursor_safe(front,pointer):
            here=front,pointer
            if here!=candidate: candidate=here; since=time.monotonic()
            if time.monotonic()-since>.25: return here
        else:
            candidate=None
            if not noticed:
                c.log('等待单屏的最大化窗口遮挡游戏，鼠标需停在该窗口内，最长 18 秒')
                noticed=True
        c.sleep(.055)
    raise Stop('遮挡或指针条件不满足，未移动游戏、未点击')

def same_game(c):
    return gui.IsWindow(c.hwnd) and win32process.GetWindowThreadProcessId(c.hwnd)[1]==c.pid

def move_only(c,box):
    if not same_game(c): raise Stop('原游戏窗口已关闭')
    gui.SetWindowPos(c.hwnd,0,box[0],box[1],0,0,FLAGS)

def at_box(c,box):
    return gui.GetWindowRect(c.hwnd)==box and rect(c.hwnd)==box

def restore(c,origin):
    if not same_game(c): return
    for _ in range(2):
        try:
            if at_box(c,origin): return
            move_only(c,origin)
            for i in range(10):
                if at_box(c,origin): return
                time.sleep(.024)
        except (gui.error,Stop): pass
    raise Stop('无法核实游戏已恢复原位，请检查游戏窗口位置')

def assert_aligned(c,front,anchor,pixel):
    c.check()
    if gui.GetForegroundWindow()!=front or not covered(front):
        raise Stop('前台或遮挡变化，取消后台定位')
    p=api.GetCursorPos()
    if distance(p,anchor)>2 or not cursor_safe(front,p):
        raise Stop('检测到鼠标移动或按键，已中断对齐')
    if distance(gui.ScreenToClient(c.hwnd,p),pixel)>2:
        raise Stop('游戏客户区与指针偏差超过 2 像素，未点击')

@contextmanager
def under_pointer(c,point):
    c.verify()
    origin=c.box
    if not at_box(c,origin) or ct.windll.user32.IsZoomed(c.hwnd):
        raise Stop('请使用单屏无边框窗口，尺寸或窗口边框不匹配')
    front,anchor=wait_still(c)
    pixel=client_point(point,c.size)
    target=shifted_box(anchor,point,c.size)
    moved=distance(origin,target)>2
    try:
        c.verify()
        if not covered(front) or gui.GetForegroundWindow()!=front or not cursor_safe(front,anchor):
            raise Stop('前台窗口已改变，停止定位')
        if moved:
            move_only(c,target)
            if not at_box(c,target):
                raise Stop('游戏未按预期移动，取消定位')
            c.box=target
        def validate(): assert_aligned(c,front,anchor,pixel)
        validate()
        yield pixel,validate
    finally:
        c.box=origin
        if moved:
            restore(c,origin)
            if same_game(c): c.log('后台游戏窗口已恢复原位')

def badge(a,y):
    b,g,r=cv2.split(a[y-31:y-10,341:363].astype(np.int16))
    return int(np.count_nonzero((r>175)&(r-g>85)&(r-b>90)))

def is_gift(w): return w.s.endswith('档礼包') and w.point in [(327,y) for _,y in TIERS]

def confirm(c,point):
    a,p=identify(c)
    menu(p)
    w=p.daily_button(a)
    if not w or w.point!=point or not reward_key(w,p) or not (is_gift(w) or w.s=='领取'):
        raise Stop('未复核到同一免费领取目标，未操作')
    return a,p,w

def unchanged(a,b,p,w):
    progress=next(p.rows())[3]
    if not same_spot(a,b,(610,progress),68,16):
        raise Stop('日常列表已经变化，未点击')
    if is_gift(w):
        if not same_spot(a,b,(378,815),52,29) or badge(b,w.y)<49 or not lit_gift(b,w.y):
            raise Stop('足迹、红点或礼包图案已变化，未点击')
    elif w.s=='领取':
        if not same_spot(a,b,(615,w.y+42),72,16) or score(b[w.y-30:w.y+30,1480:1610],CLAIM)<.72:
            raise Stop('任务或领取文字已变化，未点击')
    else: raise Stop('后台点击只处理免费奖励')

class Aligned(Direct):
    def align_reward(self,a,p,w):
        if not (is_gift(w) or w.s=='领取'): raise Stop('不是已校验的奖励')
        stable(self,a,p)
        with under_pointer(self,w.point) as (pixel,validate):
            # No cursor or global mouse APIs. Keep the two coordinate systems consistent.
            xy=packed(*pixel)
            for dx in (-2,0):
                validate()
                self.post(con.WM_MOUSEMOVE,0,packed(pixel[0]+dx,pixel[1]))
                self.sleep(.06)
            validate()
            b=self.frames.next(self.check,timeout=.9)
            unchanged(a,b,p,w)
            validate()
            self.log('坐标复核通过 · 屏幕与客户区误差 ≤ 2 像素，尝试一次「'+w.s+'」')
            try:
                self.post(con.WM_LBUTTONDOWN,con.MK_LBUTTON,xy)
                self.sleep(.073)
            finally:
                self.post(con.WM_LBUTTONUP,0,xy,True)
            self.sleep(.095)
            validate()
        self.sleep(1.45)
    def dispatch(self,kind,point=None):
        if kind!='点击': return super().dispatch(kind,point)
        a,p,w=confirm(self,point)
        self.align_reward(a,p,w)

def check_rows(c,a,p):
    ys=[y-42 for _,_,_,y in p.rows() if 346<=y<=808]
    if len(ys)<2: return None
    def light(b,y): return b[y-24:y+24,910:1120].mean()
    y,z=ys[:2]
    c.aim((1000,y))
    b=c.grab()
    c.aim((1000,z))
    d=c.grab()
    followed=light(b,y)-light(d,y)>9 and light(d,z)-light(b,z)>9
    c.log('悬停 · '+('高亮随消息坐标切换' if followed else '未检测到两行高亮随消息切换'))
    if followed: return True
    # Observe two plain areas of the list while aligned. Never click a task row.
    samples=[]
    for position in (y,z):
        stable(c,a,p)
        with under_pointer(c,(1000,position)) as (xy,check):
            for offset in (-2,0):
                check()
                c.post(con.WM_MOUSEMOVE,0,packed(xy[0]+offset,xy[1]))
                c.sleep(.10)
            c.sleep(.12)
            check()
            live=c.frames.next(c.check,timeout=.85)
            check()
            samples.append((light(live,y),light(live,z)))
    dy,dz=samples[0][0]-samples[1][0],samples[1][1]-samples[0][1]
    c.log(f'对齐后高亮变化  {dy:.1f} / {dz:.1f}')
    return bool(dy>9 and dz>9)

def mouse_probe(c):
    c.verify()
    a,p=identify(c)
    if p is None: a,p=open_daily(c)
    stable(c,a,p)
    w=p.daily_button(a)
    if not w: return '没有识别到免费奖励，不测试点击'
    if check_rows(c,a,p) is False:
        return '两次对齐都未验证悬停跟随，跳过重复点击。键盘、滚轮仍可单独使用'
    a,p,w=confirm(c,w.point)
    c.log('已复核「'+w.s+'」，只在游戏被遮挡时短暂对齐窗口')
    c.align_reward(a,p,w)
    b,q=identify(c)
    if q is not None and q.any(*POPUPS): return '已出现奖励提示，已停止，保留弹窗'
    menu(q)
    if is_gift(w):
        c.sleep(.65)
        d=stable(c,b,q)
        if badge(b,w.y)>=49 or badge(d,w.y)>=49:
            return '礼包红点仍在，未确认领取，不再点击'
        if max(badge(b,w.y),badge(d,w.y))>10 or not same_spot(a,d,(378,815),52,29):
            return '档位图案发生变化，结果不明，未再点击'
        return '原档位红点连续两次消失，足迹未变，请核对奖励'
    if any((s,m)==reward_key(w,p) and n==m for s,n,m,y in q.rows()):
        return '任务行未更新，未确认领取'
    return '原任务行已变化，请核对奖励'
