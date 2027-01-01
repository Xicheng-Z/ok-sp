"""合成小地图和金属箱，文字由测试提供。没有游戏截图或真实输入。"""
from dataclasses import replace
from types import SimpleNamespace
from unittest import TestCase
from unittest.mock import patch

import cv2
import numpy as np

from src.daily_flow.modules.exploration import chest_site as site
from src.daily_flow.modules.exploration.chest_match import ChestMatcher
from src.daily_flow.modules.exploration.chest_silver import silver_candidate
from src.daily_flow.modules.exploration.geo import MapGrid
from tests.test_chest_shape import draw
from tests.test_nearby import CHEST, KEY, Task, scene


def silver(seam=True):
    frame = scene()
    frame[610:, 340:1625] = (35, 92, 60)
    draw(frame, 575)
    frame[690:, 340:850] = (35, 92, 60)
    # 背景、上盖、两道斜缝和向内收的底边。
    points = [(375, 823), (415, 767), (575, 699), (735, 767), (775, 823),
              (640, 1010), (510, 1010)]
    cv2.fillConvexPoly(frame, np.int32(points), (50,)*3)
    cv2.fillConvexPoly(frame, np.int32([*points[:5], (575, 900)]), (148,)*3)
    if seam:
        for x in (405, 745):
            cv2.line(frame, (x, 790), (575, 851), (60,)*3, 9)
    return frame


def street():
    rng = np.random.default_rng(18)
    ground = cv2.resize(rng.integers(0, 255, (160, 160), dtype=np.uint8), (640, 640), interpolation=cv2.INTER_CUBIC)
    matrix = cv2.getRotationMatrix2D((320, 320), 39, 1/1.368)
    matrix[:, 2] += (92-320, 92.5-320)
    crop = cv2.warpAffine(ground, matrix, (185, 185))
    return ground, crop


class SilverTests(TestCase):
    def test_must_have_light_both_seams_and_bottom(self):
        frame = silver()
        box = silver_candidate(frame)
        self.assertIsNotNone(box)
        self.assertEqual(silver_candidate(cv2.cvtColor(frame, cv2.COLOR_BGR2BGRA)), box)
        cut = frame.copy()
        cut[900:, 375:776] = 50
        other = draw(frame.copy(), 1500)
        obscured = frame.copy()
        obscured[780:850, 450:715] = (0, 180, 90)
        for image in (None, frame[:960], cut, other, obscured, silver(False), scene()):
            self.assertIsNone(silver_candidate(image))
        frame[:690] = 70
        self.assertIsNone(silver_candidate(frame))

    def test_competing_particles(self):
        frame = silver()
        for n in range(8):
            cv2.circle(frame, (1500, 450+n*20), 2, (255,)*3, -1)
        self.assertIsNone(silver_candidate(frame))


class FinderTests(TestCase):
    def setUp(self):
        ground, crop = street()
        self.frame = silver()
        disc = np.hypot(*np.mgrid[-92:93, -92:93]) <= 78
        self.frame[50:235, 98:283][disc] = crop[disc, None]
        self.task = Task()
        self.task.words = KEY, CHEST
        self.point = site.ChestPoint(1, (0, 0, 20), 0, '1', '1', (100, 1), False, 0, 700, True)
        self.grid = MapGrid((640, 640), 1, 1, (0, 0), 40, {(0, 0): 1})
        self.manifest = SimpleNamespace(map_id='main', floor='ground', coord_version=site.DEFAULT_COORD_VERSION)
        resource = SimpleNamespace(grid=self.grid, manifest=self.manifest)
        self.enterContext(patch.object(site.MapResourceManager, 'load_active', return_value=resource))
        self.enterContext(patch.object(site, 'load_resource_ground', return_value=ground))
        data = site.ChestData(site.DATA_VERSION, (self.point,))
        self.enterContext(patch.object(site, 'load_chests', return_value=data))
        self.stamp, self.delay = 10., .1
        self.finder = site.ChestFinder(site.Nearby(self.task), clock=lambda: self.stamp + self.delay)

    def look(self, floor='ground'):
        self.stamp += .3
        self.frame[0, 0] ^= 1
        return self.finder.look(self.frame, self.stamp, floor=floor)

    def test_same_site_once(self):
        self.assertIsNone(self.look())
        self.assertIsNone(self.look())
        hits = [hit for _ in range(6) if (hit := self.look())]
        self.assertEqual([hit.point for hit in hits], [self.point])
        self.assertEqual(hits[0].box, silver_candidate(self.frame))
        self.assertIsNone(self.finder.look(self.frame, self.stamp, floor='ground'))

    def test_unknown_floor_wrong_map_expired_and_unreadable(self):
        for _ in range(5):
            self.assertIsNone(self.look(None))
        self.manifest.map_id = 'room'
        for _ in range(5):
            self.assertIsNone(self.look())
        self.manifest.map_id = 'main'
        self.delay = .6
        self.assertIsNone(self.look())
        self.delay = .1
        self.assertIsNone(self.finder.look(self.frame, None, floor='ground'))
        self.assertIsNone(self.finder.look(None, self.stamp, floor='ground'))
        self.assertFalse(self.finder.tracker.locked)

    def test_other_chest_even_when_locked(self):
        locked = replace(self.point, id=2, xyz=(300, 0, 900), locked=True, candidate=False)
        self.finder.data = replace(self.finder.data, points=(self.point, locked))
        for _ in range(6):
            self.assertIsNone(self.look())
        self.finder.data = replace(self.finder.data, points=(replace(self.point, near=site.EXCLUSION),))
        self.assertIsNone(self.look())
        self.finder.data = replace(self.finder.data, points=(self.point,))
        self.assertIsNone(self.look())  # 第一帧还不能报告
        self.assertIsNotNone(self.look())

    def test_slow_ocr_does_not_spend_the_only_answer(self):
        # 先让小地图和画面稳定。第 4 帧取图时有效，读提示期间超过时限。
        for _ in range(3):
            self.assertIsNone(self.look())
        reads = iter((.05, .6))
        self.finder.clock = lambda: self.stamp + next(reads)
        self.assertIsNone(self.look())
        self.finder.clock = lambda: self.stamp + .05
        self.stamp += .35  # 超时帧之后的真实新帧，仍在原处
        hit = self.look()
        self.assertIsNotNone(hit)
        self.assertEqual(hit.point, self.point)
        self.assertEqual(hit.stamp, self.stamp)
        for _ in range(3):
            self.assertIsNone(self.look())

    def test_ambiguous_repeated_map_and_residual_beam(self):
        ground, crop = street()
        twin = np.hstack((ground, ground))
        # 只核对完全相同的两份纹理，不能推广到全图所有近似地点。
        self.assertFalse(ChestMatcher(twin).locate(crop).ok)
        self.frame[690:, 340:850] = (35, 92, 60)
        for _ in range(6):
            self.assertIsNone(self.look())

    def test_changing_box_does_not_get_a_sighting(self):
        boxes = [(375, 690, 400, 320), (425, 690, 402, 322)] * 4
        with patch.object(site, 'silver_candidate', side_effect=boxes):
            for _ in range(8):
                self.assertIsNone(self.look())

    def test_wrong_scale_low_texture_and_jump(self):
        ground, crop = street()
        matcher = self.finder.tracker.matcher
        self.assertIsInstance(matcher, ChestMatcher)
        self.assertTrue(matcher.locate(crop).ok)
        self.assertFalse(matcher.locate(crop, (10, 10), 30).ok)
        self.assertFalse(matcher.locate(np.zeros_like(crop)).ok)
        self.assertFalse(matcher.locate(ground[:185, :185].copy()).ok)
        self.assertIsNone(matcher.crop(self.frame[:900]))
