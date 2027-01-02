import sys
import unittest
from contextlib import suppress
from types import SimpleNamespace
from unittest.mock import MagicMock, patch

try:
    import numpy as np
    import win32api  # noqa: F401
    from src.tasks import AssistTask as module
except ImportError as error:
    raise unittest.SkipTest(f'需要 Windows 和 OK 运行库：{error}')
from src.daily_flow import player_input
from src.daily_flow.window_retry import blocked


class Probe(module.Assist):
    def __init__(self, error=None):
        self.engaged, self.error, self.info = 0, error, {}
        monitors = []
        native = SimpleNamespace(hwnd_window=SimpleNamespace(visible_monitors=monitors))
        self._executor = SimpleNamespace(interaction=SimpleNamespace(on_run=lambda: None, foreground_input=lambda: native), pause=MagicMock())

    executor = property(lambda self: self._executor)
    on_foreground = picture = seen = lambda self, *_: True

    def info_set(self, key, value):
        self.info[key] = value

    def engage(self, native, lease):
        self.engaged += 1
        if self.error:
            raise self.error
        return '完'


class AssistTests(unittest.TestCase):
    def run_twice(self, task, idle=5, f10=(False, False, False)):
        with patch.object(module, 'player_idle', return_value=idle), patch.object(module, 'f10_down', side_effect=f10):
            return task.run(), task.run()

    def test_takes_over_only_after_two_sightings_and_a_quiet_player(self):
        task = Probe()
        self.assertEqual(self.run_twice(task), (False, True))
        task = Probe()
        self.run_twice(task, idle=.2)
        self.assertEqual(task.engaged, 0)

    def test_rechecks_foreground_before_rebind_and_requests_no_steal_focus(self):
        task = Probe()
        foreground = iter([True, True, False])
        task.on_foreground = lambda: next(foreground)
        on_run = MagicMock()
        fg_input = MagicMock(return_value=SimpleNamespace(hwnd_window=SimpleNamespace(visible_monitors=[])))
        task.executor.interaction.on_run = on_run
        task.executor.interaction.foreground_input = fg_input
        self.assertEqual(self.run_twice(task), (False, False))
        on_run.assert_not_called()
        fg_input.assert_not_called()
        self.assertEqual(task.engaged, 0)

        task = Probe()
        task.executor.interaction.foreground_input = fg_input
        self.assertEqual(self.run_twice(task), (False, True))
        fg_input.assert_called_once_with(no_steal_focus=True)

    def test_focus_lost_during_on_run_skips_binding_and_engage(self):
        task = Probe()
        in_fg = True

        def on_run():
            nonlocal in_fg
            in_fg = False

        fg_input = MagicMock()
        task.on_foreground = lambda: in_fg
        task.executor.interaction.on_run = on_run
        task.executor.interaction.foreground_input = fg_input
        self.assertEqual(self.run_twice(task), (False, False))
        fg_input.assert_not_called()
        self.assertEqual(task.engaged, 0)

    def test_remote_desktop_refuses_legacy_driver_without_no_steal_focus(self):
        task = Probe()
        called = []

        def legacy_foreground():
            called.append(1)
            return SimpleNamespace(hwnd_window=SimpleNamespace(visible_monitors=[]))

        task.executor.method = SimpleNamespace(hwnd_window=SimpleNamespace(device_manager=SimpleNamespace(in_child_session=True)))
        task.executor.interaction.foreground_input = legacy_foreground
        self.assertEqual(self.run_twice(task), (False, True))
        self.assertEqual(called, [])
        self.assertEqual(task.engaged, 0)
        self.assertIn('先让开', task.info['状态'])
        self.assertIn('不支持不抢焦点', task.info['状态'])

    def test_waits_while_a_start_is_resizing_the_window(self):
        """启动正在调整窗口时先让开，不当成故障关掉开关；调整完照常接手。"""
        from src.daily_flow.actions import acquire_window_lease
        task = Probe()
        with acquire_window_lease():
            self.assertEqual(self.run_twice(task), (False, True))
        self.assertEqual(task.engaged, 0)
        self.assertIn('先让开', task.info['状态'])
        self.run_twice(task)
        self.assertEqual(task.engaged, 1)

    def test_player_input_or_covered_window_only_steps_aside(self):
        for error in (blocked('所选窗口不在前台，已停止输入。'), RuntimeError('检测到手动技能按键，停止战斗任务'),
                      RuntimeError('限时战斗任务达到总超时')):
            task = Probe(error)
            self.run_twice(task)
            self.assertIn('先让开', task.info['状态'])
            task.executor.pause.assert_not_called()

    def test_held_notice_follows_the_keys_not_the_wait_duration(self):
        task = Probe(RuntimeError('检测到按键或鼠标按下（Shift），停止输入。'))
        with patch.object(task, 'info_set', wraps=task.info_set) as show:
            self.run_twice(task)
            for keys in ('Shift', 'Shift、Ctrl'):
                task.error = RuntimeError(f'检测到按键或鼠标持续按下（{keys}），停止输入。')
                self.run_twice(task)
            self.assertEqual(show.call_count, 2)
            self.assertIn('Shift、Ctrl', task.info['状态'])
            task.error = None
            self.run_twice(task)
            task.error = RuntimeError('检测到按键或鼠标持续按下（Shift、Ctrl），停止输入。')
            self.run_twice(task)
            self.assertEqual(show.call_count, 4)

    def test_held_notice_once_until_release_and_fight_resumes(self):
        from src import estate_live as live
        down, notices, attacks = {16}, [], []

        class Fight(Probe, module.CombatAssist):
            config = {}
            engage = module.CombatAssist.engage

            def info_set(self, key, value):
                super().info_set(key, value)
                if value.startswith('先让开'):
                    notices.append(value)

        def driver():
            native = live.LiveInput.__new__(live.LiveInput)
            native.check = native.on_destroy = lambda: None
            native.identity = 101
            return native

        def fight(task, native, *args, **kwargs):
            native._wait_keys_clear(retries=0)
            attacks.append(1)
            if len(attacks) == 1:  # 同一场里松开后再按住
                down.add(16)
                native._wait_keys_clear(retries=0)
            return '战斗画面消失'

        task = Fight()
        task.executor.interaction.foreground_input = driver
        with (patch.object(module, 'PlayerInput'), patch.object(module, 'ActionJournal', autospec=True),
              patch.object(module.mode_prompt, 'cancel_button', return_value=None),
              patch.object(module.combat, 'run_combat', autospec=True, side_effect=fight),
              patch.object(live.win32api, 'GetAsyncKeyState', side_effect=lambda k: 0x8000 if k in down else 0)):
            for _ in range(3):
                self.assertEqual(self.run_twice(task), (False, True))
            self.assertEqual((len(notices), attacks), (1, []))
            self.assertIn('持续按下（Shift）', notices[0])
            self.assertIn('松开', notices[0])
            self.assertIn('自动继续', notices[0])
            self.assertEqual(task.info['状态'], notices[0])
            down.clear()
            self.run_twice(task, idle=.2)
            self.assertEqual(attacks, [])
            self.run_twice(task)
            self.assertEqual((len(notices), attacks), (2, [1]))
            down.clear()
            self.run_twice(task)
            self.assertEqual(attacks, [1, 1])
            self.assertEqual(task.info['状态'], '战斗结束，继续等下一场')
            task.executor.pause.assert_not_called()

    def test_wrong_window_size_is_corrected_instead_of_ignored(self):
        for size, wrong in (((1920, 1200), True), ((1024, 768), True), ((1920, 1080), False), ((2560, 1440), False)):
            with self.subTest(size=size):
                checks, fine = [], []
                task = SimpleNamespace(frame=np.zeros((*size[::-1], 3), np.uint8), _bound=True,
                                       executor=SimpleNamespace(feature_set=MagicMock()))

                def fix(frame, reader):
                    checks.append(frame is task.frame and reader is task)

                windows = SimpleNamespace(fix_live_size=fix, live_size_fine=lambda: fine.append(True))
                with patch.dict(sys.modules, {'src.windows': windows}):
                    picture = module.Assist.picture(task)
                    self.assertEqual((checks, fine), ([True], []) if wrong else ([], [True]))
                    task.frame = None       # 没取到画面，之前看的那几秒也作废
                    self.assertIsNone(module.Assist.picture(task))
                self.assertEqual(len(fine), 1 if wrong else 2)
                self.assertEqual((picture is None, task._bound), (wrong, not wrong))

    def test_f10_pauses_and_other_errors_are_reported(self):
        task = Probe(RuntimeError('按下 F10，停止本次前台操作'))
        self.run_twice(task, f10=(False, False, True))
        task.executor.pause.assert_called_once()
        with self.assertRaisesRegex(RuntimeError, '普攻释放失败'):
            self.run_twice(Probe(RuntimeError('普攻释放失败，停止战斗任务')))

    def test_failed_story_click_waits_for_the_mouse_instead_of_switching_off(self):
        class Story(Probe, module.StoryAssist):
            _skips = _control_since = _stuck_tick = None
            seen = module.StoryAssist.seen

            def log_info(self, text):
                pass

        with patch.object(module, 'last_input_tick', return_value=100) as tick, \
                patch.object(module.story, 'skip_button', return_value=(1., (1840, 78))), \
                patch.object(module.qte, 'find', return_value=None), \
                patch.object(module, 'player_idle', return_value=5), patch.object(module, 'f10_down', return_value=False):
            task = Story(RuntimeError('点击目标被遮挡，停止点击。'))
            for _ in range(6):
                task.run()
            self.assertEqual((task.engaged, task.info['状态']), (1, module.NUDGE))  # 没动鼠标就不再空点
            tick.return_value, task.error = 200, None
            for _ in range(2):
                task.run()
            self.assertEqual((task.engaged, task.info['状态']), (2, '完'))
            with self.assertRaisesRegex(RuntimeError, '释放'):
                task.error = RuntimeError('按键释放失败')
                for _ in range(2):
                    task.run()

    def test_qte_is_taken_on_first_sight(self):
        class Story(Probe, module.StoryAssist):
            _skips = _control_since = _stuck_tick = None
            seen = module.StoryAssist.seen
        task = Story()
        with patch.object(module.story, 'skip_button', return_value=(0., None)), \
                patch.object(module.qte, 'find', return_value=(600, 720)):
            self.assertTrue(task.seen(None))
        self.assertEqual(task._hits, 1)  # run 再加一次就够两次

    def test_unfinished_qte_is_left_alone_until_the_disc_is_gone(self):
        """真的跑 qte.play：放弃后外层再来多少轮都不接手，圆盘确认消失后才认下一个。"""
        qte, now, shown, pressed = module.qte, [0.], [True], []

        class Story(Probe, module.StoryAssist):
            _skips = _control_since = _stuck_tick = None
            seen, run = module.StoryAssist.seen, module.StoryAssist.run

            def engage(self, native, lease):
                self.engaged += 1
                def keys(names, seconds, guard, release_when=None):
                    pressed.append(names)
                    now[0] += seconds
                    if release_when:  # 按住时照常看画面
                        release_when()
                return qte.play(self, SimpleNamespace(activity_keys=keys), lambda: None, lambda: None, (600, 720))
        task = Story()
        self.addCleanup(setattr, qte, '_left', None)
        with patch.object(qte, 'monotonic', lambda: now[0]), patch.object(qte, 'yellow', return_value=False), \
                patch.object(qte, 'find', side_effect=lambda _: (600, 720) if shown[0] else None), \
                patch.object(module.story, 'skip_button', return_value=(0., None)), \
                patch.object(module, 'player_idle', return_value=5), patch.object(module, 'f10_down', return_value=False):
            def rounds(count):
                for _ in range(count):
                    task.run()
                    now[0] += .15
            rounds(1)
            self.assertEqual((task.engaged, task.info['状态']), (1, qte.GIVE_UP))
            count = len(pressed)
            rounds(20)
            self.assertEqual((task.engaged, len(pressed)), (1, count))
            shown[0] = False
            rounds(1)  # 只是被火光盖住一下
            shown[0] = True
            rounds(3)
            self.assertEqual(task.engaged, 1)
            shown[0] = False
            rounds(5)
            shown[0] = True
            rounds(1)
            self.assertEqual(task.engaged, 2)

    def test_story_ends_only_after_control_is_back(self):
        class Story(Probe, module.StoryAssist):
            _skips = _control_since = _stuck_tick = None
            seen, engage = module.StoryAssist.seen, module.StoryAssist.engage

            def run_loop(self, *_, **__):
                return 1

        task, now = Story(), [0.]
        with patch.object(module, 'monotonic', side_effect=lambda: now[0]), \
                patch.object(module.story, 'skip_button') as button, patch.object(module.story, 'in_control') as control, \
                patch.object(module.qte, 'find', new=lambda _: None):
            def watch(shown, able, seconds):
                button.return_value, control.return_value = (1. if shown else 0., None), able
                for _ in range(int(seconds*5)):
                    task.seen(None)
                    now[0] += .2
            for _ in range(2):  # 两小段剧情，中间黑屏或无按钮过场很久
                task.engage(None, None)
                watch(False, False, 80)
                watch(False, True, 1)  # 只闪了一下可操作的画面
                watch(True, False, 1)
                self.assertNotIn('状态', task.info)
            watch(False, True, 3)
            self.assertEqual(task.info.pop('状态'), '剧情结束，跳过 2 次')
            watch(False, True, 10)
            self.assertNotIn('状态', task.info)  # 只说一次

    def test_skip_mode_takes_over_and_clicks_summary_confirm_without_skip_button(self):
        """跳过模式下即使右上角跳过按钮不可见，只要出现「剧情梗概」确认框也能接手并点击确认。"""
        from src.tasks import StoryTask as story_task
        now, confirmed, clicked = [0.], [False], []
        frame = np.zeros((1080, 1920, 3), np.uint8)

        class Story(Probe, module.StoryAssist):
            _skips = _control_since = _stuck_tick = None
            config = {story_task.MODE: story_task.SKIP}
            seen, engage, run_loop = module.StoryAssist.seen, module.StoryAssist.engage, story_task.StoryTask.run_loop

            def picture(self):
                return frame

            def sleep(self, seconds):
                now[0] += seconds

            def notification(self, *a, **k):
                return None

            def next_frame(self):
                now[0] += .1
                return frame

        def click_client(name, point, guard):
            guard()
            clicked.append((name, point))
            confirmed[0] = True

        task = Story()
        native = SimpleNamespace(size=(1920, 1080), check=lambda: None, click_client=click_client,
                                 hwnd_window=SimpleNamespace(visible_monitors=[]))
        task.executor.interaction.foreground_input = lambda: native
        watch = SimpleNamespace(touched=False, ignore_motion=False)
        with (patch.object(module, 'monotonic', lambda: now[0]),
              patch.object(story_task, 'monotonic', lambda: now[0]),
              patch.object(story_task, 'check_task_runtime'),
              patch.object(story_task, 'FrameGate') as gate,
              patch.object(module, 'PlayerInput') as listener,
              patch.object(module.story, 'skip_button', return_value=(0., None)),
              patch.object(module.story, 'in_control', return_value=False),
              patch.object(module.story, 'option_key', return_value=(0., None)),
              patch.object(module.story, 'summary_skip',
                           side_effect=lambda f, t: None if confirmed[0] else (1254, 844)),
              patch.object(module.qte, 'find', return_value=None),
              patch.object(module.qte, 'unfinished', return_value=False),
              patch.object(module.reconnect, 'is_reconnecting', return_value=False),
              patch.object(module, 'player_idle', return_value=5),
              patch.object(module, 'f10_down', return_value=False)):
            gate.return_value.accept = lambda img, *a, **k: img
            listener.return_value.__enter__.return_value = watch
            self.assertFalse(task.run())
            self.assertEqual(task._hits, 1)
            now[0] += .15  # 连续第二帧确认不受待机节流阻塞
            self.assertTrue(task.run())
        self.assertEqual(clicked, [('story_confirm', (1254, 844))])

    def test_auto_mode_ignores_summary_confirm_dialog(self):
        """自动播放模式下即使出现「剧情梗概」确认框也不接手，不触发确认框 OCR。"""
        from src.tasks import StoryTask as story_task

        class Story(Probe, module.StoryAssist):
            _skips = _control_since = _stuck_tick = None
            config = {story_task.MODE: story_task.AUTO}
            seen = module.StoryAssist.seen

        task = Story()
        with (patch.object(module.story, 'skip_button', return_value=(0., None)),
              patch.object(module.story, 'in_control', return_value=False),
              patch.object(module.story, 'summary_skip', return_value=(1254, 844)) as summary,
              patch.object(module.qte, 'find', return_value=None)):
            self.assertFalse(task.seen(None))
            self.assertFalse(task.seen(None))
        summary.assert_not_called()

    def test_free_world_skips_summary_ocr_and_non_control_is_throttled(self):
        """大世界自由操作态零待机 OCR；非可操作态未命中时按最小间隔节流。"""
        from src.tasks import StoryTask as story_task
        now = [0.]

        class Story(Probe, module.StoryAssist):
            _skips = _control_since = _stuck_tick = None
            config = {story_task.MODE: story_task.SKIP}
            seen = module.StoryAssist.seen

        task = Story()
        with (patch.object(module, 'monotonic', lambda: now[0]),
              patch.object(module.story, 'skip_button', return_value=(0., None)),
              patch.object(module.story, 'in_control', return_value=True) as control,
              patch.object(module.story, 'summary_skip', return_value=None) as summary,
              patch.object(module.qte, 'find', return_value=None)):
            for _ in range(5):
                self.assertFalse(task.seen(None))
                now[0] += .15
            summary.assert_not_called()
            control.return_value = False
            self.assertFalse(task.seen(None))
            self.assertEqual(summary.call_count, 1)
            now[0] += .15
            self.assertFalse(task.seen(None))
            now[0] += .15
            self.assertFalse(task.seen(None))
            self.assertEqual(summary.call_count, 1)
            now[0] += module.SUMMARY_CHECK
            self.assertFalse(task.seen(None))
            self.assertEqual(summary.call_count, 2)

    def test_resident_fight_closes_the_mode_question_and_goes_on_waiting(self):
        """打完后弹出「模式切换」：没有战斗画面也要接手，点掉「取消」就接着等，不当成开打。"""
        shown, asked, fights = [True], [], []

        class Fight(Probe, module.CombatAssist):
            config, picture = {}, lambda self: 'box' if shown[0] else 'world'
            seen, engage = module.CombatAssist.seen, module.CombatAssist.engage

            def next_frame(self):   # 真的点击见 test_mode_prompt
                asked.append(1)
                shown[0] = False
        with patch.object(module.mode_prompt, 'cancel_button', lambda frame, _: (788, 726) if frame == 'box' else None), \
                patch.object(module.combat, 'frame_hit'), patch.object(module.combat, 'Player') as player, \
                patch.object(module.combat, 'run_combat', autospec=True, side_effect=lambda *_, **__: fights.append(1) or ''):
            player.return_value.step.return_value = {'page': 'unknown'}
            task = Fight()
            task.executor.feature_set = None
            self.assertEqual((self.run_twice(task), asked), ((False, True), [1]))
            self.assertEqual(self.run_twice(task), (False, False))
            shown[0], task.config = True, {module.BG_INPUT: True}     # 后台出招时不动真实光标，也就点不了
            task.can_run_window = lambda: True
            self.assertEqual(self.run_twice(task), (False, False))
        self.assertEqual((asked, fights), ([1], []))

    def test_f10_while_waiting_pauses_for_good(self):
        task = Probe()
        self.assertEqual(self.run_twice(task, f10=(True, True)), (False, False))
        task.executor.pause.assert_called()  # 暂停后 OK 不再调用触发器，松开 F10 也不会接手
        self.assertEqual(task.engaged, 0)

    def test_f10_stops_stuck_story_before_reading_the_screen(self):
        class Story(Probe, module.StoryAssist):
            _stuck_tick = 100
            run = module.StoryAssist.run

        task = Story()
        task.picture = MagicMock(return_value=None)
        with (patch.object(module, 'last_input_tick', return_value=100),
              patch.object(module, 'f10_down', return_value=True)):
            self.assertFalse(task.run())
        task.executor.pause.assert_called_once()
        task.picture.assert_not_called()
        self.assertEqual(task.engaged, 0)

    def test_stuck_story_waits_through_black_screen_until_control_is_confirmed(self):
        class Story(Probe, module.StoryAssist):
            _stuck_tick, _skips, _control_since = 100, 3, None
            seen, run = module.StoryAssist.seen, module.StoryAssist.run

        task = Story()
        task.picture = MagicMock(return_value=np.zeros((1080, 1920, 3), np.uint8))
        with (patch.object(module, 'last_input_tick', return_value=100),
              patch.object(module, 'f10_down', return_value=False),
              patch.object(module, 'monotonic') as now,
              patch.object(module.story, 'skip_button', return_value=(0., None)),
              patch.object(module.story, 'auto_button', return_value=(None, None)),
              patch.object(module.story, 'in_control') as control,
              patch.object(module.qte, 'find', return_value=None)):
            for at, able in [(0., True), (1., False), (10., False), (11., True)]:
                now.return_value, control.return_value = at, able
                self.assertFalse(task.run())
                self.assertEqual(task._stuck_tick, 100)
            now.return_value = 11. + module.STORY_OVER
            self.assertFalse(task.run())
            self.assertIsNone(task._stuck_tick)
            self.assertIsNone(task._skips)

    def test_story_assist_option_requires_not_in_control_and_auto_button(self):
        class Story(Probe, module.StoryAssist):
            _skips = _control_since = _stuck_tick = None
            config = {module.MODE: module.SKIP}
            seen = module.StoryAssist.seen
        task = Story()
        frame = np.zeros((1080, 1920, 3), np.uint8)
        with patch.object(module.story, 'skip_button', return_value=(0., None)), \
                patch.object(module.qte, 'find', return_value=None), \
                patch.object(module.story, 'summary_skip', return_value=None), \
                patch.object(module.story, 'option_key', return_value=(.95, (1150, 600))):
            # 无跳过按钮 + 无自动播放按钮：绝不触发（防菜单/加载页误触）
            with patch.object(module.story, 'in_control', return_value=False), \
                    patch.object(module.story, 'auto_button', return_value=(None, None)):
                self.assertFalse(task.seen(frame))
            # 无跳过按钮 + 有自动播放按钮（off 或 on）+ 非操控态：返回 True
            for auto_state in ('off', 'on'):
                with patch.object(module.story, 'in_control', return_value=False), \
                        patch.object(module.story, 'auto_button', return_value=(auto_state, (1735, 78))):
                    self.assertTrue(task.seen(frame))
            # 大世界操控态：即使有自动播放按钮和 F 选项也绝不触发
            with patch.object(module.story, 'in_control', return_value=True), \
                    patch.object(module.story, 'auto_button', return_value=('off', (1735, 78))):
                self.assertFalse(task.seen(frame))

    def test_stuck_tick_allows_keyboard_option_and_qte_without_clicking_skip(self):
        frame = np.zeros((1080, 1920, 3), np.uint8)
        state = {'in_story': True, 'in_control': False, 'auto': ('off', (1735, 78)),
                 'option': (0., None), 'qte': None}
        passed_waiting = []

        class Story(Probe, module.StoryAssist):
            _skips = _control_since = None
            _stuck_tick = 100
            config = {module.MODE: module.SKIP}
            seen = module.StoryAssist.seen
            run = module.StoryAssist.run
            engage = module.StoryAssist.engage

            def picture(self):
                return frame

            def run_loop(self, native, lease, lost_after=None, player_acting=None, *, player):
                self.engaged += 1
                passed_waiting.append(self._stuck_tick)
                self.yield_on_press = player.yield_on_press
                return 0

        task = Story()
        with patch.object(module, 'last_input_tick', return_value=100), \
                patch.object(module, 'player_idle', return_value=5), \
                patch.object(module, 'f10_down', return_value=False), \
                patch.object(module, 'PlayerInput') as listener, \
                patch.object(module.story, 'skip_button', side_effect=lambda _: (1. if state['in_story'] else 0., (1840, 78))), \
                patch.object(module.story, 'auto_button', side_effect=lambda _: state['auto']), \
                patch.object(module.story, 'in_control', side_effect=lambda _: state['in_control']), \
                patch.object(module.story, 'option_key', side_effect=lambda _: state['option']), \
                patch.object(module.qte, 'find', side_effect=lambda _: state['qte']):
            listener.return_value.__enter__.return_value = player_input.PlayerInput()
            # SKIP 模式：只有跳过按钮时仍等待用户动鼠标，不空点
            for _ in range(4):
                self.assertFalse(task.run())
            self.assertEqual(task.engaged, 0)

            # 大世界自由态或无 auto_button 时，即使 F 选项高分也不触发
            state.update({'in_story': False, 'in_control': True, 'auto': ('off', (1735, 78)),
                          'option': (.95, (1150, 600))})
            for _ in range(4):
                self.assertFalse(task.run())
            state.update({'in_story': False, 'in_control': False, 'auto': (None, None),
                          'option': (.95, (1150, 600))})
            for _ in range(4):
                self.assertFalse(task.run())
            self.assertEqual(task.engaged, 0)

            # 无跳过按钮、有 auto_button + F 选项：连续两帧后接手，并保留鼠标等待
            state.update({'in_story': False, 'in_control': False, 'auto': ('off', (1735, 78)),
                          'option': (.95, (1150, 600))})
            self.assertEqual((task.run(), task.run()), (False, True))
            self.assertEqual((task.engaged, passed_waiting), (1, [100]))
            self.assertTrue(task.yield_on_press)

            # 有跳过按钮也有 F 选项：点不动鼠标不妨碍按 F，照样接手
            state.update({'in_story': True})
            self.assertEqual((task.run(), task.run()), (False, True))
            self.assertEqual((task.engaged, passed_waiting), (2, [100, 100]))

            # 出现 QTE：首帧即可接手
            state.update({'in_story': True, 'in_control': False, 'option': (0., None), 'qte': (600, 720)})
            self.assertTrue(task.run())
            self.assertEqual((task.engaged, passed_waiting), (3, [100, 100, 100]))


class AutoPlayTests(unittest.TestCase):
    def clicks(self, sights, mode=None, touch_at=None):
        """sights：每帧 (右上角剧情按钮在不在, 圆形按钮状态)。返回点了哪些目标。touch_at：玩家从这时起在操作。"""
        import numpy as np
        from src.tasks import StoryTask as story_task
        class Over(Exception):
            pass
        now, current, clicked = [0.], [None], []
        frames = iter(sights)
        def next_frame():
            now[0] += .1
            current[0] = next(frames, None)
            if current[0] is None:
                raise Over
            return np.zeros((1080, 1920, 3), np.uint8)
        task = SimpleNamespace(config={story_task.MODE: mode or story_task.AUTO}, executor=None, next_frame=next_frame,
                               info_set=lambda *a: None, sleep=lambda s: None, notification=lambda *a, **k: None)
        native = SimpleNamespace(size=(1920, 1080), check=lambda: None,
                                 click_client=lambda name, point, guard: clicked.append(name))
        with patch.object(story_task, 'monotonic', lambda: now[0]), \
                patch.object(story_task, 'check_task_runtime'), patch.object(story_task, 'FrameGate') as gate, \
                patch.object(story_task.story, 'skip_button', lambda f: (1. if current[0][0] else 0., (1840, 78))), \
                patch.object(story_task.story, 'auto_button', lambda f: (current[0][1], (1735, 78))), \
                patch.object(story_task.story, 'option_key', lambda f: (0., None)):
            if hasattr(story_task, 'qte'):
                gate_find = patch.object(story_task.qte, 'find', lambda f: None)
                gate_find.start()
                self.addCleanup(gate_find.stop)
            gate.return_value.accept = lambda frame, *a, **k: frame
            try:
                story_task.StoryTask.run_loop(task, native, SimpleNamespace(assert_valid=lambda: None), lost_after=2.,
                                               player_acting=lambda: touch_at is not None and now[0] >= touch_at)
            except Over:
                pass
            except RuntimeError as error:
                self.assertIsNotNone(touch_at)
                self.assertTrue(any(word in str(error) for word in module.YIELD))
                clicked.append('让开')
        return clicked

    def test_player_input_before_a_story_click_yields_without_clicking(self):
        from src.tasks import StoryTask as story_task
        for mode, name in ((story_task.SKIP, 'story_skip'), (story_task.AUTO, 'story_auto')):
            self.assertIn(name, self.clicks([(True, 'off')]*5, mode))
            # 第一帧已看到按钮，等第二帧确认时玩家动了：不点，直接让开
            self.assertEqual(self.clicks([(True, 'off')]*5, mode, touch_at=.1), ['让开'])

    def test_resident_story_passes_player_input_to_the_loop(self):
        seen = []

        class Story(Probe, module.StoryAssist):
            _skips = _control_since = _stuck_tick = None
            engage = module.StoryAssist.engage

            def run_loop(self, native, lease, lost_after=None, player_acting=None, *, player):
                self.listener = player
                seen.append(player_acting())
                watch.touched = True
                seen.append(player_acting())
                return 0
        watch = SimpleNamespace(touched=False)
        with patch.object(module, 'PlayerInput') as listener:
            listener.return_value.__enter__.return_value = watch
            task = Story()
            task.engage(None, None)
        self.assertIs(task.listener, watch)
        self.assertEqual(seen, [False, True])

    def test_auto_play_is_clicked_only_while_the_story_is_on_screen(self):
        self.assertEqual(self.clicks([(True, 'off')]*5), ['story_auto'])
        # 剧情已经离开，2 秒等待期内同一位置出现相似的圆形按钮：不点
        self.assertEqual(self.clicks([(True, 'on')]*5 + [(False, 'off')]*40), [])

    def _run_story_frames(self, frames_spec, mode=None, step=.05, waiting_tick=None, summary_point=None,
                          qte_at=None, move_at=None, key_updates_tick=False, f10_at=None, takeover_at=None,
                          option_text='我知道了', queued=False):
        """每帧 (in_story, in_control, (opt_score, opt_point), 可选的自动播放状态)。帧号从 1 开始。"""
        from src.daily_flow.modules import bounty_ui
        from src.tasks import StoryTask as story_task

        class Over(Exception):
            pass

        now, current, actions = [0.], [None], []
        frames = iter(frames_spec)
        index, tick = 0, 100
        player = SimpleNamespace(touched=False, ignore_motion=False, moving=False, move_last=0.)

        def next_frame():
            nonlocal index, tick
            index += 1
            if index == takeover_at:
                player.touched = True
            if index == move_at:
                tick += 1
                player.move_last = now[0]
            now[0] += step
            current[0] = next(frames, None)
            if current[0] is None:
                raise Over
            return np.zeros((1080, 1920, 3), np.uint8)

        def keys(names, seconds, guard, release_when=None):
            nonlocal tick
            guard()
            actions.append((round(now[0], 3), 'qte' if release_when else 'key_' + '+'.join(names)))
            if key_updates_tick:
                tick += 1
            if release_when:
                release_when()

        def check():
            if index == f10_at:
                actions.append((round(now[0], 3), 'F10'))
                raise RuntimeError('按下 F10，停止本次前台操作')

        def words(_frame, _task, area):
            point = current[0][2][1]
            if area[0] != 1000 or not point:
                return []
            self.reads.append(index)
            if isinstance(option_text, dict):
                text = option_text.get(index, '')
            elif callable(option_text):
                text = option_text(len(self.reads))
            else:
                text = option_text
            return [(text, (point[0] + 200, point[1]))] if text else []

        self.reads, self.status, self.notices = [], [], []
        executor = SimpleNamespace(onetime_tasks=[SimpleNamespace(enabled=True)]) if queued else None
        task = SimpleNamespace(config={story_task.MODE: mode or story_task.SKIP}, executor=executor,
                               next_frame=next_frame, sleep=lambda s: None,
                               info_set=lambda key, value: self.status.append(value),
                               notification=lambda text, **k: self.notices.append(text))
        task._skips, task._stuck_tick = None, waiting_tick
        task.run_loop = story_task.StoryTask.run_loop.__get__(task)
        self.loop_task, self.actions = task, actions
        native = SimpleNamespace(
            size=(1920, 1080),
            check=check,
            click_client=lambda name, point, guard: actions.append((round(now[0], 3), name)),
            activity_keys=keys,
        )
        with patch.object(story_task, 'monotonic', lambda: now[0]), \
                patch.object(story_task, 'check_task_runtime'), \
                patch.object(story_task, 'FrameGate') as gate, \
                patch.object(module, 'PlayerInput') as listener, \
                patch.object(module, 'last_input_tick', lambda: tick), \
                patch.object(story_task.qte, 'monotonic', lambda: now[0]), \
                patch.object(story_task.qte, 'find', lambda f: (600, 720) if index == qte_at else None), \
                patch.object(story_task.story, 'skip_button', lambda f: (1. if current[0][0] else 0., (1840, 78))), \
                patch.object(story_task.story, 'auto_button', lambda f: (
                    current[0][3] if len(current[0]) > 3 else 'off', (1735, 78))), \
                patch.object(story_task.story, 'in_control', lambda f: current[0][1]), \
                patch.object(story_task.story, 'option_key', lambda f: current[0][2]), \
                patch.object(bounty_ui, 'read', words), \
                patch.object(story_task.story, 'summary_skip', lambda f, t: summary_point):
            gate.return_value.accept = lambda frame, *a, **k: frame
            listener.return_value.__enter__.return_value = player
            with suppress(Over):
                module.StoryAssist.engage(task, native, SimpleNamespace(assert_valid=lambda: None))
        self.frames_used = index
        return actions

    def test_option_key_comes_before_skip_and_auto_buttons(self):
        """跳过按钮和 F 选项同时出现，两种模式都先按 F，也不看能不能操作人物。选项消失后才点按钮。"""
        from src.tasks import StoryTask as story_task
        for mode, button in ((story_task.SKIP, 'story_skip'), (story_task.AUTO, 'story_auto')):
            for control in (False, True):
                with self.subTest(mode=mode, control=control):
                    frames = [(True, control, (.95, (1150, 600)))] * 4 + [(True, control, (0., None))] * 2
                    actions = self._run_story_frames(frames, mode=mode, step=.05)
                    self.assertEqual([name for _, name in actions], ['key_f', button])

    def test_skip_cooldown_does_not_block_option_key(self):
        """SKIP 模式下点完跳过后的 0.35s 冷却期内弹出 F 选项，不管跳过按钮还在不在都立即按 F。"""
        for in_story in (False, True):
            with self.subTest(in_story=in_story):
                frames = [
                    (True, False, (0., None)),
                    (True, False, (0., None)),              # t=0.10 点击 story_skip，quiet_until=0.45
                    (in_story, False, (.95, (1150, 600))),  # t=0.15 冷却期内出现选项
                    (in_story, False, (.95, (1150, 600))),  # t=0.20 连续两帧确认
                    (in_story, False, (.95, (1150, 600))),  # t=0.25 没有跳过按钮时按下前复核
                ]
                actions = self._run_story_frames(frames, step=.05)
                self.assertEqual([name for _, name in actions], ['story_skip', 'key_f'])
                self.assertLess(actions[1][0] - actions[0][0], .35)

    def test_sliding_option_without_skip_button_is_not_preempted_by_confirm(self):
        """无跳过按钮时 F 选项处于滑动入场动画，坐标差 > 4px 不应回落点别的按钮。"""
        frames = [
            (False, False, (.95, (1150, 660))),
            (False, False, (.95, (1150, 640))),
            (False, False, (.95, (1150, 620))),
            (False, False, (.95, (1150, 602))),
            (False, False, (.95, (1150, 600))),
            (False, False, (.95, (1150, 600))),   # 稳定后按 F
        ]
        actions = self._run_story_frames(frames, step=.05, summary_point=(1250, 845))
        self.assertEqual([name for _, name in actions], ['key_f'])

    def test_option_requires_story_evidence_on_both_frames_and_before_press(self):
        badge = (.95, (1150, 600))
        for state in ('on', 'off'):
            option = (False, False, badge, state)
            with self.subTest(state=state):
                self.assertEqual(self._run_story_frames([option] * 3), [(.15, 'key_f')])
        unknown = (False, False, badge, None)
        self.assertEqual(self._run_story_frames([unknown] * 4), [])
        for invalid in (unknown, (False, True, badge), (False, False, (0., None))):
            for index in range(3):
                with self.subTest(invalid=invalid, index=index):
                    frames = [option] * 3
                    frames[index] = invalid
                    self.assertEqual(self._run_story_frames(frames), [])
        for index in range(3):  # 跳过按钮中途出现，选项没动，照样按一次
            with self.subTest(skip_at=index):
                frames = [option] * 3
                frames[index] = (True, False, badge)
                self.assertEqual([name for _, name in self._run_story_frames(frames)], ['key_f'])

    def test_shop_and_cost_options_without_skip_button_are_left_to_the_player(self):
        """没有跳过按钮的普通对白可能是商店或付费。读到这类字样或一直读不清就不按，看几次后说明原因，不每帧重读。"""
        from src.tasks import StoryTask as story_task
        option = (False, False, (.95, (1150, 600)))
        for text in ('支付1000', '我想看看商品', '购买', '确认', ''):
            for mode in (story_task.SKIP, story_task.AUTO):
                with self.subTest(text=text, mode=mode):
                    self.assertEqual(self._run_story_frames([option] * 200, mode=mode, option_text=text), [])
                    self.assertEqual(len(self.reads), story_task.OPTION_TRIES)
                    self.assertIn('请自己选', self.status[-1])
                    self.assertEqual(self.notices, [])
        # 只有一次没读清：再看一遍就按
        actions = self._run_story_frames([option] * 30, option_text=lambda count: '问线索' if count > 1 else '')
        self.assertEqual(actions[0][1], 'key_f')
        self.assertGreater(actions[0][0], .8)

    def test_same_point_text_changing_to_paid_or_unreadable_on_fresh_frame_blocks_option_key(self):
        """前两帧同坐标为安全文案，按下前新帧变为付费词或看不清：必须拦截不按 F，也不绕过点其他按钮。"""
        from src.tasks import StoryTask as story_task
        badge = (.95, (1150, 600))
        for in_story in (False, True):
            for mode in (story_task.SKIP, story_task.AUTO):
                for fresh_text in ('支付1000', ''):
                    with self.subTest(in_story=in_story, mode=mode, fresh_text=fresh_text):
                        frames = [(in_story, False, badge)] * 3
                        texts = {1: '我知道了', 2: '我知道了', 3: fresh_text}
                        actions = self._run_story_frames(frames, mode=mode, option_text=texts)
                        self.assertEqual(actions, [])
                        self.assertEqual(self.reads, [3])

    def test_skip_button_with_paid_or_unreadable_option_never_presses_f_or_falls_back(self):
        """跳过按钮与付费/看不清的 F 选项同时存在时：拦截不按 F，用完次数也不改点跳过、自动或确认按钮。"""
        from src.tasks import StoryTask as story_task
        option = (True, False, (.95, (1150, 600)))
        for text in ('支付1000', '我想看看商品', '购买', '确认', ''):
            for mode in (story_task.SKIP, story_task.AUTO):
                with self.subTest(text=text, mode=mode):
                    actions = self._run_story_frames(
                        [option] * 200, mode=mode, option_text=text, summary_point=(1250, 845))
                    self.assertEqual(actions, [])
                    self.assertEqual(len(self.reads), story_task.OPTION_TRIES)
                    self.assertEqual(self.status[-1], story_task.OPTION_BLOCKED)
                    self.assertEqual(self.notices, [])
        # 无跳过按钮、阅读不清且用完重试次数时，同样保持人工选择，不回落去点确认按钮
        unreadable = (False, False, (.95, (1150, 600)))
        self.assertEqual(
            self._run_story_frames([unreadable] * 200, mode=story_task.SKIP, option_text='',
                                   summary_point=(1250, 845)), [])
        self.assertEqual(len(self.reads), story_task.OPTION_TRIES)
        self.assertEqual(self.status[-1], story_task.OPTION_BLOCKED)
        # 受阻期间偶发单帧漏认选项，也不趁机点击跳过按钮
        flicker = [(True, False, (0., None)) if i % 40 == 39 else option for i in range(200)]
        self.assertEqual(self._run_story_frames(flicker, mode=story_task.SKIP, option_text='支付1000'), [])

    def test_swallowed_option_key_is_pressed_again_a_limited_number_of_times(self):
        """按 F 被游戏吞掉：还是同一个选项就隔一会儿再按，几次都没反应才停手说明，不报错也不退出。"""
        from src.tasks import StoryTask as story_task
        badge, gone = (.95, (1150, 600)), (False, False, (0., None), None)
        for in_story in (False, True):
            option = (in_story, False, badge)
            with self.subTest(in_story=in_story):  # 只吞一次：补按后选项消失，不再按
                actions = self._run_story_frames([option] * 24 + [gone] * 10)
                self.assertEqual([name for _, name in actions], ['key_f'] * 2)
                self.assertGreaterEqual(actions[1][0] - actions[0][0], story_task.OPTION_GAP)
                self.assertEqual(self.notices, [])
        # 一直没反应：中间偶尔漏认一张也算同一个选项，次数有上限
        option = (False, False, badge)
        stuck = [gone if i % 30 == 29 else option for i in range(300)]
        self.assertEqual([name for _, name in self._run_story_frames(stuck)], ['key_f'] * story_task.OPTION_TRIES)
        self.assertEqual(self.frames_used, 301)  # 一直看到画面用完，没有提前退出
        self.assertIn('请自己选', self.status[-1])
        self.assertEqual(len(self.notices), 1)
        # 选项真的消失后再出现是下一个，重新计数
        actions = self._run_story_frames(stuck + [gone] * 15 + [option] * 4)
        self.assertEqual(len(actions), story_task.OPTION_TRIES + 1)
        # 有跳过按钮：按 F 没反应就改点跳过
        actions = self._run_story_frames([(True, False, badge)] * 120)
        self.assertEqual([name for _, name in actions][:story_task.OPTION_TRIES + 1],
                         ['key_f'] * story_task.OPTION_TRIES + ['story_skip'])
        self.assertNotIn(story_task.OPTION_STUCK, self.notices)

    def test_one_unrecognised_frame_only_delays_the_option_key(self):
        """第二张或按下前那张没认出 F、自动播放按钮：不退出，接着看，认准后按一次。"""
        option = (False, False, (.95, (1150, 600)))
        for missed in ((False, False, (0., None)), (False, False, (.95, (1150, 600)), None)):
            for index in (1, 2):
                with self.subTest(missed=missed, index=index):
                    frames = [option] * 7
                    frames[index] = missed
                    actions = self._run_story_frames(frames)
                    self.assertEqual(actions, [(round((index + 4) * .05, 3), 'key_f')])

    def test_story_waiting_for_the_player_lets_a_queued_task_start(self):
        """等玩家动鼠标或自己选时，有普通任务在排队就交出去，不能让一键日常一直等。没有卡住时照常处理剧情。"""
        skip, option = (True, False, (0., None)), (False, False, (.95, (1150, 600)))
        for frames, kwargs in (([skip] * 300, {}), ([option] * 300, {}), ([option] * 300, {'option_text': '购买'})):
            with self.subTest(frames=frames[0], **kwargs):
                self._run_story_frames(frames, **kwargs)
                self.assertEqual(self.frames_used, 301)
                self._run_story_frames(frames, queued=True, **kwargs)
                self.assertLess(self.frames_used, 130)
        actions = self._run_story_frames([option] * 3 + [skip] * 2, queued=True)
        self.assertEqual([name for _, name in actions], ['key_f', 'story_skip'])

    def test_waiting_survives_missing_icon_option_qte_confirm_and_skip(self):
        skip = (True, False, (0., None))
        option = (False, False, (.95, (1150, 600)))
        blank = (False, False, (0., None), None)
        # 第 6 帧出现 QTE，第 7 帧圆盘消失，随后确认框和跳过各出现两帧。
        frames = [skip, blank] + [option] * 3 + [blank] * 4 + [skip] * 2
        for updated in (False, True):
            with self.subTest(key_updates_tick=updated):
                actions = self._run_story_frames(frames, step=.5, waiting_tick=100, qte_at=6,
                                                 summary_point=(1250, 845), key_updates_tick=updated)
                self.assertEqual([name for _, name in actions], ['key_f', 'qte'])
                self.assertEqual(self.loop_task._stuck_tick, 102 if updated else 100)

    def test_waiting_needs_two_fresh_sightings_after_input(self):
        skip = (True, False, (0., None))
        frames = [(False, False, (0., None), None)] + [skip] * 4
        self.assertEqual(self._run_story_frames(frames, waiting_tick=100, move_at=4), [(.25, 'story_skip')])

    def test_f10_during_final_option_check_stops_before_any_input(self):
        option = (False, False, (.95, (1150, 600)))
        with self.assertRaisesRegex(RuntimeError, 'F10'):
            self._run_story_frames([option] * 5, waiting_tick=100, f10_at=3)
        self.assertEqual(self.actions, [(.15, 'F10')])

    def test_takeover_during_final_option_check_stops_before_any_input(self):
        option = (False, False, (.95, (1150, 600)))
        with self.assertRaisesRegex(RuntimeError, '手动操作'):
            self._run_story_frames([option] * 3, waiting_tick=100, takeover_at=3)
        self.assertEqual(self.actions, [])

    def test_summary_after_option_still_needs_two_frames_for_one_click(self):
        option = (False, False, (.95, (1150, 600)))
        summary = (False, False, (0., None), None)
        actions = self._run_story_frames([option] * 5 + [summary] * 4, summary_point=(1250, 845))
        self.assertEqual(actions, [(.15, 'key_f'), (.35, 'story_confirm')])

    def test_late_summary_after_third_skip_is_still_confirmed(self):
        """第三次点跳过后确认框才弹出：点击其实有效，接着点「跳过剧情」，不等玩家动鼠标。"""
        skip = (True, False, (0., None))
        for control in (False, True):
            with self.subTest(control=control):
                summary = (False, control, (0., None), None)
                actions = self._run_story_frames([skip] * 6 + [summary] * 3, step=.5, summary_point=(1250, 845))
                self.assertEqual([name for _, name in actions], ['story_skip'] * 3 + ['story_confirm'])
                self.assertIsNone(self.loop_task._stuck_tick)

    def test_three_failed_clicks_keep_waiting_when_loop_yields_to_assist(self):
        skip = (True, False, (0., None))
        blank = (False, False, (0., None), None)
        actions = self._run_story_frames([skip] * 6 + [blank] * 5, step=.5)
        self.assertEqual([name for _, name in actions], ['story_skip'] * 3)
        self.assertEqual(self.loop_task._stuck_tick, 100)

    def test_in_control_world_never_presses_option_key(self):
        """安全回归：大世界自由态（in_control=True）下，即使 option_key 高达 0.95 也绝不按 F。"""
        from src.tasks import StoryTask as story_task
        frames = [(False, True, (.95, (1150, 600)))] * 6
        self.assertEqual(self._run_story_frames(frames, mode=story_task.SKIP, step=.05), [])
        self.assertEqual(self._run_story_frames(frames, mode=story_task.AUTO, step=.05), [])

    def test_waiting_tick_blocks_auto_click_but_still_presses_option_key(self):
        """waiting_tick 等待鼠标期间不点鼠标按钮，但遇到需按 F 的选项仍正常按 F。"""
        from src.tasks import StoryTask as story_task
        frames = [
            (True, False, (0., None)),
            (True, False, (0., None)),           # 只有按钮：不点
            (True, False, (.95, (1150, 600))),
            (True, False, (.95, (1150, 600))),
            (True, False, (.95, (1150, 600))),   # AUTO 模式出现 F 选项：两帧确认 + 新帧核对后按 F
            (True, False, (0., None)),
            (True, False, (0., None)),           # 选项消失后仍不点 auto
        ]
        actions = self._run_story_frames(frames, mode=story_task.AUTO, step=.05, waiting_tick=100)
        self.assertEqual([name for _, name in actions], ['key_f'])


class StoryNudgeTests(unittest.TestCase):
    """使用真实剧情循环和 Raw Input 判定，取帧、时间、按键与点击均为替身。"""

    def simulate(self, events=(), *, mode='跳过', fail_cursor=0, before=False, duration=1.6, blink=False,
                 settle=0., standalone=None, scene=None):
        from src.tasks import StoryTask as story_task

        class Story(Probe, module.StoryAssist):
            _skips = _control_since = _stuck_tick = None
            config = {story_task.MODE: mode}
            run, engage = module.StoryAssist.run, module.StoryAssist.engage
            notification = log_info = lambda *_a, **_kw: None

            def info_set(self, key, value):
                super().info_set(key, value)
                if (value == module.NUDGE or (standalone == '子会话' and '没点上' in str(value))) and not prompted:
                    prompted.append(now[0])

        class EndOfFrames(Exception):
            pass

        task, player = Story(), player_input.PlayerInput()
        task.notification = MagicMock()
        now, tick, prompted, attempts, clicks = [100.], [10], [], [], []
        queue = list(events)
        f10 = False
        first = 100. if before else None

        def elapsed():
            start = first if before else prompted[0] if prompted else None
            return -1 if start is None else now[0] - start

        def advance(seconds):
            nonlocal f10
            now[0] += seconds
            self.assertLess(now[0], 125, '剧情没有按期退出')
            while queue and elapsed() >= queue[0][0]:
                _, event = queue.pop(0)
                tick[0] += 1
                item = player_input._Input()
                item.header.device = 1
                if event in ('key', 'key_up', 'f10'):
                    item.header.type = 1
                    item.data.keyboard.key = 0x79 if event == 'f10' else 65
                    item.data.keyboard.flags = int(event == 'key_up')
                    f10 = event == 'f10'
                else:
                    item.header.type = 0
                    buttons = {'click': 1, 'up': 2, 'right': 4, 'right_up': 8}
                    if event in buttons:
                        item.data.mouse.buttons = buttons[event]
                    else:
                        item.data.mouse.x = 70
                        if event == 'synthetic':
                            item.header.device = None
                with patch('win32gui.GetForegroundWindow', return_value=9 if event == 'elsewhere' else 8):
                    player.feed(item, now[0])

        def check():
            if f10:
                raise RuntimeError('按下 F10，停止本次前台操作')

        def frame(gate, _task, _native, guard):
            advance(.04)
            guard()
            if standalone and elapsed() >= duration:
                raise EndOfFrames  # 独立入口不设 lost_after，输入画面用完才结束模拟
            page = scene(elapsed()) if scene else 'story'
            if page == 'away':
                raise story_task.WindowTemporarilyBlocked('游戏切到后台')
            if page == 'gap':
                advance(1.)
            gate.resumed = page == 'resumed'
            return SimpleNamespace(shape=(1080, 1920, 3), page=page)

        def click(action, point, guard):
            guard()
            attempts.append(action)
            if settle and prompted:  # 光标落位到按下之间的耗时，按下前还会再核对一次
                advance(settle)
                guard()
            if len(attempts) <= fail_cursor:
                raise RuntimeError('连续多次尝试归位光标仍发生偏移，停止点击。')
            clicks.append((action, elapsed()))

        def button(image):
            if image.page != 'story' or (blink and .5 < elapsed() < .8):
                return 0., None
            return (1., (1840, 78)) if elapsed() < duration else (0., None)

        task.sleep = advance
        native = task.executor.interaction.foreground_input()
        native.check, native.click_client = check, click
        with (patch.object(module, 'PlayerInput') as listen,
              patch.object(module, 'player_idle', return_value=5),
              patch.object(module, 'f10_down', lambda: f10),
              patch.object(story_task, 'monotonic', lambda: now[0]),
              # 旧实现会读取系统输入时刻，模拟它被程序归位和切窗刷新，防止以后又用它唤醒。
              patch.object(story_task, 'last_input_tick', lambda: tick[0], create=True),
              patch.object(player_input, 'time', SimpleNamespace(monotonic=lambda: now[0])),
              patch.object(story_task, 'read_frame', frame),
              patch.object(story_task.story, 'skip_button', button),
              patch.object(story_task.story, 'in_control', lambda image: image.page in ('control', 'gap', 'resumed')),
              patch.object(story_task.story, 'auto_button', return_value=('off', (1735, 78))),
              patch.object(story_task.story, 'option_key', return_value=(0., None)),
              patch.object(story_task.story, 'summary_skip', return_value=None),
              patch.object(module.qte, 'unfinished', return_value=False),
              patch.object(module.qte, 'find', return_value=None)):
            if standalone:
                native.target = 8
                native.is_background = standalone == '后台'
                native.is_child_session = standalone == '子会话'

                def enter(watch):
                    nonlocal player
                    self.assertFalse(native.is_child_session, '子会话不能监听宿主键鼠')
                    player = watch
                    return watch

                with (patch.object(player_input.PlayerInput, '__enter__', enter),
                      patch.object(player_input.PlayerInput, '__exit__', return_value=False),
                      suppress(EndOfFrames)):
                    story_task.StoryTask.run(task)
            else:
                listen.return_value.__enter__.return_value = player
                task.run()
                task.run()
        return task, attempts, clicks

    def test_standalone_natural_end_allows_next_story_without_mouse_input(self):
        def scene(t):
            return 'control' if .1 <= t < 2.5 else 'story'

        for mode in ('跳过', '自动播放'):
            with self.subTest(mode=mode):
                task, _, clicks = self.simulate(standalone='前台', mode=mode, duration=8., scene=scene)
                self.assertEqual(len(clicks), 6)
                self.assertGreater(clicks[3][1], 2.5)
                self.assertEqual(task.notification.call_count, 2)

    def test_standalone_wait_survives_incomplete_or_interrupted_control(self):
        for interruption in ('cutscene', 'brief', 'black', 'story', 'away', 'gap', 'resumed'):
            def scene(t):
                if t < .1 or t >= 3.:
                    return 'story'
                if interruption == 'cutscene':
                    return 'black'
                if interruption == 'brief':
                    return 'control' if t < 2. else 'story'
                return interruption if 1.25 <= t < 1.5 else 'control'

            with self.subTest(interruption=interruption):
                _, attempts, _ = self.simulate(standalone='前台', duration=4., scene=scene)
                self.assertEqual(attempts, ['story_skip'] * 3)

    def test_standalone_end_restores_regular_motion_takeover(self):
        moves = [(2.5 + i / 10, 'move') for i in range(7)]
        with self.assertRaisesRegex(RuntimeError, '手动操作'):
            self.simulate(moves, standalone='前台', duration=3.5, scene=lambda t: 'control' if t >= .1 else 'story')

    def test_standalone_waits_for_real_motion_in_the_game(self):
        for mode in ('前台', '后台'):
            with self.subTest(mode=mode):
                events = [(.1, 'synthetic'), (.3, 'elsewhere'), (.85, 'move'), (.94, 'move')]
                _, _, clicks = self.simulate(events, standalone=mode)
                self.assertGreaterEqual(len(clicks), 4)
                self.assertGreater(clicks[3][1], 1.05)

    def test_standalone_does_not_retry_without_a_new_player_move(self):
        for failures in (0, 1):
            with self.subTest(failures=failures):
                _, attempted, _ = self.simulate([(.1, 'synthetic'), (.4, 'elsewhere')],
                                                standalone='后台', fail_cursor=failures)
                self.assertEqual(attempted, ['story_skip'] * (1 if failures else 3))

    def test_standalone_yields_to_real_click_or_key_and_stops_on_f10(self):
        for event in ('click', 'key', 'f10'):
            reason = 'F10' if event == 'f10' else '手动操作'
            with self.subTest(event=event), self.assertRaisesRegex(RuntimeError, reason):
                self.simulate([(.1, 'move'), (.15, event)], standalone='前台')

    def test_standalone_child_does_not_wake_on_host_input(self):
        task, attempted, _ = self.simulate([(.1, 'move'), (.2, 'click')], standalone='子会话')
        self.assertEqual(attempted, ['story_skip'] * 3)
        self.assertIn('请手动继续剧情', task.info['状态'])

    def test_nudge_motion_does_not_yield(self):
        for mode in ('跳过', '自动播放'):
            with self.subTest(mode=mode):
                task, _, clicked = self.simulate([(i / 10, 'move') for i in range(1, 9)],
                                                 mode=mode, duration=3.0)
                self.assertNotIn('先让开', task.info['状态'])
                self.assertGreaterEqual(len(clicked), 4)
                self.assertLess(clicked[3][1], 1.4)

    def test_continuous_motion_and_second_nudge_do_not_poison_later_frames(self):
        events = [(i / 10, 'move') for i in range(1, 23)] + [(2.65, 'move'), (2.71, 'move')]
        task, _, clicked = self.simulate(events, duration=4.1)
        self.assertNotIn('先让开', task.info['状态'])
        self.assertGreaterEqual(len(clicked), 4)
        self.assertGreater(clicked[3][1], 2.2)
        self.assertLess(clicked[3][1], 2.65)

    def test_nudge_while_mouse_is_moved_twice_in_quick_succession(self):
        task, _, clicked = self.simulate([(.1, 'move'), (.25, 'move')])
        self.assertNotIn('先让开', task.info['状态'])
        self.assertGreaterEqual(len(clicked), 4)
        self.assertLess(clicked[3][1], 1.)

    def test_movement_between_confirmation_and_press_cancels_only_that_click(self):
        for mode in ('跳过', '自动播放'):
            with self.subTest(mode=mode):
                task, attempts, clicks = self.simulate([(.1, 'move'), (.5, 'move')], mode=mode, duration=1.3, settle=.2)
                self.assertNotIn('先让开', task.info['状态'])
                self.assertEqual(len(attempts), len(clicks)+1)  # 只作废正在准备的那一次
                self.assertGreater(clicks[3][1], .65)  # 停稳后重新确认两帧才点

    def test_key_or_f10_between_confirmation_and_press_still_stops(self):
        for event in ('key', 'click', 'f10'):
            with self.subTest(event=event):
                task, attempts, clicks = self.simulate([(.1, 'move'), (.5, event)], settle=.2)
                self.assertEqual((len(attempts), len(clicks)), (4, 3))
                self.assertIn('F10' if event == 'f10' else '先让开', task.info['状态'])

    def test_new_prompt_cannot_reuse_the_previous_movement(self):
        _, attempted, _ = self.simulate([(.1, 'move')], duration=3.6)
        self.assertEqual(attempted, ['story_skip'] * 6)

    def test_repeated_cursor_failure_needs_another_move(self):
        task, attempts, clicks = self.simulate([(.15, 'move'), (1., 'synthetic')], fail_cursor=2)
        self.assertEqual((attempts, clicks), (['story_skip'] * 2, []))
        self.assertNotIn('先让开', task.info['状态'])

    def test_injected_motion_and_brief_missing_button_do_not_wake_wait(self):
        _, attempted, _ = self.simulate([(.6, 'synthetic')], blink=True)
        self.assertEqual(attempted, ['story_skip'] * 3)

    def test_button_or_key_after_motion_during_grace_yields_even_if_already_released(self):
        for event, release in [('key', 'key_up'), ('right', 'right_up'), ('click', 'up')]:
            with self.subTest(event=event):
                task, _, clicked = self.simulate([(.1, 'move'), (.58, 'move'), (.6, event), (.61, release)])
                self.assertIn('先让开', task.info['状态'])
                self.assertEqual(len(clicked), 4)

    def test_second_movement_started_during_grace_can_finish(self):
        events = [(.1, 'move')] + [(.8 + i / 10, 'move') for i in range(19)]
        task, _, clicked = self.simulate(events, mode='自动播放', duration=3.4)
        self.assertNotIn('先让开', task.info['状态'])
        self.assertEqual(len(clicked), 5)
        self.assertGreater(clicked[4][1], 2.6)

    def test_grace_expires_before_later_continuous_motion(self):
        task, _, clicked = self.simulate([(.1, 'move')] + [(1.6 + i / 10, 'move') for i in range(6)],
                                        mode='自动播放', fail_cursor=1, duration=3.)
        self.assertIn('先让开', task.info['状态'])
        self.assertEqual(len(clicked), 1)

    def test_f10_during_outer_wait_pauses_without_a_tick_change(self):
        class Story(Probe, module.StoryAssist):
            _stuck_tick = 50
            run = module.StoryAssist.run

        task = Story()
        with patch.object(module, 'last_input_tick', return_value=50), patch.object(module, 'f10_down', return_value=True):
            self.assertFalse(task.run())
        task.executor.pause.assert_called_once()
        self.assertEqual(task.engaged, 0)

    def test_cursor_failure_requires_new_motion(self):
        _, attempted, clicked = self.simulate(fail_cursor=1)
        self.assertEqual((attempted, clicked), (['story_skip'], []))

    def test_motion_then_click_or_key_yields(self):
        for event in ('click', 'key'):
            with self.subTest(event=event):
                task, _, clicked = self.simulate([(.1, 'move'), (.15, event)])
                self.assertIn('先让开', task.info['状态'])
                self.assertEqual(len(clicked), 3)

    def test_click_yields_but_only_real_motion_clears_the_nudge(self):
        for moved in (False, True):
            events = [(.1, 'move'), (.15, 'click')] if moved else [(.15, 'click')]
            with self.subTest(moved=moved), patch.object(module, 'last_input_tick', return_value=12):
                task, _, clicks = self.simulate(events)
                self.assertIn('先让开', task.info['状态'])
                self.assertEqual(len(clicks), 3)
                self.assertEqual(task._stuck_tick, None if moved else 12)
                self.assertEqual(task._waiting_move is None, moved)

                # 松手后系统输入时刻没再变，分别只出现跳过或确认框。
                with (patch.object(module.story, 'skip_button', return_value=(1., (1840, 78))) as button,
                      patch.object(module.story, 'in_control', return_value=False),
                      patch.object(module.story, 'auto_button', return_value=(None, None)),
                      patch.object(module.story, 'option_key', return_value=(0., None)),
                      patch.object(module.story, 'summary_skip', return_value=(1254, 844)),
                      patch.object(module.qte, 'find', return_value=None)):
                    self.assertEqual(module.StoryAssist.seen(task, True), moved)
                    button.return_value = (0., None)
                    self.assertEqual(module.StoryAssist.seen(task, True), moved)

    def test_nudge_still_honours_f10(self):
        task, _, clicked = self.simulate([(.1, 'f10')])
        task.executor.pause.assert_called_once()
        self.assertEqual(len(clicked), 3)

    def test_normal_continuous_motion_still_yields(self):
        task, _, clicked = self.simulate([(i / 10, 'move') for i in range(1, 7)], before=True)
        self.assertIn('先让开', task.info['状态'])
        self.assertLess(len(clicked), 3)


class PlayerInputTests(unittest.TestCase):
    def item(self, kind, device=1, **data):
        item = player_input._Input()
        item.header.type, item.header.device = kind, device
        part = item.data.mouse if kind == 0 else item.data.keyboard
        for name, value in data.items():
            setattr(part, name, value)
        return item

    def acting(self, *items, until=None):
        """items：(时刻, 输入)。返回最后（或 until 时刻）算不算玩家要接管。"""
        watch = player_input.PlayerInput()
        for at, item in items:
            watch.feed(item, 100+at)
        self.watch = watch
        return watch.acting(100+(items[-1][0] if until is None else until))

    def tap(self, at, key=0x57, **more):
        return (at, self.item(1, key=key, **more)), (at+.08, self.item(1, key=key, flags=1, **more))

    def test_story_exceptions_do_not_change_other_listeners(self):
        story, combat = player_input.PlayerInput(), player_input.PlayerInput()
        story.ignore_motion = story.yield_on_press = True
        for listener in (story, combat):
            for i in range(5):
                listener.feed(self.item(0, x=60), 100 + i / 10)
        self.assertFalse(story.acting(100.5))
        self.assertTrue(combat.acting(100.5))
        combat = player_input.PlayerInput()
        for listener in (story, combat):
            listener.feed(self.item(0, buttons=1, x=60), 101.)
        self.assertTrue(story.acting(101.))
        self.assertFalse(combat.acting(101.))

    def test_one_or_two_accidental_touches_do_not_take_over(self):
        self.assertFalse(self.acting(*self.tap(0), until=5))
        self.assertFalse(self.acting(*self.tap(0), *self.tap(.3, key=0x51), until=5))
        self.assertFalse(self.acting(*self.tap(0), *self.tap(2), *self.tap(4), until=9))
        self.assertFalse(self.acting((0, self.item(0, buttons=1)), (.1, self.item(0, buttons=2)), until=5))
        self.assertFalse(self.acting(*[(i*.01, self.item(0, x=60)) for i in range(10)], until=5))  # 碰到鼠标，一下就停
        self.assertFalse(self.acting(*[(i*.2, self.item(0, x=60)) for i in range(20)], until=9))  # 断断续续地抖

    def test_holding_repeating_or_turning_takes_over(self):
        self.assertFalse(self.acting((0, self.item(1, key=0x57)), until=.3))
        self.assertTrue(self.acting((0, self.item(1, key=0x57)), until=.4))
        self.assertTrue(self.acting((0, self.item(0, buttons=4)), until=.4))
        self.assertTrue(self.acting(*self.tap(0), *self.tap(.3), *self.tap(.6)))
        self.assertTrue(self.acting(*[(i*.01, self.item(0, x=-10)) for i in range(40)]))

    def test_touched_follows_a_key_that_is_still_held(self):
        watch = player_input.PlayerInput()
        with patch.object(player_input.time, 'monotonic', side_effect=[100.3, 100.4]):
            watch.feed(self.item(1, key=0x57), 100)
            self.assertEqual((watch.touched, watch.touched), (False, True))

    def test_key_repeat_is_one_press(self):
        self.assertFalse(self.acting(*[(i*.03, self.item(1, key=0x57)) for i in range(8)], until=.3))

    def test_simulated_input_and_hotkeys_do_not_count(self):
        self.assertFalse(self.acting((0, self.item(1, device=None, key=0x57)),
                                     *[(i*.01, self.item(0, device=None, buttons=1, x=90)) for i in range(40)], until=5))
        self.assertFalse(self.acting((0, self.item(1, key=0x79)), until=5))

    def test_left_click_is_reported_once_so_attack_can_be_held_again(self):
        self.acting((0, self.item(0, buttons=1)), (.1, self.item(0, buttons=2)))
        self.assertEqual((self.watch.take_click(), self.watch.take_click()), (True, False))


if __name__ == '__main__':
    unittest.main()
