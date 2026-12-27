"""真实画面在本地回放，仓库内只保留模板调用与区域约束测试。"""
import unittest
from src.daily_flow.modules.training_catalog import GROUPS, category, list_target


class _Frame:
    shape = (1080, 1920, 3)
    def __getitem__(self, key):
        return self
    def min(self, axis):
        return self
    def __gt__(self, value):
        return self
    def mean(self):
        return .99


class CatalogTest(unittest.TestCase):
    def test_high_stone_gate_needs_two_matching_aligned_lines(self):
        from types import SimpleNamespace
        from unittest.mock import patch
        from src.daily import Word
        from src.daily_flow.modules import training_targets as targets

        task = SimpleNamespace(ocr=lambda **kwargs: ())
        gate = Word('滚石的炮火', 862/1920, 194/1080)
        group = Word('行装整顿', 861/1920, 220/1080)

        def read(rows, target='滚石的炮火', hud=True):
            def words(_, frame, region):
                x, y, right, bottom = region
                return [w for w in rows if x <= w.x*1920 < right and y <= w.y*1080 < bottom]
            with patch.object(targets, '_read', words):
                return targets.recognize(None, task, lambda key, *a: hud and key == 'hud_h', target).page

        # 传送落点、短按一次 W 后及继续走近时，两行会一起上移。
        for y in (280, 194, 160, 110, 40):
            with self.subTest(y=y):
                self.assertEqual(read([Word(gate.text, gate.x, y/1080),
                                       Word(group.text, group.x, (y+27)/1080)]), 'gate_walk')
        self.assertEqual(read([gate, group], hud=False), 'unknown')
        self.assertEqual(read([gate, group], target='狼王的狩猎'), 'unknown')
        for rows in ([group], [gate], [gate, group, group], [group, gate],
                     [Word('狼王的狩猎', gate.x, gate.y), group],
                     [gate, Word('日常筹备', group.x, group.y)],
                     [Word(gate.text, .48, gate.y), group],
                     [Word(gate.text, gate.x, .15), group]):
            self.assertEqual(read(rows), 'unknown')

    def setUp(self):
        self.seen = {'heading': (664,239), 'catalog_active': (270,508), 'potential': (351,518)}

    def hit(self, name, x, y, r, b, threshold=.9):
        pt = self.seen.get(name.removeprefix('training_'))
        return pt if pt and x <= pt[0] < r and y <= pt[1] < b else None

    def test_all_categories_and_unknown(self):
        self.assertEqual([len(items) for items in GROUPS.values()], [3,7,4,6,1])
        for group, items in GROUPS.items():
            for item in items:
                self.assertEqual(category(item), group)
        self.assertIsNone(category('不存在'))
        for target in ('不存在', '永恒与瞬息'):
            self.assertIsNone(list_target(_Frame(), self.hit, target))

    def test_scroll_only_for_visible_last_card(self):
        read = lambda: list_target(_Frame(), self.hit, '腐化实验')
        self.assertIsNone(read())
        self.seen.update(catalog_decay=(848,739), catalog_price=(779,666), potential_go=(870,666))
        self.assertEqual(read(), ('scroll', (1160,672)))
        self.seen['catalog_decay'] = (848,662)
        self.assertIsNone(read())
        self.seen.update(catalog_price=(779,796), potential_go=(870,795))
        self.assertEqual(read(), ('list', (870,795)))
        self.seen['notice'] = (960,414)
        self.assertIsNone(read())

    def test_tab_selected_card_and_matching_price(self):
        read = lambda: list_target(_Frame(), self.hit, '滚石的炮火')
        self.seen.update(gear=(352,618))
        self.assertEqual(read(), ('prep', (352,618)))
        self.seen.update(catalog_active=(270,607), gear_go=(1523,836))
        self.assertIsNone(read())
        self.seen.update(catalog_stone=(1463,324), catalog_gear_price=(1342,321))
        self.assertIsNone(read())
        self.seen['catalog_gear_price'] = (1625,321)
        self.assertEqual(read(), ('list', (1523,836)))

    def test_price_and_tab_may_be_read_when_templates_miss(self):
        self.seen.update(gear=(352,618), catalog_active=(270,607), gear_go=(1523,836), catalog_stone=(1463,324))

        def listed(price, tab=(), hit_tab=True):
            if not hit_tab:
                self.seen.pop('gear', None)
            return list_target(_Frame(), self.hit, '滚石的炮火', lambda box: list(tab if box[0] == 267 else price))
        self.assertEqual(listed([('30', 1625, 321)]), ('list', (1523,836)))
        for price in ([], [('60', 1625, 321)], [('3', 1625, 321)], [('30', 1610, 321), ('30', 1630, 321)]):
            self.assertIsNone(listed(price))
        self.assertEqual(listed([('30', 1625, 321)], [('行装整顿', 352, 618)], False), ('list', (1523,836)))
        for tab in ([], [('手法积累', 352, 618)], [('行装整', 352, 618)]):
            self.assertIsNone(listed([('30', 1625, 321)], tab, False))

    def test_direct_visible_target_and_shifted_tabs(self):
        self.seen.update(prep_entry=(352,424), target=(656,317),
                         exercise=(656,646), route=(1524,646), catalog_active=(270,316))
        self.assertEqual(list_target(_Frame(), self.hit, '实战锻炼'), ('list',(1524,646)))
        self.seen.update(catalog_active=(270,668), prep_entry=(352,388))
        self.assertEqual(list_target(_Frame(), self.hit, '资金筹集'), ('prep',(352,388)))
