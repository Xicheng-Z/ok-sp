"""只用合成图核对 #871 的高亮标记处理、同帧搜索与过期保护。"""
from dataclasses import replace
from unittest import TestCase
from unittest.mock import patch

import numpy as np

from src.daily_flow.modules.exploration.explore_minimap import PatrolMatcher, patrol_crop
from src.daily_flow.modules.exploration.locate import Match, Matcher, Tracker
from src.daily_flow.modules.exploration.replay import Look, render, synthetic_map
from src.daily_flow.modules.exploration.step_scene import SPEC, minimap


class PatrolMapTests(TestCase):
    def setUp(self):
        ground = synthetic_map(seed=871, width=768, height=512).clip(0, 160)
        self.matcher = PatrolMatcher(ground, SPEC)
        self.crop = render(ground, SPEC, (350, 250, 90), Look(noise=0, gain=1, bias=0, icons=0), size=149)
        self.crop[35:43, 80:90] = 250
        self.frame = np.zeros((1080, 1920, 3), np.uint8)
        self.frame[69:218, 116:265] = self.crop[:, :, None]

    def test_changes_only_small_markers_inside_ring(self):
        raw = self.crop.clip(0, 160)
        raw[35:43, 80:90] = 250
        raw[72:76, 72:76] = 250
        raw[50:53, 100:103] = 180
        before = raw.copy()
        clean = patrol_crop(raw)
        np.testing.assert_array_equal(before, raw)
        expected = np.zeros_like(raw, bool)
        expected[35:43, 80:90] = True
        np.testing.assert_array_equal(clean != raw, expected)
        self.assertLess(int(clean[36, 82]), 170)

    def test_coverage_and_format_stop(self):
        for crop in (None, self.crop[:-1], self.crop.astype(float), np.full_like(self.crop, 250)):
            self.assertIsNone(patrol_crop(crop))
        self.crop[30:50, 30:50] = 230
        self.assertEqual(self.matcher.locate(self.crop).reason, 'covered')
        self.assertEqual(PatrolMatcher(self.matcher.levels[1], replace(SPEC, scale=1.2)).locate(self.crop).reason,
                         'invalid')

    def test_worker_does_not_replace_tracker_or_extend_age(self):
        tracker = Tracker(self.matcher)
        for i in range(3):
            with self.matcher.prepare(self.frame):
                raw = minimap(self.frame)
            fix = tracker.observe(raw, 1. + i * .3, floor='ground')
            self.assertEqual(fix.confirmed, i == 2)
        self.assertLess(np.linalg.norm(np.subtract(fix.position, (350, 250))), 1.)
        self.assertAlmostEqual(fix.camera_heading, 90, delta=2.)
        self.assertFalse(tracker.is_current(fix, fix.stamp + .51))
        self.assertEqual(tracker.observe(raw, 1.8, floor='ground').reason, 'stale')

    def test_discard_on_error_difference_and_second_read(self):
        hit = Match('ok', (350, 250), 90.)
        with patch.object(self.matcher, '_match', side_effect=[hit, hit, Match('flat')]) as run:
            with self.assertRaisesRegex(ValueError, '遮挡'), self.matcher.prepare(self.frame):
                raise ValueError('遮挡')
            with self.matcher.prepare(self.frame):
                other = self.crop.copy()
                other[0, 0] ^= 1
            self.assertEqual(self.matcher.locate(other).reason, 'invalid')
            self.assertEqual(self.matcher.locate(self.crop).reason, 'flat')
            self.assertEqual(run.call_count, 3)

    def test_local_result_cannot_overrule_conflicting_full_map(self):
        for result in (Match('ok', (320, 250), 90.), Match('ok', (350, 250), 120.)):
            with patch.object(self.matcher, '_match', side_effect=[result, Match('ok', (350, 250), 90.)]):
                with self.matcher.prepare(self.frame):
                    crop = minimap(self.frame)
                self.assertEqual(self.matcher.locate(crop, (350, 250), 5.).reason, 'ambiguous')

    def test_parallel_scout_matches_serial_including_ties(self):
        ground = np.random.default_rng(871).integers(10, 160, (3648, 3648), np.uint8)
        m = PatrolMatcher(ground, SPEC)
        angles = np.array([90., 10., 270., 30., 90., 30., 40.])
        args = self.crop.astype(np.float32), m.scout, angles, None, None
        reference = Matcher._sweep(m, *args, {})
        result = m._sweep(*args, {})
        np.testing.assert_allclose(result[0], reference[0], rtol=0, atol=1e-6)
        np.testing.assert_array_equal(result[1], reference[1])
        self.assertEqual(result[2:], reference[2:])
