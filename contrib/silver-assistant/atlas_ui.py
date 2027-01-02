"""Personal offline companion. GUI never requests elevation for browsing."""
import os,sys,json,time,threading,queue,traceback
from pathlib import Path
from atlas_job import launch,STATE,CANCEL,Instance
from atlas_store import ROOT,WORLD,DATA,Atlas,progress,mark,import_done,export_done,write_json,SIMPLE,PUZZLES,CHESTS
from party_plan import MODES,BOOK,roster,explain,validate,manual
import tkinter as tk
from tkinter import ttk,messagebox,filedialog
from PIL import Image,ImageTk
from client import Stop,cv2
import win32event
INK='#1A2D3E'
MUTED='#546878'
TEAL='#006C69'
GOLD='#FFC456'
SKY='#6EE1FF'
BG='#F2F5F6'
def readfix():
    try:return json.loads((WORLD/'上次定位.json').read_text('utf8'))
    except (OSError,ValueError):return {}
def label(parent,text='',**kw):
    w=ttk.Label(parent,text=text,**kw)
    w.pack(side='left',padx=4)
    return w
def row(parent,**kw):
    f=ttk.Frame(parent)
    f.pack(fill='x',pady=4,**kw)
    return f
def button(parent,name,cmd,style='TButton',side='left'):
    w=ttk.Button(parent,text=name,command=cmd,style=style,cursor='hand2',width=0)
    w.pack(side=side,padx=3)
    return w
def choice(parent,values,width,onchange):
    w=ttk.Combobox(parent,state='readonly',values=values,width=width)
    w.current(0)
    w.pack(side='left',padx=4)
    w.bind('<<ComboboxSelected>>',lambda _:onchange())
    return w
def textpane(parent):
    f=ttk.Frame(parent)
    f.pack(fill='both',expand=True,pady=6)
    bar=ttk.Scrollbar(f)
    bar.pack(side='right',fill='y')
    body=tk.Text(f,wrap='word',font=('Microsoft YaHei UI',10),relief='flat',width=45,height=12,fg=INK,
                 padx=18,pady=12,spacing3=5,state='disabled',yscrollcommand=bar.set)
    body.tag_configure('title',font=('Microsoft YaHei UI',11,'bold'),foreground=TEAL,spacing1=6)
    bar.configure(command=body.yview)
    body.pack(side='left',fill='both',expand=True)
    return body
def display(w,lines):
    w.config(state='normal')
    w.delete('1.0','end')
    for line in lines.splitlines():
        w.insert('end',line+'\n','title' if line.startswith(('第','•','培养参考','普通经验材料')) else ())
    w.config(state='disabled')
class App:
    def __init__(self,r):
        self.r=r
        r.title('白银之城助手 2.3   /   任务中心')
        r.geometry(f'{min(r.winfo_screenwidth()-42,1260)}x{min(r.winfo_screenheight()-100,867)}')
        r.minsize(1100,700)
        r.configure(bg=BG)
        r.option_add('*Font',('Microsoft YaHei UI',10))
        s=ttk.Style()
        s.theme_use('clam')
        s.configure('.',font=('Microsoft YaHei UI',10),foreground=INK,background=BG)
        s.configure('TButton',padding=(9,6),borderwidth=0,background='#E0E8EC')
        s.map('TButton',background=[('active','#CFDEE3')])
        s.configure('Go.TButton',foreground='white',background=TEAL)
        s.map('Go.TButton',background=[('active','#095754'),('disabled','#87999A')])
        s.configure('Stop.TButton',foreground='#AE3631',background='#FAE1DF')
        s.configure('TNotebook',borderwidth=0)
        s.configure('TNotebook.Tab',padding=(26,7),font=('Microsoft YaHei UI',10,'bold'))
        s.map('TNotebook.Tab',background=[('selected','white')],foreground=[('selected',TEAL)])
        s.configure('Treeview',rowheight=28,font=('Microsoft YaHei UI',9),background='white',fieldbackground='white')
        s.map('Treeview',background=[('selected',TEAL)],foreground=[('selected','white')])
        s.configure('Treeview.Heading',background='#E0E8EC',font=('Microsoft YaHei UI',9))
        self.at=Atlas()
        self.fix=readfix()
        self.cx,self.cy=self.fix.get('x',3072),self.fix.get('y',2048)
        self.z=1.0
        self.art=None
        self.selected=None
        self.path=[]
        self.busy=False
        self.job=None
        self.canvas_pending=None
        self.drag=None
        self.hits=[]
        self.levels=roster()
        self.status=tk.StringVar(value='离线浏览   ·   后台任务要求游戏展开且被遮挡。执行中请保持鼠标和焦点不动，按 F9 停止。')
        self.stats=tk.StringVar()
        head=tk.Frame(r,bg=INK,padx=20,pady=11)
        head.pack(fill='x')
        tk.Label(head,text='白银之城    /    任务中心',font=('Microsoft YaHei UI',14,'bold'),bg=INK,fg='white').pack(side='left')
        tk.Label(head,textvariable=self.stats,bg=INK,fg='#9EE1D6').pack(side='right')
        foot=ttk.Frame(r,padding=(10,7))
        foot.pack(side='bottom',fill='x')
        button(foot,'停止任务   F9',self.stop,'Stop.TButton','right')
        label(foot,textvariable=self.status,foreground=TEAL,wraplength=920)
        tabs=ttk.Notebook(r)
        tabs.pack(expand=True,fill='both',padx=14,pady=(11,0))
        self.tabs=tabs
        from silver_panel import panel
        home=ttk.Frame(tabs,padding=(10,7))
        tabs.add(home,text='任务中心')
        panel(self,home)
        for name,fn in [('探索地图',self.map_tab),('阵容搭配',self.party_tab),('角色养成',self.train_tab)]:
            page=ttk.Frame(tabs,padding=(6,7))
            tabs.add(page,text=name)
            fn(page)
        self.reload()
        self.recommend()
        r.protocol('WM_DELETE_WINDOW',self.close)
    def map_tab(self,page):
        line=row(page)
        self.keys=list(self.at.layers)
        self.layer=choice(line,[v[0] for v in self.at.layers.values()],20,self.new_layer)
        self.zone=choice(line,['全部']+sorted({m.zone for m in self.at.db.values()}),9,self.reload)
        self.kind=choice(line,['全部','宝箱','普通箱','解谜','密码','图钉','其他']+sorted({self.at.types[k] for k in PUZZLES|CHESTS}),15,self.reload)
        self.kind.current(0)
        self.query=ttk.Entry(line,width=11)
        self.query.pack(side='left',padx=3)
        self.query.bind('<Return>',lambda e:self.reload())
        button(line,'搜索',self.reload)
        self.hide=tk.BooleanVar(value=True)
        self.order=tk.BooleanVar()
        for text,var in [('隐藏已完成',self.hide),('按路线',self.order)]:
            ttk.Checkbutton(line,text=text,variable=var,command=self.reload).pack(side='left',padx=5)
        button(line,'重置',self.reset)
        button(line,'导入底图',self.import_map)
        button(line,'存路线',lambda:self.path_file(False))
        button(line,'读路线',lambda:self.path_file(True))
        bottom=row(page,side='bottom')
        button(bottom,'后台定位',lambda:self.run('locate'),'Go.TButton')
        button(bottom,'走到附近',lambda:self.run('walk'))
        button(bottom,'走近并尝试 F 开箱',lambda:self.run('chest'))
        button(bottom,'走近并试抓',lambda:self.run('liquid'))
        button(bottom,'实景',self.photo)
        button(bottom,'撤销途经点',self.undo)
        button(bottom,'标记已完成',lambda:self.setmark('已确认'))
        button(bottom,'清除此标记',lambda:self.setmark(''))
        button(bottom,'导出',lambda:self.transfer(False),side='right')
        button(bottom,'导入',lambda:self.transfer(True),side='right')
        self.detail=tk.StringVar()
        tk.Label(page,textvariable=self.detail,bg='white',fg=INK,anchor='w',justify='left',height=3,padx=12,pady=6,
                 wraplength=1030).pack(side='bottom',fill='x',pady=4)
        side=ttk.Frame(page,width=438)
        side.pack(side='right',fill='y',padx=(10,0))
        self.count=tk.StringVar()
        ttk.Label(side,textvariable=self.count,foreground=MUTED).pack(anchor='w',pady=(2,8))
        fields=('编号','名称','片区','距离','状态')
        self.tree=ttk.Treeview(side,columns=fields,show='headings',selectmode='browse',height=7)
        for f,w in zip(fields,(74,122,90,53,75)):
            self.tree.heading(f,text=f)
            self.tree.column(f,width=w,stretch=False,anchor='center')
        bar=ttk.Scrollbar(side,command=self.tree.yview)
        bar.pack(side='right',fill='y')
        self.tree.configure(yscrollcommand=bar.set)
        self.tree.pack(side='left',fill='both',expand=True)
        self.tree.bind('<<TreeviewSelect>>',self.pick)
        self.tree.bind('<Double-Button-1>',lambda e:self.center())
        meta=row(page)
        self.loc=tk.StringVar()
        label(meta,textvariable=self.loc,foreground=TEAL)
        button(meta,'点位指引',self.guide,side='right')
        button(meta,'机关寻路',lambda:self.run('puzzle'),side='right')
        button(meta,'全图',self.fit,side='right')
        button(meta,'导入点位',self.import_points,side='right')
        button(meta,'回到上次位置',self.home,side='right')
        ttk.Label(page,text='单击空白处选目标，右键加途经点。黄色为宝箱，蓝色为解谜。滚轮缩放，拖动平移。',foreground=MUTED).pack(side='bottom',pady=3)
        self.cv=tk.Canvas(page,bg='#243444',highlightthickness=0,width=440,height=250,cursor='crosshair')
        self.cv.pack(fill='both',expand=True)
        for event,fn in [('<Configure>',lambda e:self.redraw()),('<ButtonPress-1>',self.start_drag),('<B1-Motion>',self.move),
                         ('<ButtonRelease-1>',self.click),('<MouseWheel>',self.zoom),('<Button-3>',self.waypoint)]:
            self.cv.bind(event,fn)
    def layer_id(self):return self.keys[self.layer.current()]
    def reset(self):
        self.query.delete(0,'end')
        self.zone.current(0)
        self.kind.current(0)
        self.order.set(False)
        self.reload()
    def new_layer(self):
        self.selected=None
        self.path=[]
        self.fit()
        self.reset()
    def fit(self):
        _,w,h,_=self.at.layers[self.layer_id()]
        self.cx,self.cy=w/2,h/2
        self.z=min(self.cv.winfo_width()/w,self.cv.winfo_height()/h)
        self.redraw()
    def home(self):
        self.layer.current(0)
        self.cx,self.cy=self.fix.get('x',3072),self.fix.get('y',2048)
        self.z=1.1
        self.reload()
    def reload(self):
        self.done=progress()
        layer=self.layer_id()
        self.fix=readfix()
        x,y=self.fix.get('x',self.cx),self.fix.get('y',self.cy)
        if layer!='surface':x,y=self.cx,self.cy
        counted={i for i,s in self.done.items() if s=='已确认'}
        self.rows=self.at.around(x,y,self.kind.get(),self.zone.get(),layer,counted if self.hide.get() else (),
                                 self.query.get().strip(),self.order.get())
        self.count.set(f'{len(self.rows)} 个点    ·    '+('图钉与站序' if self.order.get() else '按上次定位距离排序，单位为图像素' if self.fix and layer=='surface' else '按查询时的图心距离排序'))
        totals=[]
        for k in ('宝箱','解谜'):
            ids={p.id for p in self.at.db.values() if p.kind==k}
            totals.append(f'{k}  {len(ids&counted)} / {len(ids)}')
        self.stats.set('     •     '.join(totals)+'     •     本机存档')
        self.loc.set(time.strftime('%m-%d %H:%M',time.localtime(self.fix['at']))+f'   地面 {x:.0f}, {y:.0f}' if self.fix and layer=='surface' else '查图模式')
        self.tree.delete(*self.tree.get_children())
        for m in self.rows:
            self.tree.insert('','end',iid=m.id,values=(m.id,m.name,m.zone,round(m.dist(x,y)),self.done.get(m.id,'未核实' if m.uncertain else '—')))
        if self.selected and self.tree.exists(self.selected.id):
            self.tree.selection_set(self.selected.id)
            self.tree.see(self.selected.id)
        else:
            self.path=[]
            self.selected=self.rows[0] if self.rows else None
            if self.selected:self.tree.selection_set(self.selected.id)
        self.describe()
        self.redraw()
    def pick(self,e=None):
        values=self.tree.selection()
        if not values:return
        m=self.at.db[values[0]]
        if m!=self.selected:
            self.path=[]
            self.selected=m
            self.center()
        self.describe()
        self.redraw()
    def describe(self):
        m=self.selected
        if not m:
            self.detail.set('没有符合条件的点位，试试重置筛选或更换楼层。')
            return
        near=[p for p in self.at.around(m.x,m.y,'解谜',layer=m.floor) if p.id!=m.id and p.dist(m.x,m.y)<54]
        meta=f'{m.id}   {m.zone} · {m.name}     ({m.x:.0f}, {m.y:.0f})   '+(f'路线 {m.pin} 第 {m.seq} 站   ' if m.pin else '')+(f'高度 {m.z}   ' if m.z is not None else '')
        meta+=f'途经 {len(self.path)} 点   '+(self.done.get(m.id,'未记录') if m.walkable else '仅供查图')
        if m.code:meta+='    密码 '+m.code
        hint=m.note.replace('\n',' ') or {'explore_doorlock':'用液银把电激核心放到底座上，接通电路后检查门是否打开。',
            'explore_grid':'检查各个底座，把电激核心分别放到对应位置。'}.get(m.item,'')
        if not hint and near:hint='附近机关    '+'  /  '.join(p.id+' '+p.name for p in near[:3])+'    ·    请核对是否相关'
        if not hint:hint='地面距离无法区分屋顶和街道。选点后可右键添加转弯处，最终目的地会自动接在末尾。'
        from atlas_guide import is_puzzle,terrain,details
        if is_puzzle(m):
            guide=details(self.at,m,self.done)
            hint=(m.note.replace('\n',' ') or guide['guide'])+'   ·   '+guide['method']+'，不自动完成'
        if m.item in SIMPLE and m.walkable:
            h=terrain(self.at,m)
            if h['adjacent_gates']:hint='邻近电门或电网 '+ '、'.join(h['adjacent_gates'])+'，关联未确认。'+hint
            if h['other_heights']:hint='附近有高差。'+hint
        self.detail.set(meta+'\n'+hint[:130])
    def guide(self):
        if not self.selected:raise Stop('请先选一个点位')
        from atlas_guide import explain
        messagebox.showinfo('点位指引',explain(self.at,self.selected,progress()),parent=self.r)
    def center(self):
        if self.selected:
            self.cx,self.cy=self.selected.x,self.selected.y
            self.z=max(self.z,1.)
            self.redraw()

    def geometry(self):
        w,h=self.cv.winfo_width(),self.cv.winfo_height()
        return w,h,self.cx-w/2/self.z,self.cy-h/2/self.z
    def world(self,e):
        _,_,x,y=self.geometry()
        return x+e.x/self.z,y+e.y/self.z
    def redraw(self):
        if self.canvas_pending is None:self.canvas_pending=self.r.after(28,self.paint)
    def paint(self):
        self.canvas_pending=None
        w,h,x,y=self.geometry()
        if w<10 or h<10:return
        layer=self.layer_id()
        if not self.at.available:
            self.cv.delete('all')
            self.cv.create_text(w//2,h//2,text='点击「导入底图」选择本机地图与探索 ZIP',fill='white')
            return
        if not self.art or self.art[0]!=layer:
            with Image.open(self.at.layers[layer][3]) as im:self.art=layer,im.convert('RGB')
        z=self.z
        pic=self.art[1].transform((w,h),Image.Transform.EXTENT,(x,y,x+w/z,y+h/z),Image.Resampling.BILINEAR,fillcolor='#243444')
        self.image=ImageTk.PhotoImage(pic)
        cv=self.cv
        cv.delete('all')
        cv.create_image(0,0,anchor='nw',image=self.image)
        xy=lambda a,b:((a-x)*z,(b-y)*z)
        self.hits=[]
        for m in self.rows:
            u,v=xy(m.x,m.y)
            if not (-10<u<w+10 and -10<v<h+10):continue
            self.hits.append((u,v,m.id))
            col={'宝箱':GOLD,'解谜':SKY,'图钉':'#FF9DD1'}.get(m.kind,'#C7CCD6')
            if self.done.get(m.id)=='已确认':col='#73927B'
            r=5 if z>.35 else 3
            cv.create_oval(u-r,v-r,u+r,v+r,fill=col,outline=INK,width=1)
        if self.selected:
            m=self.selected
            u,v=xy(m.x,m.y)
            if self.path:
                pts=[xy(*p) for p in self.path]+[(u,v)]
                if self.fix:pts.insert(0,xy(self.fix['x'],self.fix['y']))
                cv.create_line(*pts,fill='white',width=2,dash=(6,3))
                for i,p in enumerate(self.path):
                    a,b=xy(*p)
                    cv.create_oval(a-9,b-9,a+9,b+9,fill=TEAL,outline='white')
                    cv.create_text(a,b,text=str(i+1),fill='white',font=('Arial',9,'bold'))
            cv.create_oval(u-10,v-10,u+10,v+10,outline='white',width=2)
            t=cv.create_text(u,v-25,text='  '+m.id+'  ',fill='white',font=('Arial',10,'bold'))
            rect=cv.create_rectangle(cv.bbox(t),fill=INK,outline=INK)
            cv.tag_raise(t,rect)
        if layer=='surface' and self.fix:
            u,v=xy(self.fix['x'],self.fix['y'])
            cv.create_polygon(u,v-10,u+9,v,u,v+10,u-9,v,fill='#00A88F',outline='white',width=2)
        cv.create_rectangle(0,h-25,236,h,fill=INK,outline='')
        cv.create_text(10,h-13,anchor='w',text='本机底图  ·  单击空白处选点     '+str(round(self.z*100))+'%',fill='white',font=('Arial',9))
    def zoom(self,e):
        x,y=self.world(e)
        self.z=max(.055,min(8,self.z*(1.28 if e.delta>0 else 1/1.28)))
        a,b=self.world(e)
        self.cx+=x-a
        self.cy+=y-b
        self.redraw()
    def start_drag(self,e):self.drag=e.x,e.y,self.cx,self.cy
    def move(self,e):
        if not self.drag:return
        u,v,x,y=self.drag
        _,w,h,_=self.at.layers[self.layer_id()]
        self.cx=min(w,max(0,x+(u-e.x)/self.z))
        self.cy=min(h,max(0,y+(v-e.y)/self.z))
        self.redraw()
    def click(self,e):
        if not self.drag:return
        u,v,_,_=self.drag
        self.drag=None
        if abs(u-e.x)+abs(v-e.y)>5:return
        d,i=min((((u-e.x)**2+(v-e.y)**2,k) for u,v,k in getattr(self,'hits',[])),default=(200,None))
        if d<144 and self.tree.exists(i):
            self.tree.selection_set(i)
            self.tree.see(i)
        elif self.at.available and not self.busy:
            x,y=map(round,self.world(e))
            if 0<=x<6144 and 0<=y<4096:
                self.selected=self.at.pin(x,y)
                self.path=[]
                self.hide.set(False)
                self.reset()
                self.status.set(f'已选地面 {x}, {y}。点击「走到附近」才会开始移动')
    def import_points(self):
        if self.busy or Instance('survey').exists():raise Stop('请等待后台任务停止后再导入')
        if not self.at.available:raise Stop('请先导入底图')
        path=filedialog.askopenfilename(title='选择已核对的 markers_merged.csv',filetypes=[('点位表','*.csv')])
        if not path:return
        from point_import import import_points
        rows=import_points(path)
        messagebox.showinfo('导入成功',f'已导入 {len(rows)} 个地面点。请重新打开助手加载点位。')
        self.close()
    def import_map(self):
        if self.busy or Instance('survey').exists():raise Stop('请等待后台任务停止后再导入')
        path=filedialog.askopenfilename(title='导入本机底图',filetypes=[('地图与探索','*.zip')])
        if not path:return
        from map_fetch import import_map
        self.status.set('正在校验并导入本机底图…')
        self.r.update_idletasks()
        meta=import_map(path)
        messagebox.showinfo('导入成功',f"已导入 {len(meta['tiles'])} 张图块和 {len(meta['points'])} 个只读点。请重新打开助手加载底图。")
        self.close()
    def waypoint(self,e):
        if self.busy or not self.selected or not self.selected.walkable:return
        a,b=map(round,self.world(e))
        if 0<=a<6144 and 0<=b<4096 and len(self.path)<12:
            self.path.append([a,b])
            self.describe()
            self.redraw()
    def undo(self):
        if not self.busy and self.path:self.path.pop()
        self.describe()
        self.redraw()
    def path_file(self,load):
        if self.busy:return
        from atlas_actions import path_for
        m=self.selected
        if not m or not m.walkable:raise Stop('请选择可走位的地面目标')
        f=WORLD/'途经点'/(m.id+'.json')
        if load:
            if not f.exists():raise Stop('此目标还没有保存途经点')
            pts=json.loads(f.read_text('utf8'))
            path_for(m,pts)
            self.path=pts
            self.describe()
            self.redraw()
            self.status.set(f'已读取 {m.id} 的 {len(pts)} 个途经点，请核对起点后再执行。')
        else:
            if not self.path:raise Stop('请先右键添加途经点')
            path_for(m,self.path)
            write_json(f,self.path)
            self.status.set(f'已保存 {m.id} 的 {len(self.path)} 个途经点')
    def setmark(self,value):
        if not self.busy and self.selected:
            mark(self.selected.id,value)
            self.reload()
    def transfer(self,load):
        if self.busy:return
        if load:
            path=filedialog.askopenfilename(title='导入同版本地图进度',filetypes=[('JSON','*.json')])
            if path:self.status.set('合并了 %d 个完成记录'%import_done(path,self.at.db))
            self.reload()
        else:
            path=filedialog.asksaveasfilename(title='导出已完成点位',defaultextension='.json',initialfile='本机地图-已完成.json')
            if path:
                if Path(path).resolve().parent==DATA.resolve():raise Stop('请选择探索存档文件夹以外的导出位置')
                export_done(path,self.at.db)
                self.status.set('已导出本机地图进度')
    def party_tab(self,page):
        line=row(page)
        label(line,'用途')
        self.mode=choice(line,MODES,17,self.recommend)
        label(line,'必带角色')
        self.core=choice(line,['不限']+list(self.levels),16,self.recommend)
        button(line,'应用等级并保存',self.save_levels,'Go.TButton')
        label(line,'0 表示未拥有   ·   建议仅供参考，不修改游戏编队',foreground=MUTED)
        manual_row=row(page)
        label(manual_row,'自选队')
        self.slots=[]
        for i in range(4):
            w=choice(manual_row,['未选择']+list(self.levels),13,lambda:None)
            if i<len(self.levels):w.current(i+1)
            self.slots.append(w)
        button(manual_row,'分析自选队',self.analyse)
        button(manual_row,'恢复推荐',self.recommend)
        left=ttk.Frame(page,padding=(5,10,16,5))
        left.pack(side='left',fill='y')
        self.boxes={}
        for i,(name,(role,element,_)) in enumerate(BOOK.items()):
            col=(i//10)*3
            ttk.Label(left,text=name,font=('Microsoft YaHei UI',10,'bold')).grid(row=i%10,column=col,pady=7,sticky='w')
            ttk.Label(left,text=role+' · '+element,foreground=MUTED).grid(row=i%10,column=col+1,padx=8)
            var=tk.StringVar(value=str(self.levels.get(name,0)))
            self.boxes[name]=var
            ttk.Entry(left,width=4,textvariable=var).grid(row=i%10,column=col+2,padx=(0,18))
        ttk.Label(left,text='请先填写当前角色等级，未拥有的角色保持 0。\n每次修改后点「应用等级并保存」。',foreground=MUTED
            ).grid(row=10,columnspan=6,sticky='w',pady=16)
        self.advice=textpane(page)
    def save_levels(self):
        try:levels=validate({n:int(v.get()) for n,v in self.boxes.items()})
        except ValueError:raise Stop('等级须为 0 至 99 的整数')
        write_json(DATA/'阵容.json',levels)
        self.levels=levels
        for w in self.slots:
            w.configure(values=['未选择']+list(levels))
            if w.get() not in levels:w.current(0)
        self.who.configure(values=list(levels) or ['未选择'])
        if self.who.get() not in levels:self.who.current(0)
        self.core.configure(values=['不限']+list(levels))
        if self.core.get() not in levels:self.core.current(0)
        self.recommend()
        self.status.set('已保存本地名单并重新计算阵容，未在游戏内换人')
    def analyse(self):
        text=manual(self.levels,tuple(w.get() for w in self.slots))
        display(self.advice,text)
        self.training_note(text,'自选队')
    def recommend(self):
        text=explain(self.levels,self.mode.get(),self.core.get())
        display(self.advice,text)
        self.training_note(text,self.mode.get())
    def training_note(self,text,mode):
        display(self.plan,'•  '+mode+'   /   首选方案\n'+text.split('\n\n')[0]+
                '\n\n•  预选前检查\n在游戏里选好角色，打开经验材料页，再将助手移到前面。'+
                '\n遇到升级上限或突破提示会停下，不会更换角色。'+
                '\n\n•  仅预选模式\n预选只点一次材料。请核对实际数量、经验和盎司，再由你点击游戏内升级。')
    def train_tab(self,page):
        line=row(page)
        button(line,'读取当前角色页',lambda:self.capture(False))
        button(line,'标定普通经验材料',lambda:self.capture(True))
        button(line,'后台预选 1 次',lambda:self.run('book'),'Go.TButton')
        label(line,'此页只预选。直接升级请用任务中心。',foreground=MUTED)
        side=ttk.Frame(page,width=354,padding=(8,6,12,0))
        side.pack(side='left',fill='y')
        self.plan=textpane(side)
        right=ttk.Frame(page,padding=(8,0))
        right.pack(side='left',fill='both',expand=True)
        self.readout=tk.StringVar(value='选择读取或标定，画面只保存在内存中。标定只保存选中的图标。')
        ttk.Label(right,textvariable=self.readout,foreground=TEAL,wraplength=520).pack(anchor='w',pady=12)
        self.preview=tk.Canvas(right,bg=INK,highlightthickness=0,height=280,width=440)
        self.preview.pack(fill='both',expand=True)
        self.preview.create_text(40,50,text='游戏画面预览',anchor='nw',fill='white',font=('Microsoft YaHei UI',14))
        self.preview.create_text(40,102,text='在游戏中选择角色并打开升级页\n返回助手后，点击上方的读取按钮',anchor='nw',fill='#BAD4DE')
        self.preview.bind('<Button-1>',self.sample)
        self.sample_data=None
    def capture(self,learn):
        if self.busy:return
        from bg_capture import Reader
        from tasks import check_role,book_page,book_preview,role_info
        from vision import words,Page
        self.sample_data=None
        self.readout.set('正在读取游戏画面…')
        self.preview.delete('all')
        def work():
            with Reader(threading.Event(),lambda s:None,20) as c:a=c.grab()
            p=Page(words(a))
            valid=False
            try:
                check_role(a,p)
                book_page(p)
                valid=True
                text='请点预览画面中的普通经验材料图标正中，核对后保存。' if learn else book_preview(a,1)[0].replace('按 F7 标记一次','标定')
            except Stop as e:text=str(e)
            return a,text,valid
        def show(data):
            a,text,valid=data
            self.readout.set(text)
            self.status.set('读取结束，未在游戏中点击')
            pic=Image.fromarray(cv2.cvtColor(a[:1015],cv2.COLOR_BGR2RGB))
            pic.thumbnail((self.preview.winfo_width(),self.preview.winfo_height()))
            self.screenshot=ImageTk.PhotoImage(pic)
            self.preview.delete('all')
            self.preview.create_image(0,0,image=self.screenshot,anchor='nw')
            self.sample_data=(a,pic.width,pic.height) if learn and valid else None
        self.async_do(work,show)
    def sample(self,e):
        if not self.sample_data or self.busy:return
        from tasks import learn_book
        a,w,h=self.sample_data
        if e.x>=w or e.y>=h:return
        x,y=round(e.x*1920/w),round(e.y*1015/h)
        if not messagebox.askyesno('核对图标','你点的是普通角色经验材料吗？保存后将作为唯一允许预选的图标。'):return
        self.sample_data=None
        self.async_do(lambda:learn_book(a,x,y),lambda _:self.readout.set('已保存普通经验图标，未点击游戏。可先读取核验，再预选 1 次。'))
    def async_do(self,fn,done):
        q=queue.Queue()
        self.busy=True
        def run():
            try:q.put((True,fn()))
            except Exception as e:q.put((False,e))
        def poll():
            if q.empty():self.r.after(140,poll);return
            self.busy=False
            ok,v=q.get()
            if ok:done(v)
            else:
                if self.tabs.index('current')==3:self.readout.set(str(v))
                self.status.set(str(v))
        threading.Thread(target=run,daemon=True).start()
        poll()

    def image_dialog(self,title,pic):
        pic.thumbnail((min(self.r.winfo_screenwidth()-160,1000),min(self.r.winfo_screenheight()-210,590)))
        dialog=tk.Toplevel(self.r)
        dialog.title(title)
        dialog.transient(self.r)
        dialog.img=ImageTk.PhotoImage(pic)
        ttk.Label(dialog,image=dialog.img).pack(padx=10,pady=10)
        line=row(dialog)
        label(line,'本机参考图。画面可能随进度变化。')
        button(line,'关闭',dialog.destroy,side='right')
        dialog.grab_set()
    def photo(self):
        if self.busy or not self.selected:return
        from atlas_media import reference
        m=self.selected
        self.status.set('读取本机实景图…')
        def show(pic):
            self.status.set('已读取 '+m.id+' 的实景参考')
            self.image_dialog(m.id+'   '+m.name,pic)
        self.async_do(lambda:reference(m),show)
    def run(self,op):
        if self.busy:return
        target=op in ('walk','chest','liquid')
        if target:
            if not self.selected or not self.selected.walkable:raise Stop('请选可接近的地面点位')
            from atlas_actions import can_hold
            if op=='liquid' and not can_hold(self.selected):raise Stop('仅用于地面普通箱、电门、电网、墙壁游戏和失控电胞')
            if op=='chest' and self.selected.item not in SIMPLE:raise Stop('选基础、精工或珍藏宝箱后再试')
            if progress().get(self.selected.id) in ('操作待定','待核验','已确认'):raise Stop('请先检查进度，不会重复执行')
        if op=='puzzle':
            from atlas_guide import is_puzzle
            m=self.selected
            if not m or not is_puzzle(m) or not m.walkable:raise Stop('请选择已核实的地面机关或游戏锁箱')
            if progress().get(m.id) in ('操作待定','待核验','已确认'):raise Stop('已处理或需要核实')
            if self.path:raise Stop('机关寻路自动选择路径。自定义途经点请用「走到附近」')
        if op=='book' and not (ROOT/'ordinary.npz').is_file():raise Stop('请先标定普通经验材料')
        self.status.set('准备后台任务…  请保持鼠标不动')
        self.r.update_idletasks()
        if op=='chests':
            if not any(p.item in SIMPLE and p.walkable for p in self.at.db.values()):raise Stop('当前地图没有可巡查的宝箱点位，未发送输入')
            n=self.chestcount.get()
            if not n.isdigit() or not 1<=int(n)<=293:raise Stop('开箱数量上限为 1 到 293')
            self.job=launch(op,'',[int(n),[]])
        elif op=='puzzle':self.job=launch(op,self.selected.id,[])
        elif op=='train':
            if not self.goal.get().isdigit() or not 1<=int(self.goal.get())<=99 or self.who.get() not in self.levels:
                raise Stop('请指定已拥有角色及目标等级')
            args=[int(self.goal.get())]
            if self.blue.get():
                if self.who.get()!='厄什栗' or args!=[41]:raise Stop('蓝色经验书仅适配厄什栗升到 41 级')
                args.append(True)
            self.job=launch(op,self.who.get(),args)
        else:self.job=launch(op,self.selected.id if target else '',self.path if target else [])
        self.op=op
        self.busy=True
        self.poll()
    def poll(self):
        ticket,handle=self.job
        done=win32event.WaitForSingleObject(handle,0)==win32event.WAIT_OBJECT_0
        try:info=json.loads(STATE.read_text('utf8'))
        except (OSError,ValueError):info={}
        if info.get('ticket')==ticket:
            self.status.set(info['stage']+'    '+info['result'])
        elif done:self.status.set('未收到后台任务的结果，请核对权限和窗口状态')
        if not done:
            self.r.after(260,self.poll)
            return
        handle.Close()
        self.job=None
        self.busy=False
        self.fix=readfix()
        if self.op=='locate' and info.get('ticket')==ticket and info['stage']=='结束':
            if not self.path:self.selected=None
            self.home()
        else:self.reload()
    def stop(self):
        if self.job:
            write_json(CANCEL,self.job[0])
            self.status.set('已请求停止，正在释放按键')
    def close(self):
        self.stop()
        if self.server:self.server.close()
        self.r.destroy()
    def error(self,kind,exc,tb):
        self.status.set(str(exc)[:125])
        if not isinstance(exc,(Stop,ValueError,OSError)):
            (DATA/'界面错误.log').write_text(''.join(traceback.format_exception(kind,exc,tb)),encoding='utf8')
def main():
    DATA.mkdir(exist_ok=True)
    lock=Instance('explorerV2')
    if not lock.claim(False):
        messagebox.showinfo('探索与搭配','窗口已经打开，请从任务栏切回。')
        return
    try:
        root=tk.Tk()
        app=App(root)
        root.report_callback_exception=app.error
        root.mainloop()
    finally:lock.close()
if __name__=='__main__':main()
