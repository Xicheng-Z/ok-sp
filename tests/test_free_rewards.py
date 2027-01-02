"""模拟中断、重开页面和继续日常。使用临时目录里的真实记录。"""
from datetime import datetime, timezone
from types import SimpleNamespace
from unittest.mock import patch

from src.daily_flow.actions import ActionGateway
from src.daily_flow.contracts import ActionPlan
from src.daily_flow.modules import pc_ui
from src.daily_flow.modules.mail import MailModule
from src.daily_flow.modules.reward_types import ESC, MAIL, MENU, PC, Target
from src.daily_flow.modules.reward_ui import Profile
from src.daily_flow.orchestrator import DailyOrchestrator
from src.daily_flow.window_retry import INTERRUPTIONS
from tests.test_daily_flow import FakeModule
from tests.test_daily_flow_estate import FakeDriver, FakeExecutor, load_task
from tests.test_menu_rewards import WORLD
from src.daily_flow.journal import ActionJournal
from tests.test_pending_records import Fixture

NOW = datetime(2026, 12, 28, 6, tzinfo=timezone.utc)
PROFILE = Profile(execution_scope=PC)
MAIL_MENU = pc_ui.page(MENU, (Target('mail_entry', (1410, 330)),))
FULL = pc_ui.page(MAIL, (Target('mail_all', (380, 980)),), ('all_ready',))
EMPTY = pc_ui.page(MAIL, payload=('all_done',))


class Pending(Fixture):
    def setUp(self):
        super().setUp()
        INTERRUPTIONS.clear()
        self.addCleanup(INTERRUPTIONS.clear)
        self.later = FakeModule(order=100)

    def daily(self, module, task):
        task.config = {'自动执行授权': True, module.config_key: True, self.later.config_key: True}
        return DailyOrchestrator(task, [module, self.later], ActionGateway(task, self.journal),
                                 lease_manager=self.leases, propagate_exceptions=(AssertionError, TypeError,
                                                                                AttributeError, IndexError)).run()

class Menu(Pending):
    def setUp(self):
        super().setUp()
        self.driver = driver = FakeDriver()
        self.task, _ = load_task()
        self.task.executor = FakeExecutor(driver)
        self.task.ocr = lambda **_: []
        self.task.executor.feature_set = SimpleNamespace(check_size=lambda _: True, feature_exists=lambda _: True)
        driver.clickable = driver.check
        driver.send_reward_point = self.send
        driver.send_reward_esc = lambda guard: self.send(ESC, None, guard)
        self.enterContext(patch.object(pc_ui, 'read_pc', new=lambda *_args, **_kw: self.view))

    def send(self, key, point, guard):
        guard()
        if key.endswith('_claim') or key == 'mail_all':
            self.assertTrue(self.archived())
        self.driver.sent.append(key)
        self.view = next(self.pages)

    def play(self, module, *pages):
        self.pages = iter(pages)
        self.view = next(self.pages)
        return self.daily(module, self.task)

    def test_unclear_new_mail_claim_waits_for_the_next_run(self):
        module = MailModule(PROFILE)

        def send(key, point, guard):
            if key != 'mail_all':
                return self.send(key, point, guard)
            guard()
            self.driver.sent.append(key)
            self.view = WORLD

        with patch.object(self.driver, 'send_reward_point', new=send):
            report = self.play(module, MAIL_MENU, FULL)
        self.assertTrue(report.pending)
        self.assertFalse(report.round_stopped)
        self.assertEqual(self.driver.sent.count('mail_all'), 1)
        self.assertEqual(self.later.calls, 1)
        self.assertTrue(self.journal.for_module('mail').has_pending())
        self.assertFalse(ActionJournal(self.journal.path).for_module('mail').has_pending())

    def test_new_in_game_record_does_not_change_the_round_locks(self):
        module = MailModule(PROFILE)
        shop = self.journal.vine_shop()
        shop.begin(ActionPlan('vine', 'shop_sell', 'shop', 'vine_sell', '出售'))
        report = self.play(module, MAIL_MENU, EMPTY, WORLD)
        self.assertFalse(report.pending)
        self.assertTrue(shop.has_pending())
        self.assertEqual(self.later.calls, 1)
