"""诊断截图不依赖页面模板，所有画面只遮 UID。"""
import unittest
from pathlib import Path
from unittest.mock import patch

try:
    import cv2
    import numpy as np
except ModuleNotFoundError:
    np = None

from src.vision import IDENTITY_BOXES, _place, private_screenshot


def panel(*keys):
    frame = np.full((1080, 1920, 3), 55, np.uint8)
    frame[-9:, :-2] = 10
    for key in keys:
        folder = Path(__file__).resolve().parents[1] / 'assets' / 'templates'
        path, = folder.glob(f'sp_auto_coffee_{key}_1920x1080_*.png')
        x, y = map(int, path.stem.split('_')[-2:])
        image = cv2.imdecode(np.frombuffer(path.read_bytes(), np.uint8), cv2.IMREAD_COLOR)
        h, w = image.shape[:2]
        frame[y:y+h, x:x+w] = image
    return frame


@unittest.skipIf(np is None, '需要 numpy 和 OpenCV')
class CoffeePrivacyTest(unittest.TestCase):
    def test_dark_panel_and_identity(self):
        for keys in [('beans', 'cups'), ('extras', 'syrup')]:
            frame = panel(*keys, 'next')
            raw = frame.copy()
            out = private_screenshot(frame)
            self.assertTrue(np.array_equal(raw, frame))
            self.assertTrue(np.array_equal(out[:336], raw[:336]))
            self.assertTrue(np.array_equal(out[400:1050, 900:], frame[400:1050, 900:]))
            for l, t, r, b in IDENTITY_BOXES:
                self.assertFalse(out[t:b, l:r].any())

    def test_viewport_and_alpha(self):
        frame = np.zeros((1080, 2560, 4), np.uint8)
        frame[:, 320:2240, :3] = panel('beans', 'cups', 'next')
        frame[..., 3] = 120
        out = private_screenshot(frame)
        expected_alpha = frame[..., 3].copy()
        l, t, r, b = _place(IDENTITY_BOXES[0], 320, 0, 1920, 1080)
        expected_alpha[t:b, l:r] = 255
        self.assertTrue(np.array_equal(out[..., 3], expected_alpha))
        self.assertFalse(out[:, :320, :3].any())
        self.assertFalse(out[:, 2240:, :3].any())
        self.assertTrue((out[440, 1400, :3] == 55).all())
        self.assertTrue(np.array_equal(out[:336, 320:2240, :3], frame[:336, 320:2240, :3]))
        for box in IDENTITY_BOXES:
            l, t, r, b = _place(box, 320, 0, 1920, 1080)
            self.assertFalse(out[t:b, l:r, :3].any())

    def assert_uid_only(self, frame, area):
        expected = frame.copy()
        l, t, r, b = _place(IDENTITY_BOXES[0], *area)
        expected[t:b, l:r] = 0
        original = frame.copy()
        self.assertTrue(np.array_equal(private_screenshot(frame), expected))
        self.assertTrue(np.array_equal(frame, original))

    def test_no_page_or_control_requirement(self):
        for keys in [(), ('next',), ('beans', 'cups'), ('beans', 'syrup', 'next'),
                     ('heat', 'powder'), ('extras', 'syrup', 'next')]:
            with self.subTest(keys=keys):
                self.assert_uid_only(panel(*keys), (0, 0, 1920, 1080))

    def test_dark_inner_edges_preserve_order_and_scene(self):
        frame = np.zeros((1200, 1920, 3), np.uint8)
        frame[60:1140] = panel('beans', 'cups', 'next')
        self.assert_uid_only(frame, (0, 60, 1920, 1080))

    def test_asymmetric_dark_edge_keeps_entire_page(self):
        frame = panel('beans', 'cups', 'next', 'wine')
        frame[-5:] = 0
        frame[995:1075, :530] = 255
        self.assert_uid_only(frame, (0, 0, 1920, 1080))

    def test_unknown_hotel_page_and_failed_layout_detection(self):
        frame = panel()
        frame[120:600, 300:1600] = 90
        frame[220:650, 1250:1530] = 170
        frame[995:, :530] = 225
        self.assert_uid_only(frame, (0, 0, 1920, 1080))
        with patch('src.vision._uid_viewport', side_effect=RuntimeError):
            self.assert_uid_only(frame, (0, 0, 1920, 1080))

    def test_source_black_is_never_replaced_by_text(self):
        frame = np.zeros((720, 1280, 3), np.uint8)
        self.assertTrue(np.array_equal(private_screenshot(frame), frame))
