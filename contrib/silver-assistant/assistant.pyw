from tasks import *
from sequence import once
import queue,traceback,sys
import tkinter as tk
from tkinter import ttk,messagebox
from PIL import Image,ImageTk
import winsound

dark='#102237'
paper='#f5f3ed'
gold='#efca89'
ink='#19334c'
gray='#566676'
teal='#12665f'
font='Microsoft YaHei UI'
modes=['日常领取','自动战斗','角色养成','自选流程']
tips=['从探索或待办事项开始，领取城中漫游的可见奖励。','先进入战斗，靠近敌人。助手负责普攻、技能和绝技。','先选好角色并打开升级页。只预选普通经验材料，由你确认。','从记录时的第一个菜单开始。用 F7 添加日常按钮。']
class App:
    def __init__(self,root):
        self.root=root
        root.title('银城助手   /   白银之城 · TapTap PC   1.3')
        root.configure(bg=paper)
        root.resizable(False,False)
        root.option_add('*Font',(font,10))
        self.msg=queue.Queue()
        self.cancel=threading.Event()
        self.busy=False
        self.keys=set()
        self.mode=tk.IntVar(value=0)
        self.preview=tk.BooleanVar(value=True)
        self.strict=tk.BooleanVar(value=True)
        self.rotate=tk.BooleanVar()
        self.follow=tk.BooleanVar()
        self.duration=tk.StringVar(value='90')
        self.amount=tk.StringVar(value='1')
        self.hint=tk.StringVar()
        self.status=tk.StringVar(value='等待游戏')
        self.rec=tk.StringVar()
        def label(parent,s,**kw):
            return tk.Label(parent,text=s,bg=parent['bg'],fg=kw.pop('fg',ink),**kw)
        top=tk.Frame(root,bg=dark,padx=25,pady=16)
        top.pack(fill='x')
        label(top,'银城助手',fg=gold,font=(font,17,'bold')).pack(side='left')
        label(top,'   /   TapTap  ·  PC',fg='#b2c1d1').pack(side='left',pady=(8,0))
        label(top,'',textvariable=self.status,fg='#b9dfd6').pack(side='right')
        b=tk.Frame(root,bg=paper,padx=25,pady=15)
        b.pack(fill='both')
        row=tk.Frame(b,bg=paper)
        row.pack(fill='x')
        for i,m in enumerate(modes):
            tk.Radiobutton(row,text=m,value=i,variable=self.mode,indicatoron=False,
                 width=11,pady=8,selectcolor=gold,fg=ink,bg='white',activebackground='#efe1c1',
                 relief='flat',overrelief='groove',command=self.update).pack(side='left',padx=(0,6))
        label(b,'',textvariable=self.hint,fg=gray,anchor='w').pack(fill='x',pady=(11,5))
        box=tk.Frame(b,bg='white',height=102,width=640)
        box.pack(fill='x')
        box.pack_propagate(False)
        self.pages=[tk.Frame(box,bg='white',padx=12,pady=8) for _ in modes]
        day,fight,grow,custom=self.pages
        label(day,'城中漫游    /    F2  待办事项',font=(font,11,'bold')).pack(anchor='w')
        label(day,'检查任务列表和点亮的档位礼包。不会点前往、消耗精力或购买。',fg=gray).pack(anchor='w',pady=5)
        row=tk.Frame(fight,bg='white');row.pack(fill='x')
        label(row,'时长上限（秒）').pack(side='left')
        ttk.Combobox(row,values=(30,60,90,120,180,300),textvariable=self.duration,state='readonly',width=6).pack(side='left')
        tk.Checkbutton(row,text='轮换角色',variable=self.rotate,bg='white',fg=ink).pack(side='left',padx=15)
        row=tk.Frame(fight,bg='white');row.pack(fill='x',pady=(5,0))
        for s,v in [('要求出现敌方血条',self.strict),('战后返回探索时领取日常',self.follow)]:
            tk.Checkbutton(row,text=s,variable=v,bg='white',fg=ink).pack(side='left',padx=(0,10))
        row=tk.Frame(grow,bg='white');row.pack(fill='x')
        label(row,'预选数量    ').pack(side='left')
        ttk.Combobox(row,values=(1,2,3,5,10),textvariable=self.amount,state='readonly',width=6).pack(side='left')
        label(grow,'不会点击升级、突破或一键添加。每次操作后请核对材料和盎司。',fg=gray).pack(anchor='w',pady=5)
        label(custom,'',textvariable=self.rec).pack(side='left')
        ttk.Button(custom,text='撤回最后一步',command=self.undo).pack(side='right')
        row=tk.Frame(b,bg=paper);row.pack(fill='x',pady=(11,8))
        tk.Checkbutton(row,text='只预览，不发送按键或点击',variable=self.preview,bg=paper,fg=teal,selectcolor='white',command=self.update).pack(side='left')
        ttk.Button(row,text='使用说明',command=lambda:os.startfile(str(ROOT/'使用说明.txt'))).pack(side='right')
        ttk.Button(row,text='启动游戏',command=self.launch_game).pack(side='right',padx=3)
        self.delay=ttk.Button(row,text='5 秒后开始',command=self.countdown)
        self.delay.pack(side='right',padx=6)
        self.timer=0
        self.auto_wait=0
        self.auto_button=tk.Button(b,text='一键预览',command=self.auto,bg=teal,fg='white',font=(font,10,'bold'),
                                   activeforeground='white',activebackground='#0b514b',relief='flat',pady=6)
        self.auto_button.pack(fill='x',pady=(1,7))
        row=tk.Frame(b,bg=dark,padx=12,pady=11);row.pack(fill='x')
        for s in ('F7   截图校准','F8   在游戏中开始','F9   立即停止'):
            label(row,s,fg=gold if 'F8' in s else 'white').pack(side='left',expand=True)
        self.out=tk.Text(b,height=6,width=61,bg='white',wrap='word',font=(font,9),fg=ink,padx=10,pady=9,relief='flat',state='disabled')
        self.out.pack(fill='x',pady=(10,4))
        label(b,'窗口失焦自动停止  ·  仅限前台  ·  使用自动操作可能影响账号，请先了解游戏规则',fg=gray,font=(font,9)).pack(anchor='w')
        self.update()
        self.log('选择任务后切回游戏按 F8。首次启动为预览，关闭预览才会执行。')
        self.log('助手权限  '+('管理员' if ct.windll.shell32.IsUserAnAdmin() else '普通用户'))
        if '--check' not in sys.argv:
            self.poll()
            root.after(500,self.preflight)
        root.protocol('WM_DELETE_WINDOW',self.close)


    def preflight(self):
        hwnd=open_game_window()
        if not hwnd:
            self.log('等待游戏窗口。可通过「启动游戏」从 TapTap 打开。')
            return
        reason=permission_issue(hwnd)
        self.log(reason or '检测到白银之城，进程权限检查通过。')
    def launch_game(self):
        if self.busy or self.timer or self.auto_wait: return
        if open_game_window(): self.preflight(); return
        if not GAME_EXE.is_file():
            self.log('找不到本机白银之城客户端，请检查 TapTap 安装目录')
            return
        try:
            os.startfile(START)
            self.log('已请求 TapTap 打开白银之城，未发送游戏内指令。')
        except OSError as ex:
            self.log('TapTap 启动失败  '+str(ex))
    def auto(self):
        if self.busy or self.auto_wait:
            self.auto_wait=0
            self.cancel.set()
            self.log('已请求停止')
            self.update()
            return
        if self.timer: return
        hwnd=open_game_window()
        if hwnd and not self.preview.get():
            reason=permission_issue(hwnd)
            if reason: self.log(reason); return
        if not hwnd:
            if not GAME_EXE.is_file(): self.log('未找到本机客户端'); return
            try: os.startfile(START)
            except OSError as ex: self.log(str(ex)); return
        self.auto_wait=monotonic()+180
        self.auto_preview=self.preview.get()
        self.log('等待游戏进入前台，最长 180 秒。F9 取消。')
        self.root.iconify()
        self.update()
    def update(self):
        self.auto_button.configure(text=('停止当前任务' if self.busy else '取消等待' if self.auto_wait else
            '一键预览    ·    识别当前游戏画面' if self.preview.get() else
            '运行一轮    ·    启动游戏 / 当前战斗 / 可领日常'))
        for p in self.pages: p.pack_forget()
        self.pages[self.mode.get()].pack(fill='both',expand=True)
        self.hint.set(tips[self.mode.get()])
        self.rec.set(f'已记录 {len(steps())} 步   ·   只记录可重复的免费日常按钮')
    def undo(self):
        files=steps()
        if files and not self.busy:
            files[-1].unlink()
            self.update()
    def log(self,s):
        try:
            if '--check' in sys.argv: return
            path=ROOT/'运行记录.txt'
            if path.exists() and path.stat().st_size>512000: path.replace(ROOT/'上次记录.txt')
            with path.open('a',encoding='utf8') as stream:
                stream.write(time.strftime('%Y-%m-%d %H:%M:%S')+'  '+str(s)+'\n')
        except OSError: pass
        self.out.configure(state='normal')
        self.out.insert('end',time.strftime('%H:%M:%S')+'   '+str(s)+'\n')
        self.out.see('end')
        self.out.configure(state='disabled')
    def close(self):
        self.cancel.set()
        self.root.destroy()
    def countdown(self):
        if self.busy or self.auto_wait: return
        if self.timer:
            self.timer=0
            self.delay.configure(text='5 秒后开始')
        else:
            self.timer=monotonic()+5
            self.log('请在 5 秒内切到游戏，F9 取消')
    def poll(self):
        try:
            while True:
                t,v=self.msg.get_nowait()
                if t=='log': self.log(v)
                if t=='image': self.calibrate(*v)
                if t=='end':
                    self.busy=False
                    self.update()
                    if v: self.log(v)
        except queue.Empty: pass
        hwnd=gui.GetForegroundWindow()
        active=matches(hwnd)
        if self.busy and not active: self.cancel.set()
        now={k for k in [118,119,120] if down(k)}
        if 120 in now:
            self.cancel.set()
            if self.auto_wait:
                self.auto_wait=0
                self.log('已取消等待')
                self.update()
            self.timer=0
            self.delay.configure(text='5 秒后开始')
        elif self.auto_wait:
            if monotonic()>=self.auto_wait:
                self.auto_wait=0
                self.log('等待游戏超时，未发送任何输入')
                self.update()
            elif active:
                self.auto_wait=0
                self.update()
                self.start(False,True)
        elif self.timer:
            left=self.timer-monotonic()
            self.delay.configure(text=f'取消倒计时 {max(0,int(left)+1)}')
            if left<=0:
                self.timer=0
                self.delay.configure(text='5 秒后开始')
                if active: self.start(False)
                else: self.log('没有检测到前台游戏，已取消')
        elif active and not self.busy:
            for k in (118,119):
                if k in now-self.keys:
                    self.start(k==118)
                    break
        self.keys=now
        if self.auto_wait: status='等待游戏进入前台'
        elif self.busy: status='执行中     F9 停止'
        elif active: status='游戏在前台'
        else: status='等待切回游戏'
        if not self.busy and self.preview.get(): status='预览   ·   '+status
        self.status.set(status)
        self.root.after(50,self.poll)
    def start(self,cap,auto=False):
        self.busy=True
        self.update()
        self.cancel.clear()
        opts=(cap,4 if auto else self.mode.get(),self.auto_preview if auto else self.preview.get(),int(self.duration.get()),self.strict.get(),self.rotate.get(),self.follow.get(),int(self.amount.get()))
        threading.Thread(target=self.run,args=opts,daemon=False).start()
    def run(self,cap,m,preview,dur,strict,rotate,follow,amount):
        def log(s): self.msg.put(('log',s))
        end=None
        try:
            c=Client(self.cancel,preview or cap,log,dur+(270 if m==4 else 60))
            if m==4:
                log('自动识别  ·  '+('仅预览' if preview else '运行一轮'))
                end=once(c,dur,rotate,amount)
            elif m==0 and (cap or preview):
                a=c.grab()
                hint,point=daily_preview(a)
                c.check()
                log(hint)
                self.msg.put(('image',(a,0,hint,point)))
            elif m==2 and (cap or preview):
                a=c.grab()
                if cap:
                    p=scan(c,a)
                    try:
                        check_role(a,p)
                        book_page(p)
                    except Stop as ex:
                        log(str(ex))
                        self.msg.put(('image',(a,m,str(ex),None)))
                    else:
                        self.msg.put(('image',(a,m)))
                else:
                    hint,point=book_preview(a,amount)
                    c.check()
                    log(hint)
                    self.msg.put(('image',(a,m,hint,point)))
            elif cap:
                a=c.grab()
                self.msg.put(('image',(a,m)))
            else:
                log(('预览  ' if preview else '开始  ')+modes[m])
                end=[lambda:daily(c),lambda:battle(c,dur,strict,rotate,follow),
                     lambda:train(c,amount),lambda:route(c)][m]()
        except Stop as ex: end=str(ex)
        except Exception as ex:
            end='运行中断  '+str(ex)
            (ROOT/'error.log').write_text(traceback.format_exc(),encoding='utf8')
        finally:
            self.msg.put(('end',end))
            if not cap and m!=4: winsound.MessageBeep()
    def calibrate(self,a,m,hint=None,point=None):
        w=tk.Toplevel(self.root)
        w.title('画面校准   /   '+modes[m])
        w.configure(bg=dark)
        hints=['查看当前画面。记录图标请切换到「自选流程」。',
               '点一下右下角固定的战斗专属按键图标，例如 E。避开会变化的技能倒计时。',
               '只点最低品质普通经验书的图标中央，勿点增加、升级或确认按钮。',
               '在截图上点选一个免费日常按钮。切回游戏手动操作后，再按 F7 记录下一步。']
        tk.Label(w,text=hint or hints[m],bg=dark,fg=gold,pady=10).pack()
        w.bind('<Escape>',lambda e:w.destroy())
        if point is not None:
            x,y=map(int,point)
            a=a.copy()
            for color,width in [((12,22,25),10),((108,245,144),5)]:
                cv2.rectangle(a,(x-85,y-34),(x+85,y+34),color,width)
                cv2.drawMarker(a,(x,y),color,cv2.MARKER_CROSS,22,width//2)
        photo=ImageTk.PhotoImage(Image.fromarray(cv2.cvtColor(a,cv2.COLOR_BGR2RGB)).resize((960,540),Image.Resampling.LANCZOS))
        view=tk.Label(w,image=photo,bd=0,cursor='crosshair' if m and not hint else 'arrow')
        view.image=photo
        view.pack()
        def choose(e):
            if hint:
                w.destroy()
                return
            x,y=e.x*2,e.y*2
            try:
                if m==1: learn_hud(a,x,y); self.log('已保存战斗标识')
                if m==2:
                    if not messagebox.askyesno('确认材料','所选图标是最低品质的普通角色经验材料吗？这里只记录图案，不会消耗。',parent=w): return
                    learn_book(a,x,y)
                    self.log('已保存普通经验材料图标')
                if m==3:
                    n=learn_step(a,x,y)
                    self.log(f'记录日常步骤 {n}')
                    self.update()
                w.destroy()
            except Stop as ex: messagebox.showwarning('无法记录',str(ex),parent=w)
        view.bind('<Button-1>',choose)
        w.attributes('-topmost',True)
        w.after(600,lambda:w.attributes('-topmost',False) if w.winfo_exists() else None)

if __name__=='__main__':
    mutex=ct.windll.kernel32.CreateMutexW(None,False,'Local\\SilverPalaceDailyCompanionV1')
    if ct.windll.kernel32.GetLastError()==183 and '--check' not in sys.argv:
        U.MessageBoxW(0,'助手已在运行，请从任务栏打开。','银城助手',64)
    else:
        app=tk.Tk()
        if '--check' in sys.argv: app.withdraw()
        ui=App(app)
        if '--check' in sys.argv:
            for i in range(4): ui.mode.set(i); ui.update(); app.update_idletasks()
            print('GUI OK',app.winfo_reqwidth(),app.winfo_reqheight())
            app.after(100,ui.close)
        app.mainloop()
