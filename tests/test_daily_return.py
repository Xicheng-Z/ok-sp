"""一键日常在领取前认不出页面。只用假页面和按键。"""
from types import SimpleNamespace
import unittest
from unittest.mock import patch

from src.daily_flow.actions import ActionGateway
from src.daily_flow.contracts import ActionPlan, ModuleStatus
from src.daily_flow.journal import ActionJournal
from src.daily_flow.modules.mail import MailModule
from src.daily_flow.modules.pc_ui import page
from src.daily_flow.modules.reward_ui import ESC, HOME, MAIL, MENU, PC, Profile, Snapshot, Target
from src.daily_flow.orchestrator import DailyOrchestrator
from src.daily_flow.report import result_rows
from src.daily_flow.window_retry import INTERRUPTIONS, blocked, hard_stop
from tests.test_daily_flow import FakeModule
from tests.test_daily_flow_estate import FakeDriver, FakeExecutor, load_task
from tests.test_pending_records import Fixture

try:
    import numpy as np
except ImportError:
    np = None


@unittest.skipIf(np is None, '需要图像库')
class ReturnVisionTests(unittest.TestCase):
    def setUp(self):
        from src.daily_flow.modules import go_home
        self.home = go_home
        self.frame = np.zeros((1080, 1920, 3), dtype=np.uint8)
        gold = (126, 200, 240)
        self.frame[51:69, 1836:1854] = gold
        self.frame[51:56, 1760:1780] = gold
        self.frame[61:63, 1750:1790] = gold
        self.frame[71:75, 1750:1790] = gold
        self.task = SimpleNamespace(executor=SimpleNamespace(feature_set=None), ocr=lambda **_: ())

    def test_both_icons_must_be_bright(self):
        self.assertTrue(self.home.page_icons(self.frame))
        self.assertFalse(self.home.page_icons(self.frame//2))
        for x in (1770, 1845):
            frame = self.frame.copy()
            frame[:, x-30:x+30] = 0
            self.assertFalse(self.home.page_icons(frame))

    def test_shop_story_battle_and_boxes_block_return(self):
        from src.daily_flow.modules import fight_icon
        with patch.object(self.home, '_text', return_value='邮件') as title:
            with patch('src.daily_flow.ocr.read', return_value=[('请确认购买的物品', (960, 540))]):
                self.assertEqual(self.home.full_page(self.frame, self.task), '邮件')
            for text in ('获得道具', '点击空白处关闭'):
                with patch('src.daily_flow.ocr.read', return_value=[(text, (960, 540))]):
                    self.assertIsNone(self.home.full_page(self.frame, self.task))
            with patch.object(fight_icon, 'visible', return_value=True):
                self.assertIsNone(self.home.full_page(self.frame, self.task))
            with patch('src.daily_flow.mode_prompt.dialog_buttons', return_value=True):
                self.assertIsNone(self.home.full_page(self.frame, self.task))
            for page_title in ('侦探行令行录', '侦探行令纪事', '侦探行令动机预览'):
                title.return_value = page_title
                self.assertEqual(self.home.full_page(self.frame, self.task), '侦探行令')
            for page_title in ('商城', '内幕交换', '剧情', '侦探行令等级购买', ''):
                title.return_value = page_title
                self.assertIsNone(self.home.full_page(self.frame, self.task))


@unittest.skipIf(np is None, '需要图像库')
class PendingRewardTests(Fixture):
    """领取后始终没有回执。退页走真实读帧、页面判断、调度和输入保护。"""

    def setUp(self):
        super().setUp()
        INTERRUPTIONS.clear()
        self.addCleanup(INTERRUPTIONS.clear)

    def play(self, module, screens, claim, title, *, obstruction='', second=False):
        from src.daily_flow.modules import go_home, pc_ui
        from src.daily_flow.modules.menu_rewards import SECOND

        journal = ActionJournal(self.journal.path)
        task, _ = load_task()
        task.config = {'自动执行授权': True}
        task.ocr = lambda **_: []
        native = FakeDriver()
        task.executor = FakeExecutor(native)
        task.executor.feature_set = SimpleNamespace(check_size=lambda _: True, feature_exists=lambda _: True)
        native.clickable = native.check
        sent = []
        here = title

        def send(key, point, guard):
            nonlocal here
            guard()
            sent.append(key)
            if key == ESC:
                here = HOME if here == SECOND else SECOND if second else MENU

        native.send_reward_point = send
        native.send_reward_esc = lambda guard: send(ESC, None, guard)
        read_pc = pc_ui.read_pc

        def read(*args, **kwargs):
            if journal.skipped(module.module_id):
                return read_pc(*args, **kwargs)
            return Snapshot() if claim in sent else screens[len(sent)]

        def hit(frame, features, spec, *args, **kwargs):
            shown = {
                MENU: {'menu_anchor', 'pass_entry', 'mail_entry'},
                SECOND: {'menu_anchor', 'menu_arrow', 'achievement_entry'},
                HOME: {'hud_h', 'hud_tab', 'hud_esc'},
                '开幕签到': {'events_anchor', 'sign_anchor'},
                '十四日推演': {'events_anchor', 'calendar'},
                '其他活动': {'events_anchor', 'sign_entry'},
            }
            if spec.name.removeprefix('sp_auto_') in shown.get(here, ()):
                return (240, 518)

        def words(*_):
            return [('获得道具', (960, 230))] if obstruction and obstruction == here else []

        later = FakeModule('later', '下一项', 60)
        later.mode, later.supports_menu = 'mail', True
        with patch.object(pc_ui, 'read_pc', read), patch.object(pc_ui, 'unique_hit', hit), \
                patch.object(pc_ui, 'hud_key', return_value=None), patch.object(pc_ui, '_estate_home', return_value=False), \
                patch('src.daily_flow.template_match.unique_hit', return_value=None), \
                patch.object(go_home, 'page_icons', return_value=True), patch.object(go_home, '_text', lambda *_: here), \
                patch('src.daily_flow.ocr.read', words):
            report = DailyOrchestrator(task, [module(Profile(execution_scope=PC)), later],
                                       ActionGateway(task, journal), lease_manager=self.leases,
                                       propagate_exceptions=(AssertionError, AttributeError, TypeError, ImportError)).run()
        self.assertEqual(sent.count(claim), 1, (sent, report.modules))
        self.assertEqual(report.unconfirmed_modules, [module.module_id])
        self.assertIn('没看清结果', report.modules[0].note)
        self.assertEqual(journal.for_module(module.module_id).current.target, claim)
        self.assertTrue(journal.skipped(module.module_id))
        self.assertEqual(report.verified_count, 0)
        self.assertTrue(report.pending)
        self.assertEqual(later.calls, int(not report.round_stopped))
        return sent, later.calls

    def test_unconfirmed_rewards_keep_the_record_and_run_next_item(self):
        from src.daily_flow.modules.detective import DetectiveModule
        from src.daily_flow.modules.menu_rewards import AchievementModule, ReputationModule
        from src.daily_flow.modules.signin import SignInModule
        from tests import test_detective as detective, test_menu_rewards as menu, test_signin_entry_recheck as signin

        mail = page(MAIL, (Target('mail_all', (380, 980)),), ('all_ready',))
        for module, screens, claim, title, keys in (
                (ReputationModule, [menu.FIRST, menu.level(ready=True)], 'rep_claim', '履迹', ['rep_entry']),
                (AchievementModule, [menu.FIRST, menu.OTHER, menu.READY], 'achievement_claim', '成就',
                 ['menu_arrow', 'achievement_entry']),
                (MailModule, [signin.MAIL_MENU, mail], 'mail_all', '邮件', ['mail_entry']),
                (DetectiveModule, [detective.MENU_VIEW, detective.TASKS_READY], 'pass_tasks_claim', '侦探行令纪事',
                 ['pass_entry']),
                (SignInModule, [signin.MENU_V, signin.SG_READY], 'signin_claim', '开幕签到', ['events_entry']),
                (SignInModule, [signin.MENU_V, signin.EV_READY], 'calendar_claim', '十四日推演', ['events_entry'])):
            with self.subTest(title=title):
                second = module is AchievementModule
                result = self.play(module, screens, claim, title, second=second)
                self.assertEqual(result, (keys + [claim, ESC] + ([ESC] if second else []), 1))

    def test_pending_claim_never_escapes_through_overlay_or_unknown_page(self):
        from src.daily_flow.modules.signin import SignInModule
        from tests import test_signin_entry_recheck as signin

        mail = page(MAIL, (Target('mail_all', (380, 980)),), ('all_ready',))
        for title, cover in (('邮件', '邮件'), ('未知', ''), ('成就', '')):
            with self.subTest(title=title):
                result = self.play(MailModule, [signin.MAIL_MENU, mail], 'mail_all', title, obstruction=cover)
                self.assertEqual(result, (['mail_entry', 'mail_all'], 0))
        result = self.play(SignInModule, [signin.MENU_V, signin.SG_READY], 'signin_claim', '其他活动')
        self.assertEqual(result, (['events_entry', 'signin_claim'], 0))

    def test_overlay_on_second_menu_blocks_escape_and_handoff(self):
        from src.daily_flow.modules.menu_rewards import AchievementModule, SECOND
        from tests import test_menu_rewards as menu

        result = self.play(AchievementModule, [menu.FIRST, menu.OTHER, menu.READY], 'achievement_claim', '成就',
                           second=True, obstruction=SECOND)
        self.assertEqual(result, (['menu_arrow', 'achievement_entry', 'achievement_claim', ESC], 0))

    def test_dimmed_popup_blocks_both_visible_pass_page_and_daily_return(self):
        from src.daily_flow.modules import go_home, pc_ui
        from src.daily_flow.modules.reward_types import OVERLAY, TASKS
        from tests.test_pass_popup import Game
        from tests.test_roam_pending import picture

        popup, behind = Game(), Game()
        popup.page, popup.shown, popup.buttons = OVERLAY, .8, []
        behind.page = TASKS
        frame = picture(popup)
        task = SimpleNamespace(ocr=popup.words, executor=SimpleNamespace(feature_set=None))
        with patch.object(pc_ui, 'unique_hit', behind.hit), patch.object(pc_ui, 'hud_key', return_value=None), \
                patch.object(go_home, 'page_icons', return_value=True), \
                patch.object(go_home, '_text', return_value='侦探行令纪事'):
            with self.subTest('行令内'):
                self.assertFalse(pc_ui.read_pc(frame, task, None, 'detective').targets)
            with self.subTest('日常退页'):
                self.assertIsNone(go_home.full_page(frame, task))

    def test_pending_detective_popup_never_sends_escape(self):
        for shown, title, buttons in ((1., True, True), (.8, True, True), (1., True, False),
                                      (.8, True, False), (.8, False, True)):
            with self.subTest(shown=shown, title=title, buttons=buttons):
                self.check_detective_popup(shown, title, buttons)

    def check_detective_popup(self, shown, title, buttons):
        from src.daily_flow.modules import go_home, pc_ui
        from src.daily_flow.modules.detective import DetectiveModule
        from src.daily_flow.modules.reward_types import OVERLAY
        from tests.test_pass_popup import Game, Native
        from tests.test_roam_pending import Executor

        game = Game()
        game.page = OVERLAY
        game.shown = shown
        if not title:
            game.title = []
        if not buttons:
            game.buttons = []
        game.native = Native(game)
        game.native.clickable = game.native.check
        task, _ = load_task()
        task.config = {'自动执行授权': True}
        task.executor, task.ocr = Executor(game), game.words
        journal = ActionJournal()
        gateway = ActionGateway(task, journal)
        claim = journal.for_module('detective')
        claim.begin(ActionPlan('detective', 'claim', 'pass_tasks', 'pass_tasks_claim', '领取'))
        with self.leases.acquire() as lease, patch.object(pc_ui, 'unique_hit', game.hit), \
                patch.object(pc_ui, 'hud_key', return_value=None), patch.object(go_home, 'page_icons', return_value=True), \
                patch.object(go_home, '_text', return_value='侦探行令纪事'):
            frame = task.executor.next_frame()
            view = pc_ui.read_pc(frame, task, None, 'detective')
            if shown == 1. and buttons:
                self.assertEqual(view.page, OVERLAY)
            else:
                self.assertFalse(view.targets)
            result = task.recover_daily(MailModule(), lease, gateway, exit_page=DetectiveModule.pending_exit_page,
                                        pending=claim.current)
        self.assertEqual(game.sent, [])
        self.assertIsNone(result)
        self.assertTrue(claim.has_pending())


@unittest.skipIf(np is None, '需要图像库')
class DailyReturnTests(Fixture):
    def setUp(self):
        super().setUp()
        from src.daily_flow import page_run
        from src.daily_flow.modules import go_home, gift
        INTERRUPTIONS.clear()
        self.addCleanup(INTERRUPTIONS.clear)
        self.task, _ = load_task()
        self.task.config.update({'自动执行授权': True, '每日送礼': True})
        self.native = FakeDriver()
        self.task.executor = FakeExecutor(self.native)
        self.task.ocr = lambda **_: []
        self.task.executor.feature_set = SimpleNamespace(check_size=lambda _: True, feature_exists=lambda _: True)
        self.gateway = ActionGateway(self.task, self.journal)
        self.mail = MailModule(Profile(execution_scope=PC))
        self.later = FakeModule('later', '后续项', 60)
        self.here, self.sent, self.now = '菜单', [], 0

        def sleep(seconds):
            self.now += seconds
        self.task.sleep = sleep
        for module in (page_run, gift):
            self.enterContext(patch.object(module, 'monotonic', lambda: self.now))

        self.views = {
            '声望入口': page(MENU, (Target('rep_entry', (960, 210)),), (41,)),
            '成就入口': page('menu_second', (Target('menu_back', (240, 518)), Target('achievement_entry', (1467, 453)))),
            '菜单': page(MENU, (Target('mail_entry', (1414, 326)),)),
            '世界': page(HOME),
            '履迹': Snapshot('reward_unread', payload=('履迹',)),
            '成就': Snapshot('reward_unread', payload=('成就',)),
        }

        def press(key, point, guard):
            guard()
            self.sent.append(key)
            self.here = self.leads.get((self.here, key), self.leads[key])
        self.native.click_client = self.native.send_reward_point = press
        self.native.send_reward_esc = lambda guard: press('Esc', None, guard)
        self.leads = {'mail_entry': '邮件', 'Esc': '世界'}
        self.enterContext(patch('src.daily_flow.modules.pc_ui.read_pc',
                                lambda *a, **kw: self.views.get(self.here, Snapshot())))
        self.enterContext(patch.object(go_home, 'full_page',
                                       new=lambda *_: self.here if self.here in ('邮件', '履迹', '成就', '侦探行令') else None))

    def test_page_wait_uses_the_fixture_clock_without_spinning_frames(self):
        from src.daily_flow.modules.go_home import DailyHome

        # 在进入读帧循环前就检查计时来源，避免误用真时钟时积累大批模拟画面。
        with self.leases.acquire() as lease:
            home = DailyHome(self.task, self.native, lease, self.journal, lambda: None)
            loader = home._loading()
            self.assertEqual(loader.now(), self.now)
            self.task.sleep(.25)
            self.assertEqual(loader.now(), self.now)

    def daily(self, *items):
        return DailyOrchestrator(self.task, items or [self.mail, self.later], self.gateway).run()

    def test_unread_after_turn_is_not_a_claim(self):
        from src.daily_flow.modules.menu_rewards import ReputationModule, AchievementModule
        for module, start, key, title, back in (
                (ReputationModule, '声望入口', 'rep_entry', '履迹', ['Esc']),
                (AchievementModule, '成就入口', 'achievement_entry', '成就', ['Esc', 'menu_back'])):
            with self.subTest(title=title):
                self.here, self.sent, self.later.calls = start, [], 0
                self.leads[key] = title
                if module is AchievementModule:
                    self.later.supports_menu = True
                    self.leads.update(Esc='成就入口', menu_back='菜单')
                report = self.daily(module(Profile(execution_scope=PC)), self.later)
                self.assertEqual((self.sent, self.later.calls), ([key] + back, 1))
                self.assertIn(title + '页没看清，没有领取', report.modules[0].note)
                self.assertEqual(report.modules[0].status, ModuleStatus.FAILED)
                self.assertEqual((report.pending, self.journal.scoped_records()), (False, {}))

    def start_on(self, screen):
        method = self.task.executor.method
        method.capture_hwnd, method.get_frame = 7, self.task.executor.next_frame
        self.here = screen

    def pages_after_esc(self, *sequences):
        """每次按键后逐帧换页，序列用完就停在最后一页。"""
        sequences, pages = iter(sequences), iter(())
        executor = self.task.executor
        self.esc_at = []

        def press(guard):
            nonlocal pages
            guard()
            self.sent.append('Esc')
            self.esc_at.append(executor.next_frame.call_count)
            pages = iter(next(sequences, ()))

        def capture():
            self.here = next(pages, self.here)
            return executor._frame()

        self.native.send_reward_esc = press
        executor.next_frame.side_effect = capture

    def test_late_escape_opens_menu_before_handoff(self):
        self.later.supports_menu = True
        self.pages_after_esc([], ['世界']*31 + ['菜单'])
        report = self.daily()
        self.assertEqual((self.sent, self.later.calls), (['mail_entry', 'Esc', 'Esc'], 1))
        self.assertTrue(report.modules[0].returned_menu)
        self.assertFalse(report.modules[0].returned_home)
        self.assertGreaterEqual(self.task.executor.next_frame.call_count - self.esc_at[-1], 35)

    def test_two_late_escapes_open_then_close_menu(self):
        self.pages_after_esc([], [], ['世界']*12 + ['菜单']*19 + ['世界'])
        report = self.daily()
        self.assertEqual((self.sent, self.later.calls), (['mail_entry'] + ['Esc']*3, 1))
        self.assertTrue(report.modules[0].returned_home)
        self.assertGreaterEqual(self.task.executor.next_frame.call_count - self.esc_at[-1], 35)

    def test_unsettled_return_keeps_results_and_stops_next_item(self):
        self.pages_after_esc([], ['世界']*2 + ['菜单', '世界']*60)
        report = self.daily(FakeModule(), self.mail, self.later)
        self.assertTrue(report.round_stopped)
        self.assertEqual([m.status for m in report.modules],
                         [ModuleStatus.COMPLETED, ModuleStatus.FAILED, ModuleStatus.PENDING])
        self.assertEqual((self.sent, self.later.calls), (['mail_entry', 'Esc', 'Esc'], 0))

    def test_unsettled_start_does_not_defer_to_first_item(self):
        self.start_on('履迹')
        self.pages_after_esc([], ['世界']*2 + ['菜单', '世界']*60)
        report = self.daily(self.later)
        self.assertTrue(report.round_stopped)
        self.assertEqual((self.sent, self.later.calls), (['Esc', 'Esc'], 0))
        self.assertEqual(INTERRUPTIONS.hard_stop, '补按 Esc 后页面未稳定')

    def test_retry_driver_error_does_not_start_first_item(self):
        self.start_on('履迹')

        def press(guard):
            guard()
            self.sent.append('Esc')
            if len(self.sent) == 2:
                raise OSError('松开按键失败')

        self.native.send_reward_esc = press
        self.assertTrue(self.daily(self.later).round_stopped)
        self.assertEqual((self.sent, self.later.calls), (['Esc', 'Esc'], 0))

    def test_reconnect_breaks_the_final_streak(self):
        self.pages_after_esc([], ['世界'])
        capture = self.task.executor.next_frame

        def recoveries():
            return int(len(self.esc_at) == 2 and capture.call_count - self.esc_at[1] >= 32)

        with patch('src.daily_flow.reconnect.recoveries', recoveries):
            report = self.daily()
        self.assertTrue(report.modules[0].returned_home)
        self.assertGreaterEqual(capture.call_count - self.esc_at[-1], 36)

    def test_world_only_rechecks_after_leaving_menu_on_retry(self):
        for final in ('世界', '菜单'):
            with self.subTest(final=final):
                self.here, self.sent, self.later.calls = '菜单', [], 0
                self.pages_after_esc([], ['世界']*10 + ['菜单'], ['世界']*10 + [final])
                report = self.daily()
                self.assertEqual(self.sent, ['mail_entry'] + ['Esc']*3)
                self.assertEqual(self.later.calls, int(final == '世界'))
                self.assertEqual(report.round_stopped, final == '菜单')
                self.assertGreaterEqual(self.esc_at[2] - self.esc_at[1], 32)
                self.assertGreaterEqual(self.task.executor.next_frame.call_count - self.esc_at[2], 32)

    def test_world_only_read_error_after_leaving_menu_stops(self):
        from src.daily_flow.modules.go_home import DailyHome

        def broken(*_):
            raise OSError('读取大世界失败')

        self.task.in_world = broken
        with self.leases.acquire() as lease:
            home = DailyHome(self.task, self.native, lease, self.journal, lambda: None)
            with self.assertRaisesRegex(RuntimeError, '没有退回大世界'):
                home.run(world_only=True)
        self.assertEqual(self.sent, ['Esc'])
        self.assertEqual(INTERRUPTIONS.hard_stop, '没有退回大世界')

    def test_one_escape_per_page_keeps_original_frame_count(self):
        self.start_on('履迹')
        self.leads['履迹', 'Esc'] = '邮件'
        self.daily(self.later)
        self.assertEqual((self.sent, self.later.calls), (['Esc', 'Esc'], 1))
        # 启动检查一张，每页两张确认，按键前各复读一张。
        self.assertEqual(self.task.executor.next_frame.call_count, 9)

    def test_first_item_keeps_its_own_page(self):
        for title in ('红藤', '每日送礼', '自动历练'):
            with self.subTest(title=title), patch('src.daily_flow.modules.go_home.page_icons', return_value=True), \
                    patch.object(self.task, '_return_daily') as leave:
                self.start_on(title)
                self.task.config[title] = True
                first = FakeModule(title=title)
                report = self.daily(first)
                leave.assert_not_called()
                self.assertEqual((self.sent, first.calls, report.round_stopped), ([], 1, False))

    def hotel_start(self, pages):
        import cv2
        from src.daily_flow import ocr
        from src.daily_flow.modules import go_home, hotel_entry, hotel_free
        self.start_on(pages[0])
        frames, executor = iter(pages), self.task.executor
        executor.next_frame.reset_mock()
        self.sent = []
        level = '辉煌岁月层级'
        registration = {hotel_free.HEADER: hotel_entry.HOTEL + level, (1430, 97, 1650, 138): level}
        lobby = {hotel_free.HEADER: hotel_entry.HOTEL, (1115, 947, 1350, 1011): level, (72, 285, 235, 356): '每周报酬'}
        kept = {**registration, (1635, 953, 1850, 1026): '续订客房', (1539, 953, 1742, 1026): '终止并结算'}
        words = {'登记': {**registration, (1539, 953, 1742, 1026): '登记入住'}, '续订': kept, '续订无箭头': kept,
                 '大厅': lobby, '每周报酬': {**lobby, (568, 311, 793, 377): '每周报酬'},
                 '未知': {hotel_free.HEADER: '其他标题'}}

        def capture():
            self.here = next(frames, self.here)
            if isinstance(self.here, Exception):
                raise self.here
            frame = executor._frame()
            gold = (130, 190, 225)
            if self.here in ('登记', '续订'):
                frame[47:56, 1832:1842] = frame[63:72, 1862:1870] = frame[76:80, 1831:1859] = gold
            elif self.here in words:
                frame[51:69, 1836:1854] = gold
                frame[50:65, 120:260] = 210
            return cv2.resize(frame, self.native.size, interpolation=cv2.INTER_NEAREST)

        def click(key, point, guard):
            guard()
            self.sent.append((self.here, key, point, executor.next_frame.call_count))

        def buttons(*_):
            return [('退出', (626, 988), None), ('重新挑战', (975, 988), None),
                    ('领取奖励', (1307, 988), None)] if self.here == '结算' else []

        executor.next_frame.side_effect = capture
        self.native.click_client = click
        first = FakeModule(title='每日送礼')

        def read_words(f, t, *box):
            return [words.get(self.here, {}).get(box, '')]

        with patch.object(hotel_entry, '_read', read_words), \
                patch.object(ocr, 'read_region_words', read_words), \
                patch.object(go_home, '_ocr_boxes', buttons), patch.object(go_home, 'LOADING', 1):
            self.daily(first)
        return first.calls

    def test_start_leaves_registration_or_weekly_then_lobby(self):
        self.native.size = (3840, 2160)
        for start in ('登记', '续订', '每周报酬'):
            with self.subTest(start=start):
                # 点击后原页还在两帧，不能连点。下一页仍要两帧一致，点击前再读一次。
                calls = self.hotel_start([start]*6 + ['大厅']*3 + ['世界']*2)
                self.assertEqual(self.sent, [(start, 'home_back', (1845, 61), 4), ('大厅', 'home_back', (1845, 61), 9)])
                self.assertEqual((self.here, self.task.executor.next_frame.call_count, calls), ('世界', 11, 1))

    def test_start_leaves_lobby_and_waits_for_change(self):
        self.assertEqual(self.hotel_start(['大厅']*4 + ['世界']*2), 1)
        self.assertEqual(self.sent, [('大厅', 'home_back', (1845, 61), 4)])
        self.assertEqual(self.hotel_start(['大厅']), 0)
        self.assertEqual(self.sent, [('大厅', 'home_back', (1845, 61), 4)])

    def test_capture_error_before_hotel_click_defers_to_first_item(self):
        self.assertEqual(self.hotel_start(['大厅']*3 + [OSError('取帧失败')]), 1)
        self.assertEqual(self.sent, [])
        self.assertIsNone(INTERRUPTIONS.hard_stop)

    def test_capture_error_after_hotel_click_stops_before_first_item(self):
        self.assertEqual(self.hotel_start(['大厅']*4 + [OSError('取帧失败')]), 0)
        self.assertEqual(self.sent, [('大厅', 'home_back', (1845, 61), 4)])
        self.assertEqual(INTERRUPTIONS.hard_stop, '没有退回大世界')
        self.assertIn('取帧失败', self.task.log_warning.call_args.args[0])

    def test_reader_error_after_escape_or_menu_arrow_stops_before_first_item(self):
        from src.daily_flow.modules import pc_ui
        read = pc_ui.read_pc

        def broken(*args, **kwargs):
            if len(self.sent) == len(keys):
                raise ValueError('识别失败')
            return read(*args, **kwargs)

        self.leads.update(Esc='履迹', menu_back='菜单')
        for screen, keys in (('履迹', ['Esc']), ('履迹', ['Esc', 'Esc']), ('成就入口', ['menu_back'])):
            with self.subTest(keys=keys), patch.object(pc_ui, 'read_pc', broken):
                self.sent, self.later.calls = [], 0
                self.start_on(screen)
                self.assertTrue(self.daily(self.later).round_stopped)
                self.assertEqual((self.sent, self.later.calls), (keys, 0))
                self.assertEqual(INTERRUPTIONS.hard_stop, '没有退回大世界')
                self.assertIn('识别失败', self.task.log_warning.call_args.args[0])

    def test_stop_after_escape_keeps_original_reason(self):
        from tests.test_daily_flow_estate import Exiting, Stopped
        executor = self.task.executor

        def capture():
            if self.sent:
                raise hard_stop(reason) if reason else error
            return executor._frame()

        executor.next_frame.side_effect = capture
        for reason, error in (('按下 F10', None), ('用户接管', None), (None, Exiting()), (None, Stopped())):
            with self.subTest(reason=reason, error=error):
                self.sent = []
                self.start_on('履迹')
                run = DailyOrchestrator(self.task, [self.later], self.gateway, propagate_exceptions=(Exiting, Stopped))
                if reason:
                    self.assertTrue(run.run().round_stopped)
                else:
                    with self.assertRaises(type(error)) as caught:
                        run.run()
                    self.assertIs(caught.exception, error)
                self.assertEqual(INTERRUPTIONS.hard_stop, reason)
                self.assertEqual((self.sent, self.later.calls), (['Esc'], 0))

    def test_focus_loss_after_sent_escape_never_repeats_or_hands_over(self):
        self.start_on('履迹')
        executor = self.task.executor

        def capture():
            if self.sent:
                raise blocked('窗口失焦')
            return executor._frame()

        executor.next_frame.side_effect = capture
        report = self.daily(self.later)
        self.assertTrue(report.round_stopped)
        self.assertEqual(self.sent, ['Esc'])
        self.assertEqual(self.later.calls, 0)

    def test_start_never_clicks_settlement_unknown_or_changed_page(self):
        for screen in ('结算', '未知', '续订无箭头'):
            with self.subTest(screen=screen):
                self.hotel_start([screen])
                self.assertEqual(self.sent, [])
                self.hotel_start(['续订']*3 + [screen])
                self.assertEqual(self.sent, [])
                self.assertEqual(self.hotel_start(['大厅']*4 + [screen]), 0)
                self.assertEqual(self.sent, [('大厅', 'home_back', (1845, 61), 4)])

    def test_start_leaves_second_menu_and_defers_if_return_fails(self):
        self.start_on('成就入口')
        self.leads['menu_back'] = '菜单'
        self.daily(self.later)
        self.assertEqual((self.sent, self.later.calls), (['menu_back'], 1))
        self.here = '履迹'
        with patch.object(self.task, '_return_daily', side_effect=RuntimeError('没有退回大世界')):
            self.daily(self.later)
        self.assertEqual(self.later.calls, 2)

    def test_next_item_needs_world_and_menu_escape_is_not_repeated(self):
        self.later.supports_menu = False
        self.leads['Esc'] = '菜单'
        for destination in ('世界', '菜单'):
            self.here, self.sent, self.later.calls = '菜单', [], 0
            self.leads['菜单', 'Esc'] = destination
            report = self.daily()
            self.assertEqual(self.sent, ['mail_entry', 'Esc', 'Esc'])
            self.assertEqual(self.later.calls, int(destination == '世界'))
            self.assertEqual(report.round_stopped, destination == '菜单')

    def test_box_on_second_menu_blocks_arrow(self):
        self.leads['Esc'] = '成就入口'
        with patch('src.daily_flow.modules.go_home.obstructed', return_value=True):
            report = self.daily()
        self.assertEqual(self.sent, ['mail_entry', 'Esc'])
        self.assertTrue(report.round_stopped)
        self.assertEqual(self.later.calls, 0)

    def estate_start(self, screen):
        from src.daily_flow.modules import estate, hotel_free
        from src.estate import View
        self.start_on(screen)
        self.enterContext(patch.object(hotel_free, '_text', lambda *_: self.here))
        self.enterContext(patch.object(estate, '_read_estate', lambda *_: (View(self.here), (), ())))

    def test_estate_returns_through_city_to_menu(self):
        self.estate_start('城市地产')
        self.pages_after_esc(['城中动向', '未知'] + ['城中动向']*3, ['菜单']*2)
        self.assertFalse(self.daily(self.later).round_stopped)
        self.assertEqual((self.here, self.sent, self.later.calls), ('菜单', ['Esc', 'Esc'], 1))
        self.assertEqual(self.esc_at, [4, 9])  # 过场打断连续两帧，按键前再复读一帧。

    def test_start_on_city_returns_to_menu(self):
        self.estate_start('城中动向')
        self.pages_after_esc(['菜单']*2)
        self.daily(self.later)
        self.assertEqual((self.here, self.sent, self.later.calls), ('菜单', ['Esc'], 1))

    def test_unknown_page_after_estate_stops_before_first_item(self):
        self.estate_start('城市地产')
        self.pages_after_esc(['未知'])
        with patch('src.daily_flow.modules.go_home.LOADING', 1):
            self.assertTrue(self.daily(self.later).round_stopped)
        self.assertEqual((self.sent, self.later.calls), (['Esc'], 0))

    def test_estate_title_and_page_must_agree(self):
        from src.daily_flow.modules.estate import EstateModule
        self.estate_start('城中动向详情')
        frame = self.task.executor._frame()
        reads = []

        def read(*_):
            reads.append(self.here)
            return '城市地产'

        with patch.object(EstateModule, 'pending_exit_page', read):
            self.assertIsNone(self.task.daily_start_page(frame))
            self.here = '城中动向'
            self.assertIsNone(self.task.daily_start_page(frame))
            self.assertEqual(reads, ['城中动向'])

    def test_start_does_not_exit_over_an_unclear_claim(self):
        self.start_on('邮件')
        self.journal.for_module('mail').begin(ActionPlan('mail', 'mail-2', MAIL, 'mail_all', '领取'))
        report = self.daily(self.mail)
        self.assertTrue(report.pending)
        self.assertFalse(self.sent)

    def test_escape_is_limited_to_four_and_rechecks_after_the_last(self):
        for exit_on_fourth in (True, False):
            with self.subTest(exit_on_fourth=exit_on_fourth):
                self.here, self.sent, self.later.calls = '菜单', [], 0
                def esc(guard):
                    guard()
                    self.sent.append('Esc')
                    if exit_on_fourth and self.sent.count('Esc') == 4:
                        self.here = '世界'
                self.native.send_reward_esc = esc
                report = self.daily()
                self.assertEqual(self.sent, ['mail_entry'] + ['Esc']*4)
                self.assertEqual(report.round_stopped, not exit_on_fourth)
                self.assertEqual(self.later.calls, int(exit_on_fourth))

    def test_unread_mail_goes_home_and_keeps_reason(self):
        report = self.daily()
        self.assertEqual(self.sent, ['mail_entry', 'Esc'])
        self.assertEqual(self.later.calls, 1)
        self.assertEqual(report.modules[0].status, ModuleStatus.FAILED)
        self.assertIn('未取得连续一致的页面证据', dict(result_rows(report))['结果 · 邮件'])
        self.assertEqual(report.overall_status, 'failed')
        self.assertFalse(report.round_stopped)
        self.assertFalse(self.journal.scoped_records())

    def test_last_unread_mail_returns_to_menu_without_opening_it_again(self):
        self.views['邮件'] = Snapshot('reward_unread', payload=('邮件',))
        self.leads['Esc'] = '菜单'
        report = self.daily(self.mail)
        self.assertEqual(self.sent, ['mail_entry', 'Esc'])
        self.assertTrue(report.returned_menu)
        self.assertIn('邮件页没看清，没有领取', report.modules[0].note)
        self.assertFalse(report.pending)

    def test_unknown_or_changed_page_cannot_be_closed(self):
        for frames in (None, ['邮件', '邮件', None]):
            self.here, self.sent = '菜单', []
            with patch('src.daily_flow.modules.go_home.full_page', return_value=None, side_effect=frames):
                self.assertTrue(self.daily().round_stopped)
            self.assertEqual((self.sent, self.later.calls), (['mail_entry'], 0))

    def test_new_record_during_start_stops_input(self):
        def changed(guard):
            self.journal.for_module('mail').begin(ActionPlan('mail', 'mail-2', MAIL, 'mail_all', '领取'))
            guard()
            self.sent.append('Esc')
        self.native.send_reward_esc = changed
        self.start_on('履迹')
        report = self.daily()
        self.assertTrue(report.pending)
        self.assertEqual((self.sent, self.later.calls), ([], 0))

    def test_unread_estate_start_and_assist_can_return_before_any_submission(self):
        from src.daily_flow.modules import estate, estate_assist
        from src.estate import UNKNOWN, View
        self.task.config[estate_assist.ENABLED] = True
        self.enterContext(patch.object(estate, '_read_estate', lambda *_: (View(UNKNOWN), (), ())))
        self.enterContext(patch.object(estate_assist, 'monotonic', lambda: self.now))
        self.enterContext(patch.object(estate_assist.EstateAssistRun, 'place', lambda *_: None))
        for module in (estate.EstateModule(), estate_assist.EstateAssistModule()):
            with self.subTest(module=module.title):
                self.here, self.sent, self.later.calls = '邮件', [], 0
                report = self.daily(module, self.later)
                self.assertEqual((self.sent, self.later.calls), (['Esc'], 1))
                self.assertEqual(report.modules[0].status, ModuleStatus.FAILED)

    def test_no_extra_return_after_claim(self):
        self.views['可领'] = page(MAIL, (Target('mail_all', (382, 982)),), ('all_ready',))
        self.views['已领'] = page(MAIL, payload=('all_done',))
        for after, sent in (('已领', ['Esc']), ('邮件', [])):
            self.here, self.sent = '菜单', []
            self.leads.update(mail_entry='可领', mail_all=after, Esc='邮件')
            report = self.daily()
            self.assertEqual(self.sent, ['mail_entry', 'mail_all'] + sent)
            self.assertEqual((self.later.calls, report.pending), (0, after == '邮件'))
            self.assertTrue(report.round_stopped)

    def test_temporary_focus_loss_allows_confirmed_recovery(self):
        def lost_focus(*_):
            raise blocked('窗口失焦')
        self.native.send_reward_point = lost_focus
        self.task.wait_window_ready = None
        with patch.object(self.task, 'recover_daily', return_value='home'):
            report = self.daily()
        self.assertFalse(report.round_stopped)
        self.assertEqual(self.later.calls, 1)

    def test_stop_while_returning_does_not_start_next_item(self):
        for reason in ('按下 F10', '用户接管', '窗口失焦'):
            with self.subTest(reason=reason):
                self.here, self.sent = '菜单', []
                def interrupt(guard):
                    (blocked if reason == '窗口失焦' else hard_stop)(reason)
                    guard()
                    self.sent.append('Esc')
                self.native.send_reward_esc = interrupt
                report = self.daily()
                self.assertEqual(INTERRUPTIONS.blocked or INTERRUPTIONS.hard_stop, reason)
                self.assertEqual((self.sent, self.later.calls), (['mail_entry'], 0))
                self.assertTrue(report.round_stopped)

    def test_f10_during_start_prevents_first_item(self):
        self.start_on('履迹')
        def interrupt(guard):
            raise hard_stop('按下 F10')
        self.native.send_reward_esc = interrupt
        self.assertTrue(self.daily(self.later).round_stopped)
        self.assertEqual(self.later.calls, 0)

    def test_gift_can_leave_previous_page_before_opening_companions(self):
        from src.daily_flow.modules import gift, gift_plan, gift_ui as ui
        self.here = '邮件'
        self.leads.update(Esc='菜单', gift_companions='同谋')
        with self.leases.acquire() as lease, \
                patch.object(ui, 'companion', lambda *_: self.here == '同谋'), \
                patch.object(ui, 'gift_page', lambda *_: None), \
                patch.object(ui, 'find', lambda *_: (500, 480)):
            run = gift.GiftRun(self.task, self.native, lease, self.gateway, gift_plan.settings({}))
            run.actions = 1
            with self.assertRaisesRegex(RuntimeError, '没有回到大世界或主菜单'):
                run.open_companions()
            run.actions = 0
            run.open_companions()
        self.assertEqual(self.sent, ['Esc', 'gift_companions'])
        self.assertEqual(self.here, '同谋')

    def test_recover_daily_tolerates_small_jitter_and_handles_unknown_return(self):
        from src.daily_flow.modules import pc_ui
        from src.daily_flow.modules.reward_types import UNKNOWN

        mod = SimpleNamespace(mode='mail', supports_menu=True, page_reader=None)
        # can_return 为假时容忍 1-2px 抖动，>=3px 偏移不确认
        jitter = iter([
            page(MENU, (Target('mail_entry', (1414, 326)),)),
            page(MENU, (Target('mail_entry', (1416, 325)),)),
        ])
        with self.leases.acquire() as lease, patch.object(pc_ui, 'read_pc', side_effect=lambda *a, **kw: next(jitter)):
            self.assertEqual(self.task.recover_daily(mod, lease, self.gateway), 'menu')

        drifted = [
            page(MENU, (Target('mail_entry', (1414 + (i % 2) * 3, 326)),))
            for i in range(24)
        ]
        it = iter(drifted)
        with self.leases.acquire() as lease, patch.object(pc_ui, 'read_pc', side_effect=lambda *a, **kw: next(it)):
            self.assertIsNone(self.task.recover_daily(mod, lease, self.gateway))

        # _return_daily 返回非 HOME/MENU 时 recover_daily 返回 None 而非误报 'menu'
        with self.leases.acquire() as lease, \
                patch.object(pc_ui, 'read_pc', return_value=Snapshot(UNKNOWN)), \
                patch.object(self.task, '_return_daily', return_value=UNKNOWN):
            self.assertIsNone(self.task.recover_daily(mod, lease, self.gateway, can_return=lambda: True))

    def test_recover_daily_exit_page_without_pending_sends_esc_with_jitter(self):
        from src.daily_flow.modules import pc_ui

        self.sent = []
        self.native.clickable = lambda: True
        self.native.send_reward_esc = lambda guard: (guard(), self.sent.append('Esc'))
        exit_views = iter([
            page(MENU, (Target('mail_entry', (1414, 326)),)),
            page(MENU, (Target('mail_entry', (1415, 327)),)),
            page(HOME),
            page(HOME),
        ])
        with self.leases.acquire() as lease, patch.object(pc_ui, 'read_pc', side_effect=lambda *a, **kw: next(exit_views)):
            self.assertEqual(self.task.recover_daily(None, lease, self.gateway, exit_page=True, pending=None), 'home')
        self.assertEqual(self.sent, ['Esc'])

    def test_pending_escape_delayed_by_1_1_seconds_does_not_reopen_menu(self):
        self.native.clickable = self.native.check
        due = []

        def press(guard):
            guard()
            self.sent.append('Esc')
            due.append(self.now + 1.1)

        def sleep(seconds):
            self.now += seconds
            while due and due[0] <= self.now:
                due.pop(0)
                self.here = '世界' if self.here == '菜单' else '菜单'

        self.task.sleep = sleep
        self.native.send_reward_esc = press
        with self.leases.acquire() as lease:
            result = self.task.recover_daily(None, lease, self.gateway, exit_page=self.mail.pending_exit_page)
        self.assertEqual((result, self.here, self.sent, due), ('home', '世界', ['Esc'], []))

    def test_pending_retry_waits_for_late_menu_before_handoff(self):
        from src.daily_flow.modules.pc_ui import PENDING_EXIT

        self.native.clickable = self.native.check
        self.here = '邮件'
        self.views['邮件'] = Snapshot(PENDING_EXIT, payload=('邮件',))
        self.pages_after_esc([], ['世界']*31 + ['菜单'])
        with self.leases.acquire() as lease:
            result = self.task.recover_daily(self.mail, lease, self.gateway, exit_page=self.mail.pending_exit_page)
        self.assertEqual((result, self.here, self.sent), ('menu', '菜单', ['Esc', 'Esc']))
        self.assertGreaterEqual(self.task.executor.next_frame.call_count - self.esc_at[-1], 35)

    def test_pending_retry_accepts_menu_jitter_but_not_state_or_page_changes(self):
        from src.daily_flow.modules.pc_ui import PENDING_EXIT

        self.native.clickable = self.native.check
        self.views['邮件'] = Snapshot(PENDING_EXIT, payload=('邮件',))
        self.views['微移'] = page(MENU, (Target('mail_entry', (1416, 325)),))
        self.views['偏移'] = page(MENU, (Target('mail_entry', (1417, 326)),))
        self.views['变化'] = page(MENU, self.views['菜单'].targets[1:], ('changed',))
        for alternate in ('微移', '偏移', '变化', '世界'):
            with self.subTest(alternate=alternate):
                self.sent.clear()
                self.here = '邮件'
                self.pages_after_esc([], ['菜单', alternate] * 25)
                with self.leases.acquire() as lease:
                    result = self.task.recover_daily(self.mail, lease, self.gateway, exit_page=self.mail.pending_exit_page)
                self.assertEqual(self.sent, ['Esc', 'Esc'])
                reads = self.task.executor.next_frame.call_count - self.esc_at[-1]
                self.assertEqual((result, reads), ('menu', 33) if alternate == '微移' else (None, 48))

    def test_start_daily_skips_modal_dialog(self):
        self.start_on('邮件')
        with patch('src.daily_flow.mode_prompt.dialog_buttons', return_value=True), \
                patch('src.daily_flow.modules.go_home.full_page', side_effect=AssertionError('弹窗不应走 full_page')):
            with self.leases.acquire() as lease:
                self.task.start_daily(lease, self.gateway, {}, lambda: True)

    def test_hotel_preview_uses_single_unit_only_when_fallback_is_enabled(self):
        from src.tasks.DailyUnifiedTask import preview
        from src.daily_flow import reward_budget as rb
        shared = rb.SharedBudget.start({rb.ENABLED: True, rb.ENERGY_LIMIT: 60})
        est = SimpleNamespace(cost=30, max_energy=0)
        hotel = SimpleNamespace(config={'自动领取宝箱奖励': True, '领奖倍率': '双倍领取'})
        with patch('src.daily_flow.extras.task_of', return_value=hotel):
            for fallback, cost in ((False, 0), (True, 60)):
                hotel.config['精力不足双倍时改领单倍'] = fallback
                self.assertIn(f'预计最多消耗 {cost}', next(preview(self.task, {'希尔伯特旅馆': True}, shared, est)))

    def test_preview_tolerates_malformed_extra_config(self):
        from src.tasks.DailyUnifiedTask import preview
        from src.daily_flow import reward_budget

        shared = reward_budget.SharedBudget.start({reward_budget.ENABLED: True})
        est = SimpleNamespace(cost=30, max_energy=0)
        bad_extra = SimpleNamespace(config=None)
        bad_hunt = SimpleNamespace(config={'刷取地点': 123})
        with patch('src.daily_flow.extras.chosen', return_value=('希尔伯特旅馆', '自动刷狼人')), \
                patch('src.daily_flow.extras.task_of', side_effect=lambda _d, k: bad_extra if k == '希尔伯特旅馆' else bad_hunt):
            lines = list(preview(self.task, {}, shared, est))
        self.assertEqual(len(lines), 2)

    def test_second_page_single_frame_miss_rechecks_and_continues(self):
        # 已按过一次 Esc（履迹 -> 邮件），退邮件前单帧漏认，原地重读两帧恢复后继续退回，不升级 hard_stop。
        self.start_on('履迹')
        self.pages_after_esc(['邮件', '邮件', '未知', '邮件', '邮件'], ['菜单', '菜单'])
        report = self.daily(self.later)
        self.assertFalse(report.round_stopped)
        self.assertIsNone(INTERRUPTIONS.hard_stop)
        self.assertEqual((self.sent, self.later.calls), (['Esc', 'Esc'], 1))

    def test_world_only_menu_single_frame_miss_recovers_and_accepts_home(self):
        from src.daily_flow.modules.go_home import DailyHome

        # 1) 已发过一次 Esc 退到菜单后，world_only 按 Esc 前单帧漏认，两帧恢复菜单后正常退回大世界。
        self.start_on('履迹')
        self.pages_after_esc(['菜单', '菜单', '未知', '菜单', '菜单'], ['世界', '世界'])
        with self.leases.acquire() as lease:
            home = DailyHome(self.task, self.native, lease, self.journal, lambda: None)
            self.assertEqual(home.run(world_only=True), HOME)
        self.assertIsNone(INTERRUPTIONS.hard_stop)
        self.assertEqual(self.sent, ['Esc', 'Esc'])

        # 2) world_only 按 Esc 前画面已自行切到大世界，顺势接受，不重复按 Esc。
        self.sent.clear()
        self.start_on('履迹')
        self.pages_after_esc(['菜单', '菜单', '世界', '世界', '世界'], ['菜单', '菜单'])
        with self.leases.acquire() as lease:
            home = DailyHome(self.task, self.native, lease, self.journal, lambda: None)
            self.assertEqual(home.run(world_only=True), HOME)
        self.assertIsNone(INTERRUPTIONS.hard_stop)
        self.assertEqual(self.sent, ['Esc'])

    def test_retry_after_miss_keeps_settled_wait_and_sent_state(self):
        # 补按过 Esc（retried=True）后在下一页复核遇到单帧漏认，原地重读到菜单时仍须做补按后的稳定等待。
        self.start_on('履迹')
        self.later.supports_menu = True
        self.pages_after_esc(['履迹', '履迹', '履迹'], ['邮件', '邮件', '未知', '菜单', '菜单'] + ['菜单']*40)
        report = self.daily(self.later)
        self.assertFalse(report.round_stopped)
        self.assertEqual((self.sent, self.later.calls), (['Esc', 'Esc'], 1))
        self.assertGreaterEqual(self.task.executor.next_frame.call_count - self.esc_at[-1], 36)

    def test_loading_during_presend_recheck_never_repeats_escape_on_the_old_page(self):
        from src.daily_flow.modules import go_home

        for gap in (['加载'], ['未知', '加载']):
            with self.subTest(gap=gap):
                self.sent.clear()
                self.start_on('履迹')
                self.pages_after_esc(['履迹', '履迹', *gap, '履迹', '履迹', '世界', '世界'], ['世界']*40)
                with self.leases.acquire() as lease, patch.object(
                        go_home, 'loading_percent', lambda *_: '40%' if self.here == '加载' else None):
                    home = go_home.DailyHome(self.task, self.native, lease, self.journal, lambda: None)
                    self.assertEqual(home.run(), HOME)
                self.assertEqual(self.sent, ['Esc'])
                self.assertFalse(home.retried)

    def test_slow_last_recheck_cannot_authorize_another_escape(self):
        from src.daily_flow.modules.go_home import DailyHome

        self.start_on('履迹')
        self.pages_after_esc(['邮件', '邮件', '未知', '邮件', '邮件'], ['世界']*40)
        with self.leases.acquire() as lease:
            home = DailyHome(self.task, self.native, lease, self.journal, lambda: None)
            capture = home.frame

            def slow():
                frame = capture()
                if len(self.sent) == 1 and self.task.executor.next_frame.call_count == 8:
                    self.now += 2.5
                return frame

            with patch.object(home, 'frame', slow), self.assertRaisesRegex(RuntimeError, '没有退回大世界'):
                home.run()
        self.assertEqual(self.sent, ['Esc'])

    def test_persistent_miss_or_obstruction_after_sent_stops_at_recheck_deadline(self):
        from src.daily_flow.modules import go_home
        from src.daily_flow.modules.go_home import DailyHome

        # 1) 已发过一次 Esc 后持续漏认，限时重读到时限才升级 hard_stop，不再多按 Esc。
        self.start_on('履迹')
        self.now = 0.0
        self.pages_after_esc(['邮件', '邮件', '未知'])
        with self.leases.acquire() as lease:
            home = DailyHome(self.task, self.native, lease, self.journal, lambda: None)
            with self.assertRaisesRegex(RuntimeError, '没有退回大世界'):
                home.run()
        self.assertEqual(self.sent, ['Esc'])
        self.assertEqual(INTERRUPTIONS.hard_stop, '没有退回大世界')
        self.assertGreaterEqual(self.now, 4.0)  # 1.5s 过场 + 2.5s 复核时限
        self.assertLess(self.now, 6.0)

        # 2) 来回刷新（邮件/未知交替）共用同一截止时间，不无限延期，也不多按 Esc。
        INTERRUPTIONS.clear()
        self.sent.clear()
        self.now = 0.0
        self.start_on('履迹')
        self.pages_after_esc(['邮件', '邮件', '未知'] + ['邮件', '未知'] * 30)
        with self.leases.acquire() as lease:
            home = DailyHome(self.task, self.native, lease, self.journal, lambda: None)
            with self.assertRaisesRegex(RuntimeError, '没有退回大世界'):
                home.run()
        self.assertEqual(self.sent, ['Esc'])
        self.assertEqual(INTERRUPTIONS.hard_stop, '没有退回大世界')
        self.assertGreaterEqual(self.now, 4.0)
        self.assertLess(self.now, 6.0)

        # 3) world_only 菜单上持续存在遮挡弹窗时，重读到时限仍不发送 Esc。
        INTERRUPTIONS.clear()
        self.sent.clear()
        self.now = 0.0
        self.start_on('履迹')
        self.pages_after_esc(['菜单', '菜单'])
        with self.leases.acquire() as lease, patch.object(go_home, 'obstructed', return_value=True):
            home = DailyHome(self.task, self.native, lease, self.journal, lambda: None)
            with self.assertRaisesRegex(RuntimeError, '没有退回大世界'):
                home.run(world_only=True)
        self.assertEqual(self.sent, ['Esc'])
        self.assertEqual(INTERRUPTIONS.hard_stop, '没有退回大世界')
        self.assertGreaterEqual(self.now, 4.0)
        self.assertLess(self.now, 6.0)
