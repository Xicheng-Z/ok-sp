"""大世界公共导航的决定部分（#878）。只算下一步往哪走、走多远，或以什么结果结束。

不发输入、不等待、不读时钟、不取画面。调用方每取到一张新画面就交来定位，照返回值行动：
Step 走这一步，LOOK 松键后再看一张，Result 结束。用法有两种，规则相同：
- 按住走：松键时 decide()，按住期间每张新画面 watch()，返回非 None 就松键。
- 短步走：松键停稳后 decide(pressed=(刚才实际按的方位, 按了几秒))，由前后位移判断有没有走动。
只有按住的时间和位移能说明受阻或靠不近。松键、断帧多久都不算。

对外坐标为 map_px (u, v)，向右、向下为正。内部换成米 (u, -v)，与采集的全局坐标和 street_way 相同。
方位由正北顺时针，单位度。时间由调用方给，now 与 Fix.stamp 须同一时钟。
"""
from collections.abc import Callable
from dataclasses import dataclass
from functools import cache
from math import atan2, cos, degrees, dist, inf, isfinite, radians, sin

from src.daily_flow.modules import street_map
from src.daily_flow.modules.marker_walk import wrap
from src.daily_flow.modules.street_routes import _foot
from src.daily_flow.modules.street_way import SPEED, Way, ahead

GROUND = 'ground'
LOOK = 'look'
# 一步的依据。只有 SURVEYED 核实过。INFERRED 是小地图上像街道，但玩家周围 7.9 米被箭头盖住，
# street_map 照外圈补成街道，近处有房子也看不出来。GUESS 连这个也没有。
SURVEYED, INFERRED, GUESS = 'surveyed', 'inferred', 'guess'
ARRIVED, BLOCKED, LOST, ABORTED = 'arrived', 'blocked', 'lost', 'aborted'

LOST_SECONDS = 2.       # 定位断开多久算失锁
SIDE_SECONDS = 6.       # 按住了多久还没靠近目标就换边
MAX_SIDES = 3
STALL_METRES = .2       # 短步沿所按方位至少走出这么多，否则算没走动
STALLS = 2              # 连续几步没走动才算受阻
LOOKS = 3               # 没有获准的依据时，最多再看几张
STRIDE = .9             # 已核实的路上一步最长几倍 drift
NEAR = 3.               # 在几米内撞过或靠不近，才算这里受阻


@dataclass(frozen=True)
class Place:
    """地图和楼层。探索的 MapResourceRef 字段相同，可以直接传，同一次导航只用一种类型。"""
    resource_id: str
    coord_version: str
    region_id: str
    floor: str | None
    units_per_px: float     # 每个地图像素多少世界单位，100 单位为 1 米


@dataclass(frozen=True)
class Fix:
    """一张新画面的定位。没认出来时 position 为 None。place 须来自现场，不能抄目标的。"""
    stamp: float
    position: tuple | None = None   # map_px
    heading: float | None = None    # 镜头方位，也是小地图正上方
    place: object = None
    epoch: int = 0                  # 定位轮次，重新锁定后加一


@dataclass(frozen=True)
class Step:
    heading: float      # 世界方位，减去镜头方位才是按键方向
    distance: float     # map_px
    aim: tuple          # map_px，这一步的落点
    evidence: str       # SURVEYED、INFERRED 或 GUESS


@dataclass(frozen=True)
class Result:
    status: str         # ARRIVED、BLOCKED、LOST 或 ABORTED
    reason: str
    path: tuple         # 实际走过的 map_px，只含可信定位
    last: Fix | None    # 最后可信定位


def bearing(here, goal):
    return degrees(atan2(goal[0]-here[0], goal[1]-here[1]))


def _from(here, heading, far):
    return tuple(p+d for p, d in zip(here, ahead(heading, far)))


class Detour:
    """往一个目标绕行，米制。Nav 和采集共用。

    held 是累计按住的秒数。采集沿用原来的算法，传的是时钟，松键的时间也算。
    sketch 是最近一次照小地图找到的路：(当时的位置和方位, 镜头坐标里的各点)，aim 就是 intermediate 时才有效。
    """

    def __init__(self, target, view=None, patience=SIDE_SECONDS):
        self.way = Way(read_map=lambda grid: grid)
        self.way.anchor = target
        self.view = view                    # 返回当前画面的 street_map 栅格，看不清时为 None
        self.patience, self.side = patience, 1
        self.retarget(target)

    def retarget(self, goal):
        """换下一个路点。撞过的地方仍然记着，上一段看不准小地图的地方不再算数。"""
        way = self.way
        way.goal, way.planned = goal, -inf
        way.unsure = way.bend = None
        self.best, self.progress = inf, -inf
        self.attempt, self.escape = 0, None
        self.updated, self.intermediate, self.sketch = -inf, None, None
        self.hurt = None                    # 这一段最近在哪里撞上或靠不近

    def steer(self, pose, held):
        """返回接下来走向哪里，多次换边仍靠不近时返回 None。"""
        here, yaw = pose[:2], pose[2]
        way = self.way
        far = way.far = dist(here, way.goal)
        if far < self.best-.7:
            self.best, self.progress = far, held
            self.attempt, self.escape = 0, None
        if held-self.progress >= self.patience:
            if self.attempt >= MAX_SIDES:
                return None
            self.attempt += 1
            self.progress = held
            self.side *= -1
            # 贴墙后侧退一点，换向时多走几米，越过原来反复撞到的地方。
            self.escape = _from(here, bearing(here, way.goal)+self.side*105, 4.+self.attempt*2)
            self.intermediate, way.planned = None, -inf
            way.unsure = self.hurt = here
        if self.escape:
            if dist(here, self.escape) > 1:
                return self.escape
            self.escape = None
        if self.view is not None and far > 3 and held-self.updated >= .45:
            self.updated = held
            route = way._route(self.view(), pose, way.side(pose))
            self.intermediate = _from(here, yaw+route.heading, min(far, 4.)) if route else None
            self.sketch = (pose, route.path) if route else None
        if self.intermediate and far > 3 and dist(here, self.intermediate) > 1:
            return self.intermediate
        if not way.walls:
            return way.goal
        way.turn(held, pose)
        return way.next

    def blocked(self, pose, heading, held):
        """按住走时每张新画面问一次，由持续位移判断受阻。"""
        if not self.way.blocked(held, (*pose[:2], heading)):
            return False
        self._remember(pose)
        return True

    def hit(self, pose, heading):
        """已经确定朝 heading 走不动，记下这面墙。"""
        way = self.way
        way.walls.append((*pose[:2], *ahead(heading)))
        way.stalled, way.planned = True, -inf
        way.rest()
        self._remember(pose)

    def _remember(self, pose):
        way = self.way
        x, y, u, v = way.walls[-1]
        way.stops.append((x+2*u-way.anchor[0], y+2*v-way.anchor[1]))
        # 只留附近的墙，避免走远后把整段路都展开成密集网格。
        way.walls = [w for w in way.walls if dist(w[:2], pose[:2]) < 40][-18:]
        way.track = way.track[-100:]
        self.escape = self.intermediate = None
        self.hurt, self.updated = pose[:2], -inf


class Nav:
    """走到一个目标。所有长度参数为 map_px，deadline 与 now 同一时钟。

    route 是已核实可走的折线，须以 target 结尾，按顺序走。drift 是仍算在路上的最大偏离，
    radius 只用于最终目标。allowed 是获准的依据，默认只走已核实的路。
    max_age 是定位最多多旧，也是按住时两张画面最多隔多久。patience 是按住多少秒没有靠近就换边。
    """

    def __init__(self, target, place, radius, deadline, *, route=(), drift=3., max_step=10.,
                 allowed=(SURVEYED,), max_age=.5, patience=SIDE_SECONDS):
        points = tuple(tuple(p) for p in route) or (tuple(target),)
        if (any(len(p) != 2 or not all(map(isfinite, p)) for p in points) or points[-1] != tuple(target)
                or not all(isfinite(n) and n > 0 for n in (radius, drift, max_step, max_age, patience))
                or not isfinite(deadline) or not set(allowed) <= {SURVEYED, INFERRED, GUESS}):
            raise ValueError('导航目标、路线或限制无效')
        if place.floor != GROUND or not place.units_per_px or not 0 < place.units_per_px < inf:
            raise ValueError('只支持已知比例的地面层')
        self.place, self.deadline, self.max_age, self.allowed = place, deadline, max_age, allowed
        self.scale = place.units_per_px/100
        self.radius, self.drift, self.max_step = (n*self.scale for n in (radius, drift, max_step))
        self.goals = tuple(map(self._metres, points))
        self.index = 0
        self.detour = Detour(self.goals[0], patience=patience)
        self.result = self.last = self.pose = None      # 结果；最后可信定位，map_px 和米
        self.lost = self.candidate = None               # 何时断开；恢复时等第二张核对的位置
        self.inside = 0                                 # 连续几张新画面在目标半径内
        self.start = self.step = None                   # 上一步从哪走、怎么走
        self.due, self.pushed = False, None             # 还没说按了多久；按过但还没核对的
        self.held = self.base = self.travelled = 0.     # 累计按住几秒；这一步从几秒开始；走了几米
        self.seen = -inf                                # 最后知道键还按着的时刻，之后拍的画面才是停下后的
        self.stalls = self.looks = 0
        self.refuted = -1                               # 哪一段已核实的路实际走不通
        self.path = []

    def _metres(self, p):
        return p[0]*self.scale, -p[1]*self.scale

    def _pixels(self, p):
        return p[0]/self.scale, -p[1]/self.scale

    def _end(self, status, reason):
        self.result = Result(status, reason, tuple(self.path), self.last)
        return self.result

    def _observe(self, now, fix, stop):
        """收下一张画面。返回可信的 (x, y, 方位)，还不可信时返回 None。可能写入 result。"""
        if self.result:
            pass
        elif stop:
            self._end(ABORTED, stop)
        elif now >= self.deadline:
            self._end(ABORTED, '超过时限')
        elif self.lost is not None and now-self.lost >= LOST_SECONDS:
            self._end(LOST, '定位丢失')
        elif fix and fix.position is not None and fix.place != self.place:
            self._end(ABORTED, '地图版本、区域或楼层不一致')
        if self.result:
            return None
        if (fix is None or fix.position is None or fix.heading is None
                or not all(map(isfinite, (*fix.position, fix.heading)))
                or not 0 <= now-fix.stamp <= self.max_age or self.last and fix.stamp <= self.last.stamp):
            self._unlock(now)
            self.candidate, self.inside = None, 0
            return None
        pose = (*self._metres(fix.position), fix.heading)
        if self.last and dist(pose[:2], self.pose[:2]) > min(5., 1.5+10*(fix.stamp-self.last.stamp)):
            self._end(LOST, '定位跳变')
            return None
        self.inside = self.inside+1 if dist(pose[:2], self.goals[-1]) <= self.radius else 0
        if self.last is None or self.lost is not None or fix.epoch != self.last.epoch:
            # 起步、断开或重新锁定后，两张不同的画面对得上才算数。
            self._unlock(now)
            old, self.candidate = self.candidate, (pose, fix)
            if (old is None or fix.stamp <= old[1].stamp or fix.epoch != old[1].epoch
                    or dist(old[0][:2], pose[:2]) > .85 or abs(wrap(pose[2]-old[0][2])) > 15):
                return None
            self.lost = self.candidate = None
        self.last, self.pose = fix, pose
        if not self.path or dist(self.path[-1], fix.position)*self.scale >= .5:
            self.path.append(tuple(fix.position))
        return pose

    def _unlock(self, now):
        """断开时忘掉上一步和位移记录，不沿旧方向走，也不把这段时间算成受阻。"""
        self.lost = now if self.lost is None else self.lost
        self.detour.way.rest()
        self.start, self.stalls = None, 0

    def _repeated(self, now, fix):
        """同一张画面又来一次，内容也没变，还没过期。不算断开，也不算新证据。"""
        seen = self.candidate[1] if self.candidate else self.last
        return bool(fix and fix == seen and 0 <= now-fix.stamp <= self.max_age)

    def _early(self, now, fix):
        """松键前拍的画面。不算断开，也不算证据，等下一张。过了 max_age 仍按断开处理。"""
        return bool(fix and fix.stamp <= self.seen and 0 <= now-fix.stamp <= self.max_age
                    and (fix.position is None or fix.place == self.place))

    def _moved(self, pose, pushed):
        """从上一步的起点，沿实际所按的方位走出多少米。"""
        moved = sum((p-q)*d for p, q, d in zip(pose, self.start, ahead(pushed)))
        if moved < -1.2:
            self._end(ABORTED, '移动方向与定位相反')
        return moved

    def watch(self, now: float, fix: Fix | None, pushed: float, *, stop: str = '') -> str | Result | None:
        """按住走时每张新画面调用一次。pushed 是实际按住的世界方位。None 可以继续按，其他都要先松键。"""
        start, before, way, span = self.start, self.pose, self.detour.way, 0.
        if start:       # 按住的时间照调用方的钟算，与画面新旧无关
            if not way.path:
                self.detour.blocked(before, pushed, self.held)
            span = max(0., now-self.seen)
            self.held, self.seen = self.held+span, self.seen+span
        # 两次来看或两张新画面隔得太久，都按断开处理。中间重复送来的旧画面不算新的。
        if span > self.max_age or start and fix and fix.stamp-self.last.stamp > self.max_age:
            fix = None
        new = self.result or stop or now >= self.deadline or not self._repeated(now, fix)
        pose = self._observe(now, fix, stop) if new else self.pose
        if new and pose and self.start:
            self._moved(pose, pushed)
        if not self.result and start and self.step.evidence == SURVEYED and SPEED*span > STRIDE*self.drift:
            self._end(ABORTED, '两次看画面隔得太久，不能在已核实的路上按住走')
        if self.result or pose is None or self.start is None:
            return self.result or LOOK
        here, late = pose[:2], min(now-self.last.stamp, self.held-self.base)    # 拍下后又走了几秒
        if new:
            self.travelled += dist(before[:2], here)
            end = self.goals[-1]
            if self.index == len(self.goals)-1 and dist(_foot(before[:2], here, end), end) <= self.radius:
                return LOOK     # 两张画面之间越过目标也先松键，到没到由 decide 核对
            shot = self.held-(now-self.last.stamp)      # 按键前拍的不算没走动
            if shot >= self.base and self.detour.blocked(pose, pushed, shot):
                self._refute()
                return LOOK
        # 走够长度就松。在已核实的路上照正常速度推到下一次来看时，那时到了下一段、接近边缘或走够了，现在就松。
        done = dist(here, self._metres(self.step.aim)) < .55
        if self.step.evidence == SURVEYED:
            late += span
            there = _from(here, pushed, SPEED*late)
            done = self._passed(there) or not self._on_road(there, .8)
        return LOOK if done or self.travelled+SPEED*late >= self.step.distance*self.scale else None

    def _on_road(self, here, part=1.):
        """是否在当前这段已核实的路上，离路不超过 drift 的 part 倍。"""
        return self.index > 0 and dist(_foot(*self.goals[self.index-1:self.index+1], here), here) <= part*self.drift

    def _passed(self, here):
        """能不能换到下一段。要到了路点附近，而且已经在下一段路上，免得在拐角处切出去。"""
        a, *b = self.goals[self.index:self.index+2]
        near = bool(b) and dist(here, a) <= self.drift
        return near and (not self.index or dist(_foot(a, *b, here), here) <= self.drift/2)

    def decide(self, now: float, fix: Fix | None, view: Callable | None = None, *,
               pressed: tuple | None = None, stop: str = '') -> Step | str | Result:
        """松键后调用。view() 返回同一张画面的 street_map 栅格或 None，需要时才读。

        pressed 只给短步走用：上一步实际按过的（世界方位，秒数），按完就传，画面不可信也传。没有按或用过 watch 时不传。
        stop 写明调用方要停下的原因，例如接管、遇敌、现场检查没通过。
        """
        if pressed and not (all(map(isfinite, pressed)) and pressed[1] > 0):
            raise ValueError('按键方位或秒数无效')
        if pressed and self.due:        # 按过就计时。画面不可信时留着，等可信的再判断有没有走动
            seconds = min(pressed[1], max(0., now-self.seen))
            self.due, self.pushed = False, (pressed[0], seconds)
            self.held, self.seen = self.held+seconds, self.seen+seconds
        if not self.result and not stop and now < self.deadline and (self._repeated(now, fix) or self._early(now, fix)):
            return LOOK
        way = self.detour.way
        pose = self._observe(now, fix, stop)
        if pose and way.path:       # 最后一张之后的位移分不清是按出来的还是滑的，连时间一起从记录里去掉
            dt, dx, dy, _ = (a-b for a, b in zip((self.held, *pose), way.path[-1]))
            way.path = [(t+dt, x+dx, y+dy, yaw) for t, x, y, yaw in way.path]
        if pose and self.start and self.pushed:     # 断开过的不能判断
            self._judge(pose, *self.pushed)
        self.start = None
        if self.result or pose is None:
            return self.result or LOOK
        here = pose[:2]
        while self._passed(here):
            self.index += 1
            self.detour.retarget(self.goals[self.index])
        if self.index == len(self.goals)-1 and self.inside:
            return self._end(ARRIVED, '连续两张新画面都在目标半径内') if self.inside >= 2 else LOOK

        goal, detour = self.goals[self.index], self.detour
        look = cache(view or (lambda: None))
        surveyed = self.refuted != self.index and self._on_road(here)
        detour.view = None if surveyed else look
        if surveyed:
            detour.intermediate = None      # 回到已核实的路上，不再走先前绕行的落点
        aim = detour.steer(pose, self.held)
        if aim is None:
            return self._end(BLOCKED, '多次换边仍无法接近')
        if detour.escape:       # 沿已核实的路按了很久也没靠近
            self._refute()
        surveyed = surveyed and aim == goal
        length = min(dist(here, aim), self.max_step)
        if surveyed:
            # 没有后斜向的键，按键最多偏 45 度。离路越远越往路中间瞄，整步走完仍在路上。
            off = dist(foot := _foot(self.goals[self.index-1], goal, here), here)
            lead = min(dist(foot, goal), max(self.drift-off, off))
            for part in (1., .5, 0.):       # 在路段两端可能走出去，就瞄得更近。瞄离路最近的一点总能留在路上
                aim = _from(foot, bearing(foot, goal), lead*part)
                length = min(dist(here, aim), self.max_step, STRIDE*self.drift)
                if all(self._on_road(_from(here, bearing(here, aim)+turn, length)) for turn in range(-45, 46, 15)):
                    break
            way.rest()          # 每步很短，接起来误差会越积越大，受阻只看有没有靠近
        aim_now = _from(here, bearing(here, aim), length)
        evidence = (SURVEYED if surveyed else INFERRED if self._inferred(look(), pose, aim_now) else GUESS)
        if evidence not in self.allowed:
            detour.updated = -inf
            self.looks += 1
            if view and self.looks <= LOOKS:
                return LOOK
            # 这一段就在附近撞过或靠不近，才叫受阻。只是看不清时不能记成此路不通。
            hit = detour.hurt and dist(detour.hurt, here) < NEAR
            return self._end(BLOCKED if hit else ABORTED, '受阻后没有可用的绕行依据' if hit else '前方没有获准的通行依据')
        self.looks = 0
        self.start, self.seen, self.base, self.travelled, self.due, self.pushed = pose, now, self.held, 0., True, None
        self.step = Step(bearing(here, aim) % 360, length/self.scale, self._pixels(aim_now), evidence)
        return self.step

    def _judge(self, pose, pushed, seconds):
        """短步走：连续几步都没沿所按方位走出去才算受阻。贴墙横滑也算没走动。"""
        moved = self._moved(pose, pushed)
        want = min(STALL_METRES, .5*self.step.distance*self.scale, .5*SPEED*seconds)
        self.stalls = self.stalls+1 if moved < want else 0
        if self.stalls >= STALLS:
            self.stalls = 0
            self._refute()
            self.detour.hit(pose, pushed)

    def _refute(self):
        """沿已核实的路走却撞上了，这一段不再当作可走。绕行时撞上别处不影响它。"""
        if self.step.evidence == SURVEYED:
            self.refuted = self.index

    def _inferred(self, grid, pose, aim):
        """从脚下到落点，小地图上每一格都标成街道，也不经过撞过的地方。近处的格子是补出来的，不是看到的。"""
        if grid is None:
            return False
        far, turn = dist(pose[:2], aim), radians(bearing(pose[:2], aim)-pose[2])
        end = far*sin(turn), far*cos(turn)
        if any(dist(_foot((0., 0.), end, p), p) < 1.5 for p in self.detour.way.obstacles(pose)):
            return False
        n = int(far/street_map.CELL*2)+1
        r = street_map.RADIUS
        cells = [(r-round(end[1]*i/n/street_map.CELL), r+round(end[0]*i/n/street_map.CELL)) for i in range(n+1)]
        return all(0 <= y <= 2*r and 0 <= x <= 2*r and grid[y, x] == street_map.FREE for y, x in cells)
