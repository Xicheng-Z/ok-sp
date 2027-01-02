"""重案回顾 runner 的离线测试：假页面状态机 + 假输入，不创建真实游戏输入实例。"""
import json
import os
from datetime import datetime
from math import radians, tan
from pathlib import Path
from tempfile import TemporaryDirectory
from types import SimpleNamespace
from unittest import TestCase, skipIf
from unittest.mock import Mock, create_autospec, patch

from src.daily_flow.actions import ActionGateway, acquire_window_lease
from src.daily_flow.contracts import EvidenceLevel, ModuleResult, ModuleStatus
from src.daily_flow import reconnect, reward_budget
from src.daily_flow.journal import ActionJournal, NoPendingJournal
from src.daily_flow.orchestrator import DailyOrchestrator
from src.daily_flow.report import DailyReport
from src.daily_flow.window_retry import INTERRUPTIONS
from tests.test_daily_flow_estate import load_task

try:
    from src.daily_flow.modules import weekly_review as wr
    from src.daily_flow.modules import weekly_review_runner as runner
    from src.daily_flow.modules import training_run as tr
    from src.daily_flow.modules.pc_ui import TODO_TRAINING
    from src.daily_flow.modules.reward_ui import HOME, MENU
except ModuleNotFoundError as error:
    if error.name != 'numpy':
        raise
    tr = None

COUNT_REGION = (16, 30, 700, 165)


@skipIf(tr is None, '需要 NumPy')
class _FakeGameCase(TestCase):
    """页面状态机：world/menu → todo → cards → detail → formation → battle；Esc 逐级回退。"""

    def setUp(self):
        self.task, _ = load_task()
        # 长按循环里的单调时钟；每轮前进50ms，用于验证 F 不依赖 OCR 的真实节拍。
        self.clock = [0.0]
        self.game = SimpleNamespace(state='world', title=wr.DUNGEONS[1], remaining=2, limit=3,
                                    stage='三阶',
                                    f2_works=True, mode='all',
                                    f_works=True, prompt=False, prompt_at=1.6, walked=0.0,
                                    energy=106, cap=240, cost=60, claim_closes=True, claim_clicks=0,
                                    result_visible=True, result_confirms=True, result_clicks=0,
                                    result_returns_detail=True, claim_return_esc_works=True,
                                    result_loads=0., loaded_at=0., lost_escapes=0, prompt_shown=False,
                                    exit_works=False, entry_notice=None,
                                    diag_text='', glow=(960, 300), roof=None, turn_reveals=False,
                                    look_reveals=False, raised_scan_reveals=False,
                                    walking=False, during_walk_f=0, f_exhausts=False)
        self.window = SimpleNamespace(hwnd=7, visible_monitors=[])
        self.native = SimpleNamespace(
            target=7, size=(1920, 1080), hwnd_window=self.window,
            check=Mock(), calls=[],
            send_key=self._send_key, click_client=self._click, send_reward_esc=self._escape,
            activity_keys=self._activity_keys, training_turn=self._training_turn,
            activity_tap_during_hold=self._activity_tap_during_hold,
            weekly_scan_turn=self._weekly_scan_turn,
            weekly_scan_for_glow=self._weekly_scan_for_glow,
            weekly_look_up=self._weekly_look_up)
        self.task.executor.interaction = SimpleNamespace(foreground_input=Mock(return_value=self.native))
        self.task.executor.method = SimpleNamespace(hwnd_window=self.window)
        self.task.executor.feature_set = SimpleNamespace(
            check_size=lambda frame: True, feature_exists=lambda key: not key.endswith('_prompt'))
        self.task.executor.next_frame = self._frame
        # main 的 BaseSPTask.next_frame 会先过「模式切换」弹窗识别（要可切片的真实画面）；
        # 本测试的假帧是 SimpleNamespace，直接从假执行器取帧，弹窗识别另有独立测试。
        self.task.next_frame = lambda: self.task.executor.next_frame()
        self.task.config['自动执行授权'] = True
        self.task.config['重案回顾（每周）'] = True
        self.task.config['重案回顾副本'] = self.game.title
        self.task._daily_simple_confirmed = True
        self.task.sleep = lambda seconds: self.clock.__setitem__(0, self.clock[0]+seconds)
        self.task.recover_daily = Mock(return_value='home')
        self.gateway = ActionGateway(self.task, NoPendingJournal())
        self.folder = TemporaryDirectory()
        self.addCleanup(self.folder.cleanup)
        self.ledger = wr.WeeklyLedger(f'{self.folder.name}/weekly-review.json')
        self.module = runner.WeeklyReviewModule(self.ledger)
        self.ocr = patch.object(runner, '_read', side_effect=self._read)
        self.ocr2 = patch.object(wr, '_read', side_effect=self._read)
        self.pc = patch.object(runner, 'read_pc', side_effect=self._read_pc)
        self.glow = patch.object(runner, '_glow_point', side_effect=lambda frame: self.game.glow)
        self.roof = patch.object(runner, '_roof_point', side_effect=lambda frame: self.game.roof)
        self.now = patch.object(runner, 'monotonic', side_effect=lambda: self.clock[0])
        self.load = patch.object(runner, 'loading_percent', side_effect=lambda frame, task: frame.percent)
        self.rate = patch.object(runner.turn_rate, 'ready', return_value=False)     # 默认量不出转角，按旧的鼠标单位转
        for item in (self.ocr, self.ocr2, self.pc, self.glow, self.roof, self.now, self.load, self.rate):
            item.start()
            self.addCleanup(item.stop)

    def _frame(self):
        """读盘时画面是一张插图，读完才是要去的那一页。"""
        loading = self.clock[0] < self.game.loaded_at
        state = 'loading' if loading else self.game.state
        return SimpleNamespace(shape=(1080, 1920, 3), state=state, percent='65%' if loading else None,
                               mean=lambda: 37.0 if state in ('panel', 'exhausted', 'claimed') else 100.0)

    # ---- 假输入 ----
    def _send_key(self, key, down_time=None):
        self.native.calls.append(('key', key))
        if key == 'f2' and self.game.state == 'world' and self.game.f2_works:
            self.game.state = 'todo'

    def _click(self, action, point, guard):
        guard()
        self.native.calls.append(('click', action, tuple(point)))
        state = self.game.state
        if action == 'weekly_category' and state == 'todo':
            self.game.state = 'cards'
        elif action == 'weekly_card' and state == 'cards':
            self.game.state = 'detail'
        elif action == 'weekly_stage' and state == 'detail':
            self.game.stage = next((name for name, point in runner.STAGE_POINTS.items()
                                    if tuple(point) == tuple(self.native.calls[-1][2])), None)
        elif action == 'weekly_enter' and state == 'detail':
            self.game.state = self.game.entry_notice or 'formation'
        elif action == 'weekly_entry_cancel' and state in ('poor', 'spent'):
            self.game.state = 'detail'
        elif action == 'weekly_start_battle' and state == 'formation':
            self.game.state = 'battle'
        elif action == 'weekly_claim_confirm' and state == 'panel':
            self.game.claim_clicks += 1
            if self.game.claim_closes:
                self.game.state = 'claimed'
                self.game.remaining -= 1
                if self.game.energy is not None:
                    self.game.energy -= self.game.cost
        elif action == 'weekly_leave_paused' and state == 'paused':
            self.game.state = 'leaving'
        elif (action, state) in (('weekly_leave_leaving', 'leaving'), ('weekly_leave_full', 'exhausted')):
            self.game.state, self.game.loaded_at = 'claim_return_detail', self.clock[0]+20
        elif action == 'weekly_claim_result_confirm' and state == 'claimed':
            self.game.result_clicks += 1
            if self.game.result_confirms:
                # 实机：结算页确认后先回周本难度选择界面，再由 runner 按 Esc 回世界。
                self.game.state = ('claim_return_detail'
                                   if self.game.result_returns_detail else 'world')
                self.game.loaded_at = self.clock[0]+self.game.result_loads

    def _activity_keys(self, keys, seconds, guard, release_when=None):
        guard()
        self.native.calls.append(('activity', tuple(keys), seconds))
        if tuple(keys) == ('f',):
            if self.game.walking:
                self.game.during_walk_f += 1
            if self.game.state == 'victory' and self.game.prompt and self.game.f_works:
                self.game.state = 'exhausted' if self.game.f_exhausts else 'panel'
                # 实机中弹窗一出现就全屏压暗，场景里的白光不再可见。
                self.game.glow = None
        elif tuple(keys) in (('w',), ('w', 'shift')):
            self.game.walking = True
            try:
                remaining = seconds
                with patch.object(runner, 'monotonic', side_effect=lambda: self.clock[0]):
                    while remaining > 0:
                        step = min(.05, remaining)
                        remaining -= step
                        self.clock[0] += step
                        self.game.walked += step
                        if self.game.state == 'victory' and self.game.walked >= self.game.prompt_at:
                            self.game.prompt = True
                        if release_when is not None and release_when():
                            break
            finally:
                self.game.walking = False

    def _activity_tap_during_hold(self, key, guard, *, down_time=.06):
        guard()
        self.native.calls.append(('activity', (key,), down_time))
        if key == 'f':
            if self.game.walking:
                self.game.during_walk_f += 1
            if self.game.state == 'victory' and self.game.prompt and self.game.f_works:
                self.game.state = 'exhausted' if self.game.f_exhausts else 'panel'
                self.game.glow = None

    def _escape(self, guard):
        guard()
        self.native.calls.append(('esc',))
        if self.clock[0] < self.game.loaded_at:
            return                      # 读盘时按键被游戏吞掉
        if self.game.lost_escapes:
            self.game.lost_escapes -= 1
            return
        if self.game.state == 'claim_return_detail':
            if self.game.claim_return_esc_works:
                self.game.state = 'world'
            return
        if self.game.state == 'victory' and self.game.exit_works:
            self.game.state = 'paused'
            return
        self.game.state = {'detail': 'cards', 'cards': 'todo', 'todo': 'world', 'menu': 'world',
                           'battle': 'battle', 'formation': 'detail'}.get(self.game.state, self.game.state)

    def _training_turn(self, direction, guard, *, divisor=1):
        guard()
        self.native.calls.append(('turn', direction, divisor))
        if self.game.turn_reveals:
            self.game.glow = (960, 300)
        return 'turned'

    def _weekly_scan_turn(self, guard, units=600):
        guard()
        self.native.calls.append(('smooth_turn', units))
        if self.game.turn_reveals:
            self.game.glow = (960, 300)
        return 'turned'

    def _weekly_scan_for_glow(self, guard, observe, *, max_units=18000, progress=None):
        guard()
        self.native.calls.append(('continuous_scan', max_units))
        if ('look_up',) in self.native.calls:
            if self.game.raised_scan_reveals == 'roof':
                self.game.roof = (960, 200)
            elif self.game.raised_scan_reveals == 'glow':
                self.game.glow = (960, 300)
            if self.game.glow is not None or self.game.roof is not None:
                return observe()
            return None
        if self.game.glow is not None:
            return observe()
        if self.game.turn_reveals:
            self.game.glow = (960, 300)
            return observe()
        return None

    def _weekly_look_up(self, guard):
        guard()
        self.native.calls.append(('look_up',))
        if self.game.look_reveals == 'roof':
            self.game.roof = (960, 200)
        elif self.game.look_reveals == 'glow':
            self.game.glow = (960, 300)

    # ---- 假 OCR / 页面读取 ----
    def _words(self, *texts):
        return [SimpleNamespace(text=text) for text in texts]

    def _read(self, task, frame, region):
        state = frame.state
        if state == 'claim_return_detail' and tuple(region) == runner.DETAIL_ENERGY_REGION:
            if self.game.energy is None:
                return []
            return [SimpleNamespace(text=f'{self.game.energy}/{self.game.cap}', x=.90, y=.055)]
        if state == 'todo' and tuple(region) == runner.CATEGORY_REGION:
            return self._words('重案回顾')
        if state == 'cards' and tuple(region) == runner.CARDS_REGION:
            return self._words(*wr.DUNGEONS)
        if state in ('detail', 'claim_return_detail'):
            if tuple(region) == COUNT_REGION:
                return self._words(self.game.title,
                                   f'本周可收取奖励次数：{self.game.remaining}/{self.game.limit}')
            if tuple(region) == runner.STAGE_TITLE_REGION:
                return self._words(f'{self.game.title}·{self.game.stage}')
            if tuple(region) == runner.DETAIL_ENTER:
                return self._words('进入历练')
        if state == 'formation':
            if tuple(region) == runner.FORMATION_HEAD:
                return self._words('搭档')
            if tuple(region) == runner.FORMATION_START:
                return self._words('开始战斗')
        if state == 'victory':
            if tuple(region) == runner.VICTORY_REGION:
                return self._words('历练完成')
            if tuple(region) == runner.PROMPT_REGION and self.game.prompt and self.game.prompt_shown:
                return self._words('领取奖励')
        if state == 'panel':
            if tuple(region) == runner.PANEL_TITLE_REGION:
                return self._words('领取奖励')
            if tuple(region) == runner.PANEL_DESC_REGION:
                return self._words('可消耗精力领取对应奖励，请确认是否领取')
            if tuple(region) == runner.PANEL_ROW_REGION:
                return self._words('x1', f'消耗 x{self.game.cost}获取奖励')
            if tuple(region) == runner.PANEL_BUTTONS_REGION:
                return self._words('放弃奖励', '领取奖励')
            if tuple(region) == runner.PANEL_ENERGY_REGION:
                if self.game.energy is None:
                    return []
                return [SimpleNamespace(text=f'{self.game.energy}/{self.game.cap}', x=.93, y=.055)]
        if state == 'claimed':
            if (tuple(region) == runner.CLAIM_RESULT_TITLE_REGION
                    and self.game.result_visible):
                return self._words('历练成功', '获得')
            if (tuple(region) == runner.CLAIM_RESULT_BUTTON_REGION
                    and self.game.result_visible):
                return self._words('确认')
            if tuple(region) == runner.DIAG_REGION and self.game.diag_text:
                return self._words(self.game.diag_text)
        if state == 'exhausted':
            return self._words(*{runner.DIAG_REGION: ('领取奖励', '可获取奖励次数已达上限，暂无法获取奖励', '退出历练', '再来一次'),
                                 runner.NOTICE_TEXT_REGION: ('可获取奖励次数已达上限，暂无法获取奖励',),
                                 runner.NOTICE_LEFT_REGION: ('退出历练',),
                                 runner.NOTICE_RIGHT_REGION: ('再来一次',)}.get(tuple(region), ()))
        if state in ('poor', 'spent'):
            return self._words(*{runner.NOTICE_TEXT_REGION: ('当前精力不足，结束后无法获得奖励，是否开启历练' if state == 'poor' else
                                                             '可获得奖励次数已满，通过无法获得奖励，是否确认进入？',),
                                 runner.NOTICE_LEFT_REGION: ('取消',), runner.NOTICE_RIGHT_REGION: ('确认',)}.get(tuple(region), ()))
        if state == 'paused':
            return self._words(*{runner.PAUSE_TITLE_REGION: ('暂停中',),
                                 runner.PAUSE_QUIT_REGION: ('退出战斗',)}.get(tuple(region), ()))
        if state == 'leaving':
            return self._words(*{runner.NOTICE_TEXT_REGION: ('将退出当前历练，是否确认？',),
                                 runner.NOTICE_LEFT_REGION: ('返回战斗',),
                                 runner.NOTICE_RIGHT_REGION: ('退出战斗',)}.get(tuple(region), ()))
        return []

    def _read_pc(self, frame, task, features, mode):
        page = {'world': HOME, 'menu': MENU, 'todo': TODO_TRAINING,
                'cards': TODO_TRAINING}.get(frame.state, 'unknown')
        return SimpleNamespace(page=page)


@skipIf(tr is None, '需要 NumPy')
class WeeklyBuildModulesTests(TestCase):
    def test_weekly_options_omit_unsupported_assembly(self):
        task, _ = load_task()
        self.assertNotIn(runner.ASSEMBLE_KEY, task.default_config)
        self.assertNotIn(runner.ASSEMBLE_KEY, task.config_description)

    def test_enabled_weekly_or_training_without_new_mode_is_explicitly_blocked(self):
        task, _ = load_task()
        task.executor.interaction = SimpleNamespace(foreground_input=Mock())
        self.assertNotIn('weekly_review', [m.module_id for m in task.build_modules()])
        for value in (False, 1, 'true', None):
            task.config['自动重案回顾'] = value
            self.assertNotIn('weekly_review', [m.module_id for m in task.build_modules()])
        task.config.pop('自动重案回顾')
        self.assertNotIn('weekly_review', [m.module_id for m in task.build_modules()])

        task.config['自动重案回顾'] = True
        modules = task.build_modules()
        ids = [m.module_id for m in modules]
        # v0.36 保留 gift.GiftModule（backup 668f5a2 的 build_modules 无条件包含它）。
        self.assertEqual(ids, ['estate', 'estate_assist', 'mail', 'reputation', 'achievement', 'gift', 'roam', 'detective'])
        weekly_skip = next(s for s in task._build_skips if s.module_id == 'weekly_review')
        self.assertIs(weekly_skip.status, ModuleStatus.NOT_AUTHORIZED)
        self.assertIn('未选择', weekly_skip.note)

        task.config.update({tr.training_options.AUTO: True, tr.TARGET: '日常筹备',
                            '日常筹备': tr.EXERCISE})
        modules = task.build_modules()
        ids = [m.module_id for m in modules]
        # v0.36 保留 gift.GiftModule（backup 668f5a2 的 build_modules 无条件包含它）。
        self.assertEqual(ids, ['estate', 'estate_assist', 'mail', 'reputation', 'achievement', 'gift', 'roam', 'detective'])
        training_skip = next(s for s in task._build_skips if s.module_id == 'training')
        self.assertIs(training_skip.status, ModuleStatus.NOT_AUTHORIZED)
        # PR1 沿用旧版历练目标回退（没有新消耗方式时提示选择分类/副本并授权）。
        self.assertIn('请选择分类和副本', training_skip.note)
        task.executor.interaction.foreground_input.assert_not_called()

    def test_weekly_target_entering_daily_training_is_rejected_without_input(self):
        from src.daily_flow.modules.daily_training import DailyTraining
        task, _ = load_task()
        task.config.update({tr.training_options.AUTO: True, tr.TARGET: '日常筹备',
                            '日常筹备': tr.EXERCISE})
        module = DailyTraining('永恒与瞬息')
        gateway = ActionGateway(task, NoPendingJournal())
        with acquire_window_lease() as lease:
            result = module.run(task, lease, gateway)
        # 重案回顾是独立周本任务，不进入日常历练；不匹配的目标在发任何输入前拒绝。
        self.assertIs(result.status, ModuleStatus.NOT_AUTHORIZED)
        self.assertIn('精力授权', result.note)

    def test_build_skips_keep_enum_and_report_is_serializable(self):
        """实机回归：未选周本时 _build_skips 的 evidence_level 曾传入字符串，保存报告时崩溃。"""
        task, _ = load_task()
        task.config['自动重案回顾'] = True
        task.build_modules()
        for skipped in task._build_skips:
            self.assertIsInstance(skipped.evidence_level, EvidenceLevel)
        report = DailyReport.create().finish('not_authorized')
        report.modules.extend(task._build_skips)
        with TemporaryDirectory() as folder:
            path = report.save(folder)
            saved = json.loads(Path(path).read_text(encoding='utf8'))
        self.assertEqual([item['evidence_level'] for item in saved['modules']],
                         [EvidenceLevel.PC_TEST.value])


@skipIf(tr is None, '需要 NumPy')
class WeeklyRunnerFlowTests(_FakeGameCase):
    def _run(self, **config):
        self.task.config.update(config)
        with acquire_window_lease() as lease:
            return self.module.run(self.task, lease, self.gateway)

    def _clicks(self):
        return [call[1] for call in self.native.calls
                if call[0] == 'click' and call[1] != 'weekly_training_tab']

    def test_unscoped_exhausted_ledger_cannot_skip_current_account(self):
        self.ledger.record_exhausted(self.game.title, '最高已解锁',
                                     wr.WeeklyView(self.game.title, 0, 3),
                                     now=datetime.now().astimezone())
        with patch.object(runner.combat, 'run_combat', autospec=True, return_value='战斗结束') as battle:
            result = self._run()
        self.assertIs(result.status, ModuleStatus.UNCONFIRMED)
        battle.assert_called_once()
        self.assertIn('weekly_enter', self._clicks())
        self.assertEqual(self.game.claim_clicks, 0)

    def test_ledger_problem_fails_closed_before_input(self):
        with open(self.ledger.path, 'w', encoding='utf-8') as handle:
            handle.write('{"exhausted": []}')
        result = self._run()
        self.assertIs(result.status, ModuleStatus.FAILED)
        self.assertIs(result.returned_home, True)
        self.assertIn('账本', result.note)
        self.task.executor.interaction.foreground_input.assert_not_called()
        self.assertEqual(self.native.calls, [])

    def test_unsupported_stage_and_assemble_stop_before_input(self):
        result = self._run(重案回顾阶段='七阶')
        self.assertIs(result.status, ModuleStatus.NOT_IMPLEMENTED)
        self.assertIs(result.returned_home, True)
        self.assertIn('最高已解锁', result.note)
        result = self._run(重案回顾阶段='最高已解锁', **{runner.ASSEMBLE_KEY: True})
        self.assertIs(result.status, ModuleStatus.NOT_IMPLEMENTED)
        self.assertIs(result.returned_home, True)
        self.assertIn('一键装配', result.note)
        self.task.executor.interaction.foreground_input.assert_not_called()
        self.assertEqual(self.native.calls, [])

    def test_stage_selection_clicks_row_then_rechecks_heading_before_enter(self):
        outcome = '战斗画面消失，已停止。共操作 3 次'
        with patch.object(runner.combat, 'run_combat', autospec=True, return_value=outcome):
            result = self._run(重案回顾副本=wr.DUNGEONS[1], 重案回顾阶段='一阶')
        self.assertEqual(self.game.stage, '一阶')
        self.assertIs(result.status, ModuleStatus.UNCONFIRMED)
        self.assertEqual(self._clicks(), ['weekly_category', 'weekly_card', 'weekly_stage',
                                          'weekly_enter', 'weekly_start_battle'])
        stage_call = next(call for call in self.native.calls
                          if call[0] == 'click' and call[1] == 'weekly_stage')
        self.assertEqual(stage_call[2], runner.STAGE_POINTS['一阶'])

    def test_invalid_dungeon_is_rejected_before_input(self):
        result = self._run(重案回顾副本='不存在的副本')
        self.assertIs(result.status, ModuleStatus.NOT_AUTHORIZED)
        self.assertIs(result.returned_home, True)
        self.assertEqual(self.native.calls, [])

    def test_old_picture_while_leaving_cards_restarts_confirmation(self):
        self.game.remaining = 0
        capture = self.task.executor.next_frame
        reads = []

        def next_frame(time_out=6):
            frame = capture()
            if self.game.state == 'cards' and ('esc',) in self.native.calls:
                reads.append(frame)
            if len(reads) != 2:
                self.task.executor._last_frame_time += 1
            return frame

        self.task.executor._last_frame_time = 0
        self.task.executor.next_frame = next_frame
        result = self._run(重案回顾阶段='最高已解锁')
        self.assertTrue(result.returned_home)
        self.assertEqual(len(reads), 5)     # 连着两张认出后，按下前还要再看一眼

    def test_zero_remaining_with_unknown_owner_rechecks_and_returns_world(self):
        self.game.remaining = 0
        result = self._run(重案回顾副本=wr.DUNGEONS[1], 重案回顾阶段='最高已解锁')
        self.assertIs(result.status, ModuleStatus.SKIPPED_COOLDOWN)
        self.assertIs(result.returned_home, True)
        self.assertEqual((result.actions, result.verified_actions), (0, 0))
        self.assertIn('0/3', result.note)
        self.assertEqual(self.game.state, 'world')
        self.assertEqual(self._clicks(), ['weekly_category', 'weekly_card'])
        self.assertEqual([c[0] for c in self.native.calls][-3:], ['esc', 'esc', 'esc'])
        self.assertFalse(self.ledger.path.exists())
        self.native.calls.clear()
        again = self._run()
        self.assertIs(again.status, ModuleStatus.SKIPPED_COOLDOWN)
        self.assertEqual(self._clicks(), ['weekly_category', 'weekly_card'])

    def test_positive_remaining_enters_formation_and_battle_then_unconfirmed(self):
        outcome = '战斗画面消失，已停止。共操作 3 次'
        combat = create_autospec(runner.combat.run_combat, return_value=outcome)
        with patch.object(runner.combat, 'run_combat', combat):
            result = self._run(重案回顾副本=wr.DUNGEONS[1], 重案回顾阶段='最高已解锁')
        self.assertIs(result.status, ModuleStatus.UNCONFIRMED)
        self.assertIs(result.returned_home, False)
        self.assertFalse(result.returned_menu)
        self.assertEqual((result.actions, result.verified_actions), (1, 0))
        self.assertIn(outcome, result.note)
        self.assertIn('未再发送输入', result.note)
        self.assertEqual(self.game.state, 'battle')
        self.assertEqual(self._clicks(), ['weekly_category', 'weekly_card', 'weekly_enter',
                                          'weekly_start_battle'])
        start = [c for c in self.native.calls if c[0] == 'click' and c[1] == 'weekly_start_battle']
        self.assertEqual(start[0][2], runner.START_POINT)
        self.assertEqual(self.native.calls[-1][1], 'weekly_start_battle')
        combat.assert_called_once()
        args, kwargs = combat.call_args
        self.assertIs(args[0], self.task)
        self.assertIs(args[1], self.native)
        self.assertIs(args[3], self.gateway.journal)
        self.assertIsInstance(kwargs['player'], runner.combat.Player)
        self.assertIs(kwargs['wait_reason'], tr.wait_for_clock)
        self.assertEqual(kwargs['resume_wait'], 12)
        self.assertFalse(self.ledger.exhausted(wr.DUNGEONS[1], '最高已解锁'))

    def test_unrewarded_fight_is_not_entered_and_the_daily_goes_on(self):
        """精力不够或次数已满时游戏会先问一句：点取消，退回大世界，后面的项目照常做。"""
        for notice, words in (('poor', '精力不够'), ('spent', '次数已满')):
            with self.subTest(notice=notice):
                self.setUp()
                self.game.entry_notice = notice
                follower = SimpleNamespace(
                    module_id='training', title='历练', order=35, supports_menu=True, evidence_level=EvidenceLevel.PC_TEST,
                    run=Mock(return_value=ModuleResult('training', ModuleStatus.COMPLETED, returned_home=True)))
                with patch.object(runner.combat, 'run_combat') as fight:
                    report = DailyOrchestrator(self.task, [self.module, follower], self.gateway).run()
                fight.assert_not_called()
                follower.run.assert_called_once()
                weekly = report.modules[0]
                self.assertIs(weekly.status, ModuleStatus.SKIPPED_NO_WORK)
                self.assertIn(words, weekly.note)
                self.assertEqual((weekly.actions, weekly.returned_home, self.game.state), (0, True, 'world'))
                self.assertEqual(self._clicks()[-2:], ['weekly_enter', 'weekly_entry_cancel'])

    def test_other_window_after_entering_is_not_cancelled(self):
        self.game.entry_notice = 'leaving'
        result = self._run()
        self.assertIs(result.status, ModuleStatus.FAILED)
        self.assertNotIn('weekly_entry_cancel', self._clicks())

    def test_combat_exception_after_start_is_uncertain_not_retried(self):
        combat = create_autospec(runner.combat.run_combat, side_effect=RuntimeError('模擬异常'))
        with patch.object(runner.combat, 'run_combat', combat):
            result = self._run()
        self.assertIs(result.status, ModuleStatus.UNCERTAIN)
        self.assertIs(result.returned_home, False)
        self.assertEqual(result.actions, 1)
        self.assertIn('模擬异常', result.note)
        self.assertEqual(self.game.state, 'battle')

    def _fight(self, sequence, *, lit_skill=True):
        """沿用周本导航，开战后给真实战斗循环送新帧，记录模拟设备的按下和松开。"""
        import cv2
        import numpy as np
        from tests.test_combat_entries import Sim, combat_clock

        combat = runner.combat
        sim = Sim()
        hold = combat.AttackHold(timer_factory=sim.timer)
        steps = iter(sequence)
        self.events = sim.events

        def capture():
            if self.game.state != 'battle':
                return self.task.executor.next_frame()
            moment, self.scene = next(steps)
            sim.advance(moment)
            if isinstance(self.scene, Exception):
                self.native.check.side_effect = self.scene
            frame = np.full((1080, 1920, 3), 220, np.uint8)
            if self.scene == '首领' and lit_skill:
                # any_skill 从图标的亮色笔画和暗色盘边判断能否出招。
                cv2.circle(frame, (1805, 882), 36, (40, 40, 40), -1)
                cv2.circle(frame, (1805, 882), 14, (240, 240, 240), -1)
            return frame

        def hit(frame, features, feature, threshold, *, scale=1.0):
            key = feature.name.removeprefix('sp_auto_combat_')
            if self.scene == '结算' and key == 'settlement':
                return 960, 360
            if self.scene in ('首领', '计时') and key == 'clock':
                return 930, 177
            if self.scene == '首领':
                return {'e_key': (1768, 897), 'shift': (1800, 634)}.get(key)

        def read(task, frame, region):
            if not isinstance(frame, np.ndarray):
                return self._read(task, frame, region)
            self.assertEqual(region, (45, 238, 390, 315))
            return self._words('击败“首领”')

        def controller(native, guard, on_attempt=None):
            if on_attempt:
                on_attempt()
            return lambda key: (sim, key)

        self.task.next_frame = capture
        with (combat_clock(lambda: sim.now, lambda s: sim.advance(sim.now+s)),
              patch.object(combat, 'AttackHold', new=lambda: hold),
              patch.object(combat, '_controller', new=controller),
              patch('src.daily_flow.template_match.unique_hit', new=hit),
              patch.object(runner, '_read', new=read),
              patch.object(self.module, '_claim', side_effect=lambda *a, **kw: kw['outcome'])):
            result = self._run()
        self.assertIsNone(next(steps, None), '战斗循环提前退出')
        self.assertFalse(sim.down)
        self.assertEqual(self._clicks().count('weekly_start_battle'), 1)
        return result

    def test_weekly_boss_text_unlocks_attack_until_settlement(self):
        self.assertNotIn(runner.combat.ATTACK, self.task.config)
        result = self._fight([(44, '未知'), (44.1, '首领'), (44.14, '首领'), (44.18, '结算')])
        self.assertIn('已识别结算', result)
        self.assertEqual(self.events, [(44.14, 'down', 'left'), (44.18, 'up', 'left')])
        self.assertNotIn(runner.combat.ATTACK, self.task.config)

    def test_unknown_before_battle_stops_after_45_seconds(self):
        result = self._fight([(44.9, '未知'), (45.1, '未知')])
        self.assertIn('未确认战斗', result)
        self.assertEqual(self.events, [])

    def test_weekly_respects_disabled_attack_and_enabled_skill(self):
        self.task.config.update({runner.combat.ATTACK: False, '技能 E': True})
        result = self._fight([(0, '首领'), (.04, '首领'), (.5, '首领'), (.55, '结算')])
        self.assertIn('已识别结算', result)
        self.assertEqual([event[1:] for event in self.events], [('down', 'e'), ('up', 'e')])

    def test_weekly_uniform_flash_does_not_trigger_enabled_skill(self):
        self.task.config.update({runner.combat.ATTACK: False, '技能 E': True})
        result = self._fight([(0, '首领'), (.04, '首领'), (.5, '首领'), (.55, '结算')], lit_skill=False)
        self.assertIn('已识别结算', result)
        self.assertEqual(self.events, [])

    def test_clock_keeps_waiting_without_input_then_waits_twelve_seconds(self):
        result = self._fight([(0, '首领'), (.04, '首领'), (.08, '计时'), (15, '计时'),
                              (26.9, '未知'), (27.1, '未知')])
        self.assertIn('战斗画面消失', result)
        self.assertEqual(self.events, [(.04, 'down', 'left'), (.08, 'up', 'left')])
        self.task.info_set.assert_any_call('战斗识别', '计时仍在，已松键等候战斗提示恢复')

    def _interrupted(self, error):
        result = self._fight([(0, '首领'), (.04, '首领'), (.08, error)])
        self.assertEqual(self.events, [(.04, 'down', 'left'), (.08, 'up', 'left')])
        self.assertIs(result.status, ModuleStatus.UNCERTAIN)
        self.assertEqual((result.actions, result.verified_actions), (1, 0))
        self.assertIn(str(error), result.note)
        return result

    def test_f10_releases_attack(self):
        from src.daily_flow.window_retry import hard_stop
        self.addCleanup(INTERRUPTIONS.clear)
        self._interrupted(hard_stop('按下 F10'))

    def test_focus_loss_releases_attack(self):
        from src.daily_flow.window_retry import blocked
        self.addCleanup(INTERRUPTIONS.clear)
        self._interrupted(blocked('窗口失焦'))

    def test_programming_error_keeps_traceback_and_releases_attack(self):
        error = TypeError('参数错误')
        with self.assertLogs(runner.__name__, level='ERROR') as logs:
            result = self._interrupted(error)
        self.assertIn('TypeError', result.note)
        self.assertIs(logs.records[0].exc_info[1], error)

    def test_framework_stop_reaches_orchestrator(self):
        class TaskDisabledException(Exception):
            pass

        with self.assertRaises(TaskDisabledException):
            self._fight([(0, '首领'), (.04, '首领'), (.08, TaskDisabledException())])
        self.assertEqual(self.events[-1], (.08, 'up', 'left'))
        self.assertIsNone(self.task._training_gateway)

    def test_missing_template_stops_before_start(self):
        self.task.executor.feature_set.feature_exists = lambda key: key != 'sp_auto_combat_clock'
        result = self._run()
        self.assertIs(result.status, ModuleStatus.FAILED)
        self.assertIn('缺少本地限时战斗模板', result.note)
        self.assertNotIn('weekly_start_battle', self._clicks())

    def test_missing_single_target_template_stops_before_start(self):
        missing = 'sp_auto_combat_' + runner.combat.SINGLE_MARKS[0]
        self.task.executor.feature_set.feature_exists = lambda key: key != missing
        result = self._run(**{runner.combat.SINGLE: True})
        self.assertIn('单目标战斗模板不完整', result.note)
        self.assertNotIn('weekly_start_battle', self._clicks())

    def test_wrong_detail_title_stops_before_enter(self):
        self.game.title = wr.DUNGEONS[0]
        result = self._run(重案回顾副本=wr.DUNGEONS[1])
        self.assertIs(result.status, ModuleStatus.FAILED)
        self.assertIn('不符', result.note)
        self.assertEqual(self._clicks(), ['weekly_category', 'weekly_card'])
        # 还没开战：退回大世界，只放弃周本，不停后面的项目。
        self.assertIs(result.returned_home, True)
        self.assertIs(self.module.halt_on_failure, False)
        self.assertEqual(self.game.state, 'world')

    def test_entry_that_stays_unreadable_gives_up_only_the_weekly(self):
        words = self._read
        with patch.object(runner, '_read', side_effect=lambda task, frame, region: (
                [] if tuple(region) == runner.DETAIL_ENTER else words(task, frame, region))):
            result = self._run()
        self.assertIs(result.status, ModuleStatus.FAILED)
        self.assertIn('进入历练前复核失败', result.note)
        self.assertEqual(self._clicks(), ['weekly_category', 'weekly_card'])
        self.assertIs(result.returned_home, True)
        self.assertIs(self.module.halt_on_failure, False)

    def test_one_frame_that_looks_like_the_world_is_not_home(self):
        self.game.title = wr.DUNGEONS[0]
        self.native.send_reward_esc = lambda guard: guard()     # 一直停在详情页
        original, seen = self.task.executor.next_frame, [0]

        def frame():
            current = original()
            if current.state == 'detail':
                seen[0] += 1
                if seen[0] % 7 == 0:
                    current.state = 'world'
            return current

        self.task.executor.next_frame = frame
        result = self._run(重案回顾副本=wr.DUNGEONS[1])
        self.assertIs(result.returned_home, False)

    def test_stage_changed_during_the_last_look_is_not_entered(self):
        words, enters = self._read, [0]

        def read(task, frame, region):
            if tuple(region) == runner.DETAIL_ENTER:
                enters[0] += 1
                if enters[0] == 1:
                    self.game.stage = '一阶'        # 玩家这时改选了别的阶段
                    return []
            return words(task, frame, region)

        with patch.object(runner, '_read', side_effect=read):
            result = self._run(重案回顾阶段='三阶')
        self.assertIs(result.status, ModuleStatus.FAILED)
        self.assertNotIn('weekly_enter', self._clicks())

    def test_last_look_that_takes_too_long_is_not_used(self):
        now, values = [0.], iter([False, True, True, True])
        task = SimpleNamespace(sleep=lambda seconds: now.__setitem__(0, now[0]+seconds))

        def sample(cost):
            now[0] += cost
            return next(values)

        with patch.object(runner, 'monotonic', lambda: now[0]):
            self.assertFalse(runner._still(task, lambda: sample(2.), True))
            values = iter([False, True, True])
            self.assertTrue(runner._still(task, lambda: sample(.1), True))
            values = iter([True]*9)
            self.assertFalse(runner._still(task, lambda: sample(4.), True))      # 第一眼就对上，但画面已经旧了

    def test_last_look_cannot_join_frames_across_recovery_between_reads(self):
        for fresh_match in (False, True):
            with self.subTest(fresh_match=fresh_match):
                now, epoch, sleeps = [0.], [0], [0]
                values = iter([False, True, True, fresh_match])
                samples = []

                def sleep(seconds):
                    now[0] += seconds
                    sleeps[0] += 1
                    if sleeps[0] == 2:
                        epoch[0] += 1

                def sample():
                    value = next(values, False)
                    samples.append((epoch[0], value))
                    return value

                with patch.object(runner, 'monotonic', lambda: now[0]), \
                        patch.object(runner, 'recoveries', lambda: epoch[0]):
                    self.assertIs(runner._still(SimpleNamespace(sleep=sleep), sample, True), fresh_match)
                if fresh_match:
                    self.assertEqual(samples, [(0, False), (0, True), (1, True), (1, True)])

    def _record_esc(self, lost):
        """Esc 按下的时刻和当时的页面；lost(第几次, 页面) 为真时这一下被游戏吞掉。"""
        escape, pressed = self.native.send_reward_esc, []

        def press(guard):
            pressed.append((self.clock[0], self.game.state))
            self.game.lost_escapes = int(bool(lost(len(pressed), self.game.state)))
            escape(guard)

        self.native.send_reward_esc = press
        return pressed

    def test_swallowed_esc_before_the_fight_is_pressed_again(self):
        """退回大世界时 Esc 被吞：过 2 秒多还连着停在原来那页才补按，退回去后只放弃周本。"""
        pages = ['detail', 'cards', 'todo']
        for name, title, lost, expected in (
                ('第一下没按上', 0, lambda n, page: n == 1, ['detail']+pages),
                ('同一页三下没按上', 0, lambda n, page: n <= 3, ['detail']*3+pages),
                ('每页第一下都没按上', 0, lambda n, page: n % 2, [page for page in pages for _ in range(2)]),
                ('次数为 0', 1, lambda n, page: n == 2, ['detail', 'cards', 'cards', 'todo'])):
            with self.subTest(name):
                self.setUp()
                self.game.title, self.game.remaining = wr.DUNGEONS[title], 0 if title else 2
                pressed = self._record_esc(lost)
                result = self._run(重案回顾副本=wr.DUNGEONS[1])
                self.assertIs(result.returned_home, True)
                self.assertIs(result.status, ModuleStatus.SKIPPED_COOLDOWN if title else ModuleStatus.FAILED)
                self.assertIs(self.module.halt_on_failure, bool(title))
                self.assertEqual((self.game.state, [page for _, page in pressed]), ('world', expected))
                self.assertTrue(all(after-before >= 2 for (before, page), (after, same) in zip(pressed, pressed[1:])
                                    if page == same))

    def test_esc_is_held_back_when_the_page_changes_just_before_the_press(self):
        """补按前一刻页面才切走或断过线：这一下不发，重新看清了再按。迟到的 Esc 不会多退一页，也不会在大世界打开菜单。"""
        def late(page):
            self.game.state = page

        for name, before, expected in (
                ('迟到的 Esc 刚退了一页', lambda: late('cards'), ['detail', 'cards', 'todo']),
                ('已经回到大世界', lambda: late('world'), ['detail']),
                ('取这一张时断过线', lambda: setattr(self, 'drop', True), ['detail', 'detail', 'cards', 'todo'])):
            with self.subTest(name):
                self.setUp()
                self.drop = False
                self.game.title, self.game.lost_escapes = wr.DUNGEONS[0], 1
                escape, original = self.native.send_reward_esc, self.task.executor.next_frame
                tries, sent = [], []

                def frame(original=original):
                    if self.drop:
                        self.drop = False
                        reconnect.recovered()
                    return original()

                def press(guard, escape=escape, before=before):
                    tries.append(1)
                    if len(tries) == 2:
                        before()
                    page = self.game.state
                    escape(guard)
                    sent.append(page)
                self.task.executor.next_frame, self.native.send_reward_esc = frame, press
                result = self._run(重案回顾副本=wr.DUNGEONS[1])
                self.assertEqual((sent, self.game.state), (expected, 'world'))
                self.assertIs(result.returned_home, True)

    def test_swallowed_esc_on_the_menu_is_pressed_again(self):
        """上一项刚退回主菜单就轮到周本，第一下 Esc 常常没按上。"""
        for simple in (True, False):
            with self.subTest(simple=simple):
                self.setUp()
                self.game.state, self.game.remaining = ('menu' if simple else 'world'), 0
                self.task._daily_simple_confirmed = simple

                def prepare(*_):
                    self.game.state, self.task._daily_simple_confirmed = 'menu', True
                self.task.prepare_daily = prepare
                pressed = self._record_esc(lambda n, page: n == 1)
                with patch.object(runner.battle_mode, 'available', return_value=True):
                    result = self._run()
                self.assertIs(result.status, ModuleStatus.SKIPPED_COOLDOWN)
                self.assertIs(result.returned_home, True)
                self.assertEqual([page for _, page in pressed], ['menu', 'menu', 'detail', 'cards', 'todo'])

    def test_esc_is_not_pressed_again_without_two_clear_looks_at_the_same_page(self):
        """认不出、换成别的窗口或刚断过线时只看不按；一直没反应最多补 3 次；按下 F10 立即停。"""
        original = self.task.executor.next_frame

        def unstable(frames):
            """Esc 以后，认得出的详情页从来没有连着两张。"""
            frames[0] += 1
            frame = original()
            if frames[0] % 2:
                frame.state = 'dark'
            return frame

        def offline(frames):
            reconnect.recovered()
            return original()

        def taken_over(frames):
            frames[0] += 1
            if frames[0] == 10:
                raise RuntimeError('手动接管：按下 F10')
            return original()

        def other(frames):
            self.game.state = 'leaving'
            return original()

        for name, look, presses in (('时认时不认', unstable, 1), ('每张之间都断过线', offline, 1),
                                    ('弹出退出确认', other, 1), ('按下 F10', taken_over, 1),
                                    ('一直没反应', lambda frames: original(), 4)):
            with self.subTest(name):
                self.setUp()
                original, frames = self.task.executor.next_frame, [0]
                self.game.title = wr.DUNGEONS[0]
                pressed = self._record_esc(lambda n, page: True)
                self.task.executor.next_frame = lambda: look(frames) if pressed else original()
                result = self._run(重案回顾副本=wr.DUNGEONS[1])
                self.assertEqual(len(pressed), presses)
                self.assertIs(result.returned_home, False)
                self.assertIs(self.module.halt_on_failure, look is taken_over)
                self.assertLess(self.clock[0], 40)

    def test_missing_todo_after_f2_times_out_without_further_input(self):
        self.game.f2_works = False
        result = self._run()
        self.assertIs(result.status, ModuleStatus.FAILED)
        self.assertIs(result.returned_home, True)       # 一直在大世界，不用按 Esc
        self.assertIs(self.module.halt_on_failure, False)
        self.assertIn('F2', result.note)
        self.assertEqual(self.native.calls, [('key', 'f2')])
        self.assertEqual(self.game.state, 'world')

    def test_f2_switches_from_roam_tab_only_after_confirming_unique_training_tab(self):
        """A2：F2 打开待办事项默认落在其他页签时，先确认待办页和唯一「历练」页签再点击切页。"""
        self.game.remaining = 0
        self.game.f2_works = False
        orig_send = self._send_key
        orig_click = self._click

        def send_to_roam(key, down_time=None):
            orig_send(key, down_time=down_time)
            if key == 'f2' and self.game.state == 'world':
                self.game.state = 'todo_roam'

        def click_with_tab(action, point, guard):
            orig_click(action, point, guard)
            if action == 'weekly_training_tab' and self.game.state == 'todo_roam':
                self.game.state = 'todo'

        self.native.send_key = send_to_roam
        self.native.click_client = click_with_tab
        with patch.object(runner, '_todo_training_tab',
                          side_effect=lambda _t, frame: (668, 236) if frame.state == 'todo_roam' else None):
            result = self._run()
        self.assertIs(result.status, ModuleStatus.SKIPPED_COOLDOWN)
        self.assertIn(('click', 'weekly_training_tab', (668, 236)), self.native.calls)

    def test_slow_f2_loading_waits_without_blind_click(self):
        """A2：F2 加载超过 0.45 秒时不盲点固定坐标，等页面就绪后正常进入。"""
        self.game.remaining = 0
        self.game.f2_works = False
        f2_at = [None]
        orig_send = self._send_key
        orig_frame = self._frame

        def delayed_send(key, down_time=None):
            orig_send(key, down_time=down_time)
            if key == 'f2':
                f2_at[0] = self.clock[0]

        def delayed_frame():
            if f2_at[0] is not None and self.game.state == 'world' and self.clock[0] - f2_at[0] >= 0.7:
                self.game.state = 'todo'
                f2_at[0] = None
            return orig_frame()

        self.native.send_key = delayed_send
        self.task.next_frame = delayed_frame
        result = self._run()
        self.assertIs(result.status, ModuleStatus.SKIPPED_COOLDOWN)
        self.assertNotIn('weekly_training_tab', [c[1] for c in self.native.calls if c[0] == 'click'])

    def test_menu_start_escapes_to_world_then_runs(self):
        self.game.state = 'menu'
        self.game.remaining = 0
        result = self._run()
        self.assertIs(result.status, ModuleStatus.SKIPPED_COOLDOWN)
        self.assertIs(result.returned_home, True)
        self.assertEqual(self.native.calls[0], ('esc',))
        self.assertEqual(self.native.calls[-3:], [('esc',), ('esc',), ('esc',)])
        self.assertEqual(self.game.state, 'world')

    def test_unconfirmed_simple_mode_skips_without_weekly_input(self):
        self.task._daily_simple_confirmed = False
        with patch.object(runner.battle_mode, 'available', return_value=False):
            result = self._run()
        self.assertIs(result.status, ModuleStatus.SKIPPED_NO_WORK)
        self.assertIs(result.returned_home, True)
        self.assertEqual(self.native.calls, [])
        self.assertEqual(self.game.state, 'world')

    def test_single_unlocked_card_enters_eternal_dungeon(self):
        """只解锁首张周本「永恒与瞬息」时（卡片区含前往/60 或左侧含重案回顾）可正常进入。"""
        cases = (
            ('card_cue_go', (wr.DUNGEONS[0], '前往'), ()),
            ('card_cue_cost', (wr.DUNGEONS[0], '消耗60'), ()),
            ('sidebar_only', (wr.DUNGEONS[0],), ('重案回顾',)),
        )
        base_read = self._read
        for label, card_words, category_words in cases:
            with self.subTest(case=label):
                self.game.state = 'world'
                self.game.title = wr.DUNGEONS[0]
                self.game.remaining = 0
                self.native.calls.clear()

                def custom_read(task, frame, region, cw=card_words, cat=category_words):
                    if frame.state == 'cards' and tuple(region) == runner.CARDS_REGION:
                        return self._words(*cw)
                    if frame.state == 'cards' and tuple(region) == runner.CATEGORY_REGION:
                        return self._words(*cat)
                    return base_read(task, frame, region)

                with patch.object(runner, '_read', side_effect=custom_read):
                    result = self._run(重案回顾副本=wr.DUNGEONS[0], 重案回顾阶段='最高已解锁')
                self.assertIs(result.status, ModuleStatus.SKIPPED_COOLDOWN)
                self.assertIs(result.returned_home, True)
                self.assertEqual(self._clicks(), ['weekly_category', 'weekly_card'])
                card_click = next(c for c in self.native.calls
                                  if c[0] == 'click' and c[1] == 'weekly_card')
                self.assertEqual(card_click[2], runner.CARD_POINTS[wr.DUNGEONS[0]])
                self.assertEqual(self.game.state, 'world')

    def test_single_unlocked_card_refuses_locked_second_dungeon_without_clicking_card(self):
        """只解锁「永恒与瞬息」但目标为「告别与焚毁」时，拒点卡片并退回大世界。"""
        base_read = self._read

        def custom_read(task, frame, region):
            if frame.state == 'cards' and tuple(region) == runner.CARDS_REGION:
                return self._words(wr.DUNGEONS[0], '前往', '60')
            if frame.state == 'cards' and tuple(region) == runner.CATEGORY_REGION:
                return self._words('重案回顾')
            return base_read(task, frame, region)

        with patch.object(runner, '_read', side_effect=custom_read):
            result = self._run(重案回顾副本=wr.DUNGEONS[1], 重案回顾阶段='最高已解锁')
        self.assertIs(result.status, ModuleStatus.FAILED)
        self.assertIs(result.returned_home, True)
        self.assertIs(self.module.halt_on_failure, False)
        self.assertNotIn('weekly_card', self._clicks())
        self.assertEqual(self._clicks(), ['weekly_category'])
        self.assertIn(wr.DUNGEONS[1], result.note)
        self.assertIn('尚未解锁', result.note)
        self.assertEqual(self.game.state, 'world')

    def test_other_training_pages_and_detail_or_stray_text_are_not_misclassified_as_cards(self):
        """培养目标/其他历练页、详情页漏读次数、或孤立文本都绝不误认成重案回顾 CARDS。"""
        frame = SimpleNamespace(shape=(1080, 1920, 3), state='custom', percent=None)
        cases = (
            # 培养目标页：即使列出「永恒与瞬息」+「前往」且左侧有「重案回顾」，也必须是 TODO 而非 CARDS
            ('target_page_with_eternal',
             {runner.CARDS_REGION: ('培养还需获取资源', wr.DUNGEONS[0], '前往', '60'),
              runner.CATEGORY_REGION: ('重案回顾',)},
             runner.TODO),
            # 日常筹备/潜质探索/行装整顿/手法积累等其他历练页
            ('daily_prep_page',
             {runner.CARDS_REGION: ('日常筹备', '实战锻炼', '前往', '30'),
              runner.CATEGORY_REGION: ('重案回顾',)},
             runner.TODO),
            ('potential_explore_page',
             {runner.CARDS_REGION: ('潜质探索', '前往', '40'),
              runner.CATEGORY_REGION: ('重案回顾',)},
             runner.TODO),
            # 详情页万一漏读次数，但右下有「进入历练」：绝不误认成 CARDS
            ('detail_without_count',
             {runner.CARDS_REGION: (wr.DUNGEONS[0], '60'),
              runner.DETAIL_ENTER: ('进入历练',)},
             runner.UNKNOWN),
            # 未知页出现孤立的「永恒与瞬息」（无前往/60、无左侧重案回顾）
            ('stray_eternal_text',
             {runner.CARDS_REGION: (wr.DUNGEONS[0],)},
             runner.UNKNOWN),
        )
        for label, regions, expected_state in cases:
            with self.subTest(case=label):
                def custom_read(task, f, region, mapping=regions):
                    return self._words(*mapping.get(tuple(region), ()))

                with patch.object(runner, '_read', side_effect=custom_read), \
                        patch.object(wr, '_read', side_effect=custom_read):
                    state, view = runner._classify(self.task, frame)
                self.assertEqual(state, expected_state)
                self.assertIsNone(view)

    def test_normal_entry_card_guard_rechecks_target_after_reconnect(self):
        """正常入口双帧确认目标卡后，若点前发生重连且目标卡消失，绝不跨重连用旧证据盲点。"""
        base_read = self._read
        base_click = self._click
        epoch = [0]
        lost_second = [False]

        def custom_read(task, frame, region):
            if frame.state == 'cards' and lost_second[0]:
                if tuple(region) == runner.CARDS_REGION:
                    return self._words(wr.DUNGEONS[0], '前往', '60')
                if tuple(region) == runner.CATEGORY_REGION:
                    return self._words('重案回顾')
            return base_read(task, frame, region)

        def click_with_reconnect(action, point, guard):
            if action == 'weekly_card':
                epoch[0] += 1
                lost_second[0] = True
            return base_click(action, point, guard)

        self.native.click_client = click_with_reconnect
        with patch.object(runner, '_read', side_effect=custom_read), \
                patch.object(runner, 'recoveries', side_effect=lambda: epoch[0]):
            result = self._run(重案回顾副本=wr.DUNGEONS[1], 重案回顾阶段='最高已解锁')
        self.assertIs(result.status, ModuleStatus.FAILED)
        self.assertNotIn('weekly_card', self._clicks())
        self.assertIn('未重新确认目标副本卡片', result.note)


@skipIf(tr is None, '需要 NumPy')
class WeeklyOrchestratorTests(_FakeGameCase):
    def _follower(self):
        return SimpleNamespace(module_id='training', title='历练', order=35, supports_menu=True,
                               evidence_level=EvidenceLevel.PC_TEST,
                               run=Mock(return_value=ModuleResult('training', ModuleStatus.COMPLETED,
                                                                  returned_home=True)))

    def test_unconfirmed_battle_hard_stops_followers_and_skips_recovery(self):
        follower = self._follower()
        combat = create_autospec(runner.combat.run_combat, return_value='战斗画面消失，已停止。共操作 2 次')
        with patch.object(runner.combat, 'run_combat', combat):
            report = DailyOrchestrator(self.task, [self.module, follower], self.gateway).run()
        follower.run.assert_not_called()
        self.task.recover_daily.assert_not_called()
        self.assertEqual([m.module_id for m in report.modules], ['weekly_review', 'training'])
        self.assertIs(report.modules[0].status, ModuleStatus.UNCONFIRMED)
        self.assertIs(report.modules[1].status, ModuleStatus.PENDING)
        self.assertNotEqual(report.overall_status, 'completed')
        self.assertTrue(any('停止后续' in note for note in report.notes))

    def _daily(self, **fields):
        follower = self._follower()
        vars(self.game).update(fields)
        report = DailyOrchestrator(self.task, [self.module, follower], self.gateway).run()
        return report, follower

    def test_swallowed_first_esc_does_not_stop_the_daily(self):
        """第一下 Esc 被吞：周本照样收尾回到大世界，后面的任务接着跑，不用另外恢复。"""
        for name, fields, status in (('次数为 0', dict(remaining=0), ModuleStatus.SKIPPED_COOLDOWN),
                                     ('从主菜单开始', dict(remaining=0, state='menu'), ModuleStatus.SKIPPED_COOLDOWN),
                                     ('精力不够', dict(entry_notice='poor'), ModuleStatus.SKIPPED_NO_WORK),
                                     ('副本不符', dict(title=wr.DUNGEONS[0]), ModuleStatus.FAILED)):
            with self.subTest(name):
                self.setUp()
                self.task.config['重案回顾副本'] = wr.DUNGEONS[1]
                report, follower = self._daily(lost_escapes=1, **fields)
                self.assertIs(report.modules[0].status, status)
                self.assertIs(report.modules[0].returned_home, True)
                self.assertEqual(self.game.state, 'world')
                follower.run.assert_called_once()
                self.assertFalse(report.round_stopped)
                self.task.recover_daily.assert_not_called()

    def _lose_focus_at(self, page, times=1):
        """走到 page 后切走窗口，等恢复时切回。返回每次切走前已经发出的操作数。"""
        from src.daily_flow.window_retry import blocked
        self.addCleanup(INTERRUPTIONS.clear)
        lost, away = [], [False]

        def check():
            if away[0] or (self.game.state == page and len(lost) < times):
                if not away[0]:
                    away[0] = True
                    lost.append(len(self.native.calls))
                raise blocked('所选窗口不在前台，已停止输入。')

        def back(*_args, **_kwargs):
            self.assertTrue(away[0])
            away[0] = False
            return True
        self.native.check = check
        self.task.wait_window_ready = Mock(side_effect=back)
        return lost

    def test_focus_loss_before_the_fight_walks_there_again(self):
        """去开战的路上切走窗口：切回来后从停着的那页退回大世界，再走一遍，只开打一次。"""
        for page, escapes in (('todo', 1), ('cards', 2), ('detail', 3), ('formation', 4)):
            with self.subTest(page):
                self.setUp()
                lost = self._lose_focus_at(page)
                with patch.object(runner.combat, 'run_combat', return_value='战斗画面消失') as fight:
                    report, _follower = self._daily()
                self.task.wait_window_ready.assert_called_once()
                fight.assert_called_once()
                resumed = self.native.calls[lost[0]:]
                self.assertEqual(resumed[:escapes+1], [('esc',)]*escapes + [('key', 'f2')])
                self.assertEqual([call[1] for call in self.native.calls if call[0] == 'click'].count('weekly_start_battle'), 1)
                self.assertEqual(report.modules[0].actions, 1)

    def test_focus_loss_while_checking_simple_mode_goes_on_from_the_settings_page(self):
        """检查简化模式时切走，会停在周本认不出的设置页：切回来后接着检查，再去周本。"""
        from src.daily_flow.window_retry import blocked
        self.addCleanup(INTERRUPTIONS.clear)
        self.task._daily_simple_confirmed = False
        self.task.wait_window_ready = Mock(return_value=True)
        pages, asked = [], []

        def prepare(*_):
            pages.append(self.game.state)
            asked.append(self.clock[0])
            if len(pages) == 1:
                self.game.state = 'settings'
                raise blocked('所选窗口不在前台，已停止输入。')
            self.game.state, self.task._daily_simple_confirmed = 'menu', True
        self.task.prepare_daily = prepare
        with patch.object(runner.battle_mode, 'available', return_value=True), \
                patch.object(runner.combat, 'run_combat', return_value='战斗画面消失') as fight:
            self._daily()
        self.assertEqual(pages, ['world', 'settings'])
        self.assertEqual(asked[0], asked[1])    # 切回来就接着检查，不先等着认大世界
        fight.assert_called_once()

    def test_pages_the_player_opened_are_left_alone(self):
        """首次启动，或恢复后停在本轮没打开过的页面（可能是玩家打开的其他玩法编队页）：什么也不按。"""
        for page in ('todo', 'cards', 'detail', 'formation', 'settings'):
            for simple in (True, False):
                with self.subTest(page=page, simple=simple):
                    self.setUp()
                    self.task._daily_simple_confirmed = simple
                    self.task.prepare_daily = Mock()
                    with patch.object(runner.battle_mode, 'available', return_value=True):
                        report, _follower = self._daily(state=page)
                    self.assertIn('未确认起点', report.modules[0].note)
                    self.assertEqual((self.native.calls, self.game.state), ([], page))
                    self.task.prepare_daily.assert_not_called()
        self.setUp()
        lost = self._lose_focus_at('cards')
        back = self.task.wait_window_ready.side_effect

        def back_elsewhere(*args):
            self.game.state = 'formation'
            return back(*args)
        self.task.wait_window_ready.side_effect = back_elsewhere
        report, _follower = self._daily()
        self.assertIn('未确认起点', report.modules[0].note)
        self.assertEqual((len(self.native.calls), self.game.state), (lost[0], 'formation'))

    def test_focus_loss_before_the_fight_never_says_it_may_have_paid(self):
        """一直没切回来，或反复切走：停下整轮，写明没开打，不说可能已经扣了。"""
        for name, times, back in (('没切回来', 1, False), ('反复切走', 9, True)):
            with self.subTest(name):
                self.setUp()
                self._lose_focus_at('detail', times)
                if not back:
                    self.task.wait_window_ready = Mock(return_value=False)
                with patch.object(runner.combat, 'run_combat') as fight:
                    report, follower = self._daily()
                fight.assert_not_called()
                follower.run.assert_not_called()
                self.task.recover_daily.assert_not_called()
                weekly = report.modules[0]
                self.assertIs(weekly.status, ModuleStatus.FAILED)
                self.assertIn('没有消耗精力和次数', weekly.note)
                self.assertFalse(report.pending)

    def test_focus_loss_around_the_start_click(self):
        """按下「开始战斗」之前切走照样重走一遍；可能已经按下就停，不重进。"""
        from src.daily_flow.window_retry import blocked
        self.addCleanup(INTERRUPTIONS.clear)
        for pressed in (False, True):
            with self.subTest(pressed=pressed):
                self.setUp()
                self.task.wait_window_ready = Mock(return_value=True)
                click, starts = self.native.click_client, []

                def start(action, point, guard, click=click, starts=starts, pressed=pressed):
                    if action != 'weekly_start_battle' or starts:
                        return click(action, point, guard)
                    starts.append(action)
                    if pressed:
                        guard()
                        raise blocked('目标被遮挡，停止点击。')
                    with patch.object(self.native, 'check', side_effect=blocked('窗口失焦')):
                        guard()
                self.native.click_client = start
                with patch.object(runner.combat, 'run_combat', return_value='战斗画面消失') as fight:
                    report, _follower = self._daily()
                self.assertEqual((fight.call_count, self.task.wait_window_ready.call_count),
                                 (0, 0) if pressed else (1, 1))
                self.assertEqual(report.pending, pressed)

    def test_any_interruption_after_pressing_start_is_unclear(self):
        """「开始战斗」可能已经按下，被 F10 或驱动报错打断：写没看清结果，不说没打完可以再跑；没按下的照旧。"""
        from src.daily_flow.window_retry import hard_stop
        self.addCleanup(INTERRUPTIONS.clear)
        for error in (lambda: hard_stop('手动接管：按下 F10'), lambda: RuntimeError('鼠标按下未确认'),
                      lambda: OSError('发送输入失败')):
            for pressed in (True, False):
                with (self.subTest(error(), pressed=pressed),
                      patch.object(runner.logging.getLogger(runner.__name__), 'exception')):
                    INTERRUPTIONS.clear()
                    self.setUp()
                    click = self.native.click_client

                    def start(action, point, guard, click=click, error=error, pressed=pressed):
                        if action != 'weekly_start_battle':
                            return click(action, point, guard)
                        if pressed:
                            guard()
                            raise error()
                        with patch.object(self.native, 'check', side_effect=error()):
                            guard()
                    self.native.click_client = start
                    with patch.object(runner.combat, 'run_combat') as fight:
                        report, follower = self._daily()
                    fight.assert_not_called()
                    follower.run.assert_not_called()
                    weekly = report.modules[0]
                    self.assertIs(weekly.status, ModuleStatus.UNCERTAIN if pressed else ModuleStatus.FAILED)
                    self.assertEqual(report.pending, pressed)
                    self.assertIn(str(error()), weekly.note)
                    self.assertEqual('未确认有没有开打' in weekly.note, pressed)

    def test_swallowed_cancel_is_clicked_again_only_on_the_same_notice(self):
        """「精力不足」上的「取消」没点上：提示还在才再点，最多补 3 次；换成别的窗口就不点。"""
        for lost, clicks, home in ((1, 2, True), (3, 4, True), (99, 4, False), ('leaving', 1, False)):
            with self.subTest(lost=lost):
                self.setUp()
                click, sent = self.native.click_client, []

                def press(action, point, guard, lost=lost):
                    if action != 'weekly_entry_cancel':
                        return click(action, point, guard)
                    guard()
                    sent.append(self.clock[0])
                    if lost == 'leaving':
                        self.game.state = lost
                    elif len(sent) > lost:
                        click(action, point, guard)

                self.native.click_client = press
                report, follower = self._daily(entry_notice='poor')
                self.assertEqual(len(sent), clicks)
                self.assertTrue(all(after-before >= 2 for before, after in zip(sent, sent[1:])))
                self.assertIs(self.task.recover_daily.called, not home)
                follower.run.assert_called_once()

    def test_cancel_is_held_back_when_the_notice_changes_just_before_the_click(self):
        """第一下「取消」没点上，补点前一刻提示才关掉或换成别的窗口：这一下不点。"""
        for page, home in (('detail', True), ('leaving', False)):
            with self.subTest(page=page):
                self.setUp()
                click, tries, sent = self.native.click_client, [], []

                def press(action, point, guard, click=click, page=page):
                    if action != 'weekly_entry_cancel':
                        return click(action, point, guard)
                    tries.append(1)
                    if len(tries) == 2:
                        self.game.state = page
                    guard()
                    sent.append(self.game.state)
                self.native.click_client = press
                report, follower = self._daily(entry_notice='poor')
                self.assertEqual((len(tries), sent), (2, ['poor']))
                self.assertIs(self.task.recover_daily.called, not home)
                follower.run.assert_called_once()

    def test_stuck_weekly_hands_over_to_the_return_flow(self):
        """补按几次还是退不出来：只放弃周本，交给现有的退回大世界流程；它也回不去才停。"""
        for name, fields in (('次数为 0', dict(remaining=0)), ('主菜单', dict(state='menu')),
                             ('精力不够', dict(entry_notice='poor')), ('副本不符', dict(title=wr.DUNGEONS[0]))):
            for home in ('home', None):
                with self.subTest(name, home=home):
                    self.setUp()
                    self.task.config['重案回顾副本'] = wr.DUNGEONS[1]
                    self.task.recover_daily.return_value = home
                    report, follower = self._daily(lost_escapes=99, **fields)
                    self.task.recover_daily.assert_called_once()
                    self.assertTrue(callable(self.task.recover_daily.call_args.kwargs.get('can_return')))
                    self.assertEqual(follower.run.call_count, int(home == 'home'))

    def test_takeover_or_focus_loss_while_leaving_still_stops_the_daily(self):
        from src.daily_flow.window_retry import blocked, hard_stop
        self.addCleanup(INTERRUPTIONS.clear)
        for stop in (hard_stop, blocked):
            with self.subTest(stop=stop.__name__):
                self.setUp()
                self.task.wait_window_ready = Mock(return_value=False)

                def lost(guard):
                    raise stop('窗口失焦' if stop is blocked else '手动接管：按下 F10')
                self.native.send_reward_esc = lost
                report, follower = self._daily(remaining=0)
                follower.run.assert_not_called()
                self.task.recover_daily.assert_not_called()

    def test_halt_module_failed_with_home_still_stops_followers(self):
        def make(halt):
            failed = ModuleResult('weekly_review', ModuleStatus.FAILED, '重案回顾',
                                  EvidenceLevel.PC_TEST, returned_home=True)
            module = SimpleNamespace(module_id='weekly_review', title='重案回顾', order=34,
                                     config_key='重案回顾（每周）', supports_menu=True,
                                     evidence_level=EvidenceLevel.PC_TEST,
                                     run=Mock(return_value=failed))
            if halt:
                module.halt_on_failure = True
            return module

        for halt, expected_calls in ((True, 0), (False, 1)):
            follower = self._follower()
            self.task.recover_daily.reset_mock()
            report = DailyOrchestrator(self.task, [make(halt), follower], self.gateway).run()
            self.assertEqual(follower.run.call_count, expected_calls, halt)
            self.task.recover_daily.assert_not_called()
            self.assertIs(report.modules[1].status,
                          ModuleStatus.PENDING if halt else ModuleStatus.COMPLETED)

    def test_halt_module_unimplemented_precondition_stops_followers(self):
        blocked = ModuleResult('weekly_review', ModuleStatus.NOT_IMPLEMENTED, '重案回顾',
                               EvidenceLevel.PC_TEST, returned_home=True)
        module = SimpleNamespace(module_id='weekly_review', title='重案回顾', order=34,
                                 config_key='重案回顾（每周）', supports_menu=True,
                                 evidence_level=EvidenceLevel.PC_TEST,
                                 halt_on_failure=True, run=Mock(return_value=blocked))
        follower = self._follower()
        report = DailyOrchestrator(self.task, [module, follower], self.gateway).run()
        follower.run.assert_not_called()
        self.task.recover_daily.assert_not_called()
        self.assertIs(report.modules[1].status, ModuleStatus.PENDING)


@skipIf(tr is None, '需要 NumPy')
class WeeklyClaimTests(_FakeGameCase):
    """战后领奖状态机：历练完成 → W 靠近 → F → 面板核对 → 确认 → 只观察面板消失。"""

    def setUp(self):
        super().setUp()
        self.gateway = ActionGateway(self.task, ActionJournal(f'{self.folder.name}/pending.json'))
        self.task.config['允许消耗精力领奖'] = True

    def _battle(self, victory=True, outcome='战斗画面消失，已停止。共操作 3 次'):
        def run_battle(*args, **kwargs):
            self.game.state = 'victory' if victory else 'battle'
            return outcome
        return create_autospec(runner.combat.run_combat, side_effect=run_battle)

    def _run_claim(self, **fields):
        win = fields.pop('victory', True)
        outcome = fields.pop('outcome', '战斗画面消失，已停止。共操作 3 次')
        for name, value in fields.items():
            setattr(self.game, name, value)
        with patch.object(runner.combat, 'run_combat', self._battle(win, outcome)):
            with acquire_window_lease() as lease:
                return self.module.run(self.task, lease, self.gateway)

    def _activities(self, key):
        walk_keys = (('w',), ('w', 'shift')) if key == 'w' else ((key,),)
        return [c for c in self.native.calls if c[0] == 'activity' and c[1] in walk_keys]

    def _confirm_clicks(self):
        return [c for c in self.native.calls if c[0] == 'click' and c[1] == 'weekly_claim_confirm']

    def _clicks(self):
        return [c[1] for c in self.native.calls if c[0] == 'click']

    def test_victory_walk_f_confirm_settles_success_and_returns_world(self):
        result = self._run_claim()
        self.assertIs(result.status, ModuleStatus.COMPLETED)
        self.assertIs(result.returned_home, True)
        self.assertFalse(result.returned_menu)
        self.assertEqual((result.actions, result.verified_actions), (1, 1))
        self.assertIn('已领取周本奖励并确认返回大世界', result.note)
        self.assertIn('历练成功', result.note)
        self.assertEqual(self.game.state, 'world')
        self.assertEqual(self.game.claim_clicks, 1)
        self.assertEqual(self.game.result_clicks, 1)
        self.assertEqual(self._confirm_clicks(),
                         [('click', 'weekly_claim_confirm', runner.CLAIM_POINT)])
        # 只按一次冲刺长键（W+Shift）；F 在 W+Shift 仍按住时全程连点。
        # 弹窗压暗后不是 OCR 通知停手：连续8拍纯轮廓见不到光才停，给足 F 次数。
        walks = self._activities('w')
        self.assertEqual(len(walks), 1)
        self.assertEqual(walks[0][2], runner.CLAIM_WALK_SECONDS)
        self.assertGreaterEqual(self.game.walked, self.game.prompt_at)
        self.assertLess(self.game.walked, self.game.prompt_at + 1.1)
        presses = self._activities('f')
        self.assertGreater(len(presses), 1)
        self.assertEqual(self.game.during_walk_f, len(presses))
        self.assertTrue(all(call[2] == .06 for call in presses))
        # 先点「领取奖励」→结算页「确认」→回到周本难度选择界面按一次 Esc。
        inputs = [c for c in self.native.calls if c[0] in ('click', 'key', 'esc', 'activity')]
        self.assertEqual(inputs[-3], ('click', 'weekly_claim_confirm', runner.CLAIM_POINT))
        self.assertEqual(inputs[-2], ('click', 'weekly_claim_result_confirm',
                                     runner.CLAIM_RESULT_CONFIRM_POINT))
        self.assertEqual(inputs[-1], ('esc',))
        self.assertEqual(self.game.state, 'world')
        # 只有成功页 + 回到大世界都有证据后才清 pending；未读到次数 0，因此不写周本账本。
        self.assertFalse(self.gateway.journal.has_pending())
        self.assertFalse(self.ledger.exhausted(wr.DUNGEONS[1], '最高已解锁'))

    def test_result_confirm_return_to_weekly_detail_requires_esc_to_settle(self):
        # 该用例的假页面专门模拟实机：确认结算页先回周本难度页，不是直接 world。
        result = self._run_claim()
        self.assertIs(result.status, ModuleStatus.COMPLETED)
        self.assertTrue(result.returned_home)
        self.assertEqual([c for c in self.native.calls if c == ('esc',)], [('esc',)])
        self.assertFalse(self.gateway.journal.has_pending())

    def test_esc_failure_after_two_balance_readings_preserves_verified_reward(self):
        result = self._run_claim(claim_return_esc_works=False)
        self.assertIs(result.status, ModuleStatus.NOT_RETURNED)
        self.assertFalse(result.returned_home)
        self.assertEqual((self.game.result_clicks, self.game.claim_clicks, result.verified_actions), (1, 1, 1))
        self.assertEqual([c for c in self.native.calls if c == ('esc',)], [('esc',)]*runner.CLAIM_ESC_TRIES)
        self.assertFalse(self.gateway.journal.has_pending())
        self.assertIn('没能退回大世界', result.note)

    def test_loading_after_the_claim_is_waited_out_before_esc(self):
        """领完要先读盘才到选难度的页面。读多久都等，读完再按一次 Esc，核对精力，这一笔算领到。"""
        for seconds in (3, 18.5, 60, 110):
            with self.subTest(seconds=seconds):
                self.setUp()
                pressed = []
                escape = self.native.send_reward_esc
                self.native.send_reward_esc = lambda guard: (pressed.append(self._frame().state), escape(guard))
                result = self._run_claim(result_loads=seconds)
                self.assertIs(result.status, ModuleStatus.COMPLETED)
                self.assertEqual(pressed, ['claim_return_detail'])
                self.assertFalse(self.gateway.journal.has_pending())

    def test_endless_loading_after_the_claim_keeps_the_record(self):
        result = self._run_claim(result_loads=1000)
        self.assertIs(result.status, ModuleStatus.UNCERTAIN)
        self.assertIn('游戏加载超过', result.note)
        self.assertNotIn(('esc',), self.native.calls)
        self.assertTrue(self.gateway.journal.has_pending())

    def test_swallowed_esc_is_pressed_again_only_while_the_page_stays(self):
        for lost in (1, 2):
            with self.subTest(lost=lost):
                self.setUp()
                result = self._run_claim(result_loads=18, lost_escapes=lost)
                self.assertIs(result.status, ModuleStatus.COMPLETED)
                self.assertEqual(self.native.calls.count(('esc',)), lost+1)
                self.assertEqual(self.game.state, 'world')

    def test_unknown_dark_page_after_the_claim_gets_no_esc(self):
        """只是画面暗，读不到页面上的字，就不当成选难度的页面。"""
        click = self.native.click_client

        def confirm(action, point, guard):
            click(action, point, guard)
            if action == 'weekly_claim_result_confirm':
                self.game.state = 'dark'
        self.native.click_client = confirm
        result = self._run_claim()
        self.assertIs(result.status, ModuleStatus.UNCERTAIN)
        self.assertNotIn(('esc',), self.native.calls)
        self.assertTrue(self.gateway.journal.has_pending())

    def test_claim_allow_off_stops_after_victory_without_walk_or_f(self):
        self.task.config['允许消耗精力领奖'] = False
        result = self._run_claim()
        self.assertIs(result.status, ModuleStatus.UNCONFIRMED)
        self.assertIs(result.returned_home, False)
        self.assertIn('允许消耗精力领奖', result.note)
        self.assertEqual(self.game.state, 'victory')
        self.assertEqual(self.game.walked, 0.0)
        self.assertFalse([c for c in self.native.calls if c[0] == 'activity'])
        self.assertEqual(self._confirm_clicks(), [])
        self.assertFalse(self.gateway.journal.has_pending())

    def test_claim_allow_missing_is_not_treated_as_allowed(self):
        self.task.config.pop('允许消耗精力领奖', None)
        result = self._run_claim()
        self.assertIs(result.status, ModuleStatus.UNCONFIRMED)
        self.assertIn('未开启', result.note)
        self.assertEqual(self.game.state, 'victory')
        self.assertFalse([c for c in self.native.calls if c[0] == 'activity'])
        self.assertEqual(self._confirm_clicks(), [])

    def test_unexpected_cost_stops_at_panel_without_confirm(self):
        result = self._run_claim(cost=30)
        self.assertIs(result.status, ModuleStatus.UNCONFIRMED)
        self.assertIs(result.returned_home, False)
        self.assertIn('30', result.note)
        self.assertIn('60', result.note)
        self.assertEqual(self.game.state, 'panel')
        self.assertEqual(self.game.claim_clicks, 0)
        self.assertEqual(self._confirm_clicks(), [])
        self.assertFalse(self.gateway.journal.has_pending())
        self.assertGreater(len(self._activities('f')), 1)
        self.assertEqual(self.native.calls[-1][:2], ('activity', ('f',)))

    def test_refill_before_weekly_entry(self):
        def refill(*args, **kwargs):
            self.assertEqual(self.game.state, 'detail')
            self.game.energy += 60
            return self.game.energy

        with (patch.object(runner.energy_refill, 'remaining', return_value=1),
              patch.object(runner, '_claim_detail_energy', side_effect=lambda *_: runner.energy_refill.Balance(self.game.energy, self.game.cap)),
              patch.object(runner.energy_refill, 'replenish', side_effect=refill) as use):
            result = self._run_claim(energy=1)
        use.assert_called_once()
        self.assertIs(result.status, ModuleStatus.COMPLETED, result.note)
        self.assertEqual(self.game.claim_clicks, 1)

    def test_refill_then_verify_weekly_reward(self):
        def refill(*args, **kwargs):
            self.game.energy += 60
            return self.game.energy

        with (patch.object(runner.energy_refill, 'remaining', return_value=1),
              patch.object(runner.energy_refill, 'replenish', side_effect=refill) as use):
            result = self._run_claim(energy=1)
        use.assert_called_once()
        self.assertIs(result.status, ModuleStatus.COMPLETED, result.note)
        self.assertEqual(self.game.energy, 1)
        self.assertEqual(self.game.claim_clicks, 1)

    def test_refill_allows_only_one_recovered_point(self):
        for place in ('detail', 'panel'):
            for gain, done in ((1, True), (2, False)):
                with self.subTest(place=place, gain=gain):
                    self.setUp()

                    def refill(*args, **kwargs):
                        self.game.energy += 60 + gain
                        return self.game.energy - gain

                    def detail(*_):
                        if place == 'detail':
                            return runner.energy_refill.Balance(self.game.energy, self.game.cap)

                    with (patch.object(runner.energy_refill, 'remaining', return_value=1),
                          patch.object(runner, '_claim_detail_energy', side_effect=detail),
                          patch.object(runner.energy_refill, 'replenish', side_effect=refill) as use):
                        result = self._run_claim(energy=1)
                    use.assert_called_once()
                    self.assertEqual(self.game.claim_clicks, int(done), result.note)

    def _check_refill_last_look(self, action, field, value):
        # 真 replenish + 真调用方回调；模拟移动鼠标后、实际按下前一帧发生变化。
        original_click = self.native.click_client
        self.native.point = (0, 0)
        attempted = []

        def click(name, point, guard):
            if name == action:
                attempted.append(name)
                if field == 'authorization':
                    self.task.config['允许消耗精力领奖'] = False
                else:
                    setattr(self.game, field, value)
            return original_click(name, point, guard)

        def detail_energy(*_):
            if action == 'energy_plus':
                return runner.energy_refill.Balance(self.game.energy, self.game.cap)

        self.native.click_client = click
        with (patch.object(runner.energy_refill, 'automatic', return_value=1),
              patch.object(runner.energy_refill, 'reader', return_value=self._frame),
              patch.object(runner, '_claim_detail_energy', side_effect=detail_energy)):
            result = self._run_claim(energy=1)
        self.assertEqual(attempted, [action], result.note)
        self.assertNotIn(action, self._clicks())
        self.assertNotIn('energy_choose', self._clicks())
        self.assertEqual(self.game.claim_clicks, 0)
        self.assertIsNot(result.status, ModuleStatus.COMPLETED)

    def test_weekly_reward_refill_last_look_rejects_change(self):
        for field, value in (('state', 'dark'), ('energy', 2), ('cost', 30), ('authorization', False)):
            with self.subTest(field=field):
                self.setUp()
                self._check_refill_last_look('energy_reward_open', field, value)

    def test_weekly_detail_refill_last_look_rejects_change(self):
        for field, value in (('state', 'dark'), ('energy', 2), ('stage', '一阶'),
                             ('title', wr.DUNGEONS[0]), ('authorization', False)):
            with self.subTest(field=field):
                self.setUp()
                self._check_refill_last_look('energy_plus', field, value)

    def test_insufficient_energy_stops_without_confirm(self):
        result = self._run_claim(energy=59)
        self.assertIs(result.status, ModuleStatus.UNCONFIRMED)
        self.assertIn('不足以', result.note)
        self.assertEqual(self.game.state, 'panel')
        self.assertEqual(self.game.claim_clicks, 0)
        self.assertFalse(self.gateway.journal.has_pending())

    def test_any_single_unread_frame_changes_nothing(self):
        """从进本到领完奖，逐张抹掉一张画面：点的东西和结果都不变。领完直接回大世界时也一样。"""
        def run(skip, **fields):
            self.setUp()
            taken, original = [0], self.task.executor.next_frame

            def frame():
                current = original()
                if self.game.result_clicks and current.state == 'detail':
                    current.state = 'claim_return_detail'
                if taken[0] == skip:
                    current = SimpleNamespace(shape=current.shape, state='blank', percent=None, mean=lambda: 100.)
                taken[0] += 1
                return current

            self.task.executor.next_frame = frame
            result = self._run_claim(**fields)
            return result, [call for call in self.native.calls if call[0] != 'activity'], taken[0]

        with patch('src.daily_flow.mode_prompt.dialog_buttons', return_value=False):
            for fields in ({}, {'result_returns_detail': False}):
                whole, calls, frames = run(-1, **fields)
                self.assertIs(whole.status, ModuleStatus.COMPLETED, whole.note)
                for skip in range(frames):
                    with self.subTest(skip=skip, **fields):
                        result, now, _ = run(skip, **fields)
                        self.assertIs(result.status, ModuleStatus.COMPLETED, result.note)
                        self.assertEqual(now, calls)

    def test_panel_energy_that_appears_late_is_waited_for(self):
        reads, words = [0], self._read

        def read(task, frame, region):
            if frame.state == 'panel' and tuple(region) == runner.PANEL_ENERGY_REGION:
                reads[0] += 1
                if reads[0] <= 4:
                    return []
            return words(task, frame, region)

        with patch.object(runner, '_read', side_effect=read):
            result = self._run_claim()
        self.assertIs(result.status, ModuleStatus.COMPLETED, result.note)
        self.assertEqual(self.game.claim_clicks, 1)

    def test_panel_that_keeps_changing_is_never_confirmed(self):
        reads, words = [0], self._read

        def read(task, frame, region):
            if frame.state == 'panel' and tuple(region) == runner.PANEL_ENERGY_REGION:
                reads[0] += 1
                return [SimpleNamespace(text=f'{100+reads[0] % 2}/240', x=.93, y=.055)]
            return words(task, frame, region)

        with patch.object(runner, '_read', side_effect=read):
            result = self._run_claim()
        self.assertIs(result.status, ModuleStatus.UNCONFIRMED)
        self.assertIn('复核面板不一致', result.note)
        self.assertEqual(self.game.claim_clicks, 0)

    def test_unreadable_energy_stops_without_confirm(self):
        result = self._run_claim(energy=None)
        self.assertIs(result.status, ModuleStatus.UNCONFIRMED)
        self.assertIn('精力没读清', result.note)
        self.assertEqual(self.game.state, 'panel')
        self.assertEqual(self.game.claim_clicks, 0)
        self.assertFalse(self.gateway.journal.has_pending())

    def test_walk_without_prompt_still_fires_f_while_held_then_stops(self):
        result = self._run_claim(prompt_at=99.0)
        self.assertIs(result.status, ModuleStatus.UNCONFIRMED)
        self.assertIn('未确认领奖面板', result.note)
        self.assertEqual(self.game.state, 'victory')
        walks = self._activities('w')
        # 白光居中却始终没有提示：W+Shift 一次连续按满，F 在持键期间持续连点。
        self.assertEqual(len(walks), 1)
        self.assertEqual(walks[0][2], runner.CLAIM_WALK_SECONDS)
        self.assertGreater(len(self._activities('f')), 1)
        self.assertEqual(self.game.during_walk_f, len(self._activities('f')))
        # 用户实测五连击起始间隔109–141ms；纯按键热路径取100ms周期，更快且给容错次数。
        self.assertEqual(runner.CLAIM_F_TAP_PERIOD_SECONDS, .10)
        presses = self._activities('f')
        self.assertGreaterEqual(len(presses), 30)
        self.assertTrue(all(call[2] == .06 for call in presses))
        # OCR 只在长持全部结束后的复核里调用，不插入任何一次 F 点按之间。
        self.assertFalse([c for c in self.native.calls if c[0] == 'click'
                          and c[1].startswith('weekly_claim')][:-1])
        self.assertEqual(self.game.claim_clicks, 0)
        self.assertFalse(self.gateway.journal.has_pending())

    def test_no_glow_or_roof_stops_after_scan_without_walking_or_f(self):
        # 旧流程 24 步×500=12000 单位是一圈；18000 实机多转半圈，浪费且无益。
        self.assertEqual(runner.CLAIM_SCAN_UNITS, 12000)
        self.assertEqual(runner.CLAIM_ROOF_SCAN_UNITS, 12000)
        result = self._run_claim(glow=None, roof=None)
        self.assertIs(result.status, ModuleStatus.UNCONFIRMED)
        self.assertIn('屋顶圆形缺口', result.note)
        self.assertEqual(self.game.state, 'victory')
        self.assertEqual(self.game.walked, 0.0)
        self.assertEqual(self._activities('w'), [])
        self.assertEqual(self._activities('f'), [])
        scans = [c for c in self.native.calls if c[0] == 'continuous_scan']
        self.assertEqual(scans, [('continuous_scan', runner.CLAIM_SCAN_UNITS),
                                 ('continuous_scan', runner.CLAIM_ROOF_SCAN_UNITS)])
        self.assertFalse([c for c in self.native.calls if c[0] == 'smooth_turn'])
        self.assertIn(('look_up',), self.native.calls)

    def test_scan_turns_to_reveal_glow_then_aligns_and_approaches(self):
        result = self._run_claim(glow=None, roof=None, turn_reveals=True)
        self.assertIs(result.status, ModuleStatus.COMPLETED)
        scans = [c for c in self.native.calls if c[0] == 'continuous_scan']
        self.assertEqual(scans, [('continuous_scan', runner.CLAIM_SCAN_UNITS)])
        self.assertFalse([c for c in self.native.calls if c[0] == 'smooth_turn'])
        self.assertNotIn(('look_up',), self.native.calls)
        self.assertTrue(self._activities('w'))
        self.assertEqual(self.game.claim_clicks, 1)
        self.assertEqual(self.game.result_clicks, 1)
        self.assertFalse(self.gateway.journal.has_pending())

    def test_smooth_aim_follows_pixel_error_and_does_not_use_stepwise_turns(self):
        def moving_glow(_frame):
            # 实机约 0.7px / 鼠标单位；正单位向右转，光点向左移。
            total = sum(c[1] for c in self.native.calls if c[0] == 'smooth_turn')
            return (1200 - total * .7, 300)

        with patch.object(runner, '_glow_point', side_effect=moving_glow):
            result = self._run_claim(glow=None, roof=None)
        self.assertIs(result.status, ModuleStatus.COMPLETED)
        self.assertEqual(self.game.claim_clicks, 1)
        self.assertEqual(self.game.result_clicks, 1)
        smooth = [c[1] for c in self.native.calls if c[0] == 'smooth_turn']
        self.assertEqual(smooth, [360])
        self.assertFalse([c for c in self.native.calls if c[0] == 'turn'])

    def test_occluded_glow_recovers_with_two_left_smooth_turns_before_any_rescan(self):
        calls = [0]

        def occluded_glow(_frame):
            calls[0] += 1
            if calls[0] == 1:
                return (520, 400)  # 第一次找到，进入 aim 后被角色挡住
            lefts = [c[1] for c in self.native.calls if c[0] == 'smooth_turn' and c[1] < 0]
            return (960, 300) if len(lefts) >= 2 else None

        with patch.object(runner, '_glow_point', side_effect=occluded_glow):
            result = self._run_claim(glow=(520, 400), roof=None)
        self.assertIs(result.status, ModuleStatus.COMPLETED)
        self.assertEqual(self.game.claim_clicks, 1)
        self.assertEqual(self.game.result_clicks, 1)
        smooth = [c[1] for c in self.native.calls if c[0] == 'smooth_turn']
        self.assertEqual(smooth, [-runner.CLAIM_OCCLUSION_STEP_UNITS,
                                  -runner.CLAIM_OCCLUSION_STEP_UNITS])
        self.assertFalse([c for c in self.native.calls if c[0] == 'turn'])

    def test_eternal_claim_uses_its_own_glow_detector_not_the_old_one(self):
        """新副本用实拍校准的∞光团；不能退回会误认白发/雪堆的旧检测。"""
        self.game.title = wr.DUNGEONS[0]
        self.task.config['重案回顾副本'] = wr.DUNGEONS[0]
        self.game.glow = (1200, 460)
        old = Mock(side_effect=AssertionError('old glow detector used for eternal'))

        def moving(_frame):
            turned = sum(c[1] for c in self.native.calls if c[0] == 'smooth_turn')
            return (1200 - turned * .7, 460)

        with patch.object(runner, '_eternal_glow_point',
                          side_effect=moving), \
                patch.object(runner, '_glow_point', old):
            result = self._run_claim()
        self.assertIs(result.status, ModuleStatus.COMPLETED)
        old.assert_not_called()
        # 与旧流程同一套平滑对中：240px×1.5=360单位，再真实W+Shift+F。
        self.assertEqual([c[1] for c in self.native.calls if c[0] == 'smooth_turn'], [360])
        self.assertTrue(self._activities('w'))
        self.assertTrue(self._activities('f'))
        self.assertEqual(self.game.claim_clicks, 1)

    def test_eternal_misses_two_circles_stops_without_look_up_walk_or_f(self):
        """小场景两圈仍看不见就停手；新副本不抬视角、不找屋顶、不前进不按F。"""
        self.game.title = wr.DUNGEONS[0]
        self.task.config['重案回顾副本'] = wr.DUNGEONS[0]
        roof = Mock(side_effect=AssertionError('roof lookup used for eternal'))
        with patch.object(runner, '_eternal_glow_point', return_value=None), \
                patch.object(runner, '_roof_point', roof):
            result = self._run_claim(glow=None, roof=None)
        self.assertIs(result.status, ModuleStatus.UNCONFIRMED)
        self.assertIn('《永恒与瞬息》', result.note)
        self.assertIn('旋转两圈', result.note)
        self.assertEqual([c for c in self.native.calls if c == ('continuous_scan',
                                                                runner.CLAIM_SCAN_UNITS)],
                         [('continuous_scan', runner.CLAIM_SCAN_UNITS)])
        slow = [c[1] for c in self.native.calls if c[0] == 'smooth_turn']      # 第二圈一段一段慢转，合计正好一圈
        self.assertEqual((set(slow), sum(slow)), ({runner.CLAIM_SLOW_SCAN_UNITS}, runner.CLAIM_SCAN_UNITS))
        self.assertFalse([c for c in self.native.calls if c[0] == 'look_up'])
        self.assertFalse(self._activities('w'))
        self.assertFalse(self._activities('f'))
        self.assertEqual(self.game.walked, 0.0)
        self.assertEqual(self.game.claim_clicks, 0)
        roof.assert_not_called()

    def test_eternal_glow_lost_inside_veil_never_interrupts_or_reaims(self):
        """已对中开冲后不再读光：即使贴到光幕里，也只保持一段 Shift+W 和固定节拍 F。"""
        self.game.title = wr.DUNGEONS[0]
        self.task.config['重案回顾副本'] = wr.DUNGEONS[0]

        def lost_near(_frame):
            return (960, 460) if self.game.walked < .5 else None

        with patch.object(runner, '_eternal_glow_point', side_effect=lost_near):
            result = self._run_claim(glow=None, roof=None, prompt_at=5.0)
        self.assertIs(result.status, ModuleStatus.COMPLETED)
        walks = self._activities('w')
        self.assertEqual(walks, [('activity', ('w', 'shift'), runner.CLAIM_WALK_SECONDS)])
        self.assertEqual(self.game.claim_clicks, 1)
        self.assertGreater(len(self._activities('f')), 10)
    def test_eternal_f_exhausted_notice_stops_at_once_without_steering_or_click(self):
        """实机回归：按 F 只打开次数耗尽提示；不能追旧白光、再按 F 或点确认。"""
        self.game.title = wr.DUNGEONS[0]
        self.task.config['重案回顾副本'] = wr.DUNGEONS[0]
        self.game.f_exhausts = True
        def moving(_frame):
            if self.game.state != 'victory':
                return None
            turned = sum(c[1] for c in self.native.calls if c[0] == 'smooth_turn')
            return (1600 - turned * .7, 460)

        with patch.object(runner, '_eternal_glow_point', side_effect=moving):
            result = self._run_claim(glow=None, roof=None, prompt=True, prompt_at=.3)
        self.assertIs(result.status, ModuleStatus.FAILED)
        self.assertIn('可获取奖励次数已达上限', result.note)
        self.assertIn('不能证明领取成功', result.note)
        self.assertEqual(self.game.state, 'world')
        self.assertEqual(self._activities('w')[0][2], runner.CLAIM_WALK_SECONDS)
        presses = self._activities('f')
        # 非OCR暗屏：F按下后第一帧压暗就松键，不再转视角或继续连点。
        self.assertEqual(len(presses), 1)
        self.assertEqual(self.game.during_walk_f, len(presses))
        # 暗屏立即松W+Shift停手；最后一拍F之后只从提示退出副本，再按一次 Esc 回大世界。
        last_f = max(index for index, call in enumerate(self.native.calls)
                     if call == presses[-1])
        self.assertEqual(self.native.calls[last_f + 1:],
                         [('click', 'weekly_leave_full', runner.EXIT_POINTS[runner.FULL]), ('esc',)])
        self.assertFalse([c for c in self.native.calls if c[0] == 'click'
                          and c[1].startswith('weekly_claim')])
        self.assertEqual(self.game.claim_clicks, 0)
        self.assertEqual(self.game.result_clicks, 0)
        self.assertFalse(self.gateway.journal.has_pending())

    def test_eternal_f_exhausted_stops_even_if_stale_glow_bearing_triggers_release(self):
        """实机回归：第二段F已开耗尽提示，但按键后的旧帧仍报偏轴；松键后必须先识破提示，绝不追光。"""
        self.game.title = wr.DUNGEONS[0]
        self.task.config['重案回顾副本'] = wr.DUNGEONS[0]
        self.game.f_exhausts = True

        def stale_after_f(_frame):
            # F 已打开耗尽提示，但这一拍按键后的画面仍是提示淡入前的偏轴白光。
            if self.game.state == 'exhausted':
                return (430, 450)
            return (960, 450)

        with patch.object(runner, '_eternal_glow_point', side_effect=stale_after_f):
            result = self._run_claim(glow=None, roof=None, prompt=True, prompt_at=.3)
        self.assertIs(result.status, ModuleStatus.FAILED)
        self.assertIn('可获取奖励次数已达上限', result.note)
        self.assertEqual(self.game.state, 'world')
        self.assertEqual(len(self._activities('f')), 1)
        self.assertFalse([c for c in self.native.calls if c[0] in ('smooth_turn', 'training_turn')])
        self.assertEqual(self.game.claim_clicks, 0)
        self.assertEqual(self.game.result_clicks, 0)

    def test_roof_opening_fallback_aligns_and_approaches_when_glow_is_not_visible(self):
        result = self._run_claim(glow=None, roof=(960, 200), prompt_at=2.0)
        self.assertIs(result.status, ModuleStatus.COMPLETED)
        self.assertIn('已领取周本奖励', result.note)
        walks = self._activities('w')
        self.assertTrue(walks)
        self.assertGreaterEqual(self.game.walked, 2.0)
        # 固定约100ms节拍贯穿整段进入范围；F出现后按暗屏立即收手。
        self.assertGreater(len(self._activities('f')), 10)
        self.assertEqual(self.game.claim_clicks, 1)
        self.assertEqual(self.game.result_clicks, 1)
        self.assertFalse(self.gateway.journal.has_pending())

    def test_auto_look_up_reveals_roof_then_approaches_and_claims(self):
        result = self._run_claim(glow=None, roof=None, look_reveals='roof')
        self.assertIs(result.status, ModuleStatus.COMPLETED)
        self.assertIn(('look_up',), self.native.calls)
        self.assertIn('已领取周本奖励', result.note)
        self.assertTrue(self._activities('w'))
        self.assertEqual(self.game.claim_clicks, 1)
        self.assertEqual(self.game.result_clicks, 1)
        self.assertFalse(self.gateway.journal.has_pending())

    def test_look_up_then_rotates_until_roof_enters_view(self):
        result = self._run_claim(glow=None, roof=None, raised_scan_reveals='roof')
        self.assertIs(result.status, ModuleStatus.COMPLETED)
        scans = [c for c in self.native.calls if c[0] == 'continuous_scan']
        self.assertEqual(scans, [('continuous_scan', runner.CLAIM_SCAN_UNITS),
                                 ('continuous_scan', runner.CLAIM_ROOF_SCAN_UNITS)])
        self.assertIn(('look_up',), self.native.calls)
        self.assertTrue(self._activities('w'))
        self.assertEqual(self.game.claim_clicks, 1)
        self.assertFalse(self.gateway.journal.has_pending())

    def test_look_up_then_rotates_and_stops_on_glow_before_roof(self):
        result = self._run_claim(glow=None, roof=None, raised_scan_reveals='glow')
        self.assertIs(result.status, ModuleStatus.COMPLETED)
        scans = [c for c in self.native.calls if c[0] == 'continuous_scan']
        self.assertEqual(scans, [('continuous_scan', runner.CLAIM_SCAN_UNITS),
                                 ('continuous_scan', runner.CLAIM_ROOF_SCAN_UNITS)])
        self.assertIn(('look_up',), self.native.calls)
        self.assertTrue(self._activities('w'))
        self.assertEqual(self.game.claim_clicks, 1)
        self.assertFalse(self.gateway.journal.has_pending())

    def test_roof_walk_switches_to_live_glow_and_reaims_before_continuing(self):
        """屋顶只作起步方向；走近后看见偏轴白光，必须停步对白光再继续。"""
        state = {'centered': False}
        original_turn = self.native.weekly_scan_turn

        def bearing(_frame):
            if self.game.state != 'victory' or self.game.walked < .8:
                return None
            return (960, 300) if state['centered'] else (1400, 300)

        def turn(guard, units=600):
            state['centered'] = True
            return original_turn(guard, units=units)

        with patch.object(runner, '_current_glow', side_effect=bearing), \
                patch.object(self.native, 'weekly_scan_turn', side_effect=turn):
            result = self._run_claim(glow=None, roof=(960, 200), prompt_at=2.2)
        self.assertIs(result.status, ModuleStatus.COMPLETED)
        # 先按光点实际 x=1400 平滑转向，再继续冲刺；不是一路沿屋顶盲走。
        self.assertTrue([c for c in self.native.calls if c[0] == 'smooth_turn'])
        walks = self._activities('w')
        self.assertGreaterEqual(len(walks), 2)
        self.assertEqual(self.game.claim_clicks, 1)
        self.assertEqual(self.game.result_clicks, 1)
        self.assertFalse(self.gateway.journal.has_pending())

    def test_recovery_prefers_glow_when_glow_and_roof_are_both_visible(self):
        """同一帧既有白光又有屋顶时，白光优先；只有屋顶时才用屋顶起步。"""
        frame = SimpleNamespace()
        self.game.glow, self.game.roof = (812, 420), (960, 180)
        self.assertEqual(runner._recovery_target(frame), ('glow', (812, 420)))
        self.game.glow = None
        self.assertEqual(runner._recovery_target(frame), ('roof', (960, 180)))
    def test_roof_walk_keeps_one_uninterrupted_hold_until_modal_darkens(self):
        """整个接近过程只发一段 Shift+W+F；F 打开弹窗压暗屏幕后立刻松开。"""
        result = self._run_claim(glow=None, roof=(960, 200), prompt_at=5.7)
        self.assertIs(result.status, ModuleStatus.COMPLETED)
        walks = self._activities('w')
        self.assertEqual(walks, [('activity', ('w', 'shift'), runner.CLAIM_WALK_SECONDS)])
        self.assertGreaterEqual(self.game.walked, 5.7)
        self.assertLess(self.game.walked, runner.CLAIM_WALK_SECONDS)
        self.assertFalse([c for c in self.native.calls if c[0] == 'smooth_turn'])
        self.assertEqual(self.game.claim_clicks, 1)
        self.assertEqual(self.game.result_clicks, 1)
        self.assertFalse(self.gateway.journal.has_pending())
    def drift(self, *, late=0, opens_at=None, page_at=None, **fields):
        """走到 2 秒时光点偏出中线，之后再也看不到。late：弹窗打开后有几帧画面还没显示出来；
        opens_at：原地按到第几次 F 才打开弹窗，None 是一直不开；page_at：原地按过几次后换成别的页面。
        返回结果和原地按了几次。"""
        shown, pressed, keys, take = [0], [], self.native.activity_keys, self.task.executor.next_frame

        def frame(time_out=6):
            found = take()
            if self.game.state == 'panel':
                shown[0] += 1
                if shown[0] <= late:
                    found.state, found.mean = 'victory', lambda: 100.
            elif page_at is not None and self.game.walked >= 2 and not self.game.walking and len(pressed) >= page_at:
                found.state = 'other'
            return found

        def glow(_frame):
            if not self.game.walking:
                return (960, 300) if self.game.walked == 0 else None
            return (1100, 300) if self.game.walked >= 2 else (960, 300)

        def state(found):
            return 'reward_panel' if found.state == 'panel' else 'other'

        def activity(names, seconds, guard, release_when=None):
            if tuple(names) == ('f',):
                pressed.append(names)
                self.game.prompt = opens_at is not None and len(pressed) >= opens_at
            keys(names, seconds, guard, release_when)

        def tick():
            self.clock[0] += .05
            return self.clock[0]

        self.native.activity_keys, self.task.executor.next_frame = activity, frame
        with patch.object(runner, 'monotonic', side_effect=tick), patch.object(runner, '_current_glow', side_effect=glow), \
                patch.object(runner, '_claim_visual_state', side_effect=state):
            return self._run_claim(**fields), len(pressed)

    def test_prompt_beside_the_glow_is_pressed_without_aiming(self):
        """跑到光点旁边，提示已经出来，光点却偏在一边：松开方向键原地按，不去对准。"""
        keys, tap = self.native.activity_keys, self.native.activity_tap_during_hold

        def works():
            self.game.f_works = not self.game.walking

        def standing(names, seconds, guard, release_when=None):
            works()
            keys(names, seconds, guard, release_when)

        def running(key, guard, **options):
            works()                     # 跑着时按的 F 不管用
            tap(key, guard, **options)
        self.native.activity_keys, self.native.activity_tap_during_hold = standing, running

        def beside(frame):
            return (1260, 248) if self.game.prompt else (960, 300)

        def state(frame):
            return 'reward_panel' if frame.state == 'panel' else 'other'

        with patch.object(runner, '_current_glow', side_effect=beside), \
                patch.object(runner, '_claim_visual_state', side_effect=state):
            result = self._run_claim(prompt_shown=True, prompt_at=2.)
        self.assertIs(result.status, ModuleStatus.COMPLETED)
        self.assertEqual(self.game.claim_clicks, 1)
        self.assertLess(self.game.walked, 2.3)
        self.assertEqual(len(self._activities('w')), 1)
        self.assertFalse([c for c in self.native.calls if c[0] == 'smooth_turn'])

    def test_prompt_that_does_not_answer_still_turns_to_the_glow(self):
        """走到跟前光点偏在一边，提示一直在，按了几次都没反应，就照旧转过去对准光点。对准了按才管用。"""
        turned = self.native.weekly_scan_turn

        def face(guard, units=600):
            self.game.f_works = True
            return turned(guard, units)
        self.native.weekly_scan_turn = face

        def beside(frame):
            return (1260, 248) if self.game.prompt and not self.game.f_works else (960, 300)

        def state(frame):
            return 'reward_panel' if frame.state == 'panel' else 'other'

        with patch.object(runner, '_current_glow', side_effect=beside), \
                patch.object(runner, '_claim_visual_state', side_effect=state):
            result = self._run_claim(prompt_shown=True, prompt_at=1., f_works=False)
        self.assertIs(result.status, ModuleStatus.COMPLETED)
        self.assertEqual(self.game.claim_clicks, 1)
        self.assertEqual(len([call for call in self.native.calls if call[0] == 'smooth_turn']), 1)

    def test_prompt_that_never_opens_falls_back_to_the_glow(self):
        """提示像是有了却按不开：最多停几次去按，之后照旧朝光点走，走满时限再停。"""
        result = self._run_claim(prompt_shown=True, prompt_at=1., f_works=False)
        self.assertIs(result.status, ModuleStatus.UNCONFIRMED)
        self.assertEqual(self.game.claim_clicks, 0)
        self.assertEqual(len(self._activities('w')), runner.CLAIM_PROMPT_STOPS+1)
        self.assertGreater(self.game.walked, runner.CLAIM_WALK_SECONDS-1)
        self.assertFalse(self.gateway.journal.has_pending())

    def world(self, bearing, rate, **fields):
        """光点在 bearing 度方向，每个鼠标单位实际转 rate 度。返回结果和转过几次。"""
        turns, yaw = [], [0.]

        def view(units, guard):
            guard()
            self.assertLessEqual(abs(units), 20000)
            turns.append(units)
            yaw[0] += units*rate

        def seen(_frame):
            if self.game.state != 'victory':
                return None
            off = (bearing-yaw[0]+180) % 360-180
            return (round(960+960*tan(radians(off))), 440) if abs(off) < 44 else None
        self.native.view_turn = view
        turn = runner.turn_rate.TurnRate()
        with patch.object(runner.turn_rate, 'TURN', turn), patch.object(runner, '_current_glow', side_effect=seen), \
                patch.object(runner.turn_rate, 'ready', side_effect=lambda *_: turn.learn(1, rate)):
            return self._run_claim(prompt_at=2., **fields), len(turns)

    def test_light_is_found_and_faced_at_any_sensitivity(self):
        """光点在哪个方向、灵敏度多高都一样：最多转一圈就找到，再转一两次就对准。"""
        for rate in (.0008, .0062, .0261, .08):
            for bearing in (0, 30, -30, 100, 180, -100, -50):
                with self.subTest(rate=rate, bearing=bearing):
                    self.setUp()
                    result, turns = self.world(bearing, rate)
                    self.assertIs(result.status, ModuleStatus.COMPLETED)
                    self.assertLessEqual(turns, (runner.CLAIM_SCAN_STEPS+2)*(3 if rate < .001 else 1))
                    self.assertFalse([c for c in self.native.calls if c[0] in ('smooth_turn', 'continuous_scan', 'look_up')])

    def eternal_world(self, bearing, form, measured=True):
        """光点在 bearing 度方向，连着在画面里待满 form 秒才聚成能认的光团，转出画面就重新算。返回结果和转过几次。"""
        self.game.title = wr.DUNGEONS[0]
        self.task.config['重案回顾副本'] = wr.DUNGEONS[0]
        turns, yaw, since = [], [0.], [None]

        def place():
            off = (bearing-yaw[0]+180) % 360-180
            if abs(off) >= 44:
                since[0] = None
            elif since[0] is None:
                since[0] = self.clock[0]
            return off

        rate = .0062 if measured else 360/runner.CLAIM_SCAN_UNITS

        def view(units, guard):
            guard()
            place()
            turns.append(units)
            yaw[0] += units*rate
            place()

        def circle(guard, observe, *, max_units, progress):
            """没量出转角时的第一圈：10 秒连着转完，边转边看。"""
            for _ in range(100):
                guard()
                yaw[0] += max_units*rate/100
                self.clock[0] += .1
                if (found := observe()) is not None:
                    return found

        def seen(_frame):
            off = place()
            if self.game.state != 'victory' or since[0] is None or self.clock[0]-since[0] < form:
                return None
            return round(960+960*tan(radians(off))), 440
        self.native.view_turn = view

        def segment(guard, units):
            view(units, guard)
            self.clock[0] += .41        # 真实输入回中、转动和等停合计的时间
        self.native.weekly_scan_turn = segment
        self.native.weekly_scan_for_glow = circle
        turn = runner.turn_rate.TurnRate()
        with patch.object(runner.turn_rate, 'TURN', turn), patch.object(runner, '_eternal_glow_point', side_effect=seen), \
                patch.object(runner.turn_rate, 'ready', side_effect=lambda *_: turn.learn(1, rate) if measured else False):
            return self._run_claim(glow=None, roof=None, prompt_at=2.), len(turns)

    def test_eternal_light_that_forms_slowly_is_found_on_the_second_circle(self):
        for bearing in (60, 100, 180, -100, -60):
            with self.subTest(bearing=bearing):
                self.setUp()
                result, turns = self.eternal_world(bearing, 1.6)
                self.assertIs(result.status, ModuleStatus.COMPLETED, result.note)
                self.assertGreater(turns, runner.CLAIM_SCAN_STEPS)
                self.assertLessEqual(turns, 2*runner.CLAIM_SCAN_STEPS+2)

    def test_eternal_second_circle_also_waits_when_the_turn_rate_is_unknown(self):
        """没量出转角时，第一圈连着转看不到成形的光点，第二圈也要一段一段停下来等。"""
        for bearing in (60, 100, 180, -100, -60):
            with self.subTest(bearing=bearing):
                self.setUp()
                result, turns = self.eternal_world(bearing, 2.9, measured=False)
                self.assertIs(result.status, ModuleStatus.COMPLETED, result.note)
                self.assertGreater(turns, 0)
        self.setUp()
        result, turns = self.eternal_world(100, 999, measured=False)
        self.assertIs(result.status, ModuleStatus.UNCONFIRMED)
        self.assertEqual((turns, self.game.walked, self.game.claim_clicks), (15, 0, 0))
        self.assertFalse(self._activities('f'))

    def test_eternal_unknown_turn_rate_stops_once_the_arena_is_gone(self):
        self.game.title = wr.DUNGEONS[0]
        self.task.config['重案回顾副本'] = wr.DUNGEONS[0]
        turned = []

        def turn(guard, units):
            turned.append(units)
            if len(turned) == 3:
                self.game.state = 'elsewhere'
        self.native.weekly_scan_turn = turn
        with patch.object(runner, '_eternal_glow_point', return_value=None):
            result = self._run_claim(glow=None, roof=None)
        self.assertEqual((len(turned), self.game.walked, self.game.claim_clicks), (3, 0, 0))
        self.assertIn('接近目标时页面变化，停止移动', result.note)

    def test_eternal_light_already_formed_needs_no_second_circle(self):
        result, turns = self.eternal_world(100, 0)
        self.assertIs(result.status, ModuleStatus.COMPLETED, result.note)
        self.assertLessEqual(turns, runner.CLAIM_SCAN_STEPS+2)

    def test_eternal_light_that_never_forms_stops_after_two_circles(self):
        result, turns = self.eternal_world(100, 999)
        self.assertIs(result.status, ModuleStatus.UNCONFIRMED)
        self.assertEqual((turns, self.game.walked, self.game.claim_clicks), (2*runner.CLAIM_SCAN_STEPS, 0, 0))

    def test_turning_stops_once_the_arena_is_gone(self):
        """转到一半换成别的页面，或断线恢复后已经不在场地里：马上停，不再转视角、不抬头、不走也不按键。"""
        for offline in (False, True):
            for last, glow in ((1, None), (4, None), (runner.CLAIM_SCAN_STEPS, None), (1, (1500, 440)), (2, (1500, 440))):
                with self.subTest(offline=offline, last=last, glow=glow):
                    self.setUp()
                    turned = []

                    def view(units, guard):
                        turned.append(units)
                        if len(turned) == last:
                            self.game.state = 'offline' if offline else 'elsewhere'

                    def cut(frame, task):
                        if frame.state != 'offline':
                            return False
                        self.game.state = 'elsewhere'       # 恢复以后是一张认不出的页面
                        return True
                    self.native.view_turn = view
                    with (patch.object(runner.turn_rate, 'ready', return_value=True), patch.object(runner, '_current_glow', return_value=glow),
                          patch.object(reconnect, 'is_reconnecting', side_effect=cut)):
                        result = self._run_claim(roof=None)
                    self.assertEqual(len(turned), last)
                    self.assertIs(result.status, ModuleStatus.UNCONFIRMED if glow else ModuleStatus.UNCERTAIN)
                    self.assertIn('未能把它稳定对准' if glow else '接近目标时页面变化，停止移动', result.note)
                    self.assertFalse(self.gateway.journal.has_pending())
                    self.assertEqual(self.native.calls[-1][:2], ('click', 'weekly_start_battle'))       # 开战以后没有别的输入

    def test_one_unreadable_picture_does_not_end_the_scan(self):
        real, reads = runner._victory_visible, []

        def seen(task, frame):
            reads.append(1)
            return False if len(reads) % 5 == 0 else real(task, frame)
        with patch.object(runner, '_victory_visible', side_effect=seen):
            result, _ = self.world(100, .0062)
        self.assertIs(result.status, ModuleStatus.COMPLETED)

    def test_light_nowhere_in_a_full_circle(self):
        self.native.view_turn = lambda units, guard: self.native.calls.append(('view', units))
        with patch.object(runner.turn_rate, 'ready', return_value=True), patch.object(runner, '_current_glow', return_value=None):
            result = self._run_claim(roof=None, exit_works=True)
        self.assertIs(result.returned_home, True)
        self.assertEqual(len([c for c in self.native.calls if c[0] == 'view']), 2*runner.CLAIM_SCAN_STEPS)   # 平视一圈，抬头再一圈
        self.assertEqual(self.game.walked, 0)

    def test_panel_that_shows_up_late_is_not_taken_for_a_lost_glow(self):
        result, pressed = self.drift(late=3, prompt_at=2.)
        self.assertIs(result.status, ModuleStatus.COMPLETED)
        self.assertEqual((pressed, self.game.claim_clicks), (0, 1))
        self.assertFalse([c for c in self.native.calls if c[0] == 'smooth_turn'], '不对着弹窗转镜头')

    def test_glow_hidden_at_the_feet_is_claimed_by_pressing_on_the_spot(self):
        result, pressed = self.drift(opens_at=3, prompt_at=99.)
        self.assertIs(result.status, ModuleStatus.COMPLETED)
        self.assertEqual((pressed, self.game.claim_clicks), (3, 1))
        self.assertEqual(len(self._activities('w')), 1, '看不到光点时不再往前走')

    def test_no_more_f_once_another_page_is_in_front(self):
        """光点丢了以后画面换成别的页面或被挡住：马上不按，也不点领取。"""
        for page_at in (0, 2):
            with self.subTest(page_at=page_at):
                self.setUp()
                result, pressed = self.drift(page_at=page_at, prompt_at=99.)
                self.assertIs(result.status, ModuleStatus.UNCONFIRMED)
                self.assertEqual((pressed, self.game.claim_clicks), (page_at, 0))
                self.assertIn('没有再按', result.note)
                self.assertFalse(self.gateway.journal.has_pending())

    def test_a_pause_just_before_f_is_confirmed_again(self):
        """原地按 F 之前画面停了一下：恢复后再看一张，还是打完的场景才按；已经换成别的页面就不按。"""
        def play(*stale, after=None, **more):
            """stale 里的几张画面时间没往前走，最后一次恢复后的第二张起换成 after。返回按了几次、第一次按之前取了几张、领了几次。"""
            self.setUp()
            taken, first, take, keys = [0], [], self.task.executor.next_frame, self.native.activity_keys

            def next_frame():
                found = take()
                taken[0] += 1
                if taken[0] not in stale:
                    self.task.executor._last_frame_time += 1
                if after and taken[0] > stale[-1]+1:
                    found.state = after
                return found

            def activity(names, *args, **kwargs):
                if tuple(names) == ('f',):
                    first.append(taken[0])
                keys(names, *args, **kwargs)
            self.task.executor._last_frame_time = 0
            self.task.executor.next_frame, self.native.activity_keys = next_frame, activity
            play.note, pressed = self.drift(prompt_at=99., **more)
            return pressed, first[:1], self.game.claim_clicks
        pressed, first, claimed = play(opens_at=1)
        self.assertEqual((pressed, claimed), (1, 1))
        stale = first[0]                                # 按之前最后核对的那一张
        self.assertEqual(play(stale, opens_at=1), (1, [stale+2], 1))
        self.assertEqual(play(stale, after='other'), (0, [], 0))
        # 恢复后重看的那一张又停顿：还要再看一张。连着三次都停顿就不按了。
        self.assertEqual(play(stale, stale+2, opens_at=1), (1, [stale+4], 1))
        self.assertEqual(play(stale, stale+2, after='other'), (0, [], 0))
        self.assertEqual(play(stale, stale+2, stale+4), (0, [], 0))
        self.assertIn('画面连着停顿，没有再按', play.note.note)

    def test_lost_glow_without_a_panel_says_how_often_f_was_pressed(self):
        result, pressed = self.drift(prompt_at=99.)
        self.assertIs(result.status, ModuleStatus.UNCONFIRMED)
        self.assertEqual((pressed, self.game.claim_clicks), (runner.CLAIM_F_IN_PLACE, 0))
        self.assertIn(f'一共按了 {len(self._activities("f"))} 次 F', result.note)
        self.assertNotIn('没有再按', result.note)
        self.assertFalse(self.gateway.journal.has_pending())

    def test_unclaimed_win_leaves_the_dungeon_and_the_daily_goes_on(self):
        """没走到、没对准、没弹出面板：没点过领取，退出副本回大世界，后面的项目照常做。"""
        for name, fields in (('一圈没找到光点', dict(glow=None)), ('走满了没有弹窗', dict(prompt_at=99.)),
                             ('按了没反应', dict(f_works=False))):
            with self.subTest(name):
                self.setUp()
                follower = SimpleNamespace(
                    module_id='training', title='历练', order=35, supports_menu=True, evidence_level=EvidenceLevel.PC_TEST,
                    run=Mock(return_value=ModuleResult('training', ModuleStatus.COMPLETED, returned_home=True)))
                vars(self.game).update(fields, exit_works=True)
                with patch.object(runner.combat, 'run_combat', self._battle()):
                    report = DailyOrchestrator(self.task, [self.module, follower], self.gateway).run()
                weekly = report.modules[0]
                self.assertIs(weekly.status, ModuleStatus.FAILED)
                self.assertIs(weekly.returned_home, True)
                self.assertIn('可以再打一次', weekly.note)
                self.assertNotIn('人工核对', weekly.note)
                self.assertEqual(self.game.state, 'world')
                self.assertEqual(self._clicks()[-2:], ['weekly_leave_paused', 'weekly_leave_leaving'])
                self.assertEqual((self.game.claim_clicks, self.game.energy), (0, 106))
                follower.run.assert_called_once()
                self.assertFalse(report.pending)

    def test_swallowed_esc_in_the_arena_is_pressed_again(self):
        result = self._run_claim(prompt_at=99., exit_works=True, lost_escapes=2)
        self.assertIs(result.returned_home, True)
        self.assertIs(self.module.halt_on_failure, False)
        self.assertEqual(self.game.state, 'world')
        self.assertEqual((self.native.calls.count(('esc',)), self.game.claim_clicks), (4, 0))

    def test_no_claims_left_leaves_by_the_notice(self):

        def state(frame):
            return 'exhausted_notice' if frame.state == 'exhausted' else 'other'

        with patch.object(runner, '_claim_visual_state', side_effect=state), \
                patch.object(runner, '_claim_exhausted_notice', side_effect=lambda task, frame: frame.state == 'exhausted'):
            result = self._run_claim(f_exhausts=True, prompt_at=2.)
        self.assertIs(result.status, ModuleStatus.FAILED)
        self.assertIs(result.returned_home, True)
        self.assertEqual(self._clicks()[-1], 'weekly_leave_full')
        self.assertEqual(self.native.calls.count(('esc',)), 1)

    def test_stays_when_it_cannot_leave_or_the_player_should_choose(self):
        """退不出来就停在原处，不再按键；不许领奖、领奖面板开着时不替玩家退出，后面也不做。"""
        for name, fields, allowed in (('按 Esc 没反应', dict(prompt_at=99.), True), ('不许领奖', dict(exit_works=True), False),
                                      ('面板开着，精力不够', dict(exit_works=True, energy=59), True)):
            with self.subTest(name):
                self.setUp()
                self.task.config['允许消耗精力领奖'] = allowed
                result = self._run_claim(**fields)
                self.assertIs(result.status, ModuleStatus.UNCONFIRMED)
                self.assertIs(result.returned_home, False)
                # 该留给玩家自己选的照旧停整轮。想退却退不出来时，只读复核一次，真回到了大世界才接着做。
                self.assertIs(self.module.halt_on_failure, name != '按 Esc 没反应')
                self.assertFalse(result.navigation_only)
                self.assertFalse([click for click in self._clicks() if click.startswith('weekly_leave')])
                self.assertIn(self.game.state, ('victory', 'panel'))

    def test_takeover_while_leaving_stops_there(self):
        escape = self.native.send_reward_esc

        def taken_over(guard):
            escape(guard)
            self.native.check.side_effect = RuntimeError('手动接管：按下 F10')
        self.native.send_reward_esc = taken_over
        result = self._run_claim(prompt_at=99., exit_works=True)
        self.assertIs(result.returned_home, False)
        self.assertIn('按下 F10', result.note)
        self.assertEqual(self.game.state, 'paused')
        self.assertIs(self.module.halt_on_failure, True)

    def test_transient_frame_error_during_hold_is_surfaced_after_the_short_hold(self):
        """持键连点期间的偶发采样错误不导致盲点确认；结束仍停在未确认。"""
        original = self.task.executor.next_frame
        failed = [False]

        def flaky_next_frame():
            if self.game.state == 'victory' and self.game.walked > 0 and not failed[0]:
                failed[0] = True
                raise RuntimeError('重复画面对象，停止读取。')
            return original()

        self.task.executor.next_frame = flaky_next_frame
        result = self._run_claim(prompt_at=99.0)
        self.assertIs(result.status, ModuleStatus.UNCONFIRMED)
        self.assertIs(result.returned_home, False)
        self.assertEqual(result.actions, 1)
        self.assertIn('未确认领奖面板', result.note)
        self.assertEqual(self.game.claim_clicks, 0)
        self.assertTrue(self._activities('f'))
        self.assertGreater(self.game.walked, 0)
        self.assertLessEqual(self.game.walked, runner.CLAIM_WALK_SECONDS)
        self.assertFalse(self.gateway.journal.has_pending())

    def test_missing_panel_after_f_is_unconfirmed_without_confirm_click(self):
        result = self._run_claim(f_works=False)
        self.assertIs(result.status, ModuleStatus.UNCONFIRMED)
        self.assertIn('未确认领奖面板', result.note)
        self.assertEqual(self.game.state, 'victory')
        self.assertGreater(len(self._activities('f')), 1)
        self.assertEqual(self.game.during_walk_f, len(self._activities('f')))
        self.assertEqual(self.game.claim_clicks, 0)
        self.assertEqual(self._confirm_clicks(), [])
        self.assertFalse(self.gateway.journal.has_pending())

    def test_error_after_claim_click_keeps_record_and_start_count(self):
        def click(action, point, guard):
            self._click(action, point, guard)
            if action == 'weekly_claim_confirm':
                raise TypeError('确认后出错')

        self.native.click_client = click
        with self.assertLogs(runner.__name__, level='ERROR'):
            result = self._run_claim()
        self.assertIs(result.status, ModuleStatus.UNCERTAIN)
        self.assertEqual((result.actions, result.verified_actions), (1, 0))
        self.assertIn('周本领奖没看清结果，本轮跳过', result.note)
        self.assertIn('确认后出错', result.note)
        self.assertTrue(self.gateway.journal.has_pending())
        self.assertEqual((self.game.claim_clicks, self.game.result_clicks), (1, 0))

    def test_confirm_without_panel_closing_stays_pending_and_is_not_retried(self):
        result = self._run_claim(claim_closes=False)
        self.assertIs(result.status, ModuleStatus.UNCERTAIN)
        self.assertIs(result.returned_home, False)
        self.assertEqual(self.game.claim_clicks, 1)
        self.assertEqual(self.game.state, 'panel')
        self.assertIn('仍未消失', result.note)
        self.assertTrue(self.gateway.journal.has_pending())
        self.assertIn('仍未消失', self.gateway.journal.current.uncertain)
        self.assertEqual(len(self._confirm_clicks()), 1)
        self.assertEqual(self.native.calls[-1][:2], ('click', 'weekly_claim_confirm'))

    def test_missing_reward_result_page_keeps_pending_and_stops_followers(self):
        self.game.result_visible = False
        follower = SimpleNamespace(
            module_id='training', title='历练', order=35, supports_menu=True,
            evidence_level=EvidenceLevel.PC_TEST,
            run=Mock(return_value=ModuleResult('training', ModuleStatus.COMPLETED,
                                               returned_home=True)))
        with patch.object(runner.combat, 'run_combat', self._battle()):
            report = DailyOrchestrator(self.task, [self.module, follower], self.gateway).run()
        follower.run.assert_not_called()
        self.task.recover_daily.assert_not_called()
        self.assertEqual([m.module_id for m in report.modules], ['weekly_review', 'training'])
        self.assertIs(report.modules[0].status, ModuleStatus.UNCERTAIN)
        self.assertIs(report.modules[1].status, ModuleStatus.PENDING)
        self.assertTrue(report.pending)
        self.assertNotEqual(report.overall_status, 'completed')

    def test_confirmed_claim_completion_allows_followers_to_run(self):
        follower = SimpleNamespace(
            module_id='training', title='历练', order=35, supports_menu=True,
            evidence_level=EvidenceLevel.PC_TEST,
            run=Mock(return_value=ModuleResult('training', ModuleStatus.COMPLETED,
                                               returned_home=True)))
        with patch.object(runner.combat, 'run_combat', self._battle()):
            report = DailyOrchestrator(self.task, [self.module, follower], self.gateway).run()
        follower.run.assert_called_once()
        self.task.recover_daily.assert_not_called()
        self.assertEqual([m.module_id for m in report.modules], ['weekly_review', 'training'])
        self.assertIs(report.modules[0].status, ModuleStatus.COMPLETED)
        self.assertIs(report.modules[1].status, ModuleStatus.COMPLETED)
        self.assertFalse(report.pending)
        self.assertEqual(report.overall_status, 'completed')

    def test_missing_result_page_keeps_pending_without_clicking_or_followers(self):
        result = self._run_claim(result_visible=False)
        self.assertIs(result.status, ModuleStatus.UNCERTAIN)
        self.assertIs(result.returned_home, False)
        self.assertEqual(self.game.claim_clicks, 1)
        self.assertEqual(self.game.result_clicks, 0)
        self.assertTrue(self.gateway.journal.has_pending())
        self.assertIn('未确认领奖成功结算页', result.note)
        self.assertEqual(self.native.calls[-1][:2], ('click', 'weekly_claim_confirm'))

    def test_result_confirm_that_does_not_return_world_keeps_pending(self):
        result = self._run_claim(result_confirms=False)
        self.assertIs(result.status, ModuleStatus.UNCERTAIN)
        self.assertIs(result.returned_home, False)
        self.assertEqual(self.game.claim_clicks, 1)
        self.assertEqual(self.game.result_clicks, 1)
        self.assertTrue(self.gateway.journal.has_pending())
        self.assertIn('未确认回到大世界', result.note)
        self.assertEqual(self.native.calls[-1], ('click', 'weekly_claim_result_confirm',
                                                runner.CLAIM_RESULT_CONFIRM_POINT))


@skipIf(tr is None, '需要 NumPy')
class WeeklySharedBudgetTests(_FakeGameCase):
    """重案回顾领奖接入 #435 共享精力预算：额度、本轮限制与核验扣费。"""

    def setUp(self):
        super().setUp()
        self.journal = ActionJournal(f'{self.folder.name}/pending.json')
        self.gateway = ActionGateway(self.task, self.journal)
        self.task.config['允许消耗精力领奖'] = True
        self._set_budget(120)

    def _set_budget(self, limit, reserve=0):
        self.task.config.update({reward_budget.ENABLED: True, reward_budget.ENERGY_LIMIT: limit,
                                 reward_budget.ENERGY_RESERVE: reserve})
        self.task.shared_budget = reward_budget.SharedBudget.start(self.task.config)
        self.shared = self.task.shared_budget.energy

    def _battle(self):
        def run_battle(*args, **kwargs):
            self.game.state = 'victory'
            return '战斗画面消失，已停止。共操作 3 次'
        return create_autospec(runner.combat.run_combat, side_effect=run_battle)

    def _reset_encounter(self):
        self.game.glow = (960, 300)
        self.game.prompt = False
        self.game.walked = 0.0
        self.game.during_walk_f = 0
        self.game.walking = False

    def _run_claim(self):
        with patch.object(runner.combat, 'run_combat', self._battle()):
            with acquire_window_lease() as lease:
                return self.module.run(self.task, lease, self.gateway)

    def test_quota_insufficient_stops_before_click_and_leaves_no_pending(self):
        self._set_budget(30, 0)
        result = self._run_claim()
        self.assertIs(result.status, ModuleStatus.UNCONFIRMED)
        self.assertIn('共享精力预算不允许本次领奖', result.note)
        self.assertIn('共享额度剩余 30，不足 60', result.note)
        self.assertEqual(self.game.claim_clicks, 0)
        self.assertEqual(self.game.state, 'panel')
        self.assertFalse(self.journal.has_pending())
        self.assertIsNone(self.shared.pending)
        self.assertEqual(self.shared.spent, 0)

    def test_partial_then_interruption_keeps_both_locks_for_following_training(self):
        self.game.energy = 240
        first = self._run_claim()
        self.assertIs(first.status, ModuleStatus.COMPLETED, first.note)
        self.assertEqual(self.shared.spent, 60)
        self.assertEqual(self.shared.remaining, 60)
        self.assertEqual(self.shared.balance, 180)
        self.assertIsNone(self.shared.pending)
        self.assertFalse(self.journal.has_pending())

        # 第二场已点击领取但面板不消失：不重试、不扫账，记录与共享预算同时保留待核。
        self._reset_encounter()
        self.game.claim_closes = False
        second = self._run_claim()
        self.assertIs(second.status, ModuleStatus.UNCERTAIN, second.note)
        self.assertEqual(self.game.claim_clicks, 2)
        self.assertEqual(self.shared.spent, 60)
        self.assertIsNotNone(self.shared.pending)
        self.assertTrue(self.journal.has_pending())
        self.assertEqual(self.journal.current.kind, 'weekly_review')
        self.assertTrue(self.journal.for_module('weekly_review').has_pending())

        # 后续训练检查账本时看到周本待核，不能把剩余额度当可消费，也不能补药加场。
        self.task.shared_budget.check_records(self.journal)
        self.assertTrue(self.shared.journal_locked)
        self.assertEqual(self.shared.available(balance=240, authorized=60), 0)
        self.assertIn('上笔消费未确认', self.shared.blocked(60, balance=240, authorized=60))

    def test_exact_deduction_uses_confirm_and_regen_uses_charge_receipt(self):
        self.game.energy = 106
        exact = self._run_claim()
        self.assertIs(exact.status, ModuleStatus.COMPLETED, exact.note)
        self.assertEqual(self.shared.balance, 46)
        self.assertEqual(self.shared.spent, 60)

        self.game.state = 'world'
        self.game.energy = 100
        self.game.claim_closes = True
        self._reset_encounter()
        # 面板读 100，结算后自然恢复 1 点应读 41：按固定费用到账回执，不保留估算余额。
        original_read = self._read

        def regen_read(task, frame, region):
            if frame.state == 'claim_return_detail' and tuple(region) == runner.DETAIL_ENERGY_REGION:
                return [SimpleNamespace(text='41/240', x=.90, y=.055)] if self.game.claim_clicks >= 2 else original_read(task, frame, region)
            return original_read(task, frame, region)
        with patch.object(runner, '_read', side_effect=regen_read):
            second = self._run_claim()
        self.assertIs(second.status, ModuleStatus.COMPLETED, second.note)
        self.assertEqual(self.shared.spent, 120)
        self.assertIsNone(self.shared.balance)
        self.assertIsNone(self.shared.pending)
        self.assertFalse(self.journal.has_pending())

    def test_focus_loss_before_claim_click_withdraws_receipt_and_energy_budget(self):
        """A5：登记回执后、发点击前失焦，撤回回执与共享预算占用，不锁死精力。"""
        from src.daily_flow.window_retry import INTERRUPTIONS

        self.game.energy = 120
        orig_check = self.native.check

        def lose_focus_before_click():
            if self.journal.has_pending():
                INTERRUPTIONS.blocked = '窗口失焦'
                raise RuntimeError('窗口失焦')
            return orig_check()

        self.native.check = lose_focus_before_click
        try:
            result = self._run_claim()
        finally:
            INTERRUPTIONS.clear()

        self.assertIs(result.status, ModuleStatus.UNCONFIRMED)
        self.assertIn('未发出点击', result.note)
        self.assertEqual(self.game.claim_clicks, 0)
        self.assertFalse(self.journal.has_pending())
        self.assertIsNone(self.shared.pending)
        self.assertFalse(self.task.shared_budget.locked)
        self.assertEqual((self.shared.spent, self.shared.remaining), (0, 120))
        self.task.shared_budget.check_records(self.journal)
        self.assertFalse(self.shared.journal_locked)

    def test_reserve_shortfall_on_detail_page_stops_before_battle(self):
        """A6：首场余额 80、预留 30 时，入场前在详情页复读余额直接停手，不白打一场。"""
        self.game.energy = 80
        self._set_budget(120, reserve=30)
        original_read = self._read

        def detail_energy_read(task, frame, region):
            if frame.state == 'detail' and tuple(region) == runner.DETAIL_ENERGY_REGION:
                return [SimpleNamespace(text=f'{self.game.energy}/{self.game.cap}', x=.90, y=.055)]
            return original_read(task, frame, region)

        battle = self._battle()
        with patch.object(runner, '_read', side_effect=detail_energy_read), \
                patch.object(runner.combat, 'run_combat', battle):
            with acquire_window_lease() as lease:
                result = self.module.run(self.task, lease, self.gateway)

        self.assertIs(result.status, ModuleStatus.SKIPPED_NO_WORK)
        self.assertIs(result.returned_home, True)
        self.assertEqual((result.actions, result.verified_actions), (0, 0))
        self.assertIn('余额 80 扣除 60 后低于预留 30', result.note)
        battle.assert_not_called()
        self.assertNotIn('weekly_enter', [c[1] for c in self.native.calls if c[0] == 'click'])
        self.assertEqual(self.game.state, 'world')
        self.assertEqual(self.shared.spent, 0)
        self.assertIsNone(self.shared.pending)
        self.assertFalse(self.journal.has_pending())

    def test_detail_budget_shortfall_followed_by_unknown_or_reconnect_does_not_enter(self):
        """A6 边界：首次读到余额不足预留后，后续帧读不到余额或恢复代次变化时绝不错误推进进本。"""
        for mode in ('unknown', 'reconnect'):
            with self.subTest(mode=mode):
                self.game.state = 'world'
                self.game.energy = 80
                self.native.calls.clear()
                self._set_budget(120, reserve=30)
                original_read = self._read
                energy_reads = [0]
                epoch = [0]

                def flaky_read(task, frame, region):
                    if frame.state == 'detail' and tuple(region) == runner.DETAIL_ENERGY_REGION:
                        energy_reads[0] += 1
                        if energy_reads[0] == 1:
                            return [SimpleNamespace(text='80/240', x=.90, y=.055)]
                        if mode == 'unknown':
                            return []
                        epoch[0] += 1
                        return [SimpleNamespace(text='80/240', x=.90, y=.055)]
                    return original_read(task, frame, region)

                battle = self._battle()
                with patch.object(runner, '_read', side_effect=flaky_read), \
                        patch.object(runner, 'recoveries', side_effect=lambda: epoch[0]), \
                        patch.object(runner.combat, 'run_combat', battle):
                    with acquire_window_lease() as lease:
                        result = self.module.run(self.task, lease, self.gateway)

                self.assertIs(result.status, ModuleStatus.FAILED)
                self.assertIs(result.returned_home, True)
                self.assertIn('复核详情页精力余额未确认', result.note)
                battle.assert_not_called()
                self.assertNotIn('weekly_enter', [c[1] for c in self.native.calls if c[0] == 'click'])
                self.assertEqual(self.shared.spent, 0)
                self.assertIsNone(self.shared.pending)
                self.assertFalse(self.journal.has_pending())

    def test_expected_remaining_mismatch_on_detail_page_stops_without_battle(self):
        """恢复核对本轮证据：详情页剩余次数与上一场领奖后不一致时，不开战直接退回大世界。"""
        for actual in (3, 1):
            with self.subTest(actual=actual):
                self.game.state = 'world'
                self.game.remaining = actual
                self.native.calls.clear()
                self.module.expected_remaining = 2
                battle = self._battle()
                with patch.object(runner.combat, 'run_combat', battle):
                    with acquire_window_lease() as lease:
                        result = self.module.run(self.task, lease, self.gateway)
                self.assertIs(result.status, ModuleStatus.FAILED)
                self.assertIs(result.returned_home, True)
                self.assertIn(f'{actual}/3', result.note)
                self.assertIn('2/3', result.note)
                battle.assert_not_called()
                self.assertNotIn('weekly_enter', [c[1] for c in self.native.calls if c[0] == 'click'])
                self.assertEqual(self.game.state, 'world')



    def test_panel_records_the_real_cap_and_confirms_overflow_energy(self):
        self.game.energy, self.game.cap = 420, 350
        with patch.object(self.journal, 'begin', wraps=self.journal.begin) as begin:
            result = self._run_claim()
        self.assertIs(result.status, ModuleStatus.COMPLETED, result.note)
        self.assertEqual(self.shared.balance, 360)
        self.assertIn('420/350', begin.call_args.args[0].expected_effect)

    def test_same_deduction_with_changed_cap_stays_pending(self):
        self.game.energy = 106
        result = self._run_with_detail_energy_after_claim(46, cap=350)
        self.assertIs(result.status, ModuleStatus.UNCERTAIN)
        self.assertEqual(self.game.claim_clicks, 1)
        self.assertTrue(self.journal.has_pending())
        self.assertEqual(self.shared.spent, 0)

    def _run_with_detail_energy_after_claim(self, observed, cap=240):
        """领奖后从难度详情页右上角读到的精力；None 表示这一帧读不到。"""
        original_read = self._read

        def fake_read(task, frame, region):
            if (frame.state == 'claim_return_detail' and tuple(region) == runner.DETAIL_ENERGY_REGION
                    and self.game.claim_clicks >= 1):
                if observed is None:
                    return []
                return [SimpleNamespace(text=f'{observed}/{cap}', x=.90, y=.055)]
            return original_read(task, frame, region)

        with patch.object(runner, '_read', side_effect=fake_read):
            return self._run_claim()

    def test_unreadable_panel_energy_writes_no_pending_and_never_clicks(self):
        self.game.energy = None
        result = self._run_claim()
        self.assertIs(result.status, ModuleStatus.UNCONFIRMED)
        self.assertIn('精力没读清', result.note)
        self.assertEqual(self.game.claim_clicks, 0)
        self.assertFalse(self.journal.has_pending())
        self.assertIsNone(self.shared.pending)
        self.assertEqual(self.shared.spent, 0)
        self.assertIsNone(self.shared.balance)

    def test_unreadable_panel_cost_writes_no_pending_and_never_clicks(self):
        self.game.cost = None
        result = self._run_claim()
        self.assertIs(result.status, ModuleStatus.UNCONFIRMED)
        self.assertIn('精力消耗读数为 None', result.note)
        self.assertEqual(self.game.claim_clicks, 0)
        self.assertFalse(self.journal.has_pending())
        self.assertIsNone(self.shared.pending)
        self.assertEqual(self.shared.spent, 0)
        self.assertIsNone(self.shared.balance)

    def test_claim_235_reads_175_before_esc_without_world_hud(self):
        self.game.energy = 235
        result = self._run_claim()
        self.assertIs(result.status, ModuleStatus.COMPLETED, result.note)
        self.assertEqual(self.shared.balance, 175)
        self.assertEqual(self.game.claim_clicks, 1)
        self.assertEqual(self.game.state, 'world')
        self.assertIn('周本详情页读到精力 175', result.note)

    def test_same_balance_on_wrong_dungeon_or_unstable_count_cannot_verify(self):
        for wrong_dungeon in (True, False):
            with self.subTest(wrong_dungeon=wrong_dungeon):
                self.setUp()
                original = runner.read_weekly_view
                remaining = 0

                def read_view(task, frame):
                    nonlocal remaining
                    view = original(task, frame)
                    if frame.state != 'claim_return_detail':
                        return view
                    remaining = 1 - remaining
                    other = next(name for name in wr.DUNGEONS if name != view.title)
                    return wr.WeeklyView(other if wrong_dungeon else view.title,
                                         1 if wrong_dungeon else remaining, view.limit)

                with patch.object(runner, 'read_weekly_view', side_effect=read_view):
                    result = self._run_claim()
                self.assertIs(result.status, ModuleStatus.UNCERTAIN, result.note)
                self.assertTrue(self.journal.has_pending())
                self.assertEqual(self.game.claim_clicks, 1)
                self.assertEqual(self.shared.spent, 0)
                self.assertNotIn(('esc',), self.native.calls)

    def test_return_to_world_reopens_only_the_same_detail_once(self):
        original = self.task.executor.next_frame

        def frame():
            current = original()
            if self.game.result_clicks and current.state == 'detail':
                current.state = 'claim_return_detail'
            return current

        self.task.next_frame = self.task.executor.next_frame = frame
        self.game.result_returns_detail = False
        with patch('src.daily_flow.mode_prompt.dialog_buttons', return_value=False):
            result = self._run_claim()
        self.assertIs(result.status, ModuleStatus.COMPLETED, result.note)
        self.assertTrue(result.returned_home)
        self.assertFalse(self.journal.has_pending())
        self.assertEqual((self.shared.spent, self.game.claim_clicks, self.game.result_clicks), (60, 1, 1))
        self.assertEqual(self.native.calls.count(('key', 'f2')), 2)
        clicks = [c[1] for c in self.native.calls if c[0] == 'click']
        self.assertEqual(clicks[clicks.index('weekly_claim_result_confirm')+1:], ['weekly_category', 'weekly_card'])

    def test_direct_world_popup_prevents_the_extra_f2_and_keeps_the_hold(self):
        self.game.result_returns_detail = False
        with patch('src.daily_flow.mode_prompt.dialog_buttons', return_value=True):
            result = self._run_claim()
        self.assertIs(result.status, ModuleStatus.UNCERTAIN, result.note)
        self.assertTrue(self.journal.has_pending() and self.shared.pending)
        self.assertEqual((self.game.claim_clicks, self.game.result_clicks, self.shared.spent), (1, 1, 0))
        self.assertEqual(self.native.calls.count(('key', 'f2')), 1)
        self.assertNotIn(('esc',), self.native.calls)

    def test_direct_world_without_readable_detail_keeps_the_charge_unconfirmed(self):
        self.game.result_returns_detail = False
        with patch('src.daily_flow.mode_prompt.dialog_buttons', return_value=False):
            result = self._run_claim()
        self.assertIs(result.status, ModuleStatus.UNCERTAIN, result.note)
        self.assertFalse(result.returned_home)
        self.assertTrue(self.journal.has_pending())
        self.assertEqual((self.shared.spent, self.game.claim_clicks), (0, 1))
        self.assertNotIn(('esc',), self.native.calls)

    def test_direct_world_review_with_only_first_card_skips_click_and_keeps_hold(self):
        """复查路径目标第二卡但始终只看到首卡时，绝不点击 weekly_card，保留待核验安全停手。"""
        base_read = self._read

        def custom_read(task, frame, region):
            if self.game.result_clicks and frame.state == 'cards':
                if tuple(region) == runner.CARDS_REGION:
                    return self._words(wr.DUNGEONS[0], '前往', '60')
                if tuple(region) == runner.CATEGORY_REGION:
                    return self._words('重案回顾')
            return base_read(task, frame, region)

        self.game.result_returns_detail = False
        with patch('src.daily_flow.mode_prompt.dialog_buttons', return_value=False), \
                patch.object(runner, '_read', side_effect=custom_read):
            result = self._run_claim()
        self.assertIs(result.status, ModuleStatus.UNCERTAIN, result.note)
        self.assertFalse(result.returned_home)
        self.assertTrue(self.journal.has_pending() and self.shared.pending)
        self.assertEqual((self.shared.spent, self.game.claim_clicks, self.game.result_clicks), (0, 1, 1))
        clicks = [c[1] for c in self.native.calls if c[0] == 'click']
        self.assertEqual(clicks[clicks.index('weekly_claim_result_confirm')+1:], ['weekly_category'])

    def test_direct_world_review_waits_for_second_card_before_clicking_detail(self):
        """复查路径先只看到首卡、等待恢复看到第二卡后再点击进入详情页完成核验。"""
        original = self.task.executor.next_frame
        base_read = self._read
        review_card_reads = [0]

        def frame():
            current = original()
            if self.game.result_clicks and current.state == 'detail':
                current.state = 'claim_return_detail'
            return current

        def custom_read(task, current, region):
            if self.game.result_clicks and current.state == 'cards':
                if tuple(region) == runner.CARDS_REGION:
                    review_card_reads[0] += 1
                    # 前 3 次读卡片区（包含 _classify 与 _visible_cards）只露出首卡，之后两卡恢复
                    if review_card_reads[0] <= 4:
                        return self._words(wr.DUNGEONS[0], '前往', '60')
                if tuple(region) == runner.CATEGORY_REGION:
                    return self._words('重案回顾')
            return base_read(task, current, region)

        self.task.next_frame = self.task.executor.next_frame = frame
        self.game.result_returns_detail = False
        with patch('src.daily_flow.mode_prompt.dialog_buttons', return_value=False), \
                patch.object(runner, '_read', side_effect=custom_read):
            result = self._run_claim()
        self.assertIs(result.status, ModuleStatus.COMPLETED, result.note)
        self.assertTrue(result.returned_home)
        self.assertFalse(self.journal.has_pending())
        self.assertEqual((self.shared.spent, self.game.claim_clicks, self.game.result_clicks), (60, 1, 1))
        self.assertGreater(review_card_reads[0], 4)
        clicks = [c[1] for c in self.native.calls if c[0] == 'click']
        self.assertEqual(clicks[clicks.index('weekly_claim_result_confirm')+1:], ['weekly_category', 'weekly_card'])

    def test_focus_lost_leaving_verified_detail_never_restarts_or_runs_follower(self):
        from src.daily_flow.window_retry import INTERRUPTIONS, blocked
        self.addCleanup(INTERRUPTIONS.clear)
        follower = SimpleNamespace(module_id='mail', title='邮件', order=99, evidence_level=EvidenceLevel.PC_TEST,
                                   run=Mock())
        self.task.wait_window_ready = Mock(return_value=True)

        def lost(guard):
            self.assertEqual(self.shared.spent, 60)
            self.assertFalse(self.gateway.journal.has_pending())
            raise blocked('窗口失焦')

        self.native.send_reward_esc = lost
        with patch.object(runner.combat, 'run_combat', self._battle()):
            report = DailyOrchestrator(self.task, [self.module, follower], self.gateway).run()
        self.assertTrue(report.round_stopped)
        self.assertFalse(report.pending)
        self.assertEqual((self.shared.spent, self.shared.pending, self.game.claim_clicks), (60, None, 1))
        self.assertEqual(report.verified_count, 1)
        self.assertEqual(report.modules[0].status, ModuleStatus.NOT_RETURNED)
        follower.run.assert_not_called()
        self.task.wait_window_ready.assert_not_called()
        self.task.recover_daily.assert_not_called()

    def test_confirmed_charge_stays_final_when_escape_never_works(self):
        self.game.claim_return_esc_works = False
        result = self._run_claim()
        self.assertIs(result.status, ModuleStatus.NOT_RETURNED)
        self.assertFalse(result.returned_home or self.journal.has_pending())
        self.assertEqual((self.shared.spent, self.shared.remaining, self.game.claim_clicks), (60, 60, 1))
        self.assertEqual(result.verified_actions, 1)

    def test_verified_claim_that_cannot_leave_is_not_repeated_and_the_daily_may_go_on(self):
        """领到了却退不回去：不重领、不重打。只读确认回到大世界就接着做，中途失过焦则照旧停。"""
        from src.daily_flow.window_retry import blocked
        self.addCleanup(INTERRUPTIONS.clear)
        for focus_lost, home, runs in ((False, 'home', 1), (False, None, 0), (True, 'home', 0)):
            with self.subTest(focus_lost=focus_lost, home=home):
                self.setUp()
                self.game.claim_return_esc_works = False
                self.task.recover_daily.return_value = home
                self.task.wait_window_ready = Mock(return_value=True)
                if focus_lost:
                    escape = self.native.send_reward_esc
                    self.native.send_reward_esc = lambda guard: (escape(guard), blocked('窗口失焦'))
                follower = SimpleNamespace(module_id='mail', title='邮件', order=99, evidence_level=EvidenceLevel.PC_TEST,
                                           run=Mock(return_value=ModuleResult('mail', ModuleStatus.COMPLETED, returned_home=True)))
                with patch.object(runner.combat, 'run_combat', self._battle()) as fight:
                    report = DailyOrchestrator(self.task, [self.module, follower], self.gateway).run()
                fight.assert_called_once()
                self.assertEqual((self.game.claim_clicks, self.shared.spent, report.verified_count), (1, 60, 1))
                self.assertEqual(follower.run.call_count, runs)
                self.assertEqual(self.task.recover_daily.call_count, int(not focus_lost))
                if not focus_lost:
                    self.assertNotIn('can_return', self.task.recover_daily.call_args.kwargs)

    def test_unreadable_detail_energy_after_claim_keeps_pending_without_retry(self):
        self.game.energy = 240
        result = self._run_with_detail_energy_after_claim(None)
        self.assertIs(result.status, ModuleStatus.UNCERTAIN, result.note)
        self.assertIn('未读到符合本次消耗', result.note)
        self.assertEqual(self.game.claim_clicks, 1)
        self.assertTrue(self.journal.has_pending())
        self.assertEqual(self.journal.current.kind, 'weekly_review')
        self.assertIsNotNone(self.shared.pending)
        self.assertEqual(self.shared.spent, 0)
        self.assertIsNone(self.shared.balance)

    def test_detail_energy_delta_zero_one_two_are_accepted_and_out_of_range_kept_uncertain(self):
        for index, (delta, accepted) in enumerate(((0, True), (1, True), (2, True),
                                                    (-1, False), (3, False), (10, False))):
            with self.subTest(delta=delta):
                self.game.state = 'world'
                self.game.energy = 106
                self.game.remaining = 2
                self.game.claim_clicks = 0
                self.game.glow = (960, 300)
                self.game.prompt = False
                self.game.walked = 0.0
                self.game.during_walk_f = 0
                self.game.walking = False
                self.journal = ActionJournal(f'{self.folder.name}/pending-delta-{index}.json')
                self.gateway = ActionGateway(self.task, self.journal)
                self._set_budget(120, 0)
                self.ledger = wr.WeeklyLedger(f'{self.folder.name}/weekly-delta-{index}.json')
                self.module = runner.WeeklyReviewModule(self.ledger)
                result = self._run_with_detail_energy_after_claim(46 + delta)
                if accepted:
                    self.assertIs(result.status, ModuleStatus.COMPLETED, result.note)
                    self.assertEqual(self.shared.spent, 60)
                    self.assertIsNone(self.shared.pending)
                    self.assertFalse(self.journal.has_pending())
                    if delta == 0:
                        self.assertEqual(self.shared.balance, 46)
                    else:
                        self.assertIsNone(self.shared.balance)
                else:
                    self.assertIs(result.status, ModuleStatus.UNCERTAIN, result.note)
                    self.assertIn('未读到符合本次消耗', result.note)
                    self.assertEqual(self.game.claim_clicks, 1)
                    self.assertTrue(self.journal.has_pending())
                    self.assertIsNotNone(self.shared.pending)
                    self.assertEqual(self.shared.spent, 0)
                    self.assertEqual(self.shared.remaining, 120)
                    self.assertIsNone(self.shared.balance)


@skipIf(tr is None, '需要 NumPy')
class FarGlowTests(TestCase):
    """站在场地边上时的小光点。照实机的大小和颜色画：蓝白的「∞」、过曝的白芯、竖光，背后是橙色的墙。"""

    def arena(self):
        import numpy as np
        frame = np.full((1080, 1920, 3), (48, 62, 118), np.uint8)
        frame[560:] = (52, 50, 62)
        frame[:, 700:704] = (120, 150, 240)     # 橙色灯柱
        return frame

    def light(self, frame, x, y, *, half=23, shaft=True, loops=True, core=True):
        import cv2
        import numpy as np
        glow = np.zeros(frame.shape[:2], np.float32)
        t = np.linspace(0, 2*np.pi, 200)
        if shaft:
            cv2.line(glow, (x, y-42), (x, y+34), .5, 3)
        if loops:
            pts = np.c_[np.cos(t), .95*np.sin(t)*np.cos(t)]*(half/(1+np.sin(t)**2))[:, None]+(x, y)
            cv2.polylines(glow, [pts.round().astype(np.int32)], True, .85, 3)
        if core:
            cv2.circle(glow, (x, y), max(5, half//3), 1., -1)
        near, wide = (cv2.GaussianBlur(glow, (0, 0), size)[..., None] for size in (1.2, 7))
        frame[:] = (frame+np.array((235, 205, 180))*near+np.array((230, 160, 120))*wide).clip(0, 255).astype(np.uint8)  # 游戏里的光是往上叠的
        return frame

    def test_small_light_is_found_at_every_window_size(self):
        import cv2
        for x in (90, 480, 1002, 1840):
            for half in (20, 23, 30):
                for width in (1920, 1280, 960):
                    with self.subTest(x=x, half=half, width=width):
                        frame = self.light(self.arena(), x, 531, half=half)
                        small = cv2.resize(frame, (width, width*9//16), interpolation=cv2.INTER_AREA)
                        point = runner._current_glow(cv2.resize(small, (1920, 1080), interpolation=cv2.INTER_LINEAR))
                        self.assertIsNotNone(point)
                        self.assertLessEqual(max(abs(point[0]-x), abs(point[1]-531)), 6)

    def test_other_bright_things_are_not_the_light(self):
        import cv2
        empty = self.arena()
        fire = self.arena()
        cv2.ellipse(fire, (900, 520), (30, 40), 0, 0, 360, (90, 170, 255), -1)
        gleam = self.arena()
        cv2.line(gleam, (860, 600), (960, 600), (250, 240, 235), 3)
        lamp = self.arena()
        cv2.circle(lamp, (900, 420), 18, (255, 250, 245), -1)
        smoke = self.arena()
        cv2.circle(smoke, (900, 420), 45, (120, 110, 112), -1)
        for name, frame in (('空场地', empty), ('火', fire), ('地上的反光', gleam), ('圆灯', lamp), ('烟', smoke),
                            ('只有环没有竖光', self.light(self.arena(), 900, 531, shaft=False)),
                            ('只有竖光', self.light(self.arena(), 900, 531, loops=False, core=False))):
            with self.subTest(name):
                self.assertIsNone(runner._far_glow(frame))


class _RoofFragmentedSkyCase(TestCase):
    """抬头找屋顶缺口：同一块高亮冷色天空不能被灯带切碎后误判消失。"""

    def setUp(self):
        try:
            import cv2  # noqa: F401
            import numpy as np  # noqa: F401
        except ModuleNotFoundError:
            self.skipTest('需要 OpenCV 和 NumPy')

    def test_cold_sky_fragments_bridged_by_bright_band_form_one_roof(self):
        """04:46 实机：两块天空各自低于 20000，合并后是约 540px 宽的同一缺口。"""
        import numpy as np

        frame = np.zeros((1080, 1920, 3), np.uint8)
        cold_sky = (180, 120, 100)  # BGR：满足蓝>红、蓝>绿且 40<V<190
        frame[280:390, 800:950] = cold_sky
        frame[280:390, 958:1108] = cold_sky
        point = runner._roof_point(frame)
        self.assertIsNotNone(point)
        self.assertLessEqual(abs(point[0] - 954), 8)
        self.assertLessEqual(abs(point[1] - 334), 8)

    def test_upper_roof_opening_wins_over_larger_lower_cool_light_shaft(self):
        """屋顶在上方；下方更大块的冷色光柱不应当抢走屋顶的中心。"""
        import numpy as np

        frame = np.zeros((1080, 1920, 3), np.uint8)
        cold_sky = (180, 120, 100)
        frame[5:120, 760:1160] = cold_sky    # 顶部缺口：46,000 px
        frame[300:560, 700:1250] = cold_sky  # 下方光柱：140,000 px
        point = runner._roof_point(frame)
        self.assertIsNotNone(point)
        self.assertLessEqual(abs(point[0] - 960), 8)
        self.assertLessEqual(abs(point[1] - 60), 8)

    def test_empty_ceiling_still_has_no_roof_candidate(self):
        import numpy as np

        self.assertIsNone(runner._roof_point(np.zeros((1080, 1920, 3), np.uint8)))


class _RealFrameGlowCase(TestCase):
    """真实战后帧回归：20:48 实机转镜采集，全分辨率无损保存。

    真光球（8帧）必须命中；同一场景的地砖反光、倒影、人物白发高光（5帧）
    必须返回 None。旧实现把这些假亮斑误报为光球，且把左缘的球心裁偏。
    """

    # 整帧实机截图不入库；本地回归把目录设到 tasks/<任务>/local 或其它不入库位置。
    FIXTURES = Path(os.environ.get('OK_SP_WEEKLY_GLOW_DIR') or Path(__file__).with_name('fixtures') / 'weekly_glow')
    EXPECTED = {
        '00': None, '02': (1474, 383), '03': (1078, 396), '04': (833, 396),
        '06': (279, 384), '11': None, '12': None, '13': None, '14': None,
        '20': (1873, 360), '21': (1512, 381), '22': (1237, 382), '23': (989, 393),
    }

    def setUp(self):
        try:
            import cv2  # noqa: F401
        except ModuleNotFoundError:
            self.skipTest('需要 OpenCV')
        if not self.FIXTURES.is_dir():
            self.skipTest('需要本地实机战后帧（整帧截图不入库，可用 OK_SP_WEEKLY_GLOW_DIR 指定）')

    def _frame(self, name):
        import cv2
        frame = cv2.imread(str(self.FIXTURES / f'{name}.webp'), cv2.IMREAD_COLOR)
        self.assertIsNotNone(frame, f'缺少真实图像夹具 {name}')
        self.assertEqual(frame.shape, (1080, 1920, 3))
        return frame

    def test_real_orb_frames_are_found_and_floor_or_hair_false_positives_are_rejected(self):
        for name, expected in self.EXPECTED.items():
            with self.subTest(frame=name):
                got = runner._glow_point(self._frame(name))
                if expected is None:
                    self.assertIsNone(got)
                else:
                    self.assertIsNotNone(got)
                    self.assertLessEqual(abs(got[0] - expected[0]), 3)
                    self.assertLessEqual(abs(got[1] - expected[1]), 3)

    def test_real_glow_line_cannot_override_missing_orb_candidate(self):
        """白发帧的_raw竖线检测仍有输出；没有通过几何门槛的候选时必须早退None。"""
        frame = self._frame('14')
        self.assertIsNotNone(runner._glow_line(frame))
        self.assertIsNone(runner._glow_point(frame))

    def test_centroid_of_orb_core_is_enough_without_line_refinement(self):
        """光球在边缘或近处时不一定有可用的竖线；仅凭已验收的大连通域也要对准。"""
        centroids = {
            '02': (1474, 383), '03': (1077, 396), '04': (834, 400), '06': (279, 384),
            '20': (1873, 360), '21': (1512, 381), '22': (1217, 394), '23': (980, 396),
        }
        with patch.object(runner, '_glow_line', return_value=None):
            for name, expected in centroids.items():
                with self.subTest(frame=name):
                    got = runner._glow_point(self._frame(name))
                    self.assertIsNotNone(got)
                    self.assertLessEqual(abs(got[0] - expected[0]), 3)
                    self.assertLessEqual(abs(got[1] - expected[1]), 3)

    def test_centered_live_glow_line_is_not_discarded_while_realigning(self):
        """04:31 实机：大光团暂未过 _glow_point 门槛，但中央竖线已在 (982,418)。"""
        with patch.object(runner, '_glow_point', return_value=None), \
                patch.object(runner, '_glow_line', return_value=(982, 418)):
            self.assertEqual(runner._current_glow(object()), (982, 418))
        # 偏轴时仍可供前进中暂停并按光转向；没有线则绝不产生方向。
        with patch.object(runner, '_glow_point', return_value=None), \
                patch.object(runner, '_glow_line', return_value=(1250, 410)):
            self.assertEqual(runner._current_glow(object()), (1250, 410))
        with patch.object(runner, '_glow_point', return_value=None), \
                patch.object(runner, '_glow_line', return_value=None):
            self.assertIsNone(runner._current_glow(object()))

    def test_an_unrelated_line_outside_the_orb_box_is_ignored(self):
        """不能像旧版一样只要竖线函数有值就无条件采信（例如把白发当球心）。"""
        centroids = {
            '02': (1474, 383), '03': (1077, 396), '04': (834, 400), '06': (279, 384),
            '20': (1873, 360), '21': (1512, 381), '22': (1217, 394), '23': (980, 396),
        }
        with patch.object(runner, '_glow_line', return_value=(678, 376)):
            for name in self.EXPECTED:
                with self.subTest(frame=name):
                    got = runner._glow_point(self._frame(name))
                    expected = centroids.get(name)
                    if expected is None:
                        self.assertIsNone(got)
                    else:
                        self.assertIsNotNone(got)
                        self.assertLessEqual(abs(got[0] - expected[0]), 3)
                        self.assertLessEqual(abs(got[1] - expected[1]), 3)


class _ClippedEdgeGlowCase(TestCase):
    """21:11 实机帧：右缘被裁切的大光球不能被严格阈值的尺寸门槛漏掉。

    严格掩膜下这颗近在眼前的光球只有 78x35 的低饱和亮核；若漏掉会让领奖流程
    无故转走视角。颜色阈值放宽的兜底必须仍拒绝同一轮扫描里没有光球的帧。
    """

    FIXTURES = Path(os.environ.get('OK_SP_WEEKLY_GLOW_EDGE_DIR') or Path(__file__).with_name('fixtures') / 'weekly_glow_edge')

    def setUp(self):
        try:
            import cv2  # noqa: F401
        except ModuleNotFoundError:
            self.skipTest('需要 OpenCV')
        if not self.FIXTURES.is_dir():
            self.skipTest('需要本地实机战后帧（整帧截图不入库，可用 OK_SP_WEEKLY_GLOW_EDGE_DIR 指定）')

    def _frame(self, name):
        import cv2
        frame = cv2.imread(str(self.FIXTURES / f'{name}.jpg'), cv2.IMREAD_COLOR)
        self.assertIsNotNone(frame)
        self.assertEqual(frame.shape, (1080, 1920, 3))
        return frame

    def test_clipped_right_edge_orb_is_found(self):
        got = runner._glow_point(self._frame('24'))
        self.assertIsNotNone(got)
        self.assertLessEqual(abs(got[0] - 1883), 3)
        self.assertLessEqual(abs(got[1] - 259), 3)

    def test_edge_fallback_still_rejects_empty_scene(self):
        for name in ('00', '13', '20'):
            with self.subTest(frame=name):
                self.assertIsNone(runner._glow_point(self._frame(name)))


if __name__ == '__main__':
    import unittest
    unittest.main()
