"""未确认按操作隔离。只在临时目录落盘，恢复结果和输入驱动由测试提供。"""
from types import SimpleNamespace
from unittest.mock import Mock, patch

from src.daily_flow.actions import ActionGateway
from src.daily_flow.contracts import ActionPlan, ModuleResult, ModuleStatus
from src.daily_flow.journal import (list_pending_records)
from src.daily_flow.orchestrator import DailyOrchestrator
from src.daily_flow.report import format_results
from src.daily_flow.window_retry import INTERRUPTIONS, hard_stop
from tests.test_daily_flow import FakeModule
from tests.test_pending_records import next_round, Fixture, vine_record


def plan(module, action, page, key):
    return ActionPlan(module, action, page, key, '等待新画面', mutating=True)


MAIL = plan('mail', 'mail-1', 'reward_mail', 'mail_all')
SIGN = plan('signin', 'signin-2', 'reward_sign', 'signin_claim')
GIFT = plan('gift', 'gift_buy', 'gift_shop', 'gift_shop_confirm')
DOUBLE = plan('training', 'training_reward', 'double', 'training_confirm')
POTION = plan('training', 'energy_potion', 'amount', 'energy_confirm')
HOTEL = plan('hotel', 'hotel_reward', 'result', '双倍领取')


class Doubt(FakeModule):
    def __init__(self, claim, title, after=None):
        super().__init__(claim.module_id, title)
        self.claim, self.after = claim, after

    def run(self, task, lease, gateway, **options):
        journal = gateway.journal
        token = journal.begin(self.claim)
        self.calls += 1
        journal.mark_uncertain(token, '未看到到账')
        if self.after:
            self.after(journal)
        # 即使模块自称已回到大世界，编排器也要另取新画面。
        return ModuleResult(self.module_id, ModuleStatus.UNCERTAIN, self.title, self.evidence_level,
                            actions=1, returned_home=True, note='未看到到账')


class Daily(Fixture):
    def setUp(self):
        super().setUp()
        self.addCleanup(INTERRUPTIONS.clear)
        self.task = SimpleNamespace(config={'自动执行授权': True}, recover_daily=Mock(return_value='home'))
        self.gateway = ActionGateway(self.task, self.journal)
        self.mail = Doubt(MAIL, '邮件')
        self.gift = Doubt(GIFT, '每日送礼')
        self.free = FakeModule('roam', '城中漫游')

    def daily(self, *items):
        report = DailyOrchestrator(self.task, items, self.gateway, lease_manager=self.leases).run()
        self.assertIs(self.gateway.journal, self.journal)
        self.assertTrue(report.pending)
        self.assertEqual(report.overall_status, 'uncertain')
        return report

    def test_existing_lock_and_failed_first_check_do_not_claim_progress(self):
        journal = self.journal.for_module('hotel')
        journal.mark_uncertain(journal.begin(HOTEL), '等待核对')
        before = self.tree()
        estate = FakeModule('estate', '城市地产', result=ModuleResult(
            'estate', ModuleStatus.FAILED, '城市地产', returned_home=False, note='起始页未知，未发送输入'))
        self.task.recover_daily.return_value = None
        report = self.daily(estate, self.free)
        self.assertEqual((estate.calls, self.free.calls, report.action_count), (1, 0, 0))
        self.assertIn('旅馆宝箱', report.lock_note)
        self.assertNotIn('其他项目已继续', report.to_observation().headline)
        self.assertIn('城市地产', report.to_observation().headline)
        self.assertEqual(set(report.locks), {'hotel'})
        self.assertEqual(self.tree(), before)

    def test_prior_lock_does_not_hide_a_successful_readonly_item(self):
        journal = self.journal.for_module('hotel')
        journal.mark_uncertain(journal.begin(HOTEL), '等待核对')
        before = self.tree()
        report = self.daily(self.free)
        self.assertEqual(report.action_count, 0)
        self.assertEqual(self.free.calls, 1)
        self.assertIn('没看清结果，本轮跳过', report.lock_note)
        self.assertEqual(set(report.locks), {'hotel'})
        self.assertEqual(self.tree(), before)

    def test_recovery_skips_energy_and_uses_next_free_menu_entry(self):
        training = Doubt(DOUBLE, '自动历练')
        hotel = Doubt(HOTEL, '旅馆宝箱')
        self.free.supports_menu = True
        self.task.recover_daily.return_value = 'menu'
        report = self.daily(training, hotel, self.free)
        self.assertIs(self.task.recover_daily.call_args.args[0], self.free)
        self.assertTrue(report.modules[0].returned_menu)
        self.assertEqual(report.modules[1].status, ModuleStatus.SKIPPED_PENDING)
        self.assertIn('已跳过', format_results(report))
        self.assertIn('跳过', report.modules[1].note)
        self.daily(hotel, training, self.free)
        self.assertEqual((training.calls, hotel.calls, self.free.calls), (1, 0, 2))

    def test_unknown_page_and_unsupported_menu_stop_this_run(self):
        for outcome in (None, 'menu', RuntimeError('页面被遮挡')):
            with self.subTest(outcome=outcome):
                self.task.recover_daily.side_effect = [outcome]
                report = self.daily(self.mail, self.free)
                self.assertFalse(report.returned_home)
                self.assertEqual(self.free.calls, 0)
                self.assertNotIn('其他项目已继续', report.to_observation().headline)
                next_round(self.journal)

    def test_stop_during_claim_or_recovery_does_not_continue(self):
        stop = '按下 F10，停止本次前台操作'
        self.mail.after = lambda journal: hard_stop(stop)
        report = self.daily(self.mail, self.free)
        self.task.recover_daily.assert_not_called()
        self.assertIn('F10', ''.join(report.notes))
        next_round(self.journal)
        self.mail.after = None
        self.task.recover_daily.side_effect = lambda *_: hard_stop(stop) and 'home'
        self.daily(self.mail, self.free)
        self.assertEqual(self.free.calls, 0)
        self.assertEqual(self.record('mail').kind, 'mail')

    def test_unselected_record_is_still_reported(self):
        self.journal.for_module('gift').begin(GIFT)
        report = self.daily()
        self.assertIn('每日送礼', report.to_observation().headline)
        self.assertNotIn('其他项目已继续', report.to_observation().headline)

    def test_shop_record_of_a_past_vine_game_does_not_mark_the_round(self):
        raw = self.write('daily-pending-vine-shop.json', vine_record())
        for items, status in ((), 'no_work'), ((self.free,), 'completed'):
            report = DailyOrchestrator(self.task, items, self.gateway, lease_manager=self.leases).run()
            self.assertEqual((report.overall_status, report.pending, report.locks), (status, False, {}))
        self.assertEqual(self.free.calls, 1)
        self.journal.for_module('gift').begin(GIFT)     # 别的记录照旧提醒
        report = self.daily(self.free)
        self.assertEqual(report.lock_note, '每日送礼没看清结果，本轮跳过。')
        self.assertEqual((self.dir / 'daily-pending-vine-shop.json').read_bytes(), raw)

class EstateExit(Fixture):
    def setUp(self):
        super().setUp()
        from src.daily_flow.modules import estate, pc_ui
        from src.estate import ESTATE, View
        from tests.test_daily_flow_estate import FakeDriver, FakeExecutor, load_task

        self.addCleanup(INTERRUPTIONS.clear)
        self.task, _ = load_task()
        self.driver = FakeDriver()
        self.task.executor = FakeExecutor(self.driver)
        self.task.executor.feature_set = None
        self.task.config = {'自动执行授权': True}
        self.task.ocr = lambda **kw: []
        self.gateway = ActionGateway(self.task, self.journal)
        self.claim = Doubt(plan('estate', 'income', ESTATE, '当前可领取'), ESTATE, self.save)
        self.claim.pending_exit_page = estate.EstateModule.pending_exit_page
        self.later = FakeModule('mail', '邮件')
        self.later.mode = 'mail'
        self.pages = [ESTATE]
        self.driver.clickable = self.driver.check
        self.driver.send_reward_esc = self.back
        self.enterContext(patch.object(estate, '_read_estate', new=lambda *_: (View(self.page), [], [])))
        self.enterContext(patch.object(pc_ui, 'unique_hit', new=self.hit))

    @property
    def page(self):
        return self.pages[min(len(self.driver.sent), len(self.pages)-1)]

    def hit(self, frame, features, spec, *args, **kwargs):
        marks = {'主界面': ('hud_h', 'hud_tab', 'hud_esc'), '主菜单': ('menu_anchor', 'pass_entry', 'mail_entry'),
                 '弹窗': ('obtained', 'close_text')}
        if spec.name.removeprefix('sp_auto_') in marks.get(self.page, ()):
            return (100, 100)

    def save(self, journal):
        self.original = journal.current

    def back(self, guard):
        guard()
        self.driver.sent.append('Esc')

    def run_daily(self, presses, continued=False):
        report = DailyOrchestrator(self.task, [self.claim, self.later], self.gateway, lease_manager=self.leases,
                                   propagate_exceptions=(AssertionError, AttributeError, TypeError, ImportError)).run()
        self.assertEqual(self.driver.sent, ['Esc'] * presses)
        self.assertEqual((self.claim.calls, self.later.calls), (1, int(continued)))
        self.assertEqual(report.modules[0].status, ModuleStatus.PARTIAL if continued else ModuleStatus.UNCERTAIN)
        self.assertEqual(report.overall_status, 'uncertain')
        self.assertEqual(report.round_stopped, not continued)
        self.assertEqual(report.modules[1].status, ModuleStatus.COMPLETED if continued else ModuleStatus.PENDING)
        return report

    def test_home_keeps_claim_locked_and_reports_later_work(self):
        self.pages += ['城中动向', '主菜单', '主界面']
        report = self.run_daily(3, True)
        self.assertTrue(report.returned_home)
        self.assertEqual(self.record('estate'), self.original)
        self.assertFalse(self.tree())
        for text in ('城市地产', '没看清结果，本轮跳过'):
            self.assertIn(text, report.to_observation().headline)

    def test_title_confirmed_but_amount_unreadable(self):
        from src.estate import View
        from src.estate_run import RATE, REJECT
        self.pages.append('主界面')
        with patch('src.daily_flow.modules.estate._read_estate', new=lambda *_: (View(), [], [REJECT + RATE])):
            self.run_daily(1, True)

    def test_menu_with_entry_is_enough(self):
        self.later.supports_menu = True
        self.pages.append('主菜单')
        self.assertTrue(self.run_daily(1, True).modules[0].returned_menu)

    def test_three_escapes_without_change_stop(self):
        self.assertFalse(self.run_daily(3).returned_home)
        self.assertEqual(self.record('estate'), self.original)
        self.assertFalse(self.tree())

    def test_unknown_stops_without_input(self):
        self.pages = ['未知']
        self.run_daily(0)

    def test_loading_screen_after_a_press_is_waited_out(self):
        self.pages += ['未知', '主菜单', '主界面']
        left = [12]

        def pause(_):
            if len(self.driver.sent) == 1:
                left[0] -= 1
                if not left[0]:
                    self.pages[1] = '城中动向'
        self.task.sleep.side_effect = pause
        self.assertTrue(self.run_daily(3, True).returned_home)
        self.assertEqual(self.record('estate'), self.original)
        self.assertFalse(self.tree())

    def test_unknown_page_after_a_press_never_gets_another_key(self):
        self.pages.append('未知')
        self.run_daily(1)

    def test_reward_popup_after_a_press_stops(self):
        self.pages.append('弹窗')
        self.run_daily(1)

    def test_reward_popup_over_estate_stops_without_input(self):
        self.pages = ['弹窗']
        with patch('src.daily_flow.modules.estate._read_estate', new=lambda *_: self.fail('弹窗挡住了地产')):
            self.run_daily(0)

    def test_mode_popup_is_never_auto_closed(self):
        with patch('src.daily_flow.mode_prompt.dialog_buttons', new=lambda _: True), \
                patch.object(self.task, 'next_frame') as automatic:
            self.run_daily(0)
            automatic.assert_not_called()

    def test_assist_report_over_estate_stops_without_input(self):
        with patch('src.daily_flow.modules.estate_assist_ui.page', new=lambda *_: '协助报告'):
            self.run_daily(0)

    def test_manual_takeover_between_presses(self):
        self.task.sleep.side_effect = lambda _: self.driver.sent and hard_stop('检测到手动操作键盘或鼠标')
        self.run_daily(1)

    def test_focus_lost_before_press(self):
        from src.daily_flow.window_retry import blocked

        def lose_focus(guard):
            blocked('所选窗口不在前台，已停止输入。')
            self.back(guard)
        self.driver.send_reward_esc = lose_focus
        self.run_daily(0)

    def test_timeout_before_press(self):
        def expire(guard):
            self.gateway.deadline = 0
            self.back(guard)
        self.driver.send_reward_esc = expire
        self.run_daily(0)

    def test_second_pending_stops_before_press(self):
        def another(guard):
            self.journal.for_module('gift').begin(GIFT)
            self.back(guard)
        self.driver.send_reward_esc = another
        self.run_daily(0)
        self.assertEqual(set(self.journal.scoped_records()), {'estate', 'gift'})

    def test_halt_even_on_known_page(self):
        self.claim.halt_on_failure = True
        self.run_daily(0)
        self.task.executor.next_frame.assert_not_called()

    def test_child_session_stays_read_only(self):
        self.driver.is_child_session = True
        self.run_daily(0)


class Estate(Fixture):
    def test_both_drivers_write_before_click_and_confirm_only_the_matching_record(self):
        from src.estate_input import EstateInput
        from src.estate_run import BONUS, INCOME
        from tests.test_child_session_runtime import make_adapter

        adapter, client, _ = make_adapter()
        front = SimpleNamespace(check=Mock(), size=(1920, 1080), _settle_cursor=Mock(), _cursor_tol=lambda: 0)
        for driver, methods, action in ((front, EstateInput, BONUS), (adapter.estate_input(), None, INCOME)):
            with self.subTest(action=action):
                methods = methods or type(driver)
                driver.journal = self.journal.for_module('estate')
                seen = []

                def click(*args, **kwargs):
                    seen.append(self.record('estate').operation)

                front.click = client.on_click = click
                point = (110, 400) if action == BONUS else (330, 110)
                methods.send(driver, action, (SimpleNamespace(name=action, center=lambda: point),))
                self.assertEqual(seen, ['estate:bonus' if action == BONUS else 'estate:income'])
                self.assertFalse(self.journal.has_pending())
                self.assertTrue(driver.journal.has_pending())
                with self.assertRaises(RuntimeError):
                    methods.confirmed(driver, INCOME if action == BONUS else BONUS)
                self.assertTrue(driver.journal.has_pending())
                methods.confirmed(driver, action)
                self.assertFalse(list_pending_records(self.journal))
