"""Controls for the self-contained edition."""
import sys,subprocess,os
from pathlib import Path
from tkinter import ttk
import tkinter as tk
from atlas_store import ROOT,DATA
from client import Stop

def panel(ui,page):
    from atlas_ui import button,row,label,choice,TEAL,INK,MUTED
    ui.server=None
    def card(title,body):
        f=ttk.LabelFrame(page,text='  '+title+'  ',padding=(14,5))
        f.pack(fill='x',pady=4)
        ttk.Label(f,text=body,foreground=MUTED,wraplength=1020).pack(anchor='w',pady=(2,5))
        return row(f)
    def launch(script):
        if ui.busy:raise Stop('先等当前任务结束')
        subprocess.Popen([str(Path(sys.executable).with_name('pythonw.exe')),'-X','utf8','-B','-E','-s',str(ROOT/script)],cwd=ROOT,creationflags=subprocess.CREATE_NO_WINDOW)
    def switch():
        if ui.server:
            ui.server.close()
            ui.server=None
            apiLabel.set('已停止，凭据已失效')
            apiButton.configure(text='启动本机接口')
            controlBox.configure(state='normal')
        else:
            from silver_http import Service
            ui.server=Service(allow.get())
            apiLabel.set(('允许控制   ' if allow.get() else '只读   ')+ui.server.url+'    凭据见「探索存档 / 本地接口.json」')
            controlBox.configure(state='disabled')
            apiButton.configure(text='关闭本机接口')
    def stop_all():
        if ui.server:ui.server.http.assistant.stop()
        ui.stop()
    ttk.Label(page,text='白银之城  ·  TapTap PC    /    2.3',foreground=TEAL,font=('Microsoft YaHei UI',14,'bold')).pack(anchor='w',padx=5,pady=5)
    a=card('后台日常和战斗','游戏保持展开，用其他窗口遮挡。执行时请保持鼠标与焦点稳定，按 F9 停止。领取仅处理可复核的免费奖励，战斗只在可确认的已交战界面输出。')
    button(a,'启动游戏与后台面板',lambda:launch('bg_app.pyw'),'Go.TButton')
    button(a,'读取日常',lambda:ui.run('daily'))
    button(a,'领取免费奖励',lambda:ui.run('claim'))
    button(a,'战斗一轮',lambda:ui.run('fight'))
    button(a,'原版前台助手',lambda:launch('assistant.pyw'))
    b=card('当前角色','厄什栗升至 41 级会核对队内角色并续跑，可合成、突破和使用现有盎司，燃烧实验最多 60 精力。按 F9 停止。')
    button(b,'核对角色',lambda:ui.run('inspect'))
    button(b,'查突破条件',lambda:ui.run('requirements'))
    label(b,'目标角色')
    ui.who=choice(b,list(ui.levels) or ['未选择'],12,lambda:None)
    if '厄什栗' in ui.levels:ui.who.set('厄什栗')
    label(b,'目标等级')
    ui.goal=ttk.Spinbox(b,from_=1,to=99,width=4)
    ui.goal.set('41')
    ui.goal.pack(side='left',padx=5)
    ui.blue=tk.BooleanVar(value=False)
    ttk.Checkbutton(b,text='允许蓝色书',variable=ui.blue).pack(side='left',padx=4)
    button(b,'养成 / 继续',lambda:ui.run('train'),'Go.TButton')
    c=card('探索和配队','按附近地面宝箱巡查，遇阻改道。只在看清开箱提示时交互，待核验和已确认点会跳过。按导入的点位显示可查的机关线索。')
    for i,name in enumerate(('查地图','配阵容','标定普通经验材料'),1):
        button(c,name,lambda i=i:ui.tabs.select(i))
    button(c,'查狼人来源',lambda:ui.run('wolves'))
    label(c,'开箱上限')
    ui.chestcount=ttk.Spinbox(c,from_=1,to=293,width=4)
    ui.chestcount.set('3')
    ui.chestcount.pack(side='left',padx=4)
    button(c,'巡查宝箱 / 继续',lambda:ui.run('chests'),'Go.TButton')
    d=card('本机 API','默认不启动网络服务。启用后仅监听 127.0.0.1，端口和凭据每次重新生成。命令行工具 python api_cli.py 无须启动服务。')
    allow=tk.BooleanVar(value=False)
    controlBox=ttk.Checkbutton(d,text='允许游戏控制',variable=allow)
    controlBox.pack(side='left')
    apiButton=button(d,'启动本机接口',switch)
    apiLabel=tk.StringVar(value='未启动')
    label(d,textvariable=apiLabel,foreground=TEAL)
    e=row(page)
    button(e,'接口说明',lambda:os.startfile(str(ROOT/'API说明.txt')))
    button(e,'打开存档',lambda:os.startfile(str(DATA)))
    button(e,'停止所有任务',stop_all,'Stop.TButton',side='right')
