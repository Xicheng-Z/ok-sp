"""模拟起步加速和滑行。仪器只提供位置，方向、松键和是否补步由跟随器判断。"""
from unittest import TestCase

from src.daily_flow.modules.exploration.geo import MapGrid
from src.daily_flow.modules.harvest_terrain import GroundLeg
from src.daily_flow.modules.terrain_journey import Journey, STOP
from src.daily_flow.modules.terrain_steer import Steering
from src.daily_flow.modules.world_recovery import Event
from tests.test_harvest_terrain import Driver, make_area


class Accelerating(Driver):
    def run(self, keys, seconds, guard, release):
        guard()
        self.keys.append((''.join(keys), seconds))
        self.now += seconds


class FinishTests(TestCase):
    def drive(self, stop, turn=0, event=None, *, tail=(0., 0.)):
        grid = MapGrid((100, 100), 1, 1, (0., 0.), 20., {(0, 0): 0})
        leg = GroundLeg(grid, make_area(), (66, 50), 0, 4.)
        x, y = leg.metres((0, 0, 0))
        positions = [(x+d, y, 0.) for d in (0, 0, 0, 0, 0, .04, .06, .12, .2, .31, .51, .76)]
        positions += [(x+d, y, turn) for d in (1.8, stop, stop, stop)]
        if event:
            positions += [event]
        else:
            positions += [(x+stop, y, turn)] + [(x+3.2, y, turn)]*3
            positions += [d if isinstance(d, Event) else (x+3.2+d, y, turn) for d in tail]
        driver = Accelerating(positions)
        done = leg.follow(driver, driver, lambda: None, leg.metres(leg.goal), .32, pause=driver.sleep)
        self.assertFalse(driver.held)
        self.leg = leg
        return done, driver

    def test_crossing_cell_boundary_with_small_side_drift_needs_forward_motion(self):
        for point, blocked, ok in (((-4, -11, 0), False, True), ((-4, -11, 0), True, False),
                                   ((-10, -11, 0), False, False), ((-4, -18, 0), False, False)):
            area = make_area()
            journey = Journey(area, (16, 0, 0), deadline=5.)
            for t in (.05, .1):
                journey.observe(area.scene, (-9.8, -9, 0), t, t)
            if blocked:
                journey.blocked.add(((0, -1, 0), (1, 0, 0)))
            guide = journey.observe(area.scene, point, .15, .15, correct=True)
            if ok:
                self.assertEqual(guide.walk[:2], ((0, -1, 0), (1, 0, 0)))
            else:
                self.assertEqual(guide, STOP)
            self.assertFalse(journey.walked)

    def test_lost_first_coast_sample_cannot_restart_long_press(self):
        grid = MapGrid((100, 100), 1, 1, (0., 0.), 20., {(0, 0): 0})
        leg = GroundLeg(grid, make_area(), (66, 50), 0, 4.)
        x, y = leg.metres((0, 0, 0))
        positions = [(x+d, y, 0.) for d in (0, 0, 0, 0, 0, .04, .06, .12, .2, .31, .51, .76)]
        driver = Accelerating([*positions, Event.LOST, (x+1., y, 0.), (x+1., y, 0.)])
        self.assertFalse(leg.follow(driver, driver, lambda: None, leg.metres(leg.goal), .32, pause=driver.sleep))
        self.assertEqual(driver.keys, ['d'])
        self.assertFalse(driver.held)

    def test_only_short_press_after_two_new_fixes(self):
        done, driver = self.drive(2.07)
        self.assertTrue(done)
        self.assertEqual(driver.keys, ['d', ('d', .05)])
        self.assertEqual(driver.observed[12:17], [False]*5)

    def test_late_change_needs_two_fresh_fixes_after_pulse(self):
        for tail, ok in (((.115, .12), True), ((.115, .16), False), ((.05, .12), False),
                         ((.11, Event.COMBAT), False), ((Event.LOST, .11), False)):
            with self.subTest(tail=tail):
                done, driver = self.drive(2.07, tail=tail)
                self.assertEqual(done, ok)
                self.assertEqual(driver.keys, ['d', ('d', .05)])
                self.assertEqual(self.leg.confirmed((66.6, 50)), ok)
                if ok:
                    self.assertEqual(self.leg.landing, (17, 0, 0))
                    self.assertFalse(self.leg.confirmed((66, 50)))

    def test_short_of_goal_with_lateral_error_does_not_force_pulse(self):
        # 实机长按后余量约 1.31 米，叠加横向偏差，补步预测已超出允许余量。
        grid = MapGrid((100, 100), 1, 1, (0., 0.), 20., {(0, 0): 0})
        leg = GroundLeg(grid, make_area(), (66, 50), 0, 4.)
        target = leg.metres(leg.goal)
        pose = target[0]-1.305, target[1]+.108, 358.82
        plan = Journey(leg.area, leg.goal, deadline=5.)
        plan.previous = leg._node_at(pose[:2], ())
        steering = Steering(leg.metres, leg._node_at, unique_stop=False)
        self.assertIsNone(steering.finish(plan, pose, target, .32))
        self.assertIsNone(steering.pulse)

    def test_outside_pulse_range_or_changed_heading_never_repress(self):
        for stop, yaw, event in ((2.6, 0, None), (2.07, 22, None), (2.07, 0, Event.COMBAT)):
            done, driver = self.drive(stop, yaw, event)
            self.assertFalse(done)
            self.assertEqual(driver.keys, ['d'])
