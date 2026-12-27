from threading import Event
from types import SimpleNamespace as NS
from unittest import TestCase
from unittest.mock import patch
from main import apply_daily_startup
from src.daily_shutdown import finish_daily
from src import game_start
from tests.test_close_launcher import FakeProc, CN_MAIN, CN2_MAIN, _bound, _session_map


class DailyStartupTests(TestCase):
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
        current = NS(enabled=True)
        og = NS(executor=NS(current_task=current, onetime_tasks=[current], exit_event=Event()))
        events = []
        bound = dict(pid=123, create_time=100.0)
        report = NS(overall_status='completed', pending=False)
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
                finish_daily(og, bound, NS(overall_status=status, pending=False))
            finish_daily(og, bound, NS(overall_status='completed', pending=True))
            finish_daily(og, bound, NS(overall_status="completed", pending=False, round_stopped=True))
            capture.return_value = None
            finish_daily(og, bound, report)
            self.assertEqual(events, [])
            capture.return_value = bound
            finish_daily(og, bound, report)
            self.assertEqual(events, ['launcher', 'launcher', 'game', 'wait', 'quit'])

    def test_queued_or_cancelled_task_keeps_game(self):
        from src.daily_shutdown import _still_current

        current = NS(enabled=True)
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
            executor.exit_event.set()
            self.assertFalse(_still_current(og, {'pid': 7}))
