"""Local guide. A nearby mechanism or a sample of terrain height is a clue only."""
import math,re
from atlas_store import SIMPLE
from atlas_actions import can_hold

ELECTRIC={'explore_doorlock','explore_grid'}
GUIDES={
'explore_grid':'核对电网旁的底座和电激核心，逐个检查对应位置，最后确认电网关闭。',
'explore_doorlock':'先找方块或电激核心与底座，再用液银搬运。最后检查电门是否打开。',
'explore_wallgame':'先核对墙面图案和可抓取物。单次试抓后仍需检查机关状态。',
'explore_cell':'确认失控电胞的位置与运动方向，对准后再抓取。需要检查捕捉结果。',
'explore_scene':'先找街景参照物，按游戏内提示核对场景与视角。',
'explore_calibrate':'先核对目标灯具和校准界面，依照现场提示调整。',
'explore_restart':'检查极锥附近的交互提示和关联装置。重启后核对装置状态。',
'explore_repair':'核对古迹和需要复原的部件，按照现场提示修复。'}
def is_puzzle(m):
    return m.kind=='解谜' or m.item=='chest_safe'

def nearby(at,m):
    table=getattr(at,'_local_neighbours',None)
    if table is None:
        table=at._local_neighbours={}
    if m.id not in table:
        ns=[(p.dist(m.x,m.y),p) for p in at.db.values() if p.floor==m.floor and p.id!=m.id and not p.uncertain
            and abs(p.x-m.x)<=92 and abs(p.y-m.y)<=92]
        table[m.id]=sorted(((d,p) for d,p in ns if d<=92),key=lambda e:(e[0],e[1].id))
    return table[m.id]

def terrain(at,m):
    gates=[]
    high=[]
    level=[]
    if m.walkable:
        for d,p in nearby(at,m):
            if p.item in ELECTRIC and d<=36:gates.append(p.id)
            if m.z is None or p.z is None or p.item=='chest_sky':continue
            delta=p.z-m.z
            if d<=55 and abs(delta)>=450:high.append([p.id,delta])
            if 24<=d<=90 and abs(delta)<=180 and p.zone==m.zone:level.append([p.id,delta])
    return dict(z=m.z,adjacent_gates=gates,other_heights=high[:3],similar_heights=level[:3])

def pending_gate(h,done):
    return next((i for i in h['adjacent_gates'] if done.get(i)!='已确认'),'')

def details(at,m,done):
    if not is_puzzle(m):raise ValueError('请指定地图上的机关或游戏锁箱编号')
    if m.item=='chest_safe':
        method='答案查询' if m.code else '撬锁提示' if '撬锁' in m.note else '无明确答案'
        tip='地图备注给出四位答案 '+m.code+'，请在游戏中核对。' if m.code else (
            '地图备注标明需要撬锁，没有四位答案。' if '撬锁' in m.note else '地图没有提供明确的四位答案，需检查现场线索。')
    else:
        method='可单次试抓' if can_hold(m) else '机关指引'
        tip=GUIDES[m.item]
    links=[i for i in re.findall(r'\b[A-Z]{2}\d{4}\b',m.note,re.ASCII) if i in at.db and i!=m.id]
    ns=nearby(at,m)
    chests=[p.id for d,p in ns if p.item in SIMPLE and d<=36] if m.item in ELECTRIC else []
    permitted=m.walkable and done.get(m.id) not in ('已确认','操作待定','待核验')
    return dict(id=m.id,name=m.name,zone=m.zone,layer=m.floor,layer_name=at.layers[m.floor][0],
                x=m.x,y=m.y,method=method,code=m.code or None,note=m.note,guide=tip,
                references=links,nearby_chests=chests,terrain=terrain(at,m),state=done.get(m.id,''),
                can_walk=permitted,can_try_liquid=permitted and can_hold(m),auto_solve=False,
                action='仅查图' if not permitted else '仅寻路到点位附近，保留手动交互')

def explain(at,m,done):
    h=terrain(at,m)
    lines=[m.id+'   '+m.name+'   ·   '+at.layers[m.floor][0]]
    if is_puzzle(m):
        d=details(at,m,done)
        lines+=[d['guide']]
        if m.note:lines+=['地图备注　'+m.note]
        if d['references']:lines+=['备注明确提及　'+'、'.join(d['references'])]
        if d['nearby_chests']:lines+=['邻近宝箱，关联未确认　'+'、'.join(d['nearby_chests'])]
        lines+=[d['action']+'。']
        if d['can_try_liquid']:lines+=['单独点「走近并试抓」可长按液银一次，结果待核验。']
        lines+=['不自动输入数字、搬运或标记解谜成功。']
    else:
        if m.note:lines+=[m.note]
        if not m.walkable:lines+=['该目标仅供查图。']
        elif m.item in SIMPLE:lines+=['巡查只在核对 F 开箱提示后操作。']
    if h['adjacent_gates']:lines+=['邻近电门或电网，关联未确认　'+'、'.join(h['adjacent_gates'])]
    if h['other_heights']:lines+=['附近存在高度差　'+'、'.join(f'{k}（{v:+}）' for k,v in h['other_heights'])]
    if h['similar_heights']:lines+=['高度相近的参考点　'+'、'.join(f'{k}（{v:+}）' for k,v in h['similar_heights'])]
    if h['other_heights'] or h['similar_heights']:
        lines+=['数值为地图标注的相对高度差，无法据此确定角色所在楼层。']
    return '\n\n'.join(lines)

def sort_penalty(at,m,done):
    h=terrain(at,m)
    return (375 if pending_gate(h,done) else 0)+(65 if h['other_heights'] else 0)

def bearings(at,m,h):
    # Bearings are hints only. Aim for an offset on the approach side, not the other object itself.
    return [(key,math.atan2(at.db[key].y-m.y,at.db[key].x-m.x)) for key,_ in h['similar_heights']]
