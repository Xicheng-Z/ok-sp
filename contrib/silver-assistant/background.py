"""One experimental, game-only daily reward pass. No foreground fallback."""
from contextlib import contextmanager
from bg_capture import Reader
from client import Stop,gui,con,api,permission_issue,win32process,threading,ROOT
from vision import Page,words,exploring,same_spot,lit_gift,TIERS
from sequence import guarded

def packed(x,y):
    if not (-32768<=x<=32767 and -32768<=y<=32767):
        raise Stop('窗口坐标超出支持范围')
    return (x&65535)|((y&65535)<<16)

@contextmanager
def held_keys(c,keys,*,interval=0,deadline=None):
    """A synchronous key-down timeout does not prove the game missed it."""
    previous=getattr(c,'key_deadline',None)
    held=[]
    c.key_deadline=deadline if deadline is not None else previous
    try:
        for key in keys:
            c.guard_pointer()
            vk=ord(key)
            bits=1|(api.MapVirtualKey(vk,0)<<16)
            held.append((vk,bits))
            c.post(con.WM_KEYDOWN,vk,bits)
            if interval:c.hold(interval)
        yield
    finally:
        failures=[]
        try:
            for vk,bits in reversed(held):
                try:c.post(con.WM_KEYUP,vk,bits|(3<<30),True)
                except Exception as exc:failures.append((vk,exc))
        finally:
            c.key_deadline=previous
        if failures:
            details='，'.join(f'VK {vk} {exc}' for vk,exc in failures)
            # A failed release must not trigger a resumable restart.
            raise Stop('按键复位失败，停止任务。'+details) from failures[0][1]

class Background(Reader):
    def post(self,msg,wp,lp,release=False):
        if not release: self.check()
        # On cancellation, still release a pressed button on the original window only.
        if not gui.IsWindow(self.hwnd) or win32process.GetWindowThreadProcessId(self.hwnd)[1]!=self.pid:
            raise Stop('游戏窗口已关闭')
        try:
            gui.PostMessage(self.hwnd,msg,wp,lp)
        except gui.error as e:
            raise Stop(f'窗口拒收后台消息，Windows 错误 {e.winerror}。没有改用前台操作') from e

    def dispatch(self,kind,point=None):
        self.check()
        if permission_issue(self.hwnd):
            raise Stop('无法同权限操作游戏。仅完成读图，没有发送消息。')
        if kind=='F2':
            vk=con.VK_F2
            bits=1|(api.MapVirtualKey(vk,0)<<16)
            self.post(con.WM_KEYDOWN,vk,bits)
            try: self.sleep(.065)
            finally: self.post(con.WM_KEYUP,vk,bits|(3<<30),True)
        elif kind in ('点击','滚动'):
            x,y=point
            if not (0<x<1920 and 0<y<1080): raise Stop('超出游戏范围')
            px,py=round(x*self.size[0]/1920),round(y*self.size[1]/1080)
            where=packed(px,py)
            self.post(con.WM_MOUSEMOVE,0,where)
            self.sleep(.08)
            if kind=='滚动':
                self.post(con.WM_MOUSEWHEEL,(-240&65535)<<16,packed(px+self.box[0],py+self.box[1]))
            else:
                self.post(con.WM_LBUTTONDOWN,con.MK_LBUTTON,where)
                try: self.sleep(.07)
                finally: self.post(con.WM_LBUTTONUP,0,where,True)
        else: raise Stop('后台不支持该操作')
        self.sleep(1.55 if kind=='F2' else 1.15)

def identify(c):
    a=c.grab()
    if exploring(a): return a,None
    p=Page(words(a))
    c.check()
    guarded(p)
    return a,p

def listing(p):
    return tuple((name,n,m,round(y/25)) for name,n,m,y in p.rows())

def reward_key(w,p):
    if w.s=='领取':
        return next(((name,m) for name,n,m,y in p.rows() if n==m and 16<=y-w.y<=67),None)
    return w.s

def run_daily(c,preview=False):
    a,p=identify(c)
    if p is None:
        if preview: return '后台识别到探索，可尝试发送 F2。检测未操作'
        if not exploring(c.grab()): raise Stop('探索画面已变化')
        c.log('尝试向游戏窗口单独发送 F2')
        c.dispatch('F2')
        a,p=identify(c)
        if p is None: raise Stop('F2 后仍在探索，无法确认游戏支持后台按键。已停止')
        if not p.daily and not p.daily_button(a): raise Stop('F2 后未确认待办事项，已停止')
        c.log('已确认 F2 后出现待办事项')
    seen=set()
    pages=set()
    prior=None
    pending_popup=False
    count=0
    for _ in range(24):
        if p is None: raise Stop('日常界面消失，已停止')
        popup=p.any('获得奖励','获得物品','恭喜获得','获得道具','奖励详情','已获得')
        if popup:
            if not pending_popup: raise Stop('发现奖励弹窗，未重复操作')
            c.log('游戏已显示奖励弹窗')
            if getattr(c,'stop_at_popup',False) is True:return '游戏已显示奖励弹窗，本轮结束，未点击弹窗'
            w=p.find('点击空白处关闭','点击任意处关闭','点击空白处继续','点击空白区域关闭','点击空白处退出',region=(300,520,1620,1050))
            if not w: return '已出现奖励弹窗，没有明确关闭提示，停在此处'
            pending_popup=False
        else:
            w=p.daily_button(a)
            if not p.daily and not w: raise Stop('未确认城中漫游，请从探索或日常页面运行')
            pending_popup=False
        rows=listing(p)
        if prior and not popup:
            action,key,old,loc=prior
            if action=='滚动':
                if rows==old or rows in pages:
                    return f'列表未继续变化，可能已到底或未响应滚轮。已尝试领取 {count} 次'
                c.log('滚动后任务列表已变化')
            elif action=='礼包':
                if lit_gift(a,loc[1]): raise Stop('礼包红点仍在，后台点击未生效或响应较慢，已停止')
                if not rows: raise Stop('无法核实礼包结果，停止操作')
                c.log('已核实该档礼包红点消失')
            elif action=='任务':
                if rows==old or (w and reward_key(w,p)==key):
                    raise Stop('任务行未确认更新，已停止后台点击')
                c.log('任务列表已更新')
            elif action=='切页' and not p.daily: raise Stop('未成功切换城中漫游')
        if preview:
            return ('后台识别到「'+w.s+'」，没有发送输入' if w else '已识别城中漫游，本页无可领目标，未操作')
        if w:
            key=reward_key(w,p)
            if popup: action='关闭'
            elif w.s=='领取': action='任务'
            elif w.s.endswith('档礼包') and w.point in [(327,y) for _,y in TIERS]: action='礼包'
            elif w.s=='城中漫游': action='切页'
            else: raise Stop('未授权的目标，已停止')
            if not popup:
                if key is None or key in seen: raise Stop('目标重复或不明确，已停手')
                seen.add(key)
            fresh=c.grab()
            if not same_spot(a,fresh,w.point,38,14): raise Stop('目标发生变化，未操作')
            if action=='礼包' and (not lit_gift(fresh,w.y) or not same_spot(a,fresh,(378,815),52,29)):
                raise Stop('礼包或足迹发生变化')
            if action=='任务' and not same_spot(a,fresh,(615,w.y+42),72,16):
                raise Stop('任务进度发生变化')
            c.log('尝试后台点击「'+w.s+'」')
            c.dispatch('点击',w.point)
            prior=action,key,rows,w.point
            if action in ('任务','礼包'):
                pending_popup=True
                count+=1
        else:
            if not rows or rows in pages or len(pages)>=6:
                return f'本轮结束，已尝试领取 {count} 次'
            if any(n==m and p.find('领取',region=(1470,y-67,1615,y-16),minimum=.51)
                   for _,n,m,y in p.rows()):
                raise Stop('领取图案不匹配，停止翻页')
            if not same_spot(a,c.grab(),(610,next(p.rows())[3]),68,16):
                raise Stop('列表已经变化，停止翻页')
            pages.add(rows)
            c.log('尝试后台滚动列表')
            c.dispatch('滚动',(1030,566))
            prior='滚动',None,rows,None
        a,p=identify(c)
    return '本轮达到操作上限'
