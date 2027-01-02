"""Foreground-free input compatibility test for one Silver Palace daily page."""
from time import monotonic
from background import (Background, Stop, packed, identify, reward_key,
                        gui, api, con, win32process, permission_issue, same_spot,
                        exploring, lit_gift, TIERS, run_daily)
from vision import cv2
from sequence import guarded

class Direct(Background):
    """Synchronous bounded window delivery. A return value is NOT a UI acknowledgement."""
    def post(self,msg,wp,lp,release=False):
        if not release: self.check()
        if not gui.IsWindow(self.hwnd) or win32process.GetWindowThreadProcessId(self.hwnd)[1]!=self.pid:
            raise Stop('游戏窗口已关闭或替换')
        if msg not in (con.WM_KEYDOWN,con.WM_KEYUP,con.WM_MOUSEMOVE,
                       con.WM_MOUSEWHEEL,con.WM_LBUTTONDOWN,con.WM_LBUTTONUP):
            raise Stop('不支持的窗口消息')
        timeout=700
        deadline=getattr(self,'key_deadline',None)
        if msg==con.WM_KEYDOWN and deadline is not None:
            timeout=min(timeout,int((deadline-monotonic())*1000))
            if timeout<1:raise Stop('移步时间已用完，停止按键')
        elif msg==con.WM_KEYUP and release:
            # A stalled release must not monopolise the next key's cleanup.
            timeout=100
        try:
            ok,_=gui.SendMessageTimeout(self.hwnd,msg,wp,lp,con.SMTO_BLOCK|con.SMTO_ABORTIFHUNG|0x20,timeout)
        except gui.error as e:
            raise Stop(f'窗口未能处理消息，Windows 错误 {e.winerror}。停止测试') from e
        if not ok: raise Stop('游戏窗口响应超时，已停止')

    def verify(self):
        self.check()
        if permission_issue(self.hwnd): raise Stop('助手与游戏权限不匹配，没有发送输入')

    def key(self,key,queued=False):
        self.verify()
        vk={'Esc':con.VK_ESCAPE,'F2':con.VK_F2}[key]
        bits=1|(api.MapVirtualKey(vk,0)<<16)
        send=super().post if queued else self.post
        try:
            send(con.WM_KEYDOWN,vk,bits)
            self.sleep(.15)
        finally:
            send(con.WM_KEYUP,vk,bits|(3<<30),True)
        self.sleep(1.8)

    def aim(self,point):
        self.verify()
        x,y=point
        if not (0<x<1920 and 0<y<1080): raise Stop('超出客户区')
        px,py=round(x*self.size[0]/1920),round(y*self.size[1]/1080)
        for dx in (-4,0):
            self.post(con.WM_MOUSEMOVE,0,packed(px+dx,py))
            self.sleep(.08)
        self.sleep(.21)
        return px,py

    def scroll(self,up=False,queued=False):
        px,py=self.aim((1000,541))
        xy=packed(px+self.box[0],py+self.box[1])
        send=super().post if queued else self.post
        send(con.WM_MOUSEWHEEL,((120 if up else -120)&65535)<<16,xy)
        self.sleep(1.05)

    def dispatch(self,kind,point=None):
        if kind=='F2': return self.key('F2')
        if kind=='滚动': return self.scroll()
        if kind!='点击': raise Stop('不支持的动作')
        xy=packed(*self.aim(point))
        try:
            self.post(con.WM_LBUTTONDOWN,con.MK_LBUTTON,xy)
            self.sleep(.16)
        finally: self.post(con.WM_LBUTTONUP,0,xy,True)
        self.sleep(1.8)

POPUPS=('获得奖励','获得物品','恭喜获得','获得道具','奖励详情','已获得')
def menu(p):
    if p is None: raise Stop('没有检测到城中漫游')
    guarded(p)
    if p.any(*POPUPS,'关闭弹窗','升级材料','退出游戏') or not p.daily or not list(p.rows()):
        raise Stop('日常已变化或有弹窗，停止测试')

def stable(c,a,p):
    menu(p)
    b=c.grab()
    y=next(p.rows())[3]
    if not same_spot(a,b,(610,y),68,16):
        raise Stop('日常列表发生变化，停止输入')
    return b

def open_daily(c,queued=False):
    for mode in (queued,not queued):
        if not exploring(c.grab()): raise Stop('探索标识发生变化，不发送 F2')
        c.log('键盘 · 在探索页尝试 F2'+('（队列）' if mode else '（同步）'))
        c.key('F2',mode)
        a,p=identify(c)
        if p is not None:
            menu(p)
            c.log('键盘 · 已核实 F2 打开城中漫游')
            return a,p
    raise Stop('键盘 · 两种方式均未能打开城中漫游，停在探索页')

def check_wheel(c,a,p):
    for queued in (False,True):
        stable(c,a,p)
        old={s:y for s,n,m,y in p.rows() if s!='任务'}
        c.log('滚轮 · 向下一个刻度'+('（队列）' if queued else '（同步）'))
        c.scroll(False,queued)
        b,q=identify(c)
        menu(q)
        changes=[old[s]-y for s,n,m,y in q.rows() if s in old]
        if any(d>=10 for d in changes):
            c.log('滚轮 · 已核实列表向上移动，尝试回到原位')
            stable(c,b,q)
            c.scroll(True,queued)
            a,p=identify(c)
            menu(p)
            if any(abs(old[s]-y)<9 for s,n,m,y in p.rows() if s in old):
                c.log('滚轮 · 已核实列表回到原位')
            else: c.log('滚轮 · 未确认列表回到原位')
            return a,p,True
        if not changes or any(abs(d)>=10 for d in changes):
            c.log('滚轮 · 列表发生变化，无法核实移动方向')
            return b,q,None
        a,p=b,q
    c.log('滚轮 · 两种方式均未见列表移动，可能未响应或已到底')
    return a,p,False

def check_target(c,a,p):
    menu(p)
    w=p.daily_button(a)
    if not w:
        c.log('点击 · 当前无明确可领目标，跳过')
        return a,p,None
    key=reward_key(w,p)
    gift=w.s.endswith('档礼包') and w.point in [(327,y) for _,y in TIERS]
    if not key or (not gift and w.s!='领取'): raise Stop('不属于免费奖励')
    b=stable(c,a,p)
    if not same_spot(a,b,w.point,38,14): raise Stop('领取图案不稳定')
    if gift:
        if not lit_gift(b,w.y) or not same_spot(a,b,(378,815),52,29):
            raise Stop('档位或足迹发生变化')
    elif not same_spot(a,b,(615,w.y+42),72,16):
        raise Stop('任务进度发生变化')
    c.log('点击 · 只向游戏窗口同步发送一次「'+w.s+'」')
    c.dispatch('点击',w.point)
    b,q=identify(c)
    if q is not None and q.any(*POPUPS):
        c.log('点击 · 已出现奖励弹窗，停止后续测试，保留画面')
        return b,q,True
    menu(q)
    if gift:
        if lit_gift(b,w.y):
            c.log('点击 · 礼包红点仍在，未领取，不重试')
            return b,q,False
        c.sleep(.65)
        fresh=stable(c,b,q)
        if lit_gift(fresh,w.y): raise Stop('礼包图案不稳定，结果未知')
        c.log('点击 · 两次复查均未识别到原礼包红点')
        return b,q,True
    if any((s,m)==key and n==m for s,n,m,y in q.rows()):
        c.log('点击 · 原任务仍在列表中，未确认领取')
        return b,q,False
    c.log('点击 · 已完成任务行发生变化，待核对奖励')
    return b,q,True

def probe(c):
    c.verify()
    a,p=identify(c)
    if p is None:
        a,p=open_daily(c)
    stable(c,a,p)
    c.log('已确认城中漫游，分项检查后台输入')
    c.aim((1000,541))
    hovered=c.grab()
    # Compare only the interior of the row, excluding labels and animated badges.
    diff=cv2.absdiff(a[490:565,880:1160],hovered[490:565,880:1160]).mean()
    c.log(f'悬停 · 任务行亮度差 {diff:.1f}，'+('检测到变化' if diff>9 else '未见明显变化'))
    a,p,wheel=check_wheel(c,a,p)
    a,p,clicked=check_target(c,a,p)
    if clicked:
        if p.any(*POPUPS): return '出现奖励弹窗，已结束'
        if p.daily_button(a): return '奖励状态已变化，本次测试不重复领取'
        return '已观察到领取后的画面变化，请核对到账情况'
    for queued in (False,True):
        stable(c,a,p)
        c.log('键盘 · 在日常页尝试 Esc'+('（队列）' if queued else '（同步）'))
        c.key('Esc',queued)
        a,p=identify(c)
        if p is None:
            c.log('键盘 · 已确认 Esc 返回探索')
            open_daily(c,queued)
            return '已确认后台键盘能切换日常页面。点击仍待验证'
        menu(p)
    c.log('键盘 · 两种方式均未见 Esc 返回探索，没有在菜单中盲按 F2')
    if wheel: return '已核实后台滚轮生效，未确认其他输入'
    return '测试结束。未确认后台输入有效，没有切换前台'
