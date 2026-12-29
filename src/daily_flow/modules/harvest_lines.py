"""从传送入口出发的地图规划线。与实录、巡逻点文件相互独立。"""
from functools import lru_cache
from hashlib import sha256
import json
from math import dist
from pathlib import Path

from src.daily_flow.modules import harvest_cluster, harvest_materials, harvest_nav, harvest_tour

DIGEST = 'b75d61a793650b20da5739d6f0207426a344e75f93450a9132f9b08dd5af0f50'
RADIUS = 1.5
PREFIX = '地图选线 · '


@lru_cache(maxsize=1)
def catalog():
    raw = Path(__file__).with_suffix('.json').read_bytes()
    if sha256(raw).hexdigest() != DIGEST:
        raise ValueError('地图路线文件与当前版本不匹配')
    return json.loads(raw)


# 文件摘要固定了目录顺序。组合按目录下标展开，和手选路线一起去重。
COMBOS = {
    '组合 · 轻量 18点 278米': (0,1,11),
    '组合 · 高密度 39点 702米': (0,1,2,3,11),
    '组合 · 三种材料 24点 756米': (0,1,11,19,20,21,22),
}


def selection(names):
    if not names:
        raise ValueError('请先勾选地图路线')
    if not isinstance(names,list) or not all(isinstance(n,str) for n in names):
        raise ValueError('地图路线已更新，请重新勾选')
    lines = list(catalog())
    expanded = []
    for n in names:
        if n in COMBOS:
            expanded.extend(lines[i] for i in COMBOS[n])
        else:
            expanded.append(n)
    if any(n not in catalog() for n in expanded):
        raise ValueError('地图路线已更新，请重新勾选')
    return list(dict.fromkeys(expanded))


def plans(names, ports):
    entries = {p['id']:(p,uv) for p,uv in ports}
    materials = {name:{p['id']:p for p in points}
                 for name,points in harvest_materials.breakthrough_materials().items()}
    result = []
    chosen = selection(names)
    # 只有同入口且确有衔接路径的两条才合并。核心 04 先行，沿网格接到 01 首个接近点。
    links = {n:catalog()[n]['link'] for n in chosen if 'link' in catalog()[n]
             and catalog()[n]['link']['from'] in chosen}
    merged = {v['from'] for v in links.values()}
    for name in chosen:
        if name in merged:
            continue
        row = catalog()[name]
        stops = row['stops']
        if name in links:
            link = links[name]
            previous = catalog()[link['from']]
            if previous['entry']!=row['entry'] or previous['material']!=row['material']:
                raise ValueError('路线衔接入口或材料不一致')
            stops = previous['stops'] + [(stops[0][0],link['path'])] + stops[1:]
            name = f"{row['material']} 04 → 01 · 4点"
        if row['entry'] not in entries:
            raise ValueError(f'{name} 的传送入口已变化，请重新选线')
        entry, origin = entries[row['entry']]
        start = origin
        legs = []
        for key,raw in stops:
            target = materials.get(row['material'],{}).get(key)
            if not target:
                raise ValueError(f'{name} 的材料点已变化')
            path, reason = harvest_tour.checked_path({'path': raw},start,target,harvest_nav.UNIT,RADIUS,365)
            if not path or any(dist(a,b)*harvest_nav.UNIT>2 for a,b in zip(path,path[1:])):
                raise ValueError(f'{name} 的路线不连续或终点不符，未移动')
            legs.append(harvest_cluster.ClusterLeg(target,start,path,path[-1],harvest_nav.length(path)))
            start = path[-1]
        candidate = harvest_cluster.ClusterCandidate(entry,origin,tuple(legs),(),
                                                      sum(l.distance_m for l in legs),0.)
        result.append(harvest_cluster.ClusterPlan(PREFIX+name,tuple(l.target for l in legs),candidate,()))
    return result
