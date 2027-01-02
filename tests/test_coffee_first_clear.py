"""各关结算页：第一次通关的两页（跳过 → 首通奖励）、已通关的三个按钮，以及 4～20 点的领奖价格。

按钮和文字的位置照实机录像摆，走真实任务流程，不连接游戏。"""
import contextlib
from pathlib import Path
from tempfile import TemporaryDirectory
from types import SimpleNamespace as NS
import unittest
from unittest.mock import Mock, patch

import numpy as np

from src.daily_flow import extras
from src.daily_flow.activities import run_activity
from src.daily_flow.contracts import ModuleStatus
from src.daily_flow.failure import Failure, Kind, coffee_result
from src.daily_flow.journal import ActionJournal
from src.daily_flow.modules import coffee, coffee_business, coffee_idle, coffee_reward, go_home
from src.daily_flow.modules.coffee_business import STAGES
from src.daily_flow.report import DailyReport
from src.daily_flow.window_retry import INTERRUPTIONS, WindowTemporarilyBlocked, hard_stop

COSTS = 4, 4, 6, 6, 15, 15, 20    # 各关领奖价格
END = {'complete': (959, 202), 'stars': (1046, 248)}


class Shop:
    """开着哪一页、上面有什么、点了之后换到哪一页。"""

    def __init__(self, stage=0, cleared=False, page='list'):
        self.page, self.stage, self.cleared = page, stage, cleared
        self.covered_page = None
        self.unlocked = len(STAGES)-1 if cleared else stage
        self.cap = 300
        self.now, self.energy, self.amount = 0., 265, None
        self.clicks, self.claimed, self.started, self.then = [], [], [], None

    @property
    def cost(self):
        return COSTS[self.stage]

    def pictures(self):
        return {'list': {'daily': (100, 60), 'active': (178, 122), 'start': (1667, 932),
                         **({'stage': (683, 250)} if self.stage == len(STAGES)-1 else {})},
                'making': {'heat': (1385, 446), 'powder': (1725, 878)},
                'first': {**END, 'claim': (1213, 988)},
                'gift': {**END, 'exit': (705, 989), 'again': (1213, 989)},
                'full': {**END, 'skip': (618, 990), 'again': (960, 990), 'claim': (1298, 988)},
                'paid': {**END, 'paid': (960, 585), 'exit': (705, 989), 'again': (1213, 989)},
                'leaving': {}}[self.page]

    def words(self):
        top = [(959, 202, '营业完成'), (860, 250, '经营评分'), (960, 407, '获得道具'), (1789, 61, f'{self.energy}/{self.cap}')]
        prize = [(960, 602, '1/1'), (960, 645, '耗费空闲行程'), (965, 736, str(self.amount or self.cost*1000))]
        return {'list': [(683, 250, STAGES[self.stage]), (940, 251, str(self.cost)),
                         *((180, round(232+106.67*i), name) for i, name in enumerate(STAGES))],
                'making': [],
                'first': top + prize + [(1192, 937, '消耗:'), (1261, 937, str(self.cost)),
                                        (705, 989, '跳过'), (1213, 989, '领取奖励')],
                'gift': top + [(960, 600, '20'), (705, 989, '退出'), (1213, 989, '重新挑战')],
                'full': top + prize + [(1277, 937, '消耗:'), (1346, 937, str(self.cost)), (618, 990, '跳过并退出'),
                                       (960, 990, '重新挑战'), (1298, 989, '领取奖励')],
                'paid': top + [(962, 600, str(self.cost*1000)), (705, 989, '退出'), (1213, 989, '重新挑战')],
                'leaving': [(960, 405, '结束经营'), (960, 530, '是否退出咖啡工坊?'),
                            (788, 640, '返回'), (1131, 640, '退出')]}[self.page]

    def frame(self):
        frame = np.zeros((1080, 1920, 3), np.uint8)
        if self.page == self.covered_page:
            frame[390:724, 540:1290] = 245
        if self.page == 'list':
            frame[101:142, 113:234] = 220
            frame[912:952, 1613:1725] = 220
            for i in range(self.unlocked+1):
                y = round(270 + 106.67*i)
                frame[y-38:y+6, 280:337] = 220
                for x in (97, 132, 168):
                    frame[y-12:y+12, x-13:x+13, 1] = 230
                    if self.cleared or i < self.unlocked:
                        frame[y-12:y+12, x-5:x+5, 1] = 60
        return frame

    def hit(self, name, x, y, r, b, threshold=.9):
        at = self.pictures().get(name.removeprefix('sp_auto_').removeprefix('coffee_'))
        return at if at and x <= at[0] <= r and y <= at[1] <= b else None

    def read(self, frame, task, x, y, r, b):
        return tuple(text for px, py, text in sorted(self.words(), key=lambda w: (w[1], w[0]))
                     if x <= px <= r and y <= py <= b)

    def ocr(self, *, x, y, to_x, to_y, **_):
        return [NS(name=text) for text in self.read(None, None, x*1920, y*1080, to_x*1920, to_y*1080)]

    def go(self, page):
        self.then, self.at = page, self.now+.5    # 点了半秒后才换页，这段时间旧页面还在

    def click(self, key, point, check):
        check()
        self.clicks.append((self.page, point))
        x, y = point
        if self.page == 'leaving':
            self.page = 'gone'
        elif self.page == 'list' and x < 1500:
            self.stage = round((y-248)/106.67)
        elif self.page in ('first', 'full') and x > 1100:
            self.claimed.append(self.cost)
            self.go('paid')
        elif self.page == 'list' or x > 850:
            self.started.append(self.stage)
            self.go('making')
        else:
            self.go('gift' if self.page == 'first' else 'list')

    def escape(self, check):
        check()
        self.go('leaving')

    def arrive_at_result(self):
        self.go('full' if self.stage < self.unlocked else 'first')

    def arrive(self):
        self.page, self.then = self.then, None
        if self.page == 'making':
            self.go('full' if self.cleared or self.stage < self.unlocked else 'first')
        elif self.page == 'paid':
            self.energy -= self.cost
        elif self.page == 'list':
            self.unlocked = max(self.unlocked, min(self.stage+1, len(STAGES)-1))
            self.stage = self.unlocked    # 回到列表时选中的是最后一个已解锁的关

    def run(self, idle=False, **config):
        win = NS(hwnd=1)
        native = NS(hwnd_window=win, target=1, size=(1920, 1080), point=(1, 1), check=Mock(), click_client=self.click,
                    activity_keys=Mock(), send_reward_esc=self.escape)
        features = Mock(feature_dict={}, get_feature_by_name=lambda frame, name: None)
        ex = NS(method=NS(hwnd_window=win), feature_set=features, _last_frame_time=0, check_enabled=Mock())

        def sleep(seconds):
            self.now += seconds

        def next_frame():
            sleep(.05)
            ex._last_frame_time = self.now
            if self.then and self.now > self.at:
                self.arrive()
            return self.frame()

        task = NS(config={'总超时（秒）': 600, '末关额外次数': 0, '当前关为末关': False, '通关后进入下一关': not idle,
                          '领取次数': 0, **config}, executor=ex, next_frame=next_frame, sleep=sleep, info_set=Mock(),
                  ocr=self.ocr, idle_clear=idle, max_claims=coffee_idle.MAX_CLAIMS)
        with (TemporaryDirectory() as folder, patch('src.daily_flow.activities.monotonic', lambda: self.now),
              patch.object(coffee, 'monotonic', lambda: self.now),
              patch('src.daily_flow.modules.activity_nav.observe', return_value=None),
              patch.object(coffee, 'read_region_words', self.read), patch.object(coffee_business, '_read', self.read),
              patch.object(coffee_reward, '_read', self.read), patch.object(coffee_idle, 'read_region_words', self.read),
              patch('src.daily_flow.activities.unique_hit', lambda frame, fs, spec, threshold: self.hit(
                  spec.name, *(v*s for v, s in zip(spec.region, (1920, 1080, 1920, 1080))), threshold))):
            journal = ActionJournal(Path(folder)/'daily.json', Path(folder)/'estate.txt')
            status = run_activity(task, native, NS(assert_valid=Mock()), journal, 'coffee',
                                  coffee_idle.IdlePlayer if idle else coffee.Player, ())
            self.pending = journal.coffee_reward().has_pending()
        self.played = task.coffee_played
        return status


class FailedShop(Shop):
    def __init__(self, failures):
        super().__init__(6, cleared=True)
        self.failures = failures
        self.energy = 20

    def arrive(self):
        super().arrive()
        if self.page == 'full' and len(self.started) in self.failures:
            self.page = 'failed'

    def pictures(self):
        if self.page == 'failed':
            return {'exit': (708, 991)}
        return super().pictures()

    def words(self):
        if self.page == 'failed':
            return [(960, 202, '营业失败'), (705, 989, '退出'), (1214, 989, '重新挑战')]
        return super().words()


class IdleFailureTest(unittest.TestCase):
    def test_error_box_over_failure_waits_without_exit_or_restart(self):
        shop = FailedShop({1})
        shop.covered_page = 'failed'
        status = shop.run(idle=True)
        self.assertEqual((shop.clicks, shop.started), ([('list', (1667, 932))], [6]))
        self.assertEqual(status, '未确认活动画面，停止操作')
        self.assertGreaterEqual(shop.now, 18)

    def test_failure_after_error_box_clears(self):
        shop = FailedShop(set())
        shop.page = shop.covered_page = 'failed'
        player = coffee_idle.IdlePlayer()
        player.ending = 'reward'
        task = NS(ocr=shop.ocr)
        with patch.object(coffee_idle, 'read_region_words', shop.read):
            for _ in range(3):
                self.assertEqual(player.step(shop.frame(), task, shop.hit), {'page': 'unknown'})
            shop.covered_page = None
            state = player.step(shop.frame(), task, shop.hit)
            self.assertEqual(state['click'], (708, 991))
            player.after_click(state, task)
            self.assertNotIn('click', player.step(shop.frame(), task, shop.hit))

    def test_exit_once_and_restart_from_list(self):
        shop = FailedShop({1})
        self.assertIn('已核验领取 1/15', shop.run(idle=True))
        self.assertEqual(shop.started, [6, 6])
        self.assertEqual([p for page, p in shop.clicks if page == 'failed'], [(708, 991)])
        self.assertEqual(shop.claimed, [20])

    def test_two_failed_rounds_stop_without_claim(self):
        shop = FailedShop({1, 2})
        result = coffee_result(shop.run(idle=True))
        self.assertEqual(result.kind, Kind.STOPPED)
        self.assertIn('连续两次营业失败', result.reason)
        self.assertIn('「退出」', result.suggestion())
        self.assertEqual((shop.started, shop.claimed, shop.energy), ([6, 6], [], 20))
        self.assertEqual([p for page, p in shop.clicks if page == 'failed'], [(708, 991)])

    def test_success_breaks_the_streak(self):
        shop = FailedShop({1, 3})
        shop.energy = 40
        self.assertIn('已核验领取 2/15', shop.run(idle=True))
        self.assertEqual(shop.started, [6] * 4)
        self.assertEqual(shop.claimed, [20, 20])

    def test_after_confirm_needs_title_and_both_buttons(self):
        shop = FailedShop(set())
        shop.page = 'failed'
        player = coffee_idle.IdlePlayer()
        player.ending = 'reward'
        task = NS(ocr=shop.ocr)
        words = shop.words()
        with patch.object(coffee_idle, 'read_region_words', shop.read):
            for i in range(len(words)):
                with patch.object(shop, 'words', lambda: words[:i] + words[i+1:]):
                    self.assertNotIn('click', player.step(shop.frame(), task, shop.hit))
            self.assertNotIn('click', coffee.Player().step(shop.frame(), task, shop.hit))
            state = player.step(shop.frame(), task, shop.hit)
            self.assertEqual(state['click'], (708, 991))
            player.after_click(state, task)
            self.assertEqual(player.step(shop.frame(), task, shop.hit)['page'], 'transition')


class CoffeeFirstClearTest(unittest.TestCase):
    def test_only_a_round_seen_from_the_kitchen_counts_as_played(self):
        """看到制作画面再到结算页，才算本轮打完。启动时就停在结算页的，不算。"""
        for page, played in (('list', True), ('making', True), ('first', False), ('full', False)):
            shop = Shop(stage=6, page=page)
            if page == 'making':
                shop.go('first')
            with self.subTest(page):
                shop.run()
                self.assertIs(shop.played, played)

    def test_back_on_the_list_the_last_round_no_longer_counts(self):
        shop, player, seen = Shop(stage=6, page='making'), coffee.Player(), []
        task = NS(ocr=shop.ocr, config={})
        with (patch.object(coffee, 'read_region_words', shop.read), patch.object(coffee_business, '_read', shop.read),
              patch.object(coffee_reward, '_read', shop.read)):
            for shop.page in ('making', 'first', 'gift', 'list', 'first'):
                player.step(shop.frame(), task, shop.hit)
                seen.append(player.played)
        self.assertEqual(seen, [True, True, True, False, False])

    def test_first_run_goes_through_every_level_and_claims_nothing(self):
        """实机：入门指南第一次拿满后停在「跳过」「领取奖励」，下一页是「退出」「重新挑战」，两页都没认出来。"""
        shop = Shop()
        self.assertIn('已到末关「理论与实践」结算，未领奖', shop.run())
        self.assertEqual((shop.claimed, shop.energy), ([], 265))
        self.assertEqual(shop.clicks, [('list', (1667, 932)), ('first', (705, 989)), ('gift', (705, 989))]*6
                         + [('list', (1667, 932))])

    def test_cleared_levels_go_through_and_claim_nothing(self):
        shop = Shop(cleared=True)
        self.assertIn('已到末关「理论与实践」结算，未领奖', shop.run())
        self.assertEqual((shop.claimed, shop.energy), ([], 265))
        self.assertEqual([at for page, at in shop.clicks if page == 'full'], [(618, 990)]*6)

    def test_neither_page_ever_offers_the_claim_without_the_setting(self):
        for stage in range(len(STAGES)):
            for cleared in (False, True):
                for config in ({}, {'通关后进入下一关': False}, {'当前关为末关': True, '末关额外次数': 2}):
                    shop = Shop(stage, cleared)
                    shop.run(**config)
                    self.assertEqual((shop.claimed, shop.energy), ([], 265), (stage, cleared, config))
                    self.assertTrue(all(at[0] < 1000 for page, at in shop.clicks if page in ('first', 'full')))

    def test_first_clear_page_needs_both_buttons(self):
        shop = Shop(page='gift')
        player = coffee.Player()
        player.campaign_level, player.next_level, player.campaign_won = 0, 1, True
        task = NS(config={'通关后进入下一关': True, '领取次数': 0}, ocr=Mock())
        words, pictures = shop.words(), shop.pictures()
        with patch.object(coffee, 'read_region_words', shop.read):
            self.assertEqual(player.step(shop.frame(), task, shop.hit)['click'], (705, 989))
            for wrong in ({'words': words[:-1]}, {'words': words[:-2]+words[-1:]},
                          {'words': words[:-2]+[(705, 989, '跳过'), words[-1]]},
                          {'pictures': {k: v for k, v in pictures.items() if k != 'again'}},
                          {'pictures': {k: v for k, v in pictures.items() if k != 'exit'}}):
                with patch.multiple(shop, **{k: lambda v=v: v for k, v in wrong.items()}):
                    self.assertEqual(player.step(shop.frame(), task, shop.hit), {'page': 'transition'}, wrong)

    def test_started_on_the_first_clear_page_says_so_at_once(self):
        shop = Shop(page='gift')
        self.assertIn('当前停在结算页', shop.run())
        self.assertLess(shop.now, 3)
        self.assertEqual(shop.clicks, [])


class CoffeeJoinedTest(unittest.TestCase):
    """从制作中接手。画面上没有关名，回到列表时选中的又是最后一个解锁的关，只能靠价格和星数认。"""
    FINAL = '已到末关「理论与实践」结算，未领奖'

    def join(self, stage, unlocked=None, **settings):
        shop = Shop(stage, page='making')
        shop.unlocked = stage if unlocked is None else unlocked
        shop.arrive_at_result()
        said = shop.run(**settings)
        self.assertEqual((shop.claimed, shop.energy), ([], 265), said)
        return shop, said

    def test_goes_on_to_the_next_level_from_every_level(self):
        last = len(STAGES)-1
        for stage in range(last):
            with self.subTest('第一次打', stage=stage):
                shop, said = self.join(stage)
                self.assertEqual((said, shop.started), (self.FINAL, list(range(stage+1, last+1))))
        # 都打过的，同价的后一关不再重打；还没打过的一关也不跳过。
        for stage, unlocked, started in ((0, last, [2, 3, 4, 5, 6]), (3, last, [4, 5, 6]), (5, last, [6]),
                                         (2, 3, [3, 4, 5, 6]), (2, 4, [4, 5, 6]), (4, 5, [5, 6])):
            with self.subTest('以前打过', stage=stage, unlocked=unlocked):
                shop, said = self.join(stage, unlocked)
                self.assertEqual((said, shop.started), (self.FINAL, started))
        # 2K 画面上单独一个「6」有时读不出来，奖励数量 6000 读得出来。
        with patch.object(Shop, 'words', lambda self, words=Shop.words: [w for w in words(self) if w[2] != str(self.cost)]):
            shop, said = self.join(2)
        self.assertEqual((said, shop.started), (self.FINAL, [3, 4, 5, 6]))

    def test_the_final_level_stays_on_its_result_page(self):
        shop, said = self.join(len(STAGES)-1)
        self.assertEqual((said, shop.clicks), (self.FINAL, []))
        shop = Shop(len(STAGES)-1, cleared=True)        # 从列表开始打末关也一样
        self.assertEqual((shop.run(), shop.started), (self.FINAL, [6]))

    def test_stops_where_the_next_level_is_not_certain(self):
        with patch.dict(END, {'stars': (0, 0)}):
            shop, said = self.join(2)
        self.assertEqual((said, shop.clicks), ('未确认本关通关，不自动进入下一关', []))
        self.assertGreaterEqual(shop.now, 5.0)
        with patch(__name__+'.COSTS', (5,)*7):
            shop, said = self.join(2)
        self.assertEqual((said, shop.clicks), ('到达结算页，未领取。本轮核验消耗 0 点空闲行程', []))
        for off in ({'通关后进入下一关': False}, {'当前关为末关': True}):
            with self.subTest(off):
                self.assertEqual(self.join(2, **off)[0].clicks, [])

    def test_waits_for_stars_animation_then_continues_without_duplicate_click(self):
        """标题先出、星星动画滞后几帧出现时，不立刻放弃，也不重复点击。"""
        shop = Shop(4, cleared=True, page='list')
        stars_misses = [2]
        orig_hit = shop.hit

        def delayed_stars(name, *args, **kwargs):
            if name == 'sp_auto_coffee_stars' and shop.page == 'full' and shop.stage == 4 and stars_misses[0] > 0:
                stars_misses[0] -= 1
                return None
            return orig_hit(name, *args, **kwargs)

        shop.hit = delayed_stars
        said = shop.run()
        self.assertEqual(said, self.FINAL)
        self.assertEqual(shop.started, [4, 5, 6])
        self.assertEqual(sum(1 for page, _ in shop.clicks if page == 'full'), 2)

    def test_stars_wait_does_not_extend_on_frame_flicker(self):
        """等星星动画期间夹杂黑屏闪烁，同一步骤仍共用 5 秒截止时间。"""
        player = coffee.Player()
        player.campaign_level = 2
        player.campaign_played = True
        player.next_was_locked = False
        now = [100.0]
        frame = np.zeros((1080, 1920, 3), np.uint8)
        task = NS(config={'通关后进入下一关': True, '领取次数': 0, '当前关为末关': False})

        def hit_no_stars(name, *args, **kwargs):
            return (959, 202) if name == 'coffee_complete' else None

        with patch.object(coffee, 'monotonic', lambda: now[0]):
            self.assertEqual(player.step(frame, task, hit_no_stars), {'page': 'transition'})
            now[0] = 102.0
            self.assertEqual(player.step(frame, task, lambda *a, **k: None), {'page': 'unknown'})
            now[0] = 104.5
            self.assertEqual(player.step(frame, task, hit_no_stars), {'page': 'transition'})
            now[0] = 105.0
            self.assertEqual(player.step(frame, task, hit_no_stars),
                             {'page': 'stuck', 'label': '未确认本关通关，不自动进入下一关'})

    def test_stars_wait_does_not_reset_on_single_frame_stars_flicker(self):
        """单帧亮起星星（无论是否读到跳过按钮）不重置 5 秒截止时间；真正进入下一步后才重置。"""
        player = coffee.Player()
        player.campaign_level = 2
        player.campaign_played = True
        player.next_was_locked = False
        now = [100.0]
        frame = np.zeros((1080, 1920, 3), np.uint8)
        task = NS(config={'通关后进入下一关': True, '领取次数': 0, '当前关为末关': False}, ocr=Mock())

        def hit_no_stars(name, *args, **kwargs):
            return (959, 202) if name == 'coffee_complete' else None

        def hit_stars_only(name, *args, **kwargs):
            return {'coffee_complete': (959, 202), 'coffee_stars': (1046, 248)}.get(name)

        def hit_stars_with_skip(name, *args, **kwargs):
            return {'coffee_complete': (959, 202), 'coffee_stars': (1046, 248), 'coffee_skip': (618, 990)}.get(name)

        with patch.object(coffee, 'monotonic', lambda: now[0]), \
             patch.object(coffee, 'read_region_words', return_value=('跳过并退出',)):
            self.assertEqual(player.step(frame, task, hit_no_stars), {'page': 'transition'})
            now[0] = 102.0
            self.assertEqual(player.step(frame, task, hit_stars_only), {'page': 'transition'})
            now[0] = 103.0
            self.assertEqual(player.step(frame, task, hit_no_stars), {'page': 'transition'})
            now[0] = 104.5
            exiting = player.step(frame, task, hit_stars_with_skip)
            self.assertEqual(exiting['page'], 'campaign_exit')
            now[0] = 105.0
            self.assertEqual(player.step(frame, task, hit_no_stars),
                             {'page': 'stuck', 'label': '未确认本关通关，不自动进入下一关'})
            # 真正点击进入下一步后，下一关重新获得完整 5 秒窗口。
            player.after_click(exiting, task)
            player.after_click({'page': 'list', 'level': 3, 'next_locked': False}, task)
            player.campaign_played = True
            now[0] = 110.0
            self.assertEqual(player.step(frame, task, hit_no_stars), {'page': 'transition'})
            now[0] = 114.5
            self.assertEqual(player.step(frame, task, hit_no_stars), {'page': 'transition'})
            now[0] = 115.0
            self.assertEqual(player.step(frame, task, hit_no_stars),
                             {'page': 'stuck', 'label': '未确认本关通关，不自动进入下一关'})

    def test_alternating_stars_flicker_stops_within_limit_in_run_activity(self):
        """结算页星星隔帧闪烁时，run_activity 不会点击也不会突破 5 秒上限。"""
        shop = Shop(2, cleared=True, page='making')
        shop.arrive_at_result()
        orig_hit = shop.hit
        checks = [0]

        def flicker_stars(name, *args, **kwargs):
            if name == 'sp_auto_coffee_stars' and shop.page == 'full':
                checks[0] += 1
                if checks[0] % 2 == 1:
                    return None
            return orig_hit(name, *args, **kwargs)

        shop.hit = flicker_stars
        said = shop.run()
        self.assertEqual(said, '未确认本关通关，不自动进入下一关')
        self.assertEqual(shop.clicks, [])
        self.assertLess(shop.now, 7.0)


class HomeShop(Shop):
    """咖啡已经打完，停在首通结算页。取帧、等待、重试和点击前复核走真实的退回大世界。"""
    SKIP, CLOSE, LEAVE = ('first', (705, 989)), ('list', go_home.CORNER), ('leaving', (1131, 640))
    WAY = [SKIP, ('gift', (705, 989)), CLOSE, LEAVE]

    def __init__(self, page='first'):
        super().__init__(len(STAGES)-1, page=page)
        self.window = NS(hwnd=1, visible_monitors=[])
        self.native = NS(hwnd_window=self.window, target=1, size=(1920, 1080), point=None, check=lambda: None,
                         _check_binding=lambda: None, click_client=self.press)
        self.executor = NS(method=NS(hwnd_window=self.window), feature_set=Mock(feature_dict={}), check_enabled=Mock(),
                           _last_frame_time=0, interaction=NS(foreground_input=lambda: self.native))
        self.task = NS(executor=self.executor, next_frame=self.next_frame, sleep=self.sleep, ocr=self.ocr, info_set=Mock(),
                       main_page=lambda *_: go_home.HOME if self.page == 'gone' else None)
        self.hover = self.swallowed = self.box_until = self.blank = 0     # blank：接下来几张漏认
        self.dark = False
        self.blind = []     # 报错框还盖着就点出去的

    def sleep(self, seconds):
        self.now += seconds

    def next_frame(self):
        self.now += .05
        self.executor._last_frame_time += 1
        if self.then and self.now > self.at:
            self.arrive()
        self.covered_page = self.page if self.now < self.box_until else None
        self.dark = self.blank > 0
        self.blank -= self.dark
        return self.frame()

    def hit(self, *args, **kwargs):
        return None if self.dark else super().hit(*args, **kwargs)

    def words(self):
        return [] if self.dark else super().words()

    def press(self, name, point, check, *, once=None):
        """与真实驱动相同：先检查，鼠标移到位后带着 point 再检查一次，最后才按下。"""
        self.native.point = None
        check()
        if self.hover:
            hover, self.hover = self.hover, None
            hover()
        self.native.point = point
        try:
            check()
        finally:
            self.native.point = None
        with once or contextlib.nullcontext():
            if self.now < self.box_until:
                self.blind.append((self.page, point))
            if (self.page, point) == self.CLOSE:
                self.clicks.append(self.CLOSE)
                self.go('leaving')
            elif self.swallowed:
                self.swallowed -= 1
                self.clicks.append((self.page, point))
            else:
                self.click(name, point, lambda: None)

    def patched(self):
        def boxes(frame, task, *box):
            x, y, r, b = box
            return [(text, (px, py), None) for px, py, text in self.words() if x <= px <= r and y <= py <= b]

        def text(frame, task, box):
            return '咖啡工坊' if self.page == 'list' and box == go_home.HEADER else ''.join(self.read(frame, task, *box))

        stack = contextlib.ExitStack()
        for target in (patch('src.daily_flow.page_run.monotonic', lambda: self.now),
                       patch('src.daily_flow.template_match.unique_hit', lambda frame, fs, spec, threshold=.92: self.hit(
                           spec.name, *(v*s for v, s in zip(spec.region, (1920, 1080, 1920, 1080))), threshold)),
                       patch.object(coffee, 'read_region_words', self.read), patch.object(coffee_business, '_read', self.read),
                       patch.object(go_home, '_button', lambda frame: 'close' if self.page == 'list' else None),
                       patch.object(go_home, '_ocr_boxes', boxes), patch.object(go_home, '_text', text)):
            stack.enter_context(target)
        return stack

    def home(self, skip_coffee=True, leave=True):
        with self.patched():
            try:
                go_home.HomeRun(self.task, self.native, NS(assert_valid=Mock()), NS(assert_clear=Mock()), leave,
                                skip_coffee=skip_coffee).run()
            except RuntimeError as error:
                return str(error)
        return self.page


class FirstClearHomeTest(unittest.TestCase):
    """一键日常里免费咖啡打完后停在首通页，退回大世界接着做下一项（#805）。"""
    def setUp(self):
        INTERRUPTIONS.clear()
        self.addCleanup(INTERRUPTIONS.clear)

    def daily(self, shop, *, kind=Kind.FINISHED, claims=0, locks=(), played=True):
        """按一键日常的顺序跑咖啡和自动悬赏，中间走真实的退回大世界。返回（跑过的任务，能否交还给日常，报告）。"""
        seen = []

        def extra(name, kind, **values):
            def run(task):
                seen.append(name)
                task.coffee_played |= played
                task.outcome = Failure('任务', '', kind, '原因')
            return type(name, (), dict(outcome=None, within=None, run=run, **values))()

        shop.executor.onetime_tasks = [extra('CoffeeTask', kind, will_claim=claims > 0), extra('BountyTask', Kind.FINISHED)]
        daily = shop.task
        daily.check_runtime, daily.checkpoint_journal = Mock(), Mock(daily_active=False)
        report = DailyReport.create().finish('completed')
        began = iter((go_home.HOME,)*2)     # 开始前已在大世界，打完才停在首通页
        daily.main_page = lambda *_: next(began, None) or (go_home.HOME if shop.page == 'gone' else None)
        with shop.patched():
            done = extras.run(daily, report, ['咖啡工坊', '自动悬赏'], active_locks=dict.fromkeys(locks, NS(title='记录')))
        self.assertEqual((shop.claimed, shop.blind, shop.window.visible_monitors), ([], [], []))
        self.assertEqual(report.modules[0].returned_home, done)
        return seen, done, report

    def test_later_daily_tasks_still_run_after_a_miss_or_a_swallowed_click(self):
        """咖啡停在首通页，漏认一张或「跳过」被吞，只重看和补点，不停掉整轮。"""
        for name, trouble, clicks in (
                ('顺利', {}, HomeShop.WAY), ('开头漏认一张', dict(blank=1), HomeShop.WAY),
                ('点前漏认一张', dict(hover='blank'), HomeShop.WAY), ('第一次被吞', dict(swallowed=1), [HomeShop.SKIP, *HomeShop.WAY]),
                ('报错框盖了 3 秒', dict(box_until=3), HomeShop.WAY)):
            shop = HomeShop()
            for key, value in trouble.items():
                setattr(shop, key, (lambda: setattr(shop, 'blank', 1)) if value == 'blank' else value)
            with self.subTest(name):
                seen, done, _ = self.daily(shop)
                self.assertEqual((seen, done, shop.clicks), (['CoffeeTask', 'BountyTask'], True, clicks))

    def test_coffee_that_did_not_end_well_does_not_hold_up_later_tasks(self):
        """设了不领奖就没有奖励可丢。设了领奖又没正常结束的，结算页仍留给用户。"""
        for name, page, case, goes_on in (
                ('不领奖，没认清', 'first', dict(kind=Kind.STOPPED), True), ('不领奖，没认清，三个按钮', 'full', dict(kind=Kind.STOPPED), True),
                ('不领奖，别的项目待核', 'first', dict(locks=['estate']), True),
                ('要领奖，额度不够，正常结束', 'first', dict(claims=1), True),
                ('要领奖，没认清', 'first', dict(claims=1, kind=Kind.NOT_SUBMITTED), False),
                ('要领奖，没认清，三个按钮', 'full', dict(claims=1, kind=Kind.NOT_SUBMITTED), False)):
            shop = HomeShop(page)
            with self.subTest(name):
                seen, done, report = self.daily(shop, **case)
                self.assertEqual((seen, done), (['CoffeeTask', 'BountyTask'] if goes_on else ['CoffeeTask'], goes_on))
                self.assertEqual(shop.page, 'gone' if goes_on else page)
                self.assertEqual(report.modules[1].status, ModuleStatus.COMPLETED if goes_on else ModuleStatus.PENDING)

    def test_old_settlement_is_left_alone_when_coffee_never_got_going(self):
        """咖啡没开始就停了，眼前却是上次遗留的首通页：不管设没设领奖，都不替玩家点「跳过」。"""
        for case in (dict(kind=Kind.UNRECOGNIZED), dict(kind=Kind.NOT_RUN), dict(kind=Kind.STOPPED, locks=['estate']),
                     dict(kind=Kind.FINISHED), dict(kind=Kind.FINISHED, claims=1)):
            shop = HomeShop()
            with self.subTest(case):
                seen, done, _ = self.daily(shop, played=False, **case)
                self.assertEqual((seen, done, shop.page, shop.clicks), (['CoffeeTask'], False, 'first', []))

    def test_evidence_of_last_time_does_not_carry_over(self):
        """上一轮打完过，这一轮没开始：旧的证据不算数。"""
        class CoffeeTask:
            outcome, coffee_played = None, True

            def run(self):
                self.outcome = Failure('任务', '', Kind.NOT_RUN, '原因')
        task = CoffeeTask()
        extras.run_one(NS(executor=NS(onetime_tasks=[task])), '咖啡工坊')
        self.assertIs(task.coffee_played, False)

    def test_pages_without_permission_or_not_first_clear_are_left_alone(self):
        for page, allowed in (('first', dict(skip_coffee=False)), ('first', dict(leave=False)), ('making', {})):
            shop = HomeShop(page)
            with self.subTest(page=page, **allowed):
                self.assertEqual(shop.home(**allowed), '没有认出能退回大世界的画面')
                self.assertEqual(shop.clicks, [])

    def test_each_mark_of_the_first_clear_page_is_needed(self):
        words, pictures = HomeShop().words(), HomeShop().pictures()
        for wrong in ({'pictures': {k: v for k, v in pictures.items() if k != 'complete'}},
                      {'pictures': {k: v for k, v in pictures.items() if k != 'claim'}},
                      {'pictures': {**pictures, 'claim': (1298, 988)}},
                      {'words': [w for w in words if w[2] != '跳过']},
                      {'words': [(x, y, '跳过并退出' if text == '跳过' else text) for x, y, text in words]}):
            shop = HomeShop()
            with self.subTest(wrong), patch.multiple(shop, **{k: lambda v=v: v for k, v in wrong.items()}):
                self.assertEqual(shop.home(), '没有认出能退回大世界的画面')
                self.assertEqual(shop.clicks, [])

    def test_error_box_over_the_page_waits_without_a_click(self):
        """白色报错框盖着时，底下的标题和按钮还看得见。"""
        for box, clicks, end in ((3, HomeShop.WAY, 'gone'), (1000, [], '没有认出能退回大世界的画面')):
            shop = HomeShop()
            shop.box_until = box
            with self.subTest(box=box):
                self.assertEqual(shop.home(), end)
                self.assertEqual((shop.clicks, shop.blind), (clicks, []))

    def test_page_changed_while_hovering_is_read_again_before_the_click(self):
        shop = HomeShop()
        shop.hover = lambda: setattr(shop, 'box_until', shop.now+2)
        self.assertEqual(shop.home(), 'gone')
        self.assertEqual((shop.clicks, shop.blind), (shop.WAY, []))
        # 鼠标移到位时已换成三个按钮的结算页：「跳过」的位置不再点，改按新页面上的「跳过并退出」。
        shop = HomeShop()
        shop.hover = lambda: setattr(shop, 'page', 'full')
        self.assertEqual(shop.home(), 'gone')
        self.assertEqual((shop.clicks[0], shop.claimed), (('full', (618, 990)), []))
        # 换成了认不出的页面：不点，照旧停。
        shop = HomeShop()
        shop.hover = lambda: setattr(shop, 'page', 'making')
        self.assertEqual((shop.home(), shop.clicks), ('没有退回大世界', []))

    def test_f10_while_hovering_stops_at_once(self):
        def f10():
            raise hard_stop('已按 F10 停止')
        shop = HomeShop()
        shop.hover = lambda: setattr(shop.native, 'check', f10)
        self.assertEqual((shop.home(), shop.clicks), ('已按 F10 停止', []))
        self.assertLess(shop.now, 1)

    def test_two_lookalikes_in_one_frame_are_read_again(self):
        """一张画面里认出两处时不点也不停，换新画面重看。模板坏了则照实报出来。"""
        for error, end, clicks in (('视觉目标存在多个匹配', 'gone', HomeShop.WAY), ('无效视觉模板', '无效视觉模板', [])):
            shop, raised = HomeShop(), [RuntimeError(error)]
            hit = shop.hit

            def once(name, *args, **kwargs):
                if raised and name == 'sp_auto_coffee_claim':
                    raise raised.pop()
                return hit(name, *args, **kwargs)
            shop.hit = once
            with self.subTest(error):
                self.assertEqual((shop.home(), shop.clicks), (end, clicks))

    def test_blocked_window_has_not_used_up_the_click(self):
        def blocked():
            raise WindowTemporarilyBlocked('窗口不在前台')
        shop = HomeShop()
        shop.hover = blocked
        self.assertEqual(shop.home(), 'gone')
        self.assertEqual((shop.clicks, shop.claimed), (shop.WAY, []))

    def test_swallowed_click_is_sent_again_three_times_at_most(self):
        for swallowed, clicks, end in ((2, [HomeShop.SKIP]*2+HomeShop.WAY, 'gone'), (9, [HomeShop.SKIP]*3, '没有退回大世界')):
            shop = HomeShop()
            shop.swallowed = swallowed
            with self.subTest(swallowed=swallowed):
                self.assertEqual(shop.home(), end)
                self.assertEqual((shop.clicks, shop.claimed), (clicks, []))


class CoffeePriceTest(unittest.TestCase):
    def test_every_price_is_read_claimed_and_counted(self):
        for stage in (0, 2, 4, 6):
            for cleared in (False, True):
                shop = Shop(stage, cleared)
                cost = shop.cost
                self.assertEqual(shop.run(**{'领取次数': 2}),
                                 f'已核验领取 2/2，消耗 {2*cost} 点空闲行程，末笔道具 {cost*1000}')
                self.assertEqual((shop.claimed, shop.energy, shop.pending), ([cost]*2, 265-2*cost, False))

    def test_price_and_prize_must_belong_together(self):
        shop = Shop()
        shop.amount = 20000    # 标价 4，奖励却读成 20000
        self.assertIn('奖励数量', shop.run(**{'领取次数': 1}))
        self.assertEqual((shop.claimed, shop.pending), ([], False))

    def test_unknown_price_or_too_little_left_is_not_claimed(self):
        with patch(__name__+'.COSTS', (5,)*7):
            shop = Shop()
            self.assertIn('领取价格', shop.run(**{'领取次数': 1}))
            self.assertEqual(shop.claimed, [])
        shop = Shop(2)
        shop.energy = 5
        self.assertIn('空闲行程不足 6', shop.run(**{'领取次数': 1}))
        self.assertEqual(shop.claimed, [])

    def test_idle_clear_leaves_through_the_first_clear_pages(self):
        for cleared, energy, clicks in (
                (True, 19, [('full', (618, 990))]),
                (False, 19, [('first', (705, 989)), ('gift', (705, 989))]),
                (False, 20, [('first', (1213, 988)), ('paid', (705, 989))])):
            shop = Shop(6, cleared, page='making')
            shop.energy, claims = energy, int(energy == 20)
            shop.go('full' if cleared else 'first')
            self.assertEqual(shop.run(idle=True), f'已核验领取 {claims}/15，消耗 {20*claims} 点空闲行程；'
                                                  f'剩余 {energy-20*claims}/300，已点击「退出」')
            self.assertEqual(shop.clicks, [*clicks, ('leaving', (1131, 640))])
            self.assertEqual((shop.claimed, shop.pending), ([20]*claims, False))

    def test_error_box_blocks_first_gift_exit_after_skip(self):
        shop = Shop(6, page='making')
        shop.energy = 19
        shop.go('first')
        shop.covered_page = 'gift'
        status = shop.run(idle=True)
        self.assertEqual(shop.clicks, [('first', (705, 989))])
        self.assertIn('未确认营业列表', status)

    def test_idle_clear_shows_the_same_cap_after_payment_or_skip(self):
        for balance in (19, 20):
            shop = Shop(6, False, page='making')
            shop.cap, shop.energy = 350, balance
            shop.go('first')
            self.assertIn(f'剩余 {balance % 20}/350，已点击「退出」', shop.run(idle=True))
            self.assertEqual(len(shop.claimed), balance // 20)

    def test_idle_clear_still_only_takes_twenty(self):
        """速清空闲行程写明每次消耗 20 点：停在别的关时启动，不按那一关的价格领。"""
        shop = Shop(2, cleared=True, page='making')
        shop.go('full')
        self.assertIn('奖励或行程未确认（领取价格），已核验领取 0/15', shop.run(idle=True))
        self.assertEqual((shop.claimed, shop.pending), ([], False))

    def test_receipt_must_match_this_price(self):
        ready = coffee_reward.Reward('ready', 260, 300, 6, (1298, 988), 0)
        paid = coffee_reward.Reward('paid', 254, 300, 0, None, 6000)
        self.assertTrue(coffee_reward.verified(ready, paid))
        for wrong in ((240, 6000), (256, 4000), (254, 4000), (254, 20000)):
            self.assertFalse(coffee_reward.verified(ready, coffee_reward.Reward('paid', wrong[0], 300, 0, None, wrong[1])))


if __name__ == '__main__':
    unittest.main()
