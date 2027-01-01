"""重案回顾的本机周进度。模拟战斗、到账和退页，使用临时账本。"""
from datetime import datetime, timedelta
import json
from unittest.mock import patch

from src.daily_flow import consumption_plan as cp, plain, reward_budget
from src.daily_flow.actions import ActionGateway, acquire_window_lease
from src.daily_flow.contracts import ModuleResult, ModuleStatus
from src.daily_flow.journal import ActionJournal
from src.daily_flow.modules import weekly_plan_runner, weekly_review as wr, weekly_review_runner as runner
from src.look import desk_meta
from tests import test_weekly_review_runner as fixtures
from tests.test_plain import run_task

A, B = wr.DUNGEONS
RESET = datetime(2027, 1, 4, 5)
BEFORE = RESET - timedelta(minutes=1)
FULL = '本周已满 3/3 · 等周一刷新'
KEY = '自动重案回顾'


class WeeklyProgressTests(fixtures._FakeGameCase):
    def setUp(self):
        super().setUp()
        self.task.config.update({
            KEY: True, cp.WEEK_MODE_KEY: cp.MODE_ALL, cp.WEEK_COUNT_KEYS[A]: 2, cp.WEEK_COUNT_KEYS[B]: 1,
            reward_budget.ENABLED: True, reward_budget.ENERGY_LIMIT: 60, reward_budget.ENERGY_RESERVE: 0,
        })
        self.gateway = ActionGateway(self.task, ActionJournal(self.ledger.path.with_name('pending.json')))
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

    def test_three_separate_runs_resume_split_then_skip_until_monday_five(self):
        saved = dict(self.task.config)
        self.time.return_value = BEFORE - timedelta(hours=6)
        for i, dungeon in enumerate((A, A, B), 1):
            self.task.weekly_only = i == 2
            result = self.run_plan()
            self.assertIs(result.status, ModuleStatus.COMPLETED, result.note)
            self.assertEqual(self.battles[-1], dungeon)
            self.assertEqual(plain.summary(self.task, KEY), FULL if i == 3 else f'本周已领 {i}/3')
            self.assertEqual(self.task.config, saved)
        self.time.return_value = BEFORE
        self.native.calls.clear()
        self.task.executor.interaction.foreground_input.reset_mock()
        with patch.object(self.task, 'next_frame', side_effect=AssertionError('不应取帧')):
            for module in (self.run_plan, lambda: self.module.run(self.task, None, None)):
                skipped = module()
                self.assertIs(skipped.status, ModuleStatus.SKIPPED_COOLDOWN)
                self.assertIn('本周已领满 3/3，等周一刷新', skipped.note)
                self.assertEqual((skipped.actions, skipped.verified_actions), (0, 0))
        self.task.executor.interaction.foreground_input.assert_not_called()
        self.assertEqual(self.native.calls, [])
        self.assertEqual(self.battles, [A, A, B])
        self.assertEqual(self.task.config, saved)
        self.time.return_value = RESET
        self.assertEqual(plain.summary(self.task, KEY), '一周打 3 次')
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
        for dungeon in (A, A, B):
            self.ledger.record_claim(dungeon)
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
        self.assertIs(self.run_plan().status, ModuleStatus.COMPLETED)
        self.assertEqual(self.battles, [A])

    def test_changed_split_cannot_exceed_weekly_quota_or_hide_pending(self):
        self.ledger.record_claim(B)
        self.ledger.record_claim(B)
        self.task.config.update({cp.WEEK_COUNT_KEYS[A]: 3, cp.WEEK_COUNT_KEYS[B]: 0, reward_budget.ENERGY_LIMIT: 180})
        self.assertEqual(self.run_plan().verified_actions, 1)
        self.assertEqual(self.battles, [A])
        self.assertEqual(self.ledger.claims(), {A: 1, B: 2})
        report = run_task(ModuleResult('weekly_review', ModuleStatus.UNCERTAIN))
        report.config = self.task.config
        self.assertEqual(plain.cards(report)[KEY].kind, 'look')
        with self.assertRaises(ValueError):
            self.ledger.record_claim(A)

    def test_cross_reset_after_click_does_not_credit_new_week_or_restart(self):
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
        def fight(*args, **kwargs):
            self.time.return_value = RESET
            return self.fight(*args, **kwargs)

        with patch.object(runner.combat, 'run_combat', side_effect=fight):
            result = self.run_plan()
        self.assertIs(result.status, ModuleStatus.NOT_AUTHORIZED)
        self.assertEqual(self.game.claim_clicks, 0)
        self.assertEqual(self.ledger.claims(), {})

    def test_claim_confirmation_counts_before_escape_but_pending_does_not(self):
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
                    self.ledger.record_claim(A)
                self.assertEqual(self.ledger.path.read_text(encoding='utf-8'), raw)
        self.assertEqual(self.native.calls, [])

    def test_new_year_reset_refuses_cross_week_writes_and_preserves_old_fields(self):
        self.assertEqual(wr.until_reset(), timedelta(minutes=1))
        self.time.return_value = RESET
        self.assertEqual(wr.until_reset(), timedelta(days=7))
        self.assertEqual(wr.week_key(BEFORE), '2026-W53')
        self.assertEqual(wr.week_key(RESET), '2027-W01')
        self.ledger.path.write_text('{"other": 42}', encoding='utf-8')
        self.ledger.record_exhausted(B, '三阶', wr.WeeklyView(B, 0, 3), now=BEFORE)
        self.ledger.record_claim(A, now=BEFORE)
        with self.assertRaisesRegex(ValueError, '跨周'):
            self.ledger.record_claim(A, observed_at=BEFORE, now=RESET)
        with self.assertRaisesRegex(ValueError, '跨周'):
            self.ledger.record_exhausted(B, '三阶', wr.WeeklyView(B, 0, 3), observed_at=BEFORE, now=RESET)
        self.assertFalse(self.ledger.exhausted(B, '三阶', now=RESET))
        self.assertEqual(self.ledger.claims(now=RESET), {})
        self.ledger.record_claim(B, now=RESET)
        self.assertEqual(self.ledger.clear_current_week(now=RESET), 1)
        self.assertEqual(self.ledger.claims(now=BEFORE), {A: 1})
        self.assertTrue(self.ledger.exhausted(B, '三阶', now=BEFORE))
        self.assertEqual(json.loads(self.ledger.path.read_text(encoding='utf-8'))['other'], 42)
