"""仅在同层停稳后校准短步方向。不在持键时转镜头，不沿用转动前的通行结论。"""
from math import dist, isfinite

from src.daily_flow import turn_rate
from src.daily_flow.modules.material_walk import wrap
from src.daily_flow.modules.world_recovery import Event


class Alignment:
    def __init__(self, turn):
        self.turn = turn
        self.rate = turn_rate.TurnRate()
        self.count = 0
        self.pending = self.first = self.origin = None
        self.total = 0.
        self.direction = None

    def adjust(self, journey, pose, delta, tracking, guard, pause):
        if (not self.turn or self.count >= 3 or self.pending or not delta or abs(delta) > 15
                or (self.direction is not None and delta*self.direction <= 0)
                or not journey.previous or journey.stamp != tracking.stamp or journey.pending or journey.terminal
                or journey.area.surfaces(*journey.previous[:2]) != (journey.previous,)):
            return False
        maximum = min(5., 15.-self.total)
        if maximum < .75:
            return False
        # 同一灵敏度下手动移动鼠标也可能改变转速。小步试转，只使用本段观测。
        cap = 400 if self.rate.known else 180
        units = max(-cap, min(cap, self.rate.units(max(-maximum, min(maximum, delta)))))
        guard()
        if not units or not tracking.fresh():
            return False
        self.turn(units, guard)
        self.direction = delta
        self.count += 1
        self.origin = self.origin or pose
        self.pending = pose, units, journey.previous[2]
        self.first = None
        for _ in range(10):
            guard()
            pause(turn_rate.SETTLE/10)
        # 转动后先取一帧，给镜头和角色动作留出回正时间，再由主循环复核新双帧。
        guard()
        middle = tracking.read(guard, False)
        if (middle is None or len(middle) != 3 or not all(map(isfinite, middle))
                or not tracking.fresh() or dist(middle[:2], pose[:2]) > .16):
            return False
        for _ in range(14):
            guard()
            pause(.04)
        journey.interrupt(Event.LOST, tracking.clock())
        return True

    def observe(self, pose, tracking, locate):
        if not self.pending:
            return True
        if pose is None or len(pose) != 3 or not all(map(isfinite, pose)) or not tracking.fresh():
            return False
        before, units, height = self.pending
        here = locate(pose[:2], ())
        delta = wrap(pose[2]-before[2])
        if (not here or here[2] != height or dist(pose[:2], before[:2]) > .16
                or dist(pose[:2], self.origin[:2]) > .32 or not .4 <= abs(delta) <= 8.
                or self.total+abs(delta) > 16. or delta*units <= 0):
            return False
        if self.first is None:
            self.first = pose, tracking.stamp
            return True
        last, stamp = self.first
        if (not 0 < tracking.stamp-stamp <= .25 or dist(pose[:2], last[:2]) > .04
                or abs(wrap(pose[2]-last[2])) > 1. or not self.rate.learn(units, delta)):
            return False
        self.total += abs(delta)
        self.pending = None
        return True
