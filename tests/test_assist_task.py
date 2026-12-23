import unittest
from types import SimpleNamespace
from unittest.mock import MagicMock, patch

try:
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

    def test_f10_while_waiting_pauses_for_good(self):
        task = Probe()
        self.assertEqual(self.run_twice(task, f10=(True, True)), (False, False))
        task.executor.pause.assert_called()  # 暂停后 OK 不再调用触发器，松开 F10 也不会接手
        self.assertEqual(task.engaged, 0)


class PlayerInputTests(unittest.TestCase):
    def item(self, kind, device=1, **data):
        item = player_input._Input()
        item.header.type, item.header.device = kind, device
        part = item.data.mouse if kind == 0 else item.data.keyboard
        for name, value in data.items():
            setattr(part, name, value)
        return item

    def touched(self, *items, step=.01):
        watch = player_input.PlayerInput()
        for i, item in enumerate(items):
            watch.feed(item, 100+i*step)
        return watch.touched

    def test_keys_buttons_and_mouse_movement_count(self):
        self.assertTrue(self.touched(self.item(1, key=0x57)))
        self.assertTrue(self.touched(self.item(0, buttons=1)))
        self.assertTrue(self.touched(*[self.item(0, x=-3)]*5))

    def test_simulated_input_key_release_tremor_and_hotkeys_do_not_count(self):
        self.assertFalse(self.touched(self.item(1, device=None, key=0x57), self.item(0, device=None, buttons=1, x=500)))
        self.assertFalse(self.touched(self.item(1, key=0x57, flags=1), self.item(1, key=0x79)))
        self.assertFalse(self.touched(*[self.item(0, x=2)]*20, step=.2))


if __name__ == '__main__':
    unittest.main()
