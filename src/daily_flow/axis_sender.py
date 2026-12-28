"""打轴的定时按键。只执行最近一帧排好的动作，不在发送线程里读画面。"""
from collections import deque
from threading import Condition, Lock, Thread, Timer
from time import perf_counter, sleep

from src.daily_flow.axis_play import Event
from src.daily_flow.modules import combat
from src.daily_flow.reconnect import offline

TICK = .016     # Windows 上带时限的等锁要到下一个时钟刻度才醒，最多晚这么久
FRESH = .5      # 按键前核对领取记录没有待核验的，这么久以内查过就不再查


class Timing:
    def __init__(self):
        self.count = self.total = self.largest = 0

    def record(self, difference):
        self.count += 1
        self.total += difference
        self.largest = max(self.largest, difference)

    def report(self):
        mean = self.total/max(1, self.count)
        return f'打轴计时：按下和松开共 {self.count} 次，最大偏差 {self.largest*1000:.2f} 毫秒，平均偏差 {mean*1000:.2f} 毫秒'


class Sender:
    def __init__(self, play, native, journal, timing):
        self.play, self.native, self.journal, self.timing = play, native, journal, timing
        self.wake = Condition()
        self.queue = deque()
        self.keys = {}
        self.lock = Lock()
        self.timer = self.error = self.thread = None
        self.until = 0.
        self.cleared = -1e9
        self.before, self.lost = offline(), 0.
        self.closed = False
        self.attacks = self.presses = 0

    def start(self, guard):
        self.guard = guard
        self.thread = Thread(target=self._loop, name='AxisSender', daemon=True)
        self.thread.start()

    def check(self):
        if self.error:
            raise self.error

    def now(self):
        """不含断线的时间。断线秒数只有主线程读得到，恢复时由它记下。"""
        return perf_counter()-self.lost

    def reconnected(self):
        """断线时键已松开、计划已清空。从断线前那一刻接着走，领取记录重新核对。"""
        with self.wake:
            self.lost, self.cleared = offline()-self.before, -1e9
            self.play.reconnected()

    def fill(self, seen, simple, clicked):
        with self.wake:
            self.check()
            now = self.now()
            events = self.play.plan(seen, now, simple)
            # 点按还没结束时保留原定松键时刻。持续按住的键每帧都要重新确认。
            keep = {e.key for e in events if e.at == now}
            for key in tuple(self.keys):
                if clicked and key == 'left':
                    events.insert(0, Event(now, key, False, self.play.track.n))
                    continue
                if key in keep:
                    continue
                up = next((e for e in self.queue if e.key == key and not e.down), None)
                if up and up.at <= now+.05 and up.n == self.play.track.n:
                    events.insert(0, up)
                else:
                    events.insert(0, Event(now, key, False, self.play.track.n))
            self.queue = deque(sorted(events, key=lambda e: e.at))
            with self.lock:
                self.until = now+.5
                self.renew = now+.3
            self.wake.notify()
            return events

    def _up(self, key):
        if key in self.keys:
            device, code = self.keys[key]
            device.release(code)
            del self.keys[key]
            return True

    def _release(self):
        for key in tuple(self.keys):
            try:
                self._up(key)
            except BaseException as error:
                self.error = error

    def _expire(self):
        # 后端按下或检查窗口时也可能卡住，独立松键不能等发送线程的锁。
        with self.lock:
            if not self.keys:
                self.timer = None
                return
            left = self.renew-self.now()
            if left > 0:
                try:
                    self._arm(left)
                    return
                except BaseException as error:
                    self.error = error
            self.until = 0.
            self.timer = None
            self._release()

    def _arm(self, seconds):
        self.timer = Timer(seconds, self._expire)
        self.timer.daemon = True
        self.timer.start()

    def _clear(self):
        self.journal.assert_clear()
        self.cleared = self.now()

    def _down(self, key):
        if key in self.keys:
            return False
        if self.now()-self.cleared > FRESH:
            self._clear()
        controller = combat._controller(self.native, self.guard, own_left='left' in self.keys)
        device, code = controller(key)
        self.guard()
        now = self.now()
        with self.lock:
            if now >= self.until:
                return False
            if not self.keys:
                self.renew = min(self.until, now+.3)
            if self.timer is None:
                self._arm(self.renew-now)
            self.keys[key] = device, code
        try:
            device.press(code)
            self.presses += 1
            self.attacks += int(key == 'left')
        finally:
            # 若后端按下时卡住，计时器可能已经先松过一次。
            with self.lock:
                if key not in self.keys:
                    device.release(code)
        return True

    def _step(self):
        now = self.now()
        if not self.until or now >= self.until or self.keys and now >= self.renew:
            self.pause()
            return None
        self.guard()
        if self.keys and combat._cursor_covered(self.native):
            raise combat.CursorCovered('普攻时鼠标所在位置被其他窗口遮挡')
        now = self.now()
        if not self.queue or self.queue[0].at > now:
            end = self.queue[0].at if self.queue else self.until
            if end-now > .04 and now-self.cleared > FRESH/2:
                self._clear()       # 读领取记录要几到几十毫秒，趁两次按键的空档先读
                return 0.
            return max(0., min(.025, end-now))
        event = self.queue.popleft()
        sent = True
        if event.key:
            if event.down:
                sent = self._down(event.key)
            else:
                with self.lock:
                    sent = self._up(event.key)
            if sent:
                self.timing.record(abs(self.now()-event.at))
        if self.until and sent:
            self.play.reached(event)
        return 0.

    def _doze(self, seconds):
        """快到点时放开锁，用高精度的 sleep 等。主线程换了新计划就马上回去看。"""
        end, queue = perf_counter()+seconds, self.queue
        self.wake.release()
        try:
            while self.queue is queue and (left := end-perf_counter()) > 0:
                sleep(min(left, .002))
        finally:
            self.wake.acquire()

    def _loop(self):
        with self.wake:
            try:
                while not self.closed:
                    delay = self._step()
                    if delay is None or delay > .02:
                        self.wake.wait(delay and delay-TICK)
                    elif delay:
                        self._doze(delay)
            except BaseException as error:
                self.error = error
            finally:
                with self.lock:
                    self._release()

    def pause(self):
        self.until = 0.
        # 发送线程可能还在等用户松键，已按住的键先收回。
        with self.lock:
            self._release()
        with self.wake:
            self.queue.clear()
            self.play.pause(self.now())
            self.wake.notify()
            self.check()

    def close(self):
        self.closed = True
        try:
            self.pause()
        finally:
            if self.thread:
                self.thread.join()
            if self.timer:
                self.timer.cancel()
