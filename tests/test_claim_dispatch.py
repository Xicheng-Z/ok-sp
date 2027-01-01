"""只在本次按下之前撤回原件和预算；使用临时目录和模拟驱动。"""
from pathlib import Path
from tempfile import TemporaryDirectory
from types import SimpleNamespace as NS
import unittest
from unittest.mock import Mock, patch

from src.daily_flow import reward_budget
from src.daily_flow.contracts import ActionPlan
from src.daily_flow.journal import ActionJournal, PendingOperationError
from src.daily_flow.modules import coffee_reward as coffee, training_run, vine_reward as vine
from src.daily_flow.reward_result import ClaimClick


class Driver:
    def __init__(self, fail):
        self.point = None
        self.fail = fail
        self.presses = []

    def click_client(self, key, point, guard, *, once=None):
        guard()
        self.point = point
        guard()
        if self.fail == 'before':
            raise RuntimeError('落位检查失败')
        with once:
            self.presses.append(key)
            raise RuntimeError('按下后响应丢失')

    click_client.tracks_press = True


class DispatchTests(unittest.TestCase):
    def start(self, fail):
        root = Path(self.enterContext(TemporaryDirectory()))
        self.journal = ActionJournal(root / 'daily-pending.json', root / 'estate-pending.txt')
        self.driver = Driver(fail)
        config = {reward_budget.ENABLED: True, reward_budget.TRIP_LIMIT: 30, reward_budget.ENERGY_LIMIT: 90}
        self.budget = reward_budget.SharedBudget.start(config)
        self.task = NS(config={'领取次数': 1}, sleep=Mock(), info_set=Mock(),
                       within=NS(config=config, shared_budget=self.budget))

    def claim(self, game, guard=lambda: None):
        if game == 'training':
            attempt = ClaimClick()
            plan = ActionPlan('training', 'training_reward', 'single', 'training_confirm', '标价 30，单倍', mutating=True)
            self.receipt = training_run.TrainingReceipt()
            shared = self.budget.energy
            return training_run._confirm_reward(
                self.journal.for_module(game), self.receipt, plan, '单倍', check_budget=lambda: None,
                submit=lambda: attempt.send(self.driver, 'training_confirm', (1100, 750), guard),
                hold=lambda token: shared.begin(token, 30, balance=120, authorized=30),
                wait=Mock(side_effect=AssertionError), shared=shared, click=attempt)
        if game == 'coffee':
            ready = coffee.Reward('ready', 90, 300, 20, (1298, 990), 0)
            module, cost = coffee, 20
        else:
            ready = vine.Reward('ready', '竞秘失败', 90, 300, (1306, 988))
            module, cost = vine, 5
        return module.claim_once(self.task, self.driver, Mock(spec=['assert_valid']), self.journal.for_module(game),
                                 Mock(return_value=ready), guard, cost)

    def test_before_press_withdraws_only_this_token_and_allows_the_next_item(self):
        for game in ('training', 'coffee', 'vine'):
            for reason in ('before', 'guard'):
                with self.subTest(game=game, reason=reason):
                    self.start(reason)

                    def guard():
                        if reason == 'guard' and self.driver.point:
                            raise RuntimeError('玩家接管')

                    with self.assertRaisesRegex(RuntimeError, '落位检查失败|玩家接管'):
                        self.claim(game, guard)
                    self.assertEqual(self.driver.presses, [])
                    self.assertFalse(self.journal.for_module(game).has_pending())
                    self.assertFalse(self.budget.locked)
                    self.assertEqual((self.budget.energy.remaining, self.budget.idle_trip.remaining), (90, 30))
                    if game == 'training':
                        self.assertFalse(self.receipt.submitted)
                    other = 'weekly_review' if game == 'training' else 'street'
                    self.journal.for_module(other).assert_clear()
                    shared = self.budget.energy if game == 'training' else self.budget.idle_trip
                    self.assertTrue(shared.begin('next', 10, balance=100, authorized=10))

    def test_press_started_keeps_record_and_blocks_second_press(self):
        for game in ('training', 'coffee', 'vine'):
            with self.subTest(game=game):
                self.start('after')
                with self.assertRaises(RuntimeError):
                    self.claim(game)
                self.assertTrue(self.journal.for_module(game).has_pending())
                self.assertTrue(self.budget.locked)
                with self.assertRaises(PendingOperationError):
                    self.claim(game)
                self.assertEqual(len(self.driver.presses), 1)
                self.assertEqual((self.budget.energy.spent, self.budget.idle_trip.spent), (0, 0))

    def test_unmarked_driver_error_is_not_proof_even_with_an_unsent_message(self):
        self.start('before')
        self.driver.click_client = Mock(side_effect=RuntimeError('未点击'))
        with self.assertRaisesRegex(RuntimeError, '结果不明'):
            self.claim('coffee')
        self.assertTrue(self.budget.locked)
        self.assertTrue(self.journal.coffee_reward().has_pending())

    def test_withdrawal_failure_keeps_budget(self):
        self.start('before')
        with patch.object(ActionJournal, 'withdraw_unsent', return_value=False), self.assertRaises(vine.RewardUncertain):
            self.claim('vine')
        self.assertTrue(self.journal.for_module('vine').has_pending())
        self.assertTrue(self.budget.locked)
        self.assertEqual(self.driver.presses, [])

    def test_stop_while_reading_never_releases_budget_or_starts_free_play(self):
        for game, module in (('coffee', coffee), ('vine', vine)):
            for message in ('按下 F10，停止本次前台操作', '检测到手动操作键盘或鼠标'):
                with self.subTest(game=game, message=message):
                    self.start(None)
                    now = [0.]

                    def send(name, point, guard):
                        guard()
                        self.driver.presses.append(name)

                    def guard():
                        if self.driver.presses and now[0] > 2:
                            raise RuntimeError(message)

                    self.driver.click_client = send
                    self.task.sleep = lambda seconds: now.__setitem__(0, now[0]+seconds)
                    with patch.object(module, 'monotonic', lambda: now[0]), self.assertRaises(RuntimeError) as caught:
                        self.claim(game, guard)
                    self.assertEqual(str(caught.exception.__cause__), message)
                    self.assertLess(now[0], 2.2)
                    self.assertTrue(self.journal.for_module('street').has_pending())
                    self.assertTrue(self.budget.idle_trip.pending)
                    self.assertEqual(self.budget.idle_trip.spent, 0)
                    self.assertEqual(self.driver.presses, [game + '_claim'])
