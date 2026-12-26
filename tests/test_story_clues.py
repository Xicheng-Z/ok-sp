"""用会随按键换视角的假观察页跑自动剧情，不连游戏。"""
from types import SimpleNamespace as NS
import unittest
from unittest.mock import patch

try:
    import numpy as np
    from src.tasks import AssistTask as assist, StoryTask as task
except ImportError as error:
    raise unittest.SkipTest(f'需要 OK 运行库：{error}')

from src.daily_flow.failure import Kind, known_cause
from src.daily_flow.modules import bounty_ui as ui, story


class WatchTests(unittest.TestCase):
    def setUp(self):
        self.now, self.idle = 0., 5.
        self.inputs, self.logs = [], []
        self.view = self.turn = self.frames = 0
        self.visible, self.close, self.collect = True, True, True
        self.f10 = self.released = False
        self.left = {700: (1, 0), 900: (3, 0), 1100: (3, 0)}
        self.total = len(self.left)
        self.player = assist.PlayerInput()
        self.change = self.during = lambda: None
        self.overlay = ''
        self.native = NS(size=(1920, 1080), check=self.check, run=self.move, click_client=self.click,
                         activity_keys=self.option, on_destroy=lambda: None, point=None)
        executor = NS(scene=None, paused=False, check_enabled=lambda **kw: None,
                      interaction=NS(on_run=lambda: None, foreground_input=lambda: self.native))
        executor.pause = lambda: setattr(executor, 'paused', True)
        self.task = t = assist.StoryAssist(executor=executor, app=None)
        t.config = dict(t.default_config)
        t.ocr, t.sleep = self.ocr, self.sleep
        t.info_set, t.on_foreground = t.info.__setitem__, lambda: True
        t.picture = t.next_frame = self.capture
        for owner, methods in (
            (assist, dict(monotonic=lambda: self.now, f10_down=lambda: self.f10, player_idle=lambda: self.idle)),
            (task, dict(monotonic=lambda: self.now)),
            (task.log_overlay, dict(push=lambda text, grade: self.logs.append(text))),
            (task.qte, dict(find=lambda f: None, unfinished=lambda f: False)),
            (story, dict(skip_button=lambda f: (1. if self.overlay in ('跳过', '选项') else 0., (1840, 78)),
                         option_key=lambda f: (1. if self.overlay in ('选项', '只有选项') else 0., (1100, 600)),
                         in_control=lambda f: not self.visible)),
            (story.street_vision, dict(can_expose=lambda f: self.overlay == '揭发')),
            (ui, dict(eyes=self.eyes)),
        ):
            self.enterContext(patch.multiple(owner, **methods))
        listener = self.enterContext(patch.object(assist, 'PlayerInput'))
        listener.return_value.__enter__.return_value = self.player

    def capture(self):
        self.frames += 1
        self.assertLess(self.frames, 500)
        self.now += .05
        self.change()
        return np.empty((1080, 1920, 3), np.uint8)

    def sleep(self, seconds):
        self.now += seconds

    def check(self):
        if self.f10:
            raise RuntimeError('按下 F10，停止本次前台操作')

    def ocr(self, frame, **kw):
        def area(box):
            return frame.shape[:2] == (box[3]-box[1], box[2]-box[0])
        if self.overlay == '对白' and area(story.DIALOGUE):
            return [NS(name='找到什么了？')]
        if self.visible and not self.left and area(ui.BUTTON_AREA):
            return [NS(name=ui.FINISH, x=160, y=20, width=80, height=20)]
        if self.visible and self.left and area(ui.CLUE_AREA):
            return [NS(name=f'线索 {self.total-len(self.left)}/{self.total}', x=0, y=0, width=50, height=20)]
        return []

    def eyes(self, frame):
        self.assertTrue(self.visible)
        self.assertFalse(self.overlay)
        return [(x, 500) for x, angle in self.left.items() if angle == (self.view, self.turn)]

    def move(self, keys, seconds, guard, release_when):
        from src.daily_flow.camera_turn import check_run
        check_run(keys, seconds, release_when)
        self.assertEqual(seconds, .4)
        guard()
        self.assertFalse(self.overlay)
        key, = keys
        self.inputs.append(key)
        try:
            self.during()
            guard()
            self.view = min(6, max(0, self.view + (key == 's') - (key == 'w')))
            self.turn += (key == 'd') - (key == 'a')
            self.now += seconds
        finally:
            self.released = True

    def click(self, name, point, guard):
        self.native.point = None
        guard()
        self.native.point = point
        guard()
        self.inputs.append((name, point))
        if name == 'story_clue':
            self.assertIn(point, self.eyes(None))
            if self.collect:
                del self.left[point[0]]
        elif name == 'story_finish':
            self.assertFalse(self.left)
            self.assertEqual(point, (1640, 985))
            self.visible = not self.close
        else:
            self.assertEqual((name, self.overlay), ('story_skip', '跳过'))
            self.overlay = ''

    def option(self, keys, seconds, guard):
        guard()
        self.assertEqual((keys, self.overlay), (('f',), '选项'))
        self.inputs.append('f')
        self.overlay = ''

    def engage(self):
        self.assertFalse(self.task.run())
        self.assertTrue(self.task.run())

    def test_person_and_two_eyes_in_the_same_view(self):
        self.engage()
        self.assertEqual(self.inputs, ['s', ('story_clue', (700, 500)), 's', 's', ('story_clue', (900, 500)),
                                       ('story_clue', (1100, 500)), ('story_finish', (1640, 985))])
        self.assertFalse(self.visible)
        self.assertFalse(self.task.observation.leave)  # 复核到了新画面
        self.assertEqual(self.logs, [])

    def test_back_of_object_in_auto_play(self):
        self.task.config[task.MODE] = task.AUTO
        self.left = {700: (0, 6), 900: (1, 6)}
        self.engage()
        self.assertEqual(self.inputs, list('s'*6 + 'w'*9 + 'ddsw'*2 + 'dd') + [
            ('story_clue', (700, 500)), 's', ('story_clue', (900, 500)), ('story_finish', (1640, 985))])

    def test_bad_reading_or_one_finish_is_not_enough(self):
        self.left = {700: (0, 0)}
        self.total = 2
        self.assertFalse(self.task.run())
        self.total = 3
        self.assertFalse(self.task.run())
        self.close = False
        def change():
            if self.frames == 4:
                self.left = {}
            if self.frames == 5:
                self.left = {700: (0, 0)}
        self.change = change
        self.assertTrue(self.task.run())
        self.assertEqual(self.inputs, [('story_clue', (700, 500)), ('story_finish', (1640, 985))])
        for _ in range(5):
            self.assertFalse(self.task.run())
        self.assertTrue(self.task.observation.leave)

    def test_player_takes_over_during_key_then_waits_for_quiet(self):
        self.during = lambda: self.player.taps.append(self.now)
        self.engage()
        self.assertTrue(self.released)
        self.assertEqual(self.inputs, ['s'])
        self.player.taps.clear()
        self.during = lambda: None
        self.idle = .9
        for _ in range(3):
            self.assertFalse(self.task.run())
        self.idle = 1.
        self.assertTrue(self.task.run())
        self.assertFalse(self.visible)

    def test_f10_while_holding_a_key(self):
        self.during = lambda: setattr(self, 'f10', True)
        self.engage()
        self.assertTrue(self.task.executor.paused and self.released)
        self.assertEqual(self.inputs, ['s'])

    def test_closed_between_frames(self):
        self.change = lambda: setattr(self, 'visible', self.frames < 6)
        self.engage()
        self.assertEqual((self.inputs, self.logs), (['s'], []))

    def test_closes_as_cursor_arrives(self):
        self.left = {700: (0, 0)}
        self.change = lambda: setattr(self, 'visible', self.native.point is None)
        self.engage()
        self.assertEqual(self.inputs, [])

    def test_mouse_moved_before_press(self):
        self.left = {700: (0, 0)}
        def change():
            if self.native.point:
                self.player.move_last = self.now
        self.change = change
        self.engage()
        self.assertEqual(self.inputs, [])
        self.assertIn('先让开', self.task.info['状态'])

    def test_text_or_options_interrupt_then_confirm_again(self):
        def change():
            self.overlay = {4: '对白', 6: '只有选项', 8: '揭发', 10: '选项', 11: '选项'}.get(self.frames, '')
            if self.inputs == ['f']:
                self.overlay = '跳过'
        self.change = change
        self.engage()
        self.assertEqual(self.inputs[:3], ['f', ('story_skip', (1840, 78)), 's'])
        self.assertFalse(self.visible)

    def test_street_eye_without_counter_and_switch_off(self):
        self.left = {700: (0, 0)}
        self.visible = False
        for _ in range(4):
            self.assertFalse(self.task.run())
        self.visible = True
        self.task.config['自动查线索'] = False
        for _ in range(4):
            self.assertFalse(self.task.run())
        self.assertEqual(self.inputs, [])

    def test_both_turns_exhausted_then_wait_for_close(self):
        self.left = {700: (0, 99), 900: (0, 99)}
        self.engage()
        self.assertEqual(self.inputs, list('s'*6 + 'w'*9 + 'ddsw'*6 + 'aasw'*6))
        self.visible = False
        self.assertFalse(self.task.run())  # 漏读一次
        self.visible = True
        self.left = {}
        for _ in range(5):
            self.assertFalse(self.task.run())
        self.assertEqual(self.logs, ['还差 2 条线索没找到，请手动看一下'])
        self.assertEqual(known_cause(self.logs[0]).kind, Kind.PARTIAL)
        self.visible = False
        for _ in range(3):
            self.now += .3
            self.assertFalse(self.task.run())
        self.visible = True
        self.engage()
        self.assertFalse(self.visible)

    def test_time_limit(self):
        self.during = lambda: self.sleep(60)
        self.engage()
        self.assertEqual(self.inputs, ['s'])
        self.assertEqual(self.logs, ['还差 3 条线索没找到，请手动看一下'])

    def test_slow_recognition_uses_up_the_last_second_before_input(self):
        with patch.object(ui, 'eyes', new=lambda frame: self.sleep(60) or []):
            self.engage()
        self.assertEqual(self.inputs, [])
        self.assertEqual(self.logs, ['还差 3 条线索没找到，请手动看一下'])

    def test_thirty_clicks(self):
        self.left, self.collect = {700: (0, 0)}, False
        self.engage()
        self.assertEqual(self.inputs, [('story_clue', (700, 500))]*30)
        self.assertEqual(self.logs, ['还差 1 条线索没找到，请手动看一下'])
