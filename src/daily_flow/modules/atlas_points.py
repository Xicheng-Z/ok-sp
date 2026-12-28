"""从本地解包表关联传送入口。图标投影与传送落地坐标分开，运行时还要看地图状态。"""
import csv
import json
from functools import lru_cache
from math import dist
from pathlib import Path

from src.daily_flow.modules.exploration import pack

ROOT = Path(__file__).resolve().parents[5] / '开发' / ('版本_' + pack.SUPPORTED_VERSION)
KINDS = {'pin': '图钉', 'dungeon': '历练', 'facility': '设施', 'race': '赛道', 'duct': '风道', 'base': '未确认基座'}
NO_TARGET = '请选择目标地点'


def rows(path):
    with path.open(encoding='utf-8-sig', newline='') as f:
        for row in csv.DictReader(f):
            yield {k: v.strip('"') for k, v in row.items()}


def pos(raw):
    _, x, y, z = json.loads(raw)
    return float(x), float(y), float(z)


@lru_cache(maxsize=2)
def load_points(root=ROOT):
    root = Path(root)
    grid = pack.load_pack(root).grid

    def table(section, stem):
        paths = sorted(root.glob(section+'_*/配置表/'+stem+'__*.csv'))
        if not paths:
            raise ValueError('缺少地图表 '+stem)
        return {r['Key']: r for r in rows(paths[0])}

    regions = table('10', 'c_mapregioninfo_sp')
    zones = table('99', 'c_subregiondata')
    marks = table('10', 'c_maplandmark')
    icons = table('10', 'c_mapicontable')
    npc = table('13', 'p_functionalnpctable_main')
    info = table('13', 'c_functionalnpcinfo')
    destinations = {}
    shared = {}
    for r in info.values():
        if r['TransmitID'] in npc:
            destinations[r['TransmitID']] = ('facility', r['NameID'], r['IconID'], None)
    for r in table('05', 'c_worlddungeonnpctable').values():
        if r['TeleportPointID'] in npc:
            meta = info[r['UnLockInfoID']]
            code = r['TeleportPointID']
            if code in destinations and destinations[code][0] == 'facility':
                shared[code] = destinations[code]
            destinations[code] = ('dungeon', meta['NameID'], meta['IconID'], None)
    for r in table('02', 'c_horseracetrack').values():
        destinations[r['TeleportPointID']] = ('race', r['TrackName'], '51', None)
    for r in table('99', 'p_ductinstanceobject').values():
        if r['TeleportPointID'] in npc:
            destinations[r['TeleportPointID']] = ('duct', '1840300169', '55', r)
    text = max(root.glob('92_*/*/c_zh__*.csv'), key=lambda f: f.stat().st_size)
    names = {r['Key']: r['TransInfo'] for r in rows(text)}
    result = []
    for code, r in npc.items():
        region = r['MapID']
        if region not in regions or r['Type'] != '106':
            continue
        x, y, z = pos(r['Position'])
        click = x, y, z
        if r['TemplateID'] == '241406001' and r['NPCInfoID'] == '13':
            kind, key, icon, duct = 'pin', info['13']['NameID'], '8', None
        elif r['TemplateID'] == '241406002':
            kind, key, icon, duct = destinations.get(code, ('base', '', '', None))
        else:
            continue
        if duct and duct['SubRegionID'] in regions:
            click, region = pos(duct['Location']), duct['SubRegionID']
        u, v = grid.world_to_map(*click[:2])
        cell = grid.map_to_tile(u, v)
        if not cell or grid.tiles[cell[:2]] not in json.loads(regions[region]['TileIDList']):
            raise ValueError('传送入口超出分区 '+code)
        name = names.get(key, '')
        area = names[zones[region]['NameID']]
        nearby = min((a for a in marks.values() if a['MapID'] == region),
                     key=lambda a: dist(click[:2], pos(a['Position'])[:2]))
        ax, ay, _ = pos(nearby['Position'])
        direction = ('东' if click[0] > ax else '西')+('南' if click[1] > ay else '北')
        landmark = names[nearby['TextID']]+direction
        label = landmark if kind in ('pin', 'base') else name
        title = f'{KINDS[kind]} · {area} · {label} · {code}'
        result.append(dict(id=code, code=code, title=title, area=area, region=region, name=name, kind=kind, landmark=landmark,
                           icon=icons.get(icon, {}).get('IconPath', '').split('.')[-1], u=u, v=v, x=x, y=y, z=z))
        if code in shared:
            # 回忆录酒馆和资金筹集指向同一传送基座，界面与核验仍分开。
            extra, name_id, icon_id, _ = shared[code]
            extra_name = names[name_id]
            result.append(dict(result[-1], id=code+'-shop', name=extra_name, kind=extra,
                               title=f'{KINDS[extra]} · {area} · {extra_name} · {code}',
                               icon=icons[icon_id]['IconPath'].split('.')[-1]))
    return sorted(result, key=lambda a: (list(KINDS).index(a['kind']), a['region'], a['id']))


def selectable(root=ROOT):
    return {p['title']: p for p in load_points(root) if p['kind'] != 'base' and p['name'] and p['icon']}
