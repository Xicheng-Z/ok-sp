"""读取同版场景的局部碰撞和路线。原始 XYZ 均为世界单位，不接受无楼层的二维轨迹。"""
import json
import re
from hashlib import sha256
from math import dist

from .terrain_network import Passage, Scene, Terrain
from .terrain_walk import Body, _number


VERTICAL = ('ascent', 'descent')


def vertical_reference(index, scene, key, site):
    """将两个候选站位的标定与本版碰撞、配置及原始定向标记共同绑定。"""
    data = dict(scene=scene.resource, revision=scene.revision, facility=key,
                config=index['source_sha256'], terrain=index['terrain_sha256'],
                candidate=index['candidates'][key], start=site['start_xyz'], end=site['end_xyz'])
    return sha256(json.dumps(data, sort_keys=True, separators=(',', ':'), allow_nan=False).encode()).hexdigest()


def verify_vertical(index, area, row, frames):
    """安装及重载都要求同向、同一对支撑面，且有两次独立动作回执。"""
    key, kind = row['facility'], row['kind']
    site, candidate = index['special_sites'][key], index['candidates'][key]
    ref = vertical_reference(index, area.scene, key, site)
    interaction = candidate['interaction']
    if (kind not in VERTICAL or not key.startswith(kind+'/') or candidate['kind'] != kind
            or candidate['scene'] != area.scene.resource or not candidate['region']
            or candidate['markers']['reverse'] is not False or site['status'] != 'both_standing'
            or type(interaction) is not int or interaction <= 0
            or ref != site['reference_sha256'] or ref != row['reference_sha256']
            or row['entry'] != site['start_xyz'] or row['exit'] != site['end_xyz']):
        raise ValueError('升降通道场景、方向或标定不符')
    for sources in (index['source_sha256'], index['terrain_sha256']):
        if not sources or not all(re.fullmatch('[0-9a-f]{64}', v) for v in sources.values()):
            raise ValueError('升降通道来源缺失')
    ends = {k: area.resolve(row[k]) for k in ('entry', 'exit')}
    marks = candidate['markers']
    radius = marks.get('radius', 0.)
    if (None in ends.values() or area.resolve(marks['end'], tolerance=area.body.step) != ends['exit']
            or (ends['exit'][2]-ends['entry'][2])*(1 if kind == 'ascent' else -1) < area.body.height):
        raise ValueError('升降通道站位或高差不符')
    if kind == 'ascent':
        if (not _number(radius) or not 0 < radius <= 500 or dist(row['entry'], marks['start']) > radius
                or abs(ends['entry'][2]-marks['start'][2]) > area.body.step):
            raise ValueError('上升站位超出触发范围')
    elif area.resolve(marks['start'], tolerance=area.body.step) != ends['entry']:
        raise ValueError('升降通道站位或高差不符')
    runs = set()
    for record in row['observations']:
        run = record['run']
        if (not isinstance(run, str) or not run.strip() or run.strip() in runs
                or record['facility'] != key or record['reference_sha256'] != ref
                or type(record['interaction']) is not int or record['interaction'] != interaction
                or record['traversed'] is not True or record['settled'] is not True):
            raise ValueError('升降通道回执重复或交互未确认')
        runs.add(run.strip())
        for field in ('before_sha256', 'motion_sha256', 'after_sha256'):
            stamp = record[field]
            if not re.fullmatch('[0-9a-f]{64}', stamp) or stamp in frames:
                raise ValueError('升降通道实测画面缺失或重复')
            frames.add(stamp)
        for name, expected in ends.items():
            if area.resolve(record[name], tolerance=area.body.step) != expected:
                raise ValueError('实测升降方向或落脚层不符')
    if len(runs) < 2:
        raise ValueError('升降通道至少需要两次独立现场回执')


def load_terrain(data: dict, scene: Scene, body: Body, *, facilities=None) -> Terrain:
    """复用已有碰撞列格式。角色尺寸由调用方指定，地形文件不能自行缩小安全余量。"""
    if data['scene'] != scene.resource or data['revision'] != scene.revision:
        raise ValueError('地形版本或场景不符')
    columns = {}
    for x, y, spans in data['columns']:
        if (x, y) in columns:
            raise ValueError('碰撞列重复')
        columns[x, y] = [tuple(span) for span in spans]
    center = data['center']
    if len(center) != 3 or not all(map(_number, center)):
        raise ValueError('碰撞原点无效')
    area = Terrain(columns, cell=data['cell'], body=body, scene=scene, origin=tuple(center[:2]))
    for row in data.get('traces', ()):
        area.record(scene, row['source'], row['points'])
    frames = set()
    for row in data.get('passages', ()):
        if row['kind'] in VERTICAL:
            try:
                if not facilities or facilities['terrain_sha256'] != data['tiles'][0]['coverage']['source_sha256']:
                    raise ValueError('升降通道缺少对应的碰撞来源')
                verify_vertical(facilities, area, row, frames)
            except (KeyError, IndexError, AttributeError, TypeError) as exc:
                raise ValueError('升降通道缺少回执或格式错误') from exc
        entry, exit_point = area.resolve(row['entry']), area.resolve(row['exit'])
        if entry is None or exit_point is None:
            raise ValueError('通道两端与碰撞图不符')
        area.register(scene, Passage(row['name'], row['kind'], entry, exit_point, row['cost']))
    return area
