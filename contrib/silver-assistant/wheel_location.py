"""Probe spatial routing, independently of hover and foreground focus."""
from daily_survey import (Survey,checked,stable,menu,Stop,entries,differences,
    badge,lit_gift,is_gift,confirm,unchanged,identify,POPUPS,packed,
    covered,gui,api,con,same_spot)
from bg_pointer import cursor_safe,distance,client_point,under_pointer

import numpy as np
import time
from background import Background

def icon(a,w):
    return a[w.y-37:w.y+37,w.x-37:w.x+37].copy()

def changed_icon(idle,tests):
    if not tests:return 0
    lo=np.minimum.reduce(idle).astype(np.int16)
    hi=np.maximum.reduce(idle).astype(np.int16)
    masks=[]
    for x in tests:
        d=x.astype(np.int16)
        masks.append(np.maximum(lo-d,d-hi).max(axis=2)>32)
    return int(np.count_nonzero(np.mean(masks,axis=0)>=.6))

class SpatialSurvey(Survey):
    def at(self,point,up):
        self.verify()
        x,y=client_point(point,self.size)
        screen=gui.ClientToScreen(self.hwnd,(x,y))
        wp=((120 if up else -120)&65535)<<16
        # Send only a wheel packet; do not precede with WM_MOUSEMOVE.
        self.post(con.WM_MOUSEWHEEL,wp,packed(*screen))
        self.sleep(.82)

    def click_proven(self,a,p,w):
        self.verify()
        if not is_gift(w) or p.daily_button(a)!=w:raise Stop('不是已复核的免费档位')
        stable(self,a,p)
        # Keep desktop and message coordinates aligned. If the client route
        # changes with the window origin, don't issue a press.
        with under_pointer(self,w.point) as (xy,validate):
            validate()
            self.at(w.point,True)
            validate()
            b=self.frames.next(self.check,.9)
            unchanged(a,b,p,w)
            if differences(a,b)>120:raise Stop('按下之前列表发生变化')
            validate()
            # Compare against a full animation cycle instead of a single frame.
            lp=packed(*xy)
            msg=Background.post
            def sample_icon(seconds):
                frames=[]
                deadline=time.monotonic()+seconds
                while time.monotonic()<deadline:
                    validate()
                    frame=self.frames.next(self.check,.45)
                    frames.append(icon(frame,w))
                return frames
            msg(self,con.WM_MOUSEMOVE,0,lp)
            idle=sample_icon(1.45)
            b=self.frames.next(self.check,.6)
            unchanged(a,b,p,w)
            validate()
            self.log(f'排队方式复核「{w.s}」手势，只投递一次')
            try:
                msg(self,con.WM_LBUTTONDOWN,con.MK_LBUTTON,lp)
                pressed=sample_icon(.182)
            finally:
                msg(self,con.WM_LBUTTONUP,0,lp,True)
            released=sample_icon(.34)
            validate()
            self.log(f'基线 {len(idle)} 帧，按下 {len(pressed)} 帧，松开 {len(released)} 帧')
            self.log(f'去除动画后，图标持续变化像素  按下 {changed_icon(idle,pressed)}  松开 {changed_icon(idle,released)}')
        self.sleep(2)

def delta(p,q):
    source={e.title:e.y for e in entries(p)}
    shifts=[source[e.title]-e.y for e in entries(q) if e.title in source]
    if len(shifts)<2:return None
    if max(shifts)-min(shifts)>4:return None
    return int(round(sum(shifts)/len(shifts)))

def route(c):
    c.verify()
    a,p=checked(c)
    w=p.daily_button(a)
    if not w or not is_gift(w):return '没有可供定位的免费档位'
    front=gui.GetForegroundWindow()
    anchor=api.GetCursorPos()
    def stationary():
        c.check()
        return (gui.GetForegroundWindow()==front and covered(front) and
                distance(api.GetCursorPos(),anchor)<=3 and cursor_safe(front,anchor))
    if not stationary():return '遮挡或指针不稳定，未测试'
    c.log('核实两个列表位置与档位位置的滚动差异')
    def compare(label,pt):
        if not stationary():raise Stop('指针或前台变化，已停止')
        ref,page,_=confirm(c,w.point)
        stable(c,ref,page)
        if differences(a,ref)>150: raise Stop('尚未回到同一页，停止对比')
        c.at(pt,False)
        b,q=checked(c)
        dy=delta(page,q)
        diff=differences(ref,b)
        c.log(f'{label}  行位移 {dy}  变化像素 {diff}')
        if dy is None:raise Stop('任务文字不稳定，停止对比')
        if dy>=8:
            stable(c,b,q)
            c.at(pt,True)
            d,r=checked(c)
            if delta(page,r)!=0 or differences(ref,d)>150:
                raise Stop('滚动复位未确认，已停止')
            c.log('已核实列表复位')
            return True
        if abs(dy)<=2 and diff<150: return False
        raise Stop('没有可靠位移判据')
    if not compare('任务区 A',(990,510)):return '仅给滚轮坐标时任务区没有变化，未点击'
    if compare('档位区',w.point): return '档位区与任务区均触发相同列表滚动，无法验证位置，未点击'
    if not compare('任务区 B',(830,662)):return '第二个列表位置未响应，未点击'
    if compare('档位区复测',w.point):return '两次档位测试不一致，未点击'
    if not stationary():raise Stop('前台条件已变化，未点击')
    c.log('重复核实列表区与档位区对滚轮有不同反应')
    a,p,w=confirm(c,w.point)
    c.click_proven(a,p,w)
    b,q=identify(c)
    if q is not None and q.any(*POPUPS):return '已看到奖励弹窗，保留现场'
    menu(q)
    c.sleep(1.0)
    fresh=stable(c,b,q)
    if badge(b,w.y)<10 and badge(fresh,w.y)<10 and same_spot(a,fresh,(378,815),52,29):
        return '档位红点连续两次消失，足迹区域未变'
    return '未确认领取。后台滚轮能区分位置，左键未能完成领取，停止重试'
