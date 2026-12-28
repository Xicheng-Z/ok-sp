from threading import Event
from types import SimpleNamespace as NS
from unittest import TestCase
from unittest.mock import patch
from main import apply_daily_startup
from src.daily_shutdown import finish_daily
from src.daily_flow.contracts import ModuleResult, ModuleStatus
from src.daily_flow.report import DailyReport, insert_skipped
from src import game_start
from tests.test_close_launcher import FakeProc, CN_MAIN, CN2_MAIN, _bound, _session_map


class DailyStartupTests(TestCase):
    def setUp(self):
        hotkey = patch('win32api.GetAsyncKeyState', return_value=0)
        self.key_state = hotkey.start()
        self.addCleanup(hotkey.stop)

    def test_normal_gui_only(self):
        options = {'启动助手后自动运行一键日常': True}
        app = NS(global_config=NS(get_config=lambda name: options))
        cfg = dict(oksp_start_from_ui=True, onetime_tasks=[('daily', 'DailyUnifiedTask')])
        for args, config in [
            ({'task': 'HotelTask'}, cfg),
            ({'headless': True}, cfg),
            ({}, dict(cfg, child_session=True)),
            ({}, dict(cfg, onetime_tasks=[])),
            ({}, {}),
        ]:
            app.args = args.copy()
            apply_daily_startup(app, config)
            self.assertEqual(args, app.args)
        app.args = {'task': 0}
        apply_daily_startup(app, cfg)
        self.assertEqual(app.args['task'], 'DailyUnifiedTask')
        options.clear()
        app.args = {}
        apply_daily_startup(app, cfg)
        self.assertFalse(app.args)

    def test_started_by_us_but_only_same_install(self):
        procs = [
            FakeProc(i, 'SilverPalaceLauncherCN.exe', path, session=1, parents=(999,))
            for i, path in enumerate([CN_MAIN, CN2_MAIN], 10)
        ]
        killed = game_start.kill_official_launchers(
            bound_game=_bound(pid=100, ctime=900.0, session=1),
            process_iter=lambda: procs,
            session_of=_session_map(procs),
            self_pid=999,
            include_started=True,
        )
        self.assertEqual([pid for pid, _ in killed], [10])

    def test_order_and_incomplete_or_changed_game(self):
        current = NS(enabled=True, start_time=object())
        og = NS(executor=NS(current_task=current, onetime_tasks=[current], exit_event=Event()))
        events = []
        bound = dict(pid=123, create_time=100.0)
        report = DailyReport.create().finish('completed')
        report.modules.append(ModuleResult('mail', ModuleStatus.COMPLETED))
        with patch('src.daily_shutdown.capture_daily_game', return_value=bound) as capture, patch(
            'src.daily_shutdown.close_launcher_enabled', return_value=True
        ), patch(
            'src.daily_shutdown.kill_official_launchers', side_effect=lambda **kw: events.append('launcher')
        ), patch(
            'psutil.Process'
        ) as proc, patch(
            'src.daily_shutdown.time.sleep'
        ), patch(
            'ok.core.events.communicate.quit.emit', side_effect=lambda: events.append('quit')
        ):
            proc.return_value.create_time.return_value = 100.0
            proc.return_value.kill.side_effect = lambda: events.append('game')
            proc.return_value.wait.side_effect = lambda **kw: events.append('wait')
            for status in ('failed', 'partial', 'timed_out', 'uncertain', 'not_authorized', 'busy'):
                finish_daily(og, bound, DailyReport.create().finish(status))
            report.pending = True
            finish_daily(og, bound, report)
            report.pending = False
            report.round_stopped = True
            finish_daily(og, bound, report)
            report.round_stopped = False
            capture.return_value = None
            finish_daily(og, bound, report)
            self.assertEqual(events, [])
            capture.return_value = bound
            finish_daily(og, bound, report)
            self.assertEqual(events, ['launcher', 'launcher', 'game', 'wait', 'quit'])

    def test_queued_or_cancelled_task_keeps_game(self):
        from src.daily_shutdown import _still_current

        current = NS(enabled=True, start_time=object())
        executor = NS(current_task=current, onetime_tasks=[current], exit_event=Event())
        og = NS(executor=executor)
        with patch('src.daily_shutdown.capture_daily_game', return_value={'pid': 7}):
            self.assertTrue(_still_current(og, {'pid': 7}))
            executor.onetime_tasks.append(NS(enabled=True))
            self.assertFalse(_still_current(og, {'pid': 7}))
            executor.onetime_tasks.pop()
            current.enabled = False
            self.assertFalse(_still_current(og, {'pid': 7}))
            current.enabled = True
            current.paused = True
            self.assertFalse(_still_current(og, {'pid': 7}))
            current.paused = False
            executor.paused = True
            self.assertFalse(_still_current(og, {'pid': 7}))
            executor.paused = False
            executor.exit_event.set()
            self.assertFalse(_still_current(og, {'pid': 7}))

    def test_final_incomplete_modules_keep_game_and_launcher(self):
        report = DailyReport.create().finish('completed')
        report.modules.append(ModuleResult('mail', ModuleStatus.COMPLETED))
        # build_modules 的未授权选中项在编排器已汇总完成之后插入。
        insert_skipped(report, ModuleResult('training', ModuleStatus.NOT_AUTHORIZED), 20, {'mail': 10})
        with patch('src.daily_shutdown.shutdown_bound_game') as shutdown:
            finish_daily(NS(), {'pid': 7}, report)
            shutdown.assert_not_called()
            self.assertEqual(report.overall_status, 'partial')
            for status in (ModuleStatus.PENDING, ModuleStatus.PARTIAL, ModuleStatus.UNCERTAIN):
                with self.subTest(status=status):
                    report.modules[-1] = ModuleResult('training', status)
                    report.finish('completed')
                    finish_daily(NS(), {'pid': 7}, report)
                    shutdown.assert_not_called()
                    self.assertEqual(report.overall_status, 'partial')
            # 补领已完成的同一项目以最后一次结果为准，保留正常冷却中/无可领的退出。
            report.modules.append(ModuleResult('training', ModuleStatus.SKIPPED_NO_WORK))
            report.finish('completed')
            finish_daily(NS(), {'pid': 7}, report)
            shutdown.assert_called_once()
            self.assertEqual(report.overall_status, 'completed')
            empty = DailyReport.create().finish('completed')
            finish_daily(NS(), {'pid': 7}, empty)
            shutdown.assert_called_once()
            self.assertEqual(empty.overall_status, 'no_work')

    def test_f10_short_press_during_launcher_cleanup_never_closes_game(self):
        current = NS(enabled=True, start_time=object())
        og = NS(executor=NS(current_task=current, onetime_tasks=[current], exit_event=Event()))
        bound = dict(pid=123, create_time=100.0)
        report = DailyReport.create().finish('completed')
        report.modules.append(ModuleResult('mail', ModuleStatus.COMPLETED))
        with patch('src.daily_shutdown.capture_daily_game', return_value=bound), patch(
            'src.daily_shutdown.close_launcher_enabled', return_value=True
        ), patch('src.daily_shutdown.kill_official_launchers') as kill_launcher, patch(
            'psutil.Process'
        ) as proc, patch('src.daily_shutdown.time.sleep') as sleep, patch(
            'ok.core.events.communicate.quit.emit'
        ) as quit:
            proc.return_value.create_time.return_value = 100.0
            # 350ms 间隔中按下又松开。真实常驻任务会记录当前轮次的 F10。
            sleep.side_effect = lambda _: setattr(current, '_f10_run', current.start_time)
            finish_daily(og, bound, report)
            kill_launcher.assert_called_once()
            proc.return_value.kill.assert_not_called()
            quit.assert_not_called()

    def test_f10_seen_inside_launcher_callback_remains_cancelled(self):
        current = NS(enabled=True, start_time=object())
        og = NS(executor=NS(current_task=current, onetime_tasks=[current], exit_event=Event()))
        bound = dict(pid=123, create_time=100.0)
        report = DailyReport.create().finish('completed')
        report.modules.append(ModuleResult('mail', ModuleStatus.COMPLETED))
        checked = []

        def launcher(**kwargs):
            current._f10_run = current.start_time
            # 本轮 F10 锁存被取消回调读走之后，后续关闭也必须保持取消。
            checked.append(kwargs['cancelled']())
            return []

        with patch('src.daily_shutdown.capture_daily_game', return_value=bound), patch(
            'src.daily_shutdown.close_launcher_enabled', return_value=True
        ), patch('src.daily_shutdown.kill_official_launchers', side_effect=launcher), patch(
            'psutil.Process'
        ) as proc, patch('src.daily_shutdown.time.sleep'), patch(
            'ok.core.events.communicate.quit.emit'
        ) as quit:
            proc.return_value.create_time.return_value = 100.0
            finish_daily(og, bound, report)
            self.assertEqual(checked, [True])
            proc.return_value.kill.assert_not_called()
            quit.assert_not_called()

    def test_f10_already_held_never_closes_game(self):
        current = NS(enabled=True, start_time=object())
        og = NS(executor=NS(current_task=current, onetime_tasks=[current], exit_event=Event()))
        bound = dict(pid=123, create_time=100.0)
        report = DailyReport.create().finish('completed')
        report.modules.append(ModuleResult('mail', ModuleStatus.COMPLETED))
        self.key_state.return_value = 0x8000
        with patch('src.daily_shutdown.capture_daily_game', return_value=bound), patch(
            'src.daily_shutdown.close_launcher_enabled', return_value=False
        ), patch('src.daily_shutdown.kill_official_launchers') as kill_launcher, patch(
            'psutil.Process'
        ) as proc, patch('ok.core.events.communicate.quit.emit') as quit:
            proc.return_value.create_time.return_value = 100.0
            finish_daily(og, bound, report)
            kill_launcher.assert_not_called()
            proc.return_value.kill.assert_not_called()
            quit.assert_not_called()
