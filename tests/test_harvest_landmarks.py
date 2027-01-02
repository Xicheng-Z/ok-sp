"""特征定位必须与全图、局部、原图复核一致，且不能改变第一帧不移动的约束。"""
from types import SimpleNamespace
from unittest import TestCase
from unittest.mock import Mock, patch

import numpy as np

from src.daily_flow.modules import harvest_locate as hl
from src.daily_flow.modules.exploration.locate import Match


class LandmarksTests(TestCase):
    def test_local_scores_match_original_with_partial_and_empty_masks(self):
        rng = np.random.default_rng(372)
        picture = rng.integers(0, 256, hl._DISC.shape).astype(np.float32)
        for pad in (4, 15):
            shape = tuple(n+2*pad for n in picture.shape)
            known = np.ones(shape, np.float32)
            for mask in (hl._DISC, hl._DISC & (rng.random(picture.shape) > .4), np.zeros_like(hl._DISC)):
                correlate = hl._correlator(shape, picture, mask)
                for view in (rng.integers(0, 256, shape).astype(np.float32), known*128):
                    expected = hl.street._alike(view, known, picture, mask.astype(np.float32))
                    np.testing.assert_array_equal(correlate(view), expected)

    def test_distinct_well_spread_and_scaled(self):
        pts = np.float32([(x, y) for x in (16, 50, 95) for y in (20, 60, 90)])
        pairs = [(SimpleNamespace(queryIdx=i, trainIdx=i, distance=1), SimpleNamespace(distance=2))
                 for i in range(len(pts))]
        atlas = Mock()
        atlas.index.knnMatch.return_value = pairs
        for scale, width, allowed in ((hl.SCALE, 1, True), (1., 1, False), (hl.SCALE, .02, False)):
            with self.subTest(scale=scale, width=width):
                points = pts * np.float32([1., width])
                atlas.sift.detectAndCompute.return_value = [SimpleNamespace(pt=p) for p in points], object()
                atlas.points = points*scale + np.float32([100, 200])
                hit = hl._landmarks(atlas, None, np.ones((1, 1)))
                self.assertEqual(hit is not None, allowed)
        for m, _ in pairs:
            m.trainIdx = 0
        self.assertIsNone(hl._landmarks(atlas, None, np.ones((1, 1))))

    def test_direction_position_and_score_must_agree(self):
        rng = np.random.default_rng(5)
        gray = rng.integers(0, 255, hl._DISC.shape, dtype=np.uint8)
        frame = np.zeros((1080, 1920, 3), np.uint8)
        self.enterContext(patch.object(hl.street, '_read', return_value=(gray, hl.street.INSIDE)))
        self.enterContext(patch.object(hl.locate, 'Matcher'))
        fit = self.enterContext(patch.object(hl, '_fit', return_value=((500., 500., 0.), .9)))
        global_hit = Match('ambiguous', (500., 500.), None, .82, .55, 1.)
        for hint, rotation, permitted in (((500, 500), 1, True), ((600, 500), 1, False),
                                          ((500, 500), 60, False)):
            with self.subTest(hint=hint, rotation=rotation):
                fit.reset_mock()
                locator = hl.Locator(None, atlas=Mock())
                local = Match('ok', (500., 500.), rotation, .9, .5, 1.)
                locator.matcher.locate.side_effect = [global_hit, local]
                with patch.object(hl, '_landmarks', return_value=(hint, -1)):
                    self.assertIsNone(locator.sample(frame))
                    self.assertEqual(fit.called, permitted)
                    if permitted:
                        self.assertIsNotNone(locator.sample(frame.copy()))
        for hit in (Match('ambiguous', (500., 500.), None, .82, .81, 1.), Match('edge'), Match('covered')):
            atlas = Mock()
            locator = hl.Locator(None, atlas=atlas)
            locator.matcher.locate.side_effect = [hit]
            self.assertIsNone(locator.sample(frame))
            atlas.assert_not_called()

    def test_blacked_out_minimap_boundary_is_not_a_landmark(self):
        gray = np.full(hl._DISC.shape, 112, np.uint8)
        gray[:100] = 0
        self.enterContext(patch.object(hl.street, '_read', return_value=(gray, hl.street.INSIDE)))
        self.enterContext(patch.object(hl.locate, 'Matcher'))
        locator = hl.Locator(None, atlas=Mock())
        self.assertIsNone(locator.sample(np.zeros((1080, 1920, 3), np.uint8)))
        self.assertIn('遮挡', locator.reason)
        locator.matcher.locate.assert_not_called()
        locator.atlas.assert_not_called()
