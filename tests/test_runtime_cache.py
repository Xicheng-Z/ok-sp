"""运行时缓存的回归检查。"""
import gc
import weakref
from unittest import TestCase
from unittest.mock import patch

import numpy as np

from src.daily_flow import failure, ocr
from src.daily_flow.modules import weekly_review_vision as vision


class LocalRuntimeTests(TestCase):
    def test_ocr_does_not_hold_full_frame_and_detects_single_pixel(self):
        self.addCleanup(ocr.keep, None)
        with patch.object(ocr, '_words', side_effect=[('一',), ('二',)]) as read:
            def sample(frame):
                return ocr.read_region_words(ocr.keep(frame), None, 5, 10, 110, 90)

            frame = np.zeros((120, 160, 3), np.uint8)
            ref = weakref.ref(frame)
            self.assertEqual(sample(frame), ('一',))
            read.reset_mock()  # 释放 mock 保存的裁图视图。
            del frame
            gc.collect()
            self.assertIsNone(ref())
            new = np.zeros((120, 160, 3), np.uint8)
            self.assertEqual(sample(new), ('一',))
            new[89, 109, 2] = 1
            self.assertEqual(sample(new), ('二',))
            self.assertEqual(read.call_count, 1)

    def test_redaction_and_classification_can_alternate(self):
        for _ in range(2):
            self.assertNotIn('someone', failure.redact('待核文件=/home/someone/configs/daily-pending.json'))
            self.assertEqual(failure.known_cause('所选窗口不在前台，已停止输入').kind, failure.Kind.FOCUS)
            self.assertIs(failure.KNOWN, failure.KNOWN)

    def test_glow_line_keeps_exact_twelve_pixel_neighbor_at_boundary(self):
        frame = np.zeros((1080, 1920, 3), np.uint8)
        frame[120:138, 960] = (255, 205, 210)
        frame[120:132, 970] = (255, 205, 210)
        self.assertEqual(vision.glow_line(frame), (964, 128))
        frame[131, 970] = 0
        self.assertEqual(vision.glow_line(frame), (960, 129))
