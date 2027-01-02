"""中断后的第一帧不能凭旧计划推进，也不能影响下一次恢复的位置基准。"""
from unittest import TestCase

from src.daily_flow.modules.exploration.geo import MapGrid
from src.daily_flow.modules.harvest_terrain import GroundLeg
from src.daily_flow.modules.terrain_journey import Journey, STOP, WAIT
from src.daily_flow.modules.world_recovery import Event
from tests.test_harvest_terrain import Driver, make_area


class ResumeTests(TestCase):
    def begin(self, area=None, start=0):
        self.area = area or make_area()
        self.guide = Journey(self.area, (25, 0, 0), deadline=30.)
        self.t = 0.
        self.assertEqual(self.frame(start), WAIT)
        self.assertEqual(self.frame(start).state, 'walk')

    def frame(self, x, y=0, z=0):
        self.t += .05
        return self.guide.observe(self.area.scene, (20*x, 20*y, z), self.t, self.t)

    def test_shift_needs_two_independent_fixes_and_new_plan(self):
        for cause in (Event.COMBAT, Event.MENU, Event.MISSING, Event.LOST):
            self.begin()
            self.guide.interrupt(cause, self.t)
            self.assertEqual(self.frame(0, 1), WAIT)
            self.assertFalse(self.guide.continuous(self.t+.05))
            self.assertEqual(self.frame(1, 1), WAIT)
            self.assertEqual(self.guide.generation, 1)
            self.assertEqual(self.frame(1, 1).walk[0], (1, 1, 0))
            self.assertEqual(self.guide.generation, 2)
            self.assertEqual(self.guide.path[0].walk[-1], self.guide.goal)
            self.assertFalse(self.guide.walked)

    def test_repeated_interrupt_cannot_ratchet_forward_or_invent_walk(self):
        self.begin()
        self.guide.interrupt(Event.MENU, self.t)
        self.assertEqual(self.frame(1), WAIT)
        self.assertEqual(self.frame(2), WAIT)
        self.assertFalse(self.guide.walked)
        self.guide.interrupt(Event.LOST, self.t)
        self.assertEqual(self.frame(6), STOP)
        self.assertFalse(self.guide.walked)

    def test_blocked_edge_survives_new_interruption(self):
        self.begin()
        self.guide.interrupt(Event.BLOCKED, self.t)
        self.guide.interrupt(Event.COMBAT, self.t)
        self.assertEqual(self.frame(2), STOP)

    def test_rejects_stacked_column_on_or_between_fixes(self):
        for x, z in ((4, 0), (3, 0), (3, 400)):
            self.begin(make_area(layers=range(1, 6)))
            self.guide.interrupt(Event.LOST, self.t)
            self.assertEqual(self.frame(x, z=z), STOP)

    def test_shift_after_combat_rechecks_remaining_distance_before_press(self):
        for limit, restarted in ((6., True), (5., False)):
            grid = MapGrid((100, 100), 1, 1, (0., 0.), 20., {(0, 0): 0})
            leg = GroundLeg(grid, make_area(), (75, 50), 0, limit)
            origin = (*leg.metres((0, 0, 0)), 0.)
            side = (*leg.metres((0, 1, 0)), 0.)
            driver = Driver([origin, origin, Event.COMBAT, side, side, Event.LOST])
            self.assertFalse(driver.drive(leg))
            self.assertEqual(len(driver.keys), 1+int(restarted))
            self.assertEqual(driver.observed[:5], [False, False, True, False, False])
            self.assertFalse(driver.held)
