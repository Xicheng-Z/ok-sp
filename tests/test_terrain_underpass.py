"""在叠层区域内保持连续支撑证据，停稳后只认唯一楼层。"""
from unittest import TestCase

from src.daily_flow.modules.exploration.geo import MapGrid
from src.daily_flow.modules.harvest_terrain import GroundLeg
from src.daily_flow.modules.terrain_journey import Journey, STOP, WAIT
from src.daily_flow.modules.terrain_store import Regions
from src.daily_flow.modules.world_recovery import Event
from tests.test_harvest_terrain import make_area
from tools.terrain_motion import Simulation


class DeckDriver(Simulation):
    fail = None

    def read(self, guard, held):
        pose = super().read(guard, held)
        if self.holds == 1 and self.here[0] == 6:
            if self.fail == 'gap':
                self.advance(.27)
            elif self.fail == 'lost':
                self.event = Event.COMBAT
                return None
            elif self.fail == 'jump':
                return pose[0]+2., pose[1], pose[2]
        return pose


class DeckTests(TestCase):
    def setUp(self):
        region = Regions.__new__(Regions)
        grid = region.grid = MapGrid((100, 100), 1, 1, (0., 0.), 20., {(0, 0): 0})
        region.bounds = [(0, 0, 700)]
        # 两个顶层分别从 x=4、18 开始提供落脚面。第一步到达桥下的双层列。
        self.area = region.world = make_area((*range(2, 9), *range(16, 29)))
        target = dict(u=68, v=50, z=0)
        plan = region.plan_walk((50, 50), target, 0, 1.6)
        self.leg = GroundLeg(grid, self.area, plan['approach_uv'], 0, 3., target=target)
        self.target = 68*self.leg.unit, -50*self.leg.unit

    def drive(self, failure=None):
        leg = self.leg
        sim = DeckDriver(leg, (0, 0, 0), 90., .045, speed=5., reaction=.075, coast=.22, ramp=.64)
        sim.fail = failure
        ok = leg.follow(sim, sim, lambda: None, self.target, 1.6, pause=sim.advance)
        self.assertIsNone(sim.held)
        self.assertEqual(sim.collisions, 0)
        self.assertEqual(leg.observed, ())
        return sim, ok

    def test_continuous_underpass_requires_independent_exit(self):
        sim, ok = self.drive()
        self.assertTrue(ok)
        self.assertEqual(sim.holds, 2)
        self.assertEqual(sim.here, (11, 0, 0))
        self.assertTrue(self.leg.confirmed((61, 50)))
        self.assertFalse(self.leg.confirmed((56, 50)))
        self.assertFalse(self.leg.confirmed((68, 50)))

    def test_interruption_at_overlap_prevents_second_input(self):
        for fail in ('gap', 'lost', 'jump'):
            with self.subTest(fail=fail):
                sim, ok = self.drive(fail)
                self.assertFalse(ok)
                self.assertEqual(sim.holds, 1)
                self.assertFalse(self.leg.confirmed((61, 50)))

    def test_reachable_layer_depends_on_previous_measurement(self):
        area = self.area
        self.assertEqual(area.glide_target((3, 0, 0), (3, 0), (5.2, 0), ()), (5, 0, 0))
        self.assertEqual(area.glide_target((4, 0, 400), (4, 0), (5.2, 0), ()), (5, 0, 400))
        self.assertIsNone(area.glide_target((5, 0, 400), (5, 0), (8, 0), ()))
        self.assertIsNone(area.glide_target((3, 0, 0), (3, 0), (5.2,), ()))
        blocked = {((4, 0, 0), (5, 0, 0))}
        self.assertIsNone(area.glide_target((3, 0, 0), (3, 0), (5.2, 0), blocked))
        self.assertIsNone(area.glide_target((3, 0, 0), (3, 0), (float('nan'), 0), ()))

    def test_bad_frame_cancels_previously_stable_pair(self):
        plan = Journey(self.area, (11, 0, 0), deadline=5.)
        for stamp in (.05, .10):
            plan.observe(self.area.scene, (0, 0, 0), stamp, stamp)
        for stamp in (.30, .50, .70, .90, 1.10, 1.32):
            self.assertTrue(plan.track_glide((112, 0), stamp, stamp))
        self.assertFalse(plan.track_glide((312, 0), 1.35, 1.35))
        self.assertEqual(plan.replan_after_glide((11, 0, 0), 1.35, tracked=True), STOP)

    def test_no_resume_on_one_measurement_or_drift(self):
        for last in (None, 122):
            plan = Journey(self.area, (11, 0, 0), deadline=5.)
            self.assertEqual(plan.observe(self.area.scene, (0, 0, 0), .05, .05), WAIT)
            plan.observe(self.area.scene, (0, 0, 0), .10, .10)
            self.assertTrue(plan.track_glide((112, 0), .30, .30))
            stamp = .30
            if last:
                for stamp in (.50, .70, .90, 1.10, 1.30):
                    self.assertTrue(plan.track_glide((last if stamp == 1.30 else 112, 0), stamp, stamp))
            self.assertEqual(plan.replan_after_glide((11, 0, 0), stamp, tracked=True), STOP)
            self.assertFalse(plan.walked)
