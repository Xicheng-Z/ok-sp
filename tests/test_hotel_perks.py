"""合成旅馆大厅和会平移的特权树。用实际旅馆入口、识别、点击前复核和操作回执。"""
from math import dist
from types import SimpleNamespace as NS
from unittest.mock import patch

import cv2
import numpy as np

from src.daily_flow import extras
from src.daily_flow.contracts import ModuleStatus
from src.daily_flow.journal import ActionJournal, list_pending_records
from src.daily_flow.modules import hotel, hotel_entry, hotel_free, hotel_perks as perks
from tests.test_stop_outcome import RunCase

GOLD, YELLOW, RED = (165, 220, 242), (140, 235, 255), (35, 70, 235)
PALE = (213, 248, 251)  # 鼠标停在叉号上时的颜色
SLIDE = (532, 258, 110, 46, 3)  # 打开后整棵树从右边滑进来，每次读图时离最终位置多远
LEVEL = (1080, 981)
EXIT = hotel.hotel_special.SUMMARY_EXIT[1]
BONUS = '暴击伤害提升10%。'
CARDS = '解锁更多的本赛季限定礼宾卡。'


def ring(frame, point):
    cv2.circle(frame, point, 55, (40, 40, 40), -1)
    cv2.circle(frame, point, 56, YELLOW, 5)


class PerkTests(RunCase):
    def setUp(self):
        super().setUp()
        self.task = self.make('HotelTask', 领取旅馆免费奖励=False)
        self.task.sleep = lambda n: None
        self.task.ocr = lambda **kw: []
        self.task.next_frame = self.read
        self.native = NS(point=None, click_client=self.click, check=self.check, size=(1920, 1080),
                         target=7, hwnd_window=self.window)
        self.bind(self.task, self.native, NS(method=NS(hwnd_window=self.window), feature_set=None,
                                             check_enabled=lambda **kw: None))
        self.here, self.mode, self.stop = '大厅', '', ''
        self.dot, self.stamps, self.price, self.selected = True, 95, '50', None
        self.nodes = {'逾期清算': (0, BONUS)}
        self.done, self.actions, self.slide = [], [], []
        self.frames = 0
        self.weekly, self.weekly_dot = '', False
        for module in (hotel_entry, hotel_free, perks):
            self.enterContext(patch.object(module, '_text', self.text))
        self.enterContext(patch.object(hotel.hotel_fight, 'RoomPlayer', lambda boss: NS(clock=False, step=lambda *a: {'page': ''})))
        self.run_home = hotel.go_home.HomeRun.run
        self.home = self.enterContext(patch.object(hotel.go_home.HomeRun, 'run'))
        self.mode_check = self.enterContext(patch.object(hotel.battle_mode, 'ensure_simple'))
        self.enterContext(patch.object(hotel.hotel_roster, 'roster_action', lambda *a, **kw: None))
        self.enterContext(patch.object(hotel, 'CharacterRecognizer', lambda: None))
        self.enterContext(patch.object(hotel.hotel_special, 'summary_exit',
                                       lambda *a: hotel.hotel_special.SUMMARY_EXIT if self.here == '结算' else None))

    def text(self, frame, task, box):
        if self.here == '大厅':
            if box == (78, 331, 195, 358):
                return self.weekly() if callable(self.weekly) else self.weekly
            return {hotel_free.HEADER: '希尔伯特旅馆', (74, 189, 182, 225): '会员特权',
                    (72, 285, 235, 356): '每周报酬', (1115, 947, 1350, 1011): '辉煌岁月层级'}.get(box, '')
        if self.here == '登记':
            return {hotel_free.HEADER: '希尔伯特旅馆辉煌岁月层级', (1430, 97, 1650, 138): '辉煌岁月层级',
                    (1539, 953, 1742, 1026): '登记入住'}.get(box, '')
        if self.here != '特权':
            return ''
        if box == (101, 28, 230, 81):
            return '会员特权'
        if not self.selected:
            return ''
        done = self.selected in self.done
        if (box, self.mode) in ((perks.BUTTON, '按钮不明'), (perks.TAG, '标签不明'), (perks.EFFECT, '效果不明'),
                               (perks.NAME, '名称不明'), (perks.BALANCE, '余额不明')):
            return ''
        return {perks.NAME: self.selected, perks.EFFECT: self.nodes[self.selected][1],
                perks.BALANCE: str(self.stamps), perks.PRICE: self.price,
                perks.TAG: '已激活' if done else '可激活', perks.BUTTON: '已激活' if done else '激活'}.get(box, '')

    def positions(self):
        x = 690-self.nodes[self.selected][0] if self.selected else 960+(self.slide[0] if self.slide else 0)
        return {name: (x+offset, 540) for name, (offset, _) in self.nodes.items() if name not in self.done}

    def read(self):
        self.frames += 1
        self.assertLess(self.frames, 700)
        f = np.zeros((1080, 1920, 3), np.uint8)
        if self.here == '大厅':
            f[50:65, 120:260] = 210
            if self.weekly_dot:
                cv2.circle(f, (181, 291), 7, RED, -1)
            cv2.circle(f, (154, 396), 7, RED, -1)
            if self.dot:
                cv2.circle(f, (181, 187), 7, RED, -1)
        if self.here == '登记':
            f[47:56, 1832:1842] = f[63:72, 1862:1870] = f[76:80, 1831:1859] = GOLD
        if self.here == '特权':
            f[:] = 205
            f[30:68, 1640:1680] = RED
            for point in self.positions().values():
                if not (self.mode == '黄圈闪' and self.frames % 3 == 0):
                    ring(f, point)
            if self.selected:
                f[80:, 1375:] = 30
                ring(f, (1436, 199))  # 面板里的图标也有黄圈
                if self.selected not in self.done and self.mode != '暗按钮':
                    f[960:1010, 1440:1810] = GOLD
                f[916:940, 1618:1640] = RED
                f[922:937, 1645:1668] = RED if self.mode == '红字' else (245, 245, 245)
        if self.here in ('大厅', '特权'):
            y = 60 if self.here == '大厅' else 50
            for i in (-11, 3):
                for j in (-11, 3):
                    f[y+i:y+i+8, 1845+j:1853+j] = PALE if self.native.point == perks.CLOSE else GOLD
        if self.slide:
            self.slide.pop(0)
        return f

    def check(self):
        if self.stop:
            raise RuntimeError(self.stop)

    def click(self, label, point, check):
        self.native.point = None
        check()
        self.native.point = point
        if point == perks.ACTIVATE:
            self.assertTrue(self.journal.for_module(perks.KIND).has_pending())
            if self.mode in ('手动接管', 'F10'):
                self.stop = self.mode
            if self.mode == '变价':
                self.price = '60'
        check()
        self.actions.append(point)
        if point == perks.ENTRY:
            self.assertEqual(self.here, '大厅')
            self.assertTrue(self.dot)
            if self.mode == '未知窗口':
                self.here = '未知'
            elif self.mode != '没打开':
                self.here, self.slide = '特权', list(SLIDE)
        elif point == hotel_free.CORNER:
            self.assertEqual(self.here, '登记')
            self.here = '大厅'
        elif point == perks.CLOSE:
            self.assertEqual(self.here, '特权')
            if self.mode == '叉号没反应' and self.actions.count(perks.CLOSE) < 2:
                return
            self.dot = bool(self.positions())
            self.here, self.selected = '大厅', None
        elif point == LEVEL:
            self.assertEqual(self.here, '大厅')
            self.here = '结算'
        elif point == EXIT:
            self.here, self.dot = '登记' if self.mode == '退到登记页' else '大厅', True
            self.stamps += 50
            self.done.clear()
        elif point == perks.ACTIVATE:
            if self.mode != '无反应':
                self.stamps -= 49 if self.mode == '少扣' else 50
                if self.mode != '只扣款':
                    self.done.append(self.selected)
                    if self.mode == '不断解锁':
                        self.nodes[str(len(self.done))] = (200*len(self.done), BONUS)
        else:
            self.assertEqual(self.here, '特权')
            self.selected, = [name for name, pos in self.positions().items() if dist(pos, point) < 3]

    def play(self, rounds=1):
        self.task.config['刷取次数'] = rounds
        with self.leases.acquire() as lease:
            self.task.run_flow(self.native, lease, self.journal)
        self.assertEqual(self.actions.count(LEVEL), rounds)

    def test_no_dot_ignores_points_and_returns_next_round(self):
        self.dot = False
        self.play(2)
        self.assertEqual(self.actions, [LEVEL, EXIT, perks.ENTRY, perks.CENTER, perks.ACTIVATE, perks.CLOSE, LEVEL, EXIT])

    def finish_weekly_at_home(self):
        self.task.main_page = lambda frame, mode: hotel.go_home.HOME if self.here == '大世界' else None

        def close(label, point, check):
            check()
            self.assertEqual((self.here, label, point), ('大厅', 'home_back', hotel_free.CORNER))
            self.actions.append(point)
            self.here = '大世界'

        self.native.click_client = close
        with (patch.object(hotel.go_home.HomeRun, 'run', self.run_home), patch.object(hotel.go_home, '_text', self.text)):
            line = self.finish(self.task)
        self.assertIn('每周报酬已满（3000/3000）', line)
        self.assertNotIn('已打完 1 轮', line)
        self.assertEqual(self.actions, [hotel_free.CORNER])
        self.assertEqual(self.here, '大世界')
        self.mode_check.assert_not_called()
        return line

    def test_weekly_full_before_first_round_returns_home_without_spending_stamps(self):
        self.weekly = '3000/3000'
        self.task.config[hotel_free.CFG_FREE] = True
        self.finish_weekly_at_home()

    def test_weekly_full_does_not_report_success_if_return_failed(self):
        self.weekly = '3000/3000'
        self.home.side_effect = RuntimeError('没有退回大世界')
        line = self.finish(self.task, RuntimeError)
        self.assertIn('没有退回大世界', line)
        self.assertNotIn('已完成', line)
        self.assertEqual(self.actions, [])

    def test_daily_weekly_full_after_checkout_counts_only_finished_round(self):
        self.task.config.update(刷取次数=3, 自动点会员特权=False)
        self.weekly = lambda: '3000/3000' if EXIT in self.actions else '1500/3000'
        daily = NS(executor=NS(onetime_tasks=[self.task]))
        result, onward = extras.run_one(daily, '希尔伯特旅馆')
        self.assertTrue(onward)
        self.assertIs(result.status, ModuleStatus.COMPLETED)
        self.assertIn('已完成 1/3 轮旅馆', result.note)
        self.assertIn('每周报酬已满', result.note)
        self.assertEqual(self.actions, [LEVEL, EXIT])
        self.assertEqual(self.home.call_count, 2)  # 开局检查简化模式，退房后返回大世界

    def test_weekly_check_from_empty_registration_without_perks(self):
        self.mode = '退到登记页'
        self.task.config.update(刷取次数=2, 自动点会员特权=False)
        self.weekly = lambda: '3000/3000' if EXIT in self.actions else '0/3000'
        with patch.object(hotel_entry, '_registration', lambda f, t: ('选择难度I', (116, 959))):
            self.assertIn('每周报酬已满', self.finish(self.task))
        self.assertEqual(self.actions, [LEVEL, EXIT, hotel_free.CORNER])

    def test_weekly_claim_before_stop_requires_two_new_lobby_reads(self):
        self.task.config[hotel_free.CFG_FREE] = True
        self.weekly_dot = True
        seen = []

        def progress():
            seen.append((self.weekly_dot, self.frames))
            return '3000/3000'

        def collect(*args, **kwargs):
            self.assertTrue(self.weekly_dot)
            self.assertTrue(kwargs['weekly_only'])
            self.weekly_dot = False
            return '每周报酬已领取'

        self.weekly = progress
        with patch.object(hotel_free, 'collect', side_effect=collect) as claim:
            self.assertIn('每周报酬已满（3000/3000），已领完并停止刷取', self.finish_weekly_at_home())
        claim.assert_called_once()
        for dot in (True, False):
            self.assertGreaterEqual(len({frame for red, frame in seen if red == dot}), 2)

    def test_weekly_red_dot_with_collection_disabled_returns_home(self):
        self.weekly, self.weekly_dot = '3000/3000', True
        with patch.object(hotel_free, 'collect') as claim:
            self.assertIn('免费奖励领取已关闭，已停止刷取', self.finish_weekly_at_home())
        claim.assert_not_called()

    def test_weekly_red_dot_persists_after_claim_returns_home(self):
        self.task.config[hotel_free.CFG_FREE] = True
        self.weekly, self.weekly_dot = '3000/3000', True
        with patch.object(hotel_free, 'collect', return_value='每周报酬已领取') as claim:
            self.assertIn('红点仍在，已停止刷取', self.finish_weekly_at_home())
        claim.assert_called_once()
        self.assertTrue(claim.call_args.kwargs['weekly_only'])

    def test_weekly_failed_claim_with_unreadable_recheck_returns_home(self):
        self.task.config[hotel_free.CFG_FREE] = True
        self.weekly, self.weekly_dot = '3000/3000', True

        def failed(*args, **kwargs):
            self.weekly = None
            return '没认出可领的奖励'

        with patch.object(hotel_free, 'collect', side_effect=failed) as claim:
            self.assertIn('领取结果未确认，已停止刷取', self.finish_weekly_at_home())
        claim.assert_called_once()

    def test_weekly_unclear_or_not_full_still_opens_level(self):
        self.task.config['自动点会员特权'] = False
        for value in ('0/3000', '1500/3000', None, '300/300', '3000/3O00', 'single', 'changed'):
            with self.subTest(value=value):
                self.actions.clear()
                readings = iter(['3000/3000', '3500/3500' if value == 'changed' else None])
                self.weekly = (lambda: next(readings, None)) if value in ('single', 'changed') else value
                self.play()
                self.assertEqual(self.actions, [LEVEL, EXIT])

    def test_weekly_full_does_not_limit_chest_runs(self):
        self.task.config.update(自动领取宝箱奖励=True, 自动点会员特权=False)
        self.weekly = '3000/3000'
        with patch.object(hotel_free, 'weekly_reward_progress') as read:
            self.play(2)
        read.assert_not_called()
        self.assertEqual(self.actions, [LEVEL, EXIT]*2)

    def test_single_and_next_round(self):
        self.play(2)
        self.home.assert_called_once()
        self.mode_check.assert_called_once()
        self.assertEqual(self.actions, [perks.ENTRY, perks.CENTER, perks.ACTIVATE, perks.CLOSE, LEVEL, EXIT]*2)
        self.assertIn('会员特权：点了逾期清算（暴击伤害提升10%），还剩 45 个印章', self.task.logs)
        self.assertEqual(list_pending_records(self.journal), [])

    def test_one_old_picture_after_checkout_does_not_cancel_next_round(self):
        outside = []

        def capture(time_out=6):
            frame = self.read()
            if self.actions == [LEVEL, EXIT]:
                outside.append(self.frames)
            self.task.executor._last_frame_time = self.frames - 1 if outside == [self.frames] else self.frames
            return frame

        self.dot = False
        self.task.next_frame = self.task.executor.next_frame = capture
        self.play(2)
        self.assertGreaterEqual(len(outside), 3)
        self.assertEqual(self.actions.count(EXIT), 2)

    def test_between_rounds_back_from_empty_registration(self):
        self.mode, self.dot = '退到登记页', False
        self.enterContext(patch.object(hotel_entry, '_registration', lambda f, t: ('选择难度I', (116, 959))))
        self.play(2)
        self.assertEqual(self.actions, [LEVEL, EXIT, hotel_free.CORNER, perks.ENTRY, perks.CENTER,
                                        perks.ACTIVATE, perks.CLOSE, LEVEL, EXIT])

    def test_daily_uses_same_setting(self):
        daily = NS(executor=NS(onetime_tasks=[self.task]))
        task = extras.task_of(daily, '希尔伯特旅馆')
        self.assertIs(task.default_config['自动点会员特权'], True)
        self.assertEqual(task.config_description['自动点会员特权'], '打完攒的会员印章自动加点，不花别的货币')
        task.config['自动点会员特权'] = False
        extras.run_one(daily, '希尔伯特旅馆')
        self.assertEqual(self.actions, [LEVEL, EXIT])
        task.config['自动点会员特权'] = True
        extras.run_one(daily, '希尔伯特旅馆')
        self.assertEqual(self.actions.count(perks.ACTIVATE), 1)

    def test_priority_then_distance_even_when_tree_moves(self):
        self.nodes = {'贵宾服务': (0, CARDS), '远': (-280, BONUS), '近': (200, BONUS)}
        self.stamps = 155
        self.play()
        self.assertEqual([s.split('（')[0] for s in self.task.logs if '点了' in s],
                         ['会员特权：点了近', '会员特权：点了远', '会员特权：点了贵宾服务'])

    def test_cards_only_takes_the_one_on_screen(self):
        self.nodes = {'近': (0, CARDS), '远': (220, CARDS)}
        self.stamps = 100
        self.play()
        self.assertIn('点了远', self.task.logs[0])
        self.assertEqual(self.actions.count(perks.ACTIVATE), 2)

    def test_any_direct_bonus_comes_before_cards(self):
        self.nodes = {'贵宾服务': (0, CARDS), '特殊保障': (220, '异常伤害伤害加深5%。')}
        self.stamps = 65
        self.play()
        self.assertIn('点了特殊保障', self.task.logs[0])
        self.assertEqual(self.actions.count(perks.ACTIVATE), 1)

    def test_offer_accepts_dark_gold_trim_on_right_edge(self):
        self.here, self.selected = '特权', '逾期清算'
        frame = self.read()
        frame[960:1010, 1740:1780] = (100, 155, 190)
        self.assertEqual(perks.offer(frame, self.task), perks.Offer(self.selected, BONUS.rstrip('。'), 95, 50))

    def test_offer_rejects_dim_right_wing_even_with_bright_trim(self):
        self.here, self.selected = '特权', '逾期清算'
        frame = self.read()
        frame[960:1010, 1680:1740] = 80
        self.assertIsNone(perks.offer(frame, self.task))

    def test_cannot_pay_or_read(self):
        for self.price, self.mode in [('100', ''), ('', ''), ('5O', ''), ('50', '暗按钮'), ('50', '红字'),
                                      ('50', '按钮不明'), ('50', '标签不明'), ('50', '效果不明'),
                                      ('50', '名称不明'), ('50', '余额不明')]:
            with self.subTest(price=self.price, mode=self.mode):
                self.actions.clear()
                self.stamps = 95
                self.play()
                self.assertEqual(self.actions, [perks.ENTRY, perks.CENTER, perks.CLOSE, LEVEL, EXIT])
                self.assertFalse(list_pending_records(self.journal))

    def test_no_reaction_keeps_record_but_rounds_continue(self):
        self.mode = '无反应'
        self.play(2)
        record, = list_pending_records(self.journal)
        self.assertTrue(bool(record.token))
        self.assertIn('印章', record.plan.expected_effect)
        self.journal.for_module('hotel').assert_clear()
        self.assertEqual(self.actions.count(perks.ACTIVATE), 1)
        self.assertEqual(self.actions.count(perks.CLOSE), 1)
        self.mode = ''
        self.actions.clear()
        self.play()
        self.assertEqual(self.actions, [LEVEL, EXIT])
        self.assertEqual(list_pending_records(self.journal), [record])

    def test_wrong_balance_is_not_success(self):
        self.mode = '少扣'
        self.play()
        self.assertTrue(self.journal.for_module(perks.KIND).has_pending())
        self.assertNotIn('点了', ''.join(self.task.logs))

    def test_cannot_save_record_skips_without_spending(self):
        with patch.object(ActionJournal, 'begin', side_effect=OSError):
            self.play(2)
        self.assertEqual(self.actions, [perks.ENTRY, perks.CENTER, perks.CLOSE, LEVEL, EXIT, LEVEL, EXIT])

    def test_cannot_confirm_keeps_record_and_continues(self):
        with patch.object(ActionJournal, 'confirm', side_effect=OSError):
            self.play(2)
        self.assertTrue(self.journal.for_module(perks.KIND).has_pending())
        self.assertEqual(self.actions.count(perks.ACTIVATE), 1)

    def test_balance_alone_is_not_success(self):
        self.mode = '只扣款'
        self.play(2)
        self.assertTrue(self.journal.for_module(perks.KIND).has_pending())
        self.assertEqual(self.actions.count(perks.ACTIVATE), 1)

    def test_changed_after_hover(self):
        self.mode = '变价'
        self.play()
        self.assertNotIn(perks.ACTIVATE, self.actions)
        self.assertIn(perks.CLOSE, self.actions)
        self.assertFalse(self.journal.for_module(perks.KIND).has_pending())
        self.journal.for_module('hotel').assert_clear()

    def test_failed_open_is_skipped_until_next_start(self):
        self.mode = '没打开'
        self.play(2)
        self.assertEqual(self.actions, [perks.ENTRY, LEVEL, EXIT, LEVEL, EXIT])
        self.assertEqual(len(self.task.logs), 1)
        self.mode = ''
        self.actions.clear()
        self.play()
        self.assertIn(perks.ACTIVATE, self.actions)

    def test_blinking_ring_is_looked_at_again(self):
        self.mode = '黄圈闪'
        self.play()
        self.assertEqual(self.actions.count(perks.ACTIVATE), 1)

    def test_close_is_repeated_when_nothing_happens(self):
        self.mode = '叉号没反应'
        self.play()
        self.assertEqual(self.actions, [perks.ENTRY, perks.CENTER, perks.ACTIVATE, perks.CLOSE, perks.CLOSE, LEVEL, EXIT])

    def test_not_enough_stamps_is_a_normal_end(self):
        self.nodes, self.stamps = {'近': (0, BONUS), '远': (220, BONUS)}, 65
        self.play()
        self.assertEqual(self.actions.count(perks.ACTIVATE), 1)
        self.assertEqual(self.task.logs, ['会员特权：点了近（暴击伤害提升10%），还剩 15 个印章',
                                          '会员特权：剩下的印章不够点下一个，先留着'])

    def test_no_visible_ring_closes_without_dragging(self):
        self.nodes.clear()
        self.play()
        self.assertEqual(self.actions, [perks.ENTRY, perks.CLOSE, LEVEL, EXIT])
        self.assertIn('画面外', self.task.logs[0])

    def test_unknown_window_is_left_to_hotel(self):
        self.mode = '未知窗口'
        self.assertFalse(perks.allocate(self.task, self.native, self.journal, self.read(), self.read, self.check))
        self.assertEqual(self.actions, [perks.ENTRY])

    def test_ring_moved_out_of_view(self):
        self.nodes = {'贵宾服务': (0, CARDS), '远': (-780, BONUS)}
        self.play()
        self.assertEqual(self.actions, [perks.ENTRY, perks.CENTER, perks.ACTIVATE, perks.CLOSE, LEVEL, EXIT])
        self.assertIn('点了贵宾服务', self.task.logs[0])

    def test_maximum_sixty(self):
        self.mode, self.stamps = '不断解锁', 5000
        self.play()
        self.assertEqual(self.actions.count(perks.ACTIVATE), 60)
        self.assertEqual(self.actions[-3:], [perks.CLOSE, LEVEL, EXIT])

    def test_takeover(self):
        self.interrupt('手动接管')

    def test_f10(self):
        self.interrupt('F10')

    def interrupt(self, reason):
        self.mode = reason
        with self.assertRaisesRegex(RuntimeError, reason):
            self.play()
        self.assertEqual(self.actions, [perks.ENTRY, perks.CENTER])
        self.assertFalse(self.journal.for_module(perks.KIND).has_pending())

    def test_only_closed_rings_away_from_controls(self):
        f = np.full((1080, 1920, 3), 210, np.uint8)
        for p in ((960, 540), (278, 1010), (115, 540), (450, 540)):
            ring(f, p)
        f[520:560, 495:530] = 210
        cv2.circle(f, (700, 540), 55, YELLOW, -1)
        cv2.circle(f, (760, 540), 4, YELLOW, -1)
        self.assertEqual(perks.rings(f, False), [(960, 540)])

    def test_price_box_starts_right_of_stamp_and_strips_leading_specks_safely(self):
        self.assertEqual(perks.PRICE, (1641, 911, 1708, 948))
        self.here, self.selected = '特权', '逾期清算'
        frame = self.read()
        for raw, expected in (('50', 50), ('·50', 50), ('•50', 50), (':50', 50), ('0', 0),
                              ('5O', None), ('-50', None), ('50/100', None), ('50个', None),
                              ('123456', None), ('', None)):
            with self.subTest(raw=raw):
                self.price = raw
                self.assertEqual(perks._number(frame, self.task, perks.PRICE), expected)

    def test_zero_stamp_activation_confirms_without_uncertain_and_blocks_ambiguous_balance(self):
        # 50 印章花到 0 时，OCR 常把孤立的 0 误读成 O/o/〇 或带噪点；核验页面+名称+已激活+印章图标+明确零读数后确认。
        for zero_text in ('0', 'O', 'o', '〇', '·0', '0·'):
            with self.subTest(zero_text=zero_text):
                self.setUp()
                self.stamps = 50
                orig_text = self.text

                def text_with_zero(frame, task, box):
                    if self.here == '特权' and box == perks.BALANCE and self.stamps == 0:
                        return zero_text
                    return orig_text(frame, task, box)

                with patch.object(perks, '_text', text_with_zero):
                    self.play()
                self.assertEqual(self.actions.count(perks.ACTIVATE), 1)
                self.assertEqual(list_pending_records(self.journal), [])
                self.assertIn('还剩 0 个印章', ''.join(self.task.logs))

        # 红线：空串、纯标点、非零数字、1 误读为 l/I/|、5O、缺印章、left>0 或未变已激活绝不可误判成功。
        self.setUp()
        self.here, self.selected, self.done = '特权', '逾期清算', ['逾期清算']
        frame = self.read()
        zero_item = perks.Offer('逾期清算', BONUS, 50, 50)
        nonzero_item = perks.Offer('逾期清算', BONUS, 95, 50)
        for bad_balance in ('', ' ', '·', '•·', '.,:：', '1', '50', 'l', 'I', '|', '5O', '·50', '50个', '123456', '?'):
            with self.subTest(bad_balance=bad_balance), patch.object(
                    perks, '_text', lambda f, t, b, val=bad_balance: val if b == perks.BALANCE else self.text(f, t, b)):
                self.assertFalse(perks.activated(frame, self.task, zero_item))
        # left > 0 绝不走零余额兜底
        for zero_text in ('', '0', 'O'):
            with self.subTest(nonzero_left=zero_text), patch.object(
                    perks, '_text', lambda f, t, b, val=zero_text: val if b == perks.BALANCE else self.text(f, t, b)):
                self.assertFalse(perks.activated(frame, self.task, nonzero_item))
        # 右上角印章图标缺失或被遮挡时，即使 left==0 且读到明确零字符也不确认
        no_stamp = frame.copy()
        no_stamp[30:70, 1640:1680] = 205
        with patch.object(perks, '_text', lambda f, t, b: 'O' if b == perks.BALANCE else self.text(f, t, b)):
            self.assertFalse(perks.activated(no_stamp, self.task, zero_item))
        # 未变成「已激活」时绝不确认
        self.done = []
        with patch.object(perks, '_text', lambda f, t, b: 'O' if b == perks.BALANCE else self.text(f, t, b)):
            self.assertFalse(perks.activated(frame, self.task, zero_item))

    def test_underdeducted_blank_then_one_balance_keeps_pending_record(self):
        # 50 扣 50 但实际少扣剩 1：首帧余额漏读成空串、下帧读到 1 时必须保留待核验记录，不可提前 confirm；
        # 若首帧空串后下一帧恢复明确零读数（O），wait() 正常等待并确认；持续纯标点/空串则保留记录。
        for mode, seq, should_confirm in (
                ('少扣', ('', '1'), False),
                ('少扣', ('·', '1'), False),
                ('', ('', 'O'), True),
                ('', ('', ''), False),
                ('', ('·', '·'), False),
        ):
            with self.subTest(mode=mode, seq=seq):
                self.setUp()
                self.stamps = 50
                self.mode = mode
                orig_text = self.text
                reads = iter(seq)

                def flaky_balance(frame, task, box):
                    if self.here == '特权' and box == perks.BALANCE and self.selected in self.done:
                        return next(reads, seq[-1])
                    return orig_text(frame, task, box)

                with patch.object(perks, '_text', flaky_balance):
                    self.play()
                self.assertEqual(self.actions.count(perks.ACTIVATE), 1)
                if should_confirm:
                    self.assertEqual(list_pending_records(self.journal), [])
                    self.assertIn('还剩 0 个印章', ''.join(self.task.logs))
                else:
                    self.assertTrue(self.journal.for_module(perks.KIND).has_pending())
                    self.assertNotIn('点了', ''.join(self.task.logs))

    def test_entry_tolerates_dot_noise_but_rejects_unrelated_text(self):
        for label, should_open in (('会员特权', True), ('·会员特权', True), ('会员特权·', True),
                                   ('会员特权o', True), ('确认购买会员特权礼包', False), ('每周报酬', False)):
            with self.subTest(label=label):
                self.setUp()
                orig_text = self.text

                def text_with_entry(frame, task, box):
                    if self.here == '大厅' and box == (74, 189, 182, 225):
                        return label
                    return orig_text(frame, task, box)

                with patch.object(perks, '_text', text_with_entry):
                    self.play()
                self.assertEqual(perks.ENTRY in self.actions, should_open)
