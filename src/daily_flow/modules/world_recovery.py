"""导航暂停与恢复。只收现场证据，不取帧、不发按键、不代替外层任务时限和租约。"""
from enum import Enum, auto
from math import isfinite


class Event(Enum):
    LOST = auto()
    COMBAT = auto()
    MENU = auto()
    MISSING = auto()
    BLOCKED = auto()


class Decision(Enum):
    WAIT = auto()
    READY = auto()
    REPLAN = auto()
    STOP = auto()


class RouteBlocked(RuntimeError):
    """仅由路段跟随器根据实测位移抛出。驱动异常和过期定位不得当成受阻。"""


def _time(value: float) -> bool:
    try:
        return type(value) in (int, float) and isfinite(value)
    except OverflowError:
        return False


class Recovery:
    """每轮导航独立使用。所有时间同一单调时钟，单位为秒。中断先松键，再等两张一致的新画面。

    READY 仅表示可交回原有路线和权限检查。REPLAN 只允许重新选路，不能沿原方向继续按键。
    上游仍须检查每帧的时效、区域、楼层、目标、身份、位移和朝向。
    """

    def __init__(self, *, timeout: float, max_replans: int = 2):
        if not _time(timeout) or timeout <= 0 or type(max_replans) is not int or max_replans < 0:
            raise ValueError('恢复时限或改道次数无效')
        self.timeout = timeout
        self.remaining = max_replans
        self.event: Event | None = None
        self._state = Decision.WAIT
        self._now = self._after = float('-inf')
        self._until: float | None = None
        self._first = False

    def check(self, now: float) -> Decision:
        """轮询时限。时钟倒退和超时均不可恢复。"""
        if not _time(now) or now < self._now or (self._until is not None and now >= self._until):
            self._state = Decision.STOP
        else:
            self._now = now
        return self._state

    def wait_budget(self, now: float, maximum: float) -> float:
        """给本次等待分配至多 maximum 秒。未中断时不启动新时限，耗尽时返回零。"""
        if not _time(maximum) or maximum < 0:
            self._state = Decision.STOP
        if self.check(now) is Decision.STOP:
            return 0.
        return maximum if self._until is None else min(maximum, self._until-now)

    def interrupt(self, event: Event, now: float) -> Decision:
        """中断作废旧帧和方向。连续不同中断不能反复延长等待时间。"""
        if self.check(now) is Decision.STOP or not isinstance(event, Event):
            self._state = Decision.STOP
            return self._state
        self.event = event
        self._first = False
        self._after = now
        if self._until is None:
            self._until = now + self.timeout
        if event is Event.BLOCKED:
            self._state = Decision.REPLAN if self.remaining else Decision.STOP
            if self.remaining:
                self.remaining -= 1
        else:
            self._state = Decision.WAIT
        return self._state

    def observe(self, stamp: float, now: float, *, stable: bool, pair_age: float | None = None) -> Decision:
        """stable 表示与前一张有效帧的现场一致。可用 pair_age 限制判定时两帧各自的年龄（秒）。

        仅前帧过期时将当前帧作为新首帧。此时仍沿用原有超时，不允许凭单帧恢复。
        """
        if (self.check(now) is Decision.STOP or not _time(stamp) or stamp > now
                or (pair_age is not None and (not _time(pair_age) or pair_age <= 0))):
            self._state = Decision.STOP
            return self._state
        if (stamp <= self._after or now - stamp >= self.timeout
                or (pair_age is not None and now - stamp > pair_age)):
            return self.interrupt(Event.LOST, now)
        paired = self._first and (pair_age is None or now - self._after <= pair_age)
        self._after = stamp
        if paired and stable is True:
            self.event = None
            self._state = Decision.READY
            self._until = None
        else:
            self._first = True
            self._state = Decision.WAIT
            if self._until is None:
                self._until = now + self.timeout
        return self._state
