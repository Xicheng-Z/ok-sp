"""Bounded Silver Palace menu steps; execute only on recognized game frames."""
from compat_tabs import CompatCheck
from client import Stop,con,api,gui,ROOT,cv2,np
from vision import Page,Word,words,same_spot,exploring,TIERS,lit_gift
from bg_probe import identify,menu,stable,POPUPS,guarded
from bg_pointer import badge,is_gift
from daily_survey import checked,red_tiers,entries,points
from tab_check import labels,DAILY
from time import monotonic

class DailyRun(CompatCheck):
    def begin(self):
        self.verify()
        until=monotonic()+13
        prev=None
        start=monotonic()
        while monotonic()<until:
            pt=api.GetCursorPos()
            h=gui.WindowFromPoint(pt)
            state=(pt,h,gui.GetForegroundWindow())
            if state!=prev:
                prev=state
                start=monotonic()
            elif h and h!=self.hwnd and monotonic()-start>.8:
                return super().begin()
            self.sleep(.1)
        raise Stop('指针或遮挡窗口不稳定，未操作')
    def read(self):
        self.guard_pointer()
        a=self.grab()
        p=Page(words(a,(0,0,1920,1050)))
        self.guard_pointer()
        return a,p
    def press_ui(self,a,xy,name,check=None):
        def validate(b):
            if not same_spot(a,b,xy,60,21):raise Stop('按钮外观不够稳定，未点击'+name)
            if check:check(b)
        self._click(a,xy,name,validate)
    def esc(self):
        self.guard_pointer()
        self.key('Esc')
    def collect(self):
        a,p=checked(self)
        w=p.daily_button(a)
        if not w:return '没有已核实的免费奖励'
        self.align_reward(a,p,w)
        self.hold(.75)
        b,q=self.read()
        if q.any(*POPUPS):
            self.log('奖励画面已出现 '+w.s)
            return '奖励弹窗 '+w.s
        menu(q)
        if is_gift(w) and badge(b,w.y)<10 and badge(stable(self,b,q),w.y)<10:
            return w.s+' 红点确认消失'
        if not is_gift(w) and not any(n==m for t,n,m,y in q.rows() if abs(w.y+42-y)<25):
            return '任务行发生变化'
        return '未确认领取，不重试'
    def close_received(self,a,p):
        title=p.find('已获得','获得奖励','恭喜获得','获得物品',region=(755,90,1160,420),minimum=.53)
        foot=p.find('点击空白区域关闭','点击空白处关闭','点击空白处继续','点击任意处关闭',region=(465,790,1550,1040),minimum=.52)
        if not (title and foot):raise Stop('未见可关闭的已获得回执')
        guarded(p)
        self.log('已核实奖励回执，关闭后检查进度')
        self.press_ui(a,foot.point,'关闭已获得',lambda b:require(same_spot(a,b,title.point,43,15),'奖励标题变化'))
        self.hold(.45)
    def daily_action(self,task):
        for i in range(10):
            a,p=checked(self)
            for t,n,m,y in p.rows():
                if t!=task or n>=m or not 365<y<828:continue
                go=p.find('前往',region=(1460,y-65,1620,y-14),minimum=.53)
                if not go:continue
                def check(b):
                    require(same_spot(a,b,(610,y-73),76,19),'任务标题变化')
                    require(same_spot(a,b,(614,y),67,15),'任务进度变化')
                self.press_ui(a,go.point,'前往 '+task,check)
                self.hold(1.8)
                return '已打开 '+task+'，等待核实'
            self.guard_pointer()
            self.wheel(False,10)
        raise Stop('未定位到任务 '+task)
    def is_estate(self,p):
        return p.find('城市地产',region=(70,20,270,122),minimum=.52) and p.any('计划阶段','福荣区') and not p.any('是否','确认','确定','消耗','支付','购买后','是否购买')
    def after_receipt(self):
        a,p=self.read()
        if p.find('已获得','恭喜获得','获得奖励','获得物品',region=(755,90,1160,420),minimum=.52):
            self.close_received(a,p)
            return self.read()
        return a,p
    def open_list(self):
        a=self.grab()
        if exploring(a):
            self.guard_pointer()
            self.key('F2')
        a,p=checked(self)
        return a,p
    def claim_available(self):
        seen=set()
        a,p=checked(self)
        for step in range(9):
            w=p.daily_button(a)
            if not w:
                for k in range(3):
                    if not p.find('领取',region=(1475,330,1635,404),minimum=.51) and not red_tiers(a):break
                    if p.find('领取',region=(1475,330,1635,404),minimum=.51):
                        extra=words(a,(529,372,743,440),2.3)
                        if extra:p=Page(p.items+extra)
                    w=p.daily_button(a)
                    if w:break
                    a,p=checked(self)
                    w=p.daily_button(a)
                    if w:break
            if not w:
                self.log('可见进度 '+str(list(p.rows()))+'  红点 '+str(red_tiers(a)))
                return '本页没有能复核的领取目标'
            key=w.s if is_gift(w) else next((t for t,n,m,y in p.rows() if n==m and abs(y-w.y-42)<25),None)
            require(key and key not in seen,'本轮同一目标不重复')
            seen.add(key)
            self.log('已核对免费奖励 '+key)
            self.align_reward(a,p,w)
            self.hold(.7)
            a,p=self.after_receipt()
            menu(p)
            if is_gift(w):
                require(badge(a,w.y)<10,'档位红点未消失')
                self.log('已复核 '+key+' 红点消失')
            else:
                self.log('任务领取后检查足迹 '+str(points(p))+' 档位 '+str(red_tiers(a)))
        return '当轮到达验证次数上限'
    def world(self):
        self.guard_pointer()
        if not all(exploring(self.grab()) for _ in range(2)):raise Stop('未核实探索界面')
    def tap(self,k,duration=.125):
        self.guard_pointer()
        if k not in ['M','W','A','S','D','F','Q','E','1','2','3','4','R','T','H','J','V','G'] or not .035<=duration<=4:
            raise Stop('探索按键超出本轮范围')
        v=ord(k);bits=1|(api.MapVirtualKey(v,0)<<16)
        self.post(con.WM_KEYDOWN,v,bits)
        try:self.hold(duration)
        finally:self.post(con.WM_KEYUP,v,bits|(3<<30),True)
    def walk(self,keys,seconds):
        self.world()
        require(keys in ('W','A','S','D','WA','WD','SA','SD') and .04<=seconds<=3.9,'不支持的步长')
        down=[]
        start=monotonic()
        try:
            for k in keys:
                v=ord(k)
                bits=1|(api.MapVirtualKey(v,0)<<16)
                self.post(con.WM_KEYDOWN,v,bits)
                down.append((v,bits))
            while monotonic()-start<seconds:
                self.hold(.07)
                if not exploring(self.grab()):break
        finally:
            for v,bits in reversed(down):
                self.post(con.WM_KEYUP,v,bits|(3<<30),True)
        self.hold(.35)
        self.log(f'探索 {keys} {monotonic()-start-.35:.2f} 秒')

    def note_image(self,a,name):
        folder=ROOT/'dev'/'daily_checks'
        folder.mkdir(exist_ok=True,parents=True)
        f=folder/('当日检查'+name+'.jpg')
        f.write_bytes(cv2.imencode('.jpg',cv2.resize(a[:1020],(1120,595),interpolation=cv2.INTER_AREA),[1,89])[1].tobytes())
    def button(self,which,on):
        from background import Background,packed
        typ,wp={'L':((con.WM_LBUTTONUP,con.WM_LBUTTONDOWN),con.MK_LBUTTON),'R':((con.WM_RBUTTONUP,con.WM_RBUTTONDOWN),con.MK_RBUTTON)}[which]
        if on:self.guard_pointer()
        Background.post(self,typ[int(on)],wp if on else 0,packed(*self.point((960,540))),not on)
    def observe(self):
        self.world()
        self.button('R',True)
        try:
            for n in range(3):
                self.hold(1.38)
                self.note_image(self.grab(),'观察'+str(n))
        finally:self.button('R',False)
    def direction(self,a,kind='red'):
        y,x=np.mgrid[:279,:328]
        r=np.hypot(y-142.5,x-190)
        b,g,t=cv2.split(a[:279,:328].astype(np.int16))
        s=((t>=108)&(g<108)&(b<110)&(t>g*1.72)&(t>b*1.62)) if kind=='red' else ((t>167)&(g>118)&(g<t-12)&(g>b*1.35))
        hit=s & (r<88.3)&(r>83.5)
        if np.sum(hit)<470:return None
        import math
        degrees=np.arange(-180,180)
        angle=np.radians(degrees)
        radius=np.arange(91,116)[:,None]
        xp=np.rint(190+radius*np.sin(angle)).astype(int)
        yp=np.rint(142.5-radius*np.cos(angle)).astype(int)
        if kind=='red':s=s & (t>g*2.1)&(t>b*2.10)
        s[146:166,78:99]=False
        s[179:221,278:320]=False
        colors=s[yp,xp]
        mask=colors.sum(axis=0)
        peaks=sum(np.roll(mask,i) for i in range(-6,7))
        idx=np.argmax(peaks)
        if peaks[idx]<55:return (0,0,0)
        size=np.max(np.where(colors[:,(np.arange(-3,4)+idx)%360],radius,0))
        return int(peaks[idx]),int(degrees[idx]),int(size)
    def locked(self,a):
        t=np.load(ROOT/'日常观察状态.npy',allow_pickle=False)
        b=cv2.resize(a[:102,:],(1120,60),interpolation=cv2.INTER_AREA)
        return cv2.matchTemplate(cv2.cvtColor(b[9:54,531:590],cv2.COLOR_BGR2GRAY),t,cv2.TM_CCOEFF_NORMED).max()>.71
    def track(self,n,kind='red'):
        self.world()
        for i in range(n):
            for j in range(8):
                v=self.direction(self.grab(),kind)
                if v and v[0]>27:break
                self.hold(.11)
            self.log('小地图 '+str(v))
            if not v or v[0]<=27:break
            amt,deg,mx=v
            key=['W','WD','D','SD','S','SA','A','WA'][round(deg/45)%8]
            self.walk(key,(.42 if mx>=109 else .82) if abs(deg)<67 else (.53 if mx>=109 else .95))
            self.hold(.18)
        self.note_image(self.grab(),'抵达')

    def swivel(self,x):
        from background import Background,packed
        require(-490<=x<=490,'不支持的镜头幅度')
        for t in range(10):
            self.guard_pointer()
            Background.post(self,con.WM_MOUSEMOVE,con.MK_RBUTTON,packed(*self.point((960+int(x*t/9),540))))
            self.hold(.025)

    def middle(self):
        self.world()
        from background import Background,packed
        lp=packed(*self.point((960,540)))
        Background.post(self,con.WM_MBUTTONDOWN,con.MK_MBUTTON,lp)
        try:self.hold(.13)
        finally:Background.post(self,con.WM_MBUTTONUP,0,lp,True)
        self.hold(.55)
    def ring(self,n=5):
        for j in range(n):
            v=self.direction(self.grab())
            if v and v[0]>=44:return v
            self.hold(.08)
        return v
    def lens(self,n):
        self.world()
        self.button('R',True)
        try:
            t=monotonic()
            snap=0
            lock=False
            m=0
            while monotonic()-t<(6.9 if lock else 4.25):
                self.hold(.115)
                a=self.grab()
                if monotonic()-t>.72 and self.locked(a):
                    lock=True
                if not lock and monotonic()-t>.52:
                    v=self.direction(a)
                    if v and v[0]>66:
                        if abs(v[1])>75:break
                        k='A' if v[1]<-1 else 'D' if v[1]>24 else 'W'
                        self.tap(k,.16 if k!='W' else .23)
                    elif v and v[0]==0 and monotonic()-t>1.02:
                        self.tap('S',.23)
                if monotonic()-t>.75+snap*1.5:
                    self.note_image(a,'视野'+str(n)+'_'+str(snap))
                    snap+=1
                score=0
                for x,y in [(747,474),(705,585),(745,690)]:
                    b,g,r=cv2.split(a[y-15:y+15,x-61:x+61].astype(np.int16))
                    z=r-np.maximum(g,b)
                    score=max(score,int(np.count_nonzero((z>49)&(r>145))))
                if score>65 and lock and monotonic()-t>.7:
                    lock=True
                    m=max(score,m)
                if lock and monotonic()-t>1.15 and np.count_nonzero(a[889:943,909:1011].max(axis=2)>189)>95:
                    result=words(a,(853,866,1090,965),2.1)
                    if any('揭发' in w.s for w in result):
                        self.log('已核实揭发按钮，线索 '+str(m))
                        self.note_image(a,'揭发')
                        if m<62:continue
                        b=self.grab()
                        if not any('揭发' in w.s for w in words(b,(871,866,1060,965),2.5)):continue
                        self.button('L',True)
                        try:self.hold(.12)
                        finally:self.button('L',False)
                        return True
            self.log(f'观察 {n} 锁定 {lock} 红色线索 {m}')
            return False
        finally:
            self.button('R',False)
            self.hold(.46)
    def pursue(self,count):
        from math import sin,cos,radians
        self.world()
        words(self.grab(),(860,865,1060,964),2)
        misses=0
        last=None
        tries=0
        for n in range(count):
            v=self.ring(9)
            if not v:
                misses+=1
                if misses>=5:return '附近红色提示消失'
                self.hold(.65)
                continue
            misses=0
            area,deg,tip=v
            self.log(f'巡逻 {n} 角度{deg} 面积{area} 长度{tip}')
            close=tip>104 or area>185
            if (not area or (close and -46<=deg<=59) or (last and last[0] and last[1]>115 and abs(deg)<40)):
                if self.lens(tries):return self.after_expose()
                tries+=1
                if tries>=9:return '本轮未定位到揭发'
                if not area:self.walk('S',.26)
                elif -12<deg<29:self.walk('W',.34)
                else:self.walk('D' if deg>0 else 'A',.27)
            else:
                k=['W','WD','D','SD','S','SA','A','WA'][round((deg-6)/45)%8]
                if close:
                    if 50<abs(deg)<107:k='SD' if deg>0 else 'SA'
                    amt=.36 if abs(deg)<=85 else .65
                else:amt=.8 if abs(deg)<100 else 1.21
                self.walk(k,amt)
            last=(close,abs(deg))
        return '巡逻检查完成'
    def after_expose(self):
        from vision import hp_bar
        for n in range(15):
            self.hold(.41)
            a=self.grab()
            if n in (0,2,5,8,12):self.note_image(a,'战况'+str(n))
            b,g,r=cv2.split(a[319:510,904:1015].astype(np.int16))
            if not exploring(a) and (hp_bar(a) or np.sum((r>174)&(g<105)&(b<105))>90):
                self.button('L',True)
                try:self.hold(.16)
                finally:self.button('L',False)
                if hp_bar(a):
                    self.tap('E')
                    self.tap('Q')
        return '已触发揭发，复核战斗'
    def choice(self,labels,point,name,pause=1.1):
        a,p=self.read()
        p.guard()
        require(all(p.any(k) for k in labels),'未核实 '+name+' '+p.text[:210])
        self.press_ui(a,point,name)
        self.hold(pause)
    def interact(self,txt):
        for j in range(2):
            a=self.grab()
            p=Page(words(a,(899,438,1399,727),1.65))
            require(p.any(txt),'未核实互动 '+txt+' '+p.text[:65])
            p.guard()
        self.tap('F')
        self.hold(1.45)
    def cata(self,num):
        a,p=self.read()
        p.guard()
        require(p.any('催化剂选择','礼宾卡选择','纪念品选择') and num in (1,2,3),'未核实本轮催化剂')
        self.tap(str(num))
        self.hold(.55)
        self.card_ok()
    def card_ok(self):
        a=self.grab()
        p=Page(words(a,(0,0,530,145),1.5))
        w=Page(words(a,(1510,918,1910,1050),1.7))
        require(p.any('催化剂选择','礼宾卡选择','纪念品选择') and w.any('确认','确定') and a[970:995,1620:1660].mean()>145,'未核实本局选择 '+p.text+' '+w.text)
        self.tap('F')
        self.hold(1.55)
    def hotel(self,a):
        from vision import score
        if not hasattr(self,'hotel_ref'):
            with np.load(ROOT/'旅馆校验.npz',allow_pickle=False) as d:self.hotel_ref={n:d[n] for n in d.files}
        tests=[('esc',44,38),('lv',51,242),('hp',795,997),('bag',1782,43)]
        r=[]
        for name,x,y in tests:
            t=self.hotel_ref[name]
            r.append(round(float(score(a[y-9:y+t.shape[0]+9,x-9:x+t.shape[1]+9],t)),2))
        return r
    def in_room(self,a):
        r=self.hotel(a)
        return (r[0]>.61 and (r[1]>.53 or r[2]>.59 or r[3]>.59)) or (r[1]>.65 and r[2]>.61)
    def hfight(self,enter=True,limit=75):
        from vision import hp_bar
        if enter:
            require(self.in_room(self.grab()),'未核实旅馆客房')
            self.interact('开启战斗')
        start=monotonic()
        missed=0
        for turn in range(limit):
            a=self.grab()
            if turn<5 or turn%6==0:
                self.note_image(a,'战斗'+str(turn%30))
                self.log('战斗界面 '+str(turn)+' '+str(self.hotel(a))+' 血条 '+str(hp_bar(a)))
            if not self.in_room(a):
                missed+=1
                if missed>=12:return '房间画面变化'
                self.hold(.34)
                continue
            if turn%6==0:
                task=Page(words(a,(18,103,455,365),1.35))
                self.log('旅馆 '+task.text[:90])
                if task.any('下一个','下一间','前往','下一房','完成事件','离开','选择','与目标交互','进入下一'):return '战斗已切换'
            missed=0
            if turn%3==0:self.tap('Q',.075)
            if turn%4==0:self.tap('E',.09)
            if turn%4==2:self.tap(str([2,3,4][(turn//4)%3]),.07)
            self.button('L',True)
            try:self.hold(.57)
            finally:self.button('L',False)
            self.hold(.07)
        return '检查当前战况'
    def hotel_text(self,a,reg=(18,85,585,380),scale=1.45):
        return Page(words(a,reg,scale))
    def rope(self):
        a=self.grab()
        require(self.in_room(a),'不在旅馆')
        p=self.hotel_text(a)
        require(p.any('下一房','下一个房','下一间','下一房间','选择一扇门') and not p.any('开启战斗'),'核实出口 '+p.text)
        p=self.hotel_text(a,(80,50,1830,690),1.2)
        require(p.any('钩索','钩绳','钩锁','钓索','钩爪','钩素','钩系'),'未看到钩索 '+p.text)
        self.tap('F')
        self.hold(2.3)
    def hmove(self,keys,amt):
        require(keys in ['W','A','S','D','WA','WD','SA','SD'] and .04<=amt<=3.7,'无效移动')
        require(self.in_room(self.grab()),'未见旅馆标识')
        down=[]
        try:
            for k in keys:
                v=ord(k); bits=1|(api.MapVirtualKey(v,0)<<16)
                self.post(con.WM_KEYDOWN,v,bits)
                down.append((v,bits))
            end=monotonic()+amt
            while monotonic()<end:
                self.hold(.053)
                if not self.in_room(self.grab()):break
        finally:
            for v,bits in reversed(down):self.post(con.WM_KEYUP,v,bits|(3<<30),True)
        self.hold(.33)
    def door(self):
        self.hold(1.85)
        a=self.grab()
        if not self.in_room(a):return '等待换房'
        p=self.hotel_text(a,(899,427,1450,698),1.75)
        self.log('门口 '+p.text[:65])
        if p.any('开启战斗'):return self.hfight()
        return '查看新位置'
    def enter_room(self,steps):
        for key,amt in steps:
            if not self.in_room(self.grab()):break
            self.hmove(key,amt)
        self.hold(2.7)
        for n in range(6):
            a=self.grab()
            if self.in_room(a):
                p=self.hotel_text(a)
                self.log('进度 '+p.text[:95])
                if p.any('击败','击退','战胜','消灭','打败','击杀'):return self.resolve(False)
                if p.any('开启战斗','战斗开始','进入战斗','开始战斗'):
                    if self.hotel_text(a,(910,470,1390,705),1.6).any('开启战斗'):return self.resolve(True)
                    self.hold(.54)
                    continue
                return '旅馆待检查'
            self.hold(.52)
        return '复核房间'
    def resolve(self,start):
        self.log(self.hfight(start))
        self.hold(3.1)
        a=self.grab()
        if self.hotel_text(a,(0,0,450,165),1.4).any('催化剂选择','礼宾卡选择','纪念品选择'):
            self.note_image(a,'新卡')
            self.cata(2)
            self.hold(2.4)
            self.note_image(self.grab(),'出发')
            self.rope()
            return '已完成战斗并使用钩索'
        return '画面变化，继续核实'
    def story7(self):
        for i in range(7):
            a=self.grab()
            title=self.hotel_text(a,(440,775,1520,1025),1.25)
            if not title.any('希尔伯特旅馆','地狱厨神','地狱厨','总厨','食肉者狂欢','套餐'):return '核对场景变化 '+title.text[:48]
            text=self.hotel_text(a,(975,310,1880,820),1.15)
            if len(text.text)>2:return '选项 '+text.text[:160]
            self.log('旅馆事件 '+title.text[:50])
            self.press_ui(a,(621,851),'继续事件文本')
            self.hold(1.1)
        return '确认对话位置'


def require(ok,msg):
    if not ok:raise Stop(msg)

def execute(c):
    c.begin()
    a,p=checked(c)
    value=points(p)
    if value is None:
        value=points(Page(words(a,(235,288,462,858),1.75)))
    if value is not None and value>=100 and not red_tiers(a):
        return '足迹已满且没有亮起档位，未点击'
    return c.claim_available()
