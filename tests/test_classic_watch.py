import threading
import time
import unittest
from types import SimpleNamespace as Obj
from unittest.mock import Mock, patch

from src.daily_flow import classic_watch as watch
from src.daily_flow.classic_combat import ClassicPlayer
from src.daily_flow.modules import combat


class Source:
    def __init__(self, cap):
        self.cap, self.size = cap, (3840, 2160)
        self.latest = None
        self.closed = False
        self.ready = threading.Event()

    def close(self):
        self.closed = True
        self.ready.set()


class WatchTest(unittest.TestCase):
    def setUp(self):
        cap = Obj(hwnd_window=object(), capture_hwnd=9)
        native = Obj(target=9, hwnd_window=cap.hwnd_window, size=(3840, 2160))
        self.options = dict.fromkeys(combat.OPTIONAL.values(), True)
        self.task = Obj(executor=Obj(method=cap), enabled=True, config=self.options, log_info=Mock())
        self.source = Source(cap)
        self.sender = Obj(pause=Mock(), check=Mock(), defending=False, casting=Mock(return_value=False))
        self.dispatch = Mock()
        self.guard = Mock()
        self.player = ClassicPlayer()
        self.w = self.player.defence_watch(self.task, native, self.sender, self.dispatch, self.guard)
        self.w.detector.observe_region = Mock(return_value=Obj(parry=True, dodge=False))
        self.subscribe = self.enterContext(patch.object(watch, 'subscribe', return_value=self.source))
        self.front = self.enterContext(patch.object(watch, 'foreground', return_value=True))
        self.cover = self.enterContext(patch.object(combat, '_cursor_covered', return_value=False))
        self.enterContext(patch.object(watch, 'HOLD', 0))      # 除了专门核对等待的那几条，看到就到点
        self.addCleanup(self.w.finish)

    def start(self, **kwargs):
        self.w.resume(dict({'page': 'combat'}, **kwargs), self.options, time.perf_counter())

    def hit(self):
        self.w.process(time.perf_counter(), None)
        if self.w.waiting:
            self.w.press()

    def test_presses_only_when_the_hit_is_near(self):
        now = 100.
        with patch.object(watch, 'HOLD', .3), patch.object(watch, 'perf_counter', lambda: now):
            self.w.source, self.w.since = self.source, now
            fresh = lambda: setattr(self.w, 'context', ({'page': 'combat'}, now)) or self.w.live.set()
            fresh()
            self.w.process(now, None)
            now = 100.25
            fresh()
            self.w.press()
            self.dispatch.assert_not_called()       # 星刚亮，按了也护不到打过来的时候
            now = 100.31
            fresh()
            self.w.press()
            self.dispatch.assert_called_once()
            self.assertIsNone(self.w.waiting)
            now = 101.
            fresh()
            self.w.process(now, None)
            now = 101.33
            self.w.live.clear()                     # 主线程正好在换画面，先不按也不丢
            self.w.press()
            self.assertIsNotNone(self.w.waiting)
            now = 101.46
            fresh()
            self.w.press()
            self.dispatch.assert_called_once()      # 错过太久就算了
            self.assertIsNone(self.w.waiting)
            self.w.source = None

    def simulated_watch(self):
        self.now = 10.
        self.enterContext(patch.object(watch, 'perf_counter', lambda: self.now))
        self.enterContext(patch.object(watch, 'HOLD', .3))
        self.w.source, self.w.since = self.source, self.now
        self.addCleanup(setattr, self.w, 'source', None)
        self.w.resume({'page': 'combat'}, self.options, self.now)
        self.inputs = []

        def dispatch(kind, check, before_press=lambda: None):
            check()
            self.now += self.delay
            before_press()
            self.inputs.append((kind, self.now))

        self.delay = 0
        self.dispatch.side_effect = dispatch

    def test_opposite_during_manual_wait_keeps_sample_time(self):
        self.simulated_watch()
        self.w.queue('parry', self.now)
        self.w.context = {'page': 'combat'}, 10.1
        self.now = 10.3

        def wait(kind, check, before_press):
            self.now = 10.38
            self.source.latest = 1, 10.36, None
            self.w.detector.observe_region.return_value = Obj(parry=False, dodge=True)
            before_press()
            self.inputs.append((kind, self.now))

        send = self.dispatch.side_effect
        self.dispatch.side_effect = wait
        self.w.press()
        self.assertEqual(self.inputs, [])
        self.dispatch.side_effect = send
        self.w.resume({'page': 'combat'}, self.options, self.now)
        self.now = 10.65
        self.w.press()
        self.assertEqual(self.inputs, [])
        self.now = 10.66
        self.w.press()
        self.assertEqual(self.inputs, [('dodge', 10.66)])

    def test_cover_after_manual_wait_only_skips_one_press(self):
        self.simulated_watch()
        self.w.queue('parry', self.now)
        self.now += .3
        send = self.dispatch.side_effect
        self.dispatch.side_effect = combat.CursorCovered('遮挡')
        self.w.press()
        self.assertFalse(self.w.sent)
        self.assertEqual(self.w.keys['parry'], 0)
        self.dispatch.side_effect = send
        self.w.resume({'page': 'combat'}, self.options, self.now)
        self.w.queue('parry', self.now)
        self.now += .3
        self.w.press()
        self.assertEqual(self.inputs, [('parry', self.now)])

    def test_manual_release_after_either_deadline(self):
        self.simulated_watch()
        for age, delay in ((.3, .06), (.01, .16)):
            self.w.queue('parry', self.now)
            self.now += .3
            self.w.context = {'page': 'combat'}, self.now-age
            self.delay = delay
            self.w.press()
            self.assertEqual(self.inputs, [])
            self.assertFalse(self.w.sent)

    def test_new_opposite_replaces_pending_at_its_own_due_time(self):
        self.simulated_watch()
        self.w.process(self.now, None)
        self.now = 10.1
        self.w.detector.observe_region.return_value = Obj(parry=False, dodge=True)
        self.w.process(self.now, None)
        self.now = 10.3
        self.w.press()
        self.assertEqual(self.inputs, [])
        self.w.resume({'page': 'combat'}, self.options, self.now)
        self.now = 10.4
        self.w.press()
        self.assertEqual(self.inputs, [('dodge', 10.4)])

    def test_main_opposite_even_if_new_action_is_disabled(self):
        self.simulated_watch()
        self.w.queue('parry', self.now)
        self.now += .3
        self.w.park()
        self.options[combat.OPTIONAL['dodge']] = False
        self.w.resume(dict(page='combat', dodge=True), self.options, self.now)
        if self.w.waiting:
            self.w.press()
        self.assertEqual(self.inputs, [])

    def test_a_fresh_ultimate_is_not_interrupted(self):
        self.start()
        self.sender.casting.return_value = True
        self.hit()
        self.dispatch.assert_not_called()
        self.sender.casting.return_value = False
        self.hit()
        self.dispatch.assert_called_once()

    def test_main_loop_hands_its_sight_over(self):
        self.assertFalse(self.w.queue('parry', 1.))     # 没有在看，主循环自己按
        self.start()
        with patch.object(watch, 'HOLD', 9.):
            stamp = time.perf_counter()
            self.assertTrue(self.w.queue('parry', stamp))
            self.assertTrue(self.w.queue('parry', stamp+.05))
            self.assertEqual(self.w.waiting, ('parry', stamp+9.))
            self.assertTrue(self.w.queue('dodge', stamp+.1))
            self.assertEqual(self.w.waiting, ('dodge', stamp+.1+9.))
        self.w.stop()
        self.assertIsNone(self.w.waiting)

    def test_both_orders(self):
        for main_first in (True, False):
            with self.subTest(main_first=main_first):
                self.start()
                self.w.sent.clear()
                self.dispatch.reset_mock()
                if not main_first:
                    self.hit()
                self.w.park()
                if not self.w.duplicate('parry', time.perf_counter()):
                    self.dispatch('parry')
                    self.w.sent['parry'] = time.perf_counter()
                self.start()
                self.hit()
                self.dispatch.assert_called_once()

    def test_conflict_and_alternate(self):
        self.start(dodge=True)
        self.hit()
        self.w.park()
        self.start()
        self.w.detector.observe_region.return_value = Obj(parry=True, dodge=True)
        self.hit()
        self.dispatch.assert_not_called()
        for gold in (True, False):
            self.w.detector.observe_region.return_value = Obj(parry=gold, dodge=not gold)
            self.hit()
        self.assertEqual([c.args[0] for c in self.dispatch.call_args_list], ['parry', 'dodge'])

    def test_simple_and_cinematic(self):
        self.player.simple_seen = True
        self.start()
        self.player.simple_seen = False
        for page in ('cinematic', 'unknown', 'settlement'):
            self.start(page=page)
        self.start(bridged=True)
        self.subscribe.assert_not_called()

    def test_guards(self):
        self.start()
        for obj, key, value in ((self.front, 'return_value', False), (self.cover, 'return_value', True),
                                (self.source.cap, 'capture_hwnd', 3),
                                (self.source, 'size', (1920, 1080))):
            with self.subTest(key=key), patch.object(obj, key, value):
                self.hit()                      # 只是这一下不按，不能把整场停掉
        self.dispatch.assert_not_called()
        self.front.return_value, self.cover.return_value = True, False
        self.dispatch.side_effect = lambda kind, check, before_press: check()
        for reason in ('F10', 'manual takeover', 'paused', 'lease expired'):
            with self.subTest(reason=reason), self.assertRaisesRegex(RuntimeError, reason):
                self.guard.side_effect = RuntimeError(reason)
                self.hit()
        self.guard.side_effect = self.dispatch.side_effect = None
        self.dispatch.reset_mock()
        self.sender.defending = True
        self.hit()
        self.sender.defending = False
        self.w.context = {'page': 'combat'}, time.perf_counter()-.36
        self.hit()
        self.dispatch.assert_not_called()

    def test_f10_after_release(self):
        from src.daily_flow.key_runtime import check_key_runtime
        self.start()
        self.task._f10_run = self.task.start_time = object()
        self.dispatch.side_effect = lambda kind, check, before_press: check()
        self.guard.side_effect = lambda: check_key_runtime(self.task)
        with self.assertRaisesRegex(Exception, 'F10'):
            self.hit()
        self.assertFalse(self.w.sent)

    def test_main_parks_while_worker_dispatches(self):
        self.start()
        entered = threading.Event()
        release = threading.Event()

        def send(*args):
            entered.set()
            release.wait(.15)

        self.dispatch.side_effect = send
        self.source.latest = 1, time.perf_counter(), None
        self.source.ready.set()
        self.assertTrue(entered.wait(1))
        release.set()
        self.w.park()
        self.assertTrue(self.w.duplicate('parry', time.perf_counter()))
        self.dispatch.assert_called_once()
        self.sender.pause.assert_called_once()

    def test_reconnect_and_end(self):
        self.start()
        thread = self.w.thread
        start = time.perf_counter()
        self.w.stop()  # read_frame release callback
        self.assertFalse(thread.is_alive())
        self.assertLess(time.perf_counter()-start, .2)
        self.assertTrue(self.source.closed)
        self.hit()
        self.dispatch.assert_not_called()

    def test_switch_off(self):
        self.start()
        self.task.enabled = False
        self.w.thread.join(.2)
        self.assertFalse(self.w.thread.is_alive())

    def test_error_stops(self):
        self.start()
        self.guard.side_effect = RuntimeError('F10')
        self.dispatch.side_effect = lambda kind, check, before_press: check()
        self.source.latest = 1, time.perf_counter(), None
        self.source.ready.set()
        self.w.thread.join(.2)
        self.assertFalse(self.w.thread.is_alive())
        with self.assertRaisesRegex(RuntimeError, 'F10'):
            self.w.park()
        self.assertFalse(self.w.sent)

    def test_a_slow_frame_during_the_press_does_not_end_the_fight(self):
        self.start()

        def slow(kind, check, before_press):
            before_press()
            self.w.context = self.w.context[0], time.perf_counter()-.5
            check()

        self.dispatch.side_effect = slow
        self.hit()
        self.assertIn('parry', self.w.sent)

    def test_summary_goes_to_the_task_log(self):
        self.start()
        self.hit()
        self.w.finish()
        self.assertIn('化解按了 1 次，闪避按了 0 次', self.task.log_info.call_args.args[0])
