"""一键日常未确认记录的自动留档与交接。全部使用临时目录。"""
import json
import unittest
from pathlib import Path
from tempfile import TemporaryDirectory
from types import SimpleNamespace
from unittest.mock import Mock, patch
from src.daily_flow.actions import ActionGateway, WindowLeaseManager
from src.daily_flow.contracts import ActionPlan, ModuleResult, ModuleStatus
from src.daily_flow.journal import ARCHIVE_DIR_NAME, ActionJournal, PendingOperationError, file_for_return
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

    def archives(self):
        folder = self.path / ARCHIVE_DIR_NAME
        files = []
        for result in folder.glob('*.result.json'):
            meta = json.loads(result.read_text(encoding='utf-8'))
            if meta['status'] == '已归档，结果未核对':
                files.append(folder / meta['archived_file'])
                self.assertIn('不计入到账', meta['note'])
                self.assertIn('未确认游戏到账', meta['basis'])
        return files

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
        self.assertEqual(len(self.archives()), 1)

    def test_old_record_preserved_without_lock(self):
        old = self.root.for_module('gift')
        old.begin(self.plan)
        data = old.path.read_bytes()
        first = FakeModule('gift', '送礼', 10)
        report = self.play(first)
        self.assertFalse(report.pending)
        self.assertEqual((first.calls, self.next.calls), (1, 1))
        self.assertEqual(self.archives()[0].read_bytes(), data)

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
        self.assertFalse(report.pending or self.root.scoped_records())

    def test_hard_stop_prevents_navigation(self):
        def submit(run):
            run.gateway.journal.begin(self.plan)
            raise hard_stop('按下 F10')
        with patch.object(gift.GiftRun, 'run', submit), patch.object(gift.GiftRun, 'back') as back:
            self.play(gift.GiftModule())
        self.assertFalse(back.called or self.next.calls)
        self.assertIn('gift', self.root.scoped_records())
        self.assertFalse(self.archives())  # F10 后既不导航，也不解除原提交保护。

    def test_unknown_page_never_blindly_returns(self):
        def submit(run):
            run.gateway.journal.begin(self.plan)
            raise RuntimeError('剩余次数变化不符')
        self.task.recover_daily = Mock(return_value=None)
        with patch.object(gift.GiftRun, 'run', submit), patch.object(gift.GiftRun, 'wait', return_value=None),              patch.object(gift.GiftRun, 'back') as back:
            self.play(gift.GiftModule())
        self.assertFalse(back.called or self.next.calls)
        self.assertIn('gift', self.root.scoped_records())
        self.assertFalse(self.archives())

    def test_unverified_claim_is_not_repeated_by_same_round_final_claim(self):
        # 先模拟行令提交结果不明、归档后返回；追加玩法结束后，原入口补领不可重发该模块。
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
        self.assertFalse(report.pending or self.root.scoped_records())
        self.assertEqual(self.next.calls, 1)
        archived = self.archives()
        self.assertEqual(len(archived), 1)
        original = archived[0].read_bytes()

        def new_journal():
            return ActionJournal(self.root.path, self.root.legacy_path)

        with patch.object(self.task, 'build_modules', return_value=[first, self.next]), patch.dict(
            self.task.claim_again.__func__.__globals__, {'ActionJournal': new_journal}
        ):
            self.task.claim_again(self.task.config, report)
        self.assertEqual(attempts, [plan.target_key])
        self.assertEqual(self.next.calls, 2)  # 无关的足迹仍可按正常补领路径运行。
        self.assertEqual(archived[0].read_bytes(), original)
        self.assertFalse(report.pending)
        self.assertEqual(report.unconfirmed_modules, ['detective'])
        report.finish('completed')
        self.assertTrue(report.reconcile_completion())
        self.assertEqual(report.overall_status, 'partial')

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
        self.assertEqual(archived[0].read_bytes(), original)

    def test_restart_each_scope_standalone_and_daily(self):
        from src.daily_flow.stop_outcome import StopReport
        # 各玩法真正写进记录的话，和收起时报的点数
        paid = {'training': ('日常筹备，入场前精力 184，双倍标价 60，核对历练成功及获得页面', '60 点精力'),
                'hotel': ('精力 184 → 124，住宿激励单倍领取', '60 点精力'),
                'weekly_review': ('重案回顾「永恒与瞬息」领奖确认：面板当前精力 184/240、消耗 60 精力领取 x1 奖励', '60 点精力'),
                'coffee': ('空闲行程 120 → 100，获得道具 20000', '20 点空闲行程'),
                'vine': ('竞秘成功，领取 2 份，空闲行程 120 → 110，获得道具 10000', '10 点空闲行程'),
                'street': ('空闲行程减少 20，获得古董币 20000', '20 点空闲行程')}
        from src.daily_flow.reward_budget import SharedBudget
        self.task.config.update({'跨任务共享预算': True, '共享精力上限': 60, '共享空闲行程上限': 40})
        self.addCleanup(setattr, self.task, 'shared_budget', None)
        for case in (
            'training training_reward single training_confirm', 'hotel hotel_reward result 单倍领取',
            'weekly_review weekly_reward 永恒与瞬息 weekly_claim_confirm', 'coffee coffee_reward result coffee_claim',
            'vine vine_reward result vine_claim', 'street street_reward result street_claim',
            'gift gift_buy gift_shop gift_shop_confirm', 'hotel_perks activate 会员特权 激活',
            'hotel_refresh refresh 催化剂选择 刷新', 'estate income 城市地产 当前可领取',
            'estate_assist assist_claim 城市地产 assist_claim', 'mail mail-1 reward_mail mail_all',
            'reputation reputation-1 reward_reputation rep_claim',
            'achievement achievement-1 reward_achievement achievement_claim',
            'roam roam-1 reward_roam footprint_claim', 'detective detective-1 pass_tasks pass_tasks_claim',
        ):
            kind, action, page, target = case.split()
            for daily in (False, True):
                with self.subTest(kind=kind, daily=daily):
                    scope = self.root.for_module(kind)
                    effect, cost = paid.get(kind, ('未确认', ''))
                    scope.begin(ActionPlan(kind, action, page, target, effect, mutating=True))
                    original = scope.path.read_bytes()
                    other = kind in {'gift', 'hotel_perks', 'hotel_refresh'}
                    if daily:
                        self.task.shared_budget = SharedBudget(self.task.config)
                        first = FakeModule(kind)
                        report = DailyOrchestrator(self.task, [first], self.gateway,
                                                   lease_manager=WindowLeaseManager()).run()
                        if other:
                            self.assertEqual(scope.path.read_bytes(), original)
                            scope.path.unlink()
                            continue
                        self.assertEqual(first.calls, 1)
                        self.assertFalse(report.pending or report.initial_locks or report.verified_count)
                        notes = ''.join(report.notes)
                        self.assertIn('不计到账', notes)
                        self.assertEqual('可能已经花了' in notes, bool(cost))
                        self.assertIn(cost, notes)
                    else:
                        single = Mock(within=None)
                        with WindowLeaseManager().acquire() as lease:
                            StopReport.note_start(single, self.root, lease)
                            if other or cost:
                                self.assertEqual(scope.path.read_bytes(), original)
                                scope.path.unlink()
                                continue
                            self.root.for_module(kind).assert_clear()
                        single.info_set.assert_called_once()
                    self.assertFalse(scope.path.exists())
                    self.assertIn(original, [file.read_bytes() for file in self.archives()])

    def test_previous_snapshot_replaced_or_blocked_is_never_filed(self):
        scope = self.root.for_module('gift')
        scope.begin(self.plan)
        old = self.root.scoped_records()
        changed = json.loads(scope.path.read_bytes())
        changed['uncertain'] = '新记录'
        scope.path.write_text(json.dumps(changed), encoding='utf8')
        original = scope.path.read_bytes()
        with WindowLeaseManager().acquire() as lease:
            self.assertFalse(self.root.file_previous(lease, old))
            for path in (self.root.path, self.root.legacy_path, self.root.for_module('mail').path,
                         self.path / 'daily-pending-archiving-test.json', self.path / 'daily-pending-blocked-test.json'):
                with self.subTest(path.name):
                    path.write_bytes(b'{')
                    self.assertFalse(self.root.file_previous(lease))
                    self.assertEqual(scope.path.read_bytes(), original)
                    path.unlink()
        self.assertFalse(self.archives())

    def test_shared_budget_and_shop_on_restart(self):
        from src.daily_flow.reward_budget import SharedBudget
        from tests.test_pending_records import vine_record
        shop = self.root.vine_shop()
        raw = json.dumps(vine_record()).encode()
        shop.path.write_bytes(raw)
        self.root.for_module('training').begin(ActionPlan('training', 'training_reward', 'single',
                                                          'training_confirm', '入场前精力 90，单倍标价 30，核对', mutating=True))
        self.root.coffee_reward().begin(ActionPlan('coffee', 'coffee_reward', 'result', 'coffee_claim',
                                                   '空闲行程 120 → 100，获得道具 20000', mutating=True))
        budget = SharedBudget({'共享精力上限': 60, '共享空闲行程上限': 40})
        budget.check_records(self.root)
        self.assertTrue(budget.energy.journal_locked and budget.idle_trip.journal_locked)
        self.task.config['跨任务共享预算'] = True
        self.task.config.update({'共享精力上限': 60, '共享空闲行程上限': 40})
        self.task.shared_budget = budget
        self.addCleanup(setattr, self.task, 'shared_budget', None)
        report = self.play(FakeModule('training'))
        budget.check_records(self.root)
        self.assertFalse(budget.locked or report.pending or report.verified_count)
        self.assertNotIn('已锁定', ''.join(budget.summary()))
        self.assertEqual(shop.path.read_bytes(), raw)
        self.assertEqual(len(self.archives()), 2)

    def test_a_possible_cost_still_counts_against_the_same_days_limit(self):
        """授权 40，上一轮可能已经花了 20。同一天重新运行、换成同资源的另一项，只剩 20；隔天按新的一轮算。"""
        from datetime import datetime, timedelta, timezone
        from src.daily_flow import checkpoint_identity
        from src.daily_flow.reward_budget import SharedBudget
        noon = datetime(2026, 12, 29, 4, tzinfo=timezone.utc)      # 北京时间中午
        self.task.config.update({'跨任务共享预算': True, '共享精力上限': 60, '共享空闲行程上限': 40})
        for kind, effect, days, left in (('coffee', '空闲行程 120 → 100，获得道具 20000', 1, 40),
                                         ('coffee', '空闲行程 120 → 100，获得道具 20000', 0, 20),
                                         ('coffee', '行程', 0, None)):
            with self.subTest(effect=effect, days=days):
                scope = self.root.coffee_reward()
                with patch('src.daily_flow.journal._now', return_value=(noon-timedelta(days=days)).isoformat()):
                    scope.begin(ActionPlan('coffee', 'coffee_reward', 'result', 'coffee_claim', effect, mutating=True))
                self.task.shared_budget = budget = SharedBudget(self.task.config)
                self.addCleanup(setattr, self.task, 'shared_budget', None)
                vine = FakeModule('vine')       # 换一个花同一种资源的玩法
                with patch('src.daily_flow.reward_budget.datetime', wraps=datetime) as clock:
                    clock.now.return_value = noon
                    report = self.play(vine)
                budget.check_records(self.root)
                notes = ''.join(report.notes)
                if left is None:                # 说不出花了多少：不收，锁照旧
                    self.assertEqual((vine.calls, scope.path.exists(), report.pending), (0, True, True))
                    self.assertEqual(budget.idle_trip.available(balance=100, authorized=40), 0)
                    continue
                self.assertEqual((vine.calls, scope.path.exists(), report.pending, report.verified_count), (1, False, False, 0))
                self.assertEqual(budget.idle_trip.available(balance=100, authorized=40), left)
                self.assertEqual((budget.idle_trip.spent, budget.energy.remaining), (0, 60))
                self.assertIn('可能已经花了 20 点空闲行程', notes)
                self.assertEqual('这一轮还能用 20 点' in notes, not days)

    def test_restarting_again_the_same_day_does_not_give_the_points_back(self):
        """授权 40、可能已经花了 20：第一次重新开始剩 20，什么都没花就退出，再开几次仍是 20。隔天才恢复。"""
        from datetime import datetime, timedelta, timezone
        from src.daily_flow.reward_budget import SharedBudget
        noon = datetime(2026, 12, 29, 4, tzinfo=timezone.utc)      # 北京时间中午
        self.task.config.update({'跨任务共享预算': True, '共享精力上限': 60, '共享空闲行程上限': 40})
        self.addCleanup(setattr, self.task, 'shared_budget', None)
        scope = self.root.coffee_reward()
        with patch('src.daily_flow.journal._now', return_value=(noon-timedelta(hours=1)).isoformat()):
            scope.begin(ActionPlan('coffee', 'coffee_reward', 'result', 'coffee_claim',
                                   '空闲行程 120 → 100，获得道具 20000', mutating=True))

        def restart(now):
            self.task.shared_budget = budget = SharedBudget(self.task.config)
            with patch('src.daily_flow.reward_budget.datetime', wraps=datetime) as clock:
                clock.now.return_value = now
                report = self.play(FakeModule('vine'))
            budget.check_records(self.root)
            self.assertFalse(report.pending or report.verified_count or budget.idle_trip.spent)
            return budget.idle_trip.available(balance=200, authorized=200), budget.energy.remaining, ''.join(report.notes)

        for n in range(3):
            with self.subTest(restart=n+1):
                left, energy, notes = restart(noon+timedelta(minutes=n))
                self.assertEqual((left, energy), (20, 60))
                self.assertEqual('还没核对' in notes, n > 0)
        self.assertEqual(len(self.archives()), 1)
        self.task.config['共享空闲行程上限'] = 100       # 当天改了上限，那 20 点照样留着
        self.assertEqual(restart(noon)[0], 80)
        self.task.config['共享空闲行程上限'] = 40
        self.assertEqual(restart(noon+timedelta(days=1))[:2], (40, 60))
        copy, = self.archives()
        result = copy.with_name(copy.stem + '.result.json')
        meta = json.loads(result.read_text(encoding='utf-8'))
        changed = lambda **new: json.dumps({**meta, **new}, ensure_ascii=False).encode('utf-8')
        # 原件和结果成对核对：缺一份、写坏了、状态或类别不认识，都算不准，锁住这一种额度；不花精力，精力不受影响
        for what, path, raw in (('结果没了', result, None), ('原件没了', copy, None), ('结果写坏', result, b'{'),
                                ('状态不认识', result, changed(status='好了')), ('没有状态', result, changed(status=None)),
                                ('类别写坏', result, changed(kind='mail')), ('原件被改', copy, copy.read_bytes().replace(b'100', b'119'))):
            with self.subTest(what):
                keep = path.read_bytes()
                path.unlink() if raw is None else path.write_bytes(raw)
                # 原件没了只剩文件名里的时间，那是真的今天
                left, energy, notes = restart(datetime.now(timezone.utc) if what == '原件没了' else noon)
                self.assertEqual((left, energy), (0, 60))
                self.assertIn('不再花共享的空闲行程额度', notes)
                path.write_bytes(keep)
        result.write_bytes(changed(status='已归档'))
        self.assertEqual(restart(noon)[:2], (40, 60))
        result.write_bytes(changed())
        self.assertEqual(restart(noon)[:2], (20, 60))

    def coffee_archive(self):
        from src.daily_flow.reward_budget import SharedBudget
        self.task.config.update({'跨任务共享预算': True, '共享空闲行程上限': 40})
        self.addCleanup(setattr, self.task, 'shared_budget', None)
        scope = self.root.coffee_reward()
        scope.begin(ActionPlan('coffee', 'coffee_reward', 'result', 'coffee_claim',
                               '空闲行程 120 → 100，获得道具 20000', mutating=True))
        self.task.shared_budget = SharedBudget(self.task.config)
        self.play(FakeModule('vine'))
        copy, = self.archives()
        self.assertFalse(scope.path.exists())
        result = copy.with_suffix('.result.json')
        return scope.path, copy, result, json.loads(result.read_bytes())

    def test_swapped_manual_result_holds_budget(self):
        _, _, result, meta = self.coffee_archive()
        result.write_text(json.dumps(dict(meta, status='已归档', sha256='0'*64)), encoding='utf-8')
        self.assertEqual(self.root.filed_today(lambda _: True), ([], {'coffee'}))

    def test_manual_archive_supersedes_only_its_own_unchecked_copy(self):
        from src.daily_flow.journal import archive_pending_record, list_pending_records
        path, copy, _, _ = self.coffee_archive()
        path.write_bytes(copy.read_bytes())  # 自动归档写完结果后中断，原件还在。
        record, = list_pending_records(self.root)
        archive_pending_record(record, journal=self.root, confirmed=True, lease_manager=WindowLeaseManager())
        self.assertEqual(self.root.filed_today(lambda _: True), ([], set()))

        self.root.coffee_reward().begin(ActionPlan('coffee', 'coffee_reward', 'result', 'coffee_claim',
                                                   '空闲行程 100 → 80，获得道具 20000', mutating=True))
        self.play(FakeModule('vine'))
        pending, uncertain = self.root.filed_today(lambda _: True)
        self.assertFalse(uncertain)
        self.assertEqual(len(pending), 1)
        self.assertNotEqual(pending[0].digest, record.digest)

    def test_failed_archive_needs_the_same_original(self):
        path, copy, result, meta = self.coffee_archive()
        result.write_text(json.dumps(dict(meta, status='未归档：无法移出原记录')), encoding='utf-8')
        path.write_bytes(copy.read_bytes())
        self.assertEqual(self.root.filed_today(lambda _: True), ([], set()))
        path.unlink()
        self.assertEqual(self.root.filed_today(lambda _: True), ([], {'coffee'}))

    def test_interrupted_copy_counts_once_across_restarts(self):
        from src.daily_flow.reward_budget import SharedBudget
        path, copy, result, _ = self.coffee_archive()
        path.write_bytes(copy.read_bytes())
        with self.subTest('已写结果但尚未移走'):
            self.assertEqual(self.root.filed_today(lambda _: True), ([], set()))
        result.unlink()
        for n in range(3):
            self.task.shared_budget = budget = SharedBudget(self.task.config)
            self.play(FakeModule('vine'))
            with self.subTest(restart=n+1):
                self.assertEqual(budget.idle_trip.available(balance=100, authorized=40), 20)

    def test_changed_archive_cannot_restore_energy(self):
        from src.daily_flow.reward_budget import SharedBudget
        self.task.config.update({'跨任务共享预算': True, '共享精力上限': 60, '共享空闲行程上限': 40})
        self.task.shared_budget = SharedBudget(self.task.config)
        self.addCleanup(setattr, self.task, 'shared_budget', None)
        with patch('src.daily_flow.journal._now', return_value='2026-12-29T12:00:00+08:00'):
            self.root.for_module('training').begin(ActionPlan(
                'training', 'training_reward', 'single', 'training_confirm', '单倍标价 30，核对', mutating=True))
            self.play(FakeModule('training'))
        copy, = self.archives()
        raw = copy.read_bytes()
        for before, after in ((b'2026-12-29', b'2026-12-28'), (b'training_reward', b'training_restart')):
            with self.subTest(after=after):
                changed = raw.replace(before, after)
                if after == b'training_restart':
                    changed = changed.replace(b'single', b'result').replace(b'training_confirm', b'training_retry')
                copy.write_bytes(changed)
                self.assertEqual(self.root.filed_today(lambda when: when.date().isoformat() == '2026-12-29'),
                                 ([], {'training'}))

    def test_single_start_keeps_gift_purchase(self):
        from src.daily_flow.stop_outcome import StopReport
        scope = self.root.for_module('gift')
        scope.begin(ActionPlan('gift', 'gift_buy', 'gift_shop', 'gift_shop_confirm', '古董币 50 → 30', mutating=True))
        with WindowLeaseManager().acquire() as lease:
            StopReport.note_start(Mock(within=None), self.root, lease)
        self.assertTrue(scope.path.exists())

    def test_extras_only_and_same_round(self):
        from src.daily_flow.stop_outcome import StopReport
        scope = self.root.for_module('training')
        scope.begin(ActionPlan('training', 'training_reward', 'single', 'training_confirm', '单倍标价 30，核对', mutating=True))
        with WindowLeaseManager().acquire() as lease:
            StopReport.note_start(Mock(within=self.task), self.root, lease)
        self.assertTrue(scope.path.exists())
        run = DailyOrchestrator(self.task, [], self.gateway, lease_manager=WindowLeaseManager())
        report = run.run()
        self.assertTrue(report.initial_locks and report.pending and scope.path.exists())
        self.assertIn('游戏内核对', report.notes[-1])

    def test_hotel_refresh_keeps_local_lock_across_restart(self):
        # #352 的付费刷新只约束本局，不能被日常留档解锁，也不阻断无关分项。
        scope = self.root.for_module('hotel_refresh')
        plan = ActionPlan('hotel_refresh', 'refresh', '催化剂选择', '刷新',
                          '招待券 200 → 180，刷新次数 3 → 2，原牌组回执不明', mutating=True)
        token = scope.begin(plan)
        scope.mark_uncertain(token, '未核验牌组与扣费')
        original = scope.path.read_bytes()
        record = self.root.scoped_records()['hotel_refresh']
        self.assertTrue(record.archivable)
        self.assertNotIn('hotel_refresh', self.root.orchestration_locks())
        with WindowLeaseManager().acquire() as lease:
            self.assertFalse(scope.file_unverified(lease))
            self.assertFalse(file_for_return(ActionGateway(self.task, scope), lease))
            reopened = self.root.for_module('hotel_refresh')
            self.assertFalse(reopened.file_unverified(lease, record))
        with self.assertRaises(PendingOperationError):
            self.root.for_module('hotel_refresh').assert_clear()
        first = FakeModule('gift', '送礼', 10)
        report = self.play(first)
        self.assertEqual((first.calls, self.next.calls), (1, 1))
        self.assertFalse(report.pending)
        self.assertEqual(scope.path.read_bytes(), original)
        self.assertFalse(self.archives())

    def test_existing_dedicated_review_takes_precedence(self):
        self.task.config['侦探行令'] = True
        old = self.root.for_module('detective')
        old.begin(ActionPlan('detective', 'detective-3', 'pass_tasks', 'pass_tasks_claim',
                             '旧账号或游戏日未核对', mutating=True))
        original = old.path.read_bytes()
        first = FakeModule('detective', '侦探行令', 10)
        first.check_pending = Mock(return_value=False)
        report = self.play(first)
        first.check_pending.assert_called_once()
        self.assertEqual((first.calls, self.next.calls), (1, 1))
        self.assertFalse(report.pending or report.initial_locks)
        self.assertEqual(self.archives()[0].read_bytes(), original)

    def test_stop_during_archive_keeps_original(self):
        scope = self.root.for_module('gift')
        scope.begin(self.plan)
        original = scope.path.read_bytes()

        def interrupt(stage):
            if stage == 'guard_written':
                hard_stop('按下 F10')

        with WindowLeaseManager().acquire() as lease, patch('src.daily_flow.journal._crash_point', side_effect=interrupt):
            self.assertFalse(scope.file_unverified(lease))
        self.assertEqual(scope.path.read_bytes(), original)
        self.assertFalse(self.archives())

    def test_independent_old_mode_and_unknown_global_keep_original(self):
        self.root.auto_file = False
        old = self.root.for_module('gift')
        old.begin(self.plan)
        original = old.path.read_bytes()
        first = FakeModule('gift', '送礼', 10)
        report = self.play(first)
        self.assertTrue(report.pending)
        self.assertEqual(first.calls, 0)
        self.assertEqual(old.path.read_bytes(), original)
        self.assertFalse(self.archives())

        self.root.auto_file = True
        self.root.path.write_bytes(b'invalid global pending')
        with WindowLeaseManager().acquire() as lease:
            self.assertFalse(self.root.for_module('gift').file_unverified(lease, self.root.scoped_records()['gift']))
        self.assertEqual(old.path.read_bytes(), original)
        self.assertEqual(self.root.path.read_bytes(), b'invalid global pending')
        self.assertFalse(self.archives())
