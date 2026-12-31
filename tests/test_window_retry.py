"""窗口恢复只读等待，使用假时钟，不连接游戏。"""
from types import SimpleNamespace
import unittest
from unittest.mock import Mock

from src.daily_flow.window_retry import (
    INTERRUPTIONS, RetryExhausted, WindowRetry, WindowTemporarilyBlocked, blocked, hard_stop,
)


class WindowWaitTests(unittest.TestCase):
    def setUp(self):
        INTERRUPTIONS.clear()
        self.addCleanup(INTERRUPTIONS.clear)
        self.now = 0.
        self.status = []
        self.task = SimpleNamespace(sleep=self.sleep, info_set=lambda _, text: self.status.append(text))
        self.retry = WindowRetry(self.task, clock=lambda: self.now)
        self.probe = Mock(return_value='失焦')

    def sleep(self, seconds):
        self.assertGreater(seconds, 0)
        self.assertLessEqual(seconds, .5)
        self.now += seconds

    def test_key_is_released_before_first_probe(self):
        from src.daily_flow.key_runtime import hold_keys
        events = []
        keyboard = SimpleNamespace(press=lambda k: events.append('down'), release=lambda k: events.append('up'))

        def guard():
            if events:
                raise blocked('切窗', probe=lambda: events.append('probe'))

        with self.assertRaises(WindowTemporarilyBlocked) as caught:
            hold_keys(lambda k: (keyboard, k), ('f',), .06, guard)
        self.assertEqual(caught.exception.pressed_keys, ('f',))
        self.retry.pause(caught.exception)
        self.assertEqual(events, ['down', 'up'] + ['probe'] * 5)

    def test_short_and_near_limit_recovery_need_two_stable_seconds(self):
        for at in (3., 117.5, 118.):
            with self.subTest(at=at):
                self.now = 0.
                self.status.clear()
                self.probe.side_effect = lambda: '失焦' if self.now < at else None
                self.retry.pause(blocked('切窗', probe=self.probe))
                self.assertEqual(self.now, at + 2)
                self.assertIn('已暂停，等待游戏窗口恢复（剩余 120 秒）', self.status)
                self.assertIn('剩余 119 秒', self.status[1])
                self.assertIsNone(INTERRUPTIONS.deadline)

    def test_over_limit_does_not_restart_outer_timer(self):
        self.probe.side_effect = lambda: '遮挡' if self.now < 118.5 else None
        with self.assertRaisesRegex(RetryExhausted, '等待游戏窗口恢复超时'):
            self.retry.pause(blocked('切窗', probe=self.probe))
        self.assertEqual(self.now, 120.)
        self.assertFalse(WindowRetry(self.task, clock=lambda: self.now).wait(self.probe))
        self.assertEqual(self.now, 120.)

    def test_task_and_daily_deadlines(self):
        for task_end, daily_end in ((5.25, 12.), (9., 3.75)):
            with self.subTest(task_end=task_end):
                self.now = 0.
                INTERRUPTIONS.clear()
                gateway = SimpleNamespace(deadline=daily_end, clock=lambda: self.now,
                                          expired=lambda: self.now >= daily_end)
                self.task.within = SimpleNamespace(_window_gateway=gateway)
                self.retry.remaining = lambda: task_end - self.now
                with self.assertRaisesRegex(RuntimeError, '超时'):
                    self.retry.pause(blocked('切窗', probe=self.probe))
                self.assertEqual(self.now, min(task_end, daily_end))

    def test_f10_or_takeover_during_pause(self):
        for reason in ('F10', '检测到手动接管'):
            with self.subTest(reason=reason):
                INTERRUPTIONS.clear()
                self.now = 0.

                def check():
                    if self.now >= 1.5:
                        raise hard_stop(reason)

                self.retry.check = check
                with self.assertRaisesRegex(RuntimeError, reason):
                    self.retry.pause(blocked('切窗', probe=self.probe))
                self.assertEqual(self.now, 1.5)
                self.assertFalse(INTERRUPTIONS.resumable())

    def test_takeover_after_user_released_buttons(self):
        for presses in ({1.5}, {1.5, 2., 2.5, 3.}, {1., 2., 3.5}):
            with self.subTest(presses=presses):
                self.now = 0.
                self.probe.side_effect = lambda: ('失焦' if self.now == 0 else
                                                 '等待松开按键和鼠标' if self.now in presses else None)
                self.retry.pause(blocked('切窗', probe=self.probe))
                self.assertIsNone(INTERRUPTIONS.hard_stop)
                self.assertEqual(self.now, max(presses) + .5 + 2.)

    def test_holding_until_deadline_times_out(self):
        self.probe.side_effect = lambda: None if self.now < 1 else '等待松开按键和鼠标'
        with self.assertRaises(RetryExhausted):
            self.retry.pause(blocked('切窗', probe=self.probe))
        self.assertEqual(self.now, 120.)
        self.assertIsNone(INTERRUPTIONS.hard_stop)

    def test_window_closed_while_waiting(self):
        self.probe.side_effect = ['失焦', RuntimeError('窗口已关闭')]
        with self.assertRaisesRegex(RuntimeError, '窗口已关闭'):
            self.retry.pause(blocked('切窗', probe=self.probe))
        self.assertEqual(self.now, .5)

    def test_read_again_after_window_change_without_input(self):
        self.probe.side_effect = ['失焦', None, None, None, None, None]
        read = Mock(side_effect=[blocked('切窗', probe=self.probe), '新的页面'])
        self.assertEqual(self.retry.read(read), '新的页面')
        self.assertEqual(read.call_count, 2)
        self.assertEqual(self.now, 2.5)
