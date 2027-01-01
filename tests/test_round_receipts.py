"""一轮内的消费保护和安全返回。所有文件都是临时目录中的合成样本。"""
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import Mock, patch

from src.daily_flow import journal as j
from src.daily_flow.actions import ActionGateway
from src.daily_flow.contracts import ActionPlan, ModuleResult, ModuleStatus
from src.daily_flow.orchestrator import DailyOrchestrator
from src.daily_flow.reward_budget import SharedBudget
from src.daily_flow.window_lease import WindowLeaseManager
from src.daily_flow.window_retry import INTERRUPTIONS, blocked, hard_stop
from tests.test_daily_flow import FakeModule
from tests.test_daily_flow_estate import load_task

COFFEE = ActionPlan('coffee', 'coffee_reward', 'result', 'coffee_claim', '空闲行程 90 → 70', mutating=True)
ENERGY = ActionPlan('training', 'training_reward', 'single', 'training_confirm', '来自旧版本，金额未知', mutating=True)


class HistoryTests(unittest.TestCase):
    def setUp(self):
        tmp = TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.dir = Path(tmp.name)
        self.root = self.dir / 'daily-pending.json'
        self.leases = WindowLeaseManager()
        INTERRUPTIONS.clear()
        self.addCleanup(INTERRUPTIONS.clear)

    def journal(self):
        return j.ActionJournal(self.root, self.dir / 'estate-pending.txt')

    def run_daily(self, modules, recover='home'):
        task, _ = load_task()
        task.config = {'自动执行授权': True}
        task.recover_daily = Mock(return_value=recover)
        root = self.journal()
        gateway = ActionGateway(task, root)
        report = DailyOrchestrator(task, modules, gateway, lease_manager=self.leases).run()
        return task, report, root

    def test_same_resource_is_never_sent_again_and_unrelated_work_runs(self):
        calls = []
        for first, other in ((ENERGY, 'weekly_review'), (COFFEE, 'vine')):
            with self.subTest(first=first.module_id):
                calls.clear()
                one = FakeModule(first.module_id, '开始', 1)
                same = FakeModule(first.module_id, '重复', 2)
                related = FakeModule(other, '同资源', 3)
                unrelated = FakeModule('mail', '其他', 4)

                def submit(task, lease, gateway):
                    token = gateway.journal.begin(first)
                    calls.append(first.module_id)
                    gateway.journal.mark_uncertain(token, '窗口未确认')
                    return ModuleResult(first.module_id, ModuleStatus.UNCERTAIN, '开始', actions=1)

                one.run = submit
                task, report, root = self.run_daily([one, same, related, unrelated])
                self.assertEqual(calls, [first.module_id])
                self.assertEqual((same.calls, related.calls, unrelated.calls), (0, 0, 1))
                self.assertEqual(report.verified_count, 0)
                self.assertTrue(report.pending)
                self.assertFalse(report.round_stopped)
                self.assertNotEqual(report.overall_status, 'completed')
                self.assertEqual(report.modules[0].status, ModuleStatus.PARTIAL)
                self.assertTrue(root.for_module(first.module_id).has_pending())
                task.recover_daily.assert_called_once()

    def test_stop_signals_and_missing_safe_return_prevent_following_actions(self):
        for signal in ('F10', '人工接管', '窗口身份变化', '无法返回'):
            with self.subTest(signal=signal):
                INTERRUPTIONS.clear()
                one = FakeModule('training', '训练', 1)
                follow = FakeModule('mail', '邮件', 2)

                def submit(task, lease, gateway):
                    token = gateway.journal.begin(ENERGY)
                    gateway.journal.mark_uncertain(token, signal)
                    if signal != '无法返回':
                        raise hard_stop(signal)
                    return ModuleResult('training', ModuleStatus.UNCERTAIN, '训练')

                one.run = submit
                task, report, _ = self.run_daily([one, follow], None)
                self.assertEqual(follow.calls, 0)
                self.assertTrue(report.round_stopped)
                self.assertEqual(task.recover_daily.call_count, int(signal == '无法返回'))

    def test_loss_after_claim_waits_only_to_return_and_never_replays(self):
        import sys
        from src.daily_flow import window_retry
        from tests.test_daily_resume import load_live

        for case in ('恢复', '切回时按键', '超时', 'F10', '换进程', '记录变化', '无法返回', '返回时再次失焦',
                     '人工接管', '整轮超时', '返回时超时', '恢复次数用完'):
            with self.subTest(case=case):
                INTERRUPTIONS.clear()
                task, _ = load_task()
                limit = {'整轮超时': 4, '返回时超时': 6}.get(case, 0)
                task.config = {'自动执行授权': True, '总超时（秒）': limit}
                root = self.journal()
                gateway = ActionGateway(task, root)
                now = [0.]
                state = dict(foreground=99, keys={18}, cursor=(110, 60), under=42, minimized=False,
                             size=(1920, 1080), pid=7, path=r'C:\Game\SilverPalaceClient-Win64-Shipping.exe')
                live = load_live(state)
                live._selected = live.Window.identify(42)
                calls = []
                one = FakeModule('training', '训练', 1)
                related = FakeModule('weekly_review', '重案', 2)
                other = FakeModule('mail', '邮件', 3)

                def submit(task, lease, gateway):
                    token = gateway.journal.begin(ENERGY)
                    calls.append(token)
                    gateway.journal.mark_uncertain(token, '未确认')
                    blocked('失焦', probe=live.window_ready)
                    return ModuleResult('training', ModuleStatus.UNCERTAIN, actions=1, returned_home=True)

                def sleep(seconds):
                    now[0] += seconds
                    if now[0] >= 3 and case != '超时':
                        state.update(foreground=42, keys=set())
                    if case == '切回时按键' and now[0] == 4:
                        state['keys'] = {1}
                    if now[0] == 1:
                        if case == 'F10':
                            state['keys'] = {0x79}
                        if case == '人工接管':
                            hard_stop('人工接管')
                        if case == '换进程':
                            state['pid'] += 1
                        if case == '记录变化':
                            root.for_module('coffee').begin(COFFEE)

                returns = []

                def recover(*args, **kwargs):
                    returns.append(now[0])
                    if case == '恢复次数用完' or (case in ('返回时再次失焦', '返回时超时') and len(returns) == 1):
                        raise blocked('遮挡', probe=live.window_ready)
                    return None if case == '无法返回' else 'home'

                one.run, task.sleep, task.recover_daily = submit, sleep, recover
                with patch.dict(sys.modules, {'src.estate_live': live}), \
                        patch.object(window_retry, 'monotonic', lambda: now[0]), \
                        patch('src.daily_flow.player_input.last_input_tick', return_value=0):
                    report = DailyOrchestrator(task, [one, related, other], gateway, lease_manager=self.leases,
                                               clock=lambda: now[0]).run()
                self.assertEqual((len(calls), related.calls, report.action_count), (1, 0, 1))
                self.assertEqual(root.for_module('training').current.token, calls[0])
                ok = case in ('恢复', '切回时按键', '返回时再次失焦')
                self.assertEqual((other.calls, report.round_stopped), (int(ok), not ok))
                expected = {'恢复': [5.], '切回时按键': [6.5], '无法返回': [5.], '返回时超时': [5.],
                            '返回时再次失焦': [5., 7.], '恢复次数用完': [5., 7.]}
                self.assertEqual(returns, expected.get(case, []))
                if limit:
                    self.assertEqual(now[0], limit)
                if case in ('F10', '人工接管', '换进程', '记录变化', '超时'):
                    self.assertEqual(now[0], 120 if case == '超时' else 1.)

    def test_hard_stop_at_the_end_of_wait_prevents_reentry(self):
        task, _ = load_task()
        task.config = {'自动执行授权': True}
        first, following = FakeModule('roam', '足迹'), FakeModule('mail', '邮件')
        run = first.run

        def interrupt(*args):
            if not first.calls:
                first.calls += 1
                raise blocked('失焦')
            return run(*args)

        def wait(*_):
            hard_stop('人工接管')
            return True

        first.run, task.wait_window_ready = interrupt, wait
        report = DailyOrchestrator(task, [first, following], ActionGateway(task, self.journal()),
                                   lease_manager=self.leases).run()
        self.assertEqual((first.calls, following.calls), (1, 0))
        self.assertTrue(report.round_stopped)

    def test_skip_roam_returns_only_from_the_confirmed_full_page(self):
        from src.daily_flow.modules.reward_types import OVERLAY, ROAM, UNKNOWN, Snapshot
        from src.daily_flow.modules.roam import RoamModule

        for page, covered in ((ROAM, False), (ROAM, True), (OVERLAY, False), (UNKNOWN, False)):
            with self.subTest(page=page, covered=covered), \
                    patch('src.daily_flow.modules.pc_ui.read_pc', return_value=Snapshot(page)), \
                    patch('src.daily_flow.modules.go_home.obstructed', return_value=covered):
                self.assertEqual(RoamModule.pending_exit_page(object(), Mock()), ROAM if page == ROAM and not covered else None)

    def test_hotel_refresh_requires_the_exact_previous_record_to_start_again(self):
        journal = self.journal()
        scoped = journal.for_module('hotel_refresh')
        plan = ActionPlan('hotel_refresh', 'refresh', '催化剂选择', '刷新', '券', mutating=True)
        token = scoped.begin(plan)
        before = journal.refresh_record()
        with self.leases.acquire() as lease:
            self.assertEqual(before, journal.refresh_record())
            scoped.mark_uncertain(token, '新记录')
            self.assertFalse(journal.new_hotel_run(before, lease))
            self.assertTrue(journal.new_hotel_run(journal.refresh_record(), lease))
            self.assertFalse(scoped.has_pending())
        self.assertEqual(list(self.dir.iterdir()), [])

    def test_main_menu_handoff_only_to_a_compatible_task(self):
        for accepts in (False, True):
            with self.subTest(accepts=accepts):
                first = FakeModule('training', '训练', 1)
                after = FakeModule('mail', '邮件', 2)
                after.supports_menu = accepts

                def submit(task, lease, gateway):
                    gateway.journal.begin(ENERGY)
                    return ModuleResult('training', ModuleStatus.UNCERTAIN, actions=1)

                first.run = submit
                _, report, _ = self.run_daily([first, after], 'menu')
                self.assertEqual(after.calls, int(accepts))
                self.assertEqual(report.round_stopped, not accepts)
                self.assertTrue(report.pending)
                self.assertEqual(report.verified_count, 0)


    def test_fresh_run_does_not_read_create_or_modify_old_files_even_next_day(self):
        from tests.test_pending_records import coffee_record
        import json
        sample = coffee_record()
        sample['created_at'] = '2025-07-03T12:00:00+08:00'
        files = {
            'daily-pending.json': json.dumps(sample).encode(),
            'daily-pending-mail.json': b'',
            'daily-pending-coffee.json': b'{',
            'daily-pending-blocked-test.json': b'broken',
            'daily-pending-archiving-test.json': b'old',
            'estate-pending.txt': b'legacy',
            'pending-archive/x.result.json': b'test',
            'vine-shop-history/old.json': b'x',
            '.daily-pending.run.lock': b'lock',
        }
        for name, data in files.items():
            path = self.dir / name
            path.parent.mkdir(exist_ok=True)
            path.write_bytes(data)
        with (patch.object(Path, 'open', side_effect=AssertionError('账本不应打开文件')),
              patch.object(Path, 'exists', side_effect=AssertionError('账本不应探测旧文件')),
              patch.object(Path, 'stat', side_effect=AssertionError('账本不应查询磁盘'))):
            for _ in range(3):
                root = self.journal()
                scope = root.coffee_reward()
                budget = SharedBudget({'共享精力上限': 60, '共享空闲行程上限': 40})
                budget.check_records(root)
                self.assertEqual(budget.idle_trip.remaining, 40)
                token = scope.begin(COFFEE)
                scope.mark_uncertain(token, '未确认')
                self.assertTrue(root.for_module('vine').has_pending())
                self.assertFalse(root.for_module('training').has_pending())
        follow = FakeModule('mail', '邮件', 1)
        _, report, _ = self.run_daily([follow])
        self.assertEqual(follow.calls, 1)
        self.assertFalse(report.pending)
        self.assertEqual({p.relative_to(self.dir).as_posix(): p.read_bytes()
                          for p in self.dir.rglob('*') if p.is_file()}, files)

    def test_round_shared_with_extra_and_topup_never_leaks_into_next_run(self):
        from src.daily_flow.stop_outcome import StopReport
        from types import SimpleNamespace
        root = self.journal()
        task = StopReport()
        task.within = SimpleNamespace(checkpoint_journal=root)
        extra = self.journal()
        with self.leases.acquire() as lease:
            task.note_start(extra, lease)
            scope = extra.coffee_reward()
            token = scope.begin(COFFEE)
            scope.mark_uncertain(token, '没看到回执')
        with self.leases.acquire():
            for kind in ('coffee', 'vine', 'street'):
                with self.assertRaises(j.PendingOperationError):
                    root.for_module(kind).assert_clear()
            root.for_module('weekly_review').assert_clear()
            self.journal().coffee_reward().assert_clear()
        self.assertEqual(list(self.dir.iterdir()), [])

    def test_payment_or_free_action_never_repeats_after_interruption(self):
        for kind in ('gift', 'mail', 'hotel_weekly', 'hotel_perks', 'weekly_review', 'training', 'vine', 'street'):
            with self.subTest(kind=kind):
                root = self.journal()
                scope = root.for_module(kind)
                plan = ActionPlan(kind, 'one', 'panel', 'confirm', '一次', mutating=True)
                token = scope.begin(plan)
                self.assertFalse(scope.withdraw_unsent('wrong'))
                self.assertTrue(scope.withdraw_unsent(token))
                token = scope.begin(plan)
                scope.mark_uncertain(token, '领取后不明')
                self.assertFalse(scope.withdraw_unsent(token))
                with self.assertRaises(j.PendingOperationError):
                    root.for_module(kind).begin(plan)
                self.assertFalse(self.journal().for_module(kind).has_pending())
        self.assertFalse(list(self.dir.iterdir()))

    def test_no_stale_confirmation_after_new_game_and_no_cross_resource_lock(self):
        root = self.journal()
        shop = root.vine_shop()
        trade = ActionPlan('vine', 'shop_upgrade', 'shop', 'vine_upgrade', '更换', mutating=True)
        old = shop.begin(trade)
        shop.mark_uncertain(old, '未确认')
        previous = shop.current
        self.assertTrue(root.vine_shop().has_pending())
        self.assertFalse(self.journal().vine_shop().has_pending())
        self.assertTrue(shop.new_vine_game(previous))
        current = shop.begin(trade)
        self.assertNotEqual(old, current)
        self.assertFalse(shop.new_vine_game(previous))
        with self.assertRaises(j.PendingOperationError):
            shop.confirm(old, '不属于这一笔')
        self.assertEqual(root.orchestration_locks(), {})
        root.coffee_reward().assert_clear()
        self.assertFalse(list(self.dir.iterdir()))
