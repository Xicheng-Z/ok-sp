"""将三维规划交给现场跟随器。快照只产生建议，按键与交互条件仍由玩法独立核实。"""
from dataclasses import dataclass, replace
from math import dist

from src.daily_flow.modules.world_recovery import Decision, Event, Recovery
from .terrain_network import Passage, Scene, Terrain
from .terrain_walk import Node, _number


@dataclass(frozen=True)
class Guide:
    state: str
    walk: tuple[Node, ...] = ()
    action: Passage | None = None


WAIT = Guide('wait')
STOP = Guide('stop')
ARRIVED = Guide('arrived')


class Journey:
    """只跟随当前层的连续直段。遇到设施先停步，同一动作只提名一次，须有独立出口证据。"""

    def __init__(self, area: Terrain, goal: Node, *, deadline: float, permitted=frozenset(), max_nodes=50000,
                 pair_age=None):
        self.area, self.goal = area, goal
        self.walked = []
        self._coast = self._resume = None
        self._stable_glide = False
        self.generation = 0
        if not isinstance(permitted, (set, frozenset)):
            raise ValueError('设施许可须为编号集合')
        self.permitted = frozenset(permitted)
        if not _number(deadline):
            raise ValueError('三维寻路时限无效')
        self.deadline, self.limit = deadline, max_nodes
        self.recovery = Recovery(timeout=5.)
        self.pair_age = pair_age
        self.blocked = set()
        self.path = ()
        self.offered = ()
        self.pending = None
        self.anchor = self.previous = self.terminal = self._xy = None
        self.stamp = float('-inf')
        self.last_progress = None

    def continuous(self, stamp):
        """只有已确认的行进段可消除楼层歧义。恢复中的第一帧不能作为楼层依据。"""
        return (self.previous is not None and self.anchor is not None and self._resume is None
                and not self.pending and 0 < stamp-self.stamp <= .25)

    def _near_anchor(self, here, xy):
        node, point = self._resume
        if dist(point, xy)*self.area.cell > 90:
            return False
        if node == here:
            return True
        return (self.area.surfaces(*node[:2]) == (node,)
                and self.area.segment(node, here, point, xy, self.blocked, unique=True))

    def can_coast(self, node, point):
        return (not self.terminal and self.previous is not None and node in self.offered
                and self.area.segment(self.previous, node, self._xy, point, self.blocked))

    def coast(self, xyz, stamp, now):
        """只复核松手后的实际惯性位移，不推进任务、添加路线或签发下一次按键。"""
        if (self.terminal or self.pending or not self.previous or not self.path
                or not _number(stamp) or not _number(now) or not 0 <= now-stamp <= .32
                or now >= self.deadline or self.recovery.check(now) is not Decision.READY):
            return False
        self._stable_glide = False
        here = self.area.resolve(xyz)
        if not here or self.area.surfaces(*here[:2]) != (here,):
            return False
        xy = tuple((v-o)/self.area.cell for v, o in zip(xyz, self.area.origin))
        old, point, last = self._coast or (self.previous, self._xy, self.stamp)
        if (not 0 < stamp-last <= .72 or stamp-self.stamp > 1.6
                or dist(point, xy)*self.area.cell > 2*self.area.cell+1000*(stamp-last)
                or not self.area.segment(old, here, point, xy, self.blocked)):
            return False
        self._coast = here, xy, stamp
        return True

    def track_glide(self, world, stamp: float, now: float) -> bool:
        """从最近的实测支撑面逐帧延伸。断帧、换层歧义或封路都会使本段失效。"""
        self._stable_glide = False
        if (self.terminal or self.pending or not self.previous or not self.path
                or not _number(stamp) or not _number(now) or not 0 <= now-stamp <= .25
                or now >= self.deadline or self.recovery.check(now) is not Decision.READY):
            return False
        xy = self.area.cell_xy(world)
        old, point, last = self._coast or (self.previous, self._xy, self.stamp)
        if (not 0 < stamp-last <= .25 or stamp-self.stamp > 1.65
                or dist(point, xy)*self.area.cell > 2*self.area.cell+1000*(stamp-last)):
            return False
        here = self.area.glide_target(old, point, xy, self.blocked)
        if not here:
            return False
        self._stable_glide = (stamp-self.stamp >= 1.20 and self._coast is not None
                              and dist(point, xy)*self.area.cell <= 8.)
        self._coast = here, xy, stamp
        return True

    def _end(self, state):
        self.terminal = state
        return state

    def interrupt(self, event: Event, now: float) -> Guide:
        if self.terminal:
            return self.terminal
        if self.recovery.interrupt(event, now) is Decision.STOP or now >= self.deadline:
            return self._end(STOP)
        if event is Event.BLOCKED:
            if len(self.offered) < 2 or self.pending:
                return self._end(STOP)
            self.blocked.add(self.offered[:2])
            self.offered = self.offered[:1]
            self.path = ()
        if self.previous and self.anchor and not self.pending and self._resume is None:
            # 只保存中断前最后一次核实的落脚点。连续丢帧不能把候选位置变成新起点。
            self._resume = self._coast[:2] if self._coast else (self.previous, self._xy)
        self.previous = self._coast = None
        self._stable_glide = False
        self.last_progress = None
        return WAIT

    def replan_after_glide(self, goal: Node, now: float, *, tracked=False) -> Guide:
        """原步行目标改换附近站位。只从最后实测滑行点复位，不重置时限或封路记录。"""
        if (self.terminal or self.pending or not self._coast or len(self.path) != 1
                or self.path[0].action or self.area.surfaces(*goal[:2]) != (goal,)):
            return self._end(STOP)
        here, point, stamp = self._coast
        stable, self._stable_glide = self._stable_glide, False
        # 校准的短按约一米。没有移动、滑行异常或停稳帧过期时不再补按。
        if not 60 <= dist(point, self._xy)*self.area.cell <= 135 or not 0 <= now-stamp <= .32:
            return self._end(STOP)
        if tracked and (not stable or now-stamp > .25):
            return self._end(STOP)
        if self.area.surfaces(*here[:2]) != (here,):
            # 中间重叠列只允许从未断开的定位链延续，不能按丢帧后的普通站位处理。
            if not tracked or now >= self.deadline or self.recovery.check(now) is not Decision.READY:
                return self._end(STOP)
            self.previous, self._xy, self.stamp = self._coast
            self._coast = None
        elif self.interrupt(Event.LOST, now) == STOP:
            return STOP
        self.goal = goal
        self.path = self.offered = ()
        return WAIT

    def verify_stop(self, node: Node, now: float, remaining_cm: float) -> bool:
        """只把已观测的滑行终点作为待复核站位。保留封路、时限，重新取得两帧。"""
        if (self.terminal or self.pending or self._resume or not self._coast or not self.previous
                or len(self.path) != 1 or self.path[0].action or not _number(remaining_cm)
                or not _number(now) or now >= self.deadline or self.recovery.check(now) is not Decision.READY):
            return False
        here, point, stamp = self._coast
        if (here != node or self.area.surfaces(*here[:2]) != (here,) or not 0 <= now-stamp <= .32
                or not 0 < stamp-self.stamp <= 1.6 or dist(point, self._xy)*self.area.cell > remaining_cm):
            return False
        if self.interrupt(Event.LOST, now) != WAIT:
            return False
        self.goal = here
        self.path = self.offered = ()
        return True

    def survey(self):
        """导出本次观测的世界坐标边。只有来源为已核实实机轨迹时才能导入通行图。"""
        x, y = self.area.origin
        def world(p):
            return (x+p[0]*self.area.cell, y+p[1]*self.area.cell, p[2])
        return dict(scene=self.area.scene.resource, revision=self.area.scene.revision,
                    walks=[(world(a), world(b)) for a, b in self.walked], passages=[])

    def _line(self, path):
        # 步行建议最多两米，不能跨过折点。把中间每一格交给跟随器，禁止两端直连跨障。
        count = 2
        x, y, _ = path[0]
        dx, dy = path[1][0]-x, path[1][1]-y
        while count < len(path):
            u, v, _ = path[count]
            if (u-x, v-y) != (count*dx, count*dy) or dist((x, y), (u, v))*self.area.cell > 200:
                break
            count += 1
        return path[:count]

    def _continuation(self, here, walk):
        # 一帧可能跨过折点。离开和接回都要复核，每个途经格最多偏离同段路线一格。
        # 不在这里调用全图搜索。中断后、跨层、多解、穿墙、越过互动点均拒绝。
        a, b = walk[:2]
        dx, dy = here[0]-a[0], here[1]-a[1]
        if (not 1 <= max(abs(dx), abs(dy)) <= 3
                or dx*(b[0]-a[0])+dy*(b[1]-a[1]) <= 0):
            return None
        def adjacent(p, q):
            return (p, q) not in self.blocked and any(v == q for v, _ in self.area._edges(p))
        p = a
        steps = max(abs(dx), abs(dy))
        for i in range(1, steps+1):
            nodes = self.area.surfaces(a[0]+round(i*dx/steps), a[1]+round(i*dy/steps))
            if (len(nodes) != 1 or not adjacent(p, nodes[0])
                    or not any(nodes[0] == q or (dist(nodes[0][:2], q[:2]) == 1 and adjacent(nodes[0], q))
                               for q in walk[1:i+2])):
                return None
            p = nodes[0]
        if p != here:
            return None
        for index in range(min(len(walk)-1, steps+1), 0, -1):
            candidate = walk[index]
            if candidate == here or adjacent(here, candidate):
                tail = walk[index + int(candidate == here):]
                if here in tail:
                    return None
                return (here, *tail)
        return None

    def preview(self, here, walk=None):
        """只预演走到某格后余下的步行段，不改变行程、站位、恢复状态和实走记录。"""
        if (here is None or not self.path or self.pending or self.terminal or len(self.offered) < 2
                or self.previous != self.offered[0]):
            return None
        if walk is None:
            walk, line = self.path[0].walk, self.offered
        elif len(walk) < 2:
            return None
        else:
            line = self._line(walk)
        if here in line:
            return walk[line.index(here):]
        return self._continuation(here, walk)

    def _crossed_side(self, here, xy):
        # 只在实际观测上处理格边抖动。投影仍在前进，横向漂移不超过四分之一格。
        if (len(self.offered) < 2 or not self.previous or self.previous != self.offered[0]
                or self.area.surfaces(*here[:2]) != (here,)):
            return False
        a, b = self.offered[:2]
        dx, dy = b[0]-a[0], b[1]-a[1]
        if (abs(dx)+abs(dy) != 1 or a[2] != here[2] or b[2] != a[2]
                or dist(here[:2], a[:2]) != 1 or dx*(here[0]-a[0])+dy*(here[1]-a[1]) != 0):
            return False
        u, v = xy[0]-self._xy[0], xy[1]-self._xy[1]
        along, across = dx*u+dy*v, abs(dx*v-dy*u)
        return (across <= .25 and along > across and (here, b) not in self.blocked
                and any(n == b for n, _ in self.area._edges(here)))

    def _rejoin(self, here, xy):
        walk = self.preview(here)
        if walk is None and self._crossed_side(here, xy) and here not in self.path[0].walk[1:]:
            walk = (here, *self.path[0].walk[1:])
        if walk is None:
            return False
        self.generation += 1
        self.path = (replace(self.path[0], walk=walk), *self.path[1:])
        return True

    def observe(self, scene: Scene, xyz, stamp: float, now: float, *, exit_id=None, correct=False,
                near_goal=False, settled=False) -> Guide:
        """xyz 为当帧独立核实的世界位置，单位厘米。时间为同一单调时钟。

        exit_id 仅在现场确认对应设施的出口后提供。缺少高度、旧画面、交互动画均不推进。
        """
        if self.terminal:
            return self.terminal
        if (self.recovery.check(now) is Decision.STOP or now >= self.deadline or scene != self.area.scene
                or not _number(stamp) or stamp > now):
            return self._end(STOP)
        if stamp <= self.stamp or now-stamp > .5:
            return self.interrupt(Event.LOST, now)
        gap = stamp-self.stamp
        self.stamp = stamp
        here = self.area.resolve(xyz, tolerance=self.area.body.step)
        if here is None:
            return self.interrupt(Event.LOST, now)
        xy = tuple((v-o)/self.area.cell for v, o in zip(xyz, self.area.origin))
        coast, self._coast = self._coast, None
        if coast:
            last, point, seen = coast
            if (not settled or not correct or not 0 < stamp-seen <= .5 or gap > 1.6
                    or not self.area.segment(last, here, point, xy, self.blocked)):
                return self._end(STOP)
        elif (correct and self.previous and not self.pending and self.previous != here
                and not self.area.segment(self.previous, here, self._xy, xy, self.blocked)):
            return self._end(STOP)
        if self.pending is not None:
            if exit_id is None:
                return self.interrupt(Event.LOST, now)
            if self.pending.name != exit_id or here != self.pending.exit:
                return self._end(STOP)
        elif exit_id is not None:
            return self._end(STOP)
        elif self._resume is not None:
            if not self._near_anchor(here, xy):
                return self._end(STOP)
        elif self.offered and here not in self.offered:
            # 松手停稳后可能在终点侧面一格。上面已验实际位移的整条线段；
            # 还须存在通向终点的直接步行边，之后仍等两帧确认，不靠迟到帧继续走。
            if (settled and correct and near_goal and self.previous and self.path
                    and len(self.path[0].walk) <= (16 if coast else 11)
                    and len(self.path) == 1 and not self.path[0].action and gap <= 1.6
                    and self.area.surfaces(*here[:2]) == (here,)
                    and (here, self.goal) not in self.blocked
                    and (here == self.goal or any(p == self.goal for p, _ in self.area._edges(here)))):
                final = (here,) if here == self.goal else (here, self.goal)
                self.path = (replace(self.path[0], walk=final),)
                self.generation += 1
            elif not correct or gap > .25 or not self._rejoin(here, xy):
                return self._end(STOP)
        if self.pending is None and self._resume is None and self.previous is not None and here != self.previous:
            x, y, z = self.previous
            dx, dy = (here[0]-x)*self.area.cell, (here[1]-y)*self.area.cell
            if dist((0., 0., z), (dx, dy, here[2])) > 2*self.area.cell + 1000*gap:
                return self._end(STOP)
            # 仅收录两张相邻新帧实际看到的单边。不补全穿越、断帧、设施和重规划之间的空白。
            if (gap <= .25 and len(self.offered) > 1 and self.previous == self.offered[0]
                    and here == self.offered[1]):
                self.walked.append((self.previous, here))
        stable = here == self.previous
        self.previous, self._xy = here, xy
        if self.recovery.check(now) is not Decision.READY:
            decision = self.recovery.observe(stamp, now, stable=stable, pair_age=self.pair_age)
            if decision is not Decision.READY:
                return self._end(STOP) if decision is Decision.STOP else WAIT
        if self._resume is not None:
            self._resume = None
            if here != self.anchor:
                self.path = self.offered = ()
        if self.pending is not None:
            self.path = self.path[1:]
            self.pending = None
        if not self.path:
            self.generation += 1
            self.path = self.area.plan(here, {self.goal}, max_nodes=self.limit, permitted=self.permitted,
                                       blocked=self.blocked)
        if not self.path:
            return self._end(STOP)
        stage = self.path[0]
        if here != self.anchor or self.last_progress is None:
            self.last_progress = now
            self.anchor = here
        if here != stage.walk[0]:
            index = stage.walk.index(here)
            stage = replace(stage, walk=stage.walk[index:])
            self.path = (stage, *self.path[1:])
        if (near_goal and len(stage.walk) == 2 and not stage.action and stage.walk[1] == self.goal):
            # 仅允许在最后一条已核实步行边上、玩法确认进入交互范围后提前停步。
            self.offered = stage.walk
            return self._end(ARRIVED) if stable else WAIT
        if len(stage.walk) > 1:
            if now-self.last_progress >= 2.:
                return self.interrupt(Event.BLOCKED, now)
            self.offered = self._line(stage.walk)
            return Guide('walk', self.offered)
        self.offered = (here,)
        if not stable:
            return WAIT
        if stage.action is None:
            return self._end(ARRIVED)
        self.pending = stage.action
        self.previous = None
        self.recovery.interrupt(Event.LOST, now)
        return Guide('passage', action=self.pending)
