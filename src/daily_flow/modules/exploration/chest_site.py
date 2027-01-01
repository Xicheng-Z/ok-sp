"""#871 从当前主地图的已确认定位查找唯一的普通小箱。不推断楼层、免费资格或交互归属。"""
from dataclasses import dataclass
from math import dist, isfinite
from time import monotonic

from .chest_data import DATA_VERSION, ChestData, ChestPoint, load_chests
from .chest_match import ChestMatcher
from .chest_silver import silver_candidate
from .locate import Fix, Tracker
from .nearby import Nearby
from .resources import DEFAULT_COORD_VERSION, LoadedMapResource, MapResourceManager, load_resource_ground
from .route import GROUND_FLOOR

# 以世界单位计算。只在小范围内认领，外围也检查其他候选和非候选。仅作筛选，不代表游戏交互距离。
REACH = 200.
EXCLUSION = 2 * REACH


def unique_chest(data: ChestData, resource: LoadedMapResource, tracker: Tracker, fix: Fix, *,
                 stamp: float, now: float, floor: str) -> ChestPoint | None:
    """调用方用当前资源定位，独立确认地面。stamp 是本帧取图时间，now 为同一时钟的当前时间。

    只接受刚从本帧取得的最新定位，不接受候选位置、上一帧定位或历史轨迹。
    """
    manifest = resource.manifest
    if (floor != GROUND_FLOOR or manifest.floor != floor or manifest.map_id != 'main'
            or manifest.coord_version != DEFAULT_COORD_VERSION or data.data_version != DATA_VERSION
            or not isinstance(fix, Fix) or fix.confirmed is not True or fix.reason != 'ok'
            or not all(type(t) in (float, int) and isfinite(t) and t > 0 for t in (stamp, now))
            or fix.stamp != stamp or fix.epoch != tracker.epoch or not tracker.is_current(fix, now)
            or fix.position is None or not resource.grid.contains(*fix.position)):
        return None
    xy = resource.grid.map_to_world(*fix.position)
    hits = data.nearby(*xy, REACH)
    if len(hits) != 1:
        return None
    point = hits[0]
    # nearby 已过滤其他楼层、上锁和有条件的箱子。它们仍然可能占据同一个提示。
    if (point.near <= EXCLUSION or any(other is not point and dist(xy, other.xyz[:2]) <= EXCLUSION
                                       for other in data.points)):
        return None
    return point


@dataclass(frozen=True)
class Sighting:
    """同一帧的定位候选和画面框。没有免费或交互归属结论，不能直接用于按键。"""
    point: ChestPoint
    box: tuple[int, int, int, int]
    stamp: float


class ChestFinder:
    """一份地图、同一账号的一段连续观察。调用方独立确认地面，大世界、停稳和提示使用 Nearby。

    传入调用方持有的 Nearby，共用离开判据。同一帧只经本入口调用一次，不再单独调用 nearby.look。
    传入归一化的连续新帧，stamp 为取帧时刻（与 clock 同源）。失焦、传送或切换资源后重新创建。
    只读，每处最多返回一次。缺证据时继续观察；按键、验证和记录均不在这里做。
    """

    def __init__(self, nearby: Nearby, *, clock=monotonic):
        self.clock = clock
        self.resource = MapResourceManager().load_active(expected_coord_version=DEFAULT_COORD_VERSION)
        self.data = load_chests()
        self.tracker = Tracker(ChestMatcher(load_resource_ground(self.resource)))
        self.nearby = nearby
        self._last = None

    def look(self, frame, stamp: float, *, floor: str | None) -> Sighting | None:
        previous, self._last = self._last, None
        matcher = self.tracker.matcher
        fix = self.tracker.observe(matcher.crop(frame), stamp, floor=floor)
        if fix.reason in ('invalid', 'stale'):
            return None
        if not fix.confirmed:
            self.nearby.look(frame, stamp, hold=True)
            return None
        point = unique_chest(self.data, self.resource, self.tracker, fix, stamp=stamp, now=self.clock(), floor=floor)
        box = silver_candidate(frame) if point else None
        # 两次定位都指向同一个箱号。光效使左右边缘摆动，限制位置和尺寸，不能只比中心。
        same = (previous is not None and box is not None and previous.point == point
                and max(abs(a - b) for a, b in zip(previous.box, box)) <= 15)
        # 只在 Nearby 即将记为已答时复核本帧时效。超时可保留作前一帧比对，但不能报告。
        answer = self.nearby.look(frame, stamp, hold=not same,
                                  can_answer=lambda: self.tracker.is_current(fix, self.clock()))
        if point is not None and box is not None:
            self._last = Sighting(point, box, stamp)
        return self._last if answer.stopped_at_chest_price_unknown else None
