"""#374 合成读数，不证明实际到账。"""
import unittest

from src.daily_flow.reward_budget import ResourceBudget


class SharedBudgetTests(unittest.TestCase):
    def test_reserve_and_task_limit_both_apply(self):
        travel = ResourceBudget(40, 70)
        self.assertEqual(travel.available(balance=100, authorized=100), 30)
        self.assertEqual(travel.available(balance=100, authorized=5), 5)
        self.assertFalse(travel.begin('coffee:1', 40, balance=100, authorized=40))
        self.assertFalse(travel.begin('coffee:1', 20, balance=100, authorized=0))
        self.assertIsNone(travel.pending)

    def test_handoff_never_refills_global_limit(self):
        travel = ResourceBudget(40, 0)
        stamina = ResourceBudget(90, 30)
        self.assertTrue(travel.begin('coffee:1', 20, balance=100, authorized=20))
        self.assertTrue(stamina.begin('training:1', 60, balance=120, authorized=60))
        self.assertTrue(travel.confirm('coffee:1', balance=80, verified=True))
        self.assertFalse(travel.confirm('coffee:1', balance=80, verified=True))
        self.assertFalse(travel.begin('coffee:1', 20, balance=100, authorized=40))
        self.assertEqual(travel.available(balance=120, authorized=50), 20)
        self.assertTrue(travel.begin('vine:2', 20, balance=120, authorized=50))
        self.assertTrue(travel.confirm('vine:2', balance=100, verified=True))
        self.assertEqual((travel.spent, travel.remaining), (40, 0))
        self.assertTrue(stamina.confirm('training:1', balance=60, verified=True))
        self.assertTrue(stamina.begin('weekly:2', 30, balance=60, authorized=30))
        self.assertEqual(stamina.spent, 60)

    def test_unverified_or_conflicting_receipt_keeps_lock_even_on_resume(self):
        for token, balance, verified in [('wrong', 80, True), ('a', None, True), ('a', 100, True),
                                         ('a', 79, True), ('a', 80, False), ('a', 80, 1)]:
            with self.subTest(token=token, balance=balance, verified=verified):
                budget = ResourceBudget(40, 0)
                self.assertTrue(budget.begin('a', 20, balance=100, authorized=20))
                self.assertFalse(budget.confirm(token, balance=balance, verified=verified))
                resumed = ResourceBudget.resume(budget.snapshot())
                self.assertEqual(resumed.pending, 'a')
                self.assertEqual(resumed.available(balance=100, authorized=40), 0)
                self.assertFalse(resumed.begin('b', 20, balance=100, authorized=20))
                self.assertEqual(resumed.spent, 0)
                self.assertTrue(resumed.confirm('a', balance=80, verified=True))
                restored = ResourceBudget.resume(resumed.snapshot())
                self.assertEqual(restored.remaining, 20)
                self.assertFalse(restored.begin('a', 20, balance=80, authorized=20))

    def test_invalid_values_never_authorize(self):
        for value in (None, False, True, -1, '20', 20.0):
            with self.assertRaises(ValueError):
                ResourceBudget(value, 0)
            budget = ResourceBudget(40, 0)
            self.assertEqual(budget.available(balance=value, authorized=20), 0)
            self.assertEqual(budget.available(balance=100, authorized=value), 0)
            self.assertFalse(budget.begin('a', value, balance=100, authorized=40))
        self.assertFalse(ResourceBudget(0, 0).begin('a', 5, balance=100, authorized=5))

    def test_corrupt_snapshot_rejected(self):
        for invalid in (None, {}, {'limit': 40}, {'limit': 40, 'reserve': 0, 'entries': [['a', 10, 30, True]]}):
            with self.assertRaises(ValueError):
                ResourceBudget.resume(invalid)

    def test_json_round_trip_rejects_duplicates_and_spending_while_pending(self):
        import json
        budget = ResourceBudget(40, 70)
        self.assertTrue(budget.begin('coffee:1', 20, balance=100, authorized=20))
        state = json.loads(json.dumps(budget.snapshot()))
        self.assertEqual(ResourceBudget.resume(state).pending, 'coffee:1')
        state['entries'].append(['vine:2', 5, 80, 75])
        with self.assertRaises(ValueError):
            ResourceBudget.resume(state)
        state['entries'][0][-1] = 80
        self.assertEqual(ResourceBudget.resume(state).spent, 25)
        state['entries'][1][0] = 'coffee:1'
        with self.assertRaises(ValueError):
            ResourceBudget.resume(state)
        self.assertEqual(budget.pending, 'coffee:1')
        self.assertEqual(budget.spent, 0)
