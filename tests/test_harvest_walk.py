"""合成平面和虚拟时钟。所有按键发给模拟驱动。"""
from math import cos, dist, radians, sin
from types import SimpleNamespace
from unittest import TestCase
from unittest.mock import Mock, patch

from src.daily_flow.camera_turn import check_run
from src.daily_flow.modules import harvest_walk as hw
from src.daily_flow.modules.world_tracking import Tracking
from tests.test_gather_walk import World


class City(World):
    def __init__(self, yaw=0, bounds=(), **kwargs):
        super().__init__(heading=yaw, **kwargs)
        self.bounds = bounds
        self.messages = []

    def open(self, x, y):
        return not any(left <= x <= right and low <= y <= high for left, low, right, high in self.bounds)

    def run(self, keys, seconds, guard, release):
        check_run(keys, seconds, release)
        guard()
        self.keys.append(keys)
        end = self.now+seconds
        angle = radians(self.heading + hw.gather_walk.DIRECTIONS[''.join(keys)])
        self.held = True
        try:
            while self.now < end:
                guard()
                self.now += .08
                x, y = self.point
                u, v = x+self.speed*.08*sin(angle), y+self.speed*.08*cos(angle)
                x = u if self.open(u, y) else x
                y = v if self.open(x, v) else y
                self.point = x, y
                self.history.append(self.point)
                if release():
                    break
        finally:
            self.held = False

    def say(self, msg):
        if self.held:
            raise AssertionError('仍在按键时发送进度')
        self.messages.append(msg)

    def route(self, target=(0., 21.), radius=1.1, sample=None, manual=False, frame=None):
        with (patch.object(hw, 'PlayerInput') as person,
              patch.object(hw, 'monotonic', lambda: self.now),
              patch.object(hw, 'sleep', self.sleep)):
            person.return_value.__enter__.return_value.acting.side_effect = lambda: manual and self.held
            w = hw.Walker(self, self, SimpleNamespace(assert_valid=Mock()), sample or self.sample, self.say, frame)
            return w.go(target, radius)


class WalkTest(TestCase):
    def test_heading_and_arbitrary_world_origin(self):
        for angle in (0, 25, 83, 130, 180, -20, -93, -143):
            with self.subTest(yaw=angle):
                w = City(angle)
                w.point = 458., -972.
                target = 495., -914.
                self.assertTrue(w.route(target))
                self.assertLessEqual(dist(w.point, target), 1.1)
                self.assertFalse(w.held)

    def test_planned_walk_rejoins_forward_within_input_range(self):
        # 下一段先直走再拐弯，站定拾取会录到重复坐标。不能把离线 1.5 米误作脱离路线。
        for offset, expected in ((1.5, True), (7., False)):
            with self.subTest(offset=offset), patch.object(hw, 'PlayerInput') as person:
                city, goals = City(), []
                city.point = offset, 2.
                person.return_value.__enter__.return_value.acting.return_value = False
                with (patch.object(hw, 'monotonic', lambda: city.now),
                      patch.object(hw, 'sleep', city.sleep)):
                    walk = hw.Walker(city, city, SimpleNamespace(assert_valid=Mock()), city.sample,
                                     city.say, on_plan=lambda _, aim, __: goals.append((city.point, aim)))
                    arrival = walk.follow([(0,0), (0,9), (0,9), (6,9)], (6,9), 1.1)
                self.assertEqual(arrival, expected, city.messages)
                self.assertFalse(city.held)
                if expected:
                    here, aim = goals[0]
                    self.assertEqual(aim[0], 0)
                    self.assertGreater(aim[1], here[1])
                    self.assertLessEqual(dist(here, aim), 6)
                    self.assertTrue(all(dist(pos, guide) <= 6 for pos, guide in goals))
                    self.assertLessEqual(dist(city.point, (6,9)), 1.1)
                else:
                    self.assertFalse(city.keys)

    def test_already_there(self):
        w = City()
        self.assertTrue(w.route((.4, .5)))
        self.assertFalse(w.keys)

    def test_detect_wall_then_walk_around_either_end(self):
        for bounds in [(-3, 5, 3, 10), (-9, 5, 2, 8), (-2, 5, 9, 8)]:
            for angle in (0, 45, 90, 180):
                with self.subTest(bounds=bounds, angle=angle):
                    w = City(angle, [bounds])
                    self.assertTrue(w.route(), (w.point,w.messages))
                    self.assertLessEqual(dist(w.point, (0., 21.)), 1.1)
                    self.assertFalse(w.held)
                    self.assertTrue(any('受阻' in m for m in w.messages))
                    self.assertTrue(all(w.open(*p) for p in w.history))

    def test_unreachable_tries_both_sides_then_skips(self):
        w = City(0, speed=0)
        self.assertFalse(w.route())
        self.assertFalse(w.held)
        self.assertTrue(any('a' in k for k in w.keys))
        self.assertTrue(any('d' in k for k in w.keys))
        self.assertIn('跳过', w.messages[-1])
        self.assertLess(w.now, 30)

    def test_early_map_avoidance(self):
        from tests.test_street_map import blank
        grid = blank()
        c = hw.street_map.RADIUS
        grid[c-26:c-10, c-5:c+20] = hw.street_map.BLOCKED
        with patch.object(hw.street_map, 'read', return_value=grid):
            path = hw._Path((0,25), lambda: object())
            x, y = path.steer((0,0,0), 0)
            self.assertLess(x, -0.1)
            self.assertTrue(any(u < -1 for u,v in path.plan))
            self.assertLess(dist(path.plan[-1],(0,25)),1)

    def test_turn_local_plan_to_east(self):
        route = hw.world_path((100,-50,90), ((0,0),(0,5),(3,5)))
        for actual, expected in zip(route, ((100,-50),(105,-50),(105,-53))):
            self.assertLess(dist(actual,expected),1e-6)

    def test_opposite_keys_release_immediately(self):
        w = City(speed=-5.)
        with self.assertRaisesRegex(RuntimeError,'方向与定位相反'):
            w.route()
        self.assertFalse(w.held)
        self.assertEqual(len(w.keys),1)

    def test_stops_while_holding(self):
        for reason in ('失焦', 'F10', '定位丢失', '定位跳变', '手动操作', '窗口或尺寸变化', '取位过慢'):
            with self.subTest(reason=reason):
                w = City()
                if reason in ('F10','失焦'):
                    w.interrupt = reason

                def sample():
                    if w.keys and reason == '定位丢失':
                        return None
                    if w.keys and reason == '定位跳变':
                        return (60., 0., 0.)
                    if w.keys and reason == '窗口或尺寸变化':
                        w.size = 2560, 1440
                    if w.keys and reason == '取位过慢':
                        w.now += 1
                    return w.sample()
                with self.assertRaisesRegex(RuntimeError, reason):
                    w.route(sample=sample, manual=reason=='手动操作')
                self.assertFalse(w.held)
                self.assertEqual(w.keys, [('w',)])

    def test_interrupted_walk_cannot_join_a_return_leg_across_the_wall(self):
        for event in (hw.Event.COMBAT, hw.Event.MENU):
            with self.subTest(event=event), patch.object(hw, 'PlayerInput') as person:
                city = City()
                person.return_value.__enter__.return_value.acting.return_value = False
                cues = [event, None]

                def capture():
                    if city.keys and cues:
                        city.point = (2., .4)
                        return cues.pop(0)
                    return list(city.sample())

                def tracking():
                    return Tracking(capture, tuple, lambda _, pose: pose, clock=lambda: city.now)

                with patch.object(hw, 'monotonic', lambda: city.now), patch.object(hw, 'sleep', city.sleep):
                    walker = hw.Walker(city, city, SimpleNamespace(assert_valid=Mock()), city.sample,
                                       city.say, tracking=tracking)
                    with self.assertRaisesRegex(RuntimeError, '定位丢失'):
                        walker.follow([(0, 0), (0, 6), (2, 6), (2, 0)], (2, 0), .8)
                self.assertEqual(city.keys, [('w',)])
                self.assertFalse(city.held)
                self.assertLess(city.now, 3.)

    def test_lose_single_frame(self):
        w = City()
        seen = []

        def sample():
            seen.append(w.held)
            if len(seen) != 3:
                return w.sample()
        self.assertTrue(w.route(sample=sample))
        self.assertEqual(seen[:5], [False,False,True,False,False])

    def test_unstable_initial_fix_sends_nothing(self):
        w = City()
        i = 0
        def unstable():
            nonlocal i
            i += 1
            return (0, 0, 90*(i%2))
        with self.assertRaisesRegex(RuntimeError, '定位丢失'):
            w.route(sample=unstable)
        self.assertEqual(w.keys, [])

    def test_multiple_obstacles_at_normal_walking_speed(self):
        for yaw in (15, 135, -45):
            w = City(yaw, [(-6, 5, 4, 8), (1, 13, 10, 15)], speed=4.4)
            self.assertTrue(w.route())
            self.assertLessEqual(dist(w.point, (0., 21.)), 1.1)
            self.assertFalse(w.held)


class SharedDetourTest(TestCase):
    """绕行规则来自 world_nav 后，采集这边的画线、提示、取图次数和停止时机不变。"""

    WALL = '前方受阻，已松键重新寻找通路'

    def grid(self):
        from tests.test_street_map import blank
        grid, c = blank(), hw.street_map.RADIUS
        grid[c-26:c-10, c-5:c+20] = hw.street_map.BLOCKED
        return grid

    def walk(self, city, target=(0., 21.), *, points=None, sample=None, frame=None, on_plan=None, lease=None,
             acting=lambda: False):
        with (patch.object(hw, 'PlayerInput') as person, patch.object(hw, 'monotonic', lambda: city.now),
              patch.object(hw, 'sleep', city.sleep)):
            person.return_value.__enter__.return_value.acting.side_effect = acting
            walker = hw.Walker(city, city, lease or SimpleNamespace(assert_valid=Mock()), sample or city.sample,
                               city.say, frame, on_plan)
            return walker.follow(points, target, 1.1) if points else walker.go(target, 1.1)

    def test_one_off_leg_frame_invalidates_first_recovery_fix(self):
        city = City()
        samples = [None, (.8, .4, 0.), (1.1, .4, 0.), (.4, .4, 0.), (.1, .4, 0.)]
        held = []

        def sample():
            if city.keys and samples:
                held.append(city.held)
                return samples.pop(0)
            return city.sample()

        self.assertTrue(self.walk(city, target=(0, 8), points=[(0, 0), (0, 8)], sample=sample))
        self.assertEqual(held, [True, False, False, False, False])

    def test_pause_invalidates_bypass_and_reloads_local_map_without_resetting_budget(self):
        with patch.object(hw.street_map, 'read', side_effect=[self.grid(), None]) as read:
            path = hw._Path((0, 25), object)
            self.assertNotEqual(path.steer((0, 0, 0), 0), (0, 25))
            path.attempt = 1
            path.escape = (3., 5.)
            path.pause()
            self.assertFalse(path.plan)
            self.assertEqual(path.steer((0, 0, 0), .2), (0, 25))
            self.assertEqual(path.attempt, 1)
            self.assertEqual(read.call_count, 2)

    def test_drawn_path_is_not_brought_back_by_position_jitter(self):
        """直走过一次后，定位在 3 米线上来回，没有重新认小地图就不再画旧路。"""
        with patch.object(hw.street_map, 'read', return_value=self.grid()):
            path = hw._Path((0, 3.2), object)
            drawn = []
            for y, now in ((0., 0.), (.3, .2), (.1, .3)):
                path.steer((0., y, 0.), now)
                drawn.append(bool(path.plan))
        self.assertEqual(drawn, [True, False, False])

    def test_drawn_path_stays_until_the_planned_step_is_over(self):
        reads = []

        def read(_):
            reads.append(1)
            return grid
        grid = self.grid()
        with patch.object(hw.street_map, 'read', read):
            path = hw._Path((0, 25), object)
            aim = path.steer((0, 0, 0), 0)
            plan = path.plan
            self.assertTrue(plan)
            # 0.45 秒内不重新找路，也不能让画出的线闪没。镜头转了，线仍按找路时的方位画。
            self.assertEqual(path.steer((0, .2, 30), .3), aim)
            self.assertEqual((path.plan, len(reads)), (plan, 1))
            # 快到这一步的落点就直走，不再画旧线。
            self.assertEqual(path.steer((aim[0], aim[1], 0), .4), (0, 25))
            self.assertEqual(path.plan, ())
            # 小地图看不清时直走，也不留旧线。
            path.steer((0, 0, 0), 1)
            self.assertTrue(path.plan)
            grid = None
            self.assertEqual(path.steer((0, 0, 0), 2), (0, 25))
            self.assertEqual(path.plan, ())

    def test_changing_sides_hides_the_line_and_skips_the_minimap_nearby(self):
        reads, grid = [], self.grid()

        def read(_):
            reads.append(1)
            return grid
        with patch.object(hw.street_map, 'read', read):
            path = hw._Path((0, 25), object)
            path.steer((0, 0, 0), 0)
            # 采集按时钟算，松键等待也计入 6 秒。
            path.steer((0, 0, 0), 5.9)
            self.assertEqual((path.attempt, len(reads)), (0, 2))
            aim = path.steer((0, 0, 0), 6)
            self.assertEqual((path.attempt, path.escape, path.plan), (1, aim, ()))
            # 到了侧面，附近的小地图刚被证明不准，不认图，直接走。
            path.steer((*aim, 0), 7)
            self.assertEqual((path.plan, len(reads)), ((), 2))

    def test_sideways_sway_is_a_wall_only_on_a_recorded_route(self):
        for route in (False, True):
            path = hw._Path((0, 25), None)
            hits = [path.blocked(((-1)**i*.6, 0, 0), 0, i*.1, route) for i in range(7)]
            self.assertEqual(any(hits), route)
            self.assertEqual(bool(path.way.walls), route)

    def test_messages_when_nothing_moves(self):
        city, plans = City(speed=0), []
        self.assertFalse(self.walk(city, on_plan=lambda *args: plans.append(args)))
        said = [m for m, before in zip(city.messages, [None, *city.messages]) if m != before]
        sides = [f'未能接近采集点，换边绕行 {n}/3' for n in (1, 2, 3)]
        self.assertEqual(said, [self.WALL, sides[0], self.WALL, sides[1], self.WALL, sides[2], self.WALL,
                                '采集点多次绕行仍无法接近，已松键跳过'])
        self.assertEqual({escape for _, _, escape in plans}, {False, True})
        self.assertTrue(all(plan == () for plan, _, _ in plans))

    def test_messages_on_a_recorded_route(self):
        city = City(speed=0)
        self.assertFalse(self.walk(city, (0, 9), points=[(0, 0), (0, 9)]))
        self.assertEqual(set(city.messages[:-1]), {self.WALL})
        self.assertEqual(city.messages[-1], '偏离规划或受阻，已松键跳过')
        self.assertFalse(city.held)

    def test_lost_fix_ends_after_two_seconds(self):
        city = City()
        with self.assertRaisesRegex(RuntimeError, '小地图定位丢失，已停止采集'):
            self.walk(city, sample=lambda: None)
        self.assertAlmostEqual(city.now, 2., delta=.06)
        self.assertEqual(city.keys, [])

    def test_stop_while_the_next_step_is_being_decided(self):
        """找路或画线期间按 F10、失焦、接管、换窗口或租约失效，都在按键前停下。"""
        for where in ('frame', 'plan'):
            for reason in ('F10', '失焦', '手动操作', '窗口或尺寸变化', '租约失效'):
                with self.subTest(where=where, reason=reason):
                    city, stopped = City(), []

                    def check(value=None):
                        if stopped and reason in ('F10', '失焦', '租约失效'):
                            raise RuntimeError(reason)

                    def stop(*_):
                        self.assertFalse(city.held)
                        stopped.append(1)
                        if reason == '窗口或尺寸变化':
                            city.size = 2560, 1440
                    lease = SimpleNamespace(assert_valid=check if reason == '租约失效' else Mock())
                    if reason in ('F10', '失焦'):
                        city.check = check
                    with (patch.object(hw.street_map, 'read', return_value=None),
                          self.assertRaisesRegex(RuntimeError, reason)):
                        self.walk(city, frame=stop if where == 'frame' else object,
                                  on_plan=stop if where == 'plan' else None, lease=lease,
                                  acting=lambda: bool(stopped) and reason == '手动操作')
                    self.assertEqual((len(stopped), city.keys, city.messages), (1, [], []))

    def test_keys_are_released_when_stopped_during_a_detour(self):
        for reason in ('F10', '失焦', '小地图定位丢失', '定位跳变', '取位过慢', '手动操作', '窗口或尺寸变化', '移动到采集点超时'):
            with self.subTest(reason=reason):
                city = City(bounds=[(-3, 5, 3, 10)])
                detour = []

                def on_plan(_, __, ___):
                    if self.WALL in city.messages:
                        detour.append(len(city.keys))

                def sample():
                    if detour and reason == '小地图定位丢失':
                        return None
                    if detour and city.held:
                        if reason in ('F10', '失焦'):
                            city.interrupt = reason
                        elif reason == '定位跳变':
                            return 60., 0., 0.
                        elif reason == '取位过慢':
                            city.now += 1
                        elif reason == '窗口或尺寸变化':
                            city.size = 2560, 1440
                        elif reason == '移动到采集点超时':
                            city.now += 240
                    return city.sample()
                with self.assertRaisesRegex(RuntimeError, reason):
                    self.walk(city, sample=sample, on_plan=on_plan,
                              acting=lambda: reason == '手动操作' and bool(detour) and city.held)
                self.assertFalse(city.held)
                # 停下后没有再按键。
                self.assertEqual(len(city.keys), detour[0]+1)
