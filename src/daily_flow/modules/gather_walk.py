"""采集路点相隔约一米。每次只看通往下一次拾取或空格的这一段。"""
from math import atan2, degrees, dist

from src.daily_flow.modules.marker_walk import wrap
from src.daily_flow.modules.street_routes import Route, _foot
from src.daily_flow.modules.street_way import Way

AHEAD = 6       # 直段上最多看前面多少米


class Trail(Route):
    def __init__(self, say):
        super().__init__(None, None, say)
        self.blocked = []
        self.offset = 0

    def join(self, here):
        """被挤开后沿路往前找十五米。走回路上才改进度，避免每帧又往前跳十五米。返回路上离得最近的是第几段和那一点。"""
        best = self.index
        foot = _foot(self.path[best-1], self.path[best], here)
        if dist(here, foot) > .9:
            left = 15-dist(foot, self.path[best])
            for i in range(best+1, len(self.path)):
                a, b = self.path[i-1], self.path[i]
                left -= dist(a, b)
                if left < 0:
                    break
                near = _foot(a, b, here)
                if dist(near, here) < dist(foot, here):
                    best, foot = i, near
            if dist(here, foot) <= .9:
                self.index = best
        return best, foot

    def ahead(self, here, i, foot):
        """往前看几步，斜着并回路上。直着走回最近的一点会冲过头，一路左右来回摆。

        离路多远，从那一点到目标就按比例少多远，路上的点再偏 .65 米以内才看过去，拐角不会抄近路。"""
        off, goal, walked, passed = dist(here, foot), foot, 0., []
        for step, before in zip(self.path[i:], [foot, *self.path[i:]]):
            walked += dist(before, step)
            if walked > AHEAD and goal is not foot or any(
                    dist(p, _foot(here, step, p)) > .65+off*(1-far/walked) for p, far in passed):
                break
            goal = step
            passed.append((step, walked))
        return goal

    def turn(self, at, blocked=False, nearby=True):
        here = self.local(at)
        i, foot = self.join(here)
        if dist(here, foot) <= .9:
            while dist(here, self.path[self.index]) <= .9:
                self.index += 1
                if self.index == len(self.path):
                    self.path = []
                    return None
            i, foot = self.index, here
        goal = self.ahead(here, i, foot)
        return wrap(degrees(atan2(goal[0]-here[0], goal[1]-here[1]))+self.axis-at[2])


class TrailWay(Way):
    def __init__(self, route):
        super().__init__()
        self.route = route

    def _slow_side(self, t, at):
        return 0        # 录的路要贴着走，撞上先试跳，不往旁边斜着绕

    def blocked(self, t, at):
        if super().blocked(t, at):
            self.route.blocked.append(self.route.offset+self.route.index)
            # 采集要贴着原路走，撞上后沿墙滑出去也要先试跳。
            self.stalled = True
            return True
        return False
