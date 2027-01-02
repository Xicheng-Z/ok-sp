"""定位线程与模拟驱动。只操作模拟城市，不连接游戏。"""
from math import cos, radians, sin
from threading import Event as Signal, Thread, get_ident
from types import SimpleNamespace
from unittest import TestCase
from unittest.mock import Mock, patch

import numpy as np

from src.daily_flow.modules import harvest_run, harvest_walk as hw
from src.daily_flow.modules.world_recovery import Event
from src.daily_flow.modules.world_tracking import Tracking
from tests.test_harvest_walk import City


class ThreadTests(TestCase):
    def test_match_only_on_worker_and_capture_buffer_isolated(self):
        owner = get_ident()
        threads = set()
        frame = [1]

        def capture():
            self.assertEqual(get_ident(), owner)
            return frame

        def match(image):
            threads.add(get_ident())
            self.assertIsNot(frame, image)
            return image[0]

        def publish(image, value):
            self.assertEqual(get_ident(), owner)
            return value

        with Tracking(capture, match, publish) as run:
            for n in range(5):
                frame[0] = n
                self.assertEqual(run.read(lambda: None, n > 0), n)
        self.assertEqual(len(threads), 1)
        self.assertNotIn(owner, threads)

    def test_stop_during_slow_match_before_result(self):
        gate, working = Signal(), Signal()
        publish = Mock()

        def match(_):
            working.set()
            self.assertTrue(gate.wait(2))

        def guard():
            if working.is_set():
                raise RuntimeError('F10')

        with Tracking(lambda: [1], match, publish) as run:
            try:
                with self.assertRaisesRegex(RuntimeError, 'F10'):
                    run.read(guard, True)
                self.assertFalse(run.pending.done())
            finally:
                gate.set()
        publish.assert_not_called()

    def test_pause_during_match_discards_result_and_resets_backlog(self):
        for reason in Event.COMBAT, Event.MENU, None:
            with self.subTest(reason=reason):
                gate, working = Signal(), Signal()
                clock = [0.]
                inputs = iter(([1], reason, [3]))
                publish = Mock(return_value=3)

                def match(frame):
                    if frame == [1]:
                        working.set()
                        self.assertTrue(gate.wait(2))
                    return frame[0]

                def guard():
                    if working.is_set():
                        clock[0] = .1

                with Tracking(lambda: next(inputs), match, publish, clock=lambda: clock[0]) as run:
                    try:
                        self.assertIsNone(run.read(guard, True))
                        self.assertEqual(run.event, reason or Event.LOST)
                        self.assertFalse(run.pending.done())
                        publish.assert_not_called()
                    finally:
                        gate.set()
                    self.assertEqual(run.read(guard, False), 3)
                    publish.assert_called_once_with([3], 3)

    def test_late_pose_cannot_move_next_local_search(self):
        now = [0.]

        class Locator:
            previous = 0

            def sample(self, frame):
                self.previous += frame[0]
                now[0] += .4
                return self.previous

        session = object.__new__(harvest_run.Run)
        session.locator = Locator()
        session._capture = Mock(side_effect=[[1], [2]])
        session._publish = lambda _, pose: pose
        with session._tracking() as run:
            run.clock = lambda: now[0]
            self.assertIsNone(run.read(lambda: None, True))
            self.assertEqual(session.locator.previous, 0)
            self.assertEqual(run.read(lambda: None, False), 2)
            self.assertEqual(session.locator.previous, 2)

    def test_stop_leaves_context_before_worker_finishes_without_publication(self):
        for stop in ('F10', 'timeout'):
            with self.subTest(stop=stop):
                gate, working, exited = Signal(), Signal(), Signal()
                clock = [0.]
                publish = Mock()
                errors = []

                def match(_):
                    working.set()
                    gate.wait(3)
                    return 42

                def guard():
                    if working.is_set():
                        if stop == 'F10':
                            raise RuntimeError('F10')
                        clock[0] += 2.

                run = Tracking(lambda: [1], match, publish, clock=lambda: clock[0])

                def owner():
                    try:
                        with run:
                            run.read(guard, True)
                            run.read(guard, False)
                    except RuntimeError as exc:
                        errors.append(str(exc))
                    finally:
                        exited.set()

                thread = Thread(target=owner)
                thread.start()
                try:
                    self.assertTrue(working.wait(1))
                    self.assertTrue(exited.wait(.5))
                    self.assertFalse(run.fresh())
                finally:
                    gate.set()
                    thread.join(2)
                self.assertEqual(run.pending.result(timeout=1), 42)
                self.assertEqual(errors, ['F10' if stop == 'F10' else '定位线程未及时结束，已停止移动'])
                publish.assert_not_called()

    def test_old_queue_does_not_hide_menu_or_survive_release(self):
        clock = [1.]
        capture = Mock(side_effect=[[1], Event.MENU, [4]])
        publish = Mock(side_effect=lambda _, pose: pose)
        with Tracking(capture, lambda frame: frame[0], publish, clock=lambda: clock[0]) as run:
            self.assertEqual(run.read(lambda: None, False), 1)
            run.latest = (1.05, [2])
            clock[0] = 1.15
            self.assertIsNone(run.read(lambda: None, True))
            self.assertEqual(run.event, Event.MENU)
            self.assertFalse(run.fresh())
            self.assertIsNone(run.read(lambda: None, True))
            self.assertEqual(run.read(lambda: None, False), 4)
            self.assertEqual(run.stamp, 1.15)
        self.assertEqual([c.args[0] for c in publish.call_args_list], [[1], [4]])

    def test_recent_queue_uses_capture_time_and_reserves_probe_budget(self):
        clock = [1.]
        capture = Mock(return_value=[1])
        with Tracking(capture, lambda frame: frame[0], lambda _, x: x, clock=lambda: clock[0]) as run:
            self.assertEqual(run.read(lambda: None, False), 1)
            run.latest = (1.06, [2])
            clock[0] = 1.1
            self.assertEqual(run.read(lambda: None, True), 2)
            self.assertEqual(run.stamp, 1.06)
            clock[0] = 1.35
            self.assertTrue(run.fresh())
            self.assertIsNone(run.read(lambda: None, True))
            self.assertFalse(run.fresh())
            capture.assert_called_once()

    def test_lost_or_slow_publish_revokes_freshness_and_needs_stopped_frame(self):
        for slow in (False, True):
            with self.subTest(slow=slow):
                clock = [1.]
                capture = Mock(side_effect=[[1], [2], [3]])

                def publish(_, x):
                    if x == 2:
                        if not slow:
                            return None
                        clock[0] += .33
                    return x

                with Tracking(capture, lambda frame: frame[0], publish, clock=lambda: clock[0]) as run:
                    self.assertEqual(run.read(lambda: None, False), 1)
                    clock[0] += .02
                    self.assertIsNone(run.read(lambda: None, True))
                    self.assertFalse(run.fresh())
                    self.assertIsNone(run.read(lambda: None, True))
                    self.assertEqual(run.read(lambda: None, False), 3)

    def test_match_exception_propagates(self):
        with Tracking(lambda: [1], Mock(side_effect=TimeoutError('worker')), Mock()) as run:
            with self.assertRaisesRegex(TimeoutError, 'worker'):
                run.read(lambda: None, True)


class Driver(City):
    def run_route_action(self, step, extra, guard, observe):
        self.keys.append([])
        self.held = True
        try:
            while True:
                guard()
                if self.now > 8 or extra:
                    raise AssertionError('持续移动超时或出现额外动作')
                self.keys[-1].append(step)
                turn = radians(self.heading + hw.gather_walk.DIRECTIONS[step])
                self.now += .05
                x, y = self.point
                self.point = x+.3*sin(turn), y+.3*cos(turn)
                self.history.append(self.point)
                next_keys = observe(step)
                if not next_keys:
                    return
                step, extra = next_keys
        finally:
            self.held = False


class RouteTests(TestCase):
    def walk(self, city, path, capture):
        def tracking():
            return Tracking(capture, lambda frame: tuple(frame), lambda _, pose: pose, clock=lambda: city.now)

        with (patch.object(hw, 'PlayerInput') as person, patch.object(hw, 'sleep', city.sleep),
              patch.object(hw, 'monotonic', lambda: city.now)):
            person.return_value.__enter__.return_value.acting.return_value = False
            walker = hw.Walker(city, city, SimpleNamespace(assert_valid=Mock()), city.sample,
                               city.say, tracking=tracking)
            return walker.follow(path, path[-1], .8)

    def test_straight_section_one_press_and_corner_rechecks(self):
        city = Driver()
        self.assertTrue(self.walk(city, [(0, 0), (0, 12)], lambda: list(city.sample())))
        self.assertEqual(len(city.keys), 1)
        self.assertFalse(city.held)
        city = Driver()
        self.assertTrue(self.walk(city, [(0, 0), (0, 6), (6, 6)], lambda: list(city.sample())))
        self.assertTrue(all(x < .5 or y > 4.8 for x, y in city.history))
        self.assertFalse(city.held)

    def test_correction_and_recovery_without_blind_steps(self):
        city = Driver()
        events = []

        def capture():
            if city.held and len(city.history) == 4:
                city.heading = 45
            if city.held and len(city.history) == 12:
                events.append('interrupted')
                return Event.COMBAT
            if events:
                events.append(city.held)
            return list(city.sample())

        self.assertTrue(self.walk(city, [(0, 0), (0, 10)], capture))
        self.assertEqual(set(city.keys[0]), {'w', 'wa'})
        self.assertEqual(events[:3], ['interrupted', False, False])
        self.assertIn(True, events[3:])
        self.assertFalse(city.held)

    def test_match_failure_while_walking_releases(self):
        city = Driver()

        def capture():
            if city.held:
                raise RuntimeError('画面变化')
            return np.array(city.sample())

        with self.assertRaisesRegex(RuntimeError, '画面变化'):
            self.walk(city, [(0, 0), (0, 10)], capture)
        self.assertFalse(city.held)
