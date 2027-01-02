"""对可恢复的窗口遮挡做有限复核，不切换焦点或重发未知操作。"""

from math import ceil
from time import monotonic

WAIT_RELEASE = '等待松开按键和鼠标'

RESUME_WAIT_SECONDS = 120
# 连续没有新核验进展时允许重进的次数。
MAX_RESUMES = 2


class WindowTemporarilyBlocked(RuntimeError):
    """同一个已绑定窗口暂时被遮挡或不在前台。"""


class RetryExhausted(RuntimeError):
    pass


class TakenOver(RuntimeError):
    """玩家自己按了键或动了鼠标，这次没有再输入。只停手还是停整轮，由接住它的流程决定。"""


class WindowRetry:
    def __init__(self, task, *, check=None, remaining=None, clock=None, sleep=None):
        self.task = task
        self.check = check
        self.remaining = remaining
        self.clock = clock or monotonic
        self.sleep = sleep or (lambda seconds: task.sleep(seconds))
        self.count = 0
        self.waited = 0.

    def clear(self):
        self.count = 0

    def pause(self, error):
        """持键和鼠标操作退出后才能调用。驱动提供只读探针，调用方负责重认页面。"""
        probe = getattr(error, 'probe', None)
        if probe is not None:
            if not self.wait(probe):
                raise RetryExhausted(f'等待游戏窗口恢复超时，已停止输入：{error}') from error
            return
        # 无窗口探针的局部遮挡（如战斗光标）只能让调用方重新取帧判断。
        if self.count >= 3:
            INTERRUPTIONS.consume_reclaim(getattr(error, 'reclaim', None))
            raise RetryExhausted(f'窗口遮挡或失焦仍未恢复，已复核 3 次：{error}') from error
        self.count += 1
        reclaim = INTERRUPTIONS.consume_reclaim(getattr(error, 'reclaim', None))
        if callable(reclaim):
            reclaim()
        self.task.info_set('窗口遮挡复核', f'{self.count}/3，2 秒后重新识别：{error}')
        self.sleep(2.)

    def wait(self, probe, gateway=None, *, timeout=RESUME_WAIT_SECONDS) -> bool:
        """共用本次中断的截止时间。各层用自己的时钟计算剩余秒数。"""
        if gateway is None:
            owner = getattr(self.task, 'within', None) or self.task
            gateway = getattr(owner, '_window_gateway', None)
        start = self.clock()
        # 普通自动输入默认 120 秒。人工操作阶段传入自身的剩余时限。
        end = start + timeout
        if INTERRUPTIONS.deadline is not None:
            end = min(end, INTERRUPTIONS.deadline)
        if self.remaining is not None:
            end = min(end, start + self.remaining())
        if isinstance(getattr(gateway, 'deadline', None), (float, int)):
            end = min(end, start + gateway.deadline - gateway.clock())
        # 内层超时后上层只能看到用尽的额度，不能再从 120 秒开始计时。
        INTERRUPTIONS.deadline = end
        last = None

        def check():
            nonlocal last
            if INTERRUPTIONS.hard_stop is not None:
                raise RuntimeError(INTERRUPTIONS.hard_stop)
            if self.check is not None:
                self.check()
            if gateway is not None and gateway.expired() is True:
                raise hard_stop('一键日常总超时，停止等待窗口恢复')
            left = max(0, ceil(end - self.clock()))
            if last != left:
                self.task.info_set('窗口遮挡复核', f'已暂停，等待游戏窗口恢复（剩余 {left} 秒）')
                last = left

        ready = wait_until_ready(probe, check=check, sleep=self.sleep, clock=self.clock,
                                 timeout=end - start, deadline=end)
        self.waited += self.clock() - start
        if ready:
            check()
            INTERRUPTIONS.finish_wait()
            self.task.info_set('窗口遮挡复核', '窗口已恢复，重新识别画面')
        else:
            self.task.info_set('窗口遮挡复核', '等待游戏窗口恢复超时，已停止输入')
        return ready

    def read(self, capture):
        while True:
            try:
                return capture()
            except WindowTemporarilyBlocked as blocked:
                self.pause(blocked)


def check_readable(native):
    """No waiting here: callers may still own held keys and must release first."""
    probe = getattr(type(native), 'check_readable', None)
    if probe is None:
        native.check()
    else:
        probe(native)


def read_guarded(retry, check, read):
    """Read only, including post-submit receipts. No input in the retry body."""
    def capture():
        check()
        value = read()
        check()
        return value

    retry.clear()
    return retry.read(capture)


class InterruptionLog:
    """记录本步骤里窗口是否被暂时遮挡或失焦，以及是否有人为停手。只记录，不发送输入。"""

    def __init__(self):
        self.clear()

    def clear(self):
        self.hard_stop = None
        self.finish_wait()

    def finish_wait(self):
        self.deadline = None
        self.input_tick = None
        self.probe = None
        self.blocked = None
        self.blocked_point = None  # 被遮挡的客户区坐标，等待恢复时复查
        self.reclaim = None

    def consume_reclaim(self, target=None):
        """取出一次待执行的失焦拉回回调（仅在无 hard_stop 时）；取出后清空，避免重复触发。"""
        if self.hard_stop is not None:
            self.reclaim = None
            return None
        fn = target if callable(target) else self.reclaim
        if fn is None:
            return None
        if self.reclaim is fn or target is None:
            self.reclaim = None
        return fn

    def resumable(self):
        return self.blocked is not None and self.hard_stop is None


INTERRUPTIONS = InterruptionLog()
# 子会话输入已发出但没有收到结果时的停止原因，与用户接管共用 hard_stop，说明里按原文区分。
UNCLEAR_INPUT = '子会话操作已发出，但没有收到结果，无法确认是否生效'


def blocked(message, point=None, *, reclaim=None, probe=None):
    """弹窗遮挡或失焦：可在窗口恢复后从当前步骤继续。point 为被遮挡的客户区坐标。"""
    INTERRUPTIONS.blocked = message
    INTERRUPTIONS.probe = probe
    INTERRUPTIONS.blocked_point = tuple(point) if point is not None else None
    INTERRUPTIONS.reclaim = reclaim if callable(reclaim) else None
    error = WindowTemporarilyBlocked(message)
    error.probe = probe
    if callable(reclaim):
        error.reclaim = reclaim
    return error


def hard_stop(message):
    """F10、用户按键或移动鼠标，或子会话输入结果不明：本轮不再自动继续。"""
    INTERRUPTIONS.hard_stop = message
    INTERRUPTIONS.reclaim = None
    return RuntimeError(message)


def wait_until_ready(probe, *, check, sleep, clock, timeout, stable=2.0, interval=.5, deadline=None):
    """只读等待窗口恢复。probe 返回未就绪原因或 None，连续就绪 stable 秒才算恢复。"""
    if deadline is None:
        deadline = clock() + timeout
    since = last_input = None
    if timeout <= 0:
        return False
    reclaim = INTERRUPTIONS.consume_reclaim()
    if callable(reclaim):
        check()
        reclaim()
    while True:
        check()
        if clock() > deadline:
            return False
        reason = probe()
        now = clock()
        if now > deadline:
            return False
        if reason is not None:
            since = None
        elif since is None or last_input != INTERRUPTIONS.input_tick:
            # 恢复完成前的普通输入只重新计时，不能清除停止信号或续期。
            since, last_input = now, INTERRUPTIONS.input_tick
        elif now - since >= stable:
            return True
        if now >= deadline:
            return False
        sleep(min(interval, max(deadline - now, 0)))
