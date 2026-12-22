"""#149 统一失败提示：合成测试和离屏界面测试，不连接游戏。"""
import importlib.util
import json
import os
from pathlib import Path
import sys
import tempfile
from threading import Event
from types import ModuleType, SimpleNamespace as NS
import unittest
from unittest.mock import patch

import numpy as np

from src.daily_flow import activities
from src.daily_flow.actions import ActionGateway, WindowLeaseManager
from src.daily_flow.contracts import ActionPlan, EvidenceLevel, ModuleResult, ModuleStatus
from src.daily_flow.journal import ActionJournal, NoPendingJournal, PendingOperationError
from src.daily_flow.modules import coffee_reward
from src.daily_flow.orchestrator import DailyOrchestrator
from src.daily_flow.report import DailyReport, result_rows
from src.daily_flow.window_retry import INTERRUPTIONS, WindowTemporarilyBlocked, blocked, hard_stop

ROOT = Path(__file__).resolve().parents[1]
FORBIDDEN = ('清空日志', '清日志', '删除', '重装', '重新运行任务', '重跑')
SECRETS = {
    'windows': 'C:\\Users\\Some One (work)\\ok-sp\\configs\\x.json',
    'unix': '/home/someone/ok-sp/reports',
    'uid': 'UID：12345 6789',
    'digits': '700123456',
    'name': '昵称：夜航星',
    'token': 'token=abcDEF123456789',
    'mail': 'night.star@example.com',
    'ocr': '识别到：亲爱的玩家您好，本期活动奖励，请尽快领取附件',
    'long': '长文本' * 40,
}
LEAKS = ('Some One', 'work', 'someone', '12345', '6789', '700123456', '夜航星', 'abcDEF', 'night.star', 'example.com',
         '亲爱的', '本期活动', '请尽快', '长文本长文本')


def failure():
    from src.daily_flow import failure as module
    return module


def load_activity():
    """用替身 OK 导入真实 ActivityTask；info_set 与 OK 一样写入 info。"""
    class Base:
        def __init__(self):
            self.default_config, self.config_type, self.info, self.logs = {}, {}, {}, []

        def info_set(self, key, value):
            self.info[key] = value

        def log_info(self, text):
            self.logs.append(text)

        def log_warning(self, text, screenshot=False):
            self.logs.append(text)

    ok, kit = ModuleType('ok'), ModuleType('ok.ui.qt.kit')
    shown = []
    ok.BaseTask = Base
    ok.og = NS(my_app=NS(ready=NS(emit=lambda frame, view: shown.append(view))))
    kit.icon = lambda name: name
    modules = {'ok': ok, 'ok.ui.qt.kit': kit}
    with patch.dict(sys.modules, modules):
        spec = importlib.util.spec_from_file_location('test_failure_activity', ROOT / 'src/tasks/ActivityTask.py')
        module = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(module)
    return module, modules, shown


class TaskDisabledException(Exception):
    """与 OK 的同名异常一致：按类型名识别。"""


class CoffeeRunTests(unittest.TestCase):
    """真实 CoffeeTask.run → run_activity → claim_once；只替换画面识别、时钟和输入驱动。"""

    def setUp(self):
        INTERRUPTIONS.clear()
        self.addCleanup(INTERRUPTIONS.clear)
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.dir = Path(folder.name)
        self.journal = ActionJournal(self.dir / 'daily-pending.json', self.dir / 'estate-pending.txt')
        self.module, modules, self.shown = load_activity()
        self.enterContext(patch.dict(sys.modules, modules))
        self.enterContext(patch.object(self.module, 'ActionJournal', lambda: self.journal))
        self.enterContext(patch.object(self.module, 'acquire_window_lease', WindowLeaseManager().acquire))
        self.now = 0.
        self.enterContext(patch.object(activities, 'monotonic', lambda: self.now))
        self.enterContext(patch.object(activities, 'unique_hit', lambda *a: None))
        self.clicks, self.on_click, self.check = [], None, lambda: None

    def task(self, states, config=None, rewards=None):
        window = NS(hwnd=7, visible_monitors=[])
        test = self

        class Native:
            hwnd_window, target, size, point = window, 7, (1920, 1080), None

            def check(self):
                test.check()

            def click_client(self, key, point, guard):
                guard()
                if test.on_click:
                    test.on_click(key)
                self.point = point
                try:
                    guard()
                finally:
                    self.point = None
                test.clicks.append(key)

        stream = iter(states)

        class Player:
            last = {'page': 'unknown'}

            def step(self, frame, task, hit):
                Player.last = next(stream, Player.last)
                return dict(Player.last)

        task = self.module.CoffeeTask()
        task.player, task.templates = Player, ()
        native = Native()
        executor = NS(method=NS(hwnd_window=window), feature_set=NS(check_size=lambda f: True), _last_frame_time=0,
                      check_enabled=lambda **k: None, exit_event=Event(), interaction=NS(foreground_input=lambda: native))
        task.executor = executor

        def next_frame():
            executor._last_frame_time += 1
            return np.zeros((1080, 1920, 3), np.uint8)

        def sleep(seconds):
            self.now += seconds
        task.next_frame, task.sleep, task.ocr = next_frame, sleep, lambda **k: []
        task.config = {**task.default_config, **(config or {})}
        if rewards is not None:
            feed = iter(rewards)
            last = [None]

            def read(*args, **kwargs):
                last[0] = next(feed, last[0])
                return last[0]
            self.enterContext(patch.object(coffee_reward, 'read_reward', read))
        return task

    def go(self, task, error=None):
        if error:
            with self.assertRaises(error) as caught:
                task.run()
            self.error = caught.exception
        else:
            task.run()
        line = str(task.info['结果'])
        for word in FORBIDDEN:
            self.assertNotIn(word, line)
        return line

    BEANS = {'page': 'beans', 'click': (1506, 277), 'label': '冰块', 'cards': ('ice',)}
    RESULT = {'page': 'result', 'won': True, 'again': None, 'next': None, 'last': None, 'exit': None, 'layout': 'two'}
    READY = coffee_reward.Reward('ready', 260, 20, (1298, 988), 0)
    PAID = coffee_reward.Reward('paid', 240, 0, None, 20000)

    def paid_states(self):
        return [{'page': 'beans'}, self.RESULT]

    def test_focus_lost_shows_actual_rechecks_and_limit(self):
        def check():
            raise blocked('所选窗口不在前台，已停止输入。')
        self.check = check
        line = self.go(self.task([]))
        self.assertTrue(line.startswith('咖啡工坊 · 启动阶段｜窗口失焦：'), line)
        self.assertIn('窗口复核 3/3 次', line)
        self.assertIn('｜建议：把游戏窗口切回前台', line)
        self.assertEqual(self.clicks, [])

    def test_manual_takeover_keeps_the_original_exception(self):
        def check():
            raise hard_stop('按下 F10，停止本次前台操作')
        self.check = check
        line = self.go(self.task([]), RuntimeError)
        self.assertEqual(str(self.error), '按下 F10，停止本次前台操作')
        self.assertIn('｜手动接管：按下 F10', line)
        self.assertEqual(len(self.shown), 1)

    def test_takeover_is_read_from_the_signal_not_the_text(self):
        def check():
            raise hard_stop('连续多次尝试归位光标仍发生偏移，停止点击。')
        self.check = check
        self.assertIn('｜手动接管：连续多次尝试归位光标', self.go(self.task([]), RuntimeError))

    def test_a_stale_takeover_signal_is_not_reused(self):
        INTERRUPTIONS.hard_stop = '按下 F10，停止本次前台操作'

        def check():
            raise RuntimeError('WGC 截图目标已切换，停止本次前台操作')
        self.check = check
        self.assertIn('｜运行停止：WGC 截图目标已切换', self.go(self.task([]), RuntimeError))

    def test_a_recovered_focus_loss_is_not_blamed_for_a_later_failure(self):
        calls = [0]

        def check():
            calls[0] += 1
            if calls[0] == 1:
                raise blocked('所选窗口不在前台，已停止输入。')
        self.check = check
        line = self.go(self.task([{'page': 'beans'}]))
        self.assertIn('「咖啡豆与杯型」｜等待超时', line)
        self.assertIn('窗口遮挡复核（最近一次）：1/3 次', self.shown[0].detail)

    def test_focus_loss_outside_the_recheck_loop_does_not_invent_retries(self):
        calls = [0]

        def check():
            calls[0] += 1
            if calls[0] == 2:
                raise blocked('所选窗口不在前台，已停止输入。')
        self.check = check
        line = self.go(self.task([{'page': 'beans'}]), WindowTemporarilyBlocked)
        self.assertIn('｜窗口失焦：所选窗口不在前台，已停止输入｜', line)
        self.assertNotIn('窗口复核', line)

    def test_unrecognised_page_before_and_after_a_click(self):
        self.assertIn('· 启动阶段｜页面未识别：启动后未认出活动画面', self.go(self.task([])))
        self.now = 0.
        states = [self.BEANS] * 4 + [{'page': 'unknown'}]
        line = self.go(self.task(states))
        self.assertEqual(self.clicks, ['activity_beans'])
        self.assertIn('· 「冰块」之后｜页面未识别：', line)

    def test_conflict_before_a_click_never_claims_it_was_clicked(self):
        changed = {**self.BEANS, 'label': '牛奶'}
        line = self.go(self.task([self.BEANS, self.BEANS, changed]), RuntimeError)
        self.assertEqual(self.clicks, [])
        self.assertIn('· 启动阶段｜识别冲突：咖啡订单或选中状态变化，未点击', line)
        self.assertNotIn('冰块', line + self.shown[0].detail)

    def test_waiting_and_total_timeouts(self):
        self.assertIn('· 「咖啡豆与杯型」｜等待超时：画面在时限内没有变化', self.go(self.task([{'page': 'beans'}])))
        self.now = 0.
        line = self.go(self.task([{'page': 'beans'}], {'总超时（秒）': 10}), RuntimeError)
        self.assertIn('｜等待超时：达到总超时｜建议：在高级设置调大', line)

    def test_unconfirmed_reward_is_not_submitted(self):
        line = self.go(self.task(self.paid_states(), {'领取次数': 2}, [None]))
        self.assertIn('｜未提交：领奖按钮、价格或行程未确认，本笔未提交，已核验领取 0/2', line)
        self.assertEqual(self.clicks, [])
        self.assertFalse(self.journal.coffee_reward().has_pending())

    def test_submitted_but_not_seen_arriving(self):
        line = self.go(self.task(self.paid_states(), {'领取次数': 1}, [self.READY]), RuntimeError)
        self.assertEqual(self.clicks, ['coffee_claim'])
        self.assertIn('· 结算领奖｜已提交待核验：领奖已点击，未核验到账画面', line)
        self.assertIn('「待核验记录」', line)
        self.assertTrue(self.journal.coffee_reward().has_pending())
        self.assertEqual(self.shown, [])  # #143 的提示直达该笔，不重复弹窗

    def test_claim_interrupted_before_the_click_is_unclear_not_submitted(self):
        def on_click(key):
            raise blocked('点击位置被遮挡，未点击。')
        self.on_click = on_click
        line = self.go(self.task(self.paid_states(), {'领取次数': 1}, [self.READY]), RuntimeError)
        self.assertEqual(self.clicks, [])
        self.assertIn('｜提交结果不明：领奖过程中断，无法确认是否已点击', line)
        self.assertNotIn('已提交', line)
        self.assertIn('先在游戏内核对，再到主界面左侧「待核验记录」处理这一笔，核对前不要重复领取', line)

    def test_record_kept_by_a_failed_journal_write_is_still_reported(self):
        def on_click(key):
            self.enterContext(patch.object(ActionJournal, 'mark_uncertain', side_effect=OSError('C:\\Users\\someone')))
            raise RuntimeError('坐标不一致')
        self.on_click = on_click
        line = self.go(self.task(self.paid_states(), {'领取次数': 1}, [self.READY]), OSError)
        self.assertIn('｜提交结果不明：', line)
        self.assertNotIn('someone', line)

    def test_verified_and_free_finish_need_no_window(self):
        line = self.go(self.task(self.paid_states(), {'领取次数': 1}, [self.READY] * 3 + [self.PAID]))
        self.assertIn('· 本轮结束｜已核验：领奖到账画面已核验，共消耗 20 点空闲行程（已核验 1/1 次）｜建议：无需操作', line)
        self.now = 0.
        self.assertIn('｜已结束：到达结算页，未领奖', self.go(self.task(self.paid_states())))
        self.assertEqual(self.shown, [])

    def test_existing_record_blocks_and_points_to_the_manager(self):
        self.journal.coffee_reward().begin(ActionPlan('coffee', 'coffee_reward', 'result', 'coffee_claim', '行程',
                                                      mutating=True))
        line = self.go(self.task([], {'领取次数': 1}), PendingOperationError)
        self.assertIn('daily-pending-coffee.json', str(self.error))  # #143 靠原文定位，不改写
        self.assertIn('· 启动阶段｜未提交：已有操作尚未核验', line)
        self.assertIn('「待核验记录」', line)
        self.assertNotIn(str(self.dir), line)

    def test_unknown_error_stays_unknown(self):
        def check():
            raise RuntimeError('识别到 夜航星 ' + SECRETS['windows'])
        self.check = check
        line = self.go(self.task([]), RuntimeError)
        self.assertIn('｜原因未确定：没有可识别的原因（RuntimeError）', line)
        self.assertNotIn('夜航星', line)

    def test_user_stop_shows_a_line_without_a_window(self):
        def check():
            raise TaskDisabledException()
        self.check = check
        self.assertIn('｜手动接管：任务已手动停止', self.go(self.task([]), TaskDisabledException))
        self.assertEqual(self.shown, [])

    def test_display_failure_never_replaces_the_result(self):
        with patch.object(self.module, 'coffee_result', side_effect=ValueError('bad')):
            self.task([]).run()

            def check():
                raise hard_stop('按下 F10，停止本次前台操作')
            self.check = check
            with self.assertRaisesRegex(RuntimeError, 'F10'):
                self.task([]).run()

    def test_every_route_is_redacted(self):
        for name, secret in SECRETS.items():
            for outcome in (f'未知提示 {secret}', RuntimeError(secret), OSError(secret)):
                with self.subTest(name, outcome=type(outcome).__name__):
                    task = self.task([])
                    task.info.update({'当前操作': secret, '已核验领取': secret})
                    self.shown.clear()
                    task.show_outcome(outcome)
                    routes = [*map(str, task.logs), task.info['结果'], *map(repr, self.shown)]
                    self.assertEqual(len(self.shown), 1)
                    for leak in LEAKS:
                        self.assertNotIn(leak, ''.join(routes))


class Step:
    def __init__(self, module_id, title, order, *results):
        self.module_id, self.title, self.config_key, self.order = module_id, title, title, order
        self.evidence_level, self.results = EvidenceLevel.LIVE_VERIFIED, list(results)

    def run(self, task, lease, gateway):
        result = self.results.pop(0) if self.results else ModuleStatus.COMPLETED
        if callable(result) and not isinstance(result, type):
            result = result(gateway)
        if isinstance(result, BaseException):
            raise result
        if isinstance(result, ModuleResult):
            return result
        return ModuleResult(self.module_id, result, self.title, self.evidence_level, 1, 1, returned_home=True)


def outcome(status, note, title='邮件', **fields):
    return ModuleResult('mail', status, title, EvidenceLevel.LIVE_VERIFIED, note=note, returned_home=True, **fields)


class DailyTests(unittest.TestCase):
    """真实编排器跑模拟失败序列。"""

    def setUp(self):
        INTERRUPTIONS.clear()
        self.addCleanup(INTERRUPTIONS.clear)

    def run_daily(self, *results, journal=None, ready=True, timeout=0, clock=lambda: 0.):
        task = NS(wait_window_ready=lambda lease, gateway: ready)
        steps = [Step('mail', '邮件', 30, *results), Step('roam', '城中漫游/足迹', 40)]
        gateway = ActionGateway(task, journal or NoPendingJournal())
        return DailyOrchestrator(task, steps, gateway, config={'自动执行授权': True, '总超时（秒）': timeout},
                                 lease_manager=WindowLeaseManager(), clock=clock).run()

    def view(self, report):
        view = report.to_observation()
        for word in FORBIDDEN:
            self.assertNotIn(word, view.headline + view.detail)
        return view

    @staticmethod
    def popup(gateway):
        return blocked('所选窗口不在前台，已停止输入。')

    def test_focus_lost_until_the_resume_limit(self):
        view = self.view(self.run_daily(*[self.popup] * 3))
        self.assertTrue(view.headline.startswith('一键日常 · 邮件｜窗口失焦：'), view.headline)
        self.assertIn('窗口恢复后继续 2/2 次', view.headline)
        self.assertEqual(view.note.count('被打断（'), 1)  # 两次打断合并成一条
        self.assertIn('首次原因：所选窗口不在前台', view.note)

    def test_merged_interruptions_keep_the_first_cause_and_the_last_count(self):
        def covered(gateway):
            return blocked('目标被遮挡，停止点击。')
        view = self.view(self.run_daily(self.popup, covered, ModuleStatus.COMPLETED))
        self.assertIn('「邮件」被打断（首次原因：所选窗口不在前台，已停止输入。），窗口恢复后继续 2/2 次。', view.note)
        self.assertNotIn('目标被遮挡', view.note)
        self.assertIn('首次原因：窗口失焦：所选窗口不在前台', view.detail)

    def test_window_not_back_in_time(self):
        view = self.view(self.run_daily(self.popup, ready=False))
        self.assertIn('｜窗口失焦：窗口被打断后，在等待时限内没有恢复', view.headline)
        self.assertNotIn('继续 1/2', view.headline)  # 没有真正重进，不写成重试过

    def test_resumed_then_verified_keeps_first_cause_and_final_result(self):
        view = self.view(self.run_daily(self.popup, ModuleStatus.COMPLETED))
        self.assertIn('｜已核验：', view.headline)
        self.assertIn('首次原因：窗口失焦：所选窗口不在前台', view.detail)
        self.assertIn('次数：窗口恢复后继续 1/2 次', view.detail)

    def test_takeover(self):
        view = self.view(self.run_daily(lambda g: hard_stop('按下 F10，停止本次前台操作')))
        self.assertIn('一键日常 · 邮件｜手动接管：按下 F10', view.headline)

    def test_recognition_states(self):
        cases = [('未取得连续一致的页面证据，本项已停止', '页面未识别'), ('提交前复读与已确认页面不一致 3 次，未发送，本项已停止', '识别冲突'),
                 ('总超时，本项已停止', '等待超时'),
                 ('未确认稳定主界面或主菜单的城中动向入口（起始页未知；读取 8 帧，只读复核 3 轮），未发送输入。', '页面未识别'),
                 ('领取阶段停止：用户接管或手动停止；最后确认页：纪事页；预期：提交前确认可领取按钮；未发出领取，本项已停止', '手动接管')]
        for note, kind in cases:
            with self.subTest(note):
                self.assertIn(f'｜{kind}：', self.view(self.run_daily(outcome(ModuleStatus.FAILED, note))).headline)
        self.assertIn('邮件（领取）', self.view(self.run_daily(outcome(ModuleStatus.FAILED, cases[-1][0]))).headline)

    def test_program_errors_are_named_by_type_only(self):
        view = self.view(self.run_daily(KeyError('夜航星')))
        self.assertIn('｜原因未确定：运行异常（KeyError）', view.headline)
        view = self.view(self.run_daily(RuntimeError('动作前页面或目标变化，本次未发送。')))
        self.assertIn('｜识别冲突：动作前页面或目标变化，本次未发送', view.headline)
        view = self.view(self.run_daily(outcome(ModuleStatus.FAILED, 'RuntimeError，本项已停止')))
        self.assertIn('｜原因未确定：', view.headline)
        view = self.view(self.run_daily(outcome(ModuleStatus.FAILED, '')))
        self.assertIn('｜原因未确定：没有给出原因', view.headline)
        view = self.view(self.run_daily(outcome(ModuleStatus.FAILED, '某种新的说明')))
        self.assertIn('｜运行停止：某种新的说明', view.headline)

    def test_uncertain_claims_only_say_submitted_with_evidence(self):
        def text(note, **fields):
            return self.view(self.run_daily(outcome(ModuleStatus.UNCERTAIN, note, **fields))).headline
        self.assertIn('｜已提交待核验：', text('领取后复核阶段停止：x；已发出领取，结果未核验，保留待核验记录，领取结果不明，未重试'))
        self.assertIn('｜已提交待核验：', text('漫游领取后复核 44 帧未确认到账（x），领取结果不明，未重试'))
        # 历练在点击之前就把回执记为已提交，动作数不能当作已发出的证据。
        for line in (text('历练领取结果不明，未重试', actions=1), text('未取得连续一致的页面证据，领取结果不明，未重试')):
            self.assertIn('｜提交结果不明：', line)
            self.assertNotIn('已提交', line)
        line = text('领取阶段停止：x；未发送领取，保留待核验记录，领取结果不明，未重试')
        self.assertIn('｜未提交：领取没有发出', line)
        self.assertIn('「待核验记录」', line)

    def journal(self):
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        return ActionJournal(Path(folder.name) / 'daily-pending.json', Path(folder.name) / 'estate-pending.txt')

    def test_record_from_an_earlier_round_links_to_that_record(self):
        journal = self.journal()
        journal.begin(ActionPlan('mail', 'mail_all', 'MAIL', 'mail_all', '领取', mutating=True))
        view = self.view(self.run_daily(journal=journal))
        self.assertIn('一键日常 · 开始前｜未提交：上轮操作尚未核验', view.headline)
        self.assertEqual(view.record, 'daily-pending.json')
        self.assertNotIn(str(journal.path.parent), repr(view))

    def test_record_left_mid_round_takes_priority_over_an_earlier_failure(self):
        journal = self.journal()

        def leave(gateway):
            journal.begin(ActionPlan('mail', 'mail_all', 'MAIL', 'mail_all', '领取', mutating=True))
            return outcome(ModuleStatus.FAILED, '未确认返回主界面。')
        view = self.view(self.run_daily(leave, journal=journal))
        self.assertIn('｜未提交：已有操作尚未核验，本项没有执行', view.headline)
        self.assertEqual(view.record, 'daily-pending.json')
        self.assertIn('页面未识别：未确认返回主界面', dict(view.hints)['邮件'])

    def test_total_timeout_and_grouped_details(self):
        times = iter([0., 0., 700.])
        view = self.view(self.run_daily(timeout=600, clock=lambda: next(times, 700.)))
        self.assertIn('一键日常 · 城中漫游/足迹｜等待超时：整轮达到总超时，本项未开始｜建议：在高级设置调大', view.headline)

    def test_all_verified(self):
        view = self.view(self.run_daily())
        self.assertEqual(view.headline, '一键日常 · 本轮结束｜已核验：已核验 2 项，无可领或冷却中 0 项｜建议：无需操作')
        self.assertEqual(view.hints, ())

    def test_every_route_is_redacted_and_files_keep_their_format(self):
        for name, secret in SECRETS.items():
            for note in (f'未完成 {secret}', f'ValueError: {secret}', f'未完成；{secret}'):
                with self.subTest(name, note=note[:12]), tempfile.TemporaryDirectory() as folder:
                    report = self.run_daily(outcome(ModuleStatus.FAILED, note, title='邮件'))
                    report.notes.append(note)
                    view = report.to_observation()
                    path = report.save(folder)
                    saved = path.read_text(encoding='utf8')
                    routes = repr(view) + repr(result_rows(report)) + view.report() + saved
                    for leak in LEAKS:
                        self.assertNotIn(leak, routes)
                    data, raw = json.loads(saved), report.as_dict()
                    self.assertEqual(list(data), list(raw))
                    self.assertEqual([list(m) for m in data['modules']], [list(m) for m in raw['modules']])
                    self.assertEqual(data['modules'][0]['status'], 'failed')


# (来源文件, 源码中的原文片段, 实际文字, 状态)。原文变化时这里先失败，不会悄悄变成「原因未确定」。
SITES = [
    ('activities.py', '未确认活动画面，停止操作', None, 'UNRECOGNIZED'),
    ('activities.py', '后界面未变化，已停止', '「冰块」后界面未变化，已停止', 'TIMEOUT'),
    ('activities.py', '等待活动状态变化超时', None, 'TIMEOUT'),
    ('activities.py', '操作目标超出已确认区域', None, 'CONFLICT'),
    ('activities.py', '结算位置不明确', None, 'CONFLICT'),
    ('activities.py', '重试按钮超出已验证区域', None, 'CONFLICT'),
    ('activities.py', '结算按钮未确认', None, 'CONFLICT'),
    ('activities.py', '下一关按钮超出结算底栏', None, 'CONFLICT'),
    ('activities.py', '下一关附近有其他提示，未点击', None, 'CONFLICT'),
    ('activities.py', '咖啡按键与制作阶段不匹配', None, 'CONFLICT'),
    ('activities.py', '按键与活动不匹配', None, 'CONFLICT'),
    ('activities.py', '咖啡机入口未变化，已停止', None, 'STOPPED'),
    ('activities.py', '当前停在结算页，不重复提交', None, 'NOT_SUBMITTED'),
    ('activities.py', '未确认咖啡到账后的结算页，停止续局', None, 'UNRECOGNIZED'),
    ('activities.py', '，未确认重新挑战，停止', '已核验领取 1/3，未确认重新挑战，停止', 'UNRECOGNIZED'),
    ('activities.py', '领取次数须为 0 到 10 的整数', None, 'NOT_SUBMITTED'),
    ('activities.py', '末关额外次数须为 0 到 30 的整数', None, 'NOT_SUBMITTED'),
    ('activities.py', '旧版其他营业模式的领奖设置未迁移；请先把领取次数设为 0', None, 'NOT_SUBMITTED'),
    ('activities.py', '领取次数已变更，停止本轮', None, 'STOPPED'),
    ('activities.py', '缺少活动识别模板，请完整解压或修复安装后重启助手。', None, 'STOPPED'),
    ('activities.py', '咖啡结算或结束提示已变化，停止点击', None, 'CONFLICT'),
    ('activities.py', '需要受支持的16:9尺寸，窗口重连后请重启任务。',
     '活动截图 1600×900，客户区 (1, 2)。需要受支持的16:9尺寸，窗口重连后请重启任务。', 'STOPPED'),
    ('modules/activity_nav.py', '后未确认下一步，已停止导航', '城中动向后未确认下一步，已停止导航', 'TIMEOUT'),
    ('modules/activity_nav.py', '活动导航模板不完整，请从活动现场启动', None, 'STOPPED'),
    ('modules/activity_nav.py', '未找到活动交互提示，已停止前进', None, 'UNRECOGNIZED'),
    ('modules/activity_nav.py', '活动导航按钮位置异常', None, 'CONFLICT'),
    ('modules/coffee_nav.py', '，已停止以免来回横移', '纠偏后咖啡柜台越过正前方（1→2），已停止以免来回横移', 'STOPPED'),
    ('modules/coffee_nav.py', '纠偏后咖啡柜台偏差增大', '纠偏后咖啡柜台偏差增大（1→2），已停止', 'STOPPED'),
    ('modules/coffee_nav.py', '次无进展', '纠偏连续 3 次无进展（1→2），已停止', 'STOPPED'),
    ('modules/coffee_nav.py', '咖啡柜台纠偏已达', '咖啡柜台纠偏已达 12 次，仍未对正，已停止', 'STOPPED'),
    ('modules/coffee_nav.py', '咖啡柜台纠偏超过', '咖啡柜台纠偏超过 20 秒，仍未对正，已停止', 'TIMEOUT'),
    ('modules/coffee.py', '已关闭下一关或调整领奖设置，停止自动连关', None, 'STOPPED'),
    ('modules/coffee.py', '未确认本关通关，不自动进入下一关', None, 'UNRECOGNIZED'),
    ('modules/coffee.py', '已到末关「理论与实践」结算，未领奖', None, 'FINISHED'),
    ('modules/coffee.py', '，成绩未确认', '已到末关「理论与实践」结算，未领奖，成绩未确认', 'FINISHED'),
    ('modules/coffee.py', '当前订单已超时，停止配料', None, 'TIMEOUT'),
    ('modules/coffee_business.py', '未发现已解锁且未通关的关卡，停止营业', None, 'FINISHED'),
    ('modules/coffee_business.py', '未确认「理论与实践」已解锁', None, 'UNRECOGNIZED'),
    ('modules/coffee_reward.py', '咖啡工坊领奖记录缺失，未提交', None, 'NOT_SUBMITTED'),
    ('key_runtime.py', '活动已暂停，停止按键', None, 'TAKEOVER'),
    ('key_runtime.py', '助手正在退出，已停止活动按键', None, 'STOPPED'),
    ('frame_gate.py', '重复画面对象，停止读取。', None, 'STOPPED'),
    ('actions.py', '动作超时，未发送。', None, 'TIMEOUT'),
    ('actions.py', '超过总超时，禁止新的输入。', None, 'TIMEOUT'),
    ('modules/reward_cycle.py', '预期页面状态变化，与提交前确认不一致', None, 'CONFLICT'),
    ('modules/reward_cycle.py', '缺少唯一目标', None, 'CONFLICT'),
    ('modules/reward_cycle.py', '持续未识别页面', None, 'UNRECOGNIZED'),
    ('modules/pc_cycle.py', 'Esc 后未确认离开原页', 'Esc 后未确认离开原页（已补按 2 次）', 'UNRECOGNIZED'),
    ('modules/pc_cycle.py', '菜单入口未匹配，未点击', None, 'UNRECOGNIZED'),
    ('modules/detective.py', '窗口失焦或被遮挡', None, 'FOCUS'),
    ('estate_runner.py', '点击前复读超时（超过本步时限），本次未发送。', None, 'TIMEOUT'),
    ('estate_runner.py', '点击前地产状态已变化，本次未点击。', None, 'CONFLICT'),
    ('../estate_live.py', '检测到手动按键，停止活动输入', None, 'TAKEOVER'),
    ('../estate_live.py', '等待游戏窗口切换到前台超时，未发送输入。', None, 'FOCUS'),
    ('../estate_live.py', '窗口、进程或客户区发生变化，已停止输入。', None, 'STOPPED'),
]


class ClassificationTests(unittest.TestCase):
    def test_known_messages_still_exist_and_keep_their_state(self):
        module = failure()
        for path, fragment, text, kind in SITES:
            with self.subTest(fragment):
                self.assertIn(fragment, (ROOT / 'src/daily_flow' / path).read_text(encoding='utf8'))
                found = module.known_cause(text or fragment)
                self.assertIsNotNone(found)
                self.assertIs(found.kind, module.Kind[kind])
                self.assertNotIn('{', found.reason + found.retries)

    def test_similar_text_is_not_guessed(self):
        for text in ('', '窗口失焦测试', '也许等待超时', '玩家说：总超时了', '已核验领取 很多'):
            self.assertIsNone(failure().known_cause(text), text)

    def test_useful_text_survives_redaction(self):
        for text in ('存在记录 daily-pending-coffee.json，时间 2026-12-20T09:15:42+08:00', '城中漫游/足迹 未完成',
                     '独立新帧复核 3/12 次；已核验 1/3 场', '未识别到稳定的下一位箭头，未点击', '未识别到 下一位箭头',
                     'daily-pending-blocked-20261220091542-ab12cd34.json'):
            self.assertEqual(failure().redact(text), text)

    def test_a_record_name_does_not_shield_its_folder(self):
        self.assertNotIn('someone', failure().redact('待核文件=C:\\Users\\someone\\configs\\daily-pending.json'))
        self.assertNotIn('someone', failure().redact('待核文件=/home/someone/configs/daily-pending.json'))


@unittest.skipUnless(importlib.util.find_spec('PySide6'), '离屏界面测试需要 PySide6（Windows 运行环境自带）')
class WindowTests(unittest.TestCase):
    def setUp(self):
        os.environ.setdefault('QT_QPA_PLATFORM', 'offscreen')
        from PySide6.QtWidgets import QApplication
        from src import overview
        self.app, self.overview = QApplication.instance() or QApplication([]), overview
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.journal = ActionJournal(Path(folder.name) / 'daily-pending.json', Path(folder.name) / 'estate-pending.txt')

    def show(self, result, width=700, height=500, points=None):
        view = self.overview.Overview()
        self.addCleanup(view.deleteLater)
        view.pending_journal = self.journal
        if points:
            font = view.font()
            font.setPointSize(points)
            view.setFont(font)
        view.resize(width, height)
        view.show_observation(result)
        view.show()
        self.app.processEvents()
        return view

    def click(self, view, text):
        """对链接文字发送真实的视口鼠标事件。"""
        from PySide6.QtCore import QEvent, QPointF, Qt
        from PySide6.QtGui import QMouseEvent
        from PySide6.QtWidgets import QApplication
        cursor = view.document().find(text)
        self.assertFalse(cursor.isNull(), text)
        rect = view.cursorRect(cursor)
        point = QPointF(rect.x() - 6, rect.center().y())
        for kind in (QEvent.Type.MouseButtonPress, QEvent.Type.MouseButtonRelease):
            buttons = Qt.MouseButton.LeftButton if kind == QEvent.Type.MouseButtonPress else Qt.MouseButton.NoButton
            QApplication.sendEvent(view.viewport(), QMouseEvent(
                kind, point, QPointF(view.viewport().mapToGlobal(point.toPoint())), Qt.MouseButton.LeftButton, buttons,
                Qt.KeyboardModifier.NoModifier))

    def coffee(self, outcome='「冰块」后未确认活动画面，已停止', **fields):
        module = failure()
        return module.activity_view(module.coffee_result(outcome, {'已核验领取': '1/3'}, **fields))

    def daily(self):
        report = DailyReport.create()
        report.modules += [
            outcome(ModuleStatus.FAILED, '未确认返回主界面。'),
            *[ModuleResult(str(i), ModuleStatus.PENDING, name, note='前序步骤停止，未执行。')
              for i, name in enumerate(('城中漫游/足迹', '侦探行令'))]]
        return report.finish('not_returned').to_observation()

    def test_expand_and_copy(self):
        from PySide6.QtWidgets import QApplication
        for result in (self.coffee(), self.daily()):
            with self.subTest(result.page):
                view = self.show(result)
                self.assertIn(result.headline, view.toPlainText())
                self.assertNotIn('首次原因', view.toPlainText())
                last = result.detail.split('\n')[-1]
                self.assertNotIn('停在：', view.toPlainText())
                self.click(view, '展开详情')
                self.assertIn('停在：', view.toPlainText())
                self.assertIn(last, view.toPlainText())
                self.click(view, '复制诊断')
                self.assertEqual(QApplication.clipboard().text(), result.headline + '\n\n' + result.detail)
                self.assertIn('已复制', view.toPlainText())
                self.click(view, '收起详情')
                self.assertNotIn('停在：', view.toPlainText())

    def test_repeated_not_started_items_are_merged(self):
        text = self.show(self.daily()).toPlainText()
        self.assertIn('未开始（2 项）', text)
        self.assertEqual(text.count('前序步骤停止，未执行。'), 1)

    def test_narrow_windows_and_large_fonts_keep_the_first_line_readable(self):
        for result in (self.coffee(), self.daily()):
            for width, points in ((260, None), (320, 20), (700, 28)):
                with self.subTest(result.page, width=width, points=points):
                    view = self.show(result, width, 420, points)
                    self.click(view, '展开详情')
                    self.assertEqual(view.horizontalScrollBar().maximum(), 0)
                    self.assertLessEqual(view.document().idealWidth(), view.viewport().width() + 1)
                    cursor = view.document().find('建议：')
                    self.assertFalse(cursor.isNull())
                    self.assertLess(view.cursorRect(cursor).bottom(), view.viewport().height())

    def test_kept_record_links_straight_to_that_record(self):
        self.journal.coffee_reward().begin(ActionPlan('coffee', 'coffee_reward', 'result', 'coffee_claim', '行程',
                                                      mutating=True))
        module = failure()
        error = RuntimeError(module.COFFEE_KEPT)
        error.__cause__ = RuntimeError(module.COFFEE_WAITED)
        view = self.show(self.coffee(error))
        self.assertIn(self.overview.PENDING_LINK + '#daily-pending-coffee.json', view.toHtml())
        opened = []
        view.open_pending_manager = lambda *a: opened.append(a)
        self.click(view, 'coffee:coffee_reward')
        self.assertEqual(opened, [(None, None, 'daily-pending-coffee.json')])

    @unittest.skipUnless(importlib.util.find_spec('ok'), '需要 ok-script 才能导入 src.preview')
    def test_result_window_reuses_the_preview_dialog_without_taking_focus(self):
        from PySide6.QtCore import Qt
        from PySide6.QtWidgets import QWidget
        stub = ModuleType('ok.ui.qt.debug.diagnosis_page')
        stub.ScreenshotView = QWidget
        with patch.dict(sys.modules, {'ok.ui.qt.debug.diagnosis_page': stub}):
            sys.modules.pop('src.preview', None)
            from src import preview
        self.addCleanup(sys.modules.pop, 'src.preview', None)
        window = QWidget()
        self.addCleanup(window.deleteLater)
        shown = preview.Preview(Event())
        shown.window = window
        for result, title, quiet in ((self.coffee(), '咖啡工坊 · 执行结果', True), (self.daily(), '日常总览 · 一键日常', False)):
            shown.show_result(None, result)
            self.assertEqual(shown.dialog.windowTitle(), title)
            self.assertEqual(shown.dialog.testAttribute(Qt.WidgetAttribute.WA_ShowWithoutActivating), quiet)
            self.assertIn(result.headline, shown.dialog.findChild(self.overview.Overview).toPlainText())
        shown.dialog.close()

    def test_no_record_no_link(self):
        self.assertNotIn(self.overview.PENDING_LINK, self.show(self.coffee()).toHtml())


if __name__ == '__main__':
    unittest.main()
