"""本地三维路线延迟测试。只执行模拟驱动，网格高度不传给控制器。"""
import argparse
from dataclasses import asdict, dataclass
import json
from math import ceil, cos, dist, isfinite, radians, sin
from pathlib import Path
from random import Random

from src.daily_flow.modules.exploration import pack
from src.daily_flow.modules.harvest_terrain import GroundLeg
from src.daily_flow.modules.material_walk import DIRECTIONS
from src.daily_flow.modules.terrain_store import read_regions
from src.daily_flow.modules.world_recovery import Event


@dataclass(frozen=True)
class Result:
    arrived: bool
    clean: bool
    holds: int
    collisions: int
    frames: int
    seconds: float
    gap_m: float


class Simulation:
    """独立按键积分。反馈只含取帧时的 XY 和镜头方向，交付时按键可能已多走一段。"""

    def __init__(self, leg, start, yaw, delay, *, speed=4., jitter=0., noise=0., seed=0, reaction=0., coast=0.,
                 ramp=0., turn_per_m=0.):
        if (not all(map(isfinite, (yaw, delay, speed, jitter, noise, reaction, coast, ramp, turn_per_m)))
                or not 0 <= ramp <= 3. or abs(turn_per_m) > 90
                or not 0 <= reaction <= .5 or not 0 <= coast <= .8 or not 0 < speed <= 10
                or not .005 <= delay <= .5 or not 0 <= jitter < delay or not 0 <= noise <= 1):
            raise ValueError('模拟参数无效')
        self.leg, self.here, self.yaw = leg, start, yaw
        self.point = leg.metres(start)
        self.delay, self.jitter, self.noise, self.speed = delay, jitter, noise, speed
        self.random = Random(seed)
        self.holds = self.collisions = self.frames = 0
        self.held = self.stamp = None
        self.event = Event.LOST
        self.now = 0.
        self.reaction, self.coast = reaction, coast
        self.command = self.moving = None
        self.queue = []
        self.ramp, self.turn_per_m = ramp, turn_per_m
        self.started = self.released = None

    def clock(self):
        return self.now

    def fresh(self):
        return self.stamp is not None and self.now-self.stamp < .32

    def advance(self, duration):
        # 延迟的是角色对输入的响应。画面匹配延迟由 read 独立推进，不把两者算成同一次等待。
        if self.held != self.command:
            self.command = self.held
            if self.held:
                self.queue = [(t, k) for t, k in self.queue if k]
            self.queue.append((self.now+self.reaction+(0. if self.held or self.ramp else self.coast), self.held))
        until = self.now+duration
        while self.queue and self.queue[0][0] <= until:
            at, key = self.queue.pop(0)
            self._travel(at-self.now)
            self.now = at
            if self.ramp and not key and self.moving and self.coast:
                self.released = at
            else:
                if key and (not self.moving or self.released is not None):
                    self.started = at
                self.moving, self.released = key, None
        self._travel(until-self.now)
        self.now = until

    def _length(self, t):
        # 加速至巡航速度。松手时以三次曲线从当时速度过渡到静止，总滑行距离为 speed*coast。
        # 这是可调的压力测试条件，不将模拟参数或真实位置交给跟随器。
        if self.released is not None:
            u = min(1., (t-self.released)/(2*self.coast))
            ratio = min(1., (self.released-self.started)/self.ramp)
            return self.speed*self.coast*(u*u*(3-2*u)+2*ratio*u*(1-u)**2)
        dt = t-self.started
        return self.speed*(dt-self.ramp/2 if dt >= self.ramp else dt*dt/(2*self.ramp))

    def _travel(self, duration):
        if not self.moving or duration <= 0:
            return
        area = self.leg.area
        distance = self._length(self.now+duration)-self._length(self.now) if self.ramp else self.speed*duration
        if distance <= 0:
            return
        steps = max(1, ceil(distance/.02))
        turn = self.turn_per_m*distance/steps
        heading = radians(self.yaw+DIRECTIONS[self.moving]+turn/2)
        dx, dy = sin(heading)*distance/steps, cos(heading)*distance/steps
        for _ in range(steps):
            if turn:
                heading = radians(self.yaw+DIRECTIONS[self.moving]+turn/2)
                dx, dy = sin(heading)*distance/steps, cos(heading)*distance/steps
            x, y = self.point
            nx, ny = x+dx, y+dy
            cx, cy = self.leg.metres(self.here)
            # 按绝对格心换算，走过格边后必须存在唯一相邻步行边，不允许穿角、飞跨或换层。
            i = self.here[0]+round((nx-cx)*100/area.cell)
            j = self.here[1]-round((ny-cy)*100/area.cell)
            if (i, j) != self.here[:2]:
                choices = [p for p, _ in area._edges(self.here) if p[:2] == (i, j)]
                if len(choices) != 1:
                    self.collisions += 1
                    return
                self.here = choices[0]
            self.point = nx, ny
            if turn:
                self.yaw = (self.yaw+turn) % 360.

    def read(self, guard, held):
        guard()
        if held != bool(self.held):
            raise AssertionError('采样时按键状态不一致')
        self.frames += 1
        self.stamp = self.now
        x, y = self.point
        self.advance(self.delay+self.random.uniform(-self.jitter, self.jitter))
        return x+self.random.uniform(-self.noise, self.noise), y+self.random.uniform(-self.noise, self.noise), self.yaw

    def run_route_action(self, step, extra, guard, steer):
        self.holds += 1
        start = self.now
        try:
            while step:
                if extra or self.now-start > 11.:
                    raise AssertionError('模拟出现非步行动作或连续按键超时')
                guard()
                self.held = step
                self.advance(.008)
                step, extra = steer(step) or (None, ())
        finally:
            self.held = None

    def run(self, keys, seconds, guard, release_when):
        if not 0 < seconds <= .065:
            raise AssertionError('转角短步超出上限')
        self.holds += 1
        self.held = ''.join(keys)
        try:
            guard()
            if not release_when():
                self.advance(seconds)
        finally:
            self.held = None

    def simulate(self):
        leg = self.leg
        if self.here not in leg.area.surfaces(*self.here[:2]) or leg.goal is None:
            raise ValueError('缺少起点或终点支撑')
        target = leg.metres(leg.goal)
        def guard():
            if self.now > 242.:
                raise RuntimeError('模拟超时')
        done = leg.follow(self, self, guard, target, .5, pause=self.advance)
        self.advance(self.reaction+self.coast*(2 if self.ramp else 1))
        after = self.read(guard, False)
        reached = (done and after is not None and self.here == leg.landing and dist(self.point, target) <= .5
                   and leg.confirmed((after[0]/leg.unit, -after[1]/leg.unit)))
        return Result(reached, reached and not self.collisions, self.holds, self.collisions,
                      self.frames, round(self.now, 3), round(dist(self.point, target), 3))


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('map', type=Path)
    parser.add_argument('cache', type=Path)
    for key in ('start', 'goal'):
        parser.add_argument('--'+key, nargs=3, type=float, required=True, metavar=('X', 'Y', 'Z'))
    parser.add_argument('--yaw', type=float, nargs='+', required=True)
    parser.add_argument('--ms', type=float, nargs='+', default=[50, 80, 100, 120])
    parser.add_argument('--speed', type=float, default=4.)
    parser.add_argument('--jitter-ms', type=float, default=0.)
    parser.add_argument('--noise-m', type=float, default=0.)
    parser.add_argument('--reaction-ms', type=float, default=0., help='方向指令到画面出现位移的延迟')
    parser.add_argument('--coast-ms', type=float, default=0., help='松键后惯性折合的匀速时间')
    parser.add_argument('--ramp-ms', type=float, default=0., help='从静止匀加速到巡航速度的时间，零保留匀速模型')
    parser.add_argument('--turn-per-m', type=float, default=0., help='随移动产生的镜头漂移，度/米')
    parser.add_argument('--seed', type=int, default=0, help='每个朝向按顺序递增随机种子')
    parser.add_argument('--limit-m', type=float, default=35.)
    args = parser.parse_args()
    data = pack.load_pack(args.map, expected_version=None)
    regions = read_regions(args.cache, data, pack.load_ground(data))
    start, goal = (data.grid.world_to_map(*p[:2]) for p in (args.start, args.goal))
    area = regions and regions.select(start, goal)
    if area is None:
        parser.error('缓存没有覆盖该路线')
    here = area.resolve(args.start, tolerance=area.body.step)
    if here is None:
        parser.error('起点高度无效')
    for delay in args.ms:
        for i, yaw in enumerate(args.yaw):
            leg = GroundLeg(data.grid, area, goal, args.goal[2], args.limit_m)
            test = Simulation(leg, here, yaw, delay/1000., speed=args.speed,
                              jitter=args.jitter_ms/1000., noise=args.noise_m, seed=args.seed+i,
                              reaction=args.reaction_ms/1000., coast=args.coast_ms/1000.,
                              ramp=args.ramp_ms/1000., turn_per_m=args.turn_per_m)
            print(json.dumps(dict(delay_ms=delay, yaw=yaw, **asdict(test.simulate()))))


if __name__ == '__main__':
    main()
