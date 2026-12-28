"""打轴定时按键。用模拟时钟核对时刻，真线程只核对顺序和松键。"""
import threading
import unittest
from types import SimpleNamespace
from unittest.mock import patch

from src.daily_flow import axis, axis_sender
from src.daily_flow.axis_play import Play, Seen
from src.daily_flow.axis_sender import Sender, Timing
from src.daily_flow.modules import combat
from tests.test_combat_parry_timing import Sim


class Scheduled(Sender):
    """把发送线程的等待交给测试里的时钟。"""
    def start(self, guard):
        self.guard = guard
        self.alarm = None

    def fill(self, *args):
        events = super().fill(*args)
        self.run_due()
        return events

    def run_due(self):
        if self.alarm:
            self.alarm.cancel()
        with self.wake:
            try:
                delay = self._step()
                while delay == 0:
                    delay = self._step()
                if delay is not None:
                    self.alarm = axis_sender.Timer(delay, self.run_due)
                    self.alarm.start()
            except BaseException as error:
                self.error = error
                self._release()

    def pause(self):
        if self.alarm:
            self.alarm.cancel()
        super().pause()


class ClockTests(unittest.TestCase):
    def setUp(self):
        self.sim = Sim()
        from tests import test_combat_parry_timing as timing
        self.enterContext(patch.object(timing, 'BUTTONS', timing.BUTTONS | set('1234f')))
        self.journal = SimpleNamespace(assert_clear=lambda: None)
        self.enterContext(patch.object(axis_sender, 'perf_counter', lambda: self.sim.now))
        self.enterContext(patch.object(axis_sender, 'Timer', self.sim.timer))
        self.enterContext(patch.object(combat, '_cursor_covered', lambda _: False))
        self.enterContext(patch.object(combat, '_controller', self.controller))

    def controller(self, native, guard, *, own_left):
        self.assertEqual(own_left, 'left' in self.sim.down)
        guard()
        return lambda key: (self.sim, key)

    def begin(self, steps):
        self.play = Play(axis.parse('队伍: 灰姑娘, 汀思黎, 库拉蒂\n'+steps))
        self.sender = Scheduled(self.play, None, self.journal, Timing())
        self.sender.start(lambda: None)
        self.addCleanup(self.sender.close)

    def frame(self, t, slot=1, **icons):
        self.sim.advance(t)
        events = self.sender.fill(Seen(slot, **icons), False, False)
        self.assertTrue(all(t <= e.at <= t+.5 for e in events))

    def test_uneven_frames_do_not_move_taps_holds_or_switch(self):
        self.begin('1 普攻 0.23秒, 等待 0.13秒, 长按普攻 0.19秒, 等待 0.03秒, 长按技能 0.21秒\n2 普攻 1秒')
        for t in (0, .05, .21, .31, .49, .89):
            self.frame(t, skill=True)
        self.assertEqual(self.sim.events, [
            (0, 'down', 'left'), (.05, 'up', 'left'), (.1, 'down', 'left'), (.15, 'up', 'left'),
            (.2, 'down', 'left'), (.23, 'up', 'left'), (.36, 'down', 'left'), (.55, 'up', 'left'),
            (.58, 'down', 'e'), (.79, 'up', 'e'), (.79, 'down', '2'), (.84, 'up', '2')])
        self.assertLess(self.sender.timing.largest, .02)

    def test_hold_across_switches_and_retry_without_following_a_failed_switch(self):
        self.begin('1 普攻 0.1秒, 按住普攻\n2 奇袭\n3 等待 0.17秒, 松开普攻, 等待 1秒')
        for t, slot in [(0, 1), (.21, 1), (.36, 1), (.51, 2), (.7, 2), (.91, 3), (1.12, 3)]:
            self.frame(t, slot)
        self.assertEqual(self.sim.events, [
            (0, 'down', 'left'), (.05, 'up', 'left'), (.1, 'down', 'left'),
            (.1, 'down', '2'), (.15, 'up', '2'), (.36, 'down', '2'), (.41, 'up', '2'),
            (.78, 'down', '3'), (.83, 'up', '3'), (1.08, 'up', 'left')])
        self.assertFalse(self.sim.down)

    def test_new_picture_invalidates_a_skill_and_a_finisher_needs_its_own_picture(self):
        self.begin('1 等待 0.37秒, 技能, 处决, 等待 1秒')
        self.frame(0)
        self.frame(.2, skill=True)
        self.assertIn('e', [e.key for e in self.sender.queue])
        self.frame(.3)
        self.frame(.41, skill=False)
        self.frame(.57, skill=True)
        self.sim.advance(.95)
        self.assertEqual([k for _, kind, k in self.sim.events if kind == 'down'], ['left', 'e'])

    def test_lit_skill_or_ultimate_can_follow_a_wait_but_only_once(self):
        for step, key in [('技能', 'e'), ('绝技', 'q'), ('长按技能 0.08秒, 技能', 'e')]:
            with self.subTest(step):
                play = Play(axis.parse(f'队伍: 灰姑娘\n1 等待 0.31秒, {step}, 等待 1秒'))
                play.plan(Seen(1), 0., False)
                events = play.plan(Seen(1, skill=True, ultimate=True), .18, False)
                self.assertEqual([(e.at, e.key) for e in events if e.down], [(.31, key)])

    def test_simple_attack_expires_at_the_old_limit(self):
        self.begin('1 普攻 1秒')
        self.sender.fill(Seen(1), True, False)
        self.sim.advance(.11)
        self.assertEqual(self.sim.events, [(0, 'down', 'left'), (.1, 'up', 'left')])

    def test_a_full_gauge_needs_another_picture(self):
        self.begin('1 等待 0.08秒, 普攻到充满\n2 等待 1秒')
        self.frame(0, full=True)
        self.frame(.17)
        self.assertEqual(self.sim.events, [(.17, 'down', 'left')])
        self.frame(.34, full=True)
        self.assertEqual(self.sim.events[-1], (.34, 'down', '2'))

    def test_pause_cancels_the_next_key_and_keeps_unspent_time(self):
        self.begin('1 长按普攻 0.28秒\n2 等待 1秒')
        self.frame(0)
        self.sim.advance(.12)
        self.sender.pause()
        self.assertFalse(self.sim.down)
        self.frame(1.1)
        self.sim.advance(1.35)
        self.assertEqual(self.sim.events, [(0, 'down', 'left'), (.12, 'up', 'left'),
                                          (1.1, 'down', 'left'), (1.26, 'up', 'left'),
                                          (1.26, 'down', '2'), (1.31, 'up', '2')])

    def test_no_more_pictures_releases_the_button(self):
        self.begin('1 长按普攻 1秒')
        self.frame(0)
        self.frame(.16)
        self.sim.advance(.47)
        self.assertEqual(self.sim.events, [(0, 'down', 'left'), (.46, 'up', 'left')])

    def test_report_is_for_dispatched_keys_only(self):
        timing = Timing()
        for diff in (.001, .003, .008):
            timing.record(diff)
        self.assertEqual(timing.report(), '打轴计时：按下和松开共 3 次，最大偏差 8.00 毫秒，平均偏差 4.00 毫秒')


class ThreadTests(unittest.TestCase):
    def test_timer_can_release_even_when_press_is_blocked(self):
        unblock, up = threading.Event(), threading.Event()
        events = []

        def press(key):
            events.append(('按', key))
            unblock.wait(3)

        def release(key):
            events.append(('松', key))
            up.set()

        device = SimpleNamespace(press=press, release=release)
        play = Play(axis.parse('队伍: 灰姑娘\n1 长按普攻 3秒'))
        sender = Sender(play, None, SimpleNamespace(assert_clear=lambda: None), Timing())
        with patch.object(combat, '_controller', lambda *a, **k: lambda key: (device, key)), \
                patch.object(combat, '_cursor_covered', lambda _: False):
            sender.start(lambda: None)
            try:
                sender.fill(Seen(1), False, False)
                self.assertTrue(up.wait(2))
            finally:
                unblock.set()
                sender.close()
        self.assertEqual(events, [('按', 'left'), ('松', 'left'), ('松', 'left')])

    def test_guard_errors_stop_the_thread_and_release_all_keys(self):
        for reason in ('按下 F10', '窗口失焦', '手动按键', '租约失效'):
            with self.subTest(reason):
                down, up, stop = threading.Event(), threading.Event(), threading.Event()
                events = []

                def guard():
                    if stop.is_set():
                        raise RuntimeError(reason)

                def press(key):
                    events.append(('按', key))
                    if key == '2':
                        down.set()

                def release(key):
                    events.append(('松', key))
                    if key == 'left':
                        up.set()

                device = SimpleNamespace(press=press, release=release)
                play = Play(axis.parse('队伍: 灰姑娘, 汀思黎\n1 按住普攻\n2 等待 1秒, 松开普攻'))
                sender = Sender(play, None, SimpleNamespace(assert_clear=lambda: None), Timing())
                with patch.object(combat, '_controller', lambda *a, **k: lambda key: (device, key)), \
                        patch.object(combat, '_cursor_covered', lambda _: False):
                    sender.start(guard)
                    sender.fill(Seen(1), False, False)
                    self.assertTrue(down.wait(2))
                    stop.set()
                    self.assertTrue(up.wait(2))
                    with self.assertRaisesRegex(RuntimeError, reason):
                        sender.close()
                    self.assertEqual(events[:2], [('按', 'left'), ('按', '2')])
                    self.assertCountEqual(events[2:], [('松', 'left'), ('松', '2')])
                    self.assertFalse(sender.thread.is_alive())
