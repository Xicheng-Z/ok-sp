"""经典模式的预警。后台只看战斗区缩图，比主循环看得勤；按键仍走主循环那条路。"""
from threading import Event, Lock, Thread
from time import perf_counter

from src.daily_flow.classic_alert import VisualFlashDetector, STRATEGY_AUTO, STRATEGY_VISUAL
from src.daily_flow.modules import combat
from src.wgc_glance import subscribe


# 五场录像 40 次闪避：按下后约 0.42 秒内打到才躲得开，星亮到打中多在 0.42～0.83 秒。
# 一看到就按有一半已经过期，所以从看到星的那张画面算起，等一会儿再按。
HOLD = .3
LATE = .15  # 到点时主线程正在换画面，最多再等这么久


def foreground(native):
    import win32gui
    if win32gui.GetForegroundWindow() != native.target:
        return False
    x, y = win32gui.ScreenToClient(native.target, win32gui.GetCursorPos())
    return 0 <= x < native.size[0] and 0 <= y < native.size[1]


class _SkipPress(Exception):
    """等玩家松键时错过了预警，只取消本次输入。"""


def opposite(kind):
    return 'dodge' if kind == 'parry' else 'parry'


class DefenceWatch:
    """主循环换画面前先 park，认完再 resume。只有两者之间，后台才可以按键。"""

    def __init__(self, task, native, player, sender, dispatch, guard):
        self.task, self.native, self.player = task, native, player
        self.sender, self.dispatch, self.guard = sender, dispatch, guard
        self.lock = Lock()
        self.source = self.thread = self.context = self.error = self.waiting = None
        self.sent = {}
        self.detector = VisualFlashDetector(cooldown=0)
        self.keys = dict(parry=0, dodge=0)
        self.looks = 0
        self.last = 0
        self.seconds = 0.
        self.live = Event()

    def park(self):
        with self.lock:
            self.live.clear()
            self.context = None
            if self.error:
                raise self.error

    def eligible(self, state, options):
        return (state['page'] == 'combat' and not state.get('bridged')
                and not (state.get('parry') and state.get('dodge'))
                and getattr(self.task, 'enabled', True)
                and not self.player.simple_seen and not getattr(self.task, '_simple', False)
                and self.player.detector.strategy in (STRATEGY_VISUAL, STRATEGY_AUTO)
                and any(options.get(k) is True for k in combat.OPTIONAL.values())
                and not getattr(self.native, 'is_background', False)
                and not getattr(self.native, 'is_child_session', False))

    def resume(self, state, options, taken):
        if not self.eligible(state, options):
            self.stop()
            return
        if self.source is None:
            self.source = subscribe(self.task.executor.method)
            if self.source is None:
                return
            self.started = perf_counter()
            self.last = 0
            self.since = taken
            self.thread = Thread(target=self._run, name='ClassicDefence')
            self.thread.start()
        with self.lock:
            if self.waiting and state.get(opposite(self.waiting[0])):
                self.waiting = None
            self.context = state, taken
            self.live.set()

    def queue(self, kind, stamp):
        """主循环看到的星也交给这里按。没有在看就返回 False，由主循环自己按。"""
        if self.source is None or self.source.closed:
            return False
        with self.lock:
            if self.waiting is None or self.waiting[0] != kind:
                self.waiting = kind, stamp+HOLD
        return True

    def duplicate(self, action, now):
        return now - self.sent.get(action, -1e9) < self.player.detector.visual.cooldown

    def check(self):
        """按住的那一下一直看着：急停、丢了焦点或玩家接手，马上松开。"""
        self.guard()
        if self.source.closed:
            raise RuntimeError('经典预警已停')
        self.sender.check()

    def allowed(self, kind, state, now):
        options = self.player.options(self.task)
        return (self.eligible(state, options) and options.get(combat.OPTIONAL[kind]) is True
                and not self.duplicate(kind, now))

    def ready(self, kind, state, taken):
        """画面旧了、窗口被挡、玩家正在自己防御都是平常事：这一下不按就行，不算任务出错。"""
        cap, now = self.task.executor.method, perf_counter()
        return (not state.get(opposite(kind)) and self.allowed(kind, state, now) and now-taken <= .35
                and not self.sender.defending and not self.sender.casting()
                and self.source.cap is cap and self.source.size == self.native.size
                and cap.hwnd_window is self.native.hwnd_window and cap.capture_hwnd == self.native.target
                and foreground(self.native) and not combat._cursor_covered(self.native))

    def _unseen(self):
        item = self.source.latest
        if item and item[0] > self.last:
            self.last = item[0]
            return item

    def _observe(self, stamp, sample):
        self.looks += 1
        return self.detector.observe_region(sample, stamp)

    def process(self, stamp, sample):
        reading = self._observe(stamp, sample)
        if reading.parry == reading.dodge or not self.live.wait(.05):
            return
        kind, other = ('parry', 'dodge') if reading.parry else ('dodge', 'parry')
        with self.lock:
            if self.context is None:
                return
            state, now = self.context[0], perf_counter()
            if not (self.since <= stamp <= now and now-stamp <= .09):
                return
            if self.waiting and self.waiting[0] == other and stamp >= self.waiting[1]-HOLD:
                self.waiting = None
            if self.waiting is None and not state.get(other) and self.allowed(kind, state, now):
                self.waiting = kind, stamp+HOLD

    def press(self):
        """到时候了才按。等的这一会儿换了场面、玩家自己按过或窗口没了，就不按。"""
        with self.lock:
            if not self.waiting:
                return
            kind, due = self.waiting
            now = perf_counter()
            if now < due:
                return
            if now > due+LATE:
                self.waiting = None
                return
            if self.context is None or not self.live.is_set():
                return      # 主线程正在换画面，下一圈再看
            self.waiting = None
            if not self.ready(kind, *self.context):
                return

            def before_press():
                # 控制器已等完手动键。持键后的 check 仍只负责急停和接管。
                state, taken = self.context
                item = self._unseen()
                if item:
                    _, stamp, sample = item
                    reading = self._observe(stamp, sample)
                    other = opposite(kind)
                    if stamp >= due-HOLD and getattr(reading, other):
                        if not getattr(reading, kind) and self.allowed(other, state, perf_counter()):
                            self.waiting = other, stamp+HOLD
                        raise _SkipPress
                now = perf_counter()
                if self.sender.casting() or state.get(opposite(kind)) or now-taken > .35 or now > due+LATE:
                    raise _SkipPress

            self.sender.pause()
            try:
                self.dispatch(kind, self.check, before_press)
            except (_SkipPress, combat.CursorCovered):
                return
            self.sent[kind] = perf_counter()
            self.keys[kind] += 1

    def _run(self):
        source = self.source
        try:
            while not source.closed and getattr(self.task, 'enabled', True):
                pending = self.waiting
                source.ready.wait(min(.04, max(.002, pending[1]-perf_counter())) if pending else .04)
                source.ready.clear()
                if source.closed:
                    break
                item = self._unseen()
                if item:
                    _, stamp, sample = item
                    self.process(stamp, sample)
                if self.waiting:
                    self.press()
        except Exception as error:
            if not source.closed:
                self.error = error
        finally:
            source.close()

    def stop(self):
        self.live.clear()
        if self.source is not None:
            self.source.close()
            self.thread.join()
            self.seconds += perf_counter() - self.started
            self.thread = self.source = None
        self.context = self.waiting = None

    def finish(self):
        self.stop()
        if self.seconds:
            self.task.log_info(f'经典模式看预警：每秒看 {self.looks/self.seconds:.0f} 次，'
                               f'化解按了 {self.keys["parry"]} 次，闪避按了 {self.keys["dodge"]} 次')
