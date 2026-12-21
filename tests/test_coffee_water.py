"""热水不要求指定杯型。用已有模板构造订单和选中状态，不存实机截图。"""
from pathlib import Path
from types import SimpleNamespace
from unittest import TestCase, skipIf
from unittest.mock import patch

try:
    import cv2
    import numpy as np
    from ok.feature.FeatureSet import FeatureSet
except ImportError:
    FeatureSet = None


@skipIf(FeatureSet is None, '需要 OK 运行库')
class WaterOrderTests(TestCase):
    @classmethod
    def setUpClass(cls):
        assets = Path(__file__).resolve().parents[1] / 'assets'
        cls.fs = FeatureSet(False, str(assets/'features.json'), 0, 0,
                            template_folder=str(assets/'templates'))
        cls.fs.check_size(np.zeros((1080, 1920, 3), np.uint8))

    def setUp(self):
        from src.daily_flow.modules.coffee import Player
        self.player = Player()
        self.frame = np.zeros((1080, 1920, 3), np.uint8)
        self.frame[337:352, 1446:1471] = 220
        self.task = SimpleNamespace(executor=SimpleNamespace(feature_set=self.fs))
        self.panel = 'beans'

    def place(self, *items):
        self.frame[208:340, 155:553] = 0
        for i, key in enumerate(items):
            name = 'sp_auto_coffee_' + key
            self.assertTrue(self.fs.feature_exists(name))
            icon = self.fs.feature_dict[name].mat
            if key == 'water':
                # 模拟实机约 0.88 的水壶匹配分。
                icon = cv2.GaussianBlur(icon, (13, 13), 1.75)
            h, w = icon.shape[:2]
            x = 203 + 100*i - w//2
            y = 258 if key == 'ice' else 246
            self.frame[y:y+h, x:x+w] = icon

    def hit(self, name, x, y, r, b, threshold=.90):
        from src.daily_flow.template_match import Feature, unique_hit
        key = name.removeprefix('coffee_')
        if key in (self.panel, 'cups' if self.panel == 'beans' else 'syrup', 'next'):
            return x+10, y+10
        if x != 155:
            return None
        spec = Feature('sp_auto_'+name, (x/1920, y/1080, r/1920, b/1080))
        return unique_hit(self.frame, self.fs, spec, threshold)

    def step(self):
        return self.player.step(self.frame, self.task, self.hit)

    def test_water_before_syrup_without_cup(self):
        self.place('wood', 'water', 'nut')
        self.assertIsNone(self.hit('coffee_water', 155, 208, 553, 340, .95))
        first = self.step()
        self.assertEqual(first['cards'], ('wood', 'water', 'nut'))
        self.assertEqual(first['label'], '木香型')
        self.frame[211:239, 1825:1853] = 255
        self.frame[974:1003, 1644:1721] = 230
        self.assertEqual(self.step()['label'], '下一步')
        self.panel = 'extras'
        self.frame[211:239, 1825:1853] = 0
        self.place('fruit', 'medium', 'milk')  # 队列移动，仍应按已确认的本杯制作
        self.assertEqual(self.step()['label'], '热水')
        self.frame[211:239, 1825:1853] = 255
        self.assertEqual(self.step()['label'], '榛果糖浆')
        self.frame[437:465, 1680:1708] = 255
        self.assertEqual(self.step()['label'], '下一步')

    def test_milk_with_ice_and_small_cup(self):
        self.place('wine', 'small', 'milk', 'ice')
        state = self.step()
        self.assertEqual(state['cards'], ('wine', 'small', 'milk', 'ice'))
        self.assertEqual(state['label'], '酒香型')
        self.frame[211:239, 1680:1708] = 255
        self.assertEqual(self.step()['label'], '小杯')
        self.frame[437:465, 1535:1563] = self.frame[974:1003, 1644:1721] = 240
        self.assertEqual(self.step()['label'], '下一步')
        self.panel = 'extras'
        self.frame[211:239, 1680:1708] = self.frame[437:465, 1535:1563] = 0
        self.place('wood', 'water')  # 队列变动不改变已经锁定的配方
        with patch('src.daily_flow.modules.coffee.read_region_words',
                   side_effect=lambda f, t, x, *args: ('冰块',) if x == 1589 else ()):
            self.assertEqual(self.step()['label'], '牛奶')
            self.frame[211:239, 1535:1563] = 255
            self.assertEqual(self.step()['label'], '冰块')
            self.frame[211:239, 1680:1708] = 255
            self.assertEqual(self.step()['label'], '下一步')

    def test_milk_and_ice_need_distinct_verified_targets(self):
        self.place('wood', 'milk', 'ice')
        self.panel = 'extras'
        for columns in [(), (1444,), (1589, 1734), (1734,)]:
            with self.subTest(columns=columns), patch(
                    'src.daily_flow.modules.coffee.read_region_words',
                    side_effect=lambda f, t, x, *args: ('冰块',) if x in columns else ()):
                state = self.step()
                if columns == (1734,):
                    self.assertEqual(state['cards'], ('wood', 'milk', 'ice'))
                    self.assertEqual(state['label'], '牛奶')
                else:
                    self.assertNotIn('click', state)

    def test_third_slot_and_direct_extras(self):
        self.place('fruit', 'medium', 'water', 'nut')
        self.panel = 'extras'
        state = self.step()
        self.assertEqual(state['cards'], ('fruit', 'medium', 'water', 'nut'))
        self.assertEqual(state['label'], '热水')

    def test_conflicting_or_unclear_items_stop(self):
        for keys in [('wood', 'milk', 'water'), ('wood', 'nut', 'water'),
                     ('wood', 'water', 'water')]:
            with self.subTest(keys=keys):
                self.place(*keys)
                self.assertNotIn('click', self.step())
        self.place('wood', 'water', 'nut')
        self.frame[246:276, 276:330] = 0
        self.assertNotIn('click', self.step())
