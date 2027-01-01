"""用项目自带牌角拼合离线测试帧；不保存或分发游戏截图。"""
import unittest
from unittest.mock import patch

import numpy as np

from src.daily_flow.modules import vine_recog as recog
from src.daily_flow.modules.vine_rules import MASKED


CARDS = tuple('aR kG qB jY tR 9B 8G 7Y 6R'.split())
COLORS = {'R': (60, 60, 190), 'G': (156, 180, 130),
          'B': (180, 100, 60), 'Y': (60, 160, 190)}


def _corner(frame, x, rank, up):
    glyph = recog._templates()['s' if up else 'r'][rank]
    h, w = glyph.shape
    left, top = x - w//2, (764 if up else 827) - h//2
    frame[top:top+h, left:left+w] = (240 - 210 * glyph)[..., None]


def _frame(cards, selected=()):
    frame = np.zeros((1080, 1920, 3), np.uint8)
    for i, card in enumerate(cards):
        x = 546+110*i if len(cards) == 8 else 534+98*i
        if card == MASKED:
            y, u = np.indices((154, 83))
            frame[814:968, x-10:x+73] = (102 + 40*np.sin(u*.35 + 1.5*np.sin(y*.14)))[..., None]
            continue
        up = i in selected
        top = 742 if up else 809
        frame[top:top+165, x-16:x+79] = 240
        frame[top+70:top+110, x+26:x+62] = COLORS[card[1]]
        _corner(frame, x, card[0], up)
    return frame


def _hit(cards, selected=()):
    def match(name, left, top, right, bottom, threshold):
        x = left+33
        i = (x-546)//110 if len(cards) == 8 else (x-534)//98
        if name == ('s' if i in selected else 'r') + cards[i][0]:
            return x, top+28
    return match


def _state(cards, selected, choice, click):
    return dict(page='hand', cards=cards, hand_size=len(cards), action='play', choice=choice,
                selected=selected, click=click, plays=3, discards=1, kind='连环', estimate=360)


class RecognitionTests(unittest.TestCase):
    def test_faint_suit_needs_400_matching_pixels_and_a_clear_lead(self):
        frame = np.full((110, 77, 3), 240, np.uint8)
        green, blue = (103, 105, 88), (88, 76, 73)
        for color, suit in ((green, 'G'), (blue, 'B')):
            with self.subTest(suit=suit):
                frame[30:50, 10:30] = color
                self.assertEqual(recog._suit(frame, 0, 0), suit)
                frame[30, 10] = 240
                self.assertIsNone(recog._suit(frame, 0, 0))
        frame[30:50, 10:30] = green
        frame[50:70, 10:30] = blue
        self.assertIsNone(recog._suit(frame, 0, 0))
        # 淡绿占多数，但仅有的鲜艳像素指向红色。
        frame[50:70, 10:30] = 240
        frame[50:52, 10:30] = COLORS['R']
        self.assertIsNone(recog._suit(frame, 0, 0))

    def test_faint_suit_rejects_neutral_dark_and_warm_colors(self):
        frame = np.empty((110, 77, 3), np.uint8)
        for color in ((128, 128, 128), (255, 255, 255), (0, 0, 0), (60, 48, 46),
                      (97, 99, 87), (76, 74, 90), (80, 94, 99)):
            with self.subTest(color=color):
                frame[:] = color
                self.assertIsNone(recog._suit(frame, 0, 0))
        for suit in ('R', 'Y'):
            frame[:] = COLORS[suit]
            self.assertEqual(recog._suit(frame, 0, 0), suit)

    def test_rank_scores_reuse_only_identical_binary_input_and_templates(self):
        import cv2

        recog._binary_scores.cache_clear()
        self.addCleanup(recog._binary_scores.cache_clear)
        gray = np.full((57, 65), 240, np.uint8)
        glyphs = {rank: t.copy() for rank, t in recog._templates()['r'].items()}
        gray[5:36, 3:35] = 240 - 210 * glyphs['a']
        with patch.object(cv2, 'matchTemplate', wraps=cv2.matchTemplate) as match:
            first = recog._rank_scores(gray, glyphs)
            self.assertEqual(first[0][1], 'a')
            gray[0, 0] = 110
            self.assertEqual(recog._rank_scores(gray, glyphs), first)
            self.assertEqual(match.call_count, len(glyphs))
            gray[0, 0] = 109
            recog._rank_scores(gray, glyphs)
            self.assertEqual(match.call_count, 2 * len(glyphs))
            glyphs['a'], glyphs['k'] = glyphs['k'], glyphs['a']
            self.assertEqual(recog._rank_scores(gray, glyphs)[0][1], 'k')
            self.assertEqual(match.call_count, 3 * len(glyphs))

    def test_eight_nine_and_both_sizes_of_rank_templates(self):
        for cards, selected in ((CARDS[:8], ()), (CARDS, (0, 2, 4, 6, 8))):
            with self.subTest(size=len(cards)):
                frame = _frame(cards, selected)
                self.assertEqual(recog.read_hand(frame, _hit(cards, selected), len(cards)),
                                 (cards, selected))
                self.assertIsNone(recog.read_hand(frame[:-1], _hit(cards, selected), len(cards)))
        self.assertIsNone(recog.read_hand(frame, _hit(CARDS), 12))
        with patch.object(recog, '_templates', return_value=None):
            self.assertIsNone(recog.read_hand(frame, _hit(CARDS), 9))

    def test_unreadable_and_excess_selections_fail_closed(self):
        for cards, selected in ((CARDS[:8], tuple(range(6))),
                                ((MASKED,)*4+CARDS[4:8], ())):
            self.assertIsNone(recog.read_hand(_frame(cards, selected), _hit(cards, selected)))
        cards = CARDS[:8]
        frame = _frame(cards)
        for hit in (_hit(('2R',)+cards[1:]), lambda *a, **kw: True, lambda *a, **kw: None):
            self.assertIsNone(recog.read_hand(frame, hit))
        frame[810:845, 524:570] = 240
        self.assertIsNone(recog.read_hand(frame, _hit(cards)))

    def test_sloped_top_requires_same_rank_after_deskew_and_native_match(self):
        import cv2
        cards = tuple('jG 9G 7G 5R 4Y 4B 2R 2B'.split())
        frame = _frame(cards, (0,))
        x = 546+110*4
        card = frame[790:980,x-28:x+83]
        card[:] = cv2.warpAffine(card,cv2.getRotationMatrix2D((65,95),-6,1),(111,190))
        self.assertEqual(recog.read_hand(frame,_hit(cards,(0,))),(cards,(0,)))
        # 反光造成少量白边缺口，实际牌角和花色仍清晰。
        frame[793:820,x+42:x+46] = 120
        self.assertEqual(recog.read_hand(frame,_hit(cards,(0,))),(cards,(0,)))
        wrong = cards[:4]+('jY',)+cards[5:]
        self.assertIsNone(recog.read_hand(frame,_hit(wrong,(0,))))
        with patch.object(recog,'_rank_scores',side_effect=[
                [(.79,'4'),(.65,'j')],[(.88,'j'),(.65,'4')]]):
            self.assertIsNone(recog._rank(frame,x,827,recog._templates()['r']))

    def test_masked_slot_needs_texture_and_cannot_be_targeted(self):
        cards = (MASKED,)+CARDS[1:8]
        frame = _frame(cards, (1,))
        self.assertEqual(recog.read_hand(frame, _hit(cards, (1,))), (cards, (1,)))
        old = _state(cards, (), (1,), (691, 965))
        new = _state(cards, (1,), (1,), (1117, 692))
        self.assertTrue(recog.selection_matches(frame, old, new))
        self.assertFalse(recog.selection_matches(frame, dict(old, choice=(0, 1)), dict(new, choice=(0, 1))))
        frame[753:777, 575:608] = 255
        self.assertIsNone(recog.read_hand(frame, _hit(cards, (1,))))
        frame[753:777, 575:608] = 0
        frame[814:968, 536:619] = 105
        self.assertIsNone(recog.read_hand(frame, _hit(cards, (1,))))
        self.assertFalse(recog.selection_matches(frame, old, new))

    def test_ninth_card_select_and_cancel_keep_first_card_raised(self):
        before = _state(CARDS, (0,), (0, 8), (1353, 965))
        after = _state(CARDS, (0, 8), (0, 8), (1117, 692))
        up, down = _frame(CARDS, (0, 8)), _frame(CARDS, (0,))
        self.assertTrue(recog.selection_matches(up, before, after))
        self.assertFalse(recog.selection_matches(down, before, after))
        cancel = _state(CARDS, (0, 8), (0,), (1353, 780))
        restored = _state(CARDS, (0,), (0,), (1117, 692))
        self.assertTrue(recog.selection_matches(down, cancel, restored))
        self.assertFalse(recog.selection_matches(up, cancel, restored))

    def test_scenery_above_a_down_card_has_no_corner_or_body(self):
        cards = CARDS[:8]
        frame = _frame(cards)
        frame[753:777, 575:608] = 255
        self.assertEqual(recog.read_hand(frame, _hit(cards)), (cards, ()))
        frame[742:809, 530:625] = 240
        self.assertIsNone(recog.read_hand(frame, _hit(cards)))

    def test_reject_wrong_target_other_changes_and_ambiguous_pixels(self):
        cards = CARDS[:8]
        before = _state(cards, (), (0, 1), (581, 965))
        after = _state(cards, (0,), (0, 1), (691, 965))
        frame = _frame(cards, (0,))
        self.assertTrue(recog.selection_matches(frame, before, after))
        for change in (dict(page='unknown'), dict(plays=2), dict(discards=0), dict(choice=(0,)),
                       dict(scores=(500, 2000)), dict(hand_size=9), dict(action='discard'),
                       dict(cards=cards[::-1]), dict(selected=()), dict(selected=(0, 0))):
            self.assertFalse(recog.selection_matches(frame, before, dict(after, **change)))
        for selected in ((1,), (0, 1)):
            self.assertFalse(recog.selection_matches(_frame(cards, selected), before,
                                                     dict(after, selected=selected)))
        for altered in (('aG',)+cards[1:], cards[:7]+('5Y',)):
            self.assertFalse(recog.selection_matches(_frame(altered, (0,)), before, after))
        _corner(frame, 546, 'a', False)
        self.assertFalse(recog.selection_matches(frame, before, after))
        self.assertIsNone(recog.read_hand(frame, _hit(cards, (0,))))
