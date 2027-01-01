"""局部碰撞栅格上的多层寻路。所有距离使用同一世界单位，只产出供现场复核的候选路径。"""
from dataclasses import dataclass
from heapq import heappop, heappush
from math import ceil, floor, hypot, isfinite

# (栅格横坐标、纵坐标、世界高度)。同一列上的街道和露台是不同节点。
Node = tuple[int, int, float]
Target = tuple[float, float, float]  # 格内连续坐标、世界高度
Span = tuple[float, float, bool]  # 下界、上界、顶面是否可以提供支撑


@dataclass(frozen=True)
class Body:
    radius: float
    height: float
    step: float


def _number(value):
    try:
        return type(value) in (float, int) and isfinite(value)
    except OverflowError:
        return False


def _node(point):
    return (isinstance(point, tuple) and len(point) == 3 and type(point[0]) is int
            and type(point[1]) is int and _number(point[2]))


class Patch:
    """格点在格子中心。调用方只传同版、同一场景的片段，并针对角色尺寸留出余量。"""

    def __init__(self, columns: dict[tuple[int, int], list[Span]], *, cell: float, body: Body):
        if (not all(_number(v) and v > 0 for v in (cell, body.radius, body.height, body.step))
                or body.step >= body.height or not 1 <= body.radius/cell <= 8 or body.step > cell):
            raise ValueError('栅格与角色尺寸不匹配')
        self.cell = cell
        self.body = body
        self.columns = {}
        for (x, y), spans in columns.items():
            if (type(x) is not int or type(y) is not int
                    or any(not _number(lo) or not _number(hi) or lo > hi or type(flat) is not bool
                           for lo, hi, flat in spans)):
                raise ValueError('碰撞列格式有误')
            self.columns[x, y] = tuple(spans)
        radius = ceil(body.radius/cell)
        cells = range(-radius, radius+1)
        self._foot = [(x, y) for x in cells for y in cells
                      if hypot(max(0, abs(x)-.5), max(0, abs(y)-.5))*cell <= body.radius]
        # 从中心向外检查，每列朝内的相邻列都已核实。
        self._foot.sort(key=lambda p: abs(p[0])+abs(p[1]))
        self._cache = {}

    def _clear(self, x, y, z):
        levels = {}
        step, head = self.body.step, z+self.body.height
        for dx, dy in self._foot:
            top = None
            for lo, hi, flat in self.columns.get((x+dx, y+dy), ()):
                if lo > head:
                    continue
                # 非支撑物侵入身体时，即使很薄也不能拿跨阶余量抵消。
                if hi > head or (not flat and hi > z):
                    return False
                if flat and (top is None or hi > top):
                    top = hi
            if top is None or abs(top-z) > step*hypot(dx, dy):
                return False
            # 大半径可以覆盖多级楼梯，但每一级都要有实际支撑，不能一次跨过总高差。
            if dx and abs(top-levels[dx-(1 if dx > 0 else -1), dy]) > step:
                return False
            if dy and abs(top-levels[dx, dy-(1 if dy > 0 else -1)]) > step:
                return False
            levels[dx, dy] = top
        return True

    def surfaces(self, x: int, y: int) -> tuple[Node, ...]:
        key = x, y
        if key not in self._cache:
            levels = {hi for _, hi, flat in self.columns.get(key, ()) if flat}
            self._cache[key] = tuple((x, y, z) for z in sorted(levels) if self._clear(x, y, z))
        return self._cache[key]

    def _side(self, x, y, a, b):
        step = self.body.step
        for _, _, z in self.surfaces(x, y):
            if abs(z-a) <= step and abs(z-b) <= step:
                return True
        return False

    def _can_step(self, point, other):
        """仅供已知相邻的两个站位。斜向还要求两个侧格各有兼容的支撑面。"""
        x, y, z = point
        u, v, height = other
        return (abs(z-height) <= self.body.step
                and (x == u or y == v or (self._side(u, y, z, height) and self._side(x, v, z, height))))

    def _edges(self, point):
        x, y, z = point
        for dx in (-1, 0, 1):
            for dy in (-1, 0, 1):
                if not (dx or dy):
                    continue
                for other in self.surfaces(x+dx, y+dy):
                    if self._can_step(point, other):
                        yield other, hypot(dx*self.cell, dy*self.cell, other[2]-z)

    def route(self, start: Node, goals: set[Node], *, max_nodes: int) -> list[Node]:
        """限定搜索量，找可连通的最近目标。起点层高必须由调用方给定。"""
        return self.connect({start}, goals, max_nodes=max_nodes)

    def connect(self, starts: set[Node], goals: set[Node], *, max_nodes: int,
                avoid: set[tuple[int, int]] | None = None) -> list[Node]:
        """在起点和终点的候选位置之间搜索，不因某个孤立近点放弃其他入口。"""
        path = self._search(starts, goals, max_nodes, avoid, frozenset(), frozenset())
        return [point for point, _ in path]

    def _options(self, here, permitted):
        for other, distance in self._edges(here):
            yield other, distance, None

    _min_weight = 1.

    def _search(self, starts, goals, max_nodes, avoid, permitted, blocked):
        # False 与 0 在集合中相等，须先排除未核实的坐标和层高。
        if (type(max_nodes) is not int or max_nodes <= 0 or not goals
                or not all(map(_node, starts)) or not all(map(_node, goals))):
            return []
        # 优先少经过待查区域，再比较长度。未知区域不增加支撑面，不能借此越过障碍。
        avoid = avoid or set()
        # 实测定位中断后，重叠列不能靠平面坐标恢复。避让和加权路程相同时，
        # 让规划和现场复算都优先选经过较少重叠列的路线，不给未核实的楼层建边。
        def stacked(node):
            return int(len(self.surfaces(*node[:2])) > 1)

        scores = {p: (int(p[:2] in avoid), 0., stacked(p)) for p in starts if p in self.surfaces(*p[:2])}
        parents = {}
        # 同一目标周围可能有上百个可站格。到包围盒的距离是到任一候选的下界，
        # 只计算一次边界，不为每个展开节点遍历目标。允许瞬移时仍按实际代价搜索。
        target = next(iter(goals)) if len(goals) == 1 and not permitted else None
        multiple = len(goals) > 1 and not permitted
        if multiple:
            (x0, x1), (y0, y1), (z0, z1) = ((min(axis), max(axis)) for axis in zip(*goals))
            diagonal = hypot(1., 1.)-1.

        def ordered(cost, p):
            risk, length, overlaps = cost
            estimate = 0.
            if target is not None:
                dx, dy = target[0]-p[0], target[1]-p[1]
                estimate = self._min_weight*hypot(dx*self.cell, dy*self.cell, target[2]-p[2])
            elif multiple:
                x, y, z = p
                dx, dy = max(x0-x, x-x1, 0), max(y0-y, y-y1, 0)
                # 八方向最短平面距离，合并爬升下界，再按最优惠的实走方向权重折算。
                flat = (max(dx, dy)+diagonal*min(dx, dy))*self.cell
                estimate = self._min_weight*hypot(flat, max(z0-z, z-z1, 0))
            return risk, length+estimate, overlaps, p, cost

        queue = sorted(ordered(cost, p) for p, cost in scores.items())
        while queue and max_nodes:
            _, _, _, here, cost = heappop(queue)
            if cost != scores[here]:
                continue
            max_nodes -= 1
            if here in goals:
                result = []
                while here in parents:
                    last, action = parents[here]
                    result.append((here, action))
                    here = last
                result.append((here, None))
                return result[::-1]
            for other, distance, action in self._options(here, permitted):
                if (here, other) in blocked:
                    continue
                total = (cost[0]+int(other[:2] in avoid), cost[1]+distance, cost[2]+stacked(other))
                if other not in scores or total < scores[other]:
                    scores[other] = total
                    parents[other] = here, action
                    heappush(queue, ordered(total, other))
        return []

    def visible(self, eye: Node, target: Target) -> bool:
        # 射线与每个经过的柱格求交。擦过格角时两侧也检查，不能漏掉细栏杆。
        if not _node(eye) or not all(map(_number, target)):
            return False
        return self._clear_ray(eye, target)

    def _clear_ray(self, eye: Target, target: Target) -> bool:
        x, y, z = eye
        tx, ty, tz = target
        dx, dy, dz = tx-x, ty-y, tz-z
        if max(abs(dx), abs(dy)) > 80 or not _number(dz):
            return False
        # 格心两侧各半格，射线终点恰在边界时同时检查两列。
        for i in range(ceil(min(x, tx)-.5), floor(max(x, tx)+.5)+1):
            for j in range(ceil(min(y, ty)-.5), floor(max(y, ty)+.5)+1):
                enter, leave = 0., 1.
                if dx:
                    t = (i-x)/dx
                    enter, leave = max(enter, t-.5/abs(dx)), min(leave, t+.5/abs(dx))
                if dy:
                    t = (j-y)/dy
                    enter, leave = max(enter, t-.5/abs(dy)), min(leave, t+.5/abs(dy))
                if enter > leave + 1e-9:
                    continue
                spans = self.columns.get((i, j))
                if not spans:
                    return False
                a, b = sorted((z+enter*dz, z+leave*dz))
                if any(lo <= b and hi >= a for lo, hi, _ in spans):
                    return False
        return True

    def viewpoints(self, target: Target, *, near: float, far: float, eye: float, above: float) -> set[Node]:
        """找出脚下有支撑、头部有净空、模型中视线无遮挡的观测点。实际可见性仍须复核。"""
        x, y, z = target
        if (not all(_number(v) for v in (x, y, z, near, far, eye, above))
                or not 0 < near <= far <= 40*self.cell or not 0 < eye < self.body.height or above <= 0):
            return set()
        r = far/self.cell
        result = set()
        for i in range(ceil(x-r), floor(x+r)+1):
            for j in range(ceil(y-r), floor(y+r)+1):
                if not near <= hypot(x-i, y-j)*self.cell <= far:
                    continue
                for p in self.surfaces(i, j):
                    if 0 < z-p[2] <= above and self.visible((i, j, p[2]+eye), target):
                        result.add(p)
        return result
