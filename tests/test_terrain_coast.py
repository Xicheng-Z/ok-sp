"""模拟输入滞后、松键后的滑行及独立复核。"""
from unittest import TestCase

from src.daily_flow.modules.exploration.geo import MapGrid
from src.daily_flow.modules.harvest_terrain import GroundLeg
from src.daily_flow.modules.world_recovery import Event
from tests.test_harvest_terrain import make_area
from tools.terrain_motion import Simulation


class CoastTests(TestCase):
    def drive(self, length, *, delay=.06, yaw=90., cls=Simulation, **kw):
        grid = MapGrid((100, 100), 1, 1, (0., 0.), 20., {(0, 0): 1})
        leg = GroundLeg(grid, make_area(), (50+length, 50), 0, 8.)
        return cls(leg, (0, 0, 0), yaw, delay, speed=3., reaction=.155, coast=.325, **kw)

    def test_short_press_ends_before_any_visible_motion(self):
        driver = self.drive(6)
        start = driver.point
        driver.run('w', .05, lambda: None, lambda: False)
        self.assertEqual(start, driver.point)
        self.assertIsNone(driver.held)
        driver.advance(.6)
        self.assertAlmostEqual(driver.point[0]-start[0], 1.125)
        end = driver.point
        driver.advance(.5)
        self.assertEqual(driver.point, end)

    def test_release_before_goal_and_confirm_only_after_coasting(self):
        class Log(Simulation):
            def run_route_action(self, *args):
                super().run_route_action(*args)
                self.at_release = self.point

        for delay in (.04, .06, .08, .10, .12):
            driver = self.drive(16, delay=delay, cls=Log)
            result = driver.simulate()
            self.assertTrue(result.clean, result)
            self.assertEqual(result.holds, 1)
            self.assertGreater(driver.point[0]-driver.at_release[0], .8)
            self.assertLess(result.gap_m, .25)
            self.assertIsNone(driver.held)

    def test_delayed_turn_does_not_repeatedly_press(self):
        for yaw in (84., 96.):
            result = self.drive(16, yaw=yaw).simulate()
            self.assertTrue(result.clean, result)
            self.assertEqual(result.holds, 1)

    def test_scene_interruption_after_release_does_not_confirm(self):
        class Interrupted(Simulation):
            def read(self, guard, held):
                if self.holds and not held:
                    self.event = Event.MENU
                    self.advance(.1)
                    return None
                return super().read(guard, held)

        driver = self.drive(16, cls=Interrupted)
        self.assertFalse(driver.simulate().arrived)
        self.assertEqual(driver.holds, 1)
        self.assertFalse(driver.leg.observed)
        self.assertIsNone(driver.held)

    def test_coast_observation_checks_each_edge_and_never_claims_arrival(self):
        from src.daily_flow.modules.terrain_journey import Journey, STOP, WAIT

        area = make_area()
        def ready():
            journey = Journey(area, (12, 0, 0), deadline=5.)
            for t in (.05, .1):
                journey.observe(area.scene, (0., 0., 0.), t, t)
            return journey
        test = ready()
        self.assertTrue(test.can_coast((2, 0, 0), (2., 0.)))
        self.assertFalse(test.can_coast((1, 1, 0), (1., 1.)))
        test.blocked.add(((2, 0, 0), (3, 0, 0)))
        self.assertFalse(test.can_coast((4, 0, 0), (4., 0.)))
        self.assertFalse(test.coast((100, 0, 0), .4, .48))
        test = ready()
        self.assertTrue(test.coast((120, 0, 0), .4, .48))
        self.assertFalse(test.coast((120, 0, 0), .4, .49))
        self.assertTrue(test.coast((240, 0, 0), .9, .96))
        self.assertIsNone(test.terminal)
        self.assertFalse(test.walked)
        self.assertEqual(test.observe(area.scene, (240, 0, 0), 1., 1.05, correct=True,
                                      settled=True, near_goal=True), WAIT)
        self.assertEqual(test.observe(area.scene, (240, 0, 0), 1.12, 1.17, near_goal=True).state, 'arrived')
        test = ready()
        self.assertTrue(test.coast((120, 0, 0), .4, .48))
        self.assertEqual(test.observe(area.scene, (240, 0, 0), 1., 1.05, correct=True,
                                      settled=True, near_goal=True), STOP)

    def test_speed_fit_and_stop_between_frames(self):
        class Record(Simulation):
            def run_route_action(self, step, extra, guard, steer):
                start = self.clock()
                super().run_route_action(step, extra, guard, steer)
                self.duration = self.clock()-start

        drive = self.drive(16, delay=.065, cls=Record)
        self.assertTrue(drive.simulate().clean)
        self.assertAlmostEqual(drive.duration, 3.2/3.-.32, places=4)

    def test_acceleration_invalidates_initial_response(self):
        from src.daily_flow.modules.terrain_steer import Braking
        brake = Braking()
        brake.start = 1., (0., 0.)
        brake.track = [(1.2+.08*i, .10+.16*i) for i in range(5)]
        brake.travel = brake.track[-1][1]
        brake._measure()
        self.assertTrue(brake.fitted)
        self.assertAlmostEqual(brake.velocity, 2.)
        brake.track.extend([(1.61, 1.1), (1.7, 1.46)])
        brake.travel = 1.46
        brake._measure()
        self.assertFalse(brake.fitted)
        self.assertTrue(brake.changed_speed)
        self.assertEqual(brake.velocity, brake.NOMINAL)

    def test_turn_checks_space_for_slide_not_just_next_frame(self):
        from src.daily_flow.modules.terrain_journey import Journey
        from src.daily_flow.modules.terrain_steer import Steering

        driver = self.drive(16)
        area = driver.leg.area
        # 短步右前方的前两个格子畅通，但沿该方向松键会滑向墙体。
        for x in range(4, 11):
            area.columns[x, 5] = ((-100, 0, True), (0, 200, False))
        journey = Journey(area, driver.leg.goal, deadline=10.)
        for t in (.1, .2):
            journey.observe(area.scene, (0, 0, 0), t, t)
        steer = Steering(driver.leg.metres, driver.leg._node_at)
        steer.braking.velocity = 3.9
        point = driver.point
        # 向东走，右前方在地图上对应 y 增大。
        prefer = (point, (point[0]+1., point[1]-1.), 135., .20)
        key = steer._select(journey, journey.path[0].walk, point, 90., .2, prefer=prefer)
        self.assertEqual(key, 'w')

    def test_bad_delays_are_rejected(self):
        for key in ('reaction', 'coast'):
            for value in (-.02, float('nan'), 1.):
                with self.assertRaises(ValueError):
                    Simulation(self.drive(16).leg, (0, 0, 0), 90., .06, **{key: value})
