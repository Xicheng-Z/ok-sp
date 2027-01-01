"""加速、滑行与镜头漂移使用独立的模拟驱动。"""
from math import dist, pi, sin
from unittest import TestCase

from src.daily_flow.modules.exploration.geo import MapGrid
from src.daily_flow.modules.harvest_terrain import GroundLeg
from src.daily_flow.modules.terrain_journey import Journey, WAIT
from src.daily_flow.modules.world_recovery import Event
from tests.test_harvest_terrain import make_area
from tools.terrain_motion import Simulation


class RampTests(TestCase):
    def drive(self, delay=.045, *, cells=16, **kw):
        grid = MapGrid((100, 100), 1, 1, (0., 0.), 20., {(0, 0): 0})
        leg = GroundLeg(grid, make_area(), (50+cells, 50), 0, 5.)
        return Simulation(leg, (0, 0, 0), 90., delay, **kw)

    def test_integral_does_not_depend_on_tick_length(self):
        for parts in (1, 5, 33):
            drive = self.drive(speed=4., ramp=.6, coast=.24)
            origin = drive.point
            drive.held = 'w'
            for _ in range(parts):
                drive.advance(.3/parts)
            self.assertAlmostEqual(dist(origin, drive.point), .3)
            drive.held = None
            for _ in range(parts):
                drive.advance(.6/parts)
            self.assertAlmostEqual(dist(origin, drive.point), 1.26)
            drive.advance(.5)
            self.assertAlmostEqual(dist(origin, drive.point), 1.26)

    def test_heading_follows_distance_and_not_clock(self):
        drive = self.drive(speed=2., turn_per_m=30.)
        start = drive.point
        drive.held = 'w'
        drive.advance(.5)
        self.assertAlmostEqual(drive.yaw, 120.)
        self.assertAlmostEqual(dist(start, drive.point), 12*sin(pi/12)/pi, places=4)
        drive.held = None
        drive.advance(.3)
        self.assertAlmostEqual(drive.yaw, 120.)

    def test_bad_inputs(self):
        for kw in (dict(ramp=-.1), dict(ramp=float('inf')), dict(turn_per_m=91.)):
            with self.assertRaises(ValueError):
                self.drive(**kw)

    def test_recovery_rejects_expired_first_frame(self):
        area = make_area()
        journey = Journey(area, (16, 0, 0), deadline=10., pair_age=.32)
        for base in (0., 1.):
            if base:
                journey.interrupt(Event.MENU, base)
            for d in (.05, .44):
                self.assertEqual(journey.observe(area.scene, (0., 0., 0.), base+d, base+d+.03), WAIT)
            self.assertEqual(journey.observe(area.scene, (0., 0., 0.), base+.54, base+.56).state, 'walk')

    def test_reestimate_after_acceleration_and_recheck_landing(self):
        for delay in (.030, .045, .065):
            for ramp in (.50, .64, .78):
                with self.subTest(delay=delay, ramp=ramp):
                    drive = self.drive(delay, speed=5., ramp=ramp, reaction=.075, coast=.22, turn_per_m=1.)
                    result = drive.simulate()
                    self.assertTrue(result.clean, result)
                    self.assertLess(result.gap_m, .21)
                    self.assertEqual(result.holds, 2)
                    self.assertIsNone(drive.held)

    def test_accelerating_short_start_and_cruise_release_between_frames(self):
        for cells, delay, slide in ((10, .030, 1.05), (19, .065, 1.15)):
            with self.subTest(cells=cells):
                drive = self.drive(delay, cells=cells, speed=5., ramp=.5, reaction=.075,
                                   coast=slide/5., turn_per_m=-1.)
                result = drive.simulate()
                self.assertTrue(result.clean, result)
                self.assertLess(result.gap_m, .25)
                self.assertEqual(result.holds, 1)
                self.assertIsNone(drive.held)

    def test_constant_speed_does_not_become_start_curve(self):
        from src.daily_flow.modules.terrain_steer import Braking
        brake = Braking()
        brake.pressed, brake.start, brake.slow_start = 2., (2., (0., 0.)), True
        for i in range(9):
            t = .18+i*.05
            brake._start_curve((3.*(t-.155), 0., 90.), 2.+t)
        self.assertIsNone(brake.acceleration)

    def test_short_press_drift_past_one_second_is_checked_before_arrival(self):
        from tests.test_terrain_finish import Accelerating
        grid = MapGrid((100, 100), 1, 1, (0., 0.), 20., {(0, 0): 0})
        leg = GroundLeg(grid, make_area(), (56, 50), 0, 2.)
        x, y = leg.metres((0, 0, 0))

        class Glide(Accelerating):
            released = None

            def run(self, *args):
                super().run(*args)
                self.released = self.now

            def read(self, guard, held):
                dt = 0. if self.released is None else self.now-self.released
                distance = 0. if not dt else .73 if dt < .6 else 1.16 if dt < 1.10 else 1.34
                self.frames = iter([(x+distance, y, 0.)])
                return super().read(guard, held)

        driver = Glide(())
        self.assertTrue(leg.follow(driver, driver, lambda: None, leg.metres(leg.goal), .32, pause=driver.sleep))
        self.assertEqual(leg.landing, (7, 0, 0))
        self.assertTrue(leg.confirmed((56.7, 50)))
        self.assertEqual(len(driver.keys), 1)
