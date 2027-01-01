"""定位器只在同一工作线程串行运行。取帧、检查场景、发布和所有按键留在任务线程。"""
from concurrent.futures import ThreadPoolExecutor, wait
from time import perf_counter

from src.daily_flow.modules.world_recovery import Event


MAX_MOVING_AGE = .32
SCENE_INTERVAL = .075


class Tracking:
    """每段路独占一个有状态定位器。最多一张在算、一张待用，不累积旧画面。

    read 在持键回调内持续检查停止条件。超时或场景丢失立即返回，外层先松键，
    再等上一帧结束。丢弃过期结果，绝不把上一段的排队画面用于下一次起步。
    可选 preview(submit) 在场景检查前提交同一帧的只读计算，仍须返回完整场景结论。
    commit 仅在发布后仍及时且未被接管时接收候选状态，不能再做阻塞操作。
    """

    def __init__(self, capture, match, publish, *, clock=perf_counter, preview=None, commit=None):
        self.capture, self.match, self.publish = capture, match, publish
        self.preview, self.commit = preview, commit
        self.clock = clock
        self.event = Event.LOST
        self.pending = self.latest = self.stamp = self.frame = None
        self._must_release = False

    def __enter__(self):
        self.pool = ThreadPoolExecutor(max_workers=1, thread_name_prefix='world_fix')
        return self

    def __exit__(self, *exc):
        self.latest = self.stamp = self.frame = None
        # 匹配只计算副本，不能发布或发按键。F10 和超时退出不能再无限等待原生匹配。
        self.pool.shutdown(wait=self.pending is None, cancel_futures=True)

    def _capture(self, guard, *, held=False):
        start = self.clock()
        source = frozen = None

        def submit(frame):
            # 仅持键时本轮新取的首帧。窗口和尺寸已核实，场景仍由主线程检查。
            nonlocal source, frozen
            guard()
            if self.pending is not None:
                raise RuntimeError('重复提交定位画面，已停止移动')
            source, frozen = frame, frame.copy()
            since = self.stamp if self.stamp is not None else start
            if self.clock()-since < MAX_MOVING_AGE:
                self.pending = self.pool.submit(self.match, frozen)

        frame = self.preview(submit) if held and self.preview is not None else self.capture()
        guard()
        if isinstance(frame, Event):
            self.event = frame
            return start, None
        if frame is None:
            return start, None
        if frozen is not None:
            if frame is not source:
                raise RuntimeError('定位与场景复核不是同一帧，已停止移动')
            return start, frozen
        # 截图库的缓冲可能重用，必须在下一次取帧前独立持有。
        return start, frame.copy()

    def read(self, guard, held):
        self.event = Event.LOST
        self.frame = None
        pose = None
        try:
            pose = self._read(guard, held)
            return pose
        finally:
            self._must_release = pose is None
            if self._must_release:
                self.latest = self.stamp = None

    def _read(self, guard, held):
        guard()
        if held and (self._must_release or (self.stamp is not None and not self.fresh())):
            return None
        if not held or (self.latest is not None and not 0 <= self.clock()-self.latest[0] < SCENE_INTERVAL):
            self.latest = None
        if self.pending is not None:
            # 上一次等候中断，旧结果不可发布。先保证松键，再复用定位器。
            if held:
                return None
            until = self.clock() + 1.
            while not self.pending.done():
                guard()
                if self.clock() >= until:
                    raise RuntimeError('定位线程未及时结束，已停止移动')
                self._tick(until)
            self.pending.result()
            self.pending = None
            guard()
        # 上一帧已接近硬时限且没有新画面可用时，不能再花一轮时间等截图。
        if (held and self.latest is None and self.stamp is not None
                and self.stamp+MAX_MOVING_AGE-self.clock() < SCENE_INTERVAL):
            return None
        start, frame = self.latest or self._capture(guard, held=held)
        self.latest = None
        if frame is None:
            return None
        # 从上一张有效画面的采集开始计时，连续慢帧不能叠加行走距离。
        deadline = start + 1.
        if held:
            deadline = min(start, self.stamp if self.stamp is not None else start) + MAX_MOVING_AGE
        if self.clock() >= deadline:
            return None
        if self.pending is None:
            self.pending = self.pool.submit(self.match, frame)
        checked = start
        while not self.pending.done() or (held and self.clock()-checked >= SCENE_INTERVAL):
            guard()
            now = self.clock()
            if now >= deadline:
                return None
            if held and now-checked >= SCENE_INTERVAL:
                # 探测取帧本身也会阻塞。剩余不足一轮时先松键，不再排入新画面。
                if deadline-now < SCENE_INTERVAL:
                    return None
                self.latest = self._capture(guard)
                checked, fresh = self.latest
                if fresh is None:
                    return None
                if self.pending.done():
                    break
            self._tick(deadline)
        guard()
        pose = self.pending.result()
        self.pending = None
        if self.clock() >= deadline:
            return None
        result = self.publish(frame, pose)
        guard()
        if self.clock() >= deadline:
            return None
        if self.commit is not None:
            self.commit(pose)
        # 同帧的其他观察只能随有效定位发布。不能把已预取的下一幅画面当作本次位置。
        self.stamp = start
        if result is not None:
            self.frame = frame
        return result

    def fresh(self):
        return self.stamp is not None and 0 <= self.clock()-self.stamp < MAX_MOVING_AGE

    def _tick(self, deadline):
        # Future.result 的 TimeoutError 也可能来自定位器本身，必须原样传播。
        wait((self.pending,), timeout=max(0., min(.008, deadline-self.clock())))
