"""大世界公共导航的决定（#878）。合成街区、虚拟时钟，没有游戏画面和输入。"""
import ast
from math import cos, dist, hypot, isfinite, nan, radians, sin
from pathlib import Path
from random import Random
from unittest import TestCase, defaultTestLoader
from unittest.mock import patch

import cv2
import numpy as np

from src.daily_flow.modules import harvest_walk, street_map, street_way, world_nav as nav
from tests import test_harvest_walk, test_street_map

PLACE = nav.Place('map-a', 'v1', 'north', nav.GROUND, 39.0625)
UNIT = PLACE.units_per_px/100
ALL = nav.SURVEYED, nav.INFERRED, nav.GUESS
KEYS = 0, 45, 90, 180, -90, -45


def px(x, y):
    """米（右、前）换成 map_px，原点挪开，免得把坐标系弄混了也看不出来。"""
    return 1000+x/UNIT, 2000-y/UNIT


class City:
    """墙是 (左, 下, 右, 上)，单位米。导航只能从定位和小地图知道它们。"""

    unit = UNIT

    def __init__(self, walls=(), *, at=(0., 0.), yaw=0., speed=4.4, noise=0., seed=1, see=False,
                 age=0., repeat=0.):
        self.walls, self.x, self.y, self.yaw = walls, *at, yaw
        self.speed, self.noise, self.luck, self.see = speed, noise, Random(seed), see
        self.now, self.steps, self.track = 100., [], [at]
        self.fault = lambda fix: fix
        self.grids = 0
        self.age, self.repeat, self.old, self.spots, self.held = age, repeat, None, [(100., *at)], 0.

    def open(self, x, y):
        return not any(a <= x <= c and b <= y <= d for a, b, c, d in self.walls)

    def move(self, heading, seconds):
        self.spots.append((self.now, self.x, self.y))
        self.now, self.held = self.now+seconds, self.held+seconds
        x = self.x+self.speed*seconds*sin(radians(heading))
        y = self.y+self.speed*seconds*cos(radians(heading))
        self.x = x if self.open(x, self.y) else self.x
        self.y = y if self.open(self.x, y) else self.y
        self.track.append((self.x, self.y))
        self.spots.append((self.now, self.x, self.y))

    def shot(self):
        """画面送到时已经旧了 age 秒，位置是拍的时候的。偶尔又送来上一张。"""
        if self.old and self.luck.random() < self.repeat:
            return self.old
        times, xs, ys = zip(*self.spots[-40:])
        stamp = self.now-self.age
        x, y = (float(np.interp(stamp, times, n))+self.luck.uniform(-self.noise, self.noise) for n in (xs, ys))
        self.old = nav.Fix(stamp, px(x, y), self.yaw, PLACE)
        return self.old

    def fix(self, **change):
        if self.age or self.repeat:
            return self.shot()
        x, y = (n+self.luck.uniform(-self.noise, self.noise) for n in (self.x, self.y))
        same = dict(stamp=self.now, position=px(x, y), heading=self.yaw, place=PLACE)
        return self.fault(nav.Fix(**{**same, **change}))

    def view(self):
        """按当前朝向画出小地图。圆外看不到。"""
        self.grids += 1
        s, c = sin(radians(self.yaw)), cos(radians(self.yaw))
        right, front = street_map.X*street_map.CELL, -street_map.Y*street_map.CELL
        x, y = self.x+right*c+front*s, self.y-right*s+front*c
        grid = np.where(street_map.INSIDE, street_map.FREE, street_map.UNKNOWN).astype(np.uint8)
        for a, b, c, d in self.walls:
            grid[street_map.INSIDE & (x >= a) & (x <= c) & (y >= b) & (y <= d)] = street_map.BLOCKED
        return grid

    def key(self, step):
        """只有六个方向键组合，与实际按键一样会偏一点。"""
        return self.yaw+min(KEYS, key=lambda k: abs(nav.wrap(step.heading-self.yaw-k)))

    def hold(self, walk, limit=6000, every=.08, rest=.02):
        """按住走，每 every 秒看一张。只听 watch 的，自己不限时。"""
        for _ in range(limit):
            said = walk.decide(self.now, self.fix(), self.view if self.see else None)
            if isinstance(said, nav.Result):
                return said
            if said == nav.LOOK:
                self.now += .06
                continue
            self.steps.append(said)
            pushed, at = self.key(said), (self.x, self.y)
            while True:
                self.move(pushed, every)
                if walk.watch(self.now, self.fix(), pushed) is not None:
                    break
                assert dist(at, (self.x, self.y)) < said.distance*self.unit+4.5*every+2*self.noise, '走过了这一步的长度'
            self.now += rest
        raise AssertionError('没有结束')

    def tap(self, walk, limit=6000, longest=.12):
        """短按一下，停稳再看。longest 放开后，一次走完整步才看。"""
        pressed = None
        for _ in range(limit):
            said = walk.decide(self.now, self.fix(), self.view if self.see else None, pressed=pressed)
            pressed = None
            if isinstance(said, nav.Result):
                return said
            if said == nav.LOOK:
                self.now += .11
                continue
            self.steps.append(said)
            pressed = self.key(said), min(longest, said.distance*self.unit/abs(self.speed)) if self.speed else .12
            self.move(*pressed)
            self.now += .5
        raise AssertionError('没有结束')


def plan(target=(0., 21.), *, radius=1.1, seconds=240., route=(), **kwargs):
    kwargs.setdefault('allowed', ALL)
    return nav.Nav(px(*target), PLACE, radius/UNIT, 100.+seconds, route=[px(*p) for p in route], **kwargs)


class NavTest(TestCase):
    def check(self, city, result, target=(0., 21.), radius=1.1):
        self.assertEqual(result.status, nav.ARRIVED, result.reason)
        self.assertLessEqual(dist((city.x, city.y), target), radius+1.5*city.noise+1e-6)
        self.assertLessEqual(dist(result.last.position, px(*target))*UNIT, radius+1e-6)
        self.assertEqual(result.last.place.floor, nav.GROUND)
        self.assertEqual(result.path[0], city.first)

    def go(self, city, walk, way='hold'):
        city.first = px(city.x, city.y)
        return getattr(city, way)(walk)

    def test_straight_in_both_modes_and_any_camera_heading(self):
        for way in ('hold', 'tap'):
            for yaw in (0, 25, 130, 180, -93):
                for target in ((0., 21.), (15., -9.), (-12., 3.)):
                    with self.subTest(way=way, yaw=yaw, target=target):
                        city = City(yaw=yaw)
                        self.check(city, self.go(city, plan(target), way), target)
                        self.assertEqual({s.evidence for s in city.steps}, {nav.GUESS})
                        self.assertLess(sum(map(dist, city.track, city.track[1:])), 1.6*hypot(*target))

    def test_first_step_in_map_pixels(self):
        walk, city = plan((2., 2.)), City()
        self.assertEqual(walk.decide(100., city.fix()), nav.LOOK)
        step = walk.decide(100.1, city.fix(stamp=100.1))
        self.assertAlmostEqual(step.heading, 45)
        self.assertAlmostEqual(step.distance, hypot(2, 2)/UNIT)
        self.assertLess(dist(step.aim, px(2, 2)), 1e-6)
        far = plan((0., 21.), max_step=2.)
        far.decide(100., city.fix())
        step = far.decide(100.1, city.fix(stamp=100.1))
        self.assertAlmostEqual(step.distance, 2)
        self.assertLess(dist(step.aim, px(0, 2*UNIT)), 1e-6)

    def test_unseen_wall_is_found_by_real_movement(self):
        for way, patience in (('hold', 6.), ('tap', 40.)):
            for walls in ([(-3, 5, 3, 10)], [(-9, 5, 2, 8)], [(-6, 5, 4, 8), (1, 13, 10, 15)]):
                for yaw in (0, 45, 180):
                    with self.subTest(way=way, walls=walls, yaw=yaw):
                        city, walk = City(walls, yaw=yaw), plan(seconds=900, patience=patience)
                        self.check(city, self.go(city, walk, way))
                        self.assertTrue(walk.detour.way.stops)

    def test_minimap_wall_is_avoided_before_touching_it(self):
        for way in ('hold', 'tap'):
            for walls in ([(-3, 5, 3, 10)], [(-15, 8, 4, 11)], [(-4, 6, 14, 9)]):
                with self.subTest(way=way, walls=walls):
                    city = City(walls, see=True, yaw=30)
                    walk = plan(allowed=(nav.INFERRED,), patience=40.)
                    self.check(city, self.go(city, walk, way))
                    self.assertEqual({s.evidence for s in city.steps}, {nav.INFERRED})
                    self.assertFalse(walk.detour.way.stops)

    def test_narrow_door(self):
        walls = [(-30, 8, -1.6, 11), (1.6, 8, 30, 11)]
        for way in ('hold', 'tap'):
            with self.subTest(way=way):
                city = City(walls, at=(-6., 0.), see=True)
                self.check(city, self.go(city, plan(allowed=(nav.INFERRED,), patience=40.), way))
                through = [x for x, y in city.track if 8 <= y <= 11]
                self.assertTrue(through and all(abs(x) < 1.6 for x in through))

    def test_dead_end_and_sealed_target_stop_as_blocked(self):
        pocket = [(-6, 12, 6, 14), (-6, -4, -4, 14), (4, -4, 6, 14)]
        sealed = [(-5, 16, 5, 17), (-5, 25, 5, 26), (-5, 16, -4, 26), (4, 16, 5, 26)]
        city = City(pocket, see=True)
        self.check(city, self.go(city, plan(patience=12.)))     # 从口袋里退出来再绕，比换边的 6 秒久
        for way, patience in (('hold', 6.), ('tap', 15.)):
            for see in (False, True):
                with self.subTest(way=way, see=see):
                    city = City(sealed, see=see)
                    result = self.go(city, plan(seconds=2000, patience=patience), way)
                    self.assertEqual(result.status, nav.BLOCKED, result.reason)
                    self.assertLess(city.now, 700)
                    self.assertGreater(len(result.path), 3)

    def test_frozen_in_place_tries_both_sides_then_stops(self):
        for way in ('hold', 'tap'):
            city = City(speed=0.)
            self.assertEqual(self.go(city, plan(), way).status, nav.BLOCKED)
            self.assertLess(city.now, 130 if way == 'hold' else 230)     # 短步走大半时间松着键
            turns = {round(nav.wrap(s.heading)/105) for s in city.steps}
            self.assertLessEqual({-1, 1}, turns)

    def test_sway_without_progress_is_bounded(self):
        # 定位在两侧来回晃，人其实没有靠近。
        city, walk = City(), plan(seconds=2000)
        city.move = lambda heading, seconds: (setattr(city, 'now', city.now+seconds),
                                              setattr(city, 'x', .6 if city.x <= 0 else -.6))
        self.assertEqual(self.go(city, walk).status, nav.BLOCKED)
        self.assertLess(city.now, 140)

    def test_unknown_ground_is_not_walked_by_default(self):
        self.assertEqual(nav.Nav(px(0, 9), PLACE, 2, 200).allowed, (nav.SURVEYED,))
        for unknown in (None, np.full((2*street_map.RADIUS+1,)*2, street_map.UNKNOWN, np.uint8)):
            city = City(see=True)
            city.view = lambda: unknown
            result = city.hold(plan(allowed=(nav.SURVEYED, nav.INFERRED)))
            self.assertEqual((result.status, city.steps), (nav.ABORTED, []))
        # 只看漏一张时原地再看，不丢掉整趟。
        city = City(see=True)
        real, seen = city.view, []
        city.view = lambda: seen.append(1) or (None if len(seen) == 1 else real())
        self.assertEqual(city.hold(plan(allowed=(nav.INFERRED,))).status, nav.ARRIVED)

    def test_partly_unknown_step_is_a_guess(self):
        city = City(see=True)
        real = city.view

        def view():
            grid = real()
            grid[street_map.RADIUS-4, :] = street_map.UNKNOWN
            return grid
        city.view = view
        walk = plan()
        walk.decide(100., city.fix())
        self.assertEqual(walk.decide(100.1, city.fix(stamp=100.1), city.view).evidence, nav.GUESS)

    def test_step_through_a_place_already_hit_is_not_inferred(self):
        city, walk = City(see=True), plan()
        walk.decide(100., city.fix())
        walk.decide(100.1, city.fix(stamp=100.1), city.view)
        self.assertTrue(walk._inferred(city.view(), (0., 0., 0.), (0., 4.)))
        walk.detour.hit((0., 0., 0.), 0.)
        self.assertFalse(walk._inferred(city.view(), (0., 0., 0.), (0., 4.)))
        self.assertTrue(walk._inferred(city.view(), (0., 0., 0.), (0., -4.)))

    def test_surveyed_route_is_followed_in_order(self):
        route = [(0, 0), (0, 9), (8, 9), (8, .4), (.5, .4)]     # 起点就在终点半径内，也要走完
        for way in ('hold', 'tap'):
            with self.subTest(way=way):
                city = City()
                walk = plan((.5, .4), radius=.78, route=route, allowed=(nav.SURVEYED,), patience=20.)
                self.check(city, self.go(city, walk, way), (.5, .4), .78)
                self.assertEqual({s.evidence for s in city.steps}, {nav.SURVEYED})
                for x, y in route:
                    self.assertLess(min(dist((x, y), p) for p in city.track), 1.2)

    def test_surveyed_route_stops_when_reality_disagrees(self):
        route = [(0, 0), (0, 12)]
        for way in ('hold', 'tap'):
            with self.subTest(way=way):
                city = City([(-5, 6, 5, 7)])
                result = self.go(city, plan((0, 12), route=route, allowed=(nav.SURVEYED,), patience=20.), way)
                self.assertEqual(result.status, nav.BLOCKED)
                self.assertLess(city.now, 112)
        # 不在路上时没有依据，但没有撞到东西，不能说此路不通。
        for at in ((0., 5.), (6., 0.)):
            city = City(at=at)
            result = self.go(city, plan((0, 12), route=route, allowed=(nav.SURVEYED,)))
            self.assertEqual((result.status, city.steps), (nav.ABORTED, []))
        # 获准时改由小地图绕过去，再接着走原来的路。
        city = City([(-3, 6, 3, 7)], see=True)
        self.check(city, self.go(city, plan((0, 24), route=[(0, 0), (0, 12), (0, 24)])), (0, 24))
        self.assertEqual({s.evidence for s in city.steps[-3:]}, {nav.SURVEYED})
        city = City([(-3, 6, 3, 7)], see=True)
        walk = plan((0, 24), route=[(0, 0), (0, 24)], allowed=(nav.SURVEYED, nav.INFERRED), patience=20.)
        self.check(city, self.go(city, walk, 'tap'), (0, 24))
        self.assertEqual({s.evidence for s in city.steps}, {nav.SURVEYED, nav.INFERRED})

    def test_surveyed_road_without_progress_does_not_become_a_detour(self):
        city = City()       # 每步都有位移，但来回抵消
        city.move = lambda heading, seconds: (setattr(city, 'now', city.now+seconds),
                                              setattr(city, 'y', 0. if city.y else .3))
        result = self.go(city, plan((0, 12), route=[(0, 0), (0, 12)], allowed=(nav.SURVEYED,)), 'tap')
        self.assertEqual(result.status, nav.BLOCKED)
        self.assertEqual({round(s.heading) for s in city.steps}, {0})

    def test_back_on_the_surveyed_road_after_a_detour(self):
        # 绕行时撞上路外的东西，不影响已核实的路。回到路上就不再走绕行的落点。
        walk, city = plan((0, 30), route=[(0, 0), (0, 30)]), City(see=True)

        def look(x, y, **kwargs):
            city.now += .4
            return walk.decide(city.now, city.fix(position=px(x, y)), city.view, **kwargs)
        look(0, 0)
        look(0, 0)
        for x in (.8, 1.6):
            look(x, 1)
        self.assertEqual(look(1.6, 1).evidence, nav.INFERRED)
        self.assertEqual(look(.5, 1).evidence, nav.SURVEYED)
        look(1.6, 1)
        look(1.6, 1, pressed=(90., .12))
        look(1.6, 1, pressed=(90., .12))
        self.assertTrue(walk.detour.way.walls)
        for y in (5, 9, 13):
            said = look(0, y)
        self.assertEqual(said.evidence, nav.SURVEYED)

    def test_minimap_plans_the_way_round_after_a_surveyed_road_is_blocked(self):
        city = City([(-3, .5, 3, 2)], see=True)
        walk = plan((0, 24), route=[(0, 0), (0, 24)], allowed=(nav.SURVEYED, nav.INFERRED))
        for pressed in (None, None, (0., .12), (0., .12)):
            self.assertIsNone(walk.detour.intermediate)
            city.now += .5
            said = walk.decide(city.now, city.fix(), city.view, pressed=pressed)
        self.assertEqual(said.evidence, nav.INFERRED)
        self.assertGreater(abs(nav.wrap(said.heading)), 20)
        self.assertIsNotNone(walk.detour.intermediate)

    def test_replans_when_the_minimap_comes_back(self):
        city = City([(-3, 3, 3, 5)], see=True)
        walk = plan(allowed=(nav.INFERRED,))
        walk.decide(100., city.fix())
        self.assertEqual(walk.decide(100.1, city.fix(stamp=100.1), lambda: None), nav.LOOK)
        self.assertIsInstance(walk.decide(100.2, city.fix(stamp=100.2), city.view), nav.Step)

    def test_hits_are_remembered_on_the_next_leg(self):
        detour = nav.Detour((0., 9.))
        detour.hit((0., 1., 0.), 0.)
        detour.hit((0., 1., 0.), 90.)
        detour.retarget((9., 9.))
        self.assertEqual((len(detour.way.walls), len(detour.way.stops)), (2, 2))

    def test_leaving_the_surveyed_road_is_noticed(self):
        walk, city = plan((0, 30), route=[(0, 0), (0, 30)], allowed=(nav.SURVEYED,)), City()
        walk.decide(100., city.fix())
        self.assertEqual(walk.decide(100.1, city.fix(stamp=100.1)).evidence, nav.SURVEYED)
        for i, x in enumerate((1.1, 1.5), 1):
            said = walk.decide(100.1+i, city.fix(stamp=100.1+i, position=px(x, 4*i)))
            self.assertEqual(getattr(said, 'status', None), nav.ABORTED if x > 3*UNIT else None)

    def test_short_step_needs_two_stalls_and_counts_only_real_presses(self):
        walk, city = plan(), City()

        def say(**kwargs):
            city.now += .5
            return walk.decide(city.now, city.fix(), **kwargs)
        say()
        for _ in range(4):
            self.assertIsInstance(say(), nav.Step)      # 没有按，不能算没走动
        say(pressed=(0., .12))
        self.assertFalse(walk.detour.way.walls)
        city.y += .5
        say(pressed=(0., .12))
        say(pressed=(0., .12))
        self.assertFalse(walk.detour.way.walls)
        city.x += .5                                    # 贴墙横滑
        say(pressed=(0., .12))
        (x, y, u, v), = walk.detour.way.walls
        self.assertEqual((round(u, 6), round(v, 6)), (0, 1))

    def test_reversed_direction_aborts(self):
        for way in ('hold', 'tap'):
            city = City(speed=-5. if way == 'hold' else -15.)
            result = self.go(city, plan(), way)
            self.assertEqual(result.status, nav.ABORTED)
            self.assertIn('相反', result.reason)
            self.assertEqual(len(city.steps), 1)


class FixTest(TestCase):
    """定位可信、断开、恢复和到达。"""

    def setUp(self):
        self.city, self.walk = City(), plan()
        self.look()
        self.assertIsInstance(self.look(), nav.Step)

    def look(self, wait=.1, stop='', **change):
        self.city.now += wait
        return self.walk.decide(self.city.now, self.city.fix(**change), stop=stop)

    def hold(self, wait=.08, **change):
        self.city.now += wait
        return self.walk.watch(self.city.now, self.city.fix(**change), 0.)

    def test_lost_stops_at_once_then_ends(self):
        for change in (dict(position=None), dict(heading=None), dict(position=(nan, 1.)), dict(stamp=0.),
                       dict(stamp=1e6)):
            with self.subTest(change=change):
                self.setUp()
                self.assertIsNone(self.hold())
                self.assertEqual(self.hold(**change), nav.LOOK)
                self.assertEqual(self.hold(), nav.LOOK)         # 恢复后也要先重新决定，不能接着按
                self.assertEqual(self.hold(), nav.LOOK)
                last = self.walk.last
                self.assertEqual(self.look(**change), nav.LOOK)
                for _ in range(30):
                    said = self.look(**change)
                    if said != nav.LOOK:
                        break
                self.assertEqual((said.status, said.last), (nav.LOST, last))
                self.assertFalse(self.walk.detour.way.stops)
                self.assertLess(self.city.now, 103)
                self.assertIs(self.look(), said)                # 结束后不会又走起来

    def test_missing_fix_object_is_also_lost(self):
        self.assertEqual(self.walk.watch(self.city.now+.1, None, 0.), nav.LOOK)

    def test_recovery_needs_two_matching_frames(self):
        self.look(position=None)
        self.assertEqual(self.look(), nav.LOOK)
        self.city.y += 1
        self.assertEqual(self.look(), nav.LOOK)
        self.assertEqual(self.look(heading=40.), nav.LOOK)
        self.assertIsInstance(self.look(heading=40.), nav.Step)
        self.assertEqual(self.walk.last.position, px(0, 1))

    def test_flicker_ends_as_lost(self):
        for i in range(40):
            said = self.look(heading=90.*(i % 2), position=None if not i else px(0, 0))
            if isinstance(said, nav.Result):
                break
        self.assertEqual(said.status, nav.LOST)

    def test_lost_time_is_not_a_blocked_passage(self):
        best = self.walk.detour.best
        for _ in range(8):          # 共断开十几秒，每次都及时恢复
            self.look(position=None)
            self.look(wait=1.6)
            self.assertIsInstance(self.look(), nav.Step)
        way = self.walk.detour
        self.assertEqual((way.attempt, way.way.walls, way.best), (0, [], best))

    def test_lost_between_short_steps_does_not_count_as_a_stall(self):
        for _ in range(6):
            self.city.now += .3
            self.walk.decide(self.city.now, self.city.fix(position=None), pressed=(0., .12))
            self.look()
            self.look()
        self.assertFalse(self.walk.detour.way.walls)
        for _ in range(2):          # 断开前后各一步没走动，不能接起来算
            self.city.now += .3
            self.walk.decide(self.city.now, self.city.fix(), pressed=(0., .12))
            self.look(position=None)
            self.look()
            self.look()
        self.assertFalse(self.walk.detour.way.walls)

    def test_standing_still_while_holding_is_measured_from_the_press(self):
        said = [self.hold(wait=.09) for _ in range(9)]
        self.assertEqual(said, [None]*8+[nav.LOOK])
        self.assertEqual(len(self.walk.detour.way.walls), 1)

    def test_time_before_a_gap_is_not_part_of_a_stall(self):
        for _ in range(7):
            self.assertIsNone(self.hold())
        self.hold(position=None)
        self.look()
        self.assertIsInstance(self.look(), nav.Step)
        for _ in range(7):
            self.assertIsNone(self.hold())
        self.assertFalse(self.walk.detour.way.walls)

    def test_older_frame_is_not_used(self):
        self.hold()
        said = self.walk.watch(self.city.now, self.city.fix(stamp=self.city.now-.05, position=px(0, .5)), 0.)
        self.assertEqual((said, self.walk.last.position), (nav.LOOK, px(0, 0)))

    def test_new_epoch_is_checked_again(self):
        self.assertEqual(self.hold(epoch=1), nav.LOOK)
        self.assertEqual(self.look(epoch=2), nav.LOOK)          # 两张不是同一轮
        self.assertEqual(self.look(epoch=2), self.walk.step)
        self.assertEqual(self.hold(epoch=1), nav.LOOK)
        self.assertEqual(self.hold(epoch=1), nav.LOOK)          # 核对好了也要重新决定
        self.assertIsInstance(self.look(epoch=1), nav.Step)
        self.assertEqual(self.walk.last.epoch, 1)

    def test_jump_is_lost_and_not_recorded(self):
        for say in (self.look, self.hold):
            self.setUp()
            said = say(position=px(9, 0))
            self.assertEqual((said.status, said.reason), (nav.LOST, '定位跳变'))
            self.assertEqual((said.path, said.last.position), ((px(0, 0),), px(0, 0)))

    def test_place_floor_deadline_and_caller_stop(self):
        def other(**change):
            return nav.Place(**{**vars(PLACE), **change})
        for change in (dict(place=other(floor=None)), dict(place=other(floor='roof')), dict(place=None),
                       dict(place=other(coord_version='v2')), dict(place=other(resource_id='map-b')),
                       dict(place=other(region_id='south')), dict(place=other(units_per_px=10.)),
                       dict(stop='手动接管'), dict(wait=240.)):
            with self.subTest(change=change):
                self.setUp()
                said = self.look(**change)
                self.assertEqual(said.status, nav.ABORTED)
                self.assertTrue(said.reason)
                self.assertEqual(said.last.position, px(0, 0))
        self.setUp()
        self.assertEqual(self.walk.watch(self.city.now, self.city.fix(), 0., stop='F10').reason, 'F10')

    def test_arrival_needs_two_new_frames_on_the_same_floor(self):
        self.city.y = 21.
        self.city.now += 10
        self.assertEqual(self.look(wait=0, position=None), nav.LOOK)
        self.setUp()
        near = dict(position=px(0, 4.))
        self.walk = plan((0., 4.))
        self.look(position=px(0, 2.))
        self.assertIsInstance(self.look(position=px(0, 2.)), nav.Step)
        self.assertEqual(self.look(**near), nav.LOOK)
        self.assertEqual(self.walk.decide(self.city.now, self.city.fix(**near)), nav.LOOK)      # 同一张
        self.assertIsInstance(self.look(position=px(0, 2.5)), nav.Step)
        self.assertEqual(self.look(**near), nav.LOOK)
        self.assertEqual(self.look(position=None), nav.LOOK)                                  # 中间断开
        self.assertEqual(self.look(**near), nav.LOOK)
        self.assertEqual(self.look(**near).status, nav.ARRIVED)
        self.walk = plan((0., 4.))
        self.look(**near)
        self.assertEqual(self.look(**near, place=nav.Place(**{**vars(PLACE), 'floor': 'roof'})).status, nav.ABORTED)

    def test_holding_past_the_target_releases(self):
        self.walk = plan((0., 2.), radius=.3)
        self.look()
        self.look()
        self.assertEqual(self.hold(wait=.4, position=px(0, 4.)), nav.LOOK)
        self.assertIsInstance(self.look(position=px(0, 4.)), nav.Step)

    def test_repeated_frame_keeps_holding_until_it_expires(self):
        self.city.now += .08
        self.assertIsNone(self.walk.watch(self.city.now, self.city.fix(), 0.))
        old = self.city.fix()
        self.assertIsNone(self.walk.watch(self.city.now+.2, old, 0.))
        self.assertEqual(self.walk.watch(self.city.now+.6, old, 0.), nav.LOOK)

    def test_bad_requests(self):
        roof = nav.Place(**{**vars(PLACE), 'floor': 'roof'})
        blind = nav.Place(**{**vars(PLACE), 'units_per_px': None})
        for args, kwargs in [(((nan, 0), PLACE, 2, 9), {}), (((0, 0), PLACE, 0, 9), {}),
                             (((0, 0), PLACE, 2, float('inf')), {}), (((0, 0), roof, 2, 9), {}),
                             (((0, 0), blind, 2, 9), {}), (((0, 0), PLACE, 2, 9), dict(route=[(0, 0), (1, 1)])),
                             (((0, 0), PLACE, 2, 9), dict(allowed=('walk',)))]:
            with self.subTest(args=args, kwargs=kwargs), self.assertRaises(ValueError):
                nav.Nav(*args, **kwargs)


class EvidenceTest(TestCase):
    """审查时复现过的问题：依据、一步的长度、松键和断帧的时间。"""

    def begin(self, walk, city=None):
        city = city or City()
        walk.decide(city.now, city.fix())
        city.now += .1
        return city, walk.decide(city.now, city.fix(), city.view if city.see else None)

    def test_roof_hidden_under_the_arrow_is_only_inferred(self):
        def paint(roof):
            image = np.zeros((420, 420, 3), np.uint8)
            cv2.circle(image, (202, 205), 162, (49, 45, 44), -1)
            cv2.circle(image, (202, 205), 162, (126, 164, 186), 4)
            if roof:    # 正前方 2.5 到 5.9 米，宽 5.6 米
                cv2.rectangle(image, (192, 184), (212, 196), (68, 95, 111), -1)
            test_street_map.arrow(image)
            return street_map.read(image)
        r = street_map.RADIUS
        for roof in (False, True):
            grid = paint(roof)
            self.assertTrue((grid[r-10:r+1, r] == street_map.FREE).all())       # 读图看不出有没有屋顶
            city = City(see=True)
            city.view = lambda: grid
            _, step = self.begin(plan(allowed=ALL), city)
            self.assertEqual(step.evidence, nav.INFERRED)
            result = city.hold(nav.Nav(px(0, 21), PLACE, 2, 400))
            self.assertEqual((result.status, city.steps), (nav.ABORTED, []))
        self.assertFalse(hasattr(nav, 'STREET'))

    def test_step_ends_after_its_own_length_whatever_was_pushed(self):
        for off in (0, 22.5, 45, 90):
            for turning in (0, 9):      # 边走边转镜头会走成弧线
                city, step = self.begin(walk := plan((0, 200)))
                gone, pushed = 0., off
                while walk.watch(city.now, city.fix(), pushed) is None:
                    city.move(pushed, .08)
                    gone, pushed = gone+4.4*.08, pushed+turning
                    self.assertLess(gone, step.distance*UNIT+.36)
                self.assertGreater(gone, step.distance*UNIT-.56-.36)

    def test_leaving_the_surveyed_road_releases(self):
        city, step = self.begin(walk := plan((0, 200), route=[(0, 0), (0, 200)], max_step=300.))
        self.assertEqual(step.evidence, nav.SURVEYED)
        while walk.watch(city.now, city.fix(), 40.) is None:
            city.move(40., .08)
        self.assertLess(city.x, 3*UNIT)         # 再走一张画面就出去了，此时还在路上
        self.assertGreater(city.x, UNIT)
        city.now += .1
        self.assertEqual(walk.decide(city.now, city.fix()).evidence, nav.SURVEYED)
        city.x = 3*UNIT+.1                      # 真的出了路就没有依据
        city.now += .1
        self.assertEqual(walk.decide(city.now, city.fix()).evidence, nav.GUESS)

    def test_drifting_sideways_or_reaching_the_next_road_releases_early(self):
        city, step = self.begin(walk := plan((0, 200), route=[(0, 0), (0, 200)]), City(at=(.5, 0.)))
        while walk.watch(city.now, city.fix(), 90.) is None:
            city.move(90., .08)
        self.assertTrue(.8 < city.x < 3*UNIT)
        city, step = self.begin(walk := plan((0, 200), route=[(0, 0), (0, 200)]), City(at=(.3, 0.)))
        while walk.watch(city.now, city.fix(), 90.) is None:
            city.move(90., .08)
        self.assertLess(city.x, .7)     # 再走一张还在路上，但离路边已经太近
        walk = plan((9, 9), route=[(0, 0), (0, 9), (9, 9)])
        walk.index = 1
        walk.detour.retarget(walk.goals[1])
        city, step = self.begin(walk, City(at=(0., 8.)))
        self.assertEqual(step.evidence, nav.SURVEYED)
        for y, said in ((8.05, None), (8.1, nav.LOOK)):      # 下一次来看时就到下一段路了
            city.now, city.y = city.now+.08, y
            self.assertEqual(walk.watch(city.now, city.fix(), 0.), said)

    def test_surveyed_routes_are_kept_at_every_camera_heading(self):
        # 没有后斜向的键，路朝镜头斜后方时按键最多偏 45 度。
        square = [(0, 0), (0, 12), (12, 12), (12, 0), (1, 0)]
        sharp = [(0, 0), (0, 12), (8, 4), (16, 4)]
        ways = (City.hold, {}), (City.tap, {}), (City.tap, dict(longest=9.))
        for drift in (3., 1/UNIT):
            for route, noise in (([(0, 0), (0, 60)], 0.), ([(0, 0), (0, 60)], .1), (square, 0.), (square, .1),
                                 (sharp, .1)):
                for way, kwargs in ways:
                    for yaw in range(0, 360, 5):
                        with self.subTest(drift=drift, route=route, noise=noise, way=way.__name__, yaw=yaw, **kwargs):
                            city = City(yaw=yaw, noise=noise, seed=yaw)
                            walk = nav.Nav(px(*route[-1]), PLACE, 2, 400., drift=drift, patience=20.,
                                           route=[px(*p) for p in route])
                            result = way(city, walk, **kwargs)
                            self.assertEqual(result.status, nav.ARRIVED, result.reason)
                            self.assertEqual({s.evidence for s in city.steps}, {nav.SURVEYED})
                            length = sum(map(dist, route, route[1:]))
                            if way is City.hold or kwargs:
                                self.assertLess(len(city.steps), 2.4*length/(drift*UNIT))

    def test_surveyed_step_lands_on_the_road_for_every_key_error(self):
        """路段两端也算：按键偏 45 度以内，整步走完都不出已核实的范围。第一例来自审查。"""
        luck = Random(5)
        cases = [((-.79, -.6), 60.), *(((r*sin(t), r*cos(t)), 60.) for r in (.3, .7, .99) for t in np.arange(0, 6.3, .2))]
        for _ in range(300):
            end = luck.choice((.3, 1., 2., 12.))
            at = luck.uniform(-1, 1), luck.uniform(-1, end+1)
            if dist(at, (0, min(end, max(0, at[1])))) < 1:
                cases.append((at, end))
        for (x, y), end in cases:
            with self.subTest(x=x, y=y, end=end):
                walk = nav.Nav(px(0, end), PLACE, .1, 400., drift=1/UNIT, route=[px(0, 0), px(0, end)])
                walk.index = 1
                walk.detour.retarget(walk.goals[1])
                for now in (100., 100.1):
                    said = walk.decide(now, nav.Fix(now, px(x, y), 0., PLACE))
                if not isinstance(said, nav.Step):
                    self.assertLess(dist((x, y), (0, end)), .11)    # 已在终点
                    continue
                self.assertGreater(said.distance, 0)
                for off in range(-45, 46, 5):
                    u = x+said.distance*UNIT*sin(radians(said.heading+off))
                    v = y+said.distance*UNIT*cos(radians(said.heading+off))
                    self.assertLessEqual(dist((u, v), (0, min(end, max(0, v)))), 1+1e-6, off)

    def test_walk_from_beside_and_behind_the_start(self):
        for at in ((-.79, -.6), (.6, -.75), (0, -.95), (.95, 0), (-.9, .3)):
            for yaw in range(0, 360, 15):
                for way, kwargs in ((City.hold, {}), (City.tap, dict(longest=9.))):
                    with self.subTest(at=at, yaw=yaw, way=way.__name__):
                        city = City(at=at, yaw=yaw)
                        walk = nav.Nav(px(0, 8), PLACE, 2, 400., drift=1/UNIT, patience=20., route=[px(0, 0), px(0, 8)])
                        self.assertEqual(way(city, walk, **kwargs).status, nav.ARRIVED)
                        self.assertLess(len(city.steps), 40)
                        self.assertLess(max(dist((x, y), (0, min(8, max(0, y)))) for x, y in city.track), 1.01)

    def test_long_surveyed_road_is_kept_with_keys_that_never_point_along_it(self):
        for way in ('hold', 'tap'):
            for yaw in (20, -15, 22):
                city = City(yaw=yaw)
                walk = nav.Nav(px(0, 60), PLACE, 2, 400., route=[px(0, 0), px(0, 60)])
                self.assertEqual(getattr(city, way)(walk).status, nav.ARRIVED)
                self.assertLess(max(abs(x) for x, _ in city.track), 3*UNIT)

    def test_released_time_is_not_evidence(self):
        road = dict(max_step=300.)
        for pause, coast in ((.8, 0.), (30., 0.), (.8, -3.4)):      # 松键后被推回去也不算
            city, _ = self.begin(walk := plan((0, 200), **road))
            for _ in range(8):
                city.move(0., .08)
                self.assertIsNone(walk.watch(city.now, city.fix(), 0.))
            city.now += pause
            city.y += coast
            self.assertIsInstance(walk.decide(city.now, city.fix()), nav.Step)
            for metres in (.2, .3, .3):
                city.now += .08
                city.y += metres
                self.assertIsNone(walk.watch(city.now, city.fix(), 0.))
            self.assertEqual((walk.detour.way.walls, walk.refuted), ([], -1))

    def test_waiting_without_pressing_never_blocks(self):
        city, _ = self.begin(walk := plan((0, 200), seconds=9999))
        for _ in range(12):
            city.now += 30
            self.assertIsInstance(walk.decide(city.now, city.fix()), nav.Step)
        for _ in range(12):     # 每次只按一下，按键之外的时间不算
            city.now += 30
            city.y += .25
            self.assertIsInstance(walk.decide(city.now, city.fix(), pressed=(0., .12)), nav.Step)
        self.assertEqual((walk.detour.attempt, walk.detour.way.walls), (0, []))
        self.assertAlmostEqual(walk.held, 12*.12)
        walk.decide(city.now+.1, city.fix(stamp=city.now+.1), pressed=(0., 60.))        # 不会比实际过去的时间长
        self.assertAlmostEqual(walk.held, 12*.12+.1)

    def test_a_tap_too_short_to_move_is_not_a_stall(self):
        city, _ = self.begin(walk := plan())
        for seconds, metres in ((.02, .05), (.02, .05), (.02, .05), (.02, .05), (.02, .05), (.02, .05)):
            city.now += .5
            city.y += metres
            walk.decide(city.now, city.fix(), pressed=(0., seconds))
        self.assertFalse(walk.detour.way.walls)

    def test_long_gap_while_holding_is_a_lost_fix(self):
        city, _ = self.begin(walk := plan((0, 200), max_step=300.))
        city.move(0., .08)
        self.assertIsNone(walk.watch(city.now, city.fix(), 0.))
        held = walk.held
        city.now += 3
        self.assertEqual(walk.watch(city.now, city.fix(), 0.), nav.LOOK)
        self.assertIsNotNone(walk.lost)
        city.now += .1
        self.assertEqual(walk.decide(city.now, city.fix()), nav.LOOK)
        city.now += .1
        self.assertIsInstance(walk.decide(city.now, city.fix()), nav.Step)
        self.assertEqual((walk.detour.way.walls, walk.refuted), ([], -1))
        self.assertAlmostEqual(walk.held, held+3)       # 键确实按着，只算进换边的时间

    def test_repeated_frames_do_not_hide_a_long_gap(self):
        """重复送来的旧画面不能掩盖两张新画面隔了多久。隔 0.5 秒以内仍照常走。"""
        for repeats, broken in ((3, False), (5, True)):
            with self.subTest(repeats=repeats):
                city, _ = self.begin(walk := plan((0, 200), max_step=300.))
                city.move(0., .08)
                old = city.fix()
                self.assertIsNone(walk.watch(city.now, old, 0.))
                for _ in range(repeats):
                    city.move(0., .09)
                    self.assertIsNone(walk.watch(city.now, old, 0.))
                held = walk.held
                city.move(0., .09)
                self.assertEqual(walk.watch(city.now, city.fix(), 0.), nav.LOOK if broken else None)
                self.assertEqual(walk.lost is not None, broken)
                self.assertAlmostEqual(walk.held, held+.09)
                if broken:      # 松键后两张新画面对得上才继续
                    city.now += .1
                    self.assertEqual(walk.decide(city.now, city.fix()), nav.LOOK)
                    city.now += .1
                    self.assertIsInstance(walk.decide(city.now, city.fix()), nav.Step)

    def test_stuck_presses_are_bounded_when_the_first_frame_is_bad(self):
        for bad in ('lost', 'stale', 'repeated', 'none', 'epoch'):
            for road in (True, False):
                with self.subTest(bad=bad, road=road):
                    walk = plan((0, 60), route=[(0, 0), (0, 60)] if road else (), seconds=9999,
                                allowed=(nav.SURVEYED,) if road else ALL)
                    city, said, taps, epoch = City(), nav.LOOK, 0, 0
                    old = city.fix()
                    while not isinstance(said, nav.Result):
                        pressed = None
                        if isinstance(said, nav.Step):
                            taps, pressed, epoch = taps+1, (said.heading, .12), epoch+(bad == 'epoch')
                            self.assertLess(taps*.12, 25)
                        city.now += .3
                        fix = city.fix(epoch=epoch)
                        if pressed:
                            fix = {'lost': nav.Fix(city.now), 'stale': city.fix(stamp=city.now-.6),
                                   'repeated': old, 'none': None, 'epoch': fix}[bad]
                        said = walk.decide(city.now, fix, pressed=pressed)
                        old = fix
                    self.assertEqual(said.status, nav.BLOCKED, said.reason)
                    self.assertEqual(bool(walk.detour.way.walls), bad == 'repeated')    # 断开不能记成墙
                    if bad == 'repeated' and road:
                        self.assertEqual(taps, 2)

    def test_stuck_holding_with_slow_frames_is_bounded(self):
        for gap in (.55, .3):
            for lose in (True, False):
                walk, city, total, said = plan((0, 60), seconds=9999), City(), 0., nav.LOOK
                while not isinstance(said, nav.Result):
                    city.now += .1
                    said = walk.decide(city.now, city.fix())
                    while isinstance(said, nav.Step) or said is None:
                        city.now, total = city.now+gap, total+gap
                        said = walk.watch(city.now, None if lose else city.fix(), 0.)
                        self.assertLess(total, 30)
                self.assertEqual(said.status, nav.BLOCKED)
                self.assertEqual(bool(walk.detour.way.walls), not lose and gap < .5)

    def test_old_and_repeated_frames_do_not_stop_an_open_road(self):
        line, square = [(0, 0), (0, 30)], [(0, 0), (0, 12), (12, 12), (12, 0), (1, 0)]
        for age in (0., .05, .1, .2, .35):
            for every in (.05, .1, .2, None):       # None 为短步走
                for repeat in (0., .15):
                    for i, yaw in enumerate((0, 18, 69, 135, 200, 290)):
                        route, drift = (line, square)[i % 2], (3., 1/UNIT)[i//2 % 2]
                        with self.subTest(age=age, every=every, repeat=repeat, yaw=yaw):
                            city = City(yaw=yaw, noise=.1, seed=yaw, age=age, repeat=repeat)
                            walk = nav.Nav(px(*route[-1]), PLACE, 2, 400., drift=drift, route=[px(*p) for p in route])
                            result = city.hold(walk, every=every, rest=every) if every else city.tap(walk, longest=9.)
                            self.assertEqual(result.status, nav.ARRIVED, result.reason)
                            self.assertLess(max(min(dist(nav._foot(a, b, p), p) for a, b in zip(route, route[1:]))
                                                for p in city.track), drift*UNIT)

    def test_stuck_with_old_and_repeated_frames_is_bounded(self):
        for age in (0., .05, .1, .2, .35):
            for every in (.05, .1, .2, None):
                for repeat in (0., .15):
                    for at in (0., .5, .97, -1.1):
                        with self.subTest(age=age, every=every, repeat=repeat, at=at):
                            city = City(speed=0., at=(at, 0.), age=age, repeat=repeat)
                            walk = nav.Nav(px(0, 30), PLACE, 2, 400., route=[px(0, 0), px(0, 30)])
                            result = city.hold(walk, every=every, rest=every) if every else city.tap(walk)
                            self.assertEqual(result.status, nav.BLOCKED, result.reason)
                            self.assertLess(city.held, 6.5)

    def test_holding_is_refused_when_looks_are_too_far_apart(self):
        for every, status in ((.2, nav.ARRIVED), (.25, nav.ABORTED), (.4, nav.ABORTED), (.6, nav.ABORTED)):
            city = City(age=.1)
            result = city.hold(nav.Nav(px(0, 30), PLACE, 2, 400., route=[px(0, 0), px(0, 30)]), every=every)
            self.assertEqual(result.status, status)
            self.assertEqual('隔得太久' in result.reason, status == nav.ABORTED)
            self.assertLess(abs(city.x), 3*UNIT)

    def test_a_frame_from_before_the_release_is_neither_lost_nor_evidence(self):
        city, _ = self.begin(walk := plan((0, 200), route=[(0, 0), (0, 200)]))
        city.move(0., .16)
        self.assertIsNone(walk.watch(city.now-.08, city.fix(stamp=city.now-.13, position=px(0, .13)), 0.))
        self.assertEqual(walk.watch(city.now, city.fix(stamp=city.now-.05, position=px(0, .5)), 0.), nav.LOOK)
        released, last = city.now, walk.last
        for wait, stamp in ((.05, -.05), (.1, 0.), (.2, 0.)):
            self.assertEqual(walk.decide(released+wait, city.fix(stamp=released+stamp)), nav.LOOK)
            self.assertEqual((walk.last, walk.lost), (last, None))
        self.assertEqual(walk.decide(released+.6, city.fix(stamp=released)), nav.LOOK)
        self.assertIsNotNone(walk.lost)         # 一直没有新画面仍按断开处理
        self.assertEqual(walk.decide(released+2.7, city.fix(stamp=released)).status, nav.LOST)

    def test_old_frames_are_placed_at_the_time_they_were_taken(self):
        for road in (False, True):
            city = City(age=.35)
            walk = plan((0, 200), max_step=300., route=[(0, 0), (0, 200)] if road else ())
            for _ in range(2):
                city.now += .1
                said = walk.decide(city.now, city.fix())
            self.assertIsInstance(said, nav.Step)
            city.move(0., .05)
            self.assertIsNone(walk.watch(city.now, city.fix(), 0.))     # 按键前的那段时间没有在走
            self.assertEqual([t for t, *_ in walk.detour.way.path], [0.])
            for _ in range(10*(not road)):
                city.move(0., .05)
                self.assertIsNone(walk.watch(city.now, city.fix(), 0.))
            city.now += .5
            self.assertIsInstance(walk.decide(city.now, city.fix()), nav.Step)
            # 最后一张之后走的不留空档。已核实的路上每步重新算。
            path = walk.detour.way.path
            if road:
                self.assertFalse(path)
            else:
                self.assertGreater(len(path), 3)
                self.assertAlmostEqual(path[-1][0], walk.held)
                self.assertAlmostEqual(path[-1][2]-path[0][2], 4.4*(path[-1][0]-path[0][0]), delta=.01)

    def test_a_surveyed_road_without_progress_while_holding_is_refuted(self):
        for age in (0., .35):       # 画面旧时每次按得短，看不出位移，按够 patience 才知道
            city = City([(-3, 6, 3, 7)], see=True, age=age)
            walk = plan((0, 24), route=[(0, 0), (0, 24)])
            self.assertEqual(city.hold(walk).status, nav.ARRIVED)
            self.assertEqual(walk.refuted, 1)

    def test_losses_after_real_movement_do_not_change_sides(self):
        walk, city = plan((0, 60), seconds=9999), City()
        for _ in range(100):
            for bad in (True, False, False):
                city.now += .3
                said = walk.decide(city.now, None if bad else city.fix(), pressed=(0., .12) if bad else None)
            self.assertIsInstance(said, nav.Step)
            city.y += .5
        self.assertEqual((walk.detour.attempt, walk.detour.hurt), (0, None))
        self.assertAlmostEqual(walk.held, 99*.12)

    def test_frame_taken_before_the_press_is_not_a_stall(self):
        city, _ = self.begin(walk := plan())
        for _ in range(6):
            down = city.now
            city.move(0., .12)
            city.now += .2
            shot = city.fix(stamp=down+.05, position=px(0, city.y-.52))
            self.assertEqual(walk.decide(city.now, shot, pressed=(0., .12)), nav.LOOK)
            city.now += .1
            self.assertIsInstance(walk.decide(city.now, city.fix()), nav.Step)
        self.assertEqual((walk.detour.way.walls, walk.stalls), ([], 0))
        self.assertAlmostEqual(walk.held, 6*.12)

    def test_invalid_press_is_refused(self):
        city, _ = self.begin(walk := plan())
        for pressed in ((0., nan), (0., -.1), (0., 0.), (0., float('inf')), (nan, .1)):
            with self.subTest(pressed=pressed), self.assertRaises(ValueError):
                walk.decide(city.now+.1, city.fix(stamp=city.now+.1), pressed=pressed)
        self.assertEqual(walk.held, 0)

    def test_delay_in_delivering_a_frame_is_not_a_stall(self):
        city, _ = self.begin(walk := plan((0, 200), max_step=300.))
        began = city.now
        for shot, late in ((.28, 0), (.32, 0), (.36, 0), (.4, 0), (.41, .47)):      # 一直在走，最后一张送晚了
            fix = nav.Fix(began+shot, px(0, 4.4*shot), 0., PLACE)
            self.assertIsNone(walk.watch(began+shot+late, fix, 0.))
        self.assertFalse(walk.detour.way.walls)

    def test_blocked_needs_evidence_near_here_on_this_leg(self):
        def end(at, hit, route=(), leg=None):
            walk = plan((0, 60), route=route, allowed=(nav.INFERRED,), seconds=999)
            city = City(at=at, see=True)
            city.view = lambda: None
            if leg is not None:
                walk.index = leg
                walk.detour.retarget(walk.goals[leg])
            walk.detour.hit((*hit, 0.), 0.)
            if leg is not None:
                walk.index += 1
                walk.detour.retarget(walk.goals[leg+1])
            result = city.hold(walk)
            self.assertFalse(city.steps)
            return result.status
        x, y = px(0, 0)
        origin = x*UNIT, -y*UNIT
        self.assertEqual(end((0, 29), origin), nav.ABORTED)
        self.assertEqual(end((0, 1), origin), nav.BLOCKED)
        self.assertEqual(end((0, 1), origin, [(0, -9), (0, 0), (0, 30), (0, 60)], 1), nav.ABORTED)

    def test_large_radius_only_counts_at_the_final_target(self):
        for metres, units in ((2., 39.0625), (1.1, 10.), (6., 39.0625)):
            place = nav.Place(**{**vars(PLACE), 'units_per_px': units})
            unit = units/100

            class Small(City):
                def fix(self, **change):
                    return super().fix(**{**dict(position=(self.x/unit, -self.y/unit), place=place), **change})
            route = [(x/unit, -y/unit) for x, y in ((0, 0), (0, 9), (9, 9))]
            for off in (0, 20):
                walk = nav.Nav(route[-1], place, metres/unit, 400., route=route)
                city = Small(yaw=off)
                city.unit = unit
                result = city.tap(walk)
                self.assertEqual(result.status, nav.ARRIVED, (metres, units, off, result.reason))
                self.assertLess(min(dist(p, (0, 9)) for p in city.track), walk.drift)

    def test_corner_is_passed_only_on_the_next_road(self):
        walk = plan((9, 9), route=[(0, 0), (0, 9), (9, 9)], radius=6.)
        origin = px(0, 0)[0]*UNIT, -px(0, 0)[1]*UNIT
        walk.index = 1
        for spot, passed in (((0, 7.9), False), ((0, 8.5), True), ((1.1, 9), True), ((0, 9.8), False), ((3, 9), False)):
            self.assertEqual(walk._passed((origin[0]+spot[0], origin[1]+spot[1])), passed, spot)

    def test_same_stamp_with_other_content_is_not_a_repeat(self):
        roof = nav.Place(**{**vars(PLACE), 'floor': 'roof'})
        for change, status in ((dict(place=roof), nav.ABORTED), (dict(epoch=1), None), (dict(position=None), None),
                               (dict(position=px(0, .3)), None)):
            for hold in (True, False):
                with self.subTest(change=change, hold=hold):
                    city, _ = self.begin(walk := plan())
                    args = city.now+.05, city.fix(**change)
                    said = walk.watch(*args, 0.) if hold else walk.decide(*args)
                    if status:
                        self.assertEqual(said.status, status)
                    else:
                        self.assertEqual(said, nav.LOOK)
                        self.assertEqual(walk.lost is not None, hold)       # 停下后只当作旧画面，不算断开

    def test_next_leg_reads_the_minimap_again(self):
        detour = nav.Detour((0., 9.), lambda: np.full((2*street_map.RADIUS+1,)*2, street_map.FREE, np.uint8))
        detour.way.unsure = detour.way.bend = 0., 8.
        detour.steer((0., 8., 0.), 0.)
        self.assertIsNone(detour.intermediate)
        detour.retarget((20., 9.))
        self.assertIsNone(detour.way.bend)
        detour.steer((0., 8., 0.), 0.)
        self.assertIsNotNone(detour.intermediate)


class RandomTest(TestCase):
    def test_random_blocks_always_end_and_arrival_is_true(self):
        ends = []
        for seed in range(48):
            luck = Random(seed)
            walls = []
            while len(walls) < 7:
                x, y = luck.uniform(-14, 14), luck.uniform(3, 24)
                wall = x, y, x+luck.uniform(1, 10), y+luck.uniform(1, 5)
                if not (wall[0] <= 1 and wall[2] >= -1 and wall[1] <= 1):
                    walls.append(wall)
            city = City(walls, yaw=luck.uniform(-180, 180), noise=.1, seed=seed, see=seed % 2 == 0)

            def fault(fix):
                kind = luck.random()
                return fix if kind > .03 else nav.Fix(fix.stamp) if kind > .003 else None
            city.fault = fault
            tap = seed % 3 == 0
            walk = plan((luck.uniform(-9, 9), 28.), seconds=600, patience=25. if tap else 6.)
            result = city.tap(walk) if tap else city.hold(walk)
            ends.append(result.status)
            self.assertLess(city.now, 701)
            self.assertTrue(all(isfinite(n) for s in city.steps for n in (s.heading, s.distance, *s.aim)))
            self.assertTrue(all(s.distance <= 10+1e-9 for s in city.steps))
            if result.status == nav.ARRIVED:
                self.assertLess(dist(px(city.x, city.y), result.last.position)*UNIT, .2)
        self.assertGreater(ends.count(nav.ARRIVED), 30, ends)

    def test_pure_noise_never_arrives(self):
        for seed in range(20):
            luck, walk, now = Random(seed), plan((0., 40.), seconds=60), 100.
            for _ in range(2000):
                now += luck.uniform(.03, .3)
                spot = px(luck.gauss(0, 1), luck.gauss(0, 1))
                fix = luck.choice([None, nav.Fix(now),
                                   nav.Fix(now-luck.random(), spot, luck.uniform(0, 360), PLACE)])
                said = walk.decide(now, fix) if luck.random() < .5 else walk.watch(now, fix, luck.uniform(0, 360))
                if isinstance(said, nav.Result):
                    break
            self.assertIn(getattr(said, 'status', None), (nav.LOST, nav.ABORTED, nav.BLOCKED))


class GatheringTest(TestCase):
    """采集换用 Detour 或 Nav 时走法不变：现有采集行走测试照样通过，合成街区里每一帧位置都相同。"""

    class Path(nav.Detour):
        def __init__(self, target, frame):
            super().__init__(target, None if frame is None else lambda: street_map.read(frame()),
                             harvest_walk.SIDE_SECONDS)

        def steer(self, pose, now):
            """采集的画线要整条规划路径，由适配处自己留。"""
            self.plan = ()
            find = self.way._route

            def route(*args):
                found = find(*args)
                self.plan = harvest_walk.world_path(pose, found.path) if found else ()
                return found
            with patch.object(self.way, '_route', route):
                return super().steer(pose, now)

        def blocked(self, pose, heading, now, detect_sway=False):
            if detect_sway and harvest_walk.lateral_stall(self.way.path, now, pose[:2], heading):
                self.hit(pose, heading)
                return True
            return super().blocked(pose, heading, now)

    def test_existing_walk_tests_pass_with_detour(self):
        with patch.object(harvest_walk, '_Path', self.Path):
            for case in vars(test_harvest_walk).values():
                if isinstance(case, type) and issubclass(case, TestCase):
                    for name in defaultTestLoader.getTestCaseNames(case):
                        with self.subTest(name=name):
                            getattr(case(name), name)()

    @staticmethod
    def through_nav(city, target, view):
        """采集 go() 的按键循环，改由 Nav 决定。"""
        walk = nav.Nav((target[0]/UNIT, -target[1]/UNIT), PLACE, 1.1/UNIT, 240., max_step=200., allowed=ALL,
                       patience=harvest_walk.SIDE_SECONDS)
        count = 0

        def seen():
            nonlocal count
            count += 1      # 每次取样都是新画面，虚拟时钟不走时也一样
            (x, y), now = city.point, city.now+count*1e-12
            return now, nav.Fix(now, (x/UNIT, -y/UNIT), city.heading, PLACE)

        def release():
            if walk.watch(*seen(), city.heading+harvest_walk.gather_walk.DIRECTIONS[held]) is not None:
                return True
            return key(held) != held

        def key(old):
            aim = step.aim[0]*UNIT, -step.aim[1]*UNIT
            return harvest_walk.gather_walk._direction(nav.bearing(city.point, aim)-city.heading, old)

        while True:
            step = walk.decide(*seen(), view)
            if isinstance(step, nav.Result):
                return step.status == nav.ARRIVED
            if step == nav.LOOK:
                if walk.lost is not None:
                    city.sleep(.055)
                continue
            held = key(None)
            city.run(tuple(held), .65, lambda: None, release)

    def test_every_position_is_the_same(self):
        pocket = [(-6, 12, 6, 14), (-6, -4, -4, 14), (4, -4, 6, 14)]

        def track(kind, walls, yaw, see, target):
            city, chart = test_harvest_walk.City(yaw, walls, speed=4.4), City(walls, yaw=yaw)

            def read(_=None):
                chart.x, chart.y = city.point
                return chart.view()
            if kind is None:
                return self.through_nav(city, target, read if see else None), city.now, city.history
            with patch.object(harvest_walk, '_Path', kind), patch.object(street_map, 'read', read):
                return city.route(target, frame=object if see else None), city.now, city.history
        for walls in ([], [(-3, 5, 3, 10)], [(-6, 5, 4, 8), (1, 13, 10, 15)], pocket):
            for yaw, see, target in ((0, False, (0., 21.)), (70, False, (5., 30.)), (130, True, (0., 21.)),
                                     (0, True, (5., 30.))):
                # .08 秒一帧时，.8 秒、6 秒和少走一半都正好压线，舍入会决定早一帧还是晚一帧。两边都错开一点再比。
                with (self.subTest(walls=walls, yaw=yaw, see=see),
                      patch.multiple(street_way, WATCH=.79, SHORT=.49),
                      patch.object(harvest_walk, 'SIDE_SECONDS', 5.99)):
                    now = track(harvest_walk._Path, walls, yaw, see, target)
                    self.assertEqual(track(self.Path, walls, yaw, see, target), now)
                    self.assertEqual(track(None, walls, yaw, see, target), now)


class BoundaryTest(TestCase):
    def test_no_gameplay_input_or_clock(self):
        tree = ast.parse(Path(nav.__file__).read_text(encoding='utf-8'))
        names = {n.module for n in ast.walk(tree) if isinstance(n, ast.ImportFrom)}
        names |= {a.name for n in ast.walk(tree) if isinstance(n, ast.Import) for a in n.names}
        self.assertLessEqual(names, {'collections.abc', 'dataclasses', 'functools', 'math'} | {
            'src.daily_flow.modules'+n for n in ('', '.marker_walk', '.street_routes', '.street_way')})
