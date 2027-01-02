"""Offline parity and invalidation checks."""
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import Mock, patch

import cv2
import numpy as np


class PerformanceParityTests(unittest.TestCase):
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

    def test_combat_optional_pages_filtered_once_per_feature_set(self):
        from types import SimpleNamespace
        from src.daily_flow.modules import combat

        frame = np.zeros((1080, 1920, 3), dtype=np.uint8)
        task = SimpleNamespace(config={})
        exists_calls = []
        lookup_calls = []

        class FakeFeatures:
            def __init__(self, present=()):
                self.present = set(present)

            def check_size(self, mat):
                return True

            def feature_exists(self, name):
                exists_calls.append(name)
                return name in self.present

            def get_feature_by_name(self, mat, name):
                lookup_calls.append(name)
                if name in self.present:
                    tpl = np.zeros((20, 20, 3), dtype=np.uint8)
                    tpl[:10] = 255
                    return SimpleNamespace(mat=tpl)
                return None

            def find_feature(self, mat, name, **kwargs):
                if name in self.present:
                    box = SimpleNamespace(x=900, y=300, width=20, height=20, center=lambda: (910, 310))
                    return [box]
                return []

        features = FakeFeatures()
        player = combat.Player()
        for _ in range(3):
            state = player.step(frame, task, combat.frame_hit(frame, features))
            self.assertEqual(state['page'], 'unknown')
        optional_names = [f'sp_auto_combat_{k}' for k, _ in combat.OPTIONAL_PAGES]
        self.assertEqual(exists_calls, optional_names)
        self.assertFalse(any(name in optional_names for name in lookup_calls))

        # reset_recognition clears the cached filter so updated feature sets are re-checked once.
        exists_calls.clear()
        lookup_calls.clear()
        features.present.add('sp_auto_combat_cinematic')
        player.reset_recognition()
        state = player.step(frame, task, combat.frame_hit(frame, features))
        self.assertEqual((state['page'], state['label']), ('cinematic', '已识别技能演出'))
        self.assertEqual(exists_calls, optional_names)
        self.assertEqual([n for n in lookup_calls if n in optional_names], ['sp_auto_combat_cinematic'])

    def test_unique_hit_caches_resized_templates_with_pixel_parity(self):
        from types import SimpleNamespace
        from src.daily_flow import template_match as tm
        from src.daily_flow.modules import combat

        rng = np.random.default_rng(42)
        mat1 = rng.integers(0, 256, (26, 20, 3), dtype=np.uint8)
        mat2 = rng.integers(0, 256, (28, 22, 3), dtype=np.uint8)
        frame = np.zeros((1080, 1920, 3), dtype=np.uint8)
        received = []
        current_mat = [mat1]

        class FakeFeatures:
            def check_size(self, mat):
                return True

            def get_feature_by_name(self, mat, name):
                return SimpleNamespace(mat=current_mat[0])

            def find_feature(self, mat, name, **kwargs):
                received.append((kwargs.get('template'), name))
                return []

        spec = tm.Feature.auto('combat_parry_icon', 947, 689, 973, 721)
        scales = tuple(s for s in combat.PROMPT_SCALES if s != 1.0)
        tm._resized_cache.clear()
        self.addCleanup(tm._resized_cache.clear)
        real_resize = cv2.resize
        with patch.object(cv2, 'resize', wraps=real_resize) as spy:
            for _ in range(2):
                for s in scales:
                    self.assertIsNone(tm.unique_hit(frame, FakeFeatures(), spec, .90, scale=s))
            self.assertEqual(spy.call_count, len(scales))
            for idx, s in enumerate(scales):
                expected = real_resize(mat1, None, fx=s, fy=s, interpolation=cv2.INTER_AREA)
                first_tpl = received[idx][0]
                second_tpl = received[idx + len(scales)][0]
                self.assertIs(first_tpl, second_tpl)
                self.assertFalse(first_tpl.flags.writeable)
                np.testing.assert_array_equal(first_tpl, expected)

            # Replacing template mat (e.g. resolution switch) misses cache and matches exact resize.
            current_mat[0] = mat2
            received.clear()
            self.assertIsNone(tm.unique_hit(frame, FakeFeatures(), spec, .90, scale=.85))
            self.assertEqual(spy.call_count, len(scales) + 1)
            expected2 = real_resize(mat2, None, fx=.85, fy=.85, interpolation=cv2.INTER_AREA)
            np.testing.assert_array_equal(received[0][0], expected2)

            # In-place mutation of the same mat object must not reuse stale resized pixels.
            mat2[0, 0] ^= 255
            received.clear()
            self.assertIsNone(tm.unique_hit(frame, FakeFeatures(), spec, .90, scale=.85))
            self.assertEqual(spy.call_count, len(scales) + 2)
            expected3 = real_resize(mat2, None, fx=.85, fy=.85, interpolation=cv2.INTER_AREA)
            np.testing.assert_array_equal(received[0][0], expected3)

    def test_vine_template_image_caches_verified_template_and_preserves_checks(self):
        from src.daily_flow.modules import vine_recog as recog, vine_shop_goods as goods

        frame = np.zeros((1080, 1920, 3), dtype=np.uint8)
        recog.template_image.cache_clear()
        self.addCleanup(recog.template_image.cache_clear)

        real_read_bytes = Path.read_bytes
        real_read_text = Path.read_text
        byte_reads = []
        text_reads = []

        def tracked_bytes(self):
            byte_reads.append(self.name)
            return real_read_bytes(self)

        def tracked_text(self, *args, **kwargs):
            text_reads.append(self.name)
            return real_read_text(self, *args, **kwargs)

        with patch.object(goods, 'source_size', return_value=(1280, 720)), \
             patch.object(Path, 'read_bytes', tracked_bytes), \
             patch.object(Path, 'read_text', tracked_text):
            for x, y in goods.SLOTS:
                self.assertIsNone(goods.buy_button(frame, lambda *a, **k: None, x, y))
        self.assertEqual(byte_reads, ['sp_auto_vine_shop_buy_1920x1080_865_460.png'])
        self.assertEqual(text_reads, ['templates.sha256'])

        cached = recog.template_image('shop_buy', (865, 460), (30, 57, 3))
        self.assertIsNotNone(cached)
        self.assertFalse(cached.flags.writeable)

        # Security check is never bypassed when manifest verification fails.
        recog.template_image.cache_clear()
        with patch.object(Path, 'read_text', return_value=''):
            self.assertIsNone(recog.template_image('shop_buy', (865, 460), (30, 57, 3)))

    def test_vine_template_image_invalidates_on_recovery_and_file_or_manifest_change(self):
        from hashlib import sha256
        from src.daily_flow.modules import vine_recog as recog

        recog.template_image.cache_clear()
        self.addCleanup(recog.template_image.cache_clear)

        with TemporaryDirectory() as folder:
            assets = Path(folder) / 'assets'
            templates = assets / 'templates'
            templates.mkdir(parents=True)
            name = 'sp_auto_vine_shop_buy_1920x1080_865_460.png'
            tpl_path = templates / name
            manifest_path = assets / 'templates.sha256'
            manifest_path.write_text('', encoding='utf8')

            img1 = np.full((30, 57, 3), 40, dtype=np.uint8)
            img1[5:25, 10:45] = 210
            ok, buf1 = cv2.imencode('.png', img1)
            self.assertTrue(ok)
            raw1 = buf1.tobytes()

            with patch.object(recog, '_assets_dir', return_value=assets):
                # Missing -> restored must not be permanently stuck on None.
                self.assertIsNone(recog.template_image('shop_buy', (865, 460), (30, 57, 3)))
                tpl_path.write_bytes(raw1)
                self.assertIsNone(recog.template_image('shop_buy', (865, 460), (30, 57, 3)))
                manifest_path.write_text(f'{sha256(raw1).hexdigest()}  {name}\n', encoding='utf8')
                loaded = recog.template_image('shop_buy', (865, 460), (30, 57, 3))
                self.assertIsNotNone(loaded)
                np.testing.assert_array_equal(loaded, img1)

                # Tampering with template file after verification must invalidate immediately.
                img2 = img1.copy()
                img2[0, 0] = (1, 2, 3)
                ok, buf2 = cv2.imencode('.png', img2)
                self.assertTrue(ok)
                raw2 = buf2.tobytes()
                tpl_path.write_bytes(raw2)
                self.assertIsNone(recog.template_image('shop_buy', (865, 460), (30, 57, 3)))

                # Updating manifest to match the new file restores verification with new pixels.
                manifest_path.write_text(f'{sha256(raw2).hexdigest()}  {name}\n', encoding='utf8')
                reloaded = recog.template_image('shop_buy', (865, 460), (30, 57, 3))
                self.assertIsNotNone(reloaded)
                np.testing.assert_array_equal(reloaded, img2)

                # Tampering with manifest after verification must invalidate immediately.
                import os
                prev_mtime = manifest_path.stat().st_mtime_ns
                manifest_path.write_text(f'{"0" * 64}  {name}\n', encoding='utf8')
                os.utime(manifest_path, ns=(prev_mtime + 1_000_000, prev_mtime + 1_000_000))
                self.assertIsNone(recog.template_image('shop_buy', (865, 460), (30, 57, 3)))
