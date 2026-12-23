"""小地图定位、状态规则和离线评估（#188）。地图和小地图都由代码画出，数字不代表游戏内效果。"""
import contextlib
import csv
import io
import json
from math import hypot
from pathlib import Path
import tempfile
import unittest

import cv2
import numpy as np

from src.daily_flow.modules.exploration.geo import angle_diff
from src.daily_flow.modules.exploration.locate import (GROUND, REASONS, Fix, Match, Matcher, MinimapSpec, Rules,
                                                       Tracker)
from src.daily_flow.modules.exploration.replay import Look, Sample, evaluate, render, scenario, synthetic_map
from tests.test_explore_map import write_pack
from tools import explore_replay

FIXED = MinimapSpec(1.5, 50, 6, False)
TURNING = MinimapSpec(1.5, 50, 6, True)
PLACES = ((400, 300), (256, 384), (640.4, 511.7), (850, 200), (120, 640))


class MatcherTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.ground = synthetic_map(1)
        cls.fixed = Matcher(cls.ground, FIXED)

    def near(self, match, place, limit=1.0):
        self.assertEqual(match.reason, 'ok')
        self.assertLess(hypot(match.position[0] - place[0], match.position[1] - place[1]), limit)

    def test_fixed_map_global_search(self):
        rng = np.random.default_rng(3)
        for place in PLACES:
            with self.subTest(place):
                match = self.fixed.locate(render(self.ground, FIXED, (*place, 0), rng=rng))
                self.near(match, place)
                self.assertEqual(match.rotation, 0)
                self.assertGreater(match.confidence, 0.4)

    def test_turning_map_gives_position_and_rotation(self):
        matcher, rng = Matcher(self.ground, TURNING), np.random.default_rng(4)
        for place, turn in zip(PLACES, (0, 47, 133.3, 260, 359)):
            with self.subTest(turn=turn):
                match = matcher.locate(render(self.ground, TURNING, (*place, turn), rng=rng))
                self.near(match, place)
                self.assertLess(angle_diff(match.rotation, turn), 1.5)

    def test_color_crop_and_inputs_are_not_modified(self):
        crop = render(self.ground, FIXED, (400, 300, 0))
        color = cv2.cvtColor(crop, cv2.COLOR_GRAY2BGR)
        before = color.copy(), self.ground.copy()
        self.near(self.fixed.locate(color), (400, 300))
        self.assertTrue((color == before[0]).all() and (self.ground == before[1]).all())

    def test_black_flat_menu_and_cover_are_not_accepted(self):
        crop = render(self.ground, FIXED, (400, 300, 0))
        self.assertEqual(self.fixed.locate(np.zeros_like(crop)).reason, 'flat')
        self.assertEqual(self.fixed.locate(np.full_like(crop, 130)).reason, 'flat')
        rng = np.random.default_rng(5)
        for _ in range(6):
            page = cv2.resize(rng.integers(0, 255, (9, 9), np.uint8), crop.shape, interpolation=cv2.INTER_NEAREST)
            self.assertEqual(self.fixed.locate(page).reason, 'no_match')
        for side in range(4):
            covered = np.rot90(crop, side).copy()
            covered[:, :int(crop.shape[1] * .42)] = 90
            covered = np.rot90(covered, -side).copy()
            self.assertIn(self.fixed.locate(covered).reason, ('covered', 'no_match'))

    def test_small_cover_with_high_score_is_still_reported(self):
        # 只盖住两个扇区时整体分数仍过线，靠扇区核对拦下。
        crop = render(self.ground, FIXED, (400, 300, 0), Look(noise=0, icons=0))
        half = crop.shape[0] // 2
        crop[:half, half:] = 110
        match = self.fixed.locate(crop)
        self.assertGreater(match.score, Rules().score_min)
        self.assertEqual(match.reason, 'covered')

    def test_lookalike_streets_are_ambiguous(self):
        ground = self.ground.copy()
        ground[500:700, 700:900] = ground[200:400, 300:500]
        matcher = Matcher(ground, FIXED)
        for place in ((400, 300), (800, 600)):
            self.assertEqual(matcher.locate(render(ground, FIXED, (*place, 0))).reason, 'ambiguous')
        self.near(matcher.locate(render(ground, FIXED, (640, 200, 0))), (640, 200))

    def test_position_that_can_slide_along_a_road_is_ambiguous(self):
        ground = self.ground.copy()
        rows = np.random.default_rng(6).integers(40, 220, 300, np.uint8)
        ground[200:500, 200:800] = cv2.GaussianBlur(rows[:, None].repeat(600, 1), (0, 0), 1.5)
        crop = render(ground, FIXED, (500, 350, 0), Look(noise=3, icons=0))
        matcher = Matcher(ground, FIXED)
        self.assertEqual(matcher.locate(crop).reason, 'ambiguous')

    def test_local_search_notices_a_weakly_marked_road(self):
        # 路上只有很淡的纹理：最高点是对的，但沿路滑动分数几乎不变。跟踪范围小于 exclusion 时也要发现。
        ground, rng = self.ground.copy(), np.random.default_rng(6)
        rows = rng.integers(40, 220, 300).astype(np.float32)[:, None].repeat(600, 1)
        road = cv2.GaussianBlur(rows + rng.normal(0, 30, rows.shape).astype(np.float32), (0, 0), 1.5)
        ground[200:500, 200:800] = np.clip(road, 0, 255)
        matcher = Matcher(ground, FIXED)
        match = matcher.locate(render(ground, FIXED, (500, 350, 0), Look(noise=1, icons=0)), (500, 350), 12)
        self.assertLess(abs(match.position[0] - 500), 2)
        self.assertEqual(match.reason, 'ambiguous')

    def test_texture_in_only_part_of_the_view_is_not_enough(self):
        ground = self.ground.copy()
        ground[200:400, 300:500] = 100
        ground[225:300, 400:475] = self.ground[225:300, 400:475]  # 只有右上角有内容
        match = Matcher(ground, FIXED).locate(render(ground, FIXED, (400, 300, 0), Look(noise=2, icons=0)))
        self.assertGreater(match.score, Rules().score_min)
        self.assertEqual((match.agree, match.reason), (1, 'ambiguous'))

    def test_round_plaza_has_position_but_no_direction(self):
        ground = self.ground.copy()
        yy, xx = np.mgrid[-100:100, -100:100]
        ground[250:450, 400:600] = (128 + 80 * np.sin(np.hypot(xx + .5, yy + .5) / 5)).astype(np.uint8)
        match = Matcher(ground, TURNING).locate(render(ground, TURNING, (500, 350, 70), Look(noise=2, icons=0)))
        self.near(match, (500, 350), 2)
        self.assertIsNone(match.rotation)

    def test_map_border_is_not_clamped_to_a_wrong_position(self):
        # 圆形区域伸出地图几个像素时，最相似的可选位置停在边界上。
        ground = synthetic_map(2)
        padded = cv2.copyMakeBorder(ground, 60, 60, 60, 60, cv2.BORDER_REFLECT)
        matcher = Matcher(ground, FIXED)
        for u in (70, 72, 74):
            match = matcher.locate(render(padded, FIXED, (u + 60, 360, 0)))
            self.assertNotEqual(match.reason, 'ok')
        self.near(matcher.locate(render(padded, FIXED, (80 + 60, 300 + 60, 0))), (80, 300))

    def test_wrong_scale_or_rotation_setting_never_confirms_a_wrong_place(self):
        for spec in (MinimapSpec(1.95, 50, 6, False), MinimapSpec(1.0, 50, 6, False), TURNING):
            for place in PLACES[:4]:
                match = self.fixed.locate(render(self.ground, spec, (*place, 120)))
                self.assertNotEqual(match.reason, 'ok')

    def test_local_search_stays_inside_its_radius(self):
        crop = render(self.ground, FIXED, (400, 300, 0))
        self.near(self.fixed.locate(crop, (404, 298), 12), (400, 300))
        self.assertFalse(self.fixed.locate(crop, (400, 420), 12).ok)
        self.assertFalse(self.fixed.locate(crop, (412, 300), 8).ok)

    def test_parameters_have_no_defaults_and_are_checked(self):
        with self.assertRaises(TypeError):
            MinimapSpec()
        for args in ((0, 50, 6, False), (1, 50, 60, False), (float('nan'), 50, 6, False), (1, 50, 6, 1),
                     (1, 50, 6, True, 'north'), (1, 50, 6, False, 'camera')):
            with self.subTest(args), self.assertRaises(ValueError):
                MinimapSpec(*args)
        with self.assertRaises(ValueError):
            Rules(confirm_frames=1)
        with self.assertRaises(ValueError):
            Matcher(self.ground, MinimapSpec(1, 15, 2, False))
        with self.assertRaises(ValueError):
            Matcher(self.ground, MinimapSpec(20, 50, 2, False))
        with self.assertRaises(ValueError):
            Matcher(self.ground.astype(np.float32), FIXED)


class Scripted:
    """按剧本返回匹配结果，并记录每次搜索范围。用于单独核对状态规则。"""

    def __init__(self, spec=FIXED, rules=Rules()):
        self.spec, self.rules, self.script, self.calls = spec, rules, [], []

    def locate(self, crop, near=None, radius=None):
        self.calls.append((near, radius))
        return self.script.pop(0)


def hit(u, v=0.0, turn=10.0):
    return Match('ok', (float(u), float(v)), turn, .9, .3, 1.0)


MISS = Match('no_match', (5.0, 5.0), None, .3)


class TrackerTest(unittest.TestCase):
    def setUp(self):
        self.matcher = Scripted()
        self.tracker = Tracker(self.matcher)
        self.now = 0.0

    def see(self, *script, dt=.1, floor=GROUND):
        self.matcher.script[:] = script
        self.now += dt
        fix = self.tracker.observe(np.zeros((4, 4), np.uint8), self.now, floor)
        self.assertEqual(self.matcher.script, [])
        self.assertIn(fix.reason, REASONS)
        if not fix.confirmed:
            self.assertEqual((fix.position, fix.map_rotation, fix.camera_heading, fix.character_heading), (None,) * 4)
        return fix

    def lock(self, u=0.0):
        fixes = [self.see(hit(u)) for _ in range(3)]
        self.assertEqual([f.confirmed for f in fixes], [False, False, True])
        return fixes[-1]

    def test_needs_three_new_frames_each_searched_globally(self):
        fix = self.lock()
        self.assertEqual(self.matcher.calls, [(None, None)] * 3)
        self.assertTrue(self.tracker.is_current(fix, self.now))
        self.assertEqual(self.see(hit(1)).position, (1, 0))
        near, radius = self.matcher.calls[-1]
        self.assertEqual(near, (0, 0))
        self.assertAlmostEqual(radius, 6 + 60 * .1)

    def test_repeated_or_invalid_frames_are_not_evidence(self):
        frame = np.zeros((8, 8), np.uint8)
        self.matcher.script[:] = [hit(0)]
        self.tracker.observe(frame, 1.0, GROUND)
        other = np.zeros((8, 8), np.uint8)
        for crop, stamp in ((frame, 1.1), (frame[:4, :4], 1.2), (other, 1.0), (other, .5), (other, None),
                            (other, float('nan')), (None, 1.3), (other[:4], 1.3), (other.astype(float), 1.3)):
            fix = self.tracker.observe(crop, stamp, GROUND)
            self.assertEqual((fix.confirmed, fix.reason), (False, 'stale'))
        self.assertEqual(len(self.matcher.calls), 1)
        self.now = 1.0
        self.assertFalse(self.see(hit(0)).confirmed)
        self.assertTrue(self.see(hit(0)).confirmed)

    def test_one_bad_frame_during_recovery_restarts_the_count(self):
        self.see(hit(0)), self.see(hit(0)), self.see(MISS)
        self.lock()

    def test_moving_too_far_between_candidates_restarts_the_count(self):
        self.see(hit(0)), self.see(hit(0))
        self.assertEqual(self.see(hit(13)).reason, 'jump')  # 0.1 秒内上限为 12
        self.assertFalse(self.see(hit(13)).confirmed)
        self.assertTrue(self.see(hit(24)).confirmed)

    def test_every_loss_voids_the_old_position(self):
        for reason in ('flat', 'no_match', 'covered', 'ambiguous', 'edge'):
            with self.subTest(reason):
                old, epoch, bad = self.lock(), self.tracker.epoch, Match(reason, (3.0, 3.0), None, .5)
                fix = self.see(bad, bad)
                self.assertEqual((fix.confirmed, fix.reason, fix.epoch), (False, reason, epoch + 1))
                self.assertFalse(self.tracker.is_current(old, old.stamp))
                self.assertFalse(self.tracker.locked)
                calls = len(self.matcher.calls)
                self.lock()  # 恢复须重新连续三帧，且不在旧位置附近搜索
                self.assertEqual(self.matcher.calls[calls:], [(None, None)] * 3)
                self.assertFalse(self.tracker.is_current(old, old.stamp))
                self.tracker.lose()

    def test_sudden_jump_needs_fresh_confirmation(self):
        old = self.lock()
        fix = self.see(MISS, hit(500))
        self.assertEqual((fix.confirmed, fix.reason, fix.candidate), (False, 'jump', (500, 0)))
        self.assertFalse(self.tracker.is_current(old, self.now))
        self.assertFalse(self.see(hit(500)).confirmed)
        self.assertEqual(self.see(hit(500)).position, (500, 0))

    def test_unknown_floor_is_never_located(self):
        old = self.lock()
        calls = len(self.matcher.calls)
        for floor in (None, 'unknown', 'indoor', 2, True, ''):
            self.assertEqual(self.see(floor=floor).reason, 'floor')
        self.assertEqual(len(self.matcher.calls), calls)
        self.assertFalse(self.tracker.is_current(old, old.stamp))
        self.lock()

    def test_unknown_floor_also_restarts_recovery(self):
        self.see(hit(0)), self.see(hit(0)), self.see(floor=None)
        self.lock()

    def test_long_gap_restarts(self):
        self.lock()
        self.assertTrue(self.see(hit(0), dt=1.0).confirmed)
        fix = self.see(hit(0), dt=1.01)
        self.assertEqual((fix.confirmed, fix.reason), (False, 'gap'))
        self.assertEqual(self.matcher.calls[-1], (None, None))
        self.see(hit(0))
        self.assertTrue(self.see(hit(0)).confirmed)

    def test_position_expires_and_only_the_latest_is_current(self):
        first = self.lock()
        self.assertTrue(self.tracker.is_current(first, first.stamp + .5))
        self.assertFalse(self.tracker.is_current(first, first.stamp + .51))
        self.assertFalse(self.tracker.is_current(first, first.stamp - .01))
        second = self.see(hit(1))
        self.assertFalse(self.tracker.is_current(first, self.now))
        self.assertTrue(self.tracker.is_current(second, self.now))
        for fake in (None, self.see(MISS, MISS), Fix(True, 'ok', self.now, self.tracker.epoch, (1, 0))):
            self.assertFalse(self.tracker.is_current(fake, self.now))

    def test_caller_can_void_the_position(self):
        old = self.lock()
        self.assertEqual(self.tracker.lose().reason, 'external')
        self.assertFalse(self.tracker.is_current(old, old.stamp))
        self.lock()

    def test_headings_stay_unknown_unless_the_meaning_is_given(self):
        for means, camera, character in (('unknown', None, None), ('camera', 10.0, None), ('character', None, 10.0)):
            self.matcher = Scripted(MinimapSpec(1.5, 50, 6, True, means))
            self.tracker = Tracker(self.matcher)
            fix = self.lock()
            self.assertEqual((fix.map_rotation, fix.camera_heading, fix.character_heading), (10.0, camera, character))
            fix = self.see(hit(0, turn=None))
            self.assertTrue(fix.confirmed)
            self.assertEqual((fix.map_rotation, fix.camera_heading, fix.character_heading), (None,) * 3)


class ReplayTest(unittest.TestCase):
    def test_scenario_end_to_end(self):
        ground = synthetic_map(1)
        for spec in (FIXED, TURNING):
            with self.subTest(rotates=spec.rotates):
                result = evaluate(Tracker(Matcher(ground, spec)), scenario(ground, spec, (400, 300), (700, 500)))
                kinds = result['kinds']
                for kind in ('菜单', '遮挡', '黑屏', '楼层不明'):
                    self.assertEqual(kinds[kind]['confirmed'], 0, kind)
                self.assertEqual(result['wrong_fixes'], 0)
                self.assertEqual(kinds['突变后恢复']['reasons'], {'jump': 1, 'confirming': 1, 'ok': 8})
                # 首次定位和五次恢复各花 3 帧，其中 2 帧未确认。
                self.assertEqual((result['expected_frames'], result['valid_ratio']), (88, round(76 / 88, 4)))
                self.assertEqual(result['relock_seconds']['count'], 6)
                self.assertAlmostEqual(result['relock_seconds']['max'], .2)
                self.assertLess(result['position_error_px']['max'], 1.5)
                self.assertLess(result['rotation_error_deg']['max'], 1.5)

    def test_lookalike_sequence_never_confirms(self):
        ground = synthetic_map(1)
        ground[500:700, 700:900] = ground[200:400, 300:500]
        rng, tracker = np.random.default_rng(8), Tracker(Matcher(ground, FIXED))
        for i in range(8):
            fix = tracker.observe(render(ground, FIXED, (400, 300, 0), rng=rng), 1 + i / 10, GROUND)
            self.assertEqual((fix.confirmed, fix.reason), (False, 'ambiguous'))

    def test_metrics_count_wrong_and_unreferenced_fixes(self):
        fixes = [Fix(False, 'confirming', 1, 0), Fix(True, 'ok', 2, 0, (3.0, 4.0), 350.0),
                 Fix(True, 'ok', 3, 0, (9.0, 0.0), None), Fix(True, 'ok', 4, 0, (0.0, 0.0)),
                 Fix(True, 'ok', 5, 0, (0.0, 0.0)), Fix(False, 'no_match', 6, 0)]
        truths = [((0, 0, 10), True)] * 3 + [(None, True), (None, False), ((0, 0, None), True)]
        samples = [Sample(float(i + 1), None, 'x' if known else '无参考', truth, referenced=known)
                   for i, (truth, known) in enumerate(truths)]

        class Fake:
            def observe(self, crop, stamp, floor):
                return fixes[int(stamp) - 1]
        result = evaluate(Fake(), samples)
        self.assertEqual(result['wrong_fixes'], 2)  # 误差 9 超限，以及不应确认时确认
        self.assertEqual((result['expected_frames'], result['valid_ratio']), (4, .25))
        self.assertEqual(result['position_error_px'], {'count': 2, 'median': 7.0, 'p95': 8.8, 'max': 9.0})
        self.assertEqual(result['rotation_error_deg'], {'count': 1, 'median': 20.0, 'p95': 20.0, 'max': 20.0})
        self.assertEqual(result['relock_seconds'], {'count': 1, 'median': 1.0, 'p95': 1.0, 'max': 1.0})
        self.assertTrue(result['relock_pending'])


class ToolTest(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.tmp = Path(tmp.name).resolve()

    def call(self, *args):
        out, err = io.StringIO(), io.StringIO()
        with contextlib.redirect_stdout(out), contextlib.redirect_stderr(err):
            code = explore_replay.main([str(a) for a in args])
        return code, out.getvalue(), err.getvalue()

    def test_check_reports_pack_and_clear_errors(self):
        code, out, _ = self.call('check', write_pack(self.tmp))
        self.assertEqual((code, json.loads(out)['map_size_px']), (0, [192, 64]))
        code, out, err = self.call('check', self.tmp / '没有')
        self.assertEqual((code, out), (2, ''))
        self.assertIn('没有找到地图数据包', err)
        other = write_pack(self.tmp, '其他')
        self.assertEqual(self.call('check', other)[0], 2)
        self.assertEqual(self.call('check', other, '--any-version')[0], 0)

    def test_run_replays_frames_with_reference_points(self):
        ground = synthetic_map(7, 384, 256)
        root = write_pack(self.tmp, map_row={'TileSize': ['V', '128', '128']})
        folder = root.joinpath(*explore_replay.packs.IMAGES)
        for i, number in enumerate((11, 12, 13, 21, 22, 23)):
            y, x = i // 3 * 128, i % 3 * 128
            (folder / f'Part_{number}__0a1b_0.png').write_bytes(
                cv2.imencode('.png', ground[y:y + 128, x:x + 128])[1].tobytes())
        frames, rng = self.tmp / 'frames', np.random.default_rng(2)
        frames.mkdir()
        spec = MinimapSpec(1.0, 40, 5, False)
        for i in range(5):
            frame = np.zeros((1080, 1920, 3), np.uint8)
            if i < 4:
                crop = render(ground, spec, (200 + i, 128, 0), rng=rng)
                half = crop.shape[0] // 2
                frame[150 - half:151 + half, 160 - half:161 + half] = crop[..., None]
            (frames / f'{i}.png').write_bytes(cv2.imencode('.png', frame)[1].tobytes())
        truth = self.tmp / 'truth.csv'
        with truth.open('w', encoding='utf-8', newline='') as stream:
            csv.writer(stream).writerows([('t_s', 'u', 'v', 'rotation'), *((i / 10, 200 + i, 128, '') for i in range(4)),
                                          (.4, '', '', '')])
        args = ('run', frames, '--pack', root, '--fps', 10, '--center', 160, 150, '--scale', 1, '--outer', 40,
                '--inner', 5, '--truth', truth)
        code, out, err = self.call(*args, '--assume-ground')
        self.assertEqual((code, err), (0, ''))
        result = json.loads(out)
        self.assertEqual((result['frames'], result['valid_ratio'], result['wrong_fixes']), (5, .5, 0))
        self.assertLess(result['position_error_px']['max'], 1.5)
        self.assertNotIn(str(self.tmp), out)
        result = json.loads(self.call(*args)[1])  # 没有说明在地面时一律未确认
        self.assertEqual((result['valid_ratio'], result['kinds']['有参考']['reasons']), (0, {'floor': 5}))
        truth.write_text('t_s,u,v\n0,1,\n', encoding='utf-8')
        code, _, err = self.call(*args)
        self.assertEqual(code, 2)
        self.assertIn('参考点', err)
        self.assertNotIn(str(self.tmp), err)

    def test_synth_states_what_the_numbers_mean(self):
        code, out, _ = self.call('synth', '--scale', 1.5, '--outer', 50, '--inner', 6)
        result = json.loads(out)
        self.assertEqual((code, result['wrong_fixes']), (0, 0))
        self.assertIn('不代表游戏内', result['note'])
        self.assertEqual(self.call('synth', '--scale', 0, '--outer', 50, '--inner', 6)[0], 2)


if __name__ == '__main__':
    unittest.main()
