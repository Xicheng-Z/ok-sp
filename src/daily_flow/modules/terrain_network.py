"""带路线证据和定向交互的多层地形。步行搜索始终由碰撞格决定可达性。"""
from dataclasses import dataclass
from math import ceil, dist

from .terrain_walk import Body, Node, Patch, Span, _node, _number

# 证据只影响相邻步行边的排序。车道标记不代表人行道，优先级低于行人和实际走过的边。
WEIGHTS = {'road': .98, 'npc': .92, 'stairs': .9, 'walked': .8}


@dataclass(frozen=True)
class Scene:
    resource: str
    revision: str

    def __post_init__(self):
        if not all(isinstance(v, str) and v.strip() for v in (self.resource, self.revision)):
            raise ValueError('地形缺少场景或版本')


@dataclass(frozen=True)
class Passage:
    """一个已核对的定向动作。反向必须另有记录，代价以等效步行距离表示。"""

    name: str
    kind: str
    entry: Node
    exit: Node
    cost: float


@dataclass(frozen=True)
class Stage:
    # 停在 walk[-1]。如需使用设施，完成动作并核实出口和楼层后才可接下一段。
    walk: tuple[Node, ...]
    action: Passage | None


class Terrain(Patch):
    """与 Patch 共用搜索及净空规则。route/connect 永远只走路。"""

    _min_weight = min(WEIGHTS.values())

    def __init__(self, columns: dict[tuple[int, int], list[Span]], *, cell: float, body: Body,
                 scene: Scene, origin: tuple[float, float]):
        if not isinstance(scene, Scene) or len(origin) != 2 or not all(map(_number, origin)):
            raise ValueError('地形场景或坐标原点无效')
        super().__init__(columns, cell=cell, body=body)
        self.scene = scene
        self.origin = tuple(origin)
        self.evidence: dict[tuple[Node, Node], str] = {}
        self._actions: dict[Node, list[Passage]] = {}
        self._ids = set()

    def resolve(self, xyz: tuple[float, float, float], *, tolerance: float = 0.) -> Node | None:
        """从世界 XYZ 找唯一站位。没有高度或存在多解时拒绝绑定。"""
        if (not isinstance(xyz, (tuple, list)) or len(xyz) != 3 or not all(map(_number, xyz))
                or not _number(tolerance) or not 0 <= tolerance <= self.body.step):
            return None
        u, v = ((a-b)/self.cell for a, b in zip(xyz, self.origin))
        if not _number(u) or not _number(v):
            return None
        matches = [p for p in self.surfaces(round(u), round(v)) if abs(p[2]-xyz[2]) <= tolerance]
        return matches[0] if len(matches) == 1 else None

    def segment(self, start: Node, end: Node, xy, dest, blocked, *, unique=False, flat=False) -> bool:
        """短距走位逐格验碰撞。输入是格心坐标系下的连续 XY，格边位于半整数。"""
        return (_node(end) and len(dest) == 2 and all(map(_number, dest))
                and self._trace(start, end[:2], xy, dest, blocked, unique, flat) == end)

    def _trace(self, start, target, xy, dest, blocked, unique, flat):
        """按实际越界次序推导支撑面。终点楼层不得用于消除途中的歧义。"""
        if not _node(start) or len(xy) != 2 or not all(map(_number, xy)):
            return None
        events = {}
        for axis in (0, 1):
            i, j = start[axis], target[axis]
            a, b = xy[axis], dest[axis]
            if abs(i-j) > 10 or abs(a-i) > .500001 or abs(b-j) > .500001:
                return None
            if i == j:
                continue
            step = 1 if j > i else -1
            if step*(b-a) <= 0:
                return None
            for cell in range(i, j, step):
                t = (cell+.5*step-a)/(b-a)
                crossing = events.setdefault(round(t, 10), {})
                if axis in crossing:  # 同轴格边因精度不足而重合时，不能跳过中间列。
                    return None
                crossing[axis] = cell+step
        initial = self.surfaces(*start[:2])
        if start not in initial:
            return None
        if not events:
            return initial[initial.index(start)]
        # 同时越过两条格边时使用斜向边，仍检查两侧。禁止因端点都有地面跨过中间缺口。
        node = start
        for t in sorted(events):
            crossing = events[t]
            surfaces = self.surfaces(crossing.get(0, node[0]), crossing.get(1, node[1]))
            if unique and len(surfaces) != 1:
                return None
            choice = None
            for other in surfaces:
                if self._can_step(node, other) and (node, other) not in blocked:
                    if choice is not None:
                        return None
                    choice = other
            if choice is None or (flat and choice[2] != start[2]):
                return None
            node = choice
        return node

    def glide_target(self, node, xy, dest, blocked):
        """沿直段推导唯一连续的落脚层。只作几何核对，不能替代断帧后的现场定位。"""
        if not isinstance(dest, (tuple, list)) or len(dest) != 2 or not all(map(_number, dest)):
            return None
        target = round(dest[0]), round(dest[1])
        if not self.surfaces(*target):
            return None
        return self._trace(node, target, xy, dest, blocked, False, False)

    def cell_xy(self, world):
        return tuple((v-o)/self.cell for v, o in zip(world, self.origin))

    def approach_clear(self, station, xy, goal, dest, blocked=()):
        """重叠目标必须能从唯一站位直达，按实测格内位置复核。"""
        if (self.surfaces(*station[:2]) != (station,) or abs(station[2]-goal[2]) > self.body.step
                or not self.segment(station, goal, xy, dest, blocked)):
            return False
        height = self.body.height/2
        return self._clear_ray((*xy, station[2]+height), (*dest, goal[2]+height))

    def approaches(self, goal, dest, radius_cm):
        """只在原半径内选站位。逐格碰撞验证最多支持每轴十格。"""
        reach = min(10, ceil(min(10., radius_cm/self.cell)+.5))
        stations = set()
        x, y, _ = goal
        for i in range(x-reach, x+reach+1):
            for j in range(y-reach, y+reach+1):
                if dist((i, j), dest)*self.cell > radius_cm+1e-6:
                    continue
                sites = self.surfaces(i, j)
                if len(sites) == 1 and self.approach_clear(sites[0], (i, j), goal, dest):
                    stations.add(sites[0])
        return stations

    def record(self, scene: Scene, source: str, points: list[tuple[float, float, float]]) -> int:
        """输入同版、同场景、连续的世界坐标采样。断点两侧分别处理，禁止插值补路。"""
        if scene != self.scene or source not in WEIGHTS:
            raise ValueError('路线与地图不匹配')
        previous = None
        added = 0
        for point in points:
            here = self.resolve(point, tolerance=self.body.step)
            if (previous is not None and here is not None and here != previous
                    and any(q == here for q, _ in self._edges(previous))):
                pair = previous, here
                old = self.evidence.get(pair)
                if old is None or WEIGHTS[source] < WEIGHTS[old]:
                    self.evidence[pair] = source
                    added += 1
            previous = here
        return added

    def register(self, scene: Scene, action: Passage) -> None:
        """只登记已知双端站位。单个设施位置、推测楼高和配置中的相对距离均不足以建边。"""
        if (scene != self.scene or not isinstance(action.name, str) or not action.name.strip()
                or action.name in self._ids or action.kind not in ('elevator', 'duct', 'hook', 'portal', 'ascent', 'descent')
                or not _number(action.cost) or action.cost <= 0 or action.entry == action.exit
                or not all(_node(p) and p in self.surfaces(*p[:2]) for p in (action.entry, action.exit))):
            raise ValueError('特殊通道场景、标识或站位无效')
        dz = action.exit[2]-action.entry[2]
        if ((action.kind == 'ascent' and dz < self.body.height)
                or (action.kind == 'descent' and -dz < self.body.height)):
            raise ValueError('升降通道方向或高差无效')
        self._ids.add(action.name)
        self._actions.setdefault(action.entry, []).append(action)

    def _options(self, here, permitted):
        for other, distance in self._edges(here):
            weight = WEIGHTS.get(self.evidence.get((here, other)), 1.)
            yield other, distance*weight, None
        for action in self._actions.get(here, ()):
            if action.name in permitted:
                yield action.exit, action.cost, action

    def plan(self, start: Node, goals: set[Node], *, max_nodes: int, permitted: frozenset[str] = frozenset(),
             blocked: frozenset[tuple[Node, Node]] = frozenset()) -> tuple[Stage, ...]:
        """按本次允许的通道编号规划。撞墙后只排除对应层的有向边，不影响楼上同坐标。"""
        if (not _node(start) or not isinstance(permitted, (set, frozenset))
                or not permitted.issubset(self._ids)):
            return ()
        path = self._search({start}, goals, max_nodes, None, permitted, blocked)
        if not path:
            return ()
        stages = []
        walk = []
        for point, action in path:
            if action is not None:
                stages.append(Stage(tuple(walk), action))
                walk = []
            walk.append(point)
        return (*stages, Stage(tuple(walk), None))
