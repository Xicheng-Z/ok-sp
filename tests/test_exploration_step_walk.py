"""#190 合成定位、帧和原生持键生命周期。没有游戏画面、外部地图或系统输入。"""
from dataclasses import replace
from math import cos, radians, sin
from random import Random
from types import SimpleNamespace
from unittest import TestCase
from unittest.mock import Mock, patch

from src.daily_flow import key_runtime
from src.daily_flow.modules.exploration import step_walk as walk
from src.daily_flow.modules.exploration.route import MapResourceRef, Route, RoutePoint, RouteSegment, RouteStop
from src.daily_flow.modules.exploration.route_recorder import SyntheticFix


MAP = MapResourceRef('synthetic', region_id='test', units_per_px=39.0625)
START = (100., 100., 0.)


def route(*points):
    segment = RouteSegment('leg', tuple(RoutePoint(*pt) for pt in points))
    return Route('测试', MAP, segment.start_point, (segment,))


def scene(pose, **changes):
    return replace(walk.StepView(pose, MAP, 'ground', True), **changes)


class StepTest(TestCase):
    def setUp(self):
        self.now = 1.
        self.epoch = 0
        self.held = set()
        self.allowed_during_capture = set()
        self.events = []
        self.current = None
        self.scene = []
        self.interrupt = None
        self.front = 222
        self.enterContext(patch.object(walk, '_foreground', lambda: self.front))
        for module, name in ((walk, 'time'), (walk, 'monotonic'), (key_runtime, 'monotonic')):
            self.enterContext(patch.object(module, name, lambda: self.now))
        self.enterContext(patch.object(key_runtime, 'sleep', self.sleep))
        self.enterContext(patch.object(walk, 'sleep', self.sleep))

        window = SimpleNamespace(hwnd=111, hwnds=[(111,)])
        capture = SimpleNamespace(hwnd_window=window)
        self.native = SimpleNamespace(
            check=Mock(), run=self.run_keys, is_background=True, _post=SimpleNamespace(hwnd=111), target=111,
            size=(1920, 1080), hwnd_window=window, capture=capture,
        )
        executor = SimpleNamespace(method=capture, check_enabled=Mock(), next_frame=self.capture)
        self.task = SimpleNamespace(executor=executor)
        self.tracker = SimpleNamespace(
            matcher=SimpleNamespace(spec=SimpleNamespace(rotation_means='camera')),
            observe=self.observe, lose=Mock(), is_current=lambda f, now: f is self.current and 0 <= now-f.stamp <= .5,
        )
        self.lease = SimpleNamespace(assert_valid=Mock())

    def sleep(self, seconds):
        self.now += seconds
        if self.interrupt is not None:
            self.interrupt()

    def capture(self, time_out):
        self.assertFalse(self.held - self.allowed_during_capture, '取帧前必须松开方向键')
        self.assertTrue(0 < time_out <= .4)
        self.now += .05
        self.task.executor._last_frame_time = self.now
        return SimpleNamespace(shape=(1080, 1920, 3), view=self.scene.pop(0))

    def observe(self, crop, stamp, floor):
        self.assertFalse(self.held - self.allowed_during_capture)
        if crop is None:
            self.epoch += 1
            return SyntheticFix(False, 'ambiguous', stamp, self.epoch, candidate=(108, 100))
        x, y, heading = crop
        self.current = SyntheticFix(True, 'ok', stamp, self.epoch, (x, y), camera_heading=heading,
                                    character_heading=180., map_rotation=90., confidence=.95)
        return self.current

    def press(self, key):
        self.events.append('+'+key)
        self.held.add(key)

    def release(self, key):
        self.events.append('-'+key)
        self.held.remove(key)

    def run_keys(self, keys, duration, guard, release_when):
        self.assertTrue(0 < duration <= .12)
        key_runtime.hold_keys(lambda k: (self, k), keys, duration, guard, release_when)

    def follow(self, *poses, **kwargs):
        return self.follow_frames(*(p for p in poses for _ in range(2)), **kwargs)

    def follow_frames(self, *poses, path=None, ready=lambda: True, **limits):
        self.scene = [p if isinstance(p, walk.StepView) else scene(p) for p in poses]
        return walk.walk_segment(self.task, self.native, self.lease, path or route((100, 100), (108, 100)),
                                 'leg', self.tracker, lambda frame: frame.view, ready=ready, **limits)

    def camera(self, heading=10.):
        self.tracker.matcher.spec.scale = 1.368
        self.tracker.matcher.spec.rotates = True
        device = SimpleNamespace(_post=self.native._post, _is_mouse=True, press=self.press, release=self.release)
        self.native._key_controller = Mock(return_value=(device, 'right'))
        self.enterContext(patch.object(walk.step_turn, 'monotonic', lambda: self.now))
        self.enterContext(patch.object(walk.step_turn, 'sleep', self.sleep))
        self.allowed_during_capture = {'right'}

        def pulse(keys, duration, guard, release_when):
            from src.daily_flow.camera_turn import check_run
            check_run(keys, duration, release_when)
            self.assertTrue(0 < duration <= 1.35)
            if not self.held:
                self.assertIn(keys, (('a',), ('d',)))
            key_runtime.hold_keys(lambda k: (self, k), keys, duration, guard, release_when)

        def observation(frame):
            self.assertEqual(self.held, {'right'})
            return frame.view

        self.native.run = pulse
        spot = RouteStop('view', '空地', 'observe', 100, 100, 'leg', 1, heading)
        self.path = replace(route((99, 100), (100, 100)), stops=(spot,))
        self.turn = walk.step_turn.BackgroundTurn(Mock(return_value=True), observation)

    def turn_at_end(self, *poses, **limits):
        return self.follow(*poses, path=self.path, turn=self.turn, **limits)

    def test_both_directions_across_north_and_return_to_stop(self):
        for sign, side, reverse in ((1, 'd', 'a'), (-1, 'a', 'd')):
            with self.subTest(sign=sign):
                self.camera(9 * sign)
                self.events.clear()
                start = (100, 100, -sign % 360)
                offset = (100 - 5 * sign, 100, start[-1])
                after = (100 + 4 * sign, 100, 9 * sign % 360)
                end = (100, 100, after[-1])
                arrival = self.turn_at_end(start, start, offset, offset, after, after, end, end)
                back = ['+right', '+' + reverse, '-' + reverse, '-right']
                self.assertEqual(self.events, back + ['+' + side, '-' + side] + back)
                self.assertEqual((arrival.position, arrival.steps, arrival.stop), (end[:2], 5, self.path.stops[0]))
                self.turn.clear.assert_called_with(MAP, (100., 100.), 40.)
                self.assertFalse(self.held)

    def test_heading_alone_never_authorizes_turn_and_already_aligned_needs_no_input(self):
        self.camera()
        self.follow(START, path=self.path)
        self.turn_at_end((100, 100, 12))
        self.assertFalse(self.events)
        self.native._key_controller.assert_not_called()

    def test_turn_needs_explicit_calibration_and_observation_stop(self):
        self.camera()
        for changes in ({'action': 'chest_interact'}, {'heading': None}):
            stop = replace(self.path.stops[0], **changes)
            with self.assertRaises(ValueError):
                self.follow(START, path=replace(self.path, stops=(stop,)), turn=self.turn)
        self.tracker.matcher.spec.scale = 2.
        with self.assertRaises(ValueError):
            self.turn_at_end(START)
        self.tracker.matcher.spec.scale = 1.368
        self.foreground()
        with self.assertRaises(ValueError):
            self.turn_at_end(START, foreground=True)
        self.assertFalse(self.events)

    def test_missing_clearance_prompt_or_unbound_observation_device(self):
        self.camera()
        self.turn.clear.return_value = 1
        with self.assertRaisesRegex(RuntimeError, '区域未核实'):
            self.turn_at_end(START)
        self.turn.clear.return_value = True
        with self.assertRaisesRegex(RuntimeError, '交互提示'):
            self.turn_at_end(scene(START, target='view'))
        self.native._key_controller.return_value[0]._post = None
        with self.assertRaisesRegex(RuntimeError, '观察键设备'):
            self.turn_at_end(START)
        self.assertFalse(self.events)

    def test_repeated_turn_uses_observed_yaw_before_returning(self):
        self.camera(20.)
        first, second = (95, 100, 0), (95, 100, 10)
        after = (104, 100, 10)
        end = (100, 100, 19)
        result = self.turn_at_end(START, START, first, first, after, after, second, second, end)
        self.assertEqual((result.steps, result.position), (6, end[:2]))
        self.assertEqual(self.events.count('+d'), 2)
        self.assertFalse(self.held)

    def test_clearance_revoked_during_strafe_stops_before_another_capture(self):
        self.camera()
        self.turn.clear.side_effect = lambda *args: 'd' not in self.held
        offset = (95, 100, 0)
        with self.assertRaisesRegex(RuntimeError, '区域未核实'):
            self.turn_at_end(START, START, offset, offset)
        self.assertEqual(self.events[-2:], ['+d', '-d'])
        self.assertFalse(self.held)

    def test_measured_small_area_limits_both_strafe_and_recovery(self):
        self.camera()
        self.turn = replace(self.turn, radius_px=15.)
        self.native.run = Mock(wraps=self.native.run)
        after = (106, 100, 9)
        end = (100.9, 100, 9)
        result = self.turn_at_end(START, START, START, after, after, end, end)
        self.assertEqual(result.position, end[:2])
        self.turn.clear.assert_called_with(MAP, (100., 100.), 15.)
        self.assertEqual(self.events, ['+right', '-right', '+d', '-d', '+right', '+a', '-a', '-right'])
        durations = [c.args[1] for c in self.native.run.call_args_list]
        self.assertEqual(durations, [.571, .857])
        self.assertLessEqual(21 * durations[0] + 3, 15)
        self.assertLessEqual(6 + 7 * durations[1] + 3, 15)
        self.assertFalse(self.held)

    def test_short_strafes_with_measured_slow_follow_keep_making_progress(self):
        self.camera(11.)
        self.turn = replace(self.turn, radius_px=14.)
        poses = [START, START, START]
        for heading in (1.7, 3.4, 5.1):
            away, returned = (105, 100, heading), (100, 100, heading)
            poses.extend((away, away, returned, returned))
        result = self.turn_at_end(*poses)
        self.assertEqual(result.position, (100, 100))
        self.assertEqual(self.events.count('+d'), 3)
        self.assertFalse(self.held)

    def test_small_area_failure_never_replays_an_unverified_move(self):
        self.camera()
        self.turn = replace(self.turn, radius_px=14.)
        for pose in ((111, 100, 10), (114.1, 100, 10)):
            self.events.clear()
            with self.assertRaisesRegex(RuntimeError, '余量不足|位移异常'):
                self.turn_at_end(START, START, START, pose, pose)
            self.assertEqual(self.events.count('+d'), 1)
            self.assertNotIn('+a', self.events)
            self.assertFalse(self.held)
        self.events.clear()
        with self.assertRaisesRegex(RuntimeError, '场景'):
            self.turn_at_end(START, scene(START, clear=False))
        self.assertEqual(self.events, ['+right', '-right'])

    def test_unsupported_area_never_authorizes_input(self):
        self.camera()
        for size in (None, False, '14', 13.99, 40.01, float('inf'), float('nan')):
            with self.assertRaises(ValueError):
                replace(self.turn, radius_px=size)
        self.assertFalse(self.events)

    def test_no_follow_and_obstructed_movement_stop(self):
        self.camera()
        offset = (95, 100, 0)
        with self.assertRaisesRegex(RuntimeError, '镜头没有稳定跟随'):
            self.turn_at_end(START, START, offset, offset, START, START, offset, offset, START)
        self.assertEqual(self.events.count('+d'), 2)
        self.assertFalse(self.held)
        self.events.clear()
        with self.assertRaisesRegex(RuntimeError, '受阻'):
            self.turn_at_end(START, START, START)
        self.assertEqual(self.events, ['+right', '+a', '-a', '-right'])

    def test_first_bad_turn_frame_cannot_be_hidden_by_later_arrival(self):
        self.camera()
        a = (95, 100, 0)
        for bad, reason in (((100, 100, -10), '反向'), ((100, 100, 50), '朝向突变'),
                            ((92, 100, 10), '位移方向'), ((120, 100, 10), '位移异常')):
            with self.subTest(bad=bad):
                self.events.clear()
                with self.assertRaisesRegex(RuntimeError, reason):
                    self.follow_frames(START, START, START, START, a, a, a, a, bad, (100, 100, 10),
                                       path=self.path, turn=self.turn)
                self.assertEqual(self.events, ['+right', '+a', '-a', '-right', '+d', '-d'])
                self.assertFalse(self.held)

    def test_observation_failure_releases_right_before_propagating(self):
        self.camera()
        for bad in (scene(START, clear=False), scene(START, floor='upper'), scene(START, target='view'),
                    scene((100, 100, 6)), scene((105, 100, 0))):
            with self.subTest(bad=bad):
                self.events.clear()
                with self.assertRaises(RuntimeError):
                    self.turn_at_end(START, bad)
                self.assertEqual(self.events, ['+right', '-right'])
                self.assertFalse(self.held)

    def test_takeover_while_observing_releases_direction_and_right(self):
        self.camera()

        def take_over():
            if 'a' in self.held:
                self.front = 111

        self.interrupt = take_over
        with self.assertRaisesRegex(RuntimeError, '焦点'):
            self.turn_at_end(START, START)
        self.assertEqual(self.events, ['+right', '+a', '-a', '-right'])
        self.assertFalse(self.held)
        self.tracker.lose.assert_called_once()

    def test_turn_respects_shared_budget_and_double_frame_heading(self):
        self.camera()
        with self.assertRaisesRegex(RuntimeError, '步数'):
            self.turn_at_end(START, START, max_steps=1)
        self.assertEqual(self.events, ['+right', '-right'])
        self.events.clear()
        with self.assertRaisesRegex(RuntimeError, '时间不足'):
            self.turn_at_end(START, timeout=.5)
        with self.assertRaisesRegex(RuntimeError, '稳定跟随'):
            self.follow_frames((100, 100, 3), (100, 100, 8), path=self.path, turn=self.turn)
        self.assertFalse(self.events)

    def test_mirror_and_calibrated_camera(self):
        for x, heading, key in ((108, 0, 'd'), (92, 0, 'a'), (108, 90, 'w'), (108, 270, 's')):
            with self.subTest(x=x, heading=heading):
                self.events.clear()
                at = (100, 100, heading)
                end = (x, 100, heading)
                arrival = self.follow(at, end, path=route(at[:2], end[:2]))
                self.assertEqual((arrival.position, arrival.steps), (end[:2], 1))
                self.assertEqual(self.events, ['+'+key, '-'+key])

    def test_turn_at_recorded_corner_then_return_target_without_interaction(self):
        path = route((100, 100), (108, 100), (108, 92))
        stop = RouteStop('box', '测试箱', 'chest_interact', 108, 92, 'leg', 2)
        result = self.follow(START, (108, 100, 0), scene((108, 92, 0), target='box'),
                             path=replace(path, stops=(stop,)))
        self.assertEqual(result.stop, stop)
        self.assertEqual(self.events, ['+d', '-d', '+w', '-w'])

    def test_small_last_step_reaches_the_chest_without_an_extra_key(self):
        path = route((100, 100), (108, 100))
        stop = RouteStop('box', '测试箱', 'chest_interact', 108, 100, 'leg', 1)
        end = scene((106, 100, 0), target='box')
        result = self.follow(START, (105.3, 100, 0), (105.7, 100, 0), end,
                             path=replace(path, stops=(stop,)))
        self.assertEqual((result.stop, result.steps), (stop, 3))
        self.assertEqual(self.events, ['+d', '-d'] * 3)
        self.assertFalse(self.held)

    def test_small_step_still_requires_both_fixes_inside_endpoint(self):
        a, b = (105.3, 100, 0), (105.7, 100, 0)
        with self.assertRaisesRegex(RuntimeError, '终点位置未稳定'):
            self.follow_frames(START, START, a, a, b, b, (105.9, 100, 0), (106, 100, 0))
        self.assertEqual(self.events, ['+d', '-d'] * 3)

    def drive(self, path, *, yaw=0., speed=11., slide=2., noise=0., at=None, wall=lambda x, y: False, **limits):
        """按键真的会走动：每次走 speed×秒数 再滑 slide 像素，撞墙就停。返回（结果或异常文字，松键后的各处位置）。"""
        luck, here, spots, spans = Random(3), list(at or path.start.xy), [], []

        def run(keys, duration, guard, release_when):
            self.run_keys(keys, duration, guard, release_when)
            spans.append(duration)
            angle, far = radians(yaw + walk.DIRECTIONS[''.join(keys)]), speed*duration + slide
            for _ in range(20):
                x, y = here[0] + far/20*sin(angle), here[1] - far/20*cos(angle)
                if wall(x, y):
                    break
                here[:] = x, y
            spots.append(tuple(here))

        def frame(time_out):
            self.scene = [scene((*(n + luck.uniform(-noise, noise) for n in here), yaw))]
            return self.capture(time_out)

        self.task.executor.next_frame, self.native.run = frame, run
        self.spans = spans
        try:
            return walk.walk_segment(self.task, self.native, self.lease, path, 'leg', self.tracker,
                                     lambda f: f.view, ready=lambda: True, **limits), spots
        except RuntimeError as error:
            return str(error), spots
        finally:
            self.assertFalse(self.held)
            self.assertLessEqual(set(spans), {.07, .12})

    def test_straight_road_is_kept_at_every_camera_heading_in_both_modes(self):
        # 路朝镜头斜后方时没有对应的键，改按后退和侧移交替走，也不能离路超过上限。
        path = route((100, 100), (100, 80), (100, 60))
        for foreground in (False, True):
            if foreground:
                self.foreground()
            for yaw in range(0, 360, 15):
                with self.subTest(yaw=yaw, foreground=foreground):
                    result, spots = self.drive(path, yaw=yaw, slide=1., foreground=foreground)
                    self.assertIsInstance(result, walk.Arrival, result)
                    self.assertLess(max(abs(x-100) for x, _ in spots), walk.MAX_DRIFT)

    def test_square_corner_is_not_cut(self):
        path = route((100, 100), (100, 84), (116, 84))
        for yaw in range(0, 360, 45):
            with self.subTest(yaw=yaw):
                result, spots = self.drive(path, yaw=yaw, slide=1., noise=.1)
                self.assertIsInstance(result, walk.Arrival, result)
                self.assertLess(max(min(walk._deviation((100, 100), (100, 84), p),
                                        walk._deviation((100, 84), (116, 84), p)) for p in spots), walk.MAX_DRIFT)

    def test_passing_a_waypoint_by_a_little_goes_on_along_the_next_leg(self):
        """走过路标不到 4 像素、又在下一段 2 像素以内，接着走下一段。原来会往回走，以「往返」或「偏离」停下。"""
        straight = route((100, 100), (108, 100), (120, 100))
        poses = [(x, 100, 0) for x in (100, 105.5, 110.5, 114, 118.5)]
        self.assertEqual(self.follow(*poses, path=straight).steps, 4)
        corner = route((100, 100), (100, 88), (112, 88))
        self.assertEqual(self.follow((100, 100, 20), (100, 94, 20), (102.5, 87.5, 20), (107, 88, 20), (111, 88, 20),
                                     path=corner).steps, 4)
        self.setUp()
        with self.assertRaisesRegex(RuntimeError, '偏离'):    # 离已核实的路超过 3 像素仍停
            self.follow((100, 100, 0), (100, 94, 0), (100, 90.5, 0), (100, 84.8, 0), path=corner)
        self.assertFalse(self.held)

    def test_start_anywhere_inside_the_radius_is_accepted(self):
        for x, y in ((98.1, 100), (101.9, 100), (100, 101.9), (100, 98.1)):
            with self.subTest(at=(x, y)):
                result, _ = self.drive(route((100, 100), (100, 84)), at=(x, y), slide=1.)
                self.assertIsInstance(result, walk.Arrival, result)

    def test_loop_back_to_the_start_is_walked_in_order(self):
        path = route((100, 100), (100, 88), (112, 88), (112, 100), (101, 100))
        result, spots = self.drive(path, slide=1.)
        self.assertIsInstance(result, walk.Arrival, result)
        self.assertTrue(any(x > 109 and y < 91 for x, y in spots))

    def test_road_centre_and_not_the_far_waypoint_chooses_the_key(self):
        # 离路 2 像素。直接瞄远处路标仍会按 W，导航先往路中间靠。
        self.follow_frames(START, START, *[(102, 94, 0)]*2, *[(100, 88, 0)]*2, *[(100, 82, 0)]*2, (100, 80, 0),
                           (100, 80, 0), path=route((100, 100), (100, 80)))
        self.assertEqual(self.events[:4], ['+w', '-w', '+w', '+a'])

    def test_wall_stops_after_two_steps(self):
        for middle in ((), ((100, 90),)):
            with self.subTest(middle=middle):
                result, spots = self.drive(route((100, 100), *middle, (100, 80)), wall=lambda x, y: y < 99.9)
                self.assertRegex(result, '连续两步未接近路标')
                self.assertEqual(len(spots), 2)

    def test_small_steps_are_counted_again_after_a_waypoint(self):
        result = self.follow(START, (105.7, 100, 0), (106.1, 100, 0), (106.5, 100, 0), (111, 100, 0), (116, 100, 0),
                             path=route((100, 100), (108, 100), (116, 100)))
        self.assertEqual(result.steps, 5)

    def test_slow_second_frame_does_not_spoil_the_starting_pair(self):
        # 起步两张隔了 0.35 秒，认第二张又花 0.2 秒。第二张仍有效，照常出发。
        capture, observe = self.task.executor.next_frame, self.tracker.observe

        def slow_capture(time_out):
            self.now += .3 if len(self.scene) == 3 else 0
            return capture(time_out)

        def slow_observe(*args, **kwargs):
            fix = observe(*args, **kwargs)
            self.now += .2 if len(self.scene) == 2 else 0
            return fix

        self.task.executor.next_frame, self.tracker.observe = slow_capture, slow_observe
        self.assertEqual(self.follow(START, (108, 100, 0)).steps, 1)

    def test_sliding_along_a_wall_is_blocked_even_when_the_goal_gets_nearer(self):
        # 按右前，只沿墙往右滑 0.6 像素。离路标近了 0.5 以上，原来的判据不算受阻。
        poses = [(100 + .6*i, 100, 0) for i in range(6)]
        with self.assertRaisesRegex(RuntimeError, '路段受阻'):
            self.follow(*poses, path=route((100, 100), (112, 94.8)))
        self.assertEqual(self.events, ['+w', '+d', '-d', '-w']*2)

    def test_long_press_only_when_far_and_in_the_middle(self):
        self.drive(route((100, 100), (100, 80)))
        self.assertEqual((self.spans[0], self.spans[-1]), (.12, .07))
        self.drive(route((100, 100), (100, 95)))
        self.assertEqual(set(self.spans), {.07})
        # 偏在一侧时导航给的步子短，离路标再远也只短按。
        self.drive(route((100, 100), (100, 80)), at=(101.9, 100))
        self.assertEqual(self.spans[0], .07)

    def test_reversed_motion_stops_after_one_step(self):
        result, spots = self.drive(route((100, 100), (100, 80)), speed=-11., slide=-1.)
        self.assertRegex(result, '位移与按键方向不符')
        self.assertEqual(len(spots), 1)

    def test_takeover_and_f10_during_a_decision_never_press(self):
        decide = walk.Nav.decide
        for reason, stop in (('焦点', lambda: setattr(self, 'front', self.native.target)),
                             ('F10', lambda: setattr(self.task, '_f10_run', self.task.start_time))):
            with self.subTest(reason=reason):
                self.front, self.task.start_time = 222, object()

                def during(nav, *args, _stop=stop, **kwargs):
                    said = decide(nav, *args, **kwargs)
                    _stop()
                    return said

                with patch.object(walk.Nav, 'decide', during), self.assertRaisesRegex(RuntimeError, reason):
                    self.follow(START)
                self.assertEqual(self.events, [])

    def test_slow_decision_cannot_use_an_expired_fix(self):
        decide = walk.Nav.decide

        def slow(nav, *args, **kwargs):
            said = decide(nav, *args, **kwargs)
            self.now += .3
            return said

        with patch.object(walk.Nav, 'decide', slow), self.assertRaisesRegex(RuntimeError, '定位'):
            self.follow(START)
        self.assertEqual(self.events, [])

    def test_navigation_result_or_unconfirmed_position_stops_with_a_reason(self):
        path = route((100, 100), (108, 100), (116, 100))
        for said, reason in ((walk.Result(walk.BLOCKED, '走不通', (), None), '路段受阻，已停止探索：走不通'),
                             (walk.Result('lost', '定位跳变', (), None), '导航中止，已停止探索：定位跳变'),
                             (walk.LOOK, '导航未能确认位置')):
            with self.subTest(said=said), patch.object(walk.Nav, 'decide', return_value=said):
                with self.assertRaisesRegex(RuntimeError, reason):
                    self.follow(START, path=path)
        self.assertEqual(self.events, [])

    def test_route_without_scale_is_refused_before_any_frame(self):
        plain = replace(route((100, 100), (108, 100)), resource=replace(MAP, units_per_px=None))
        with self.assertRaisesRegex(ValueError, '比例'):
            self.follow(START, path=plain)
        self.assertEqual((self.events, len(self.scene)), ([], 2))

    def test_loss_waits_for_relock_without_moving_on_candidate(self):
        result = self.follow(START, None, (104, 100, 0), (108, 100, 0))
        self.assertEqual(result.steps, 2)
        self.assertEqual(self.events, ['+d', '-d']*2)

    def test_delayed_motion_after_release_does_not_trigger_a_second_step(self):
        capture = self.capture
        released = []

        def delayed(time_out):
            frame = capture(time_out)
            if released and self.now - released[-1] < .65:
                frame.view = scene(START)
            return frame

        release = self.release

        def mark(key):
            release(key)
            released.append(self.now)

        self.release = mark
        self.task.executor.next_frame = delayed
        result = self.follow(START, (105, 100, 0), path=route((100, 100), (105, 100)))
        self.assertEqual((result.steps, self.events), (1, ['+d', '-d']))

    def test_stopping_while_settling_never_represses_or_reads(self):
        def stop():
            self.assertFalse(self.held)
            self.front = self.native.target

        with patch.object(walk, 'sleep', side_effect=lambda _: stop()), self.assertRaisesRegex(RuntimeError, '焦点'):
            self.follow(START)
        self.assertEqual(self.events, ['+d', '-d'])

    def test_not_enough_fresh_time_for_a_single_step(self):
        self.tracker.is_current = lambda f, now: 0 <= now - f.stamp <= .08
        with self.assertRaisesRegex(RuntimeError, '定位剩余时间'):
            self.follow_frames(*([START] * 5))
        self.assertEqual(self.events, [])

    def test_slow_frame_is_replaced_before_first_input(self):
        observe = self.tracker.observe
        count = 0

        def slow(*args, **kwargs):
            nonlocal count
            result = observe(*args, **kwargs)
            count += 1
            if count == 2:
                self.now += .44
            if count <= 3:
                self.assertEqual(self.events, [])
            return result

        self.tracker.observe = slow
        self.follow_frames(START, START, START, (108, 100, 0), (108, 100, 0))
        self.assertEqual(self.events, ['+d', '-d'])

    def test_permanent_loss_does_not_retry_motion(self):
        with self.assertRaisesRegex(RuntimeError, '重新确认'):
            self.follow(START, *([None]*30))
        self.assertEqual(self.events, ['+d', '-d'])
        self.tracker.lose.assert_called_once()

    def test_wall_has_one_bounded_retry_after_relocalization(self):
        with self.assertRaisesRegex(RuntimeError, '受阻'):
            self.follow(START, START, START)
        self.assertEqual(self.events, ['+d', '-d']*2)

    def test_wrong_way_drift_heading_and_overshoot_stop_before_correction(self):
        for pose, reason in (((98, 100, 0), '位移'), ((104, 104, 0), '偏离'), ((104, 100, 45), '镜头'),
                             ((109, 100, 0), '往返')):
            with self.subTest(pose=pose):
                self.events.clear()
                with self.assertRaisesRegex(RuntimeError, reason):
                    self.follow(START, pose, path=route((100, 100), (106, 100)))
                self.assertEqual(self.events, ['+d', '-d'])

    def test_bad_confirmed_fix_stops_before_later_stable_pair(self):
        path = route((100, 100), (124, 100))
        tail = [(104, 100, 0)]*2 + [(114, 100, 0)]*2 + [(124, 100, 0)]*2
        for bad, reason in (((108, 108, 0), '偏离'), ((111, 100, 0), '跳变'), ((104, 104, 0), '偏离'),
                            ((98, 100, 0), '位移'), ((104, 100, 30), '镜头')):
            with self.subTest(bad=bad):
                self.events.clear()
                self.tracker.lose.reset_mock()
                with self.assertRaisesRegex(RuntimeError, reason):
                    self.follow_frames(START, START, bad, *tail, path=path)
                self.assertEqual(len(self.scene), len(tail))
                self.assertEqual(self.events, ['+d', '-d'])
                self.tracker.lose.assert_called_once()

    def test_step_distance_stays_relative_to_pre_step_fix_while_settling(self):
        with self.assertRaisesRegex(RuntimeError, '跳变'):
            self.follow_frames(START, START, (106, 100, 0), (111, 100, 0), (108, 100, 0), (108, 100, 0))
        self.assertEqual(len(self.scene), 2)
        self.assertEqual(self.events, ['+d', '-d'])

    def test_first_fix_in_stable_pair_must_match_pre_step_heading(self):
        with self.assertRaisesRegex(RuntimeError, '镜头'):
            self.follow_frames(START, START, (108, 100, 24), (108, 100, 18))
        self.assertEqual(len(self.scene), 1)
        self.assertEqual(self.events, ['+d', '-d'])

    def test_valid_motion_can_settle_before_stable_pair(self):
        arrival = self.follow_frames(START, START, (104, 100, 0), (108, 100, 0), (108, 100, 0))
        self.assertEqual(arrival.position, (108, 100))
        self.assertEqual(self.events, ['+d', '-d'])

    def test_floor_loading_combat_foreign_prompt_and_bad_heading(self):
        for bad in (scene(START, floor='upper'), scene(START, floor=None), scene(START, clear=False),
                    scene(START, target='other'), scene(START, resource=replace(MAP, region_id='other')),
                    scene((100, 100, None)), scene((100, 100, float('nan')))):
            with self.subTest(bad=bad), self.assertRaises(RuntimeError):
                self.follow(bad)
        self.assertFalse(self.events)

    def test_does_not_move_on_unapproved_or_disconnected_path(self):
        with self.assertRaisesRegex(RuntimeError, '路段条件'):
            self.follow(START, ready=lambda: False)
        with self.assertRaisesRegex(ValueError, '不连续'):
            self.follow(START, path=route((100, 100), (145, 100)))
        self.tracker.matcher.spec.rotation_means = 'character'
        with self.assertRaisesRegex(ValueError, '标定'):
            self.follow(START)
        self.assertFalse(self.events)

    def test_f10_releases_both_keys_without_further_capture(self):
        self.task.start_time = object()
        self.interrupt = lambda: setattr(self.task, '_f10_run', self.task.start_time)
        with self.assertRaisesRegex(RuntimeError, 'F10'):
            self.follow(START, path=route((100, 100), (108, 92)))
        self.assertEqual(self.events, ['+w', '+d', '-d', '-w'])
        self.assertFalse(self.held)

    def test_takeover_mid_step_releases_before_exit(self):
        self.interrupt = lambda: setattr(self, 'front', self.native.target)
        with self.assertRaisesRegex(RuntimeError, '焦点'):
            self.follow(START)
        self.assertEqual(self.events, ['+d', '-d'])

    def test_child_rejected_before_host_access_or_input(self):
        from src.daily_flow.failure import Kind, known_cause

        class Child:
            is_child_session = True

            def __getattr__(self, name):
                raise AssertionError(f'子会话不应访问 {name}')

        self.native = Child()
        with patch.object(walk, '_foreground', side_effect=AssertionError), self.assertRaisesRegex(RuntimeError, '子会话') as caught:
            self.follow(START)
        self.lease.assert_valid.assert_not_called()
        self.task.executor.check_enabled.assert_not_called()
        self.assertEqual(self.events, [])
        self.assertEqual(len(self.scene), 2)
        self.assertIs(known_cause(str(caught.exception)).kind, Kind.NOT_SUBMITTED)

    def test_driver_cannot_fall_back_to_global_input(self):
        for key, value in (('is_background', False), ('_post', None)):
            with patch.object(self.native, key, value), self.assertRaisesRegex(RuntimeError, '绑定'):
                self.follow(START)
        self.assertFalse(self.events)

    def foreground(self):
        self.front = self.native.target
        self.native.is_background = False
        self.native._no_steal_focus = True
        self.native._post = None

    def test_foreground_requires_explicit_selection_and_no_reclaim(self):
        self.foreground()
        with self.assertRaisesRegex(RuntimeError, '绑定'):
            self.follow(START)
        self.native._no_steal_focus = False
        with self.assertRaisesRegex(RuntimeError, '绑定'):
            self.follow(START, foreground=True)
        self.foreground()
        self.front = 222
        with self.assertRaisesRegex(RuntimeError, '焦点'):
            self.follow(START, foreground=True)
        self.assertFalse(self.events)

    def test_foreground_runs_only_bound_direction_and_releases(self):
        self.foreground()
        reached = self.follow(START, (108, 100, 0), foreground=True)
        self.assertEqual((reached.steps, self.events), (1, ['+d', '-d']))
        self.assertFalse(self.held)

    def test_foreground_focus_loss_during_chord(self):
        self.foreground()
        self.interrupt = lambda: setattr(self, 'front', 222)
        with self.assertRaisesRegex(RuntimeError, '焦点'):
            self.follow(START, path=route((100, 100), (108, 92)), foreground=True)
        self.assertEqual(self.events, ['+w', '+d', '-d', '-w'])
        self.assertFalse(self.held)

    def test_foreground_mode_switch_stops_without_more_frames(self):
        self.foreground()
        self.interrupt = lambda: setattr(self.native, 'is_background', True)
        with self.assertRaisesRegex(RuntimeError, '绑定'):
            self.follow(START, foreground=True)
        self.assertEqual(self.events, ['+d', '-d'])
        self.assertFalse(self.held)

    def test_sender_retarget_during_step_releases_and_stops(self):
        self.interrupt = lambda: setattr(self.native._post, 'hwnd', 777)
        with self.assertRaisesRegex(RuntimeError, '绑定'):
            self.follow(START)
        self.assertEqual(self.events, ['+d', '-d'])

    def test_only_second_key_release_fails_first_is_still_released(self):
        release = self.release

        def fail(key):
            release(key)
            if key == 'd':
                raise RuntimeError('模拟松键超时')

        self.release = fail
        with self.assertRaisesRegex(RuntimeError, '松键超时'):
            self.follow(START, path=route((100, 100), (108, 92)))
        self.assertEqual(self.events, ['+w', '+d', '-d', '-w'])

    def test_total_time_and_step_limits(self):
        with self.assertRaisesRegex(RuntimeError, '时间不足'):
            self.follow(START, timeout=.15)
        self.assertFalse(self.events)
        with self.assertRaisesRegex(RuntimeError, '步数上限'):
            self.follow(START, (104, 100, 0), max_steps=1)
        self.assertEqual(self.events, ['+d', '-d'])

    def test_prompts_never_authorize_another_step_or_unconfirmed_chest(self):
        path = route((100, 100), (108, 100))
        stop = RouteStop('box', '测试箱', 'chest_interact', 108, 100, 'leg', 1)
        path = replace(path, stops=(stop,))
        arrived = self.follow(START, (108, 100, 0), path=path)
        self.assertIsNone(arrived.stop)
        self.events.clear()
        with self.assertRaisesRegex(RuntimeError, '提示'):
            self.follow(scene(START, target='box'), path=path)
        self.assertFalse(self.events)

    def test_old_frame_after_release_is_rejected_even_if_newer_than_preceding_frame(self):
        def buffered(time_out):
            frame = self.capture(time_out)
            if self.events:
                self.task.executor._last_frame_time = self.now-.08
            return frame
        self.task.executor.next_frame = buffered
        with self.assertRaisesRegex(RuntimeError, '停步后的新画面'):
            self.follow(START, (108, 100, 0))
        self.assertEqual(self.events, ['+d', '-d'])

    def test_frozen_buffer_copy_cannot_trigger_second_step(self):
        try:
            import numpy as np
        except ImportError:
            self.skipTest('无 NumPy')
        def capture(time_out):
            self.now += .05
            self.task.executor._last_frame_time = self.now
            return np.full((1080, 1920, 3), 1 if self.now < 1.09 else 2, dtype=np.uint8)
        self.task.executor.next_frame = capture
        with self.assertRaisesRegex(RuntimeError, '冻结'):
            walk.walk_segment(self.task, self.native, self.lease, route((100, 100), (108, 100)),
                              'leg', self.tracker, lambda _: scene(START), ready=lambda: True)
        self.assertEqual(self.events, ['+d', '-d'])

    def test_tracker_on_synthetic_minimap_crops(self):
        try:
            import numpy as np
            import cv2  # noqa: F401
        except ImportError:
            self.skipTest('无 OpenCV 或 NumPy')
        from src.daily_flow.modules.exploration.locate import Matcher, MinimapSpec, Tracker
        from src.daily_flow.modules.exploration.replay import Look, render, synthetic_map
        ground = synthetic_map(42, 384, 352)
        spec = MinimapSpec(1., 46., 9., True, 'camera')
        self.tracker = Tracker(Matcher(ground, spec))
        rng = np.random.default_rng(45)
        self.scene = [scene(render(ground, spec, (x, 165, 90), Look(noise=1, icons=0), rng))
                      for x in (190, 190, 190, 190, 196, 196)]
        result = walk.walk_segment(self.task, self.native, self.lease, route((190, 165), (196, 165)),
                                   'leg', self.tracker, lambda frame: frame.view, ready=lambda: True)
        self.assertEqual(self.events, ['+w', '-w'])
        self.assertLess(abs(result.position[0]-196), 1.)

    def test_confirmed_but_stale_never_authorizes_input(self):
        self.tracker.is_current = lambda *args: False
        with self.assertRaisesRegex(RuntimeError, '定位已失效'):
            self.follow(START)
        self.assertFalse(self.events)
