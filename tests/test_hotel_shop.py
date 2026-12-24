"""补给房商店：只买看清了名字、价格、买得起的，认不准就离开。"""
import unittest
from types import SimpleNamespace as NS
from unittest.mock import patch

from src.daily_flow.modules import hotel_policy, hotel_shop as shop

GOODS = (('催化剂', '火欧珀', 180), ('催化剂', '猛火油', 180), ('礼宾卡', '开幕示威', 180),
         ('礼宾卡', '玻璃人偶', 180), ('礼宾卡', '弱点识破', 120), ('纪念品', '启动资金', 180))
ROWS = {'催化剂': 140, '礼宾卡': 420, '纪念品': 699}


class Counter:
    """商店替身：照实录的位置写字，点哪张换哪张，点购买扣钱、弹获得页、变成已售罄。"""

    def __init__(self, coins, goods=GOODS, **faults):
        self.coins, self.goods, self.faults = coins, goods, faults
        self.now, self.page, self.shown, self.sold, self.clicks = 0., 'shop', 0, set(), []
        self.step = 0
        self.marked, self.lost = 0., dict(faults.get('lost', {}))   # 「已售罄」晚一点才盖上；前几下点击没被收到

    def place(self, n):
        kind = self.goods[n][0]
        return 121+173*[g for g in self.goods if g[0] == kind].index(self.goods[n]), ROWS[kind]

    def words(self):
        if self.page != 'shop':
            return [('获得礼宾卡', 960, 295), ('点击空白处关闭', 960, 885)]
        out = [('商店', 133, 64), (str(self.coins), 1682, 60)]*(not self.faults.get('blank'))
        out += [(kind, 85, y) for kind, y in ROWS.items()]
        for n, (_, name, price) in enumerate(self.goods):
            x, y = self.place(n)
            out += [(name, x, y+204), (str(price), x+12, y+243)] + [('已售罄', x, y+131)]*(n in self.sold and self.now >= self.marked)
        _, name, price = self.goods[self.shown]
        poor = price > self.coins
        return out + [(self.faults.get('panel', name), 1460, 167), (f'{price}入住招待券不足' if poor else str(price), 1650, 912),
                      ('购买', 1662, 989)]

    def click(self, name, point, still):
        if not still(self):
            return False
        self.clicks.append((name, point))
        if self.lost.get(name):
            self.lost[name] -= 1
            return True
        if name == '商品':
            self.shown = min(range(len(self.goods)), key=lambda n: abs(self.place(n)[0]-point[0])+abs(self.place(n)[1]+100-point[1]))
        elif name == '购买' and not self.faults.get('dead'):
            self.coins -= self.goods[self.shown][2]
            if not self.faults.get('stuck'):
                self.sold.add(self.shown)
            self.page = 'gained'
        elif name in ('关闭', '确认催化剂重塑'):
            steps = ['gained', *self.faults.get('after', ()), 'shop']      # 催化剂买完还会接着弹升级、重塑
            self.step = self.step+1 if self.page != 'gained' or self.step else 1
            self.page, self.marked = steps[self.step], self.now+.8
            self.step *= self.page != 'shop'
        return True


class ShopTests(unittest.TestCase):
    def setUp(self):
        def words(frame, task, box, zoom=1):
            x, y, r, b = box
            return [(t, u, v) for t, u, v in frame.words() if x <= u < r and y <= v < b]
        self.enterContext(patch.object(shop, '_words', side_effect=words))
        self.enterContext(patch.object(shop, 'is_open', side_effect=lambda frame, task: frame.page == 'shop'))
        self.enterContext(patch.object(shop, '_lit', side_effect=lambda frame: frame.goods[frame.shown][2] <= frame.coins))
        self.enterContext(patch('src.daily_flow.modules.hotel_special.blank_overlay_action',
                                side_effect=lambda frame, task: frame.page in ('gained', 'bonus')))
        self.enterContext(patch('src.daily_flow.modules.hotel_special.catalyst_reforge_action',
                                side_effect=lambda frame, task: frame.page == 'reforge'))

    def visit(self, counter, mode='生存优先', **kwargs):
        task = NS(config={hotel_policy.MODE: mode}, _hotel_team=None)
        said = []
        def sleep(seconds):
            counter.now += seconds
        def look():
            counter.now += .3
            return counter
        bought, why = shop.visit(task, look, counter.click, said.append, sleep=sleep, clock=lambda: counter.now, **kwargs)
        return bought, why, said

    def test_buys_the_best_it_can_afford_until_the_coins_run_out(self):
        for mode, coins, expected in (('生存优先', 200, ['火欧珀']), ('输出优先', 320, ['猛火油', '弱点识破']),
                                      ('生存优先', 130, ['弱点识破']), ('生存优先', 100, [])):
            with self.subTest(mode=mode, coins=coins):
                counter = Counter(coins)
                bought, why, said = self.visit(counter, mode)
                self.assertEqual(bought, expected)
                self.assertEqual((why, len(said)), ('剩下的买不起或不需要', len(expected)))
                self.assertTrue(all(point in (shop.BUY_POINT, shop.CLOSE_POINT) or point[0] < 1384 and point[1] > 200
                                    for _, point in counter.clicks))

    def test_unclear_page_or_balance_buys_nothing(self):
        for faults, reason in (({'blank': True}, '没读到余额'), ({'panel': '看不清'}, '剩下的买不起')):
            with self.subTest(faults):
                counter = Counter(200, **faults)
                bought, why, _ = self.visit(counter)
                self.assertEqual(bought, [])
                self.assertIn(reason, why)
                self.assertNotIn('购买', [name for name, _ in counter.clicks])
        self.assertIn('没读清', self.visit(Counter(200, goods=(('礼宾卡', '没见过的牌', 10),)))[1])

    def test_stops_buying_when_the_result_is_unclear(self):
        for faults, clicks, reason in (({'dead': True}, 3, '没看到获得页'), ({'stuck': True}, 1, '没确认')):
            with self.subTest(faults):
                counter = Counter(900, **faults)
                bought, why, _ = self.visit(counter)
                self.assertEqual((bought, [name for name, _ in counter.clicks].count('购买')), ([], clicks))
                self.assertIn(reason, why)

    def test_upgrade_pages_after_a_catalyst_are_closed_before_the_next_purchase(self):
        counter = Counter(320, after=('bonus', 'reforge'))
        bought, why, _ = self.visit(counter, '输出优先')
        self.assertEqual((bought, why), (['猛火油', '弱点识破'], '剩下的买不起或不需要'))
        self.assertEqual([c for c in counter.clicks if c[0] != '商品'],
                         [('购买', shop.BUY_POINT), ('关闭', shop.CLOSE_POINT), ('关闭', shop.CLOSE_POINT), ('确认催化剂重塑', 'f')]*2)

    def test_a_lost_click_is_repeated_and_nothing_is_bought_twice(self):
        for name in ('商品', '购买', '关闭', '确认催化剂重塑'):
            with self.subTest(name):
                counter = Counter(320, lost={name: 1}, after=('reforge',))
                bought, why, _ = self.visit(counter, '输出优先')
                self.assertEqual((bought, why, counter.coins), (['猛火油', '弱点识破'], '剩下的买不起或不需要', 20))

    def test_wished_names_come_first_and_kinds_can_be_limited(self):
        counter = Counter(200)
        task = NS(config={hotel_policy.MODE: '输出优先', hotel_policy.WISHLIST: '开幕示威'}, _hotel_team=None)
        items = shop.shelves(counter, task)
        self.assertEqual([i.name for i in items], [name for _, name, _ in GOODS])
        self.assertEqual(shop.ranked(items, task)[0].name, '开幕示威')
        self.assertEqual(self.visit(counter, kinds=('礼宾卡', '纪念品'))[0], ['玻璃人偶'])


if __name__ == '__main__':
    unittest.main()
