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

    def test_settled_balance_needs_a_verified_charge_and_is_not_a_reading(self):
        budget = ResourceBudget(300, 0)
        self.assertIsNone(budget.settled_balance)
        budget.begin('a', 120, balance=200, authorized=120)
        self.assertIsNone(budget.settled_balance)       # 还在等核验
        budget.confirm_charge('a', 120, verified=True)
        self.assertEqual((budget.settled_balance, budget.balance), (80, None))      # 推算的不算余额读数
        budget.begin('b', 60, balance=82, authorized=60)
        budget.confirm('b', balance=22, verified=True)
        budget.begin('c', 20, balance=23, authorized=20)
        budget.withdraw_unsent('c')
        self.assertEqual(budget.settled_balance, 22)
        self.assertEqual(ResourceBudget.resume(budget.snapshot()).settled_balance, 22)


class DailyLedgerTests(unittest.TestCase):
    def test_legacy_config_and_rejected_values(self):
        from src.daily_flow import reward_budget as rb
        self.assertIsNone(rb.SharedBudget.start({'领取次数': 10}))
        self.assertIsNone(rb.SharedBudget.start({rb.TRIP_LIMIT: 100}))
        for value in (True, '0', -1, 301):
            with self.assertRaises(ValueError):
                rb.SharedBudget.start({rb.ENABLED: True, rb.TRIP_LIMIT: value})

    def test_resume_adapter_and_new_round(self):
        from src.daily_flow import reward_budget as rb
        from src.daily_flow.daily_resume import BudgetSnapshot
        config = {rb.ENABLED: True, rb.ENERGY_LIMIT: 90, rb.TRIP_LIMIT: 40}
        shared = rb.SharedBudget.start(config)
        self.assertTrue(shared.energy.begin('training:1', 60, balance=120, authorized=60))
        self.assertFalse(shared.energy.confirm_charge('training:1', 30, verified=True))
        self.assertTrue(BudgetSnapshot.from_shared_budget(shared).locked)
        self.assertTrue(shared.energy.confirm_charge('training:1', 60, verified=True))
        self.assertEqual(ResourceBudget.resume(shared.energy.snapshot()).remaining, 30)
        view = BudgetSnapshot.from_shared_budget(shared)
        self.assertEqual((view.energy_used, view.energy_remaining, view.idle_trip_remaining), (60, 30, 40))
        self.assertTrue(view.confirmed)
        self.assertEqual(rb.SharedBudget.start(config).energy_remaining, 90)
        self.assertEqual(shared.energy_remaining, 30)

    def test_entry_points_start_fresh_but_hotel_within_daily_keeps_usage(self):
        from unittest.mock import MagicMock, patch
        from src.daily_flow import reward_budget as rb
        from src.daily_flow.modules import energy_refill
        try:
            from src.tasks import DailyUnifiedTask as module
            from src.tasks.WeeklyReviewTask import WeeklyReviewTask
            from src.tasks.HotelTask import HotelTask
            from src.tasks.TrainingTask import TrainingTask
        except ModuleNotFoundError as exc:
            if exc.name not in ('ok', 'PySide6', 'pyappify'):
                raise
            self.skipTest(f'需要 {exc.name}')

        executor = MagicMock(exit_after_task=False)
        executor.exit_event.is_set.return_value = False
        executor.interaction.post_enabled.return_value = False
        daily, weekly, hotel, training = [kind(executor=executor, app=None) for kind in (
            module.DailyUnifiedTask, WeeklyReviewTask, HotelTask, TrainingTask)]
        executor.get_task_by_class_name.return_value = daily
        for task in (daily, weekly, hotel, training):
            task.config = dict(task.default_config)
        daily.config.update({rb.ENERGY_LIMIT: 60, energy_refill.LIMIT: 1})
        from pathlib import Path
        from tempfile import TemporaryDirectory
        from src.daily_flow.journal import ActionJournal
        journal = ActionJournal(Path(self.enterContext(TemporaryDirectory())) / 'pending.json')

        def debit(task):
            account = rb.shared_resource(task, 'energy')
            self.assertEqual(account.remaining, 60)
            self.assertTrue(account.begin('charge', 60, balance=240, authorized=180))
            self.assertTrue(account.confirm_charge('charge', 60, verified=True))
            self.assertFalse(account.begin('again', 60, balance=180, authorized=180))
            return account

        # 拿到本轮运行权后，停在组装玩法处，不启动游戏。
        class Ready(Exception):
            pass

        with patch.object(module, 'create_recorder_for_task'), patch.object(module, 'ActionJournal', return_value=journal), \
                patch('src.daily_shutdown.capture_daily_game', return_value=None):
            for task in (daily, weekly):
                for single in (False, True):
                    task._single_daily_card = single
                    with patch.object(task, 'build_modules', side_effect=Ready), self.assertRaises(Ready):
                        task.run()
                    debit(task)
        hotel.within = daily
        hotel.task_journal(journal)
        self.assertIs(rb.shared_resource(hotel, 'energy'), daily.shared_budget.energy)
        self.assertEqual(rb.shared_resource(hotel, 'energy').remaining, 0)
        hotel.within = None
        for _ in range(2):
            hotel.task_journal(journal)
            debit(hotel)
        training.check_exit_policy = MagicMock()
        training.config.update({'按培养目标选副本': False, '历练目标': '日常筹备', '日常筹备': '实战锻炼'})
        with patch('src.tasks.TrainingTask.acquire_window_lease'), patch('src.tasks.TrainingTask.ActionJournal', return_value=journal), \
                patch.object(training, '_run_target') as run:
            for _ in range(2):
                training.run()
                self.assertIs(training.energy_config, daily.config)
                self.assertEqual(training._potions, [])
                training._potions.append('used')
                debit(training)
            self.assertEqual(run.call_count, 2)
        daily.config[rb.ENERGY_LIMIT] = 0
        with self.assertRaises(RuntimeError):
            rb.shared_resource(hotel, 'energy')
        executor.get_task_by_class_name.return_value = None
        with self.assertRaisesRegex(RuntimeError, '未找到日常'):
            hotel.task_journal(journal)

    def test_daily_preview_report_and_cleanup(self):
        from unittest.mock import MagicMock, patch
        from src.daily_flow import reward_budget as rb
        from src.daily_flow.report import DailyReport
        try:
            from src.tasks import DailyUnifiedTask as module
        except ModuleNotFoundError as exc:
            if exc.name != 'ok':
                raise
            self.skipTest('需要 OK')
        executor = MagicMock()
        task = module.DailyUnifiedTask(executor=executor, app=None)
        task.config = {**task.default_config, '保存执行报告': False, '咖啡工坊': True,
                       rb.ENABLED: True, rb.TRIP_ENABLED: True, rb.TRIP_LIMIT: 40, rb.TRIP_RESERVE: 70}
        coffee = type('CoffeeTask', (), {'config': {'领取次数': 5}})()
        executor.onetime_tasks = [coffee]
        report = DailyReport.create().finish('completed')

        def run_extra(daily, result, keys):
            coffee.within = daily
            ledger = rb.shared_resource(coffee, 'idle_trip')
            self.assertTrue(ledger.begin('coffee', 20, balance=100, authorized=40))
            self.assertTrue(ledger.confirm('coffee', balance=80, verified=True))
            ledger.blocked(20, balance=80, authorized=20)
            coffee.within = None
            self.assertIsNone(rb.shared_resource(coffee, 'idle_trip'))
            return False

        with patch.object(module, 'DailyOrchestrator') as orchestrator, patch.object(module, 'ActionJournal') as journal, \
                patch.object(module.og, 'my_app', MagicMock(), create=True), \
                patch.object(module.DailyUnifiedTask, 'check_runtime'), patch.object(module.extras, 'run', run_extra):
            journal.return_value.for_module.return_value.has_pending.return_value = False
            orchestrator.return_value.run.return_value = report
            task.run()
        self.assertIn('预计最多消耗 40', task.info['共享行程预览'])
        self.assertIn('已核验消耗 20，剩余额度 20', task.info['共享行程结算'])
        self.assertIn('低于预留 70', task.info['共享行程结算'])
        self.assertIn(task.info['共享行程结算'], report.notes)
        task.clear_results()
        self.assertNotIn('共享行程结算', task.info)

    def test_fresh_round_reads_old_trip_lock_without_blocking_energy(self):
        from pathlib import Path
        from tempfile import TemporaryDirectory
        from src.daily_flow import reward_budget as rb
        from src.daily_flow.contracts import ActionPlan
        from src.daily_flow.journal import ActionJournal
        with TemporaryDirectory() as folder:
            journal = ActionJournal(Path(folder)/'pending.json', Path(folder)/'estate.txt')
            scope = journal.for_module('vine')
            token = scope.begin(ActionPlan('vine', 'vine_reward', 'result', 'vine_claim', '领奖', mutating=True))
            shared = rb.SharedBudget.start({rb.ENABLED: True, rb.TRIP_LIMIT: 40, rb.ENERGY_LIMIT: 60})
            shared.check_records(journal)
            self.assertTrue(shared.locked)
            self.assertEqual(shared.idle_trip.available(balance=200, authorized=40), 0)
            self.assertEqual(shared.energy.available(balance=200, authorized=60), 60)
            self.assertIn('未确认', list(shared.summary())[1])
            self.assertTrue(scope.has_pending())
            self.assertTrue(token)

    def test_settings_are_visible_only_when_enabled(self):
        from unittest.mock import MagicMock
        from src.daily_flow import reward_budget as rb
        try:
            from src.tasks.DailyUnifiedTask import DailyUnifiedTask
        except ModuleNotFoundError as exc:
            if exc.name not in ('ok', 'PySide6', 'pyappify'):
                raise
            self.skipTest(f'需要 {exc.name}')
        task = DailyUnifiedTask(executor=MagicMock(), app=None)
        task.config = dict(task.default_config)
        self.assertNotIn(rb.ENABLED, task.advanced_keys)
        self.assertTrue(task.config[rb.ENABLED])
        self.assertEqual(task.config[rb.ENERGY_LIMIT], 240)
        self.assertFalse(task.config[rb.TRIP_ENABLED])
        self.assertTrue(all(task.config_type[k]['hidden'] for k in (rb.ENABLED, *rb.MAXIMUM)))

    def test_energy_does_not_enable_trip_but_old_limits_survive(self):
        from types import SimpleNamespace
        from src.daily_flow import reward_budget as rb
        from src.daily_flow.modules import energy_refill

        config = dict(rb.DEFAULTS)
        with self.assertRaises(ValueError):
            rb.migrate({rb.ENABLED: True, rb.ENERGY_LIMIT: 540}, config.copy())
        daily = SimpleNamespace(config=config, shared_budget=rb.SharedBudget.start(config))
        for name in ('CoffeeTask', 'VineTask', 'CoffeeIdleTask'):
            child = type(name, (), {'within': daily})()
            self.assertIsNone(rb.shared_resource(child, 'idle_trip'))
        self.assertEqual(rb.shared_resource(daily, 'energy').remaining, 240)
        for enabled in (True, False):
            for limit in (0, 100):
                raw = {rb.ENABLED: enabled, rb.TRIP_LIMIT: limit, rb.ENERGY_LIMIT: 480, energy_refill.LIMIT: 1}
                saved = {**rb.DEFAULTS, **raw}
                rb.migrate(raw, saved)
                self.assertEqual(saved[energy_refill.LIMIT], 1)
                self.assertEqual(saved[rb.ENERGY_LIMIT], 480)
                self.assertEqual(saved[rb.TRIP_ENABLED], enabled)
                self.assertEqual(saved[rb.ENABLED], enabled)
                saved[rb.ENABLED] = not enabled
                account = rb.SharedBudget.start(saved)
                if enabled:
                    self.assertIsNone(account.energy)
                    self.assertEqual(account.idle_trip.limit, limit)
                else:
                    self.assertIsNone(account.idle_trip)
                self.assertFalse(rb.migrate(saved.copy(), saved))

    def test_resume_only_limits_the_enabled_resource(self):
        from src.daily_flow import reward_budget as rb
        from src.daily_flow.resume_budget import snapshot_shared_budget

        for energy, trip, free, limited in ((True, False, 'idle_trip', 'energy'), (False, True, 'energy', 'idle_trip')):
            cfg = {**rb.DEFAULTS, rb.ENABLED: energy, rb.TRIP_ENABLED: trip}
            live = rb.SharedBudget.start(cfg)
            view = snapshot_shared_budget(live, config=cfg)
            self.assertEqual(view.state_for(free), ('disabled', None))
            self.assertEqual(view.state_for(limited), ('verified', 240 if energy else 0))
            self.assertTrue(snapshot_shared_budget(live, config={**cfg, rb.TRIP_ENABLED: not trip}).locked)

    def test_energy_preview_combines_weekly_new_training_and_hotel(self):
        from types import SimpleNamespace
        from src.daily_flow import consumption_plan as cp, reward_budget as rb
        from src.daily_flow.modules import hotel_special, training_run as tr
        try:
            from src.tasks import DailyUnifiedTask as module
        except ModuleNotFoundError as exc:
            if exc.name not in ('ok', 'PySide6', 'pyappify'):
                raise
            self.skipTest(f'需要 {exc.name}')

        def energy_line(config, *, extra_tasks=()):
            shared = rb.SharedBudget.start(config)
            daily = SimpleNamespace(executor=SimpleNamespace(onetime_tasks=list(extra_tasks)))
            est = tr.estimate(config, daily=True)
            return list(module.preview(daily, config, shared, est))[0]

        base = {
            rb.ENABLED: True, rb.ENERGY_LIMIT: 180, rb.ENERGY_RESERVE: 0,
            '自动历练': False, module.WEEKLY_TOGGLE: False,
        }
        # 仅开 1 场周本：之前漏算周本会显示最多消耗 0，现在应显示 60。
        weekly_one = {
            **base, module.WEEKLY_TOGGLE: True,
            cp.WEEK_MODE_KEY: cp.MODE_COUNT, '永恒与瞬息次数': 1, '告别与焚毁次数': 0,
        }
        self.assertIn('预计最多消耗 60', energy_line(weekly_one))

        # 共享上限 100 开 2 场周本：按 60 步长封顶为 60。
        weekly_two_capped = {**weekly_one, rb.ENERGY_LIMIT: 100, '永恒与瞬息次数': 2}
        self.assertIn('预计最多消耗 60', energy_line(weekly_two_capped))

        # 新历练次数消耗（90 精力）+ 1 场周本（60 精力）合算为 150，上限 120 时封顶为 120。
        train_count = {
            **weekly_one,
            '自动历练': True, tr.ALLOW: True,
            cp.TRAIN_MODE_KEY: cp.MODE_COUNT, cp.RATE_KEY: cp.RATE_AUTO,
            cp.TRAIN_COUNT_PLAN_KEY: cp.training_count_to_config([('实战锻炼', 90)]),
        }
        self.assertIn('预计最多消耗 150', energy_line(train_count))
        self.assertIn('预计最多消耗 120', energy_line({**train_count, rb.ENERGY_LIMIT: 120}))
        count_est = tr.estimate(train_count, daily=True)
        self.assertIn('次数消耗', count_est.reason)
        self.assertIn('预计 90 精力', count_est.text())
        self.assertEqual((count_est.cost, count_est.max_energy), (30, 90))
        unauth_count = tr.estimate({**train_count, tr.ALLOW: False}, daily=True)
        self.assertEqual(unauth_count.max_energy, 0)
        self.assertIn('未授权', unauth_count.reason)
        self.assertIn('不消耗精力', unauth_count.text())
        self.assertIn('预计最多消耗 60', energy_line({**train_count, tr.ALLOW: False}))

        # 新历练全部消耗：已授权时按 30 步长封顶；未授权时历练贡献 0，仅计周本 60。
        train_all = {
            **weekly_one,
            rb.ENERGY_LIMIT: 100,
            '自动历练': True, tr.ALLOW: True,
            cp.TRAIN_MODE_KEY: cp.MODE_ALL,
            cp.TRAIN_ALL_PLAN_KEY: cp.training_all_to_config(['实战锻炼']),
        }
        all_est = tr.estimate(train_all, daily=True)
        self.assertIn('全部消耗', all_est.reason)
        self.assertIn('全部消耗', all_est.text())
        self.assertEqual(all_est.cost, 30)
        self.assertIn('预计最多消耗 100', energy_line(train_all))
        self.assertIn('预计最多消耗 90', energy_line({**train_all, module.WEEKLY_TOGGLE: False}))
        self.assertIn('预计最多消耗 60', energy_line({**train_all, tr.ALLOW: False}))
        self.assertIn('预计最多消耗 0', energy_line({**train_all, tr.ALLOW: False, module.WEEKLY_TOGGLE: False}))

        # 兼容 #999 旅馆刷到精力用完（刷取次数 0）+ 周本合算并按共享上限封顶。
        hotel = type('HotelTask', (), {
            'config': {
                hotel_special.CFG_CLAIM_REWARD: True,
                '刷取次数': 0,
                hotel_special.CFG_REWARD_MULT: hotel_special.REWARD_MULT_SINGLE,
                hotel_special.CFG_SINGLE_FALLBACK: True,
            },
        })()
        with_hotel = {**weekly_one, rb.ENERGY_LIMIT: 180, '希尔伯特旅馆': True}
        self.assertIn('预计最多消耗 180', energy_line(with_hotel, extra_tasks=(hotel,)))
