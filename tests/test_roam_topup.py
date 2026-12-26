"""城中漫游智能补足迹离线测试（#377）。"""
from dataclasses import replace
import unittest
from unittest.mock import patch

from src.daily_flow.contracts import EvidenceLevel, ModuleResult, ModuleStatus
from src.daily_flow.daily_plan import TIERS, Candidate, Snapshot
from src.daily_flow.roam_topup import (
    advise_topup,
    make_extras_runner,
    run_topup_loop,
)

ALL_FREE = {'claim', 'gift', 'estate', 'mail', 'gift_free', 'extra_bounty', 'extra_street'}


class RoamTopupTests(unittest.TestCase):
    def test_80_points_two_free_tasks_stops_immediately_after_first_reaches_100(self):
        """验收样例：80 点时有两个可做免费任务，第一项核验后已到 100，不再为补分执行第二项，只领礼盒。"""
        c1 = Candidate('task:bounty', 20, 'extra_bounty')
        c2 = Candidate('task:street', 20, 'extra_street')
        s0 = Snapshot('2026-12-26', 80, (c1, c2), frozenset(), frozenset({20, 40, 60, 80}))
        s1_claimable = Snapshot(
            '2026-12-26', 80,
            (Candidate('row:悬赏完成', 20, 'claim', claimable=True), c2),
            frozenset(), frozenset({20, 40, 60, 80}),
        )
        s2_reached = Snapshot('2026-12-26', 100, (c2,), frozenset({100}), frozenset({20, 40, 60, 80}))
        s3_done = Snapshot('2026-12-26', 100, (c2,), frozenset(), TIERS)

        # 只读试算先验证不执行任何操作（按 daily_order.EXTRAS 默认顺序，自动刷狼人在自动悬赏之前）
        dry = run_topup_loop(lambda: s0, registered=ALL_FREE, authorized=ALL_FREE, enabled=ALL_FREE, dry_run=True)
        self.assertEqual(dry.outcome, 'dry_run')
        self.assertEqual(dry.executed_tasks, ())
        self.assertEqual(dry.suggested_order, ('task:street',))

        # 逐步执行 + 每步重读核验
        timeline = [s0]
        ran = []

        def run_task(step):
            ran.append(step.key)
            timeline.append(s1_claimable)
            return True, False, '狼人完成'

        def run_claim(step):
            if step.key == 'row:悬赏完成':
                timeline.append(s2_reached)
            elif step.key == 'gift:100':
                timeline.append(s3_done)
            return True, False

        report = run_topup_loop(
            lambda: timeline[-1],
            registered=ALL_FREE,
            authorized=ALL_FREE,
            enabled=ALL_FREE,
            run_claim=run_claim,
            run_task=run_task,
            dry_run=False,
        )
        self.assertEqual(report.outcome, 'completed')
        self.assertEqual(ran, ['task:street'])  # 绝不执行第二个免费任务 task:bounty
        self.assertEqual(report.executed_tasks, ('自动刷狼人',))
        self.assertEqual(report.claimed_rows, ('row:悬赏完成',))
        self.assertEqual(report.claimed_tiers, (100,))
        self.assertEqual((report.start_points, report.end_points, report.remaining_deficit), (80, 100, 0))
        self.assertIn('80 → 100', report.summary())

    def test_already_100_with_unclaimed_gift_only_claims_gift(self):
        """已满 100 但礼盒未领时，只领礼盒，不额外补做任何任务。"""
        extra = Candidate('task:bounty', 20, 'extra_bounty')
        s0 = Snapshot('2026-12-26', 100, (extra,), frozenset({100, 80}), frozenset({20, 40, 60}))
        s1 = Snapshot('2026-12-26', 100, (extra,), frozenset({80}), frozenset({20, 40, 60, 100}))
        s2 = Snapshot('2026-12-26', 100, (extra,), frozenset(), TIERS)
        state = [s0]
        tasks_called = []

        def run_claim(step):
            if step.key == 'gift:100':
                state.append(s1)
            elif step.key == 'gift:80':
                state.append(s2)
            return True, False

        report = run_topup_loop(
            lambda: state[-1],
            registered=ALL_FREE,
            authorized=ALL_FREE,
            enabled=ALL_FREE,
            run_claim=run_claim,
            run_task=lambda step: (tasks_called.append(step), (True, False, ''))[1],
            dry_run=False,
        )
        self.assertEqual(report.outcome, 'completed')
        self.assertEqual(tasks_called, [])
        self.assertEqual(report.claimed_tiers, (100, 80))

    def test_spending_disabled_by_default_and_respects_budget_callback_and_scheduled_queue(self):
        """消费项默认关闭且在 #374 预算接口未接入前被拦截；已排队任务不重复派发；旅馆被排除。"""
        free_scheduled = Candidate('task:bounty', 20, 'extra_bounty')
        paid_coffee = Candidate('task:coffee', 20, 'extra_coffee', cost=(('idle_trip', 20),))
        hotel = Candidate('task:hotel', 20, 'extra_hotel')
        snap = Snapshot(
            '2026-12-26', 80, (free_scheduled, paid_coffee, hotel),
            balances=(('idle_trip', 100),),
        )
        caps = ALL_FREE | {'extra_coffee', 'extra_hotel'}

        # 1. 默认 allow_spend=False，且 bounty 已在用户原计划里：不重复派发、不花资源、不拉旅馆
        adv = advise_topup(snap, registered=caps, authorized=caps, enabled=caps, scheduled=('自动悬赏',))
        self.assertEqual(adv.status, 'insufficient')
        self.assertIsNone(adv.next_step)
        reasons = dict(adv.skipped_reasons)
        self.assertIn('已在用户原计划队列中', reasons['task:bounty'])
        self.assertIn('默认关闭', reasons['task:coffee'])
        self.assertIn('旅馆独立维护', reasons['task:hotel'])

        # 2. allow_spend=True 但未提供 #374 budget_checker：仍然拦截消费项
        adv_no_budget = advise_topup(snap, registered=caps, authorized=caps, enabled=caps,
                                     scheduled=('自动悬赏',), allow_spend=True, budget_checker=None)
        self.assertEqual(adv_no_budget.status, 'insufficient')
        self.assertIn('#374', dict(adv_no_budget.skipped_reasons)['task:coffee'])

        # 3. 接入 #374 预算回调：拒绝时拦截，允许时才纳入建议
        adv_denied = advise_topup(snap, registered=caps, authorized=caps, enabled=caps,
                                  scheduled=('自动悬赏',), allow_spend=True,
                                  budget_checker=lambda _: (False, '空闲行程预算不足'))
        self.assertEqual(adv_denied.status, 'insufficient')
        self.assertEqual(dict(adv_denied.skipped_reasons)['task:coffee'], '空闲行程预算不足')

        adv_ok = advise_topup(snap, registered=caps, authorized=caps, enabled=caps,
                              scheduled=('自动悬赏',), allow_spend=True,
                              budget_checker=lambda _: (True, '预算充足'))
        self.assertEqual(adv_ok.status, 'recommend_paid')
        self.assertEqual(adv_ok.next_step.key, 'task:coffee')

    def test_exit_guards_unconfirmed_no_progress_unverified_claim_pending_and_takeover(self):
        c1 = Candidate('task:bounty', 20, 'extra_bounty')
        c2 = Candidate('task:street', 20, 'extra_street')

        # 1. 读数不清直接退出
        bad = Snapshot('2026-12-26', 80, (c1,), known=False)
        rep = run_topup_loop(lambda: bad, registered=ALL_FREE, authorized=ALL_FREE, enabled=ALL_FREE, dry_run=False)
        self.assertEqual(rep.outcome, 'unconfirmed')

        # 2. 存在待核验锁直接退出
        s0 = Snapshot('2026-12-26', 80, (c1,))
        rep_p = run_topup_loop(lambda: s0, registered=ALL_FREE, authorized=ALL_FREE, enabled=ALL_FREE,
                               pending_check=lambda: True, dry_run=False)
        self.assertEqual(rep_p.outcome, 'uncertain')

        # 3. 人工接管立即退出
        rep_t = run_topup_loop(lambda: s0, registered=ALL_FREE, authorized=ALL_FREE, enabled=ALL_FREE,
                               takeover_check=lambda: True, dry_run=False)
        self.assertEqual(rep_t.outcome, 'stopped')

        # 4. 进度不变时不循环点击同一候选，尝试完后明确报剩余缺口退出
        calls = []
        s_two = Snapshot('2026-12-26', 80, (c1, c2))
        rep_np = run_topup_loop(
            lambda: s_two,
            registered=ALL_FREE,
            authorized=ALL_FREE,
            enabled=ALL_FREE,
            run_task=lambda step: (calls.append(step.key), (True, False, '无新进展'))[1],
            dry_run=False,
        )
        self.assertEqual(calls, ['task:street', 'task:bounty'])  # 每项最多试一次，绝不循环
        self.assertEqual(rep_np.outcome, 'partial')
        self.assertEqual(rep_np.remaining_deficit, 20)

        # 5. 领取后新画面未核验到账（预测分值不能当作到账）立刻停手不重试
        claim_snap = Snapshot('2026-12-26', 80, (Candidate('row:送礼', 20, 'claim', claimable=True),))
        claim_calls = []
        rep_unv = run_topup_loop(
            lambda: claim_snap,  # 画面没变
            registered=ALL_FREE,
            authorized=ALL_FREE,
            enabled=ALL_FREE,
            run_claim=lambda step: (claim_calls.append(step.key), (True, False))[1],
            dry_run=False,
        )
        self.assertEqual(claim_calls, ['row:送礼'])
        self.assertEqual(rep_unv.outcome, 'uncertain')
        self.assertEqual(rep_unv.verified_steps, 0)

    def test_make_extras_runner_reuses_366_extras_run_one(self):
        step = advise_topup(
            Snapshot('2026-12-26', 80, (Candidate('task:bounty', 20, 'extra_bounty'),)),
            registered=ALL_FREE, authorized=ALL_FREE, enabled=ALL_FREE,
        ).next_step
        runner = make_extras_runner(object())
        with patch('src.daily_flow.extras.run_one',
                   return_value=(ModuleResult('extra_bounty', ModuleStatus.COMPLETED, '自动悬赏',
                                              EvidenceLevel.LIVE_PARTIAL, note='完成'), True)) as mocked:
            ok, pending, note = runner(step)
        mocked.assert_called_once()
        self.assertEqual((ok, pending, note), (True, False, '完成'))


if __name__ == '__main__':
    unittest.main()
