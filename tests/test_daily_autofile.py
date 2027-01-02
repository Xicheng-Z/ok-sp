"""一键日常未确认记录的自动留档与交接。全部使用临时目录。"""
import unittest
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest.mock import Mock, patch
from src.daily_flow.actions import ActionGateway, WindowLeaseManager
from src.daily_flow.contracts import ActionPlan, ModuleResult, ModuleStatus
from src.daily_flow.journal import ActionJournal
from src.daily_flow.modules import gift
from src.daily_flow.orchestrator import DailyOrchestrator
from src.daily_flow.window_retry import INTERRUPTIONS, hard_stop
from tests.test_daily_flow import FakeModule
from tests.test_daily_flow_estate import load_task


class ContinueTests(unittest.TestCase):
    def setUp(self):
        tmp = TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.addCleanup(INTERRUPTIONS.clear)
        self.path = Path(tmp.name)
        self.root = ActionJournal(self.path/'daily-pending.json', self.path/'estate-pending.txt')
        self.plan = ActionPlan('gift', 'gift_give', 'gift', 'gift_submit', '今日可赠送 12 → 9', mutating=True)
        self.task, _ = load_task()
        self.task.recover_daily = Mock(return_value="home")
        self.task.config.update({'自动执行授权': True, gift.ENABLED: True})
        self.task.executor.interaction = Mock()
        self.task.executor.interaction.foreground_input.return_value.hwnd_window.visible_monitors = []
        self.next = FakeModule('roam', '下一项', 50)
        self.gateway = ActionGateway(self.task, self.root)

    def play(self, first):
        return DailyOrchestrator(self.task, [first, self.next], self.gateway,
                                 lease_manager=WindowLeaseManager()).run()

    def test_gift_count_mismatch_returns_and_continues_once(self):
        def submit(run):
            journal = run.gateway.journal
            journal.mark_uncertain(journal.begin(self.plan), '送礼未核验')
            raise RuntimeError('剩余次数变化不符')
        with patch.object(gift.GiftRun, 'run', autospec=True, side_effect=submit) as send,              patch.object(gift.GiftRun, 'wait', side_effect=['gift', gift.HOME]),              patch.object(gift.GiftRun, 'back') as back, patch.object(self.task, 'sleep'):
            report = self.play(gift.GiftModule())
        self.assertEqual((send.call_count, back.call_count, self.next.calls), (1, 1, 1))
        self.assertEqual(report.modules[0].status, ModuleStatus.PARTIAL)
        self.assertEqual(report.verified_count, 0)
        self.assertTrue(report.pending and self.root.scoped_records())
        self.assertFalse(list(self.path.iterdir()))

    def test_estate_error_recovers_without_retry(self):
        def claim(task, lease, gateway):
            gateway.journal.begin_estate('当前可领取')
            return ModuleResult('estate', ModuleStatus.UNCERTAIN, '城市地产',
                                actions=1, returned_home=True)
        first = FakeModule('estate', '城市地产', 10)
        first.run = Mock(side_effect=claim)
        self.task.recover_daily = Mock(return_value='home')
        report = self.play(first)
        self.assertEqual((first.run.call_count, self.next.calls), (1, 1))
        self.assertTrue(report.pending and self.root.scoped_records())

    def test_hard_stop_prevents_navigation(self):
        def submit(run):
            run.gateway.journal.begin(self.plan)
            raise hard_stop('按下 F10')
        with patch.object(gift.GiftRun, 'run', submit), patch.object(gift.GiftRun, 'back') as back:
            self.play(gift.GiftModule())
        self.assertFalse(back.called or self.next.calls)
        self.assertIn('gift', self.root.scoped_records())
        self.assertFalse(list(self.path.iterdir()))  # F10 后既不导航，也不解除原提交保护。

    def test_unknown_page_never_blindly_returns(self):
        def submit(run):
            run.gateway.journal.begin(self.plan)
            raise RuntimeError('剩余次数变化不符')
        self.task.recover_daily = Mock(return_value=None)
        with patch.object(gift.GiftRun, 'run', submit), patch.object(gift.GiftRun, 'wait', return_value=None),              patch.object(gift.GiftRun, 'back') as back:
            self.play(gift.GiftModule())
        self.assertFalse(back.called or self.next.calls)
        self.assertIn('gift', self.root.scoped_records())
        self.assertFalse(list(self.path.iterdir()))

    def test_unverified_claim_is_not_repeated_by_same_round_final_claim(self):
        # 先模拟行令提交结果不明、安全返回；追加玩法结束后，原入口补领不可重发该模块。
        self.task.config.update({'侦探行令': True, '城中漫游/足迹': True})
        first = FakeModule('detective', '侦探行令', 10)
        plan = ActionPlan('detective', 'detective-3', 'pass_tasks', 'pass_tasks_claim',
                          '同一行令领取未确认', mutating=True)
        attempts = []

        def claim(task, lease, gateway, **options):
            attempts.append(plan.target_key)
            journal = gateway.journal
            journal.mark_uncertain(journal.begin(plan), '回执未确认')
            return ModuleResult('detective', ModuleStatus.UNCERTAIN, '侦探行令',
                                actions=1, returned_home=True)

        first.run = Mock(side_effect=claim)
        report = self.play(first)
        self.assertEqual(attempts, [plan.target_key])
        self.assertEqual(report.modules[0].status, ModuleStatus.PARTIAL)
        self.assertTrue(report.pending and self.root.scoped_records())
        self.assertEqual(self.next.calls, 1)
        original = self.root.scoped_records()
        self.task.checkpoint_journal = self.root
        with patch.object(self.task, 'build_modules', return_value=[first, self.next]):
            self.task.claim_again(self.task.config, report)
        self.assertEqual(attempts, [plan.target_key])
        self.assertEqual(self.next.calls, 2)
        self.assertEqual(self.root.scoped_records(), original)
        self.assertTrue(report.pending)
        self.assertIn('detective', report.unconfirmed_modules)
        self.assertNotEqual(report.overall_status, 'completed')
        self.root = ActionJournal(self.root.path)
        self.gateway = ActionGateway(self.task, self.root)
        self.task.checkpoint_journal = self.root

        # 下一轮新画面通过核验时，仍能执行不同的真实目标，不永久封锁该模块。
        new_plan = ActionPlan('detective', 'detective-4', 'pass_track', 'pass_track_claim',
                              '新画面已确认新的可领取目标', mutating=True)

        def new_claim(task, lease, gateway, **options):
            attempts.append(new_plan.target_key)
            token = gateway.journal.begin(new_plan)
            gateway.journal.confirm(token, '替身确认新的回执')
            return ModuleResult('detective', ModuleStatus.COMPLETED, '侦探行令',
                                actions=1, verified_actions=1, returned_home=True)

        first.run = Mock(side_effect=new_claim)
        new_report = self.play(first)
        self.assertEqual(attempts, [plan.target_key, new_plan.target_key])
        self.assertFalse(new_report.unconfirmed_modules)
        self.assertEqual(list(self.path.iterdir()), [])
