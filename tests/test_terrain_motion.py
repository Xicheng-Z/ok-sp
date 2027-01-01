"""延迟到达的位姿、折点越格、停步和独立轨迹证据。"""
from unittest import TestCase

from src.daily_flow.modules.exploration.geo import MapGrid
from src.daily_flow.modules.harvest_terrain import GroundLeg
from src.daily_flow.modules.terrain_journey import Journey, STOP, WAIT
from src.daily_flow.modules.terrain_steer import Steering
from src.daily_flow.modules.world_recovery import Event
from tests.test_harvest_terrain import make_area
from tools.terrain_motion import Simulation


class DelayTests(TestCase):
    def setUp(self):
        grid = MapGrid((100, 100), 1, 1, (0., 0.), 20., {(0, 0): 0})
        self.area = make_area()
        self.leg = GroundLeg(grid, self.area, (75, 50), 0, 10)
        self.start = (0, 0, 0)

    def test_delayed_sample_moves_only_when_held(self):
        drive = Simulation(self.leg, self.start, 90, .1)
        start = drive.point
        drive.held = 'w'
        frame = drive.read(lambda: None, True)
        self.assertEqual(frame[:2], start)
        self.assertAlmostEqual(drive.point[0]-start[0], .4)
        self.assertEqual(drive.stamp, 0.)
        self.assertAlmostEqual(drive.clock(), .1)

    def test_no_prediction_creates_progress_or_arrival(self):
        journey = Journey(self.area, self.leg.goal, deadline=20.)
        for t in (.1, .2):
            journey.observe(self.area.scene, (460, 0, 0), t, t)
        pose = (*self.leg.metres((23, 0, 0)), 90.)
        steer = Steering(self.leg.metres, self.leg._node_at)
        keys = steer.choose(journey, pose, .2, .3, .2, 'w', self.leg.metres(self.leg.goal), .5)
        self.assertIsNone(keys)
        self.assertEqual(journey.previous, (23, 0, 0))
        self.assertIsNone(journey.terminal)
        self.assertFalse(journey.survey()['walks'])
        self.assertEqual(journey.interrupt(Event.MENU, .31), WAIT)
        self.assertIsNone(journey.preview(self.leg.goal))

    def test_previous_direction_in_queued_frame(self):
        steer = Steering(self.leg.metres, self.leg._node_at)
        steer._estimate((1., 0., 0.), 1., 1.1, 1., 'w')
        point, _ = steer._estimate((1., 0., 0.), 1.05, 1.15, 1.11, 'd')
        self.assertAlmostEqual(point[0], 1.2)
        self.assertAlmostEqual(point[1], .2)

    def test_segment_checks_the_actual_side_of_a_corner(self):
        end = (1, 1, 0)
        blocked = {(self.start, (1, 0, 0))}
        self.assertFalse(self.area.segment(self.start, end, (.4, 0), (1., 1.), blocked))
        self.assertTrue(self.area.segment(self.start, end, (0, .4), (1., 1.), blocked))
        self.assertFalse(self.area.segment(self.start, end, (0, 0), (1., 1.), {(self.start, end)}))
        self.assertFalse(self.area.segment(self.start, end, (10, 0), (1., 1.), set()))

    def test_measured_edge_cannot_cross_blocked_intermediate_cell(self):
        journey = Journey(self.area, self.leg.goal, deadline=20.)
        for t in (.1, .2):
            journey.observe(self.area.scene, (0, 0, 0), t, t)
        journey.blocked.add(((1, 0, 0), (2, 0, 0)))
        self.assertEqual(journey.observe(self.area.scene, (40, 0, 0), .3, .3, correct=True), STOP)
        self.assertFalse(journey.survey()['walks'])

    def test_slow_feedback_stays_continuous(self):
        for yaw in (80, 90, 100):
            with self.subTest(yaw=yaw):
                result = Simulation(self.leg, self.start, yaw, .08).simulate()
                self.assertTrue(result.clean, result)
                self.assertLess(result.holds, 4)
                self.assertGreater(result.frames, result.holds)

    def test_one_cell_remaining_does_not_force_a_half_metre_step(self):
        drive = Simulation(self.leg, (24, 0, 0), 90., .12)
        reached = self.leg.follow(drive, drive, lambda: None, self.leg.metres(self.leg.goal), .09,
                                  pause=drive.advance)
        self.assertTrue(reached)
        self.assertEqual(drive.holds, 1)
        self.assertEqual(drive.here, self.leg.goal)
        self.assertGreaterEqual(drive.frames, 4)
        self.assertIsNone(drive.held)

    def test_short_start_waits_for_late_game_response(self):
        class Late(Simulation):
            def run_route_action(self, *args):
                raise AssertionError('short start cannot wait for map feedback while holding')

            def run(self, keys, seconds, guard, release_when):
                guard()
                if getattr(self, 'pending', None):
                    raise AssertionError('second key before the first displacement arrived')
                self.holds += 1
                self.now += seconds
                self.pending = self.now+.28, ''.join(keys), seconds

            def advance(self, duration):
                super().advance(duration)
                if getattr(self, 'pending', None) and self.now >= self.pending[0]:
                    _, self.held, seconds = self.pending
                    super().advance(seconds)
                    self.held = self.pending = None

        drive = Late(self.leg, (21, 0, 0), 90., .06)
        self.assertTrue(drive.simulate().clean)
        self.assertGreater(drive.holds, 1)
        self.assertFalse(self.leg.observed)  # 超过相邻帧时限，只确认终点，不补历史边。

    def test_short_stop_needs_a_clear_final_edge_and_a_second_fix(self):
        for blocked in ('path', 'end', None):
            journey = Journey(self.area, (6, 0, 0), deadline=10.)
            for stamp in (.1, .2):
                journey.observe(self.area.scene, (0, 0, 0), stamp, stamp)
            if blocked == 'path':
                journey.blocked.add(((0, 0, 0), (1, 0, 0)))
            if blocked == 'end':
                journey.blocked.add(((6, 1, 0), (6, 0, 0)))
            args = (self.area.scene, (116, 15, 0))
            guide = journey.observe(*args, 1.1, 1.1, correct=True, settled=True, near_goal=True)
            if blocked:
                self.assertEqual(guide, STOP)
            else:
                self.assertEqual(guide, WAIT)
                self.assertEqual(journey.observe(*args, 1.2, 1.2, near_goal=True).state, 'arrived')
                self.assertEqual(journey.walked, [])

    def test_short_tap_checks_coasting_space_beyond_target(self):
        area = make_area(wall=[8])
        leg = GroundLeg(self.leg.grid, area, (54, 50), 0, 2)
        run = Simulation(leg, self.start, 90., .06).simulate()
        self.assertFalse(run.arrived)
        self.assertEqual(run.holds, 0)

    def test_receipt_at_cell_boundary_requires_small_drift_and_an_open_edge(self):
        leg = self.leg
        leg.arrived, leg.landing = True, leg.goal
        x, y = leg.metres(leg.goal)
        last = x-.098, y
        leg._receipt = last, (x, y), .32, frozenset()
        self.assertTrue(leg.confirmed((74.48, 50)))
        self.assertFalse(leg.confirmed((74.25, 50)))
        leg._receipt = last, (x, y), .1, frozenset()
        self.assertFalse(leg.confirmed((74.48, 50)))
        leg._receipt = last, (x, y), .32, {((24, 0, 0), leg.goal)}
        self.assertFalse(leg.confirmed((74.48, 50)))

    def test_obstacle_cannot_be_crossed_by_long_time_step(self):
        area = make_area(wall=[8])
        leg = GroundLeg(self.leg.grid, area, (75, 50), 0, 10)
        drive = Simulation(leg, self.start, 90, .1)
        drive.held = 'w'
        drive.advance(1.)
        self.assertLess(drive.here[0], 8)
        self.assertGreater(drive.collisions, 0)
        result = Simulation(leg, self.start, 90, .1).simulate()
        self.assertFalse(result.arrived)
        self.assertEqual(result.holds, 0)
