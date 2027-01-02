"""重叠目标另一侧的站位和狭窄朝向选择。"""
from unittest import TestCase

from src.daily_flow.modules.exploration.geo import MapGrid
from src.daily_flow.modules.harvest_terrain import GroundLeg
from src.daily_flow.modules.terrain_journey import Journey
from src.daily_flow.modules.terrain_steer import Steering
from tests.test_harvest_terrain import make_area
from tests.test_terrain_underpass import DeckDriver


class BridgeExitTests(TestCase):
    def setUp(self):
        self.grid = MapGrid((100, 100), 1, 1, (0., 0.), 20., {(0, 0): 0})

    def drive(self, *, budget=3., wall=(), failure=None):
        area = make_area(range(2, 13), wall=wall)
        leg = GroundLeg(self.grid, area, (61, 50), 0, budget, target=dict(u=58, v=50, z=0))
        self.assertIsNotNone(leg.goal)
        sim = DeckDriver(leg, (0, 0, 0), 90., .045, speed=5., reaction=.075, coast=.22, ramp=.64)
        sim.fail = failure
        ok = leg.follow(sim, sim, lambda: None, leg.approach[0], 1., pause=sim.advance)
        self.assertIsNone(sim.held)
        self.assertEqual(sim.collisions, 0)
        self.assertEqual(ok, leg.confirmed((sim.point[0]/leg.unit, -sim.point[1]/leg.unit)))
        self.assertFalse(leg.confirmed((56, 50)))
        return ok, sim.holds, sim.here

    def test_exit_may_be_farther_from_anchor_than_underpass(self):
        # x=6 更接近目标但楼层不唯一。穿过目标，停在对侧 x=11。
        self.assertEqual(self.drive(), (True, 2, (11, 0, 0)))

    def test_no_second_press_after_interrupted_glide(self):
        for failure in ('lost', 'gap', 'jump'):
            with self.subTest(failure=failure):
                self.assertEqual(self.drive(failure=failure)[:2], (False, 1))

    def test_underpass_needs_two_steps_and_clear_path(self):
        self.assertEqual(self.drive(budget=2.55)[:2], (False, 0))
        self.assertEqual(self.drive(wall=(5,))[:2], (False, 0))

    def test_turn_can_fit_between_coarse_headings(self):
        area = make_area(range(14, 30))
        leg = GroundLeg(self.grid, area, (61, 50), 0, 3., target=dict(u=67, v=50, z=0))
        journey = Journey(area, leg.goal, deadline=10.)
        for stamp in (.1, .2):
            journey.observe(area.scene, (0, 0, 0), stamp, stamp)
        steering = Steering(leg.metres, leg._node_at, unique_stop=True)
        pose = (*leg.metres(journey.previous), 92.)
        # 只让正东通过额外的滑行净空检查。落点和两步行程仍由真实地形判定。
        steering.turn_clear = lambda journey, point, angle, budget: angle == 90.
        args = journey, pose, leg.approach[0], 1.6, leg.approach
        self.assertEqual(steering.align_angle(*args, 3., finish=False), -2)
        self.assertIsNone(steering.align_angle(*args, 2.55, finish=False))
        steering.turn_clear = lambda *args: False
        self.assertIsNone(steering.align_angle(*args, 3., finish=False))
