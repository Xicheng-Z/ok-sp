"""字符档案与视觉角色识别引擎离线单元测试。"""
import tempfile
import unittest
from pathlib import Path

import cv2
import numpy as np

from src.daily_flow.char_catalog import BY_SLUG, CHARACTERS, ELEMENTS, resolve_character, zh_name
from src.daily_flow.char_recog import (
    HOTEL_SLOT_CENTERS,
    ROSTER_CELL_H,
    ROSTER_CELL_W,
    ROSTER_COLS,
    ROSTER_ROWS,
    CharacterRecognizer,
    select_lineup,
)


class CharCatalogTests(unittest.TestCase):
    def test_catalog_completeness(self):
        self.assertEqual(len(CHARACTERS), 20)
        self.assertEqual(len(BY_SLUG), 20)
        self.assertEqual(len(ELEMENTS), 7)

    def test_resolve_aliases(self):
        self.assertEqual(resolve_character('灰姑娘').slug, 'cinderella')
        self.assertEqual(resolve_character('Cinderella').slug, 'cinderella')
        self.assertEqual(resolve_character('侦探·雾宁').slug, 'detective-muninn')
        self.assertEqual(resolve_character('馨西亚二世').slug, 'cynthia-ii')
        self.assertEqual(resolve_character('汀思黎').slug, 'tinsley')
        self.assertIsNone(resolve_character('不存在的角色'))
        self.assertEqual(zh_name('firtho'), '法索')


class CharRecogTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.recog = CharacterRecognizer()

    def test_assets_loaded(self):
        self.assertEqual(len(self.recog.avatars), 20)
        self.assertEqual(len(self.recog.elements), 7)
        self.assertGreaterEqual(len(self.recog.wheel_templates), 4)

    def test_synthetic_roster_grid_and_lineup_selection(self):
        # 合成一张 1920x1080 选人网格帧（放 8 位不同角色 + 左上元素徽章）
        frame = np.full((1080, 1920, 3), 12, dtype=np.uint8)
        sample_slugs = [
            'cinderella', 'tinsley', 'detective-muninn', 'cynthia-ii',
            'cordelia', 'gratia', 'firtho', 'morgane',
        ]
        for idx, slug in enumerate(sample_slugs):
            r, c = divmod(idx, 4)
            x0, y0 = ROSTER_COLS[c], ROSTER_ROWS[r]
            av = cv2.resize(self.recog.avatars[slug], (100, 100))
            frame[y0 + 13:y0 + 113, x0 + 16:x0 + 116] = av
            el = cv2.resize(self.recog.elements[BY_SLUG[slug].element], (26, 26))
            frame[y0 + 4:y0 + 30, x0 + 4:x0 + 30] = el

        cards = self.recog.recognize_roster_grid(frame)
        self.assertEqual([c.slug for c in cards], sample_slugs)
        self.assertEqual(cards[0].center, (ROSTER_COLS[0] + ROSTER_CELL_W // 2, ROSTER_ROWS[0] + ROSTER_CELL_H // 2))

        explicit = select_lineup(cards, desired=['侦探', '汀思黎', '馨西亚二世', '法索'])
        self.assertEqual([c.slug for c in explicit], ['detective-muninn', 'tinsley', 'cynthia-ii', 'firtho'])

        auto_ignis = select_lineup(cards, preferred_element='ignis')
        self.assertEqual(auto_ignis[0].slug, 'cinderella')
        self.assertEqual(len(auto_ignis), 4)
        self.assertEqual(len({c.slug for c in auto_ignis}), 4)

    def test_hotel_slots_empty_and_filled(self):
        frame = np.full((1080, 1920, 3), 18, dtype=np.uint8)
        # 画出 4 个带居中 `+` 的空槽
        for cx, cy in HOTEL_SLOT_CENTERS:
            cv2.circle(frame, (cx, cy), 42, (200, 200, 200), 2)
            cv2.line(frame, (cx - 12, cy), (cx + 12, cy), (235, 235, 235), 3)
            cv2.line(frame, (cx, cy - 12), (cx, cy + 12), (235, 235, 235), 3)
        empty = self.recog.recognize_hotel_slots(frame)
        self.assertEqual([s.occupied for s in empty], [False, False, False, False])

        # 往槽位 0 和 2 放入角色头像
        for slot_idx, slug in ((0, 'cinderella'), (2, 'tinsley')):
            cx, cy = HOTEL_SLOT_CENTERS[slot_idx]
            av = cv2.resize(self.recog.avatars[slug], (68, 68))
            frame[cy - 34:cy + 34, cx - 34:cx + 34] = av
        slots = self.recog.recognize_hotel_slots(frame)
        self.assertEqual([s.occupied for s in slots], [True, False, True, False])
        self.assertEqual(slots[0].slug, 'cinderella')
        self.assertEqual(slots[2].slug, 'tinsley')

    def test_learn_wheel_from_frame_isolated_cache(self):
        with tempfile.TemporaryDirectory() as tmpdir:
            recog = CharacterRecognizer(wheel_cache_dir=Path(tmpdir))
            frame = np.full((1080, 1920, 3), 40, dtype=np.uint8)
            # 在 12 点位放入测试图像
            av = cv2.resize(recog.avatars['cinderella'], (68, 68))
            frame[800 - 34:800 + 34, 196 - 34:196 + 34] = av
            saved = recog.learn_wheel_from_frame(frame, ('cinderella', None, None, None))
            self.assertEqual(saved, ['cinderella'])
            self.assertTrue((Path(tmpdir) / 'cinderella.png').exists())
            st = recog.recognize_wheel(frame)
            self.assertIsNotNone(st)
            self.assertEqual(st.active, 'cinderella')


if __name__ == '__main__':
    unittest.main()
