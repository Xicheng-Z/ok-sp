"""非 1920×1080 客户区缩回模板尺寸后，控件与模板有 ±1–3% 的尺寸差，FeatureSet 应补试附近比例。

合成帧把真实模板放大 3% 贴入噪声背景，原尺寸分数低于 0.92。
"""
import re
from pathlib import Path
from unittest import TestCase, skipIf

import numpy as np

try:
    from ok.feature.FeatureSet import FeatureSet
except Exception:  # Linux/WSL 无 OK 运行库
    FeatureSet = None

import src.resolution as res
from src.daily_flow.template_match import Feature, unique_hit

ASSETS = Path(__file__).resolve().parents[1] / 'assets'
NAME = 'sp_auto_coffee_start'


def planted(scale):
    import cv2
    path = next((ASSETS/'templates').glob(NAME + '_1920x1080_*.png'))
    x, y = map(int, re.search(r'_(\d+)_(\d+)\.png$', path.name).groups())
    t = cv2.imread(str(path))
    big = cv2.resize(t, (round(t.shape[1]*scale), round(t.shape[0]*scale)), interpolation=cv2.INTER_LINEAR)
    frame = np.random.default_rng(3).integers(0, 255, (1080, 1920, 3), dtype=np.uint8)
    frame[y:y+big.shape[0], x:x+big.shape[1]] = big
    return frame, t, (x, y, big.shape[1], big.shape[0])


def as_source(size):
    res.normalize_frame(np.zeros((size[1], size[0], 3), np.uint8))


@skipIf(FeatureSet is None, '需要 OK 运行库')
class FeatureSetScaleTests(TestCase):
    @classmethod
    def setUpClass(cls):
        from src.template_scale import install
        install()
        cls.fs = FeatureSet(False, str(ASSETS/'features.json'), 0, 0, template_folder=str(ASSETS/'templates'))
        cls.frame, _, (x, y, w, h) = planted(1.03)
        cls.spec = Feature(NAME, ((x-60)/1920, (y-60)/1080, (x+w+60)/1920, (y+h+60)/1080))
        cls.center = (x + w/2, y + h/2)
        cls.fs.check_size(cls.frame)

    @classmethod
    def tearDownClass(cls):
        from src.template_scale import uninstall
        uninstall()
        res._LAST_SOURCE[0] = res.BASE

    def tearDown(self):
        res._LAST_SOURCE[0] = res.BASE

    def test_native_size_keeps_exact_match_only(self):
        as_source((1920, 1080))
        self.assertIsNone(unique_hit(self.frame, self.fs, self.spec))

    def test_downscaled_4k_tries_nearby_scales(self):
        as_source((3840, 2160))
        p = unique_hit(self.frame, self.fs, self.spec)
        self.assertIsNotNone(p)
        self.assertLessEqual(abs(p[0]-self.center[0]), 2)
        self.assertLessEqual(abs(p[1]-self.center[1]), 2)

    def test_default_region_search_also_compensates(self):
        as_source((3840, 2160))
        hits = self.fs.find_feature(self.frame, NAME, threshold=.92)
        self.assertEqual(len(hits), 1)
        self.assertEqual(hits[0].name, NAME)
