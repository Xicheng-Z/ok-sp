"""Offline parity and invalidation checks."""
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import Mock, patch

import cv2
import numpy as np


class PerformanceParityTests(unittest.TestCase):
    def test_blocker_changes_visible_across_scopes(self):
        from src.daily_flow.journal import ActionJournal, BLOCKER_INFIX
        with TemporaryDirectory() as folder:
            root = Path(folder) / 'pending.json'
            scope = ActionJournal(root).vine_shop()
            blocker = root.with_name(root.stem + BLOCKER_INFIX + 'new.json')
            self.assertEqual(scope.blocker_paths(), [])
            blocker.write_bytes(b'{}')
            self.assertEqual(scope.blocker_paths(), [blocker])
            blocker.unlink()
            self.assertEqual(scope.blocker_paths(), [])

    def test_reload_discards_all_template_sizes(self):
        from src.daily_flow.char_recog import CharacterRecognizer
        with TemporaryDirectory() as folder:
            rec = CharacterRecognizer(folder, folder)
            keys = ('_roster_bank', '_circle_bank', '_wheel_bank')
            for key in keys:
                self.assertNotIn(key, vars(rec))
                self.assertIs(getattr(rec, key), getattr(rec, key))
            rec.reload()
            for key in keys:
                self.assertNotIn(key, vars(rec))

    def test_ink_matches_original_on_strided_input(self):
        from src.daily_flow.modules.hotel_sight import _ink, _ink_table
        white = np.arange(256, dtype=np.uint8)[:, None]
        background = white.T
        def original(image, ground):
            return ((image.astype(np.float32)-ground)*255/np.maximum(255.-ground, 48)).astype(np.uint8)
        np.testing.assert_array_equal(_ink_table(), original(white, background).ravel())
        image = np.random.default_rng(8).integers(0, 256, (90, 212), dtype=np.uint8)[:, ::2]
        ground = cv2.morphologyEx(image, cv2.MORPH_OPEN, np.ones((7, 7), np.uint8))
        np.testing.assert_array_equal(_ink(image), original(image, ground))

    def test_noise_wraps_both_axes(self):
        from src.look.glass import _grain, _noise
        tile = _noise()
        for h, w in ((9, 1025), (2049, 7), (1026, 1025)):
            expected = tile[np.arange(h)[:, None] % 1024, np.arange(w) % 1024]
            np.testing.assert_array_equal(_grain(h, w), expected)

    def test_double_badge_ocr_boundary(self):
        from src.daily_flow.modules import training_run as tr
        frame = np.zeros((1080, 1920, 3), dtype=np.uint8)
        task = Mock(executor=None)
        color = (84, 56, 166)
        frame[410:417, 450:470] = color
        frame[417:420, 450:453] = color
        with patch.object(tr, 'read_region_words', return_value=['双倍']) as read:
            self.assertFalse(tr._double_badge_visible(frame, task))
            read.assert_not_called()
            frame[417, 453] = color
            self.assertTrue(tr._double_badge_visible(frame, task))
            read.assert_called_once()

    def test_vine_low_ace_jump_and_alliance(self):
        from src.daily_flow.vine_engine.advise import evaluate
        jump = dict(id='jump', name='跳跃')
        alliance = dict(id='alliance', name='同盟')
        for hand, effects, expected in (
            ('AM 2R 3M 4R 5M', [], '连环'),
            ('AM 3R 5M 7R 9M', [jump], '连环'),
            ('AM 3R 5M 7R 9M', [alliance], '同族'),
            ('AM 3R 5M 7R 9M', [alliance, jump], '族中秘闻'),
            ('KM AM 2R 3R 4M', [jump], '散证'),
            ('AM 3R 5M 5R 7M', [jump], '成对'),
        ):
            with self.subTest(hand=hand, effects=effects):
                result = evaluate(hand.split(), dict(knowers=effects, levels={}, enhanced=True))
                self.assertEqual(result['牌型'], expected)
