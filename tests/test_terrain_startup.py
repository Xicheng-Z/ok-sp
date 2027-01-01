"""持键初段评估、失效回退及额外滑行空间复核。"""
from unittest import TestCase
from unittest.mock import patch

from src.daily_flow.modules.exploration.geo import MapGrid
from src.daily_flow.modules.harvest_terrain import GroundLeg
from src.daily_flow.modules.terrain_journey import Journey
from src.daily_flow.modules.terrain_steer import Steering
from tests.test_harvest_terrain import make_area
from tools.terrain_motion import Simulation
from tools.terrain_startup import compare, intervals


class StartupTests(TestCase):
    def setUp(self):
        grid = MapGrid((100, 100), 1, 1, (0., 0.), 20., {(0, 0): 0})
        self.leg = GroundLeg(grid, make_area(range(14, 32)), (61, 51), 0, 5., target=dict(u=68, v=51, z=0))
        self.steer = Steering(self.leg.metres, self.leg._node_at, unique_stop=True)
        self.steer.origin = (10., -10.)
        self.steer.braking.pressed = 0.

    def test_early_prediction_expires_on_change_or_fast_motion(self):
        pose = 10.04, -10., 90.
        far = 10.24, -10.
        start = self.steer._startup
        point = start(pose, .15, .20, 'w', far)
        self.assertAlmostEqual(point[0], 10.079)
        self.assertAlmostEqual(point[1], -10.)
        self.assertEqual(start(pose, .15, .235, 'w', far), far)
        self.assertEqual(start(pose, .31, .36, 'w', far), far)
        self.assertEqual(start(pose, .16, .21, 'wa', far), far)
        self.assertEqual(start(pose, .17, .22, 'w', far), far)
        self.steer.origin = (10., -10.)
        self.assertEqual(start((10.4, -10., 90.), .15, .20, 'w', far), far)

    def test_far_edge_remains_a_veto(self):
        journey = Journey(self.leg.area, self.leg.goal, deadline=5.)
        for t in (.05, .10):
            journey.observe(self.leg.area.scene, (0., 0., 0.), t, t)
        pose = 10., -10., 90.
        seen = []

        def clear(plan, point, angle, margin):
            seen.append(point)
            return point[0] < 10.15

        with patch.object(self.steer, '_clear_stop', side_effect=clear):
            self.assertIsNone(self.steer.choose(journey, pose, .15, .20, .15, 'w', self.leg.approach[0], 1.6))
        self.assertTrue(any(p[0] > 10.15 for p in seen))
        self.assertFalse(journey.walked)

    def test_forward_start_can_keep_moving_beside_an_upper_floor(self):
        sim = Simulation(self.leg, (0, 0, 0), 77., .045, speed=5., reaction=.075, coast=.22, ramp=.64)
        self.assertTrue(self.leg.follow(sim, sim, lambda: None, self.leg.approach[0], 1.6, pause=sim.advance))
        self.assertEqual(sim.holds, 2)
        self.assertEqual(sim.collisions, 0)
        self.assertIsNone(sim.held)
        self.assertEqual(self.leg.landing, sim.here)
        self.assertTrue(self.leg.confirmed((sim.point[0]/self.leg.unit, -sim.point[1]/self.leg.unit)))

    def test_long_frame_does_not_extend_held_key(self):
        # 反馈延迟达 85 毫秒时，沿用旧有纠偏和松键策略，避免在窄路提前滑出直段。
        leg = GroundLeg(self.leg.grid, make_area(range(21, 32)), (67, 53), 0, 5., target=dict(u=74, v=53, z=0))
        sim = Simulation(leg, (0, 0, 0), 103., .085, speed=5., reaction=.075, coast=.22, ramp=.64)
        self.assertTrue(leg.follow(sim, sim, lambda: None, leg.approach[0], 1.6, pause=sim.advance))
        self.assertEqual(sim.collisions, 0)
        self.assertIsNone(sim.held)
        self.assertEqual(leg.landing, sim.here)
        self.assertTrue(leg.confirmed((sim.point[0]/leg.unit, -sim.point[1]/leg.unit)))

    def test_training_resets_at_run_boundary_and_never_uses_validation_labels(self):
        trace = dict(samples=[[.05, 0., 0.], [.10, .01, .01], [.15, .04, .01]])
        other = dict(samples=[[.06, 0., 0.], [.11, .03, 0.]])
        self.assertEqual(intervals([trace, other]).shape[1], 3)
        a = compare([trace], [other])
        other['samples'][-1][1] = .02
        b = compare([trace], [other])
        self.assertEqual(a['mlp'], b['mlp'])
        self.assertNotEqual(a['metrics'], b['metrics'])
        with self.assertRaises(ValueError):
            intervals([dict(samples=list(reversed(trace['samples'])))])
