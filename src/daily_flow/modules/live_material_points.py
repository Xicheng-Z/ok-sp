"""实时地图只读点位层。独立文件只含名称和世界平面坐标，不参与路线或移动。"""
import csv
import json
from math import isfinite
from pathlib import Path

from src.atomic_io import atomic_write_bytes
from src.daily_flow.checkpoint_fields import clean_text
from src.daily_flow.modules import atlas_points, harvest_materials
from src.daily_flow.modules.live_map_resource import DEFAULT_COORD_VERSION

STORE = Path(__file__).resolve().parents[3] / 'configs' / 'live_material_points.json'
LIMIT = 1024 * 1024
ERRORS = (OSError, ValueError, TypeError, KeyError, IndexError, OverflowError, RecursionError, csv.Error, StopIteration)


def from_catalog(root):
    catalog = harvest_materials.materials(root)
    return {name: [[p['x'], p['y']] for p in group] for name, group in catalog.items() if group}


def encode(groups):
    data = {'coord_version': DEFAULT_COORD_VERSION, 'materials': groups}
    return json.dumps(data, ensure_ascii=False, allow_nan=False, separators=(',', ':')).encode('utf-8')


def project(groups, grid):
    if not isinstance(groups, dict) or not 1 <= len(groups) <= 128:
        raise ValueError('材料分类无效')
    result = {}
    total = 0
    for name, rows in groups.items():
        if (clean_text(name, '材料名', required=True, max_len=48) != name
                or not name.isprintable() or '<' in name or '>' in name or not isinstance(rows, list) or not rows):
            raise ValueError('材料名称或点位列表无效')
        total += len(rows)
        if total > 10000:
            raise ValueError('点位过多')
        points = {}
        for xy in rows:
            if not isinstance(xy, list) or len(xy) != 2:
                raise ValueError('需要世界平面坐标')
            if not all(isinstance(v, (int, float)) and not isinstance(v, bool) and isfinite(v) for v in xy):
                raise ValueError('坐标必须为有限数值')
            x, y = map(float, xy)
            uv = grid.world_to_map(x, y)
            if grid.contains(*uv):
                points[uv] = None
        if points:
            result[name] = tuple(points)
    if not result:
        raise ValueError('当前地图范围内没有点位')
    return result


def _unique_pairs(pairs):
    result = {}
    for key, value in pairs:
        if key in result:
            raise ValueError('点位文件存在重复字段')
        result[key] = value
    return result


def read(path, grid, *, install=False):
    path = Path(path)
    with atlas_points.checked_file(path.parent, path, LIMIT).open('rb') as stream:
        raw = stream.read(LIMIT + 1)
    if len(raw) > LIMIT:
        raise ValueError('点位文件过大')
    data = json.loads(raw.decode('utf-8-sig'), object_pairs_hook=_unique_pairs)
    if (not isinstance(data, dict) or set(data) != {'coord_version', 'materials'}
            or data['coord_version'] != DEFAULT_COORD_VERSION):
        raise ValueError('点位版本不符')
    projected = project(data['materials'], grid)
    if install:
        atomic_write_bytes(STORE, raw)
    return projected


def load(grid):
    if STORE.exists():
        return read(STORE, grid)
    if atlas_points.ROOT.is_dir():
        return project(from_catalog(atlas_points.ROOT), grid)
    return {}
