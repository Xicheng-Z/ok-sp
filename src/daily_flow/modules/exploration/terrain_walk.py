"""局部碰撞栅格上的多层寻路。所有距离使用同一世界单位，只产出供现场复核的候选路径。"""
from dataclasses import dataclass
from heapq import heappop, heappush
from math import ceil, floor, hypot, isfinite

# (栅格横坐标、纵坐标、世界高度)。同一列上的街道和露台是不同节点。
Node = tuple[int, int, float]
Span = tuple[float, float, bool]  # 下界、上界、顶面是否可以提供支撑


@dataclass(frozen=True)
class Body:
    radius: float
    height: float
    step: float


def _number(value):
    return type(value) in (float, int) and isfinite(value)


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
        self._cache = {}

    def _clear(self, x, y, z):
        for dx, dy in self._foot:
            spans = self.columns.get((x+dx, y+dy), ())
            # 边缘、缺失列和单薄栏杆均不能支撑整个角色。
            margin = self.body.step * hypot(dx, dy)
            if not any(flat and abs(z-hi) <= margin for _, hi, flat in spans):
                return False
            if any(lo <= z+self.body.height and hi > z+margin for lo, hi, _ in spans):
                return False
        return True

    def surfaces(self, x: int, y: int) -> tuple[Node, ...]:
        key = x, y
        if key not in self._cache:
            levels = {hi for _, hi, flat in self.columns.get(key, ()) if flat}
            self._cache[key] = tuple((x, y, z) for z in sorted(levels) if self._clear(x, y, z))
        return self._cache[key]

    def _side(self, x, y, a, b):
        return any(max(abs(z-a), abs(z-b)) <= self.body.step for _, _, z in self.surfaces(x, y))

    def _edges(self, point):
        x, y, z = point
        for dx in (-1, 0, 1):
            for dy in (-1, 0, 1):
                if not (dx or dy):
                    continue
                for other in self.surfaces(x+dx, y+dy):
                    height = other[2]
                    if abs(z-height) > self.body.step:
                        continue
                    if dx and dy and not (self._side(x+dx, y, z, height) and self._side(x, y+dy, z, height)):
                        continue
                    yield other, hypot(dx*self.cell, dy*self.cell, height-z)

    def route(self, start: Node, goals: set[Node], *, max_nodes: int) -> list[Node]:
        """限定搜索量，找可连通的最近目标。起点层高必须由调用方给定。"""
        return self.connect({start}, goals, max_nodes=max_nodes)

    def connect(self, starts: set[Node], goals: set[Node], *, max_nodes: int,
                avoid: set[tuple[int, int]] | None = None) -> list[Node]:
        """在起点和终点的候选位置之间搜索，不因某个孤立近点放弃其他入口。"""
        if type(max_nodes) is not int or max_nodes <= 0 or not goals:
            return []
        # 优先少经过待查区域，再比较长度。未知区域不增加支撑面，不能借此越过障碍。
        avoid = avoid or set()
        scores = {p: (int(p[:2] in avoid), 0.) for p in starts if p in self.surfaces(*p[:2])}
        parents = {}
        queue = sorted((cost, p) for p, cost in scores.items())
        while queue and max_nodes:
            cost, here = heappop(queue)
            if cost != scores[here]:
                continue
            max_nodes -= 1
            if here in goals:
                result = [here]
                while here in parents:
                    here = parents[here]
                    result.append(here)
                return result[::-1]
            for other, distance in self._edges(here):
                total = (cost[0]+int(other[:2] in avoid), cost[1]+distance)
                if other not in scores or total < scores[other]:
                    scores[other] = total
                    parents[other] = here
                    heappush(queue, (total, other))
        return []

    def visible(self, eye: Node, target: Node):
        # 射线与每个经过的柱格求交。擦过格角时两侧也检查，不能漏掉细栏杆。
        x, y, z = eye
        if (not all(type(t) is int for t in (*eye[:2], *target[:2]))
                or not _number(z) or not _number(target[2])):
            return False
        dx, dy, dz = (b-a for a, b in zip(eye, target))
        if max(abs(dx), abs(dy)) > 80:
            return False
        for i in range(min(x, x+dx), max(x, x+dx)+1):
            for j in range(min(y, y+dy), max(y, y+dy)+1):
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

    def viewpoints(self, target: Node, *, near: float, far: float, eye: float, above: float) -> set[Node]:
        """找出脚下有支撑、头部有净空、模型中视线无遮挡的观测点。实际可见性仍须复核。"""
        x, y, z = target
        if (type(x) is not int or type(y) is not int or not all(_number(v) for v in (z, near, far, eye, above))
                or not 0 < near <= far <= 40*self.cell or not 0 < eye < self.body.height or above <= 0):
            return set()
        r = floor(far/self.cell)
        result = set()
        for i in range(x-r, x+r+1):
            for j in range(y-r, y+r+1):
                if not near <= hypot(x-i, y-j)*self.cell <= far:
                    continue
                for p in self.surfaces(i, j):
                    if 0 < z-p[2] <= above and self.visible((i, j, p[2]+eye), target):
                        result.add(p)
        return result
