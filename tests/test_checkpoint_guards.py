"""#438 只用临时账本与合成断点，核对真实待核范围及保存内容。"""
import json
from pathlib import Path
from tempfile import TemporaryDirectory
from types import SimpleNamespace
import unittest

from src.daily_flow import daily_resume as resume
from src.daily_flow.contracts import ActionPlan, ModuleResult, ModuleStatus
from src.daily_flow.journal import ActionJournal, list_pending_records
from src.daily_flow.report import DailyReport
from src.daily_resume_dialog import inspect_resume


class CheckpointGuardTests(unittest.TestCase):
    order = ('estate', 'mail', 'training', 'extra_coffee', 'extra_vine', 'extra_hotel')

    def setUp(self):
        root = Path(self.enterContext(TemporaryDirectory()))
        self.store = resume.CheckpointStore(root / 'daily-resume.json')
        self.journal = ActionJournal(root / 'daily-pending.json', root / 'estate-pending.txt')
        self.keys = dict(cycle_key='today', account_digest='acct_hash', config_digest='cfg_hash')
        self.args = {'current_' + key: value for key, value in self.keys.items()}
        self.args['current_order'] = self.order
        self.report = DailyReport.create()
        self.cp = resume.from_daily_report(self.report, self.order, **self.keys)

    def plan(self, mode, **kwargs):
        return resume.decide_resume(
            self.cp, mode=mode, **self.args, current_budget=resume.BudgetSnapshot.disabled(), **kwargs)

    def check_global(self, **kwargs):
        preview = resume.preview_resume(self.cp, **self.args, **kwargs)
        self.assertFalse(preview.can_resume)
        for mode in ('resume', 'new_round'):
            plan = self.plan(mode, **kwargs)
            self.assertFalse(plan.allowed, mode)
            self.assertFalse(plan.runnable_module_ids, mode)
            self.assertEqual(plan.blocked_pending_modules, self.order, mode)
        return preview

    def interrupt_round(self, before_stop):
        from src.daily_flow.actions import ActionGateway
        from src.daily_flow.daily_checkpoint_runtime import RuntimeCheckpointRecorder
        from src.daily_flow.orchestrator import DailyOrchestrator
        from src.daily_flow.window_retry import INTERRUPTIONS, hard_stop
        from tests.test_daily_flow import FakeModule

        self.addCleanup(INTERRUPTIONS.clear)
        task = SimpleNamespace()
        step = FakeModule('mail', '邮件')

        def interrupt(*args, **kwargs):
            before_stop()
            raise hard_stop('按下 F10，停止本次前台操作')

        step.run = interrupt
        report = DailyOrchestrator(task, [step], ActionGateway(task, self.journal),
                                   config={'自动执行授权': True}).run()
        recorder = RuntimeCheckpointRecorder(self.store, self.order, **self.keys)
        self.assertTrue(recorder.try_begin())
        try:
            self.assertTrue(recorder.on_progress(report, activated=True))
        finally:
            recorder.close()
        self.cp = self.store.load()
        self.assertEqual(self.cp.stop_reason, 'f10')

    def test_ordinary_status_and_stop_code_still_round_trip(self):
        self.report.modules.append(ModuleResult('mail', ModuleStatus.FAILED, '邮件'))
        self.cp = resume.from_daily_report(self.report, self.order, **self.keys, stop_reason='manual_f10')
        self.store.save(self.cp)
        loaded = self.store.load()
        self.assertEqual(loaded.stop_reason, 'manual_f10')
        self.assertEqual(loaded.items[1].state, 'failed')
        self.assertIn('mail', self.plan('resume', live_pending_records=()).runnable_module_ids)

    def test_report_free_text_is_not_persisted(self):
        self.report.modules.append(ModuleResult(
            'mail', ModuleStatus.PARTIAL, '邮件', verified_actions=1,
            note='UID 123456789；OCR 原文：敏感样本；玩家昵称：测试玩家；任意原文'))
        reason = r'账号：示例玩家；C:\Users\Somebody\docs；token=sampleSecret'
        cp = resume.from_daily_report(self.report, self.order, **self.keys, stop_reason=reason,
                                      partial_remaining={'mail': 2})
        self.store.save(cp)
        for text in (str(cp.to_dict()), self.store.path.read_text('utf8')):
            for sensitive in ('123456789', '敏感样本', '测试玩家', '示例玩家', 'Somebody', 'sampleSecret', '任意原文'):
                self.assertNotIn(sensitive, text)
        loaded = self.store.load()
        self.assertEqual(loaded, cp)
        self.assertEqual((loaded.items[1].title, loaded.items[1].verified_actions,
                          loaded.items[1].remaining_units), ('邮件', 1, 2))

    def test_schema_one_descriptions_are_scrubbed_before_resave(self):
        old = self.cp.to_dict()
        old['items'][1].update(title='账号：示例玩家', note='UID 123456789')
        old['stop_reason'] = 'OCR：敏感样本'
        self.store.path.write_text(json.dumps(old), encoding='utf8')
        loaded = self.store.load()
        self.assertEqual(loaded.order, self.order)
        self.assertEqual(loaded.config_digest, 'cfg_hash')
        self.store.save(loaded)
        saved = self.store.path.read_text('utf8')
        for value in ('123456789', '示例玩家', '敏感样本'):
            self.assertNotIn(value, saved)
