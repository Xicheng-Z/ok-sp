from unittest import TestCase

from src.daily_flow.modules.world_recovery import Decision, Event, Recovery


class RecoveryTests(TestCase):
    def test_discard_old_frame_and_require_a_new_pair(self):
        state = Recovery(timeout=2.)
        self.assertIs(state.observe(1., 1.2, stable=True), Decision.WAIT)
        self.assertIs(state.observe(1.4, 1.5, stable=True), Decision.READY)
        self.assertIs(state.observe(1.6, 1.7, stable=False), Decision.WAIT)
        self.assertIs(state.observe(1.8, 1.9, stable=True), Decision.READY)
        for i, event in enumerate((Event.COMBAT, Event.MENU, Event.LOST, Event.MISSING), 2):
            self.assertIs(state.interrupt(event, i), Decision.WAIT)
            self.assertIs(state.observe(i-.1, i+.1, stable=True), Decision.WAIT)
            self.assertIs(state.observe(i+.2, i+.3, stable=True), Decision.WAIT)
            self.assertIs(state.observe(i+.2, i+.4, stable=True), Decision.WAIT)
            self.assertIs(state.observe(i+.5, i+.6, stable=True), Decision.WAIT)
            self.assertIs(state.observe(i+.6, i+.7, stable=False), Decision.WAIT)
            self.assertIs(state.observe(i+.7, i+.8, stable=True), Decision.READY)

    def test_wait_deadline_crosses_events_and_stop_latches(self):
        state = Recovery(timeout=2.)
        self.assertIs(state.interrupt(Event.COMBAT, 1.), Decision.WAIT)
        self.assertIs(state.interrupt(Event.MENU, 2.), Decision.WAIT)
        self.assertIs(state.observe(2.9, 2.9, stable=False), Decision.WAIT)
        self.assertIs(state.observe(3., 3., stable=True), Decision.STOP)
        self.assertIs(state.interrupt(Event.BLOCKED, 4.), Decision.STOP)
        self.assertIs(state.observe(5., 5., stable=True), Decision.STOP)

    def test_replan_does_not_clear_budget_or_resume_from_one_frame(self):
        state = Recovery(timeout=2., max_replans=1)
        self.assertIs(state.interrupt(Event.BLOCKED, 1.), Decision.REPLAN)
        self.assertIs(state.observe(1.1, 1.2, stable=True), Decision.WAIT)
        self.assertIs(state.observe(1.3, 1.4, stable=True), Decision.READY)
        self.assertIs(state.interrupt(Event.BLOCKED, 2.), Decision.STOP)

    def test_pair_age_replaces_old_first_frame_but_does_not_restart_timeout(self):
        state = Recovery(timeout=2.)
        state.interrupt(Event.COMBAT, 1.)
        self.assertIs(state.observe(1.1, 1.2, stable=False, pair_age=.5), Decision.WAIT)
        # 两帧采集间隔只有 0.4 秒，第二帧识别完成时第一帧已超过寿命。
        self.assertIs(state.observe(1.5, 1.65, stable=True, pair_age=.5), Decision.WAIT)
        self.assertEqual(state.wait_budget(1.75, 5.), 1.25)
        self.assertIs(state.observe(1.8, 2., stable=True, pair_age=.5), Decision.READY)
        self.assertEqual(state.wait_budget(2., 5.), 5.)

    def test_expired_latest_requires_two_new_frames(self):
        state = Recovery(timeout=2.)
        state.observe(1., 1., stable=False, pair_age=.5)
        self.assertIs(state.observe(1.1, 1.7, stable=True, pair_age=.5), Decision.WAIT)
        self.assertIs(state.event, Event.LOST)
        self.assertIs(state.observe(1.8, 1.9, stable=True, pair_age=.5), Decision.WAIT)
        self.assertIs(state.observe(2., 2.1, stable=True, pair_age=.5), Decision.READY)

    def test_invalid_pair_age_and_invalid_deadline_stop(self):
        for bad in (True, 0., -1., float('inf'), float('nan')):
            state = Recovery(timeout=2.)
            self.assertIs(state.observe(1., 1., stable=False, pair_age=bad), Decision.STOP)
            self.assertEqual(state.wait_budget(1.5, .4), 0.)
        state = Recovery(timeout=2.)
        self.assertEqual(state.wait_budget(1., .4), .4)
        self.assertEqual(state.wait_budget(10., .4), .4)
        state.interrupt(Event.MENU, 10.)
        self.assertEqual(state.wait_budget(11.75, .4), .25)
        self.assertEqual(state.wait_budget(12., .4), 0.)
        self.assertIs(state.check(12.), Decision.STOP)

    def test_bad_clocks_and_invalid_settings(self):
        for timeout in (True, float('nan'), 0., -2.):
            with self.assertRaises(ValueError):
                Recovery(timeout=timeout)
        for stamp, now in ((float('nan'), 2.), (2., float('inf')), (3., 2.), (1., 1.)):
            state = Recovery(timeout=2.)
            state.interrupt(Event.LOST, 1.2)
            self.assertIs(state.observe(stamp, now, stable=True), Decision.STOP)
