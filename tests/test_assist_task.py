import unittest
from types import SimpleNamespace
from unittest.mock import MagicMock, patch

try:
    import win32api  # noqa: F401
    from src.tasks import AssistTask as module
except ImportError as error:
    raise unittest.SkipTest(f'需要 Windows 和 OK 运行库：{error}')
from src.daily_flow.window_retry import blocked


class Probe(module.Assist):
    def __init__(self, error=None):
        self.engaged, self.error, self.info = 0, error, {}
        monitors = []
        native = SimpleNamespace(hwnd_window=SimpleNamespace(visible_monitors=monitors))
        self._executor = SimpleNamespace(interaction=SimpleNamespace(on_run=lambda: None, foreground_input=lambda: native), pause=MagicMock())

    executor = property(lambda self: self._executor)
    on_foreground = picture = seen = lambda self, *_: True
    info_set = lambda self, key, value: self.info.update({key: value})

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

    def test_player_input_or_covered_window_only_steps_aside(self):
        for error in (blocked('所选窗口不在前台，已停止输入。'), RuntimeError('检测到手动技能按键，停止战斗任务'),
                      RuntimeError('限时战斗任务达到总超时')):
            task = Probe(error)
            self.run_twice(task)
            self.assertIn('先让开', task.info['状态'])
            task.executor.pause.assert_not_called()

    def test_f10_pauses_and_other_errors_are_reported(self):
        task = Probe(RuntimeError('按下 F10，停止本次前台操作'))
        self.run_twice(task, f10=(False, False, True))
        task.executor.pause.assert_called_once()
        with self.assertRaisesRegex(RuntimeError, '普攻释放失败'):
            self.run_twice(Probe(RuntimeError('普攻释放失败，停止战斗任务')))

    def test_failed_story_click_waits_for_the_mouse_instead_of_switching_off(self):
        class Story(Probe, module.StoryAssist):
            _stuck_tick = None
            log_info = lambda self, text: None
            run = lambda self: module.StoryAssist.run(self)
        with patch.object(module, 'last_input_tick', return_value=100) as tick, \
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

    def test_story_ends_only_after_control_is_back(self):
        class Story(Probe, module.StoryAssist):
            _skips = _control_since = _stuck_tick = None
            seen, engage = module.StoryAssist.seen, module.StoryAssist.engage
            run_loop = lambda self, *_, **__: 1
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


if __name__ == '__main__':
    unittest.main()
