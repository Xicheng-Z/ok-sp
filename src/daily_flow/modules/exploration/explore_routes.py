"""#871 在启动时核验同层短线、#389 地图和标定图，界面仅读本机候选区索引。

资料由核验者离线准备，校验和只用于发现错配，不证明来源。绝不从玩家录制目录或工坊推断通行或免费。
"""
from dataclasses import dataclass
from hashlib import sha256
import json
from pathlib import Path
import re
from typing import TYPE_CHECKING

from src.daily_flow.modules.exploration.resource_schema import _png_size, _read_regular_bytes
from src.daily_flow.modules.exploration.resources import (
    LoadedMapResource, MapResourceManager, check_route_compatibility, load_resource_ground,
)
from src.daily_flow.modules.exploration.route import (
    MapResourceRef, Route, loads_route, point_distance, unique_json_pairs, validate_clean_identifier,
)

from .survey_map import load_survey_map

if TYPE_CHECKING:
    import numpy as np

    from src.daily_flow.modules.exploration.chest_station import Station
    from src.daily_flow.modules.exploration.locate import Tracker

_CONFIGS = Path(__file__).resolve().parents[4] / 'configs'
_NO_MAP = '自动探索缺少已激活的地图定位资源，请按 docs/map-resources.md 导入'
_NO_ROUTES = '当前地图缺少已核验的普通箱短线和地面标定，未启动探索'
_INVALID = '自动探索标定包损坏或与当前地图不匹配，未启动探索'
_HASH = re.compile('[0-9a-f]{64}')
_MAX_INDEX_BYTES = 256 * 1024
_MAX_FILE_BYTES = 1024 * 1024


@dataclass(frozen=True)
class _Landmark:
    x: int
    y: int
    patch: 'np.ndarray'

    def matches(self, gray: 'np.ndarray') -> bool:
        from src.daily_flow.modules.exploration import chest_watch

        score, _ = chest_watch._match(gray, self.patch, self.x, self.y, chest_watch.REACH)
        return score >= chest_watch.ALIKE and chest_watch._alone(gray, self.x, self.y)


@dataclass(frozen=True)
class ExploreRoutes:
    """同一版标定的运行时快照。区域筛选只作用于选站，进度始终使用全量路线。"""
    routes: tuple[Route, ...]
    loaded: LoadedMapResource
    verified: frozenset[tuple[str, str]]
    map_digest: str
    tracker: 'Tracker'
    stations: dict[str, 'Station']
    landmarks: tuple[tuple[MapResourceRef, _Landmark, _Landmark], ...]

    def observe_ground(self, frame: 'np.ndarray') -> MapResourceRef | None:
        """按同机位、相互分离的两处地标核对地面区。单一地标、跨区冲突或新机位均返回未知。"""
        import cv2
        import numpy as np

        if (not isinstance(frame, np.ndarray) or frame.dtype != np.uint8
                or frame.shape not in ((1080, 1920, 3), (1080, 1920, 4))):
            return None
        gray = cv2.cvtColor(frame, cv2.COLOR_BGR2GRAY)
        matched = {ref for ref, left, right in self.landmarks if left.matches(gray) and right.matches(gray)}
        return next(iter(matched)) if len(matched) == 1 else None


def _index(root: Path, active: str | None) -> dict:
    if not active:
        raise ValueError(_NO_MAP)
    folder = root / 'exploration'
    path = folder / 'verified.json'
    if folder.is_symlink() or folder.resolve().parent != root.resolve():
        raise ValueError(_INVALID)
    if not path.is_file():
        raise ValueError(_NO_ROUTES)
    raw = _read_regular_bytes(folder.resolve(), path, 'verified.json', _MAX_INDEX_BYTES)
    try:
        index = json.loads(raw.decode('utf8'), object_pairs_hook=unique_json_pairs)
    except (RecursionError, ValueError):
        raise ValueError(_INVALID) from None
    if (not isinstance(index, dict) or set(index) != {'version', 'resource_id', 'map_digest', 'regions', 'legs'}
            or type(index['version']) is not int or index['version'] != 1 or index['resource_id'] != active
            or not isinstance(index['regions'], dict) or not index['regions']
            or not isinstance(index['legs'], list) or not 1 <= len(index['legs']) <= 32):
        raise ValueError(_INVALID)
    for region, name in index['regions'].items():
        validate_clean_identifier(region, '分区')
        if validate_clean_identifier(name, '区域名称', max_len=80) != name:
            raise ValueError(_INVALID)
    if len(set(index['regions'].values())) != len(index['regions']):
        raise ValueError(_INVALID)
    return index


def available_regions(*, root: Path | None = None) -> tuple[str, ...]:
    """只读 configs 下的活动资源索引及核准包候选地区名。不可将显示结果当作移动许可。"""
    root = _CONFIGS if root is None else root
    try:
        index = _index(root, MapResourceManager(root / 'map_resources').active_id())
        return tuple(sorted(index['regions'].values()))
    except (OSError, RuntimeError, ValueError, TypeError):
        return ()


def _file(folder: Path, digest: str, suffix: str) -> bytes:
    if not isinstance(digest, str) or not _HASH.fullmatch(digest):
        raise ValueError(_INVALID)
    name = digest + suffix
    raw = _read_regular_bytes(folder, folder / name, '探索标定文件', _MAX_FILE_BYTES)
    if sha256(raw).hexdigest() != digest:
        raise ValueError('自动探索路线或标定图已变化，请重新核验')
    return raw


def _image(folder: Path, digest: str, size: tuple[int, int]) -> 'np.ndarray':
    import cv2
    import numpy as np

    raw = _file(folder, digest, '.png')
    if _png_size(raw[:24], '探索标定图') != size:
        raise ValueError('探索标定图尺寸不符')
    try:
        image = cv2.imdecode(np.frombuffer(raw, np.uint8), cv2.IMREAD_UNCHANGED)
    except cv2.error:
        raise ValueError('探索标定图无法解码') from None
    if image is None or image.shape != (size[1], size[0], 3) or image.dtype != np.uint8:
        raise ValueError('需要 8 位彩色探索标定图')
    return image


def _mark(folder: Path, data: list, box: tuple) -> _Landmark:
    import cv2

    from src.daily_flow.modules.exploration import chest_watch

    if not isinstance(data, list) or len(data) != 3:
        raise ValueError(_INVALID)
    x, y, digest = data
    size = chest_watch.PATCH
    if (type(x) is not int or type(y) is not int or not 360 <= x <= 1550 or not 155 <= y <= 830
            or not chest_watch._free(x, y, size, (box,), margin=chest_watch.REACH)):
        raise ValueError('探索地标与界面或宝箱重叠')
    patch = cv2.cvtColor(_image(folder, digest, (size, size)), cv2.COLOR_BGR2GRAY)
    if patch.std() < 2 * chest_watch.CONTRAST:
        raise ValueError('地面标定图纹理不足')
    return _Landmark(x, y, patch)


def _leg(
    folder: Path, loaded: LoadedMapResource, entry: dict,
) -> tuple[Route, 'Station', list[tuple[MapResourceRef, _Landmark, _Landmark]]]:
    from src.daily_flow.modules.exploration.chest_station import MIN_HEIGHT, MIN_WIDTH, Station
    from src.daily_flow.modules.exploration.step_walk import RADIUS, _checked_segment

    if (not isinstance(entry, dict)
            or set(entry) != {'route', 'stop_id', 'evidence', 'box', 'closed', 'empty', 'ground'}
            or entry['evidence'] != 'walked-ground-unique-free-ordinary'
            or not isinstance(entry['ground'], list) or not 1 <= len(entry['ground']) <= 64):
        raise ValueError('缺少同层通行、独立免费普通箱或地面标定依据')
    route = loads_route(_file(folder, entry['route'], '.json').decode('utf-8-sig'))
    if len(route.segments) != 1 or len(route.stops) != 1 or not check_route_compatibility(route, loaded).can_move:
        raise ValueError('需要已核准、兼容地图且只到一站的连续短线')
    segment = route.segments[0]
    points, stop = _checked_segment(route, segment.segment_id)
    if (stop is None or stop.action != 'chest_interact' or stop.stop_id != entry['stop_id']
            or route.start.xy != points[0].xy or segment.length_px <= RADIUS
            or route.resource.units_per_px != loaded.manifest.units_per_px):
        raise ValueError('短线起点、比例或普通箱终点不符')
    box = entry['box']
    if (not isinstance(box, list) or len(box) != 4 or any(type(i) is not int for i in box)
            or not MIN_WIDTH <= box[2] <= 600 or not MIN_HEIGHT <= box[3] <= 500 or entry['closed'] == entry['empty']):
        raise ValueError('普通箱开箱前后标定不符')
    box = tuple(box)
    station = Station(stop.stop_id, box, _image(folder, entry['closed'], box[2:]),
                      _image(folder, entry['empty'], box[2:]))
    ground = []
    for pair in entry['ground']:
        if not isinstance(pair, list) or len(pair) != 2:
            raise ValueError(_INVALID)
        left, right = (_mark(folder, item, box) for item in pair)
        if left.x + 240 > right.x or pair[0][2] == pair[1][2]:
            raise ValueError('每处地面标定需要同帧的两个独立地标')
        ground.append((route.resource, left, right))
    return route, station, ground


def _check_chain(routes: list[Route]) -> None:
    """不补点或反向拼接。每区只核验清单明确给定的依次首尾相接的单段短线。"""
    from src.daily_flow.modules.exploration.step_walk import RADIUS

    for region in {r.resource.region_id for r in routes}:
        chain = [r for r in routes if r.resource.region_id == region]
        for i, route in enumerate(chain):
            if i and point_distance(chain[i - 1].end_point, route.start) > RADIUS:
                raise ValueError('同区普通箱短线首尾无法接续')
            stop = route.stops[0]
            if any(point_distance((stop.u, stop.v), (s.u, s.v)) <= 2 * RADIUS
                   for other in chain[:i] for s in other.stops):
                raise ValueError('两处普通箱的停靠范围重叠，未启动探索')


def _digest(data: dict) -> str:
    return sha256(json.dumps(data, sort_keys=True, separators=(',', ':')).encode('ascii')).hexdigest()


def load_routes(*, root: Path | None = None) -> ExploreRoutes:
    """只在启动后调用。root 为 configs，资料缺失或错版时抛 ValueError，不生成或修改文件。"""
    root = _CONFIGS if root is None else root
    try:
        return _load(root, MapResourceManager(root / 'map_resources'))
    except (OSError, RuntimeError, TypeError, KeyError, UnicodeError, OverflowError):
        raise ValueError(_INVALID) from None


def _load(root: Path, manager: MapResourceManager) -> ExploreRoutes:
    index = _index(root, manager.active_id())
    loaded = load_survey_map(manager, index['resource_id'])
    if index['map_digest'] != _digest(loaded.manifest.to_dict()):
        raise ValueError('地图已变化，请使用本版地图核验过的短线')
    folder = (root / 'exploration').resolve()
    routes, stations, marks, seen = [], {}, [], set()
    for leg in index['legs']:
        route, station, ground = _leg(folder, loaded, leg)
        if route.route_id in {r.route_id for r in routes} or station.target_id in stations:
            raise ValueError('短线或站点编号重复，无法归属开箱结果')
        if seen.intersection((leg['closed'], leg['empty'])):
            raise ValueError('普通箱开箱前后的证据不能跨站复用')
        seen.update((leg['closed'], leg['empty']))
        routes.append(route)
        stations[station.target_id] = station
        marks.extend(ground)
        if len(marks) > 256:
            raise ValueError('短线地面标定过多')
    _check_chain(routes)
    regions = {r.resource.region_id for r in routes}
    if index['regions'] != {rid: loaded.manifest.regions[rid].name for rid in regions}:
        raise ValueError('短线区域与地图不符')

    from src.daily_flow.modules.exploration.explore_minimap import PatrolMatcher
    from src.daily_flow.modules.exploration.locate import Tracker
    from src.daily_flow.modules.exploration.step_scene import SPEC

    tracker = Tracker(PatrolMatcher(load_resource_ground(loaded), SPEC))
    verified = frozenset((r.route_id, r.segments[0].segment_id) for r in routes)
    return ExploreRoutes(tuple(routes), loaded, verified, _digest(index), tracker, stations, tuple(marks))
