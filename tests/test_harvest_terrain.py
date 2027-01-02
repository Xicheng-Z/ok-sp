"""虚拟时钟、模拟移动驱动。覆盖多层、失焦、停步与采集结果判定。"""
from contextlib import nullcontext
from math import cos, radians, sin
from types import SimpleNamespace as NS
from unittest import TestCase
from unittest.mock import Mock, patch

from src.daily_flow.modules import harvest_terrain as ht, harvest_walk as hw, material_walk
from src.daily_flow.modules.exploration.geo import MapGrid
from src.daily_flow.modules.terrain_network import Scene, Terrain
from src.daily_flow.modules.terrain_store import BODY, WORLD
from src.daily_flow.modules.world_recovery import Event
from tests.test_harvest_walk import City
from tests import test_harvest_tour as tour


def make_area(layers=(), wall=()):
    columns = {}
    for x in range(-4, 35):
        for y in range(-6, 7):
            spans = [(-100, 0, True)]
            if x in layers:
                spans.append((390, 400, True))
            if x in wall:
                spans.append((0, 250, False))
            columns[x, y] = spans
    return Terrain(columns, cell=20, body=BODY, scene=Scene(WORLD, 'test'), origin=(0, 0))


class Driver(City):
    def __init__(self, frames):
        super().__init__()
        self.frames = iter(frames)
        self.event = Event.LOST
        self.stamp = None
        self.observed = []

    def read(self, guard, held):
        guard()
        self.observed.append(held)
        self.stamp = self.now = self.now+.05
        item = next(self.frames, Event.LOST)
        if isinstance(item, Event):
            self.event = item
            return None
        return item

    def clock(self):
        return self.now

    def fresh(self):
        return self.now-self.stamp < .32

    def run_route_action(self, step, extra, guard, steer):
        guard()
        self.keys.append(step)
        self.held = True
        try:
            while step:
                guard()
                move = steer(step)
                step = move[0] if move else None
        finally:
            self.held = False

    def drive(self, leg):
        walker = hw.Walker(self, self, NS(assert_valid=Mock()), None, self.say, tracking=lambda: nullcontext(self))
        with (patch.object(hw, 'PlayerInput') as player,
              patch.object(ht, 'sleep', self.sleep)):
            player.return_value.__enter__.return_value.acting.return_value = False
            return walker.go(leg.metres(leg.goal), .5, terrain=leg)


class MovingDriver(Driver):
    """只按驱动发出的键和镜头朝向更新坐标，不把预期路点当作观测。"""

    def __init__(self, start, heading):
        super().__init__(())
        self.point = start
        self.heading = heading

    def run_route_action(self, step, extra, guard, steer):
        self.key = step

        def update(held):
            move = steer(held)
            self.key = move[0] if move else None
            return move
        super().run_route_action(step, extra, guard, update)

    def read(self, guard, held):
        guard()
        self.stamp = self.now = self.now+.05
        if held:
            angle = radians(self.heading+material_walk.DIRECTIONS[self.key])
            self.point = self.point[0]+.2*sin(angle), self.point[1]+.2*cos(angle)
        return (*self.point, self.heading)


class TestLeg(TestCase):
    def setUp(self):
        self.grid = MapGrid((100, 100), 1, 1, (0., 0.), 20., {(0, 0): 0})
        self.area = make_area()
        self.leg = ht.GroundLeg(self.grid, self.area, (75, 50), 0, 6)

    def frames(self, *steps):
        return [(*self.leg.metres((i, 0, 0)), 0.) if isinstance(i, int) else i for i in steps]

    def test_continuous_and_post_stop_confirmation(self):
        driver = Driver(self.frames(0, 0, *range(1, 26), 25))
        self.assertTrue(driver.drive(self.leg))
        self.assertEqual(driver.keys, ['d'])
        self.assertFalse(driver.held)
        self.assertTrue(self.leg.confirmed((75, 50)))
        self.assertFalse(self.leg.confirmed((74, 50)))

    def test_no_route_driver_never_falls_back_to_a_pulse(self):
        tracking = Driver(self.frames(0, 0))
        native = NS(run=Mock())
        self.assertFalse(self.leg.follow(tracking, native, lambda: None,
                                         self.leg.metres(self.leg.goal), .5, pause=tracking.sleep))
        self.assertEqual(tracking.observed, [False, False])
        native.run.assert_not_called()
        self.assertFalse(self.leg.confirmed((75, 50)))

    def test_motion_corrects_camera_offset_in_a_narrow_lane(self):
        for yaw in range(70, 111, 5):
            with self.subTest(yaw=yaw):
                driver = MovingDriver(self.leg.metres((0, 0, 0)), yaw)
                self.assertTrue(driver.drive(self.leg))
                self.assertFalse(driver.held)

    def test_guard_error_propagates_after_release(self):
        driver = Driver(self.frames(0, 0, 1))
        driver.interrupt = 'F10'
        with self.assertRaisesRegex(RuntimeError, 'F10'):
            driver.drive(self.leg)
        self.assertFalse(driver.held)

    def test_interrupt_and_restart_need_two_fresh_fixes(self):
        for event in (Event.COMBAT, Event.MENU, Event.MISSING, Event.LOST):
            driver = Driver(self.frames(0, 0, 1, event, 1, 1, *range(2, 25), 24))
            self.assertTrue(driver.drive(self.leg))
            self.assertEqual(driver.keys, ['d', 'd'])
            self.assertEqual(driver.observed[:7], [False, False, True, True, False, False, True])

    def test_no_blind_press_or_crossing(self):
        for area, budget in ((make_area(range(-4, 8)), 10), (make_area(wall=[14]), 10), (self.area, 4)):
            leg = ht.GroundLeg(self.grid, area, (75, 50), 0, budget)
            driver = Driver(self.frames(0, 0, 0))
            self.assertFalse(driver.drive(leg))
            self.assertFalse(driver.keys)

    def test_overlap_requires_uninterrupted_walk(self):
        area = make_area(range(5, 18))
        leg = ht.GroundLeg(self.grid, area, (75, 50), 0, 8)
        self.assertTrue(Driver(self.frames(0, 0, *range(1, 26), 25)).drive(leg))
        driver = Driver(self.frames(0, 0, *range(1, 11), Event.LOST, 10, 10, 10))
        self.assertFalse(driver.drive(ht.GroundLeg(self.grid, area, (75, 50), 0, 8)))
        self.assertEqual(driver.keys, ['d'])

    def test_moving_capture_is_bounded_and_bound_to_window(self):
        run = tour.hr.Run.__new__(tour.hr.Run)
        class Capture:
            capture_hwnd = 11

            def get_frame_for_probe(self, timeout):
                self.timeout = timeout
                return None
        capture = Capture()
        run.check = Mock()
        run.native = NS(target=11)
        run.task = NS(executor=NS(can_capture=lambda: True, method=capture))
        self.assertIsNone(run._capture(moving=True))
        self.assertEqual(capture.timeout, .045)
        capture.capture_hwnd = 12
        with self.assertRaisesRegex(RuntimeError, '截图窗口'):
            run._capture(moving=True)

    def test_last_reachable_edge_and_post_stop_drift(self):
        driver = Driver(self.frames(0, 0, *range(1, 25), 24))
        self.assertTrue(driver.drive(self.leg))
        self.assertEqual(driver.keys, ['d'])
        self.assertTrue(self.leg.confirmed((74, 50)))
        self.assertFalse(self.leg.confirmed((73, 50)))

    def test_correct_one_cell_but_not_an_unsupported_jump(self):
        step = (*self.leg.metres((2, 1, 0)), 0.)
        driver = Driver([*self.frames(0, 0), step, *self.frames(*range(3, 25), 24)])
        self.assertTrue(driver.drive(self.leg))
        far = (*self.leg.metres((2, 2, 0)), 0.)
        driver = Driver([*self.frames(0, 0), far, *self.frames(*range(3, 25), 24)])
        self.assertFalse(driver.drive(self.leg))

    def test_unexpected_displacement(self):
        driver = Driver(self.frames(0, 0, 25, 25))
        self.assertFalse(driver.drive(self.leg))
        self.assertEqual(driver.keys, ['d'])
        self.assertFalse(driver.held)

    def test_auto_cluster_never_retries_2d_when_terrain_refuses(self):
        point = tour.point(1, 3.)
        plan = tour.plan(tour.port('e'), [point])
        fixture = tour.HarvestTourTests()
        self.addCleanup(fixture.doCleanups)
        run = fixture.fixture([point], dynamic=[plan])
        run.grid = self.grid
        run.regions = NS(select=Mock(return_value=self.area))
        mover = hw.Walker.return_value
        mover.go.return_value = False
        run.execute()
        self.assertIsInstance(mover.go.call_args.kwargs['terrain'], ht.GroundLeg)
        run.walk_target.assert_not_called()
        self.assertFalse(run.visits[0][-1])
