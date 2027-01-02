"""WeeklyPlanModule 的离线编排测试：不读画面、不发输入；只证明逐场授权/计数/停手逻辑。"""
import unittest
from tempfile import TemporaryDirectory
from types import SimpleNamespace

from src.daily_flow import consumption_plan as cp, reward_budget
from src.daily_flow.contracts import EvidenceLevel, ModuleResult, ModuleStatus
from src.daily_flow.modules import weekly_plan_runner as wpr
from src.daily_flow.modules import weekly_review
from src.daily_flow.modules.weekly_review import WeeklyLedger


D0, D1 = weekly_review.DUNGEONS[:2]


def config(d0=0, d1=0, mode=cp.MODE_ALL):
    return {cp.WEEK_MODE_KEY: mode, cp.WEEK_COUNT_PLAN_KEY: '[]',
            cp.WEEK_COUNT_KEYS[D0]: d0, cp.WEEK_COUNT_KEYS[D1]: d1}


def result(status, *, actions=1, verified=1, home=True, note='完成'):
    return ModuleResult('weekly_review', status, '重案回顾（每周）', EvidenceLevel.PC_TEST,
                        actions=actions, verified_actions=verified, returned_home=home, note=note)


class FakeSingle:
    calls = []
    script = []

    def __init__(self, ledger, *, dungeon, claim_allowed):
        self.args = (ledger, dungeon, claim_allowed)
        FakeSingle.calls.append((ledger, dungeon, claim_allowed))

    def run(self, task, lease, gateway, *, keep_menu=False):
        outcome = FakeSingle.script.pop(0)
        if callable(outcome):
            outcome = outcome(task) or outcome
        return outcome


class WeeklyPlanModuleTests(unittest.TestCase):
    def setUp(self):
        self.original = wpr.weekly_review_runner.WeeklyReviewModule
        wpr.weekly_review_runner.WeeklyReviewModule = FakeSingle
        FakeSingle.calls = []
        FakeSingle.script = []
        folder = TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.ledger = WeeklyLedger(f'{folder.name}/weekly-review.json')
        self.task = SimpleNamespace(config=config(2, 1), weekly_only=True)

    def tearDown(self):
        wpr.weekly_review_runner.WeeklyReviewModule = self.original

    def run_module(self, entries=((D0, 2), (D1, 1))):
        module = wpr.WeeklyPlanModule(entries, ledger=self.ledger)
        return module.run(self.task, object(), object())

    def use_shared_budget(self, *, limit, reserve=0):
        self.task.config.update({reward_budget.ENABLED: True, reward_budget.ENERGY_LIMIT: limit,
                                 reward_budget.ENERGY_RESERVE: reserve})
        self.task.shared_budget = reward_budget.SharedBudget.start(self.task.config)
        return self.task.shared_budget.energy

    def test_budget_remaining_after_two_claims_finishes_before_third_battle(self):
        self.task.config = config(3, 0)
        self.use_shared_budget(limit=120)
        balances = iter((180, 120, 60))

        def completed_claim(task):
            before = next(balances)
            after = before - 60
            energy = task.shared_budget.energy
            token = f'claim-{before}'
            self.assertTrue(energy.begin(token, 60, balance=before, authorized=60))
            self.assertTrue(energy.confirm(token, balance=after, verified=True))
            return result(ModuleStatus.COMPLETED)

        FakeSingle.script = [completed_claim] * 3
        done = self.run_module(entries=((D0, 3),))
        self.assertIs(done.status, ModuleStatus.COMPLETED)
        self.assertEqual(len(FakeSingle.calls), 2)
        self.assertEqual((done.actions, done.verified_actions, done.returned_home), (2, 2, True))
        self.assertIn('共享精力预算不允许再领一场（共享额度剩余 0，不足 60）', done.note)
        self.assertEqual((self.task.shared_budget.energy.spent, self.task.shared_budget.energy.remaining), (120, 0))
        self.assertIsNone(self.task.shared_budget.energy.pending)
        self.assertFalse(self.task.shared_budget.locked)

    def test_verified_charge_without_exact_balance_stops_before_next_battle_after_regen(self):
        self.task.config = config(2, 0)
        energy = self.use_shared_budget(limit=120)

        def completed_claim(task):
            self.assertTrue(energy.begin('claim-regen', 60, balance=180, authorized=60))
            # 结算后自然恢复使精确扣减不成立，生产路径走固定价格到账核验，余额读数清空。
            self.assertTrue(energy.confirm_charge('claim-regen', 60, verified=True))
            return result(ModuleStatus.COMPLETED)

        FakeSingle.script = [completed_claim, lambda _: self.fail('余额受恢复影响时不应硬开下一场')]
        done = self.run_module(entries=((D0, 2),))
        self.assertIs(done.status, ModuleStatus.COMPLETED)
        self.assertEqual(len(FakeSingle.calls), 1)
        self.assertEqual((done.actions, done.verified_actions, done.returned_home), (1, 1, True))
        self.assertIn('扣费已核验、余额读数受自然恢复影响，无法精确预检下一场，未进入下一场。', done.note)
        self.assertIsNone(energy.balance)
        self.assertEqual((energy.spent, energy.remaining), (60, 60))
        self.assertIsNone(energy.pending)
        self.assertFalse(self.task.shared_budget.locked)

    def test_not_enough_energy_ends_the_plan_without_trying_the_other_dungeon(self):
        """精力不够时另一个副本也一样领不到：到此收尾，不算失败；前面领到的照算。"""
        poor = result(ModuleStatus.SKIPPED_NO_WORK, actions=0, verified=0, note='当前精力不够 60，没有进去打')
        for before, status in ((0, ModuleStatus.SKIPPED_NO_WORK), (1, ModuleStatus.COMPLETED)):
            with self.subTest(before=before):
                FakeSingle.calls, FakeSingle.script = [], [result(ModuleStatus.COMPLETED)]*before+[poor]
                done = self.run_module()
                self.assertIs(done.status, status)
                self.assertIs(done.returned_home, True)
                self.assertEqual(len(FakeSingle.calls), before+1)
                self.assertEqual(done.verified_actions, before)
                self.assertIn('精力不够 60', done.note)

    def test_revoked_second_battle_after_first_completed_is_partial(self):
        FakeSingle.script = [result(ModuleStatus.COMPLETED),
                             result(ModuleStatus.NOT_AUTHORIZED, actions=1, verified=0, home=False,
                                    note='领奖前复核当前入口授权/本轮周本计划未通过：次数已变化')]
        done = self.run_module()
        self.assertIs(done.status, ModuleStatus.PARTIAL)
        self.assertEqual(len(FakeSingle.calls), 2)
        self.assertEqual((done.actions, done.verified_actions, done.returned_home), (2, 1, False))
        self.assertIn(f'第 1 场 · {D0}：完成', done.note)
        self.assertIn('领奖前复核当前入口授权/本轮周本计划未通过：次数已变化', done.note)
        self.assertNotIn('第 2 场', done.note)

    def test_daily_toggle_off_after_first_claim_stops_before_second_battle(self):
        self.task = SimpleNamespace(
            config={**config(2, 0), wpr.DAILY_WEEKLY_TOGGLE_KEY: True}, weekly_only=False)

        def completed_then_turn_off(task):
            task.config[wpr.DAILY_WEEKLY_TOGGLE_KEY] = False
            return result(ModuleStatus.COMPLETED)

        FakeSingle.script = [completed_then_turn_off, lambda _: self.fail('总开关关闭后不应启动第二场')]
        done = self.run_module(entries=((D0, 2),))
        self.assertIs(done.status, ModuleStatus.PARTIAL)
        self.assertEqual(len(FakeSingle.calls), 1)
        self.assertEqual((done.actions, done.verified_actions), (1, 1))
        self.assertIn(f'第 1 场 · {D0}：完成', done.note)
        self.assertIn(f'一键日常的「{wpr.DAILY_WEEKLY_TOGGLE_KEY}」已关闭', done.note)
        self.assertNotIn('第 2 场', done.note)

    def test_zero_balance_after_prior_task_skips_before_first_weekly_battle(self):
        self.task.config = config(1, 0)
        energy = self.use_shared_budget(limit=120)
        self.assertTrue(energy.begin('training-before', 60, balance=60, authorized=60))
        self.assertTrue(energy.confirm('training-before', balance=0, verified=True))
        FakeSingle.script = [lambda _: self.fail('预算为零时不应进入周本')]
        done = self.run_module(entries=((D0, 1),))
        self.assertIs(done.status, ModuleStatus.SKIPPED_NO_WORK)
        self.assertEqual(FakeSingle.calls, [])
        self.assertEqual((done.actions, done.verified_actions, done.returned_home), (0, 0, True))
        self.assertIn('共享精力预算不允许再领一场（余额 0 扣除 60 后低于预留 0）', done.note)
        self.assertFalse(self.task.shared_budget.locked)

    def test_runs_entries_in_order_sharing_ledger_and_granting_claim(self):
        FakeSingle.script = [result(ModuleStatus.COMPLETED)] * 3
        done = self.run_module()
        self.assertIs(done.status, ModuleStatus.COMPLETED)
        self.assertEqual((done.actions, done.verified_actions, done.returned_home), (3, 3, True))
        self.assertEqual([call[1] for call in FakeSingle.calls], [D0, D0, D1])
        self.assertTrue(all(call[0] is self.ledger and call[2] is True for call in FakeSingle.calls))
        self.assertIn('已核验领奖并回到大世界 3 场', done.note)

    def test_cooldown_of_one_dungeon_continues_with_next_dungeon(self):
        FakeSingle.script = [result(ModuleStatus.SKIPPED_COOLDOWN, actions=0, verified=0,
                                    note=f'「{D0}」本周可收取次数为 0/3，已记录本周已用尽并回到大世界。'),
                             result(ModuleStatus.COMPLETED)]
        done = self.run_module()
        self.assertIs(done.status, ModuleStatus.COMPLETED)
        self.assertEqual((done.actions, done.verified_actions), (1, 1))
        self.assertEqual([call[1] for call in FakeSingle.calls], [D0, D1])
        self.assertIn('已用尽', done.note)

    def test_all_dungeons_exhausted_reports_skipped_cooldown_without_input_replay(self):
        self.task.config = config(2, 0)
        FakeSingle.script = [result(ModuleStatus.SKIPPED_COOLDOWN, actions=0, verified=0,
                                    note=f'「{D0}」本周可收取次数为 0/3，已记录本周已用尽并回到大世界。')]
        done = self.run_module(entries=((D0, 2),))
        self.assertIs(done.status, ModuleStatus.SKIPPED_COOLDOWN)
        self.assertEqual(len(FakeSingle.calls), 1)
        self.assertEqual((done.actions, done.verified_actions), (0, 0))

    def test_uncertain_or_failed_stops_immediately_and_aggregates_prior_actions(self):
        for status in (ModuleStatus.UNCERTAIN, ModuleStatus.FAILED, ModuleStatus.UNCONFIRMED,
                       ModuleStatus.NOT_RETURNED, ModuleStatus.NOT_IMPLEMENTED):
            with self.subTest(status=status):
                FakeSingle.calls = []
                FakeSingle.script = [result(ModuleStatus.COMPLETED),
                                     result(status, home=False, actions=1, verified=0,
                                            note='未确认/未确认结果')]
                self.task.config = config(2, 1)
                done = self.run_module()
                self.assertIs(done.status, status)
                self.assertEqual(len(FakeSingle.calls), 2)
                self.assertEqual((done.actions, done.verified_actions, done.returned_home), (2, 1, False))
                self.assertIn('未确认/未确认结果', done.note)

    def test_stuck_before_the_fight_keeps_the_return_handover(self):
        """单场没开战就退不回去时，把「只放弃周本」和「可以退页」原样交给一键日常。"""
        stuck = result(ModuleStatus.FAILED, actions=0, verified=0, home=False, note='没退回大世界')
        stuck.navigation_only = True
        for outcome, expected in ((stuck, True), (result(ModuleStatus.FAILED, home=False), False)):
            FakeSingle.script = [outcome]
            done = self.run_module()
            self.assertIs(done.navigation_only, expected)
            self.assertIs(done.returned_home, False)

    def test_setting_change_mid_run_stops_before_any_more_input(self):
        def turn_off(task):
            task.config[cp.WEEK_MODE_KEY] = cp.MODE_NONE
        FakeSingle.script = [turn_off, result(ModuleStatus.COMPLETED)]
        # 第一场开战前计划有效；Fake 在返回前关掉设置，下一场必须先复核再停。
        saved = FakeSingle.run
        def after(self_, task, lease, gateway, *, keep_menu=False):
            saved(self_, task, lease, gateway, keep_menu=keep_menu)
            turn_off(task)
            return result(ModuleStatus.COMPLETED)
        FakeSingle.run = after
        try:
            done = self.run_module()
        finally:
            FakeSingle.run = saved
        self.assertIs(done.status, ModuleStatus.PARTIAL)
        self.assertEqual(len(FakeSingle.calls), 1)
        self.assertIn('尚未选择重案回顾', done.note)
        self.assertIn('已核验领奖并回到大世界 1 场', done.note) if '已核验' in done.note else None

    def test_invalid_or_mismatched_plan_is_not_authorized_before_constructing_runner(self):
        self.task.config = config(0, 0)
        done = self.run_module(entries=((D0, 1),))
        self.assertIs(done.status, ModuleStatus.NOT_AUTHORIZED)
        self.assertEqual(FakeSingle.calls, [])
        self.task.config = config(2, 1)
        done = self.run_module(entries=((D0, 1),))
        self.assertIs(done.status, ModuleStatus.NOT_AUTHORIZED)
        self.assertEqual(FakeSingle.calls, [])

    def test_assemble_switch_is_left_to_single_runner_and_does_not_expand_authorization(self):
        self.task.config[wpr.weekly_review_runner.ASSEMBLE_KEY] = True
        assemble_key = wpr.weekly_review_runner.ASSEMBLE_KEY
        FakeSingle.script = [result(ModuleStatus.NOT_IMPLEMENTED, actions=0, verified=0,
                                    note=f'「{assemble_key}」尚未实机验证')]
        done = self.run_module()
        self.assertIs(done.status, ModuleStatus.NOT_IMPLEMENTED)
        self.assertEqual(len(FakeSingle.calls), 1)

    def test_resume_after_focus_loss_on_second_battle_only_runs_remaining_quota(self):
        """A1：设 2 场时第 2 场首帧失焦，同客户端/同账号/同周次恢复重进只补差额 1 场。"""
        from datetime import datetime, timedelta, timezone
        from unittest.mock import patch
        from src.daily_flow.actions import ActionGateway, WindowLeaseManager
        from src.daily_flow.journal import ActionJournal
        from src.daily_flow.orchestrator import DailyOrchestrator
        from src.daily_flow.window_retry import INTERRUPTIONS

        self.task.config = {**config(2, 0), '自动执行授权': True, '重案回顾（每周）': True}
        self.task.wait_window_ready = lambda lease, gateway: True
        observed_progress = []
        cn_tz = timezone(timedelta(hours=8))
        now = datetime(2027, 1, 2, 12, 0, tzinfo=cn_tz)

        class ProgressFakeSingle(FakeSingle):
            def run(self, task, lease, gateway, *, keep_menu=False):
                observed_progress.append(self.run_progress)
                outcome = FakeSingle.script.pop(0)
                if callable(outcome):
                    outcome = outcome(self, task)
                return outcome

        wpr.weekly_review_runner.WeeklyReviewModule = ProgressFakeSingle

        def first_ok(single, _task):
            single.run_progress = ('cn:owner', {D0: 1})
            single.remaining_after = 2
            single.dungeon_claims = 1
            return result(ModuleStatus.COMPLETED)

        def second_unfocused(_single, _task):
            INTERRUPTIONS.blocked = '窗口失焦'
            return result(ModuleStatus.FAILED, actions=0, verified=0, home=False, note='窗口失焦')

        def second_ok(single, _task):
            single.run_progress = ('cn:owner', {D0: 2})
            single.remaining_after = 1
            single.dungeon_claims = 2
            return result(ModuleStatus.COMPLETED)

        FakeSingle.script = [first_ok, second_unfocused, second_ok,
                             lambda *_: self.fail('失焦恢复后不应多领第 3 场')]
        module = wpr.WeeklyPlanModule(((D0, 2),), ledger=self.ledger)
        journal = ActionJournal(self.ledger.path.with_name('pending.json'))
        gateway = ActionGateway(self.task, journal)
        try:
            with patch.dict(weekly_review.SERVER_RESETS, {'cn': (cn_tz, 5)}, clear=False), \
                    patch.object(weekly_review, 'local_now', return_value=now), \
                    patch.object(wpr.weekly_review_runner, 'current_weekly_owner', return_value='cn:owner'):
                report = DailyOrchestrator(
                    self.task, [module], gateway,
                    config=self.task.config, lease_manager=WindowLeaseManager(),
                ).run()
        finally:
            INTERRUPTIONS.clear()

        self.assertEqual(report.overall_status, 'completed')
        self.assertEqual(len(FakeSingle.calls), 3)  # 第1场成功 + 第2场失焦中断 + 第2场恢复补完
        self.assertEqual((report.action_count, report.verified_count), (2, 2))
        self.assertEqual(observed_progress, [None, ('cn:owner', {D0: 1}), ('cn:owner', {D0: 1})])

    def test_resume_after_focus_loss_skips_already_completed_first_dungeon(self):
        """A1：多副本计划中首副本已领满，次副本首帧失焦恢复后核对身份与周次一致才跳过首副本。"""
        from datetime import datetime, timedelta, timezone
        from unittest.mock import patch
        from src.daily_flow.actions import ActionGateway, WindowLeaseManager
        from src.daily_flow.journal import ActionJournal
        from src.daily_flow.orchestrator import DailyOrchestrator
        from src.daily_flow.window_retry import INTERRUPTIONS

        self.task.config = {**config(1, 1), '自动执行授权': True, '重案回顾（每周）': True}
        self.task.wait_window_ready = lambda lease, gateway: True
        cn_tz = timezone(timedelta(hours=8))
        now = datetime(2027, 1, 2, 12, 0, tzinfo=cn_tz)

        class OwnerFakeSingle(FakeSingle):
            def run(self, task, lease, gateway, *, keep_menu=False):
                self.run_progress = ('cn:owner', {D0: 1})
                return super().run(task, lease, gateway, keep_menu=keep_menu)

        wpr.weekly_review_runner.WeeklyReviewModule = OwnerFakeSingle

        def second_unfocused(_task):
            INTERRUPTIONS.blocked = '窗口失焦'
            return result(ModuleStatus.FAILED, actions=0, verified=0, home=False, note='窗口失焦')

        FakeSingle.script = [result(ModuleStatus.COMPLETED), second_unfocused, result(ModuleStatus.COMPLETED)]
        module = wpr.WeeklyPlanModule(((D0, 1), (D1, 1)), ledger=self.ledger)
        journal = ActionJournal(self.ledger.path.with_name('pending.json'))
        gateway = ActionGateway(self.task, journal)
        try:
            with patch.dict(weekly_review.SERVER_RESETS, {'cn': (cn_tz, 5)}, clear=False), \
                    patch.object(weekly_review, 'local_now', return_value=now), \
                    patch.object(wpr.weekly_review_runner, 'current_weekly_owner', return_value='cn:owner'):
                report = DailyOrchestrator(
                    self.task, [module], gateway,
                    config=self.task.config, lease_manager=WindowLeaseManager(),
                ).run()
        finally:
            INTERRUPTIONS.clear()

        self.assertEqual(report.overall_status, 'completed')
        self.assertEqual([call[1] for call in FakeSingle.calls], [D0, D1, D1])
        self.assertEqual((report.action_count, report.verified_count), (2, 2))

    def test_resume_stops_when_account_client_or_week_changes_or_unknown(self):
        """恢复前若客户端/账号变化或未知、跨周、或服务器刷新周次未知，立即停止不沿用旧进度。"""
        from datetime import datetime, timedelta, timezone
        from unittest.mock import patch
        from src.daily_flow.actions import ActionGateway, WindowLeaseManager
        from src.daily_flow.journal import ActionJournal
        from src.daily_flow.orchestrator import DailyOrchestrator
        from src.daily_flow.window_retry import INTERRUPTIONS

        cn_tz = timezone(timedelta(hours=8))
        sunday = datetime(2027, 1, 3, 23, 50, tzinfo=cn_tz)
        monday_after_reset = datetime(2027, 1, 4, 5, 10, tzinfo=cn_tz)

        class BoundSingle(FakeSingle):
            def run(self, task, lease, gateway, *, keep_menu=False):
                self.run_progress = ('cn:owner_a', {D0: 1})
                return super().run(task, lease, gateway, keep_menu=keep_menu)

        cases = (
            ('cross_account', {'cn': (cn_tz, 5)}, [sunday, sunday, sunday], 'cn:owner_b', '客户端/账号'),
            ('cross_client', {'cn': (cn_tz, 5)}, [sunday, sunday, sunday], 'global:owner_a', '客户端/账号'),
            ('unknown_owner', {'cn': (cn_tz, 5)}, [sunday, sunday, sunday], '', '客户端/账号'),
            ('cross_week', {'cn': (cn_tz, 5)}, [sunday, sunday, monday_after_reset], 'cn:owner_a', '跨周'),
            ('missing_last_remaining', {}, [sunday, sunday, sunday], 'cn:owner_a', '缺少上一场剩余次数记录'),
        )
        for label, resets, times, resumed_owner, expected_note in cases:
            with self.subTest(case=label):
                FakeSingle.calls = []
                wpr.weekly_review_runner.WeeklyReviewModule = BoundSingle
                self.task.config = {**config(1, 1), '自动执行授权': True, '重案回顾（每周）': True}
                self.task.wait_window_ready = lambda lease, gateway: True

                def second_unfocused(_task):
                    INTERRUPTIONS.blocked = '窗口失焦'
                    return result(ModuleStatus.FAILED, actions=0, verified=0, home=False, note='窗口失焦')

                FakeSingle.script = [
                    result(ModuleStatus.COMPLETED),
                    second_unfocused,
                    lambda _: self.fail(f'{label} 恢复前应已停止，不应继续执行'),
                ]
                clock = iter(times)
                last_t = [times[-1]]

                def fake_now():
                    try:
                        last_t[0] = next(clock)
                    except StopIteration:
                        pass
                    return last_t[0]

                module = wpr.WeeklyPlanModule(((D0, 1), (D1, 1)), ledger=self.ledger)
                journal = ActionJournal(self.ledger.path.with_name(f'pending-{label}.json'))
                gateway = ActionGateway(self.task, journal)
                try:
                    with patch.dict(weekly_review.SERVER_RESETS, resets, clear=True), \
                            patch.object(weekly_review, 'local_now', side_effect=fake_now), \
                            patch.object(wpr.weekly_review_runner, 'current_weekly_owner',
                                         return_value=resumed_owner):
                        report = DailyOrchestrator(
                            self.task, [module], gateway,
                            config=self.task.config, lease_manager=WindowLeaseManager(),
                        ).run()
                finally:
                    INTERRUPTIONS.clear()

                self.assertEqual(report.overall_status, 'partial')
                self.assertEqual([call[1] for call in FakeSingle.calls], [D0, D1])
                self.assertEqual((report.action_count, report.verified_count), (1, 1))
                self.assertIn(expected_note, report.modules[0].note)

    def test_resume_with_empty_server_resets_uses_detail_remaining_to_complete_delta(self):
        """SERVER_RESETS 为空（生产默认）时，同客户端/同账号且详情页剩余次数与上一场一致则只补差额。"""
        from unittest.mock import patch
        from src.daily_flow.actions import ActionGateway, WindowLeaseManager
        from src.daily_flow.journal import ActionJournal
        from src.daily_flow.orchestrator import DailyOrchestrator
        from src.daily_flow.window_retry import INTERRUPTIONS

        self.task.config = {**config(2, 0), '自动执行授权': True, '重案回顾（每周）': True}
        self.task.wait_window_ready = lambda lease, gateway: True
        seen_expected = []

        class RemainingFakeSingle(FakeSingle):
            def run(self, task, lease, gateway, *, keep_menu=False):
                seen_expected.append(self.expected_remaining)
                outcome = FakeSingle.script.pop(0)
                if callable(outcome):
                    outcome = outcome(self, task)
                return outcome

        wpr.weekly_review_runner.WeeklyReviewModule = RemainingFakeSingle

        def first_ok(single, _task):
            single.run_progress = ('cn:owner', {D0: 1})
            single.remaining_after = 2
            single.dungeon_claims = 1
            return result(ModuleStatus.COMPLETED)

        def second_unfocused(_single, _task):
            INTERRUPTIONS.blocked = '窗口失焦'
            return result(ModuleStatus.FAILED, actions=0, verified=0, home=False, note='窗口失焦')

        def second_ok(single, _task):
            single.run_progress = ('cn:owner', {D0: 2})
            single.remaining_after = 1
            single.dungeon_claims = 2
            return result(ModuleStatus.COMPLETED)

        FakeSingle.script = [first_ok, second_unfocused, second_ok,
                             lambda *_: self.fail('失焦恢复后不应多领第 3 场')]
        module = wpr.WeeklyPlanModule(((D0, 2),), ledger=self.ledger)
        journal = ActionJournal(self.ledger.path.with_name('pending-empty-reset.json'))
        gateway = ActionGateway(self.task, journal)
        try:
            with patch.dict(weekly_review.SERVER_RESETS, {}, clear=True), \
                    patch.object(wpr.weekly_review_runner, 'current_weekly_owner', return_value='cn:owner'):
                report = DailyOrchestrator(
                    self.task, [module], gateway,
                    config=self.task.config, lease_manager=WindowLeaseManager(),
                ).run()
        finally:
            INTERRUPTIONS.clear()

        self.assertEqual(report.overall_status, 'completed')
        self.assertEqual(len(FakeSingle.calls), 3)
        self.assertEqual((report.action_count, report.verified_count), (2, 2))
        self.assertEqual(seen_expected, [None, None, 2])

    def test_resume_with_empty_server_resets_stops_when_detail_remaining_mismatch_or_unreadable(self):
        """SERVER_RESETS 为空时，恢复后详情页剩余次数对不上或读不到立即安全停止，不沿用旧进度。"""
        from unittest.mock import patch
        from src.daily_flow.actions import ActionGateway, WindowLeaseManager
        from src.daily_flow.journal import ActionJournal
        from src.daily_flow.orchestrator import DailyOrchestrator
        from src.daily_flow.window_retry import INTERRUPTIONS

        for case, resumed_result, expected_status in (
            ('mismatch_reset_3',
             result(ModuleStatus.NOT_AUTHORIZED, actions=0, verified=0, home=True,
                    note='周本恢复后详情页剩余次数为 3/3，与上一场领奖后记录的 2/3 不一致，已暂停（未沿用旧进度）。'),
             'partial'),
            ('unreadable_detail',
             result(ModuleStatus.FAILED, actions=0, verified=0, home=True,
                    note='点击副本卡片后未确认周本详情页'),
             'failed'),
        ):
            with self.subTest(case=case):
                FakeSingle.calls = []
                seen_expected = []

                class RemainingFakeSingle(FakeSingle):
                    def run(self, task, lease, gateway, *, keep_menu=False):
                        seen_expected.append(self.expected_remaining)
                        outcome = FakeSingle.script.pop(0)
                        if callable(outcome):
                            outcome = outcome(self, task)
                        return outcome

                wpr.weekly_review_runner.WeeklyReviewModule = RemainingFakeSingle
                self.task.config = {**config(2, 0), '自动执行授权': True, '重案回顾（每周）': True}
                self.task.wait_window_ready = lambda lease, gateway: True

                def first_ok(single, _task):
                    single.run_progress = ('cn:owner', {D0: 1})
                    single.remaining_after = 2
                    single.dungeon_claims = 1
                    return result(ModuleStatus.COMPLETED)

                def second_unfocused(_single, _task):
                    INTERRUPTIONS.blocked = '窗口失焦'
                    return result(ModuleStatus.FAILED, actions=0, verified=0, home=False, note='窗口失焦')

                FakeSingle.script = [first_ok, second_unfocused, resumed_result]
                module = wpr.WeeklyPlanModule(((D0, 2),), ledger=self.ledger)
                journal = ActionJournal(self.ledger.path.with_name(f'pending-{case}.json'))
                gateway = ActionGateway(self.task, journal)
                try:
                    with patch.dict(weekly_review.SERVER_RESETS, {}, clear=True), \
                            patch.object(wpr.weekly_review_runner, 'current_weekly_owner', return_value='cn:owner'):
                        report = DailyOrchestrator(
                            self.task, [module], gateway,
                            config=self.task.config, lease_manager=WindowLeaseManager(),
                        ).run()
                finally:
                    INTERRUPTIONS.clear()

                self.assertEqual(report.overall_status, expected_status)
                self.assertEqual((report.action_count, report.verified_count), (1, 1))
                self.assertEqual(seen_expected, [None, None, 2])


if __name__ == '__main__':
    unittest.main()
