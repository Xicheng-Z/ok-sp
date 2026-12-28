"""一键日常未确认记录的自动留档与交接。全部使用临时目录。"""
import unittest
from pathlib import Path
from tempfile import TemporaryDirectory
from types import SimpleNamespace
from unittest.mock import Mock, patch
from src.daily_flow.actions import ActionGateway, WindowLeaseManager
from src.daily_flow.contracts import ActionPlan, ModuleStatus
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
        self.root.auto_file = True
        self.plan = ActionPlan('gift', 'gift_give', 'gift', 'gift_submit', '今日可赠送 12 → 9', mutating=True)
        self.task, _ = load_task()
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
        self.assertFalse(report.pending or self.root.scoped_records())
        self.assertEqual(len(list((self.path/'daily-unverified').glob('*.json'))), 1)

    def test_old_record_preserved_without_lock(self):
        old = self.root.for_module('gift')
        old.begin(self.plan)
        data = old.path.read_bytes()
        first = FakeModule('gift', '送礼', 10)
        report = self.play(first)
        self.assertFalse(report.pending)
        self.assertEqual((first.calls, self.next.calls), (1, 1))
        self.assertEqual(next((self.path/'daily-unverified').glob('*.json')).read_bytes(), data)

    def test_estate_error_recovers_without_retry(self):
        def claim(task, lease, gateway):
            gateway.journal.begin_estate('当前可领取')
            raise RuntimeError('超时')
        first = FakeModule('estate', '城市地产', 10)
        first.run = Mock(side_effect=claim)
        self.task.recover_daily = Mock(return_value='home')
        report = self.play(first)
        self.assertEqual((first.run.call_count, self.next.calls), (1, 1))
        self.assertFalse(report.pending or self.root.scoped_records())

    def test_hard_stop_prevents_navigation(self):
        def submit(run):
            run.gateway.journal.begin(self.plan)
            raise hard_stop('按下 F10')
        with patch.object(gift.GiftRun, 'run', submit), patch.object(gift.GiftRun, 'back') as back:
            self.play(gift.GiftModule())
        self.assertFalse(back.called or self.next.calls or self.root.scoped_records())

    def test_unknown_page_never_blindly_returns(self):
        def submit(run):
            run.gateway.journal.begin(self.plan)
            raise RuntimeError('剩余次数变化不符')
        self.task.recover_daily = Mock(return_value=None)
        with patch.object(gift.GiftRun, 'run', submit), patch.object(gift.GiftRun, 'wait', return_value=None),              patch.object(gift.GiftRun, 'back') as back:
            self.play(gift.GiftModule())
        self.assertFalse(back.called or self.next.calls or self.root.scoped_records())
