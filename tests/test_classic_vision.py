"""告别与焚毁实录里的预警区，缩小过，只截了战斗区这一条。"""
from pathlib import Path
import unittest

import cv2
import numpy as np

from src.daily_flow.classic_alert import VisualFlashDetector


def crop(name):
    return cv2.imdecode(np.frombuffer((Path(__file__).parent / 'classic' / name).read_bytes(), np.uint8), 1)


class ClassicVisionTests(unittest.TestCase):
    def test_short_crosses(self):
        # 技能演出的横光扫过提示栏，只有上半截像竖臂。
        self.assertFalse(VisualFlashDetector().observe_region(crop('skill_ribbon.jpg'), 0).source)
        # 远处马车的双星、熔金边上的金星和短红星都可能比血条暗。
        for name, parry in [('carriage_pair', True), ('rim_gold', True), ('short_red', False)]:
            with self.subTest(name=name):
                detector = VisualFlashDetector()
                sample = crop(name+'.jpg')
                reading = detector.observe_region(sample, 0)
                self.assertEqual((reading.parry, reading.dodge), (parry, not parry))
                self.assertFalse(detector.observe_region(sample, .08).source)

    def test_molten_rim_and_red_star(self):
        # 只有熔金边缘时不闪避，红星横臂与熔金重叠时仍要闪避。
        self.assertFalse(VisualFlashDetector().observe_region(crop('molten_rim.jpg'), 0).dodge)
        self.assertTrue(VisualFlashDetector().observe_region(crop('molten_star.jpg'), 0).dodge)

    def test_reduced_region_matches_full_frame_and_shares_cooldown(self):
        frame = np.zeros((1080, 1920, 3), np.uint8)
        for name in ('gold_fire.jpg', 'red_star.jpg', 'red_pair.jpg', 'red_fire.png',
                     'fire_ring.jpg', 'counter.jpg'):
            with self.subTest(name=name):
                sample = crop(name)
                frame[80:760] = cv2.resize(sample, (1920, 680), interpolation=cv2.INTER_NEAREST)
                expected = VisualFlashDetector().observe(frame, 0)
                for region_first in (True, False):
                    detector = VisualFlashDetector()
                    full = lambda t: detector.observe(frame, t)
                    region = lambda t: detector.observe_region(sample, t)
                    first, second = (region, full) if region_first else (full, region)
                    self.assertEqual(first(0), expected)
                    self.assertFalse(second(.01).source)
                    self.assertEqual(second(.6), expected)

    def test_wrong_region_does_not_consume_warning(self):
        detector = VisualFlashDetector()
        sample = crop('gold_fire.jpg')
        for invalid in (None, sample[:-1], sample[:, :-1], sample[:, :, 0], sample.astype(np.float32)):
            self.assertFalse(detector.observe_region(invalid, 0).source)
        self.assertTrue(detector.observe_region(sample, .01).parry)

    def test_floor_crosses(self):
        for name, kind in [('floor_gold', 'parry'), ('floor_hit', 'parry'), ('floor_red', 'dodge')]:
            with self.subTest(name=name):
                sample = crop(name+'.jpg')
                detector = VisualFlashDetector()
                self.assertTrue(getattr(detector.observe_region(sample, 0), kind))
                frame = np.zeros((1080, 1920, 3), np.uint8)
                frame[80:760] = cv2.resize(sample, (1920, 680), interpolation=cv2.INTER_NEAREST)
                self.assertTrue(getattr(VisualFlashDetector().observe(frame, 0), kind))

    def test_fire_and_distant_crosses(self):
        frame = np.zeros((1080, 1920, 3), np.uint8)
        for name, expected in [('gold_fire', 'parry'), ('red_star', 'dodge'), ('red_pair', 'dodge'),
                               ('red_fire', 'dodge'), ('fire_ring', ''), ('counter', '')]:
            with self.subTest(name=name):
                frame[80:760] = cv2.resize(crop(name+('.png' if name == 'red_fire' else '.jpg')), (1920, 680), interpolation=cv2.INTER_NEAREST)
                detector = VisualFlashDetector()
                seen = detector.observe(frame, 0)
                self.assertEqual((seen.parry, seen.dodge), (expected == 'parry', expected == 'dodge'))
                self.assertFalse(detector.observe(frame, .1).source)
