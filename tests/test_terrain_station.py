"""同层可达站位与最后一次独立定位复核。"""
from unittest import TestCase

from src.daily_flow.modules.exploration.geo import MapGrid
from src.daily_flow.modules.harvest_terrain import GroundLeg
from src.daily_flow.modules.terrain_store import Regions
from tests.test_harvest_terrain import Driver, make_area


class StationTests(TestCase):
    def setUp(self):
        self.regions = Regions.__new__(Regions)
        self.grid = self.regions.grid = MapGrid((100, 100), 1, 1, (0., 0.), 20., {(0, 0): 0})
        self.regions.bounds = [(0, 0, 700)]
        self.area = self.regions.world = make_area(range(8, 27))
        self.target = dict(u=63, v=50, z=0)

    def plan(self, *, start=(50, 50), radius=1., **kw):
        return self.regions.plan_walk(start, dict(self.target, **kw), 0, radius)

    def test_station_rechecked_without_assuming_the_observed_layer(self):
        plan = self.plan()
        self.assertEqual(plan['reason'], 'terrain_walk')
        self.assertNotEqual(plan['path'][-1], (63, 50))
        leg = GroundLeg(self.grid, self.area, plan['approach_uv'], plan['approach_z_cm'], 4., target=self.target)
        u, v = plan['approach_uv']
        pose = (*leg.metres(leg.goal), 90.)
        target = 63*leg.unit, -50*leg.unit
        driver = Driver([pose]*5)
        self.assertTrue(leg.follow(driver, driver, lambda: None, target, 1., pause=driver.sleep))
        self.assertFalse(driver.keys)
        self.assertTrue(leg.confirmed((u, v)))
        self.assertFalse(leg.confirmed((60, v)))
        self.assertFalse(leg.confirmed((57.9, v)))
        # 现场封路后，即使仍在计划站位也不能记为到达。
        leg._receipt = (*leg._receipt[:3], {((11, 0, 0), (12, 0, 0))})
        self.assertFalse(leg.confirmed((u, v)))
        self.assertFalse(leg.follow(driver, driver, lambda: None, leg.metres(leg.goal), 1.))

    def test_missing_height_wrong_deck_or_ambiguous_start(self):
        for z in (400, 380, 50, None, True):
            self.assertIsNone(self.plan(z=z)['path'])
        self.assertIsNone(self.plan(start=(61, 50))['path'])
        self.assertIsNone(self.plan(start=(61, 50), u=53)['path'])
        self.assertIsNone(GroundLeg(self.grid, self.area, (59, 50), 0, 4., target=dict(self.target, z=400)).goal)

    def test_exact_radius_includes_subcell_offset(self):
        self.assertEqual(self.plan(radius=.8)['approach_uv'], (59, 50))
        for r in (.79, float('inf'), float('nan'), True, 0, -1):
            self.assertIsNone(self.plan(radius=r)['path'])
        self.assertIsNone(self.plan(radius=.8, u=63.1)['path'])
        self.assertIsNotNone(self.plan(radius=.8, u=62.9)['path'])

    def test_wall_between_unique_station_and_stacked_anchor(self):
        self.regions.world = make_area(range(8, 31), wall=(9,))
        self.assertEqual(len(self.regions.world.surfaces(13, 0)), 2)
        self.assertIsNone(self.plan(radius=1.8)['path'])

    def test_stop_space_checked_before_press_and_rechecked_after_glide(self):
        from tools.terrain_motion import Simulation
        for origin, radius, expected in ((0, 1.6, True), (3, .8, False)):
            with self.subTest(origin=origin):
                plan = self.plan(start=(origin+50, 50), radius=radius)
                leg = GroundLeg(self.grid, self.area, plan['approach_uv'], 0, 4., target=self.target)
                sim = Simulation(leg, (origin, 0, 0), 90., .045, speed=5., reaction=.075, coast=.22, ramp=.64)
                target = 63*leg.unit, -50*leg.unit
                ok = leg.follow(sim, sim, lambda: None, target, radius, pause=sim.advance)
                sim.advance(.6)
                x, y, _ = sim.read(lambda: None, False)
                self.assertEqual(ok, expected)
                self.assertEqual(leg.confirmed((x/leg.unit, -y/leg.unit)), expected)
                self.assertEqual(sim.holds, int(expected))
                self.assertEqual(sim.collisions, 0)
                self.assertIsNone(sim.held)

    def test_station_keeps_margin_or_stays_if_already_in_range(self):
        self.assertEqual(self.plan(radius=1.6)['approach_uv'], (57, 50))
        self.assertEqual(self.plan(radius=1.6, start=(55, 50))['path'], ((55, 50),))

    def moving_leg(self):
        plan = self.plan(start=(48, 50), radius=1.2)
        return GroundLeg(self.grid, self.area, plan['approach_uv'], 0, 4., target=self.target)

    def test_reselect_station_after_turn_requires_fresh_measurements(self):
        from tools.terrain_motion import Simulation
        leg = self.moving_leg()

        class Checked(Simulation):
            def run(self, *args):
                if self.holds:
                    # 三次实际滑行观测之后必须再有两次独立定位才能补按。
                    if self.frames-self.first < 5:
                        raise AssertionError('stale continuation')
                else:
                    self.first = self.frames
                super().run(*args)

        sim = Checked(leg, (-2, 0, 0), 105., .045, speed=5., reaction=.075, coast=.22, ramp=.64)
        target = 63*leg.unit, -50*leg.unit
        self.assertTrue(leg.follow(sim, sim, lambda: None, target, 1.2, pause=sim.advance))
        self.assertNotEqual(leg.station, leg.goal)
        self.assertEqual((sim.holds, sim.collisions), (2, 0))
        self.assertEqual(leg.landing, sim.here)
        self.assertEqual(leg.observed, ())
        sim.advance(.6)
        x, y, _ = sim.read(lambda: None, False)
        self.assertTrue(leg.confirmed((x/leg.unit, -y/leg.unit)))
        self.assertFalse(leg.confirmed((63, 50)))

    def test_no_motion_cannot_repeat_or_record_a_predicted_edge(self):
        from tools.terrain_motion import Simulation
        leg = self.moving_leg()

        class Stuck(Simulation):
            def run(self, *args):
                self.holds += 1
                self.advance(.05)

        sim = Stuck(leg, (-2, 0, 0), 105., .045)
        self.assertFalse(leg.follow(sim, sim, lambda: None, (63*leg.unit, -50*leg.unit), 1.2, pause=sim.advance))
        self.assertEqual(sim.holds, 1)
        self.assertEqual(leg.observed, ())
        self.assertFalse(leg.confirmed((58, 49)))

    def test_lost_first_coast_frame_does_not_retry_stuck_input(self):
        from tools.terrain_motion import Simulation
        leg = self.moving_leg()

        class Lost(Simulation):
            missing = False

            def run(self, *args):
                self.holds += 1
                self.missing = True
                self.advance(.05)

            def read(self, *args):
                pose = super().read(*args)
                if self.missing:
                    self.missing = False
                    return None
                return pose

        sim = Lost(leg, (-2, 0, 0), 105., .045)
        self.assertFalse(leg.follow(sim, sim, lambda: None, (63*leg.unit, -50*leg.unit), 1.2, pause=sim.advance))
        self.assertEqual(sim.holds, 1)
        self.assertFalse(leg.observed)

    def test_glide_replan_preserves_denied_edges_and_deadline(self):
        from src.daily_flow.modules.terrain_journey import Journey, STOP, WAIT
        for dx, now, allowed in ((110, .62, True), (110, 1., False), (150, .62, False), (2, .62, False)):
            with self.subTest(dx=dx, now=now):
                plan = Journey(self.area, (7, 0, 0), deadline=5., pair_age=.32)
                for t in (.05, .10):
                    plan.observe(self.area.scene, (0., 0., 0.), t, t)
                blocked = ((6, 0, 0), (7, 0, 0))
                self.assertTrue(plan.coast((dx, 0, 0), .6, .61))
                plan.blocked.add(blocked)
                self.assertEqual(plan.replan_after_glide((8, 0, 0), now), WAIT if allowed else STOP)
                if allowed:
                    self.assertEqual(plan.observe(self.area.scene, (dx, 0, 0), .7, .72), WAIT)
                    self.assertEqual(plan.observe(self.area.scene, (dx, 0, 0), .8, .82).state, 'walk')
                    path = plan.path[0].walk
                    self.assertNotIn(blocked, set(zip(path, path[1:])))
                    self.assertEqual(plan.deadline, 5.)
                    self.assertFalse(plan.walked)

    def test_unique_goal_unchanged(self):
        self.assertEqual(self.plan(u=58)['path'][-1], (58, 50))
