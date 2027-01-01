"""把自动采集的二维定位接到本机主世界步行图。这里不执行传送、跳跃或设施交互。"""
from math import dist, isfinite
from time import sleep

from src.daily_flow.modules.harvest_locate import facing
from src.daily_flow.modules.material_walk import DIRECTIONS, wrap
from src.daily_flow.modules.terrain_align import Alignment
from src.daily_flow.modules.terrain_journey import Journey
from src.daily_flow.modules.terrain_steer import Steering
from src.daily_flow.modules.world_nav import bearing
from src.daily_flow.modules.world_recovery import Event
from src.daily_flow.modules.world_tracking import MAX_MOVING_AGE


class GroundLeg:
    """起步和中断后要求唯一支撑层。多层区只接受从上一帧沿已检查直段的连续推进。"""

    def __init__(self, grid, area, endpoint, z, limit, *, target=None):
        self.grid, self.area = grid, area
        self.unit = grid.units_per_px/100.
        self.goal = area.resolve((*grid.map_to_world(*endpoint), z), tolerance=area.body.step)
        self.approach = None
        if target is not None and self.goal:
            u, v = target['u'], target['v']
            world = grid.map_to_world(u, v)
            anchor = area.resolve((*world, target.get('z')), tolerance=area.body.step)
            if anchor is None:
                self.goal = None
            elif anchor != self.goal or len(area.surfaces(*anchor[:2])) > 1:
                self.approach = (u*self.unit, -v*self.unit), anchor, area.cell_xy(world)
                if not area.approach_clear(self.goal, self.goal[:2], anchor, self.approach[2]):
                    self.goal = None
        self.station = self.goal
        self.limit = limit
        self._receipt = None
        self.arrived = False
        self.landing = None
        self.observed = ()

    def metres(self, node):
        x, y = self.area.origin
        u, v = self.grid.world_to_map(x+node[0]*self.area.cell, y+node[1]*self.area.cell)
        return u*self.unit, -v*self.unit

    def _surface(self, uv, continuous=()):
        x, y = self.grid.map_to_world(*uv)
        ox, oy = self.area.origin
        nodes = self.area.surfaces(round((x-ox)/self.area.cell), round((y-oy)/self.area.cell))
        if len(nodes) > 1 and continuous:
            nodes = tuple(n for n in nodes if n in continuous)
        if len(nodes) != 1:
            return None
        return x, y, nodes[0][2]

    def _node_at(self, point, continuous):
        xyz = self._surface((point[0]/self.unit, -point[1]/self.unit), continuous)
        return self.area.resolve(xyz) if xyz else None

    def confirmed(self, uv):
        # 外层松键后重新定位。独立测不到楼层时不能只凭 XY 记为到达。
        xyz = self._surface(uv)
        if not self.arrived or xyz is None or self._receipt is None:
            return False
        node = self.area.resolve(xyz)
        last, target, radius, blocked = self._receipt
        now = uv[0]*self.unit, -uv[1]*self.unit
        if not node or dist(now, target) > radius+1e-6:
            return False
        if self.approach:
            _, anchor, dest = self.approach
            if (dist(now, self.metres(self.station)) > .25
                    or not self.area.approach_clear(node, self.area.cell_xy(xyz), anchor, dest, blocked)):
                return False
        if node == self.landing:
            return True
        # 20 厘米格边附近，毫米级定位抖动也可能改变格号。只复核同高、无阻挡的直接邻格。
        if (dist(now, last) > .03 or dist(now, self.metres(self.station)) > .25 or node[2] != self.landing[2]
                or self.area.surfaces(*self.landing[:2]) != (self.landing,)):
            return False
        def adjacent(a, b):
            return a == b or ((a, b) not in blocked and any(q == b for q, _ in self.area._edges(a)))
        return adjacent(self.landing, node) and adjacent(node, self.station)

    def follow(self, tracking, native, guard, target, radius, display=None, *, pause=None, turn=None):
        self.arrived = False
        self.landing = None
        self.observed = ()
        self._receipt = None
        if (not tracking or not self.goal or not isfinite(self.limit) or self.limit <= 0
                or (self.approach and dist(target, self.approach[0]) > 1e-6)
                or dist(self.metres(self.goal), target) > radius+1e-6):
            return False
        self.station = self.goal
        clock = tracking.clock
        alignment = Alignment(turn)
        visits = {}
        observed = []
        steering = Steering(self.metres, self._node_at, unique_stop=self.approach is not None)
        releasing = settled = False
        journey = Journey(self.area, self.goal, deadline=clock()+240., pair_age=MAX_MOVING_AGE)
        budget = self.limit
        previous = checked_path = None
        finished = False
        finish_step = False
        next_station = last_press = None
        local_steps = 0
        crossing = False
        final_fix = None
        verifying_stop = False
        correction_yaw = None
        may_align = True
        stance = None

        def read(held=None):
            nonlocal previous, budget, checked_path, finished, releasing, settled
            nonlocal next_station, final_fix, finish_step, stance
            next_station = None
            guard()
            begin = clock()
            pose = tracking.read(guard, bool(held))
            guard()
            now = clock()
            prior, stance = stance, None
            reverse = None
            uncertain = False
            if not alignment.observe(pose, tracking, self._node_at):
                finished = True
                return None
            if final_fix is not None:
                # 补步后镜头还会回正。迟到的滑行只允许同层小幅偏移，最后两帧须已停稳。
                origin, first, height = final_fix
                if (pose is None or not tracking.fresh() or len(pose) != 3 or not all(map(isfinite, pose))
                        or dist(origin, pose[:2]) > (.04 if verifying_stop or correction_yaw is not None else .15)
                        or (correction_yaw is not None and abs(wrap(pose[2]-correction_yaw)) > 3.)
                        or (first and dist(first, pose[:2]) > .03)):
                    finished = True
                    return None
                node = self._node_at(pose[:2], ())
                if not node or node[2] != height:
                    finished = True
                    return None
                final_fix = origin, pose[:2], height
            transferred = crossing and journey.previous and len(self.area.surfaces(*journey.previous[:2])) > 1
            if transferred and (pose is None or not tracking.fresh() or not journey.continuous(tracking.stamp)):
                finished = True
                return None
            if pose is None or not tracking.fresh():
                guide = journey.interrupt(tracking.event if pose is None else Event.LOST, now)
            else:
                if len(pose) != 3 or not all(map(isfinite, pose)):
                    raise RuntimeError('三维跟随定位无效')
                if not held and not pulses:
                    uncertain = hasattr(tracking, 'frame')
                    angle = facing(getattr(tracking, 'frame', None))
                    if angle is not None:
                        stance = pose, angle, tracking.stamp
                        if (prior and 0 < tracking.stamp-prior[2] <= .25 and now-prior[2] <= MAX_MOVING_AGE
                                and dist(pose[:2], prior[0][:2]) <= .04 and abs(wrap(angle-prior[1])) <= 3.
                                and abs(wrap(pose[2]-prior[0][2])) <= 1.):
                            uncertain = False
                            if abs(abs(angle)-90) <= 15.:
                                reverse = 'd' if angle < 0 else 'a'
                linked = journey.continuous(tracking.stamp)
                xy = pose[0]/self.unit, -pose[1]/self.unit
                offered = journey.offered
                if crossing and linked and not offered:
                    offered = (journey.previous,)
                xyz = self._surface(xy, offered if linked else ())
                if transferred and (not xyz or self.area.resolve(xyz) != journey.previous):
                    finished = True
                    return None
                close = dist(pose[:2], target) <= radius+1e-6 and dist(pose[:2], self.metres(journey.goal)) <= .25
                count = len(journey.walked)
                guide = journey.observe(self.area.scene, xyz, tracking.stamp, now, correct=bool(held) or releasing,
                                        near_goal=close, settled=settled)
                if held or releasing:
                    observed.extend(journey.walked[count:])
            after_stop = settled
            releasing, settled = bool(held), False
            if alignment.pending and guide.state != 'wait':
                finished = True
                return None
            if guide.state == 'wait':
                steering.reset()
                return None
            if guide.state != 'walk':
                self.arrived = guide.state == 'arrived' and dist(pose[:2], target) <= radius+1e-6
                if self.arrived:
                    self.landing = journey.previous
                    self._receipt = (pose[:2], target, radius, frozenset(journey.blocked))
                    self.observed = tuple(observed)
                finished = True
                return None
            correcting = correction_yaw is not None
            if verifying_stop or (correcting and pulses):
                # 新定位离开了候选落点。复核不授权再追一段。
                finished = True
                return None
            if after_stop and steering.pulse is None and dist(pose[:2], self.metres(self.goal)) < .9:
                # 长按松开后实测一次短按仍能滑行约一米。余量不足时不能立即再按一次。
                finished = True
                return None
            start = guide.walk[0]
            if previous is not None:
                budget -= dist(self.metres(previous), self.metres(start))
            if start != previous:
                visits[start] = visits.get(start, 0)+1
                if visits[start] > 3:
                    finished = True
                    return None
            previous = start
            # 每次重规划都重新核对剩余实走预算。禁止由设施动作或超长绕行替代原采集段。
            revision = journey.generation
            if checked_path != revision:
                path = journey.path[0]
                if len(journey.path) != 1 or path.action is not None:
                    finished = True
                    return None
                points = tuple(map(self.metres, path.walk))
                if sum(map(dist, points, points[1:])) > budget+1e-6:
                    finished = True
                    return None
                checked_path = revision
                if display and not held:
                    display(points, points[-1], False)
            if last_press is not None and not .60 <= dist(last_press, pose[:2]) <= 1.35:
                # 滑行中断时可能没有第三张取样，仍须用新定位证明上次按键已有预期位移。
                finished = True
                return None
            if (may_align and not held and not self.approach and not finish_step
                    and not pulses and .92 <= dist(pose[:2], target) <= 1.34):
                # 近端直接按实测位置到目标的方向选最后一步。不能再用路线首格改写方向。
                finish_step = True
            step = None
            another = not local_steps and not correcting
            through = crossing
            turning = bool(alignment.count and not pulses)
            if self.approach and not held and not finish_step and local_steps < 2 and pulses == local_steps:
                step = steering.station_step(journey, pose, self.approach, radius, budget,
                                             another=another, through=through, turning=turning)
                if not step and not through:
                    through = True
                    step = steering.station_step(journey, pose, self.approach, radius, budget,
                                                 another=another, through=True, turning=turning)
            reversal = None
            if (not self.approach and not finish_step and may_align and not alignment.count
                    and (reverse or uncertain) and dist(pose[:2], self.metres(self.goal)) <= 2.30):
                heading = wrap(bearing(pose[:2], self.metres(self.goal))-pose[2])
                side = 'd' if heading > 0 else 'a'
                if abs(abs(heading)-90) <= 15. and (uncertain or side == reverse):
                    if reverse:
                        reversal = steering.reverse_step(journey, pose, reverse, target, radius, budget)
                    if not reversal:
                        # 近距离反向起步未通过检查时，不能退回长按同一个方向。
                        finished = True
                        return None
            if reversal:
                keys, finish_step = reversal, True
            elif step:
                keys, station = step
                next_station = station, pose[:2], through
                steering.pulse = .05
            elif local_steps or correcting:
                finished = True
                return None
            elif finish_step:
                keys = None if pulses or budget < 1.30 else steering.finish(journey, pose, target, radius)
            elif alignment.count:
                keys = None
            else:
                keys = steering.choose(journey, pose, tracking.stamp, now, begin, held, target, radius)
            if not keys and not held and may_align and not pulses and (finish_step or self.approach):
                delta = None
                if turn:
                    delta = steering.align_angle(journey, pose, target, radius, self.approach,
                                                 budget, finish=finish_step, guard=guard)
                if not delta and self.approach and not finish_step and budget >= 2.60:
                    # 正常直达和转向均无解时，才考虑先过桥底再从另一侧离开重叠区。
                    step = steering.station_step(journey, pose, self.approach, radius, budget, another=True,
                                                 through=True, turning=turning, via_exit=True)
                    if step:
                        keys, station = step
                        next_station = station, pose[:2], True
                        steering.pulse = .05
                    elif turn:
                        delta = steering.align_angle(journey, pose, target, radius, self.approach,
                                                     budget, finish=False, guard=guard, via_exit=True)
                if delta and alignment.adjust(journey, pose, delta, tracking, guard, pause or sleep):
                    return None
            if not keys:
                if not held:
                    finished = True
                elif steering.braking.release is not None:
                    # 核对停止、接管和位姿时效。不能在等待提前松键时再切方向。
                    while True:
                        guard()
                        left = steering.braking.release-clock()
                        if left <= 0 or not tracking.fresh():
                            break
                        (pause or sleep)(min(.005, left))
                return None
            if steering.pulse and not reversal and (keys == reverse or (uncertain and keys in ('a', 'd'))):
                # 不能把预计约一米的短按用于已核实的反向起步。
                finished = True
                return None
            if (alignment.count and not pulses
                    and not steering.turn_clear(journey, pose[:2], pose[2]+DIRECTIONS[keys], budget)):
                finished = True
                return None
            guard()
            if not tracking.fresh():
                journey.interrupt(Event.LOST, clock())
                return None
            return keys, ()

        def steer(held):
            if clock()-started >= 8. or not tracking.fresh():
                journey.interrupt(Event.LOST, clock())
                return None
            return read(held)

        pulses = 0
        while not finished:
            move = read()
            if move:
                may_align = False
                started = clock()
                station = None
                if next_station:
                    station, last_press, crossing = next_station
                    local_steps += 1
                    final_fix = None
                if steering.pulse is None:
                    steering.braking.pressed = started
                    if hasattr(native, 'run_route_action'):
                        native.run_route_action(*move, guard, steer)
                    else:
                        # 不支持连续行走的驱动不能退回盲按或改用其他窗口。
                        return False
                    # 松手前已决定只留一次短步。即使滑行期间丢帧也不能重新长按。
                    finish_step = steering.braking.split
                    if not steering.braking.late or finished or not releasing or journey.previous is None:
                        continue
                else:
                    if pulses >= 8:
                        return False
                    pulses += 1
                    def pulse_guard():
                        guard()
                        if not tracking.fresh():
                            raise RuntimeError('三维短步取位过期，已停止')
                    native.run(tuple(move[0]), steering.pulse, pulse_guard, lambda: False)
                releasing = True
                # 短按后约 0.8 秒仍可能有跨格滑行。重叠区加密观测，保留末两帧停稳复核。
                released = clock()
                offsets = (.06, .21, .36, .51, .66, .81, .96, 1.11, 1.20, 1.30) if crossing else (.36, .76, 1.20)
                for offset in offsets:
                    for _ in range(14):
                        guard()
                        left = released+offset-clock()
                        if left <= 0:
                            break
                        (pause or sleep)(min(.04, left))
                    else:
                        return False
                    sample = tracking.read(guard, False)
                    guard()
                    if sample is None or not tracking.fresh():
                        journey.interrupt(tracking.event if sample is None else Event.LOST, clock())
                        if crossing or (finish_step and pulses):
                            return False
                        releasing = False
                        break
                    if len(sample) != 3 or not all(map(isfinite, sample)):
                        return False
                    if crossing:
                        world = self.grid.map_to_world(sample[0]/self.unit, -sample[1]/self.unit)
                        if not journey.track_glide(world, tracking.stamp, clock()):
                            return False
                        continue
                    xyz = self._surface((sample[0]/self.unit, -sample[1]/self.unit))
                    if not xyz or not journey.coast(xyz, tracking.stamp, clock()):
                        return False
                else:
                    if station:
                        releasing = False
                        if journey.replan_after_glide(station, clock(), tracked=crossing).state == 'stop':
                            return False
                        self.station = station
                    elif finish_step and not crossing:
                        # 长按后先核实补步起点。最后一次短按后等镜头回正，再核实最终站位。
                        if pulses:
                            final_fix = sample[:2], None, xyz[2]
                            for _ in range(16):
                                guard()
                                (pause or sleep)(.04)
                        may_align = not pulses
                        releasing = False
                        journey.interrupt(Event.LOST, clock())
                    elif self.approach and not crossing:
                        actual = self._coast_station(journey, sample[:2], xyz, target, radius, budget, clock())
                        if actual:
                            self.station = actual
                            verifying_stop = True
                        elif (not pulses and correction_yaw is None and self.area.resolve(xyz) not in journey.offered
                              and radius < dist(sample[:2], target) <= radius+1.13
                              and budget >= 1.30+dist(self.metres(previous), sample[:2])):
                            # 长按在原直段外停下。原位双帧重新规划，只允许一次经检查可到站的短步。
                            if journey.replan_after_glide(self.station, clock()).state == 'stop':
                                return False
                            correction_yaw = sample[2]
                        else:
                            settled = True
                            continue
                        final_fix = sample[:2], None, xyz[2]
                        releasing = False
                    else:
                        settled = True
            elif not finished:
                (pause or sleep)(.045)
        if not self.arrived:
            return False
        verified = False
        try:
            verified = self._settle_cell(tracking, guard, journey.deadline, pause or sleep)
            return verified
        finally:
            if not verified:
                self.arrived = False
                self.landing = self._receipt = None
                self.observed = ()

    def _coast_station(self, journey, point, xyz, target, radius, budget, now):
        """已滑入交互范围时，实测站位和格心都须可达同一目标。全程不追加输入。"""
        if dist(point, target) > radius or dist(point, self.metres(journey.goal)) <= .25:
            return None
        _, anchor, dest = self.approach
        node = self.area.resolve(xyz)
        if (not node or dist(self.metres(node), target) > radius
                or not self.area.approach_clear(node, node[:2], anchor, dest, journey.blocked)
                or not self.area.approach_clear(node, self.area.cell_xy(xyz), anchor, dest, journey.blocked)
                or not journey.verify_stop(node, now, budget*100)):
            return None
        return node

    def _settle_cell(self, tracking, guard, deadline, pause):
        """仅格边加采。两帧落在同一格也可能只是噪声，不能直接给历史记录签发落脚格。"""
        point, target, radius, blocked = self._receipt
        half = self.area.cell/200.

        def margin(p, node):
            return half-max(abs(x-y) for x, y in zip(p, self.metres(node)))

        if margin(point, self.landing) >= .02-1e-6:
            return True
        samples = [point]
        stamp = tracking.stamp
        end = min(deadline, tracking.clock()+1.25)
        for _ in range(16):
            guard()
            if tracking.clock()+.025 >= end:
                return False
            pause(.025)
            guard()
            fix = tracking.read(guard, False)
            guard()
            if (fix is None or len(fix) != 3 or not all(map(isfinite, fix)) or not tracking.fresh()
                    or tracking.clock() >= end or not 0 < tracking.stamp-stamp <= MAX_MOVING_AGE
                    or dist(fix[:2], point) > .04 or not self.confirmed((fix[0]/self.unit, -fix[1]/self.unit))):
                return False
            stamp = tracking.stamp
            samples.append(fix[:2])
            # 读数完全相同时只沿用原格。重叠目标必须等完整的七次读数，踩线仍不确认。
            if len(samples) == (7 if self.approach else 3) and all(p == point for p in samples):
                return margin(point, self.landing) > 1e-6
            if len(samples) < 7:
                continue
            # 逐轴取 ±1.5 厘米抖动范围的交集。仅跨格时继续加采，保留之前的全部证据。
            limits = tuple((max(a)-.015, min(a)+.015) for a in zip(*samples))
            if any(lo > hi for lo, hi in limits):
                return False
            center = tuple((lo+hi)/2 for lo, hi in limits)
            node = self._node_at(center, ())
            if not node or not self.confirmed((center[0]/self.unit, -center[1]/self.unit)):
                return False
            if all(mid-half < lo <= hi < mid+half for (lo, hi), mid in zip(limits, self.metres(node))):
                self.landing = node
                self._receipt = center, target, radius, blocked
                return True
        return False
