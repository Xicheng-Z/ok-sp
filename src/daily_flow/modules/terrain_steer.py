"""按持键时间预估画面滞后，逐一复核可选按键对应的落脚格。预测只用于转向和提前松键。"""
from math import cos, dist, radians, sin, sqrt
from statistics import median

from src.daily_flow.modules import material_walk
from src.daily_flow.modules.world_nav import bearing


# 实机同向持键起步片段的有效反馈范围，超出时仍按原来的速度和松键策略处理。
_START_AGE = .020, .075
_START_WINDOW = .30


def _move(point, angle, length):
    heading = radians(angle)
    return point[0]+length*sin(heading), point[1]+length*cos(heading)


def _aim(metres, walk, point, stride):
    """沿原折线向前看一个步长。目标是评分基准，不能由此直穿障碍。"""
    start, to = metres(walk[0]), metres(walk[1])
    dx, dy = to[0]-start[0], to[1]-start[1]
    along = ((point[0]-start[0])*dx+(point[1]-start[1])*dy)/dist(start, to)
    remain = max(.08, stride+along)
    for node in walk[1:6]:
        end = metres(node)
        length = dist(start, end)
        if length >= remain:
            return tuple(a+(b-a)*remain/length for a, b in zip(start, end))
        remain -= length
        start = end
    return start


class Braking:
    """根据按下后前几张截图识别起步迟滞。只决定何时松手，不提供到达证据。"""

    # 广场的实机观测值给出初始估计，实际松手依据连续帧测得的速度。
    REACTION = .15
    COAST = .32
    NOMINAL = 3.

    def __init__(self):
        self.start = None
        self.pressed = self.release = None
        self.late = self.split = self.slow_start = False
        self.samples = []
        self.commands = []
        self.velocity, self.reaction = self.NOMINAL, self.REACTION
        self.travel = 0.
        self.fitted = self.changed_speed = False
        self.track = []
        self.ramp = []
        self.acceleration = None

    def _measure(self):
        # 先排除起步静止帧。跨多个采样周期取斜率中位数，单帧像素误差不会决定松手距离。
        if self.fitted and len(self.track) >= 3:
            # 起步期短暂匀速可能随后转为奔跑。偏差持续跨过多个采样周期时撤销旧估计。
            end, total = self.track[-1]
            for stamp, length in reversed(self.track[:-1]):
                if end-stamp < .16:
                    continue
                if abs(total-length-self.velocity*(end-stamp)) > .30*self.velocity*(end-stamp):
                    self.fitted = False
                    self.changed_speed = True
                    self.velocity, self.reaction = self.NOMINAL, self.REACTION
                    self.track = self.track[-2:]
                break
        if self.changed_speed or self.fitted or len(self.track) < 4 or self.travel < .4:
            return
        slopes = [(s-d)/(b-a) for i, (a, d) in enumerate(self.track)
                  for b, s in self.track[i+1:] if .12 <= b-a <= .55]
        if len(slopes) < 3:
            return
        speed = median(slopes)
        if not 1.5 <= speed <= 6. or median(abs(r-speed) for r in slopes) > .09*speed:
            return
        offsets = [t-self.start[0]-length/speed for t, length in self.track]
        delay = median(offsets)
        if not .045 <= delay <= .25 or max(abs(x-delay) for x in offsets) > .035:
            return
        self.velocity, self.reaction = speed, delay
        self.fitted = True

    def preferred(self, journey, metres, pose, stamp, now, held, stride):
        if not held:
            return None
        last = self.commands[-1][1] if self.commands else self.start[0]
        self.commands.append((last, now, pose[2]+material_walk.DIRECTIONS[held]))
        # 计算本次截图尚未覆盖的输入。只用于选择按键，不用来更新已走过的位置。
        begin = stamp-(self.acceleration[1] if self.acceleration else self.reaction)
        self.commands = [entry for entry in self.commands if entry[1] > begin]
        if not self.late:
            return None
        point = pose[:2]
        velocity = self.velocity
        if self.acceleration and len(self.samples) >= 3:
            then, old = self.samples[0]
            if stamp-then >= .12:
                velocity = min(6., max(2., dist(old, point)/(stamp-then)))
        for t, end, angle in self.commands:
            point = _move(point, angle, (end-max(t, begin))*velocity)
        steps = journey.path[0].walk
        aim = metres(steps[min(len(steps)-1, 9)])
        if dist(point, aim) < .35:
            return None
        # 给最后一次转向留出惯性位移。只用已规划、近似直行的一段计算横向偏差。
        heading = bearing(metres(steps[0]), aim)
        if any(abs(material_walk.wrap(bearing(metres(steps[0]), metres(p))-heading)) > 47
               for p in steps[1:9]):
            return None
        size = max(.14, min(.4, stride))
        if self.acceleration:
            size = min(.55, max(size, velocity*(now-stamp+.015)))
        coast = 1.13 if self.acceleration else self.COAST*self.velocity
        if len(steps) <= 10 and dist(point, aim) < coast+size*1.6:
            size += coast
        if (self.acceleration and size <= .55 and 3 <= len(steps) <= 18
                and (now-self.pressed >= .81 or self._reserve_step(dist(self.start[1], metres(journey.goal))))):
            # 末段先纠正松键后才会显出的侧偏。下一帧能恢复的直行方向受八向键位约束，
            # 只调整转向评分的参考点，不把预测当作已走路径。
            a, b = metres(steps[1]), metres(steps[-1])
            line = bearing(a, b)
            forward = pose[2]+45*round((line-pose[2])/45)
            delta = material_walk.wrap(forward-line)
            if (abs(delta) <= 12 and all(dist(a, metres(n))+dist(metres(n), b)
                                         <= dist(a, b)+1e-6 for n in steps[2:-1])):
                remain = max(0., dist(point, b)-size)
                drift = min(.16, max(-.16, sin(radians(delta))*min(1.8, remain)))
                aim = _move(b, line-90, drift)
                heading = line
        return point, aim, heading, size

    def _start_curve(self, pose, stamp):
        # 匀加速直行时，位移的平方根相对时间成直线。估计延迟和加速度，不向定位器反馈预测点。
        if self.pressed is None or not self.slow_start:
            return
        t = stamp-self.pressed
        advance = dist(pose[:2], self.start[1])
        if not .12 <= t <= .64 or not .03 <= advance <= 1.8:
            return
        self.ramp.append((t, sqrt(advance)))
        self.ramp = self.ramp[-12:]
        if len(self.ramp) < 4 or t-self.ramp[0][0] < .145 or advance < .28:
            return
        # 匀速起步的短窗口也可拟合平方根。须有独立的加速迹象，才接受这项估计。
        first, d0 = self.ramp[0]
        last, d1 = self.ramp[-1]
        chord = (d1*d1-d0*d0)/(last-first)
        if max(d0*d0+chord*(a-first)-x*x for a, x in self.ramp) < .022:
            return
        slopes = [(y-x)/(b-a) for i, (a, x) in enumerate(self.ramp)
                  for b, y in self.ramp[i+1:] if b-a >= .10]
        if len(slopes) < 3:
            return
        slope = median(slopes)
        if not 1.55 <= slope <= 2.6:
            return
        delays = [a-x/slope for a, x in self.ramp]
        delay = median(delays)
        if (not .025 <= delay <= .120 or max(abs(r-delay) for r in delays) > .044
                or median(abs(v-slope) for v in slopes) > .15*slope):
            return
        # 抖动也可能使直线上的一个点向下偏。与相同观测的最小二乘匀速模型比较。
        mean_t = sum(a for a, _ in self.ramp)/len(self.ramp)
        mean_d = sum(x*x for _, x in self.ramp)/len(self.ramp)
        speed = sum((a-mean_t)*(x*x-mean_d) for a, x in self.ramp)/sum((a-mean_t)**2 for a, _ in self.ramp)
        linear = sum((mean_d+speed*(a-mean_t)-x*x)**2 for a, x in self.ramp)
        curve = sum(((slope*(a-delay))**2-x*x)**2 for a, x in self.ramp)
        if curve < linear:
            self.acceleration = slope, delay

    def _reserve_step(self, length):
        return 3. <= length <= 3.65 and sqrt(length-1.10)/self.acceleration[0] > .62

    def _ramp_stop(self, journey, metres, pose, stamp, now, held, tick, remaining):
        if not self.acceleration or len(journey.path) != 1 or journey.path[0].action:
            return None
        goal = metres(journey.goal)
        walk = journey.path[0].walk
        angle = pose[2]+material_walk.DIRECTIONS[held]
        if (len(walk) < 2 or any(p[2] != journey.goal[2] for p in walk)
                or abs(material_walk.wrap(bearing(pose[:2], goal)-angle)) > 10
                or any(dist(metres(walk[0]), metres(n))+dist(metres(n), goal)
                       > dist(metres(walk[0]), goal)+.12 for n in walk)):
            return None
        slope, delay = self.acceleration
        length = dist(self.start[1], goal)
        elapsed = now-self.pressed
        if 1.8 <= length <= 3.65 and elapsed < .81:
            # 在角色进入快跑前预留短步。滑行和补步距离只用于选择松手时间。
            split = self._reserve_step(length)
            if split and delay > .095 and dist(pose[:2], self.start[1]) < .55:
                return None
            run = length-1.10-(1.13 if split else 0.)
            end = sqrt(run)/slope
            if abs(remaining-(length-(slope*max(0., stamp-self.pressed-delay))**2)) > .22:
                return None
            if end-elapsed > min(.08, tick+.012):
                return False
            if elapsed-end > .10:
                return None
            self.split = split
            if end > elapsed:
                self.release = self.pressed+end
            return True
        if (elapsed >= .81 or (length > 3.65 and elapsed >= .64)) and len(self.samples) >= 3:
            then, old = self.samples[0]
            if stamp-then > .14:
                speed = dist(pose[:2], old)/(stamp-then)
                if 3.5 <= speed <= 7.:
                    # 计算目标在当前行进方向上的投影。高速一帧可走四十厘米，
                    # 松手点落在下次定位前时，交给受保护的定时松键，不按整帧取整。
                    along = remaining*cos(radians(bearing(pose[:2], goal)-angle))
                    left = (along-1.10)/speed-delay-(now-stamp)
                    if left > min(.08, tick+.012):
                        return False
                    if left > 0:
                        self.release = now+left
                    return True
        return None

    def _short_finish(self, journey, metres, pose, now, held, remaining):
        # 直段起步仍在加速时，继续长按可能进入另一种滑行距离。只在测不准匀速且
        # 方向稳定时预留一个短步。松手后需从新画面确认剩余距离，不能按估计连续点按。
        if (self.fitted or (len(self.track) < 4 and not self.changed_speed)
                or self.pressed is None or not .43 <= now-self.pressed <= .65
                or not 2.20 <= remaining <= 2.54 or len(journey.path) != 1):
            return False
        walk = journey.path[0].walk
        if (not 11 <= len(walk) <= 15 or journey.path[0].action or walk[-1] != journey.goal
                or any(n[2] != walk[0][2] for n in walk)):
            return False
        # 连续定位落在同一格边的另一侧时，首步允许斜向接回，余下仍须是直段。
        start, end = metres(walk[1]), metres(walk[-1])
        heading = bearing(start, end)
        if (abs(material_walk.wrap(pose[2]+material_walk.DIRECTIONS[held]-heading)) > 9
                or any(dist(start, metres(n))+dist(metres(n), end) > dist(start, end)+1e-6 for n in walk[1:])
                or abs(material_walk.wrap(bearing(pose[:2], end)-heading)) > 9):
            return False
        advance = dist(self.start[1], pose[:2])
        return self.slow_start and .55 <= advance <= 1.15

    def stop(self, journey, metres, pose, stamp, now, held):
        if not held:
            return False
        if self.start is None:
            self.start = stamp, pose[:2]
        dt = stamp-self.start[0]
        if .06 <= dt <= .20 and dist(pose[:2], self.start[1]) <= .085:
            self.late = True
        if .12 <= dt <= .22 and dist(pose[:2], self.start[1]) < .14:
            self.slow_start = True
        if self.samples:
            t, point = self.samples[-1]
            moved = dist(point, pose[:2])
            self.travel += moved
            if stamp-t >= .01 and self.travel > .045:
                self.track = [*self.track[-9:], (stamp, self.travel)]
        self.samples.append((stamp, pose[:2]))
        if self.late:
            self._measure()
            self._start_curve(pose, stamp)
        self.samples = [(t, p) for t, p in self.samples if stamp-t < .31]
        if not self.late or len(journey.path[0].walk) > 16:
            return False
        # 50 毫秒短按约 1.13 米，长按到画面开始移动约两帧。
        # 对已经观测到起步延迟的路段，按实测速度修正松手余量。
        velocity = self.velocity
        t, p = self.samples[0]
        if not self.fitted and dt >= .4 and stamp-t >= .12:
            speed = dist(pose[:2], p)/(stamp-t)
            # 角色起步加速或转动镜头时，单个窗口的速度可能突增，不能直接外推整个滑行阶段。
            velocity += .25*(min(4.5, max(2., speed))-velocity)
        tick = (stamp-t)/max(1, len(self.samples)-1)
        remaining = dist(metres(journey.goal), pose[:2])
        stop = self._ramp_stop(journey, metres, pose, stamp, now, held, tick, remaining)
        if stop is not None:
            return stop
        if self._short_finish(journey, metres, pose, now, held, remaining):
            self.split = True
            return True
        tail = velocity*(self.reaction+self.COAST) + self.velocity*(now-stamp + .5*tick)
        # 起步仍在加速，小地图的一次大跳变不能单独触发提前松手。
        # 对短直段同时核对实际持键时间。长段不按起点距离限速。
        if self.pressed is not None and now-self.pressed < 1. and remaining > self.velocity*self.COAST:
            length = dist(self.start[1], metres(journey.goal))
            # 预计的松键时刻落在下一帧内时，不把取帧间隔全部算入持键时间。
            # 仍需已进入末段、已观测前移、余量与实测速度相符，且不能在转弯前延长按键。
            if length <= 4.:
                if (1.8 <= length <= 2.4 and self.slow_start and not self.fitted
                        and len(self.ramp) >= 2 and now-self.pressed < .39
                        and dist(self.start[1], pose[:2]) < .28 and remaining > 1.5):
                    # 起步慢时在第一段可用的位移样本到达前不要按巡航速度估算末点。
                    return False
                end = self.pressed+length/self.velocity-self.COAST
                if end-now > min(.08, tick+.012):
                    return False
                if (end > now and remaining <= tail+.32 and journey.goal in journey.offered
                        and dist(pose[:2], self.start[1]) > .18
                        and abs(material_walk.wrap(pose[2]+material_walk.DIRECTIONS[held]
                                                    -bearing(pose[:2], metres(journey.goal)))) < 12):
                    self.release = end
                    return True
        return remaining <= tail


class Steering:
    """运动样本在取帧开始时标时。上一帧可能在按键改变之前已排队，故保留上一段输入。"""

    def __init__(self, metres, locate, *, unique_stop=False):
        self.unique_stop = unique_stop
        self.metres, self.locate = metres, locate
        self.reset()

    def reset(self):
        self.braking = Braking()
        self.speed = 4.
        self.pulse = None
        self.previous = self.stamp = self.change = None
        self.last_angle = None
        self.origin = self.initial = None

    def _estimate(self, pose, stamp, now, begin, held):
        # 持键回调还有驱动的轮询间隔。第一步尚未测得间隔，按原生回调的 8 毫秒计。
        interval = min(.04, max(0., begin-self.change)) if held and self.change is not None else .008
        elapsed = max(.001, now-begin+interval)
        if not held:
            self.change = self.last_angle = None
            self.origin, self.initial = pose[:2], None
        elif self.previous is not None and self.change is not None:
            dt = stamp-self.stamp
            moved = dist(pose[:2], self.previous)
            if .01 <= dt <= .25 and moved > .055:
                self.speed = .6*self.speed+.4*min(10., max(1., moved/dt))
        self.previous, self.stamp = pose[:2], stamp
        point = self.previous
        if held:
            # 仅外推已发按键的时间。排队画面跨越一次切键时，分开计算前后方向。
            angle = pose[2]+material_walk.DIRECTIONS[held]
            change = self.change if self.change is not None else begin
            if stamp < change and self.last_angle is not None:
                point = _move(point, self.last_angle, (change-stamp)*self.speed)
            point = _move(point, angle, max(0., now-max(stamp, change))*self.speed)
            self.change, self.last_angle = now, angle
        return point, min(.6, max(.1, elapsed*self.speed))

    def _startup(self, pose, stamp, now, held, far):
        """在首个方向上补偿取帧延迟。只作为短期选键参考，原来的远端仍参与碰撞检查。"""
        if not self.origin or self.braking.pressed is None:
            return far
        if self.initial is None:
            self.initial = held
        elif self.initial != held:
            self.origin = None
            return far
        t, age = stamp-self.braking.pressed, now-stamp
        if not (.04 <= t <= _START_WINDOW and _START_AGE[0] <= age <= _START_AGE[1]):
            return far
        # 只覆盖从静止加速的样本。位移过大时不缩短外推，沿用原来的速度估计。
        if dist(self.origin, pose[:2]) > .05+5*t*t:
            self.origin = None
            return far
        heading = pose[2]+material_walk.DIRECTIONS[held]
        speed = max(0., 7.8*(t+age/2-.075))
        return _move(pose[:2], heading, min(self.speed, speed)*age)

    def choose(self, journey, pose, stamp, now, begin, held, target, radius):
        self.pulse = None
        point, stride = self._estimate(pose, stamp, now, begin, held)
        if not held:
            self.braking = Braking()
        if self.braking.stop(journey, self.metres, pose, stamp, now, held):
            if self.braking.release is not None:
                # 在下一次取帧前短暂维持方向，仍要复核这段预计位移的实际落脚空间。
                length = max(0., self.braking.release-stamp)*max(self.speed, self.braking.velocity)
                step = _move(pose[:2], pose[2]+material_walk.DIRECTIONS[held], length)
                node = journey.previous
                check = self.locate(step, journey.offered)
                x, y = self.metres(node)
                scale = 100./journey.area.cell
                dest = node[0]+(step[0]-x)*scale, node[1]-(step[1]-y)*scale
                if not journey.can_coast(check, dest):
                    self.braking.release = None
            return None
        prefer = self.braking.preferred(journey, self.metres, pose, stamp, now, held, stride)
        far = point
        if prefer:
            point = pose[:2]
        elif held and self.unique_stop:
            point = self._startup(pose, stamp, now, held, far)
        node = self.locate(point, journey.offered)
        walk = journey.preview(node)
        if not walk or len(walk) < 2:
            return None
        if len(walk) == 2 and dist(point, self.metres(walk[-1])) <= .24 and dist(point, target) <= radius:
            return None
        # 静止起步时画面滞后可能超过整段行程。近端不等小地图移动后再松手。
        if not held and walk[-1] == journey.goal and dist(point, self.metres(journey.goal)) <= 1.25:
            self.pulse = min(.065, .20/self.speed)
            return self._select(journey, walk, point, pose[2], self.pulse*self.speed, coast=True)
        keys = self._select(journey, walk, point, pose[2], stride, prefer=prefer)
        if (held and not keys and self.unique_stop and not prefer and self.braking.pressed is not None
                and _START_AGE[0] <= now-stamp <= _START_AGE[1] and 0 < now-self.braking.pressed <= _START_WINDOW):
            # 起步画面可能尚未反映首个按键。纠偏不可行时仅复核当前方向。
            heading = pose[2]+material_walk.DIRECTIONS[held]
            if (self._clear_stop(journey, pose[:2], heading, 1.70)
                    and self._select(journey, walk, point, pose[2], stride, keep=held)):
                keys = held
        if held and keys and not prefer and point != far:
            angle = pose[2]+material_walk.DIRECTIONS[keys]
            if (not self._clear_stop(journey, pose[:2], angle, 1.70)
                    or not self._clear_stop(journey, far, angle, 1.70)):
                return None
        if held and keys:
            change = material_walk.DIRECTIONS[keys]-material_walk.DIRECTIONS[held]
            if abs(material_walk.wrap(change)) > 45:
                return None
        if not held and not keys and stride > .26:
            # 仅停稳后、常规步长没有可走方向时允许短按。再次独立验碰撞，不推算到达。
            seconds = min(.065, .20/self.speed)
            keys = self._select(journey, walk, point, pose[2], seconds*self.speed, coast=True)
            if keys:
                self.pulse = seconds
        return keys

    def finish(self, journey, pose, target, radius):
        """停稳复位后的最后一次短按。不能跨墙、换层、连续补步或预记到达。"""
        node = journey.previous
        origin = self.metres(node)
        scale = 100./journey.area.cell
        def local(p):
            return node[0]+(p[0]-origin[0])*scale, node[1]-(p[1]-origin[1])*scale

        goal = self.metres(journey.goal)
        heading = bearing(pose[:2], goal)-pose[2]
        key, offset = min(material_walk.DIRECTIONS.items(), key=lambda pair: abs(material_walk.wrap(pair[1]-heading)))
        predicted = _move(pose[:2], pose[2]+offset, 1.13)
        margin = _move(pose[:2], pose[2]+offset, 1.30)
        end = self.locate(margin, ())
        if (dist(predicted, goal) > .21 or dist(predicted, target) > radius or not end
                or not journey.area.segment(node, end, local(pose), local(margin), journey.blocked, unique=True)):
            return None
        if self.unique_stop and not self._clear_stop(journey, pose[:2], pose[2]+offset, 1.30):
            return None
        self.pulse = .05
        return key

    def reverse_step(self, journey, pose, key, target, radius, budget):
        """实测 A/D 原地反向起步约两米。只在同层直线、停点和两侧余量都满足时提名。"""
        angle = pose[2]+material_walk.DIRECTIONS[key]
        stop = _move(pose[:2], angle, 1.98)
        landing = self.locate(stop, ())
        goal = journey.goal
        if (dist(stop, self.metres(goal)) > .21 or dist(stop, target) > radius
                or not landing or landing[2] != goal[2] or goal[2] != journey.previous[2]
                or journey.area.surfaces(*goal[:2]) != (goal,)
                or (landing != goal and ((landing, goal) in journey.blocked
                                         or not any(p == goal for p, _ in journey.area._edges(landing))))
                or not self.turn_clear(journey, pose[:2], angle, budget, flat=True)):
            return None
        self.pulse = .05
        return key

    def turn_clear(self, journey, point, angle, budget, *, flat=False):
        """原地换向后短按实测可滑行约两米。逐段验证额外净空，不能借预测跨过缺口。"""
        if budget < 2.30:
            return False
        here = self.locate(point, ())
        if not here or here != journey.previous:
            return False
        x, y = self.metres(here)
        area = journey.area
        scale = 100./area.cell

        def local(p):
            return here[0]+(p[0]-x)*scale, here[1]-(p[1]-y)*scale

        for offset in (0, -4, 4):
            start, node = local(point), here
            for length in (1.15, 2.30):
                end = local(_move(point, angle+offset, length))
                previous = node
                node = area.glide_target(previous, start, end, journey.blocked)
                if not node:
                    return False
                if flat and not area.segment(previous, node, start, end, journey.blocked, unique=True, flat=True):
                    return False
                start = end
        return True

    def align_angle(self, journey, pose, target, radius, approach, budget, *, finish, guard=None, via_exit=False):
        """只提名有安全短步的镜头角度。执行前必须用转后的实测位置重新选键。"""
        if budget < 2.30:
            return None
        if finish:
            goal = self.metres(journey.goal)
            angle = bearing(pose[:2], goal)
            delta = min((material_walk.wrap(angle-pose[2]-v) for v in material_walk.DIRECTIONS.values()), key=abs)
            if (1. <= abs(delta) <= 15. and dist(_move(pose[:2], angle, 1.13), target) <= radius
                    and abs(dist(goal, pose[:2])-1.13) <= .21 and self._clear_stop(journey, pose[:2], angle, 1.30)
                    and self.turn_clear(journey, pose[:2], angle, budget)):
                return delta
        elif approach and dist(pose[:2], target) <= radius+(2.26 if budget >= 2.60 else 1.13):
            # 优先原有候选。当通道只允许较窄的方向时，再检查其间的整度角。
            for degrees in (3, 6, 9, 12, 15, 1, 2, 4, 5, 7, 8, 10, 11, 13, 14):
                for delta in (degrees, -degrees):
                    if guard:
                        guard()
                    trial = (*pose[:2], pose[2]+delta)
                    if self.station_step(journey, trial, approach, radius, budget, another=True,
                                         through=True, turning=True, via_exit=via_exit):
                        return delta
        return None

    def station_step(self, journey, pose, approach, radius, budget, *, another, through=False, turning=False, via_exit=False):
        """在已验证的重叠目标附近搜索至多两次短按。只返回第一步和最终候选格。"""
        target, anchor, dest = approach
        point = pose[:2]
        gap = dist(point, target)
        if (budget < 1.30 or gap > radius+2.26 or len(journey.path) != 1
                or journey.path[0].action or self.locate(point, (journey.previous,) if through else ()) != journey.previous):
            return None

        def potential(mid):
            # 只排除所有落点都不可能的首步。使用实际可按的方向，不能把方向按 45 度取余。
            def reachable(end):
                if dist(end, target) > radius-.04:
                    return False
                node = self.locate(end, ())
                return node is not None and station(end, node, .08) is not None
            if reachable(mid):
                return True
            return another and budget >= 2.60 and any(
                reachable(_move(mid, pose[2]+angle, 1.13)) for angle in material_walk.DIRECTIONS.values())

        def options(origin, origin_node, *, sideways=False, final=False, leave=False):
            # 只允许从连续跟踪中的重叠列向外走，最终必须在目标半径内落到唯一支撑层。
            leaving = through and (leave or (via_exit and final)) and len(journey.area.surfaces(*origin_node[:2])) > 1
            for key, offset in material_walk.DIRECTIONS.items():
                angle = pose[2]+offset
                end = _move(origin, angle, 1.13)
                # 第二步必须能落在最终站位。先用距离和唯一支撑层剔除，再做三条射线的通行检查。
                remaining = dist(end, target)
                if remaining > radius+1.13 or (not sideways and not leaving and remaining >= dist(origin, target)):
                    continue
                if final and (remaining > radius-.04 or self.locate(end, ()) is None):
                    continue
                if sideways and remaining < gap:
                    continue
                if turning and not final and (not potential(end)
                                              or not self.turn_clear(journey, point, angle, budget)):
                    continue
                if through:
                    node = self._through(journey, origin_node, origin, angle)
                elif self._clear_stop(journey, origin, angle, 1.30):
                    node = self.locate(end, ())
                else:
                    continue
                if node:
                    yield key, end, node

        def station(end, node, margin):
            # 实测短按约 1.13 米。边界附近约两厘米的滑行差加上定位抖动足以导致复核失败。
            if dist(end, target) > radius-.04:
                return None
            center = self.metres(node)
            if dist(center, target) > radius+1e-6:
                return None
            area = journey.area
            scale = 100./area.cell
            xy = node[0]+(end[0]-center[0])*scale, node[1]-(end[1]-center[1])*scale
            if through:
                # 末端仍要求唯一层。预留实测短按距离和定位的偏差，不能把格边处的预测当作落点。
                for dx in (-margin, margin):
                    for dy in (-margin, margin):
                        stop = self.locate((end[0]+dx, end[1]+dy), ())
                        if not stop or abs(stop[2]-node[2]) > area.body.step:
                            return None
            if (area.approach_clear(node, node[:2], anchor, dest, journey.blocked)
                    and area.approach_clear(node, xy, anchor, dest, journey.blocked)):
                return node
            return None

        def best(candidates):
            choices = []
            for key, end, support in candidates:
                node = station(end, support, .08 if another else .06)
                if node:
                    score = min(.25, radius-dist(end, target))-.25*dist(end, self.metres(node))
                    choices.append((score, key, node))
            if choices:
                _, key, node = max(choices)
                return key, node
            return None

        first = list(options(point, journey.previous))
        if not via_exit:
            result = best(first)
            if not result and not another and through and len(journey.area.surfaces(*journey.previous[:2])) > 1:
                return best(options(point, journey.previous, leave=True))
            if result or not another or budget < 2.60:
                return result
        elif not another or budget < 2.60 or not through:
            return None

        def exits(key, mid, support):
            if through and len(journey.area.surfaces(*support[:2])) > 1:
                # 第一程的距离有波动。落在重叠列时，必须给稍早和稍晚的停点都留出同层出口。
                angle = pose[2]+material_walk.DIRECTIONS[key]
                for length in (1.06, 1.20):
                    offset = _move(point, angle, length)
                    alt = self._through(journey, journey.previous, point, angle, length)
                    if not alt or not any(station(end, node, .06) for _, end, node in options(offset, alt, final=True)):
                        return
            for _, end, node in options(mid, support, final=True):
                yield key, end, node

        if via_exit:
            return best(choice for item in first if len(journey.area.surfaces(*item[2][:2])) > 1
                        for choice in exits(*item))
        result = best(choice for first_step in first for choice in exits(*first_step))
        if result or not through:
            return result
        # 狭窄环境先侧移，只有第二步能回到目标范围才允许起步。
        return best(choice for item in options(point, journey.previous, sideways=True)
                    for choice in exits(*item))

    def _through(self, journey, node, point, angle, length=1.13):
        """只对连续取帧的短步允许中间经过多层列。三条射线各自逐格验证。"""
        center = self.metres(node)
        area = journey.area
        scale = 100./area.cell

        def local(p):
            return node[0]+(p[0]-center[0])*scale, node[1]-(p[1]-center[1])*scale

        start = local(point)
        if any(area.glide_target(node, start, local(_move(point, angle+d, 1.30)), journey.blocked) is None
               for d in (0, -4, 4)):
            return None
        return area.glide_target(node, start, local(_move(point, angle, length)), journey.blocked)

    def _clear_stop(self, journey, point, angle, reach):
        """重叠目标旁必须留出松手空间，方向两侧也不允许滑入多解格。"""
        node = self.locate(point, ())
        if not node:
            return False
        x, y = self.metres(node)
        scale = 100./journey.area.cell

        def local(p):
            return node[0]+(p[0]-x)*scale, node[1]-(p[1]-y)*scale

        for delta in (0, -4, 4):
            stop = _move(point, angle+delta, reach)
            dest = self.locate(stop, ())
            if not dest or not journey.area.segment(node, dest, local(point), local(stop), journey.blocked, unique=True):
                return False
        return True

    def _select(self, journey, walk, point, yaw, stride, *, coast=False, prefer=None, keep=None):
        node = walk[0]
        aim = _aim(self.metres, walk, point, stride)
        turn = bearing(self.metres(walk[0]), self.metres(walk[1]))-yaw
        chosen, best = None, float('inf')
        cx, cy = self.metres(node)
        scale = 100./journey.area.cell
        def local(p):
            return node[0]+(p[0]-cx)*scale, node[1]-(p[1]-cy)*scale
        # 纠偏键也有滑行距离，不能只核对发出按键的那一小段。
        if prefer:
            projected, finish, heading, size = prefer
            pending = self.locate(projected, ())
            if not pending or not journey.area.segment(node, pending, local(point), local(projected), journey.blocked):
                return None
            reach = self.braking.velocity*(self.braking.COAST+.08)
            if self.braking.acceleration:
                # 快跑时发出新方向至下帧松手仍有位移。要求末段转向的滑行余量也能落脚。
                reach = max(reach, 1.30+min(.60, stride*1.5))
        for key, angle in material_walk.DIRECTIONS.items():
            error = abs(material_walk.wrap(turn-angle))
            if error > 68 or (keep and key != keep):
                continue
            end = _move(point, yaw+angle, stride)
            score = dist(end, aim)+.00025*error
            if prefer:
                coast_end = _move(projected, yaw+angle, reach)
                end_node = self.locate(coast_end, ())
                if not end_node or not journey.area.segment(pending, end_node, local(projected),
                                                            local(coast_end), journey.blocked):
                    continue
                predicted = _move(projected, yaw+angle, size)
                distance = max(0., dist(projected, finish)-size)
                expected = _move(finish, heading+180, distance)
                score = dist(predicted, expected)+.00025*error
            if score < best:
                if coast:
                    # 50 毫秒点按实测停稳后仍走了约 1.13 米。检查惯性余量，不把余量当作已走路线。
                    stop = _move(point, yaw+angle, 1.30)
                    landing = self.locate(stop, ())
                    if not landing or not journey.area.segment(node, landing, local(point), local(stop), journey.blocked):
                        continue
                next_node = self.locate(end, walk[:5])
                if (journey.preview(next_node, walk)
                        and journey.area.segment(node, next_node, local(point), local(end), journey.blocked)):
                    best, chosen = score, key
        if chosen and self.unique_stop:
            # 先验证当前画面，再检查尚未反馈到画面的位移。方向不安全时不自动改按另一个方向。
            angle = yaw+material_walk.DIRECTIONS[chosen]
            margin = 1.30 if coast else 1.70
            if (not self._clear_stop(journey, point, angle, margin)
                    or (prefer and not self._clear_stop(journey, prefer[0], angle, margin))):
                return None
        return chosen
