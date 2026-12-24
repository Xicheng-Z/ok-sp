"""奖励强光盖住画面时：H 键只比键帽内部，奖励标记按轮廓找。用仓库内模板合成，不含游戏截图。"""
import unittest
from pathlib import Path

try:
    import cv2
    import numpy as np
except ModuleNotFoundError:
    cv2 = None

from src.daily_flow.modules.training_reward_vision import (
    GLOW_SHAPES, f_prompt, glow_marker, hud_key, key_inside, observe_reward_marker, prompt_key)

TEMPLATES = Path(__file__).resolve().parents[1] / 'assets' / 'templates'


def template(name):
    path = next(TEMPLATES.glob(f'sp_auto_{name}_1920x1080_*.png'))
    return cv2.imdecode(np.fromfile(path, np.uint8), cv2.IMREAD_COLOR)


@unittest.skipIf(cv2 is None, '需要 opencv')
class KeyInsideTests(unittest.TestCase):
    def frame(self, key, border):
        frame = np.full((1080, 1920, 3), 60, np.uint8)
        patch = key.copy()
        if border is not None:  # 键帽外圈换成强光
            patch[:] = border
            patch[3:-3, 3:-3] = key[3:-3, 3:-3]
        h, w = key.shape[:2]
        frame[41:41+h, 322:322+w] = patch
        return frame

    def test_key_is_found_whatever_surrounds_it(self):
        key = template('hud_h')
        for border in (None, 255, 0):
            with self.subTest(border=border):
                self.assertTrue(key_inside(self.frame(key, border), key))

    def test_missing_or_other_key_is_rejected(self):
        key = template('hud_h')
        self.assertFalse(key_inside(np.full((1080, 1920, 3), 60, np.uint8), key))
        noise = np.random.default_rng(1).integers(0, 255, (1080, 1920, 3), np.uint8)
        self.assertFalse(key_inside(noise, key))
        self.assertFalse(key_inside(self.frame(cv2.flip(cv2.transpose(key), 0)[:key.shape[0], :key.shape[1]], None), key))

    def test_small_window_is_compared_at_its_own_sharpness(self):
        """720p 窗口的画面放大后字边发虚，模板不跟着柔化就只有 0.90，过不了 0.93。"""
        from src import resolution
        self.addCleanup(resolution._LAST_SOURCE.__setitem__, 0, resolution.BASE)
        frame = np.full((1080, 1920, 3), 60, np.uint8)
        key = template('training_reward_f')
        frame[548:548+key.shape[0], 928:928+key.shape[1]] = key

        def small(frame):
            frame = cv2.resize(frame, (1280, 720), interpolation=cv2.INTER_AREA)
            return resolution.normalize_frame(cv2.GaussianBlur(frame, (0, 0), .7))

        self.assertTrue(f_prompt(small(frame)))
        self.assertFalse(f_prompt(small(frame[:, ::-1])))

    def test_hud_key_covers_a_washed_out_border_only(self):
        from types import SimpleNamespace
        key = template('hud_h')
        features = SimpleNamespace(feature_dict={'sp_auto_hud_h': SimpleNamespace(mat=key)})
        self.assertTrue(hud_key(self.frame(key, 255), features))
        self.assertFalse(hud_key(np.full((1080, 1920, 3), 60, np.uint8), features))
        self.assertFalse(hud_key(self.frame(key, 255), None))
        self.assertFalse(hud_key(self.frame(key, 255), SimpleNamespace(feature_dict={})))

    def test_prompt_key_ignores_what_is_behind_the_key(self):
        key = template('training_reward_f')
        for behind in (None, 255, 0):  # 沙漏底座、光柱是亮的，台阶是暗的
            frame = np.full((1080, 1920, 3), 60, np.uint8)
            patch = key.copy()
            if behind is not None:
                patch[:] = behind
                patch[2:30, 3:31] = key[2:30, 3:31]
            frame[548:548+key.shape[0], 928:928+key.shape[1]] = patch
            with self.subTest(behind=behind):
                self.assertTrue(prompt_key(frame, key))
        self.assertFalse(prompt_key(np.full((1080, 1920, 3), 60, np.uint8), key))
        frame[:] = 60
        other = template('hud_h')
        frame[548:548+other.shape[0], 928:928+other.shape[1]] = other
        self.assertFalse(prompt_key(frame, key))  # 同样的键帽，别的字母不算

    def test_hotel_prompts_read_the_key_from_its_picture(self):
        """孤立的一个 F 文字识别常漏：文字只认提示和任务，按键看图案。同样的键帽换个字母不算，提示不对也不算。"""
        from unittest.mock import patch
        from src.daily_flow.modules import hotel_entry, hotel_special
        prompt, goal = (1050, 537, 1300, 590), (72, 287, 365, 328)
        rows = ((hotel_entry, hotel_entry.room_start, '开启战斗', '与目标交互后开启战斗', True, False),
                (hotel_special, hotel_special.event_target, '开启事件', '与目标交互后进行随机事件', ('电话开启随机事件', 'f'), None),
                (hotel_special, hotel_special.checkout_action, '退房离店', '交互后结算本局', ('退房离店', 'f'), ('走向退房离店', 'checkout_walk')))
        for module, action, label, objective, pressed, ignored in rows:
            for key, words, expected in (('training_reward_f', label, pressed), ('hud_h', label, ignored),
                                         ('training_reward_f', '钩索', ignored)):
                frame, cap = np.full((1080, 1920, 3), 60, np.uint8), template(key)
                frame[548:548+cap.shape[0], 928:928+cap.shape[1]] = cap
                read = {prompt: (words,), goal: (objective,)}
                with self.subTest(label=label, key=key, words=words), \
                     patch.object(module, '_read', side_effect=lambda _f, _t, *box: read.get(box, ())):
                    self.assertEqual(action(frame, object()), expected)
        self.assertFalse(f_prompt(None) or f_prompt(np.zeros((720, 1280, 3), np.uint8)))

    def test_entrance_prompt_needs_its_label_as_well_as_the_key(self):
        from src.daily_flow.modules.training_run import recognize
        for label, key, page in ((True, True, 'open_prompt'), (True, False, 'unknown'), (False, True, 'unknown')):
            hit = lambda name, *a: (1100, 563) if name == 'training_start' and label else None
            with self.subTest(label=label, key=key):
                self.assertEqual(recognize(None, None, hit, plain_key=lambda: key).page, page)

    def test_bright_key_also_needs_clear_alt(self):
        def hit(alt):
            return lambda name, *a: (1840, 105) if name == 'hud_alt' and alt >= a[-1] else None
        for alt, page in ((.95, 'reward_world'), (.85, None)):
            with self.subTest(alt=alt):
                view = observe_reward_marker(None, hit(alt), bright_key=lambda: True)
                self.assertEqual(getattr(view, 'page', None) == 'reward_world', page == 'reward_world')


@unittest.skipIf(cv2 is None, '需要 opencv')
class GlowMarkerTests(unittest.TestCase):
    def test_two_shapes_must_agree(self):
        one, two = (template(name) for name in GLOW_SHAPES)
        # 细微纹理：纯色处相关系数没有意义
        blank = np.random.default_rng(2).integers(190, 211, (1080, 1920, 3), np.uint8)
        self.assertIsNone(glow_marker(blank, [one, two]))
        frame = blank.copy()
        h, w = one.shape[:2]
        frame[250:250+h, 800:800+w] = one
        point = glow_marker(frame, [one, one])
        self.assertIsNotNone(point)
        self.assertLessEqual(max(abs(point[0]-800-w//2), abs(point[1]-250-h//2)), 2)
        twice = frame.copy()
        twice[250:250+h, 1200:1200+w] = one  # 两处一样像时不选
        self.assertIsNone(glow_marker(twice, [one, one]))


if __name__ == '__main__':
    unittest.main()
