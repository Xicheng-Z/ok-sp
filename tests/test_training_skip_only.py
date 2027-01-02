"""历练没领到奖时只跳过历练。用模拟画面走「日常调度 → 历练 → 退回大世界 → 下一项」，不连接游戏。"""
from types import SimpleNamespace as NS
import unittest
from unittest.mock import Mock, patch

from src.daily_flow import battle_mode, consumption_plan as cp, extras
from src.daily_flow.actions import ActionGateway, WindowLeaseManager
from src.daily_flow.contracts import ActionPlan, EvidenceLevel, ModuleResult, ModuleStatus
from src.daily_flow.orchestrator import DailyOrchestrator
from src.daily_flow.window_retry import INTERRUPTIONS, TakenOver, blocked, hard_stop
from tests import test_training_rates as rates, test_training_run as simulation

tr, A = rates.tr, rates.A
COFFEE = '咖啡工坊'
MISSED = '领奖点对中并冲刺 2.0 秒后未确认领奖页；连点 F 3 次，最后页面 unknown，未提交领取'
if tr is not None:
    from src.daily_flow.modules import daily_training, training_return


@unittest.skipIf(tr is None, '需要 NumPy')
class SkipOnlyTrainingTests(unittest.TestCase):
    session, sample, click, start = (getattr(rates.TrainingRatesTests, name) for name in
                                     ('session', 'sample', 'click', 'start'))

    def setUp(self):
        self.addCleanup(INTERRUPTIONS.clear)
        self.enterContext(patch.object(tr, 'open_session', self.session))
        self.enterContext(patch.object(tr.combat, 'run_combat', self.combat))
        self.enterContext(patch.object(tr, 'monotonic', lambda: self.now))
        self.enterContext(patch.object(training_return, 'recognize', self.recognize))
        self.reset()

    def reset(self):
        simulation.TrainingRunTest.setUp(self)
        INTERRUPTIONS.clear()
        self.page = 'world'     # 现在停在哪：大世界、领奖窗口（reward），或认不出的画面（None）
        self.closes = True      # 领奖窗口按 Esc 关不关得掉
        self.escapes = self.fights = self.now = 0
        self.fault, self.followed = None, []
        window = NS(hwnd=19, visible_monitors=[])
        self.native = NS(hwnd_window=window, target=19, size=(1920, 1080), check=Mock(), send_reward_esc=self.esc,
                         click_client=self.click, activity_keys=self.keys, activity_tap_during_hold=Mock())
        vars(self.task).update(
            executor=NS(method=NS(hwnd_window=window), interaction=NS(foreground_input=lambda: self.native),
                        check_enabled=Mock(), feature_set=Mock(), _last_frame_time=0),
            next_frame=self.frame, check_exit_policy=Mock(), recover_daily=Mock(side_effect=self.recover),
            wait_window_ready=Mock(return_value=False), check_runtime=Mock(), _daily_simple_confirmed=True)
        self.start(120, None)

    def frame(self):
        self.task.executor._last_frame_time += 1
        return NS(shape=(1080, 1920, 3))

    def recognize(self, frame, task, features, hit, *, after_fight=False):
        if self.page is None or self.page == 'reward' and not after_fight:
            return None
        return self.page, None

    def esc(self, guard):
        guard()
        self.assertEqual(self.page, 'reward', '只有领奖窗口开着才按 Esc')
        self.escapes += 1
        if self.closes:
            self.page = 'world'

    def recover(self, following, lease, gateway, **options):
        """和真实的返回复核一样只看画面，停手信号优先。"""
        lease.assert_valid()
        stopped = INTERRUPTIONS.hard_stop or INTERRUPTIONS.blocked
        return 'home' if self.page == 'world' and not stopped else None

    def combat(self, *args, **kwargs):
        self.fights += 1
        self.view = tr.Scene('reward_world', reward_star=(960, 400), reward_star_checked=True)
        return '模拟战斗结束'

    def keys(self, buttons, seconds, guard, release_when=None):
        guard()
        self.assertEqual(buttons, ('w', 'shift'))
        self.assertFalse(release_when())
        self.view, self.page = self.after_sprint

    def modules(self):
        """一键日常的三种历练：按预算、次数消耗、全部消耗。"""
        yield 'DailyTraining', lambda: daily_training.DailyTraining(A), {
            cp.TRAIN_MODE_KEY: cp.MODE_LEGACY, tr.TARGET: '日常筹备', '日常筹备': A, tr.RATE: tr.SINGLE, tr.BUDGET: 30}
        yield 'DailyTrainingCount', lambda: daily_training.DailyTrainingCount(cp.SINGLE, ((A, 30),)), {
            cp.TRAIN_MODE_KEY: cp.MODE_COUNT, tr.RATE: cp.SINGLE,
            cp.TRAIN_COUNT_PLAN_KEY: cp.training_count_to_config(((A, 30),))}
        yield 'DailyTrainingAll', lambda: daily_training.DailyTrainingAll((A,)), {
            cp.TRAIN_MODE_KEY: cp.MODE_ALL, cp.TRAIN_ALL_PLAN_KEY: cp.training_all_to_config((A,))}

    def run_daily(self, module=None, *, last=False, tail=()):
        """跑一轮日常：历练，后面一项（last 时没有），再加排在末尾的单独任务。返回报告和单独任务有没有跑。"""
        if module is None:
            name, make, config = [*self.modules()][-1]
            self.task.config.update(config)
            module = make()

        def follow(task, lease, gateway):
            self.followed.append(self.page)
            return ModuleResult('gift', ModuleStatus.COMPLETED, '送礼', EvidenceLevel.LIVE_VERIFIED, returned_home=True)

        gift = NS(module_id='gift', title='送礼', order=40, evidence_level=EvidenceLevel.LIVE_VERIFIED, run=follow)
        schedule = extras.Schedule(list(tail)) if tail else None
        report = DailyOrchestrator(
            self.task, [module, *([] if last else [gift])], ActionGateway(self.task, self.journal),
            config={'自动执行授权': True, '总超时（秒）': 900}, clock=lambda: self.now,
            lease_manager=WindowLeaseManager(), extra_schedule=schedule).run()
        if not tail:
            return report, None
        done = extras.result(COFFEE, ModuleStatus.COMPLETED, ''), True
        with patch.object(extras, 'go_home'), patch.object(extras, 'run_one', return_value=done) as extra:
            extras.run(self.task, report, schedule.tail)
        return report, extra.called

    def fight(self, ending, page):
        """替换整场历练：进场，停在 page，再按 ending 结束（报错、先执行再报错，或只返回说明）。"""
        def run(*args, receipt, **options):
            self.fights += 1
            receipt.entered = receipt.fought = True
            self.page = page
            result = ending(receipt) if callable(ending) else ending
            if isinstance(result, BaseException):
                raise result
            return result
        return patch.object(tr, 'run_training', side_effect=run)

    def check_skipped(self, report, escapes):
        """只跳过历练：打一次、没领、没花精力，窗口最多按一次 Esc，下一项从大世界开始。"""
        self.assertEqual((self.fights, self.escapes, self.followed), (1, escapes, ['world']))
        self.assertEqual((self.claims, self.balance), ([], 120))
        self.assertFalse(self.journal.has_pending())
        training, gift = report.modules
        self.assertIn(training.status, (ModuleStatus.FAILED, ModuleStatus.UNCONFIRMED))
        self.assertTrue(training.returned_home)
        self.assertEqual(gift.status, ModuleStatus.COMPLETED)
        self.assertFalse(report.round_stopped or report.pending)
        self.assertNotEqual(report.overall_status, 'completed')

    def test_sprint_without_the_window_goes_on_from_the_world(self):
        """用真实的对中、冲刺代码。冲刺后还能走动，或者窗口来得太晚没认出来，都接着做下一项。"""
        walking = tr.Scene('reward_walk', reward_star_checked=True)
        for view, page, reason in ((walking, 'world', '仍在战后移动页'), (tr.Scene(), 'reward', '未确认领奖页')):
            with self.subTest(page=page):
                self.reset()
                self.after_sprint = view, page
                report, _ = self.run_daily()
                self.check_skipped(report, int(page == 'reward'))
                self.assertIn(reason, report.modules[0].note)
                self.assertEqual(self.moves.count('training_confirm'), 0)

    def test_window_after_an_unconfirmed_fight_is_left_open(self):
        """用真实的开战流程：战斗函数返回了，但之后没认出战后画面，就不算打完，领奖窗口原样留着。"""
        def combat(*args, **kwargs):
            self.fights += 1
            self.view, self.page = tr.Scene(), 'reward'
            return '战斗画面消失，已停止'
        self.task.sleep = lambda seconds: setattr(self, 'now', self.now+seconds)
        with patch.object(tr.combat, 'run_combat', combat):
            report, _ = self.run_daily()
        self.assertEqual((self.fights, self.escapes, self.followed, self.page), (1, 0, [], 'reward'))
        self.assertIn('未确认战后', report.modules[0].note)
        self.assertTrue(report.round_stopped)

    def test_every_kind_of_training_skips_only_itself(self):
        for name, make, config in [*self.modules()]:
            for ending in (RuntimeError(MISSED), '领奖页未读清当前精力，未提交领取'):
                for page in ('world', 'reward'):
                    with self.subTest(name=name, ending=str(ending)[:6], page=page):
                        self.reset()
                        self.task.config.update(config)
                        with self.fight(ending, page):
                            report, _ = self.run_daily(make())
                        self.check_skipped(report, int(page == 'reward'))

    def test_window_stays_open_when_nothing_follows(self):
        with self.fight(RuntimeError(MISSED), 'reward'):
            report, _ = self.run_daily(last=True)
        self.assertEqual((self.escapes, self.page), (0, 'reward'))
        self.task.recover_daily.assert_not_called()
        self.assertTrue(report.round_stopped)

    def test_extras_at_the_end_still_run_after_the_last_daily_item(self):
        for page, runs in (('world', True), ('reward', True), (None, False)):
            with self.subTest(page=page):
                self.reset()
                with self.fight(RuntimeError(MISSED), page):
                    report, extra = self.run_daily(last=True, tail=[COFFEE])
                self.assertEqual((extra, self.escapes), (runs, int(page == 'reward')))
                self.assertEqual(report.modules[-1].status, ModuleStatus.COMPLETED if runs else ModuleStatus.PENDING)

    def test_page_that_cannot_be_left_stops_the_round(self):
        """关不掉就不再按，认不出的画面一次也不按。都不算回到大世界，后面不做。"""
        for page, escapes in (('reward', 1), (None, 0)):
            with self.subTest(page=page):
                self.reset()
                self.closes = False
                with self.fight(RuntimeError(MISSED), page):
                    report, _ = self.run_daily()
                self.assertEqual((self.fights, self.escapes, self.followed), (1, escapes, []))
                self.assertTrue(report.round_stopped)

    def test_window_is_closed_only_when_this_fight_is_unclaimed(self):
        """没进场、点了进入但没确认打完，或者这一场已经领过：不知道窗口是哪来的，不按 Esc，停下。"""
        def not_entered(receipt):
            receipt.entered = receipt.fought = False
            return RuntimeError('没有进场')

        def not_finished(receipt):
            receipt.fought = False
            return RuntimeError('点击「进入历练」后未确认限时战斗，未重复点击')

        def claimed(receipt):
            receipt.submitted = receipt.verified = True
            return RuntimeError('领取后没有退出来')

        def second_round(receipt):
            receipt.submitted = receipt.verified = receipt.exited = True
            receipt.fought = True
            receipt.later_rounds.append(tr.TrainingReceipt(entered=True, fought=True))
            return RuntimeError(MISSED)

        def second_round_unfinished(receipt):
            second_round(receipt)
            receipt.later_rounds[-1].fought = False     # 第一场打完不算数
            return RuntimeError(MISSED)

        for name, make, config in [*self.modules()]:
            for ending, escapes in ((not_entered, 0), (not_finished, 0), (claimed, 0), (second_round, 1),
                                    (second_round_unfinished, 0)):
                with self.subTest(name=name, ending=ending.__name__):
                    self.reset()
                    self.task.config.update(config)
                    with self.fight(ending, 'reward'):
                        report, _ = self.run_daily(make())
                    self.assertEqual((self.escapes, len(self.followed)), (escapes, escapes))
                    self.assertEqual(report.round_stopped, not escapes)

    def test_player_f10_focus_and_timeout_still_stop_the_round(self):
        """玩家接手、F10、失焦没恢复、总超时、换了窗口：领奖窗口原样留着，一次 Esc 也不按。"""
        def expire(receipt):
            self.now = 900
            return RuntimeError(MISSED)

        def another_window(receipt):
            self.native.target = 20
            return RuntimeError(MISSED)

        def f10_while_leaving(receipt):
            self.native.check.side_effect = lambda: self.raises(hard_stop('按下 F10，停止本次前台操作'))
            return RuntimeError(MISSED)

        for name, make, config in [*self.modules()]:
            for ending in (TakenOver('检测到手动按键，停止活动输入'),
                           lambda receipt: hard_stop('检测到手动操作键盘或鼠标'),
                           lambda receipt: hard_stop('按下 F10，停止本次前台操作'),
                           lambda receipt: blocked('所选窗口不在前台，已停止输入。'), expire, another_window,
                           f10_while_leaving):
                with self.subTest(name=name, ending=getattr(ending, '__name__', ending)):
                    self.reset()
                    self.task.config.update(config)
                    with self.fight(ending, 'reward'):
                        report, extra = self.run_daily(make(), tail=[COFFEE])
                    self.assertEqual((self.fights, self.escapes, self.followed, extra), (1, 0, [], False))
                    self.assertEqual(self.page, 'reward')
                    self.assertTrue(report.round_stopped)

    def test_player_takeover_before_the_fight_or_on_the_way_back_stops_the_round(self):
        """开战前检查操作模式时，或者没领到奖退回途中，玩家按了键：不按 Esc，后面也不做。"""
        pressed = TakenOver('检测到手动按键或鼠标操作，停止子会话输入')

        def while_leaving(receipt):
            self.native.check.side_effect = [pressed, *[None] * 99]
            return RuntimeError(MISSED)

        by_budget, _, all_energy = self.modules()
        for name, make, config in (by_budget, all_energy):      # 次数消耗不在这里检查操作模式
            for preparing in (True, False):
                with self.subTest(name=name, preparing=preparing):
                    self.reset()
                    self.task.config.update(config)
                    self.task._daily_simple_confirmed = not preparing
                    self.task.prepare_daily = Mock(side_effect=pressed)
                    with patch.object(battle_mode, 'available', return_value=True), self.fight(while_leaving, 'world'):
                        report, _ = self.run_daily(make())
                    self.assertEqual((self.fights, self.escapes, self.followed), (int(not preparing), 0, []))
                    self.assertTrue(report.round_stopped)

    @staticmethod
    def raises(error):
        raise error

    def test_claim_without_a_result_never_presses_esc(self):
        """已经点了领取、没看清结果：不碰窗口。窗口还开着就停，已经在大世界才接着做，都不重打。"""
        def submitted(receipt):
            scope = self.journal.for_module('training')
            scope.begin(ActionPlan('training', 'claim', 'single', A, '历练结算', mutating=True))
            receipt.submitted = True
            return RuntimeError('领取后没有看到结算')
        for page, followed in (('reward', []), ('world', ['world'])):
            with self.subTest(page=page):
                self.reset()
                with self.fight(submitted, page):
                    self.run_daily()
                self.assertEqual((self.fights, self.escapes, self.followed), (1, 0, followed))


if __name__ == '__main__':
    unittest.main()
