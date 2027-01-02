"""重案回顾的本机周进度。模拟战斗、到账和退页，使用临时账本。"""
from datetime import datetime, timedelta, timezone
import json
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import Mock, patch

from src.daily_flow import consumption_plan as cp, plain, reward_budget
from src.daily_flow.actions import ActionGateway, acquire_window_lease
from src.daily_flow.contracts import EvidenceLevel, ModuleResult, ModuleStatus
from src.daily_flow.journal import ActionJournal
from src.daily_flow.modules import weekly_plan_runner, weekly_review as wr, weekly_review_runner as runner
from src.daily_flow.orchestrator import DailyOrchestrator
from src.daily_flow.report import report_failure
from src.daily_flow.window_retry import INTERRUPTIONS, blocked
from src.look import desk_meta
from tests import test_weekly_review_runner as fixtures
from tests.test_plain import run_task

A, B = wr.DUNGEONS
TZ = timezone(timedelta(hours=8))
RESET = datetime(2027, 1, 4, 5, tzinfo=TZ)
BEFORE = RESET - timedelta(minutes=1)
FULL = '上次核对已领 3/3'
KEY = '自动重案回顾'


class WeeklyProgressTests(fixtures._FakeGameCase):
    def setUp(self):
        super().setUp()
        self.task.config.update({
            KEY: True, cp.WEEK_MODE_KEY: cp.MODE_ALL, cp.WEEK_COUNT_KEYS[A]: 2, cp.WEEK_COUNT_KEYS[B]: 1,
            reward_budget.ENABLED: True, reward_budget.ENERGY_LIMIT: 60, reward_budget.ENERGY_RESERVE: 0,
        })
        self.gateway = ActionGateway(self.task, ActionJournal(self.ledger.path.with_name('pending.json')))
        self.game.remaining = 3
        self.native.identity = SimpleNamespace(path='C:/SilverPalaceLauncherCN/game.exe')
        self.uid = self.enterContext(patch('src.daily_flow.ocr.uid', return_value='12345678'))
        self.battles = []
        self.native.click_client = self.click
        self.enterContext(patch.object(runner.combat, 'run_combat', side_effect=self.fight))
        self.enterContext(patch.object(runner, '_eternal_glow_point', side_effect=lambda _: self.game.glow))
        self.time = self.enterContext(patch.object(wr, 'local_now', return_value=BEFORE))
        self.enterContext(patch.object(wr, 'WeeklyLedger', return_value=self.ledger))

    def click(self, action, point, guard):
        if action == 'weekly_card':
            self.game.title = next(name for name, pos in runner.CARD_POINTS.items() if pos == point)
        self._click(action, point, guard)

    def fight(self, *args, **kwargs):
        self.battles.append(self.game.title)
        self.game.state = 'victory'
        self.game.glow = (960, 300)
        self.game.energy = 180
        return '战斗结束'

    def run_plan(self):
        self.task.shared_budget = reward_budget.SharedBudget.start(self.task.config)
        plan = cp.weekly_plan(self.task.config)
        module = weekly_plan_runner.WeeklyPlanModule(plan.allocations, ledger=self.ledger)
        with acquire_window_lease() as lease:
            return module.run(self.task, lease, self.gateway)

    def verified_reset(self):
        # 合成的已知规则，仅验证换算逻辑，不是国服刷新时刻的证据。
        self.enterContext(patch.dict(wr.SERVER_RESETS, {'cn': (TZ, 5)}))

    def assert_plan_paused(self):
        self.native.calls.clear()
        result = self.run_plan()
        self.assertIs(result.status, ModuleStatus.FAILED, result.note)
        self.assertIn('核对', result.note)
        self.assertTrue(result.returned_home)
        self.assertEqual((result.actions, result.verified_actions), (0, 0))
        self.assertFalse(any('weekly_enter' in call for call in self.native.calls))
        self.assertEqual(self.task.shared_budget.energy.spent, 0)

    def test_unknown_reset_same_balance_after_manual_claim_in_new_week(self):
        self.task.config[cp.WEEK_COUNT_KEYS[A]] = 1
        self.assertIsNone(wr.week_key(BEFORE, server='cn'))
        self.assertEqual(self.run_plan().verified_actions, 1)
        self.assertEqual(self.game.remaining, 2)
        self.time.return_value = RESET
        self.game.remaining = 2  # 刷新后玩家手动领了 B，余额恰好与上周领完 A 一样。
        self.assertEqual(self.ledger.entry(self.task._weekly_owner), {})
        self.assert_plan_paused()
        self.assertEqual(self.ledger.claims(), {})
        self.assertEqual((self.battles, self.game.claim_clicks), ([A], 1))

    def test_not_sure_about_counts_skips_only_the_weekly(self):
        """没开打就做不成周本时，后面的日常照做。"""
        def damage():
            self.ledger.path.write_text('坏的', encoding='utf8')

        def refuse():
            self.enterContext(patch.object(wr.WeeklyLedger, '_store', side_effect=PermissionError))
        for name, prepare in (('认不准领过哪个', lambda: None), ('账本坏了', damage), ('账本写不进去', refuse)):
            with self.subTest(name):
                self.game.state, self.game.remaining = 'world', 2
                self.ledger.path.unlink(missing_ok=True)
                prepare()
                follower = SimpleNamespace(
                    module_id='training', title='历练', order=35, supports_menu=True, evidence_level=EvidenceLevel.PC_TEST,
                    run=Mock(return_value=ModuleResult('training', ModuleStatus.COMPLETED, returned_home=True)))
                self.task.shared_budget = reward_budget.SharedBudget.start(self.task.config)
                module = weekly_plan_runner.WeeklyPlanModule(cp.weekly_plan(self.task.config).allocations, ledger=self.ledger)
                report = DailyOrchestrator(self.task, [module, follower], self.gateway).run()
                follower.run.assert_called_once()
                self.assertIs(report.modules[0].status, ModuleStatus.FAILED)
                self.assertIn('重案回顾', report_failure(report).headline())      # 总结里说得出周本没做
                self.assertEqual((self.battles, self.game.claim_clicks), ([], 0))

    def test_unknown_account_cannot_repeat_first_dungeon_on_next_run(self):
        self.verified_reset()
        self.uid.return_value = None
        self.task.config[cp.WEEK_COUNT_KEYS[A]] = 1
        self.assertEqual(self.run_plan().verified_actions, 1)
        self.assertEqual(self.game.remaining, 2)
        self.assert_plan_paused()
        self.assertEqual((self.battles, self.game.claim_clicks), ([A], 1))
        self.assertFalse(self.ledger.path.exists())

    def test_same_run_cannot_transfer_verified_claim_to_another_account(self):
        self.task.config[reward_budget.ENERGY_LIMIT] = 180
        self.uid.side_effect = ('12345678', '12345678', '12345679', '12345679')
        result = self.run_plan()
        self.assertIs(result.status, ModuleStatus.FAILED, result.note)
        self.assertIn('核对各副本', result.note)
        self.assertTrue(result.returned_home)
        self.assertEqual((result.verified_actions, self.battles, self.game.claim_clicks), (1, [A], 1))

    def test_account_needs_two_equal_looks_in_a_row(self):
        """刚切页时偶尔读不到 UID，接着看；没有连着两张一致就不认。"""
        a, b = '12345678', '12345679'
        for seen, known in (((a, a), True), ((None, a, a), True), ((a, None, a, a), True),
                            ((a, b, b, b), False), ((a, None) * 3, False), ((None,) * 6, False)):
            with self.subTest(seen=seen):
                self.uid.side_effect = seen
                owner = runner._weekly_owner(self.task, self.native, self.task.next_frame, self.ledger)
                self.assertEqual(owner.startswith('cn:'), known)

    def test_plan_continues_after_first_claim_on_every_known_install(self):
        self.task.config[reward_budget.ENERGY_LIMIT] = 180
        for root, client in (('E:/TapTap/PC Games/754910/taptap/Game/Silver Palace Tap', 'cn'),
                             ('C:/SilverPalace/SilverPalaceGamesGlobal/Silver Palace', 'global')):
            with self.subTest(root=root):
                self.native.identity.path = root + '/SilverPalace/Binaries/Win64/SilverPalaceClient-Win64-Shipping.exe'
                self.game.remaining = 3
                self.battles.clear()
                result = self.run_plan()
                self.assertEqual(result.verified_actions, 3, result.note)
                self.assertEqual(self.battles, [A, A, B])
                self.assertTrue(self.task._weekly_owner.startswith(client + ':'))

    def test_focus_loss_on_the_way_to_the_second_fight_finishes_the_plan(self):
        """第二场开打前切走窗口：切回来核对账号和剩余次数后接着打，领过的那场不重打。"""
        self.task.config[reward_budget.ENERGY_LIMIT] = 180
        self.addCleanup(INTERRUPTIONS.clear)
        for page in ('cards', 'detail', 'formation'):
            with self.subTest(page):
                self.game.state, self.game.remaining, self.game.claim_clicks = 'world', 3, 0
                self.battles.clear()
                lost = []

                def check(page=page, lost=lost):
                    if self.game.state == page and len(self.battles) == 1 and not lost:
                        lost.append(page)
                        raise blocked('所选窗口不在前台，已停止输入。')
                self.native.check = check
                self.task.wait_window_ready = Mock(return_value=True)
                self.task.shared_budget = reward_budget.SharedBudget.start(self.task.config)
                module = weekly_plan_runner.WeeklyPlanModule(cp.weekly_plan(self.task.config).allocations, ledger=self.ledger)
                report = DailyOrchestrator(self.task, [module], self.gateway).run()
                self.assertEqual(report.overall_status, 'completed', report.modules[0].note)
                self.task.wait_window_ready.assert_called_once()
                self.assertEqual((self.battles, self.game.claim_clicks, self.game.remaining), ([A, A, B], 3, 0))
                self.assertEqual(self.task.shared_budget.energy.spent, 180)

    def test_unknown_boundary_rechecks_full_and_new_week_in_game(self):
        self.task.config[reward_budget.ENERGY_LIMIT] = 180
        self.assertEqual(self.run_plan().verified_actions, 3)
        self.native.calls.clear()
        self.assertIs(self.run_plan().status, ModuleStatus.SKIPPED_COOLDOWN)
        self.assertIn(('key', 'f2'), self.native.calls)
        self.time.return_value = RESET
        self.game.remaining = 3
        self.assertEqual(self.run_plan().verified_actions, 3)
        self.assertEqual(self.battles, [A, A, B] * 2)
        self.assertEqual(self.game.claim_clicks, 6)

    def test_account_client_and_unknown_identity_do_not_inherit_full_or_partial(self):
        self.task.config[reward_budget.ENERGY_LIMIT] = 180
        self.assertEqual(self.run_plan().verified_actions, 3)
        self.task.config[reward_budget.ENERGY_LIMIT] = 60
        for client, number in (('CN', '12345679'), ('Global', '12345678'), ('CN', None), ('', '12345678')):
            with self.subTest(client=client, number=number):
                self.native.identity.path = f'C:/SilverPalaceLauncher{client}/game.exe'
                self.uid.return_value = number
                self.game.remaining = 3
                self.assertEqual(self.run_plan().verified_actions, 1)
                self.assertEqual(self.battles[-1], A)
                self.assertNotIn('3/3', plain.summary(self.task, KEY))
        self.assertNotIn('12345678', self.ledger.path.read_text(encoding='utf8'))

    def test_manual_claim_pauses_even_with_verified_week_without_assigning_a_dungeon(self):
        self.verified_reset()
        self.assertEqual(self.run_plan().verified_actions, 1)
        self.game.remaining = 1
        self.task.config[reward_budget.ENERGY_LIMIT] = 180
        self.assert_plan_paused()
        self.assertEqual(self.battles, [A])
        self.assertIn('2/3', plain.summary(self.task, KEY))
        self.assertEqual(self.ledger.claims(), {A: 1})

    def test_write_failure_after_payment_preserves_file_and_stops(self):
        self.verified_reset()
        self.assertEqual(self.run_plan().verified_actions, 1)
        before = self.ledger.path.read_bytes()
        self.task.config[reward_budget.ENERGY_LIMIT] = 180
        replace = Path.replace

        def fail_ledger_replace(source, target):
            if target == self.ledger.path:
                raise PermissionError('private-path')
            return replace(source, target)

        with patch.object(Path, 'replace', fail_ledger_replace):
            result = self.run_plan()
        self.assertIs(result.status, ModuleStatus.PARTIAL)
        self.assertNotIn('private-path', result.note)
        self.assertEqual((result.verified_actions, self.game.claim_clicks), (1, 2))
        self.assertEqual(self.ledger.path.read_bytes(), before)
        self.assertEqual(list(self.ledger.path.parent.glob('*.tmp')), [])
        self.assertFalse(self.gateway.journal.has_pending())
        self.assertEqual(self.task.shared_budget.energy.spent, 60)

    def test_timezone_change_requires_live_count_even_at_same_instant(self):
        self.task.config[reward_budget.ENERGY_LIMIT] = 180
        self.assertEqual(self.run_plan().verified_actions, 3)
        self.time.return_value = BEFORE.astimezone(timezone.utc)
        self.game.remaining = 1
        self.assert_plan_paused()
        self.assertIn('2/3', plain.summary(self.task, KEY))

    def test_three_separate_runs_resume_split_then_verify_at_server_reset(self):
        self.verified_reset()
        saved = dict(self.task.config)
        self.time.return_value = BEFORE - timedelta(hours=6)
        for i, dungeon in enumerate((A, A, B), 1):
            self.task.weekly_only = i == 2
            result = self.run_plan()
            self.assertIs(result.status, ModuleStatus.COMPLETED, result.note)
            self.assertEqual(self.battles[-1], dungeon)
            self.assertEqual(plain.summary(self.task, KEY), FULL if i == 3 else f'上次核对已领 {i}/3')
            self.assertEqual(self.task.config, saved)
        self.time.return_value = BEFORE
        self.native.calls.clear()
        with acquire_window_lease() as lease:
            single = self.module.run(self.task, lease, self.gateway)
        for skipped in (single, self.run_plan()):
            self.assertIs(skipped.status, ModuleStatus.SKIPPED_COOLDOWN)
            self.assertIn(wr.FULL_NOTE, skipped.note)
            self.assertEqual((skipped.actions, skipped.verified_actions), (0, 0))
        self.assertEqual(self.battles, [A, A, B])
        self.assertEqual(self.task.config, saved)
        self.time.return_value = RESET
        self.assertEqual(plain.summary(self.task, KEY), '一周打 3 次')
        self.game.remaining = 3
        self.task.config[reward_budget.ENERGY_LIMIT] = 180
        self.assertEqual(self.run_plan().verified_actions, 3)
        self.assertEqual(self.battles, [A, A, B] * 2)
        self.assertEqual(self.task.config, {**saved, reward_budget.ENERGY_LIMIT: 180})

    def test_cards_follow_ledger_even_with_recent_report_and_manual_clear(self):
        card = next(item[3] for _, items in desk_meta.daily_items(self.task) for item in items if item[0] == KEY)
        standalone = type('WeeklyReviewTask', (), {'weekly_only': True})()
        standalone.config = {k: v for k, v in self.task.config.items() if k != KEY}
        report = run_task(ModuleResult('weekly_review', ModuleStatus.SKIPPED_COOLDOWN, note=wr.FULL_NOTE))
        report.config = self.task.config
        self.verified_reset()
        self.game.remaining = 0
        self.assertIs(self.run_plan().status, ModuleStatus.SKIPPED_COOLDOWN)
        self.assertNotIn(KEY, plain.cards(report))
        self.assertNotIn('3/3', desk_meta.summary(standalone))
        standalone._weekly_owner = report._weekly_owner = self.task._weekly_owner
        for show in (lambda: plain.summary(self.task, KEY), lambda: card(self.task, ()),
                     lambda: desk_meta.summary(standalone), lambda: plain.cards(report)[KEY].text):
            self.assertEqual(show(), FULL)
        self.assertIn('3/3', self.ledger.describe())
        self.time.return_value = RESET
        self.assertEqual(self.ledger.clear_current_week(), 0)

        def check_plan():
            self.assertEqual(plain.summary(self.task, KEY), '一周打 3 次')
            self.assertEqual(card(self.task, ()), '计划 3 次 · 最多 180 精力')
            self.assertEqual(desk_meta.summary(standalone), '计划 3 次 · 最多 180 精力')
            self.assertNotIn(KEY, plain.cards(report))

        check_plan()
        self.time.return_value = BEFORE
        self.assertEqual(self.ledger.clear_current_week(), 1)
        check_plan()
        self.game.remaining = 3
        self.assertIs(self.run_plan().status, ModuleStatus.COMPLETED)
        self.assertEqual(self.battles, [A])

    def test_changed_split_cannot_exceed_weekly_quota_or_hide_pending(self):
        self.verified_reset()
        self.task.config.update({cp.WEEK_COUNT_KEYS[A]: 0, cp.WEEK_COUNT_KEYS[B]: 2, reward_budget.ENERGY_LIMIT: 120})
        self.assertEqual(self.run_plan().verified_actions, 2)
        self.battles.clear()
        self.task.config.update({cp.WEEK_COUNT_KEYS[A]: 3, cp.WEEK_COUNT_KEYS[B]: 0, reward_budget.ENERGY_LIMIT: 180})
        self.assertEqual(self.run_plan().verified_actions, 1)
        self.assertEqual(self.battles, [A])
        self.assertEqual(self.ledger.claims(), {A: 1, B: 2})
        report = run_task(ModuleResult('weekly_review', ModuleStatus.UNCERTAIN))
        report.config = self.task.config
        self.assertEqual(plain.cards(report)[KEY].kind, 'look')
        with self.assertRaises(ValueError):
            self.ledger.record_claim(A, remaining=0, counts=self.ledger.claims(), observed_at=BEFORE)

    def test_cross_reset_after_click_does_not_credit_new_week_or_restart(self):
        self.verified_reset()

        def click(action, point, guard):
            self.click(action, point, guard)
            if action == 'weekly_claim_confirm':
                self.time.return_value = RESET

        self.native.click_client = click
        result = self.run_plan()
        self.assertIs(result.status, ModuleStatus.PARTIAL)
        self.assertIn('跨周', result.note)
        self.assertEqual((result.verified_actions, self.game.claim_clicks), (1, 1))
        self.assertEqual(self.ledger.claims(), {})
        self.assertEqual(self.ledger.claims(now=BEFORE), {})

    def test_week_changes_during_battle_revokes_submission(self):
        self.verified_reset()

        def fight(*args, **kwargs):
            self.time.return_value = RESET
            return self.fight(*args, **kwargs)

        with patch.object(runner.combat, 'run_combat', side_effect=fight):
            result = self.run_plan()
        self.assertIs(result.status, ModuleStatus.NOT_AUTHORIZED)
        self.assertEqual(self.game.claim_clicks, 0)
        self.assertEqual(self.ledger.claims(), {})

    def test_claim_confirmation_counts_before_escape_but_pending_does_not(self):
        self.verified_reset()
        self.game.claim_return_esc_works = False
        self.assertIs(self.run_plan().status, ModuleStatus.NOT_RETURNED)
        self.assertEqual(self.ledger.claims(), {A: 1})
        self.game.state = 'world'
        self.game.result_visible = False
        self.assertIs(self.run_plan().status, ModuleStatus.UNCERTAIN)
        self.assertTrue(self.gateway.journal.has_pending())
        self.assertEqual(self.ledger.claims(), {A: 1})

    def test_corrupt_progress_blocks_execution_and_cannot_be_overwritten(self):
        for bad in ([], {'bad': {A: 1}}, {'2026-W53': {A: True}}, {'2026-W53': {A: 2, B: 2}},
                    {'2026-W53': {'未知': 1}}, {'2026-W53': {A: -1}}):
            with self.subTest(bad=bad):
                raw = json.dumps({'claims': bad})
                self.ledger.path.write_text(raw, encoding='utf-8')
                self.assertIsNotNone(self.ledger.problem())
                self.assertIs(self.run_plan().status, ModuleStatus.FAILED)
                self.assertIn('账本异常', plain.summary(self.task, KEY))
                with self.assertRaises(ValueError):
                    self.ledger.clear_current_week()
                with self.assertRaises(ValueError):
                    self.ledger.record_claim(A, remaining=0, counts=self.ledger.claims(), observed_at=BEFORE)
                self.assertEqual(self.ledger.path.read_text(encoding='utf-8'), raw)
        self.assertEqual(self.native.calls, [])

    def test_new_year_reset_refuses_cross_week_writes_and_preserves_old_fields(self):
        self.verified_reset()
        self.assertIsNone(wr.week_key(RESET, server='global'))
        self.assertIsNone(wr.week_key(RESET.replace(tzinfo=None), server='cn'))
        self.assertEqual(wr.week_key(BEFORE.astimezone(timezone.utc), server='cn'), '2026-W53')
        self.assertEqual(wr.week_key(RESET.astimezone(timezone.utc), server='cn'), '2027-W01')
        self.ledger.path.write_text('{"other": 42}', encoding='utf-8')
        self.assertEqual(self.run_plan().verified_actions, 1)
        with self.assertRaisesRegex(ValueError, '跨周'):
            self.ledger.record_claim(A, remaining=1, counts={A: 1}, observed_at=BEFORE, now=RESET)
        self.assertEqual(self.ledger.claims(now=RESET), {})
        self.assertEqual(self.ledger.claims(now=BEFORE), {A: 1})
        self.assertEqual(json.loads(self.ledger.path.read_text(encoding='utf-8'))['other'], 42)

    def test_partial_progress_does_not_deduct_from_different_account_or_client(self):
        self.verified_reset()
        self.task.config.update({cp.WEEK_COUNT_KEYS[A]: 1, cp.WEEK_COUNT_KEYS[B]: 1})
        self.assertEqual(self.run_plan().verified_actions, 1)
        original = self.task._weekly_owner
        for client, number in (('CN', '12345679'), ('Global', '12345678')):
            self.native.identity.path = f'C:/SilverPalaceLauncher{client}/game.exe'
            self.uid.return_value = number
            self.game.remaining = 2
            self.assert_plan_paused()
            self.assertEqual(self.battles, [A])
        self.assertEqual(self.ledger.entry(original)['remaining'], 2)
        self.assertEqual(self.ledger.clear_current_week(), 1)
        self.assertEqual(self.ledger.claims(), {})
        self.assertEqual(self.ledger.entry(original)['counts'], {A: 1})

    def test_inconsistent_uid_cannot_reuse_or_overwrite_the_previous_account(self):
        self.task.config.update({cp.WEEK_COUNT_KEYS[A]: 1, cp.WEEK_COUNT_KEYS[B]: 1})
        self.assertEqual(self.run_plan().verified_actions, 1)
        before = self.ledger.path.read_bytes()
        self.uid.side_effect = ('12345678', '12345679')
        self.assert_plan_paused()
        self.assertEqual(self.battles, [A])
        self.assertEqual(self.ledger.path.read_bytes(), before)
        self.assertEqual(plain.summary(self.task, KEY), '一周打 2 次')

    def test_malformed_account_record_stops_before_input(self):
        self.assertEqual(self.run_plan().verified_actions, 1)
        data = json.loads(self.ledger.path.read_bytes())
        data['accounts'][self.task._weekly_owner]['remaining'] = 3
        raw = json.dumps(data).encode()
        self.ledger.path.write_bytes(raw)
        self.native.calls.clear()
        self.assertIs(self.run_plan().status, ModuleStatus.FAILED)
        self.assertEqual(self.native.calls, [])
        self.assertEqual(self.ledger.path.read_bytes(), raw)

    def test_stale_count_after_success_does_not_verify_or_retry(self):
        def click(action, point, guard):
            self.click(action, point, guard)
            if action == 'weekly_claim_confirm':
                self.game.remaining += 1

        self.native.click_client = click
        result = self.run_plan()
        self.assertIs(result.status, ModuleStatus.UNCERTAIN)
        self.assertTrue(self.gateway.journal.has_pending())
        self.assertEqual(self.game.claim_clicks, 1)
        self.assertEqual(self.ledger.claims(), {})
