"""A bounded ground approach. No blind interaction, progress is evidence-based."""
import time
from dataclasses import asdict
from atlas_store import WORLD as DATA,write_json,progress,mark
from client import Stop
def remember(fix):
    write_json(DATA/'上次定位.json',dict(**asdict(fix),at=time.time()))
def go(c,m,loc,limit=26,*,waypoint=False):
    if not m.walkable:raise Stop('该点不适合地面自动走位')
    if progress().get(m.id) in ('操作待定','待核验','已确认'):raise Stop('这个点已经处理或需要核验')
    pos=loc.stable(c)
    remember(pos)
    d=pos.distance(m)
    if d>260:raise Stop('距离超过 260 图像素，请先靠近对应的思维图钉')
    c.log(f'{m.id} 起点 {pos.x:.1f},{pos.y:.1f} 距离 {d:.1f}')
    stuck=0
    for i in range(limit):
        if d<=7:
            if not waypoint:mark(m.id,'到附近')
            return pos
        k=pos.direction(m)
        sec=max(.09,min(1.1,(d-4)/19))
        c.walk(k,sec)
        fresh=loc.stable(c)
        if fresh.distance(pos)>sec*43+13:raise Stop('位置跳变，终止导航')
        nd=fresh.distance(m)
        remember(fresh)
        c.log(f'位置 {fresh.x:.1f},{fresh.y:.1f} 剩余 {nd:.1f} 可靠点 {fresh.count}')
        if nd>d+7:raise Stop('方向与预期不一致')
        stuck=stuck+1 if d-nd<1.4 else 0
        if stuck>=2:
            if not waypoint:mark(m.id,'受阻')
            raise Stop('重复受阻，可能有墙体或楼层差')
        pos,d=fresh,nd
    raise Stop('达到本段步数上限')
