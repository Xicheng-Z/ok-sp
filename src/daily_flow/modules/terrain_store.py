"""局部地图的本机缓存。只绑定到相同版本、像素和几何的主世界底图。"""
from hashlib import sha256
import json
from math import dist

from .terrain_data import load_terrain
from .terrain_network import Scene
from .terrain_walk import Body, _number

NAME = 'terrain-v1.json'
WORLD_NAME = 'terrain-v2.json'
LIMIT = 64 * 1024 * 1024
WORLD = 'SP_OW_Main'
BODY = Body(42, 175, 18)


def identity(data, ground):
    grid = data.grid
    return dict(version=data.version, size=list(grid.size), center=list(grid.center_world),
                center_px=list(grid.world_to_map(*grid.center_world)), units=grid.units_per_px,
                pixels=sha256(memoryview(ground)).hexdigest())


class Regions:
    def __init__(self, bundle, data, ground):
        if bundle['format'] not in (1, 2) or bundle['map'] != identity(data, ground):
            raise ValueError('三维地形和采集底图不一致')
        self.grid = data.grid
        scene = Scene(WORLD, bundle['revision'])
        self.areas = []
        self.world, self.bounds, self.facilities = None, [], {}
        if bundle['format'] == 2:
            self.facilities = bundle['facilities']
            if (self.facilities['format'] != 1 or not all(isinstance(self.facilities[k], dict)
                    for k in ('source_sha256', 'floors', 'candidates'))):
                raise ValueError('设施索引格式错误')
            self._world(bundle['world'], scene)
            return
        if not 1 <= len(bundle['regions']) <= 128:
            raise ValueError('三维地形片段数无效')
        for row in bundle['regions']:
            radius = row['radius_cm']
            if not _number(radius) or not 0 < radius <= 10000 or row['cell'] != 20:
                raise ValueError('局部图范围或分辨率错误')
            area = load_terrain(row, scene, BODY)
            if not area.columns:
                raise ValueError('三维地形为空')
            self.areas.append((radius, area))

    def _world(self, row, scene):
        if row['cell'] != 20 or not 1 <= len(row['tiles']) <= 64 or not row['columns']:
            raise ValueError('主世界通行图为空或分辨率不符')
        ox, oy, _ = row['center']
        sources = row['tiles'][0]['coverage']['source_sha256']
        strips = {}
        for tile in row['tiles']:
            x, y, z = tile['center']
            radius = tile['radius_cm']
            if (not all(map(_number, (x, y, z, radius, ox, oy))) or not 0 < radius <= 5120 or radius % 20
                    or not sources or tile['coverage']['source_sha256'] != sources):
                raise ValueError('地形片段来源或范围不一致')
            u, v = (x-ox)/20, (y-oy)/20
            if abs(u-round(u)) > 1e-6 or abs(v-round(v)) > 1e-6:
                raise ValueError('地形片段格心未对齐')
            r = int(radius/20)
            self.bounds.append((x, y, radius))
            for i in range(round(u)-r, round(u)+r+1):
                strips.setdefault(i, []).append((round(v)-r, round(v)+r))
        for i, j, _ in row['columns']:
            if not any(a <= j <= b for a, b in strips.get(i, ())):
                raise ValueError('碰撞列越出主世界采样区域')
        self.world = load_terrain(row, scene, BODY, facilities=self.facilities)

    def plan_walk(self, start, target, start_z, radius):
        """None 表示没有连续图覆盖。已覆盖但站位或连通性不符，返回明确拒绝原因。"""
        end = target['u'], target['v']
        if self.world is None or self.select(start, end) is None:
            return None
        area = self.world
        a = area.resolve((*self.grid.map_to_world(*start), start_z), tolerance=area.body.step)
        world = self.grid.map_to_world(*end)
        b = area.resolve((*world, target.get('z')), tolerance=area.body.step)
        if a is None or b is None or len(area.surfaces(*a[:2])) != 1:
            return dict(path=None, reason='terrain_level_unconfirmed')
        if not _number(radius) or radius <= 0:
            return dict(path=None, reason='endpoint_outside_radius')
        goals = {b}
        if len(area.surfaces(*b[:2])) > 1:
            goals = area.approaches(b, area.cell_xy(world), radius*100.)
            if not goals:
                return dict(path=None, reason='terrain_level_unconfirmed')
            # 若已在交互范围内则原地核对。否则优先留出停稳偏差和周围一格的定位空间。
            if a not in goals:
                dest = area.cell_xy(world)
                inset = {p for p in goals if dist(p[:2], dest)*area.cell <= radius*100-25
                         and all(len(area.surfaces(p[0]+i, p[1]+j)) == 1
                                 for i in (-1, 0, 1) for j in (-1, 0, 1))}
                goals = inset or goals
        nodes = area.route(a, goals, max_nodes=50000)
        if not nodes:
            return dict(path=None, reason='terrain_disconnected')
        x, y = area.origin
        path = [tuple(start)]
        for i, j, _ in nodes:
            point = self.grid.world_to_map(x+i*area.cell, y+j*area.cell)
            if path[-1] != point:
                path.append(point)
        unit = self.grid.units_per_px/100.
        if dist(path[-1], end)*unit > radius+1e-6:
            return dict(path=None, reason='endpoint_outside_radius')
        return dict(path=tuple(path), approach_uv=path[-1], approach_z_cm=nodes[-1][2],
                    distance_m=sum(map(dist, path, path[1:]))*unit, reason='terrain_walk')

    def covers(self, point):
        return any(max(abs(point[0]-x), abs(point[1]-y)) <= radius+1e-6
                   for x, y, radius in self.bounds)

    def select(self, start, end):
        points = [self.grid.map_to_world(*p) for p in (start, end)]
        if self.world is not None:
            # 两端有覆盖时必须走合并图。中途缺口或断层由碰撞规划拒绝，不能改走二维直线。
            return self.world if all(map(self.covers, points)) else None
        # 旧缓存每片独立取样，只在同一片段内规划。

        best, margin = None, -1.
        for radius, area in self.areas:
            # 原始栅格是正方形，四角的碰撞冲突也必须复核。
            free = radius - max(abs(v-c) for p in points for v, c in zip(p, area.origin))
            if free >= 0 and free > margin:
                best, margin = area, free
        return best


def read_regions(root, data, ground):
    from src.daily_flow.modules.atlas_points import checked_file
    for name in (WORLD_NAME, NAME):
        path = root / name
        try:
            path.lstat()
        except FileNotFoundError:
            continue
        break
    else:
        return None
    try:
        source = checked_file(root, path, LIMIT)
        raw = source.read_bytes()
        bundle = json.loads(raw)
        if bundle['format'] != (2 if name == WORLD_NAME else 1):
            raise ValueError('地形版本与缓存文件名不符')
        return Regions(bundle, data, ground)
    except (ValueError, TypeError, AttributeError, OverflowError, KeyError, IndexError,
            RecursionError, OSError) as exc:
        raise RuntimeError('本地三维地形损坏或版本不符，请重新生成') from exc
