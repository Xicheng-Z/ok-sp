"""子会话里启动游戏：真实的 OK 启动控制器、执行器循环（含常驻的模糊保持）、设备管理器和子会话驱动。

启动器、游戏画面、OCR 和等窗口的时间用替身，不连接游戏。
"""
import threading
from types import SimpleNamespace
from unittest.mock import Mock, patch

from src import child_session_runtime as rt, child_start, child_title
from tests import test_child_switch as base
from tests.child_title_fakes import HAS_OK, PROMPT_POINT, SCENES, WAKE_POINT, boxes

if HAS_OK:
    import numpy as np
    from ok.core.start_controller import StartController
    from ok.task.task import BaseTask

STARTABLE = {'ok': True, 'launcher_found': True, 'startable': True, 'status': '开始游戏', 'invoked': False}
RUNNING = {'ok': True, 'launcher_found': True, 'startable': False, 'status': '游戏运行中', 'invoked': False}
NO_LAUNCHER = {'ok': False, 'launcher_found': False}
COMMANDS = ('launch', 'launcher_start')


class StartCase(base.ExecutorLoopTests):
    """启动器点击后，游戏窗口在 self.delay 秒后出现，依次显示 self.scenes。"""

    def setUp(self):
        self.reachable = True
        super().setUp()
        self.launcher, self.outcome, self.sent = dict(STARTABLE), {}, []
        self.delay, self.scenes, self.scene, self.appear_at = 0, ['home'], 'black', None
        self.now, self.on_wait, self.clicks, self.pid = 0., lambda: None, [], 87
        self.on_info = lambda: None
        self.agent_call, self.client.call = self.client.call, self.call
        self.client.frame = self.frame
        self.client.wait_until_reachable = self.wait_until_reachable
        self.close_game()
        self.dm.get_exe_path = lambda device: 'D:/Game/game.exe'
        self.dm.do_refresh = lambda current=False: self.dm.do_start(notify=False)
        self.emitted = []
        signals = Mock()
        signals.starting_emulator.emit = lambda done, error, seconds: self.emitted.append(error)
        signals.child_session_connect.emit = self.connect
        clock = SimpleNamespace(monotonic=lambda: self.now, sleep=self.wait)
        for mocker in (patch('ok.core.start_controller.og', self.og), patch('ok.core.start_controller.communicate', signals),
                       patch('ok.core.events.communicate', signals),
                       patch('ok.task.task.og', self.og, create=True),
                       patch.object(StartController, 'check_device_error', return_value=None),
                       patch.object(StartController, 'check_auto_hdr'),
                       patch.object(StartController, '_start_gpu_driver_post_processing_check'),
                       patch.object(BaseTask, 'ocr', lambda task, **kwargs: boxes(SCENES[self.scene] or ())),
                       patch.object(rt, 'find_launcher', return_value='D:/Game/Launcher.exe'),
                       patch.object(rt, '_task_start_page',
                                    lambda frame, task: self.scene if self.scene in ('home', 'menu') else None),
                       patch('ok.device.capture_methods.child_session.INFO_TTL', -1),  # 等窗口的时间是模拟的
                       patch.object(child_start, 'time', clock), patch.object(child_title, 'POLL', .002)):
            mocker.start()
            self.addCleanup(mocker.stop)
        self.executor.feature_set = None
        self.controller = StartController({'windows': {'start_exe': True}}, self.executor.exit_event)
        self.og.app = SimpleNamespace(start_controller=self.controller, tr=str)
        type(self.manual).__module__ = 'src.tasks.CombatTask'  # 需要标题进入的任务
        rt.prepare_child_app(SimpleNamespace(task_executor=self.executor,
                                             app=SimpleNamespace(start_controller=self.controller)))

    # ---- 替身 ----
    def close_game(self):
        self.client.state.update(exists=False, visible=False, match_count=0, match_hwnds=[], hwnd=0, game_pid=0)
        self.launcher = dict(STARTABLE)

    def open_game(self):
        self.pid += 1
        self.client.state.update(exists=True, visible=True, match_count=1, match_hwnds=[101], hwnd=101, game_pid=self.pid,
                                 foreground=True, game_age=300)
        self.launcher, self.shown = dict(RUNNING), list(self.scenes)

    def wait(self, seconds):
        self.now += seconds
        self.on_wait()
        if self.appear_at is not None and self.now >= self.appear_at:
            self.appear_at = None
            self.open_game()

    def frame(self):
        threading.Event().wait(.001)
        if not self.client.state['exists']:
            return None
        self.scene = self.shown.pop(0) if len(self.shown) > 1 else self.shown[0]
        pixels = np.zeros((1080, 1920, 3), np.uint8)
        if SCENES[self.scene] is not None:
            pixels[:, ::2] = 120
        return pixels

    def connect(self):
        self.reachable = True

    def wait_until_reachable(self, timeout, exit_event, cancelled):
        return self.reachable

    def call(self, cmd, **kwargs):
        if not self.reachable:
            raise OSError('unreachable')
        if cmd == 'ping':
            return {'ok': True}
        if cmd == 'window_info':
            return {key: self.client.state[key] for key in ('exists', 'hwnd', 'width', 'height', 'foreground')}
        if cmd == 'front':
            self.client.state['foreground'] = True
            return {'ok': True}
        if cmd == 'launcher_info':
            self.on_info()
            return dict(self.launcher)
        if cmd not in COMMANDS:
            reply = self.agent_call(cmd, **kwargs)
            if cmd == 'click' and not reply.get('error'):
                self.clicks.append((kwargs['x'], kwargs['y']))
                self.shown = {WAKE_POINT: ['prompt'], PROMPT_POINT: ['black', 'loading', 'home']}[self.clicks[-1]]
            return reply
        self.sent.append((cmd, kwargs.get('path')))
        outcome = self.outcome.get(cmd)
        if outcome == 'error':
            return {'error': '找不到文件'}
        if outcome == 'closed':
            self.launcher = dict(NO_LAUNCHER)
            return dict(NO_LAUNCHER)
        if outcome == 'not found':
            return {'ok': False, 'invoked': False, 'reason': 'launcher window is not in front'}
        if cmd == 'launch':
            self.launcher = dict(STARTABLE if outcome != 'slow' else NO_LAUNCHER)
        elif outcome != 'dead':
            self.appear_at = self.now + self.delay
        if outcome == 'lost':
            raise TimeoutError('timed out')
        if outcome == 'no result':
            return {'ok': False, 'reason': 'launcher control timed out'}
        return {'ok': True, 'invoked': True}

    # ---- 操作 ----
    def commands(self):
        return [cmd for cmd, _ in self.sent]

    def start(self, task=None):
        """点「开始」。模糊保持正在取帧时，带任务的开始会被 OK 直接排队，所以先让它停在两次运行之间。"""
        self.pump._enabled = self.assist._enabled = task is None
        self.until(lambda: self.executor.current_task is None or task is None)
        result = self.controller.do_start(task)
        self.pump._enabled = self.assist._enabled = True
        return result

    def idle(self):
        """等自动进入结束。job 按提交顺序执行；只看 current_job 会漏掉已取出、还没开始的那一刻。"""
        self.executor.submit(lambda: None).future.result(15)

    def ready(self, session=2):
        """手动连接子会话后，界面收到就绪状态。返回自动启动的线程。"""
        status = {'session': session, 'agent': {'exists': False}}
        tab = SimpleNamespace(_disposed=False, _starting=False, _agent_ready=True, settings={}, _status=status,
                              _ok_user_connect=True, _ok_consent_generation=None, _launch_generation=None,
                              view=SimpleNamespace(is_connected=True), device_manager=self.dm)
        api = SimpleNamespace(child_session_id=lambda: session)
        for mocker in (patch.dict('sys.modules', {'ok.child_session.win_api': api}),
                       patch('ok.child_session.win_api', api, create=True)):
            mocker.start()
            self.addCleanup(mocker.stop)
        self.assertTrue(rt.maybe_auto_start_child_game(tab, status))
        return tab


for _name in [name for name in dir(base.ExecutorLoopTests) if name.startswith('test')]:
    setattr(StartCase, _name, None)  # 只借用准备步骤


class OnceTests(StartCase):
    def test_each_command_is_sent_once_whatever_the_reply(self):
        for launcher, expected in ((STARTABLE, ['launcher_start']), (NO_LAUNCHER, ['launch', 'launcher_start'])):
            for cmd in expected:
                for outcome in (None, 'lost', 'no result'):
                    if cmd == 'launch' and outcome == 'no result':
                        continue
                    with self.subTest(cmd=cmd, outcome=outcome, launcher=launcher['launcher_found']):
                        self.launcher, self.outcome, self.sent = dict(launcher), {cmd: outcome}, []
                        self.now += 100
                        self.assertTrue(self.start())
                        self.assertEqual(self.commands(), expected)
                        self.idle()
                        self.close_game()

    def test_request_right_after_a_lost_reply_only_waits(self):
        """第一次请求没收到结果，又被用户取消；马上再点开始不会再点启动器。"""
        self.outcome, self.delay = {'launcher_start': 'lost'}, 20
        self.on_wait = lambda: self.now > 5 and self.controller.cancel_start()
        self.assertFalse(self.start())
        self.on_wait = lambda: None
        self.assertTrue(self.start())
        self.assertEqual(self.commands(), ['launcher_start'])

    def test_later_request_may_start_again_when_nothing_came_up(self):
        self.outcome = {'launcher_start': 'dead'}
        self.assertFalse(self.start())
        self.assertIn('又回到了「开始游戏」', self.emitted[-1])
        self.outcome = {}
        self.assertTrue(self.start())
        self.assertEqual(self.commands(), ['launcher_start'] * 2)

    def test_refused_click_is_not_counted(self):
        self.outcome = {'launcher_start': 'not found'}
        self.assertFalse(self.start())
        self.assertIn('not in front', self.emitted[-1])

    def test_launcher_closed_before_the_click(self):
        """agent 没有找到启动器窗口：肯定没有点，不等窗口，马上可以重新开始。"""
        self.outcome = {'launcher_start': 'closed'}
        self.assertFalse(self.start())
        self.assertIn('启动器已关闭', self.emitted[-1])
        self.assertLess(self.now, 5)
        self.outcome = {}
        self.assertTrue(self.start())
        self.assertEqual(self.commands(), ['launcher_start', 'launch', 'launcher_start'])
        self.assertLess(self.now, 15)

    def slow_launcher(self):
        """启动器打开后迟迟不显示；等启动器也使用模拟的时间。"""
        self.launcher, self.outcome = dict(NO_LAUNCHER), {'launch': 'slow'}
        real = threading.Event().wait

        def sleep(seconds):
            real(.001)
            self.now += seconds
            self.on_wait()
        rt.time.sleep.side_effect = sleep
        self.enterContext(patch.object(rt.time, 'monotonic', lambda: self.now))

    def test_launcher_is_not_opened_again_while_it_is_opening(self):
        self.slow_launcher()
        for _ in range(3):
            began = self.now
            self.on_wait = lambda: self.commands() and self.now > began + 4 and self.controller.cancel_start()
            self.assertFalse(self.start())
        self.assertEqual(self.commands(), ['launch'])
        self.on_wait = lambda: self.now > 30 and self.launcher.update(STARTABLE)
        self.scenes = ['home']
        self.assertTrue(self.start())
        self.assertEqual(self.commands(), ['launch', 'launcher_start'])

    def test_closed_launcher_is_opened_again_later(self):
        self.slow_launcher()
        self.on_wait = lambda: self.commands() and self.controller.cancel_start()
        self.assertFalse(self.start())
        self.on_wait, self.outcome = lambda: None, {}
        self.assertTrue(self.start())
        self.assertGreater(self.now, child_start.REOPEN_AFTER)
        self.assertEqual(self.commands(), ['launch', 'launch', 'launcher_start'])

    def test_new_child_session_does_not_wait_for_the_old_start(self):
        self.outcome = {'launcher_start': 'dead'}
        self.on_wait = lambda: self.now > 5 and self.controller.cancel_start()
        self.assertFalse(self.start())
        self.on_wait, self.outcome = lambda: None, {}
        self.client.state['session'] = 3
        self.assertTrue(self.start())
        self.assertLess(self.now, 15)
        self.assertEqual(self.commands(), ['launcher_start'] * 2)

    def test_agent_replaced_before_sending(self):
        def replaced():
            self.client.state['agent_pid'] += 1
            return dict(STARTABLE)
        real = self.client.call
        self.client.call = lambda cmd, **kwargs: replaced() if cmd == 'launcher_info' else real(cmd, **kwargs)
        self.assertFalse(self.start())
        self.assertEqual(self.sent, [])
        self.client.call = real
        self.assertTrue(self.start())
        self.assertEqual(self.commands(), ['launcher_start'])
        self.assertLess(self.now, 15)  # 确定没有发出，不用等上一次生效

    def test_failed_switch_and_round_trip_do_not_start_twice(self):
        for breaking in ('failed', 'round trip'):
            with self.subTest(breaking=breaking):
                self.now += 100
                self.sent, self.delay = [], 20

                def interrupt():
                    if self.commands() and not self.dm._ok_switch_failed:
                        self.on_wait = lambda: None
                        self.break_refresh()
                self.on_wait = interrupt
                self.assertFalse(self.start())
                self.assertEqual(self.commands(), ['launcher_start'])
                if breaking == 'round trip':
                    self.switch('WGC')
                    self.switch('ChildSession')
                else:
                    self.dm.do_start(notify=False)
                self.assertFalse(self.dm._ok_switch_failed)
                self.assertTrue(self.start())
                self.assertEqual(self.commands(), ['launcher_start'])
                self.idle()
                self.close_game()

    def test_automatic_and_manual_start_at_the_same_time(self):
        """两边都准备发送时再放行。有互斥时另一边走不到这里，只多等一会儿；没有互斥时两边都会发送。"""
        gates = {cmd: threading.Barrier(2) for cmd in COMMANDS}
        send = child_start.StartRequest.send

        def together(request, cmd, **kwargs):
            try:
                gates[cmd].wait(1)
            except threading.BrokenBarrierError:
                pass
            return send(request, cmd, **kwargs)
        controllers = [StartController({'windows': {}}, self.executor.exit_event) for _ in range(2)]
        for launcher, expected in ((NO_LAUNCHER, ['launch', 'launcher_start']), (STARTABLE, ['launcher_start'])):
            with self.subTest(expected=expected), patch.object(child_start.StartRequest, 'send', together):
                self.launcher, self.sent, self.now = dict(launcher), [], self.now + 1000
                for gate in gates.values():
                    gate.reset()
                results = []
                threads = [threading.Thread(target=lambda each=each: results.append(
                    rt.start_game_via_launcher(each, self.client, {'device': 'windows'}))) for each in controllers]
                for thread in threads:
                    thread.start()
                for thread in threads:
                    thread.join(20)
                self.assertFalse(any(thread.is_alive() for thread in threads))
                self.assertEqual((results, self.commands()), ([True, True], expected))
                self.close_game()

    def test_manual_start_joins_the_automatic_one(self):
        """从两个入口各自开始：连接后的自动启动和顶部的「开始」。"""
        tab = self.ready()
        self.assertTrue(self.start())
        tab._ok_autostart_thread.join(10)
        self.assertEqual(self.commands(), ['launcher_start'])
        self.idle()

    def test_record_is_dropped_with_the_child_session(self):
        record = child_start.GameStart()
        record.note(2, 'launch')
        record.note(3, 'launcher_start')
        self.assertEqual(record.remaining(3, 'launch', 60), 0)
        self.assertGreater(record.remaining(3, 'launcher_start', 30), 0)

    def test_launcher_that_failed_to_open_can_be_opened_again_at_once(self):
        self.launcher, self.outcome = dict(NO_LAUNCHER), {'launch': 'error'}
        self.assertFalse(self.start())
        self.assertIn('找不到文件', self.emitted[-1])
        self.outcome = {}
        waited = []
        with patch.object(rt, '_wait_for_launcher', side_effect=lambda *args: waited.append(self.commands().count('launch'))
                          or dict(STARTABLE)):
            self.assertTrue(self.start())
        self.assertEqual((self.commands(), waited), (['launch', 'launch', 'launcher_start'], [2]))  # 打开之后才等

    def test_window_that_vanishes_is_not_started_by_ok(self):
        """窗口刚稳定就消失：OK 自己会直接启动 EXE，这里不允许。"""
        wait = child_start.wait_for_window

        def vanish(*args):
            result = wait(*args)
            self.close_game()
            return result
        with patch.object(child_start, 'wait_for_window', vanish):
            self.assertFalse(self.start())
        self.assertEqual(self.sent, [('launcher_start', None)])
        self.assertIn('刚出现又消失', self.emitted[-1])

    def test_unconnected_session_goes_through_the_launcher(self):
        self.reachable = False
        self.assertTrue(self.start())
        self.assertEqual(self.sent, [('launcher_start', None)])

    def test_window_that_just_appeared_while_the_button_is_unchanged(self):
        for lost in (False, True):
            with self.subTest(lost=lost):
                self.sent, self.outcome, self.delay = [], {'launcher_start': 'lost'}, 28
                if lost:  # 上一次的窗口在等待快结束时才出现
                    self.on_wait = lambda: self.commands() and self.controller.cancel_start()
                    self.assertFalse(self.start())
                    self.on_wait = lambda: self.launcher.update(STARTABLE)
                else:
                    self.open_game()
                    self.launcher = dict(STARTABLE)
                self.controller._cancel_requested.clear()
                self.assertTrue(rt.start_game_via_launcher(self.controller, self.client, {'device': 'windows'}))
                self.assertEqual(self.commands(), ['launcher_start'] if lost else [])
                self.close_game()

    def test_running_game_is_not_started(self):
        self.open_game()
        self.assertTrue(self.start())
        self.idle()
        self.assertEqual((self.sent, self.clicks), ([], []))

    def test_host_launch_arguments_are_untouched(self):
        with patch.object(self.og, 'global_config', SimpleNamespace(get_config=lambda name: None), create=True):
            self.assertRaises(RuntimeError, self.controller._launch_arguments, {'device': 'windows'})
            self.switch('WGC')
            self.assertIsNone(self.controller._launch_arguments({'device': 'windows'}))


class WaitTests(StartCase):
    def test_slow_start_is_not_given_up(self):
        self.delay = 500
        self.on_wait = lambda: self.commands() and setattr(self, 'launcher', dict(RUNNING))
        self.assertTrue(self.start())
        self.assertGreater(self.now, 500)
        self.assertEqual(self.commands(), ['launcher_start'])

    def test_total_wait_is_bounded(self):
        self.outcome = {'launcher_start': 'dead'}
        self.on_wait = lambda: self.commands() and setattr(self, 'launcher', dict(NO_LAUNCHER))
        self.assertFalse(self.start())
        self.assertIn('10 分钟', self.emitted[-1])
        self.assertLess(self.now, child_start.WINDOW_TIMEOUT + 5)

    def test_stops_at_the_next_check(self):
        def cancel():
            self.controller.cancel_start()

        def f10():
            rt._f10_pressed.return_value = True

        def failed():
            if not self.dm._ok_switch_failed:
                self.break_refresh()

        def leave():
            self.executor.exit_event.set()
        for stop in (cancel, f10, failed, leave):
            with self.subTest(stop=stop.__name__):
                self.now += 100
                self.sent, self.delay, at = [], 9999, self.now + 10

                def later():
                    if self.now >= at:
                        stop()
                self.on_wait = later
                self.assertFalse(self.start())
                self.assertLess(self.now - at, 2)
                self.assertEqual(self.commands(), ['launcher_start'])
                rt._f10_pressed.return_value = False
                self.dm.do_start(notify=False)

    def test_nothing_is_sent_after_a_stop(self):
        rt._f10_pressed.return_value = True
        self.assertFalse(self.start())
        self.assertEqual(self.sent, [])


class EntryTests(StartCase):
    """启动后自动进入：排在执行器线程上，与任务共用同一份点击记录。"""
    scenes = None

    def setUp(self):
        super().setUp()
        self.scenes = ['black', *['loading'] * 6, 'static']

    def entered(self):
        return self.dm.interaction._ok_title_entered_pid

    def test_automatic_start_enters_the_game(self):
        tab = self.ready()
        tab._ok_autostart_thread.join(10)
        self.until(self.entered)
        self.idle()
        self.assertEqual((self.commands(), self.clicks), (['launcher_start'], [WAKE_POINT, PROMPT_POINT]))
        self.assert_frames()  # 之后模糊保持照常取帧

    def test_manual_start_while_the_pump_is_running(self):
        self.assertTrue(self.start())
        self.until(self.entered)
        self.assertEqual(self.clicks, [WAKE_POINT, PROMPT_POINT])

    def test_task_starts_only_after_the_world_is_confirmed(self):
        self.assertTrue(self.start(self.manual))
        self.assertTrue(self.running.wait(10))
        self.assertEqual((self.entered(), self.scene), (88, 'home'))
        self.assertEqual(self.clicks, [WAKE_POINT, PROMPT_POINT])
        self.manual.disable()

    def test_waiting_task_takes_over_from_the_automatic_entry(self):
        self.scenes = ['loading']
        self.assertTrue(self.start())
        self.until(lambda: self.dm.interaction._ok_title_started_pid)
        self.manual._enabled = True
        self.executor.enqueue_onetime_task(self.manual)
        self.until(lambda: self.executor.current_task is self.manual)
        self.assertFalse(self.running.is_set())
        self.shown = ['static']
        self.assertTrue(self.running.wait(10))
        self.assertEqual(self.clicks, [WAKE_POINT, PROMPT_POINT])
        self.alert.assert_not_called()
        self.manual.disable()

    def test_loading_page_does_not_start_a_task_after_the_entry_stopped(self):
        """自动进入被 F10 停止后，加载画面仍不能放行任务。"""
        self.scenes = ['loading']
        self.assertTrue(self.start())
        self.until(lambda: self.dm.interaction._ok_title_started_pid)
        rt._f10_pressed.return_value = True
        self.idle()
        self.assertIn('F10', self.alert.call_args.args[0])
        rt._f10_pressed.return_value = False
        self.switch('WGC')  # 换过适配器也一样
        self.switch('ChildSession')
        self.manual._enabled = True
        self.executor.enqueue_onetime_task(self.manual)
        self.until(lambda: self.executor.current_task is self.manual)
        self.assertFalse(self.running.wait(.2))
        self.manual.disable()
        self.until(lambda: self.executor.current_task is not self.manual)
        self.assertEqual((self.clicks, self.running.is_set()), ([], False))

    def test_entry_stops_on_focus_loss_pause_and_agent_change(self):
        def pause():
            self.executor.pause()
        for change in ({'foreground': False}, {'agent_pid': 13}, pause):
            with self.subTest(change=change):
                self.scenes, self.sent = ['loading'], []
                self.now += 100
                self.assertTrue(self.start())
                self.until(lambda: self.executor.current_job is not None
                           and self.dm.interaction._ok_title_started_pid == self.pid
                           and self.dm.interaction._drivers)  # 已经绑定当前的 agent
                change() if callable(change) else self.client.state.update(change)
                self.idle()
                self.assertEqual(self.clicks, [])
                self.client.state.update(foreground=True, agent_pid=12)
                self.executor.start()
                self.close_game()

    def test_window_behind_the_launcher_is_brought_forward_once(self):
        fronts, open_game, real = [], self.open_game, self.client.call

        def behind():
            open_game()
            self.client.state['foreground'] = False

        def call(cmd, **kwargs):
            if cmd == 'front':
                fronts.append(cmd)
            return real(cmd, **kwargs)
        self.open_game, self.client.call = behind, call
        tab = self.ready()
        tab._ok_autostart_thread.join(10)
        self.until(self.entered)
        self.assertEqual(len(fronts), 1)

    def test_player_input_before_the_entry(self):
        """玩家按着键，或 agent 刚触发过安全停止：不切到前台，也不清除停止。"""
        for change in ('key', 'f10', 'latched'):
            with self.subTest(change=change):
                sent, open_game, real = [], type(self).open_game, self.client.call

                def opened():
                    open_game(self)
                    sent.clear()
                    self.client.state['foreground'] = False
                    self.client.state['down'] = {'key': [69], 'f10': [rt.F10_VK], 'latched': []}[change]
                    self.client.latched = change == 'latched'

                def call(cmd, **kwargs):
                    sent.append(cmd)
                    return real(cmd, **kwargs)
                self.open_game, self.client.call, self.scenes = opened, call, ['static']
                self.now += 100
                tab = self.ready()
                tab._ok_autostart_thread.join(10)
                self.until(lambda: 'ok_probe' in sent)
                self.idle()
                self.assertEqual({'front', 'ok_clear_stop', 'click'} & set(sent), set())
                self.assertIn('松开后启动任务', self.alert.call_args.args[0])
                self.client.call = real
                self.client.state['down'] = []
                self.close_game()

    def test_agent_that_does_not_answer_is_reported(self):
        for connected in (True, False):  # 用户自己断开时不提示
            with self.subTest(connected=connected):
                self.alert.reset_mock()
                real = self.client.call

                def call(cmd, **kwargs):
                    if cmd in ('ok_probe', 'ping') and self.client.state['exists']:
                        raise OSError('timed out')
                    return real(cmd, **kwargs)
                self.client.call, self.now = call, self.now + 100
                self.dm._ok_child_tab = SimpleNamespace(view=SimpleNamespace(is_connected=connected))
                tab = self.ready()
                tab._ok_autostart_thread.join(10)
                self.idle()
                self.assertEqual(self.alert.called, connected)
                if connected:
                    self.assertIn('没有收到子会话的应答', self.alert.call_args.args[0])
                self.assertEqual(self.clicks, [])
                self.client.call = real
                del self.dm._ok_child_tab
                self.close_game()

    def test_switch_refusal_names_f10(self):
        self.scenes = ['loading']
        self.assertTrue(self.start())
        self.until(lambda: self.executor.current_job is not None and self.dm.interaction._drivers)
        self.assertFalse(self.pick('WGC'))
        self.assertIn('正在自动进入游戏', self.alert.call_args.args[0])
        self.assertIn('按 F10', self.alert.call_args.args[0])

    def test_task_queued_while_the_pump_runs_and_no_game(self):
        """模糊保持正在运行时，OK 直接排队任务，不经过启动。任务不会在没有游戏时开始，也没有启动命令。"""
        self.until(lambda: self.executor.current_task is self.pump)
        with patch.object(StartController, 'start_device') as start_device:
            while not (self.executor.current_task is self.pump and self.controller.do_start(self.manual)):
                pass
        if not start_device.called:
            self.until(lambda: not self.manual._enabled, 15)  # OK 取帧等 6 秒
            self.assertFalse(self.running.is_set())
            self.assertIn('用顶部的「开始」启动游戏', self.manual.info['结果'])
            self.assertNotIn('原因未确定', self.manual.info['结果'])
        self.assertEqual(self.sent, [])


del StartCase
if __name__ == '__main__':
    base.unittest.main()
