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

    def acting(self, *items, until=None):
        """items：(时刻, 输入)。返回最后（或 until 时刻）算不算玩家要接管。"""
        watch = player_input.PlayerInput()
        for at, item in items:
            watch.feed(item, 100+at)
        self.watch = watch
        return watch.acting(100+(items[-1][0] if until is None else until))

    def tap(self, at, key=0x57, **more):
        return (at, self.item(1, key=key, **more)), (at+.08, self.item(1, key=key, flags=1, **more))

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
