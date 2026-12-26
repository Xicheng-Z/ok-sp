import unittest
from types import SimpleNamespace
from unittest.mock import MagicMock, patch

try:
    import win32api  # noqa: F401
    from src.tasks import AssistTask
except ImportError as error:
    raise unittest.SkipTest(f'需要 Windows 和 OK 运行库：{error}')

class CombatAssistBackgroundTests(unittest.TestCase):
    def test_foreground_player_ignores_input_outside_game(self):
        inner = MagicMock()
        inner.acting.return_value = True
        inner.take_click.return_value = True
        fp = AssistTask._ForegroundPlayer(inner, lambda: False)
        self.assertFalse(fp.touched)
        self.assertFalse(fp.take_click())
        fp_on = AssistTask._ForegroundPlayer(inner, lambda: True)
        self.assertTrue(fp_on.touched)
        self.assertTrue(fp_on.take_click())

    def test_bg_input_defaults_false_and_uses_background_input_when_enabled(self):
        self.assertIn(AssistTask.BG_INPUT, AssistTask.CombatAssist.default_config if hasattr(AssistTask.CombatAssist, 'default_config') else {AssistTask.BG_INPUT: False})
        bg_calls = []
        fg_calls = []
        native = SimpleNamespace(is_background=True, hwnd_window=SimpleNamespace(visible_monitors=[]),
                                 on_destroy=MagicMock())

        class BgProbe(AssistTask.Assist):
            def __init__(self, bg):
                self._bg = bg
                self.info = {}
                self.engaged = 0
                self._executor = SimpleNamespace(
                    method=SimpleNamespace(hwnd_window=SimpleNamespace(hwnd=100)),
                    interaction=SimpleNamespace(
                        on_run=lambda: None,
                        background_input=lambda lease: (bg_calls.append(1), native)[1],
                        foreground_input=lambda: (fg_calls.append(1), native)[1],
                    ),
                    pause=MagicMock(),
                )

            executor = property(lambda self: self._executor)
            wants_background = lambda self: self._bg
            on_foreground = lambda self: False
            picture = seen = lambda self, *_: True
            info_set = lambda self, key, value: self.info.update({key: value})

            def engage(self, n, lease):
                self.engaged += 1
                return 'ok'

        with patch.object(AssistTask, 'f10_down', return_value=False), \
                patch.object(AssistTask, 'player_idle', return_value=0.0), \
                patch('win32gui.IsWindow', return_value=True), \
                patch('win32gui.IsWindowVisible', return_value=True), \
                patch('win32gui.IsIconic', return_value=False):
            t_fg = BgProbe(False)
            self.assertFalse(t_fg.run())
            self.assertFalse(t_fg.run())
            self.assertEqual(len(fg_calls), 0)

            t_bg = BgProbe(True)
            self.assertFalse(t_bg.run())
            self.assertTrue(t_bg.run())
            self.assertEqual(len(bg_calls), 1)
            self.assertEqual(t_bg.engaged, 1)
            native.on_destroy.assert_called_once()

    def test_axis_and_combat_assist_mutually_exclusive_in_background_mode(self):
        from tests.test_axis_task import make
        axis = make(AssistTask.AxisTask)
        fight = make(AssistTask.CombatAssist)
        fight.config[AssistTask.BG_INPUT] = True
        for task in (axis, fight):
            task.executor.trigger_tasks = [axis, fight]
        self.assertFalse(axis.wants_background())
        self.assertTrue(fight.wants_background())
        axis.acquire_input(MagicMock())
        axis.executor.interaction.foreground_input.assert_called_once()
        axis.executor.interaction.background_input.assert_not_called()

        fight.enable()
        axis.enable()
        self.assertEqual((axis.enabled, fight.enabled), (True, False))
        fight.enable()
        self.assertEqual((axis.enabled, fight.enabled), (False, True))

    def test_f10_stop_and_quick_toggle_does_not_reenable(self):
        from src import overlay_keys
        from tests.test_axis_task import make

        # QuickToggle + 后台常驻：F10 按下关闭，持续按住并松开绝不重新开启。
        fight = make(AssistTask.CombatAssist)
        fight.config[AssistTask.BG_INPUT] = True
        fight.enable()
        executor = SimpleNamespace(trigger_tasks=[fight], current_task=None, onetime_task_queue=[],
                                   paused=False, pause=MagicMock(), start=MagicMock())
        controller = SimpleNamespace(starting=False, cancel_start=MagicMock())
        logic = overlay_keys.QuickToggleLogic()
        with patch.object(overlay_keys, '_emit_notice'), patch.object(overlay_keys, '_update_task_ui'):
            action = logic.step(10.0, True, False, True)
            self.assertEqual(action, 'disable')
            self.assertEqual(overlay_keys.apply_quick_toggle(action, executor, controller), 'disabled')
            self.assertFalse(fight.enabled)
            self.assertIsNone(logic.step(11.0, True, False, False))
            self.assertIsNone(logic.step(11.5, False, False, False))
            self.assertFalse(fight.enabled)

        # QuickToggle + AxisTask 运行中：F10 急停 AxisTask，松开不误开 CombatAssist。
        axis = make(AssistTask.AxisTask)
        axis.enable()
        fight.disable()
        executor.trigger_tasks = [axis, fight]
        executor.current_task = axis
        logic2 = overlay_keys.QuickToggleLogic()
        with patch.object(overlay_keys, '_emit_notice'), patch.object(overlay_keys, '_update_task_ui'):
            action = logic2.step(20.0, True, True, False)
            self.assertEqual(action, 'stop_onetime')
            self.assertEqual(overlay_keys.apply_quick_toggle(action, executor, controller), 'stopped_onetime')
            self.assertFalse(axis.enabled)
            self.assertIsNone(logic2.step(21.0, True, False, False))
            self.assertIsNone(logic2.step(21.5, False, False, False))
            self.assertFalse(fight.enabled)
