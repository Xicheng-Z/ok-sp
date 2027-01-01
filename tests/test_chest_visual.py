"""普通箱离线回放。合成图形和提示，输入只记事件，沿用实际地标、跟踪与未确认逻辑。"""
from dataclasses import replace
from types import SimpleNamespace
from unittest.mock import patch

import cv2

from src.daily_flow import key_vision
from src.daily_flow.actions import ActionGateway
from src.daily_flow.modules.exploration import chest_open, chest_view, step_scene
from src.daily_flow.modules.exploration.chest_visual import Evidence, VisualEyes
from tests import test_chest_open as opens, test_chest_watch as watches
from tests.test_chest_read import CHEST, KEY, Task, picture, row
from tests.test_chest_shape import draw

RECEIPT = tuple(row('物品甲', 10) + row('物品乙', 100, 1))


class VisualTests(opens.Scene):
    frame, ground = watches.WatchCase.frame, watches.GROUND

    def setUp(self):
        super().setUp()
        watches.WatchCase.setUp(self)
        self.enterContext(patch.object(chest_view, 'Watch', new=watches.start))
        self.enterContext(patch.object(step_scene, '_blocked', new=lambda frame, task, ring: None))
        self.enterContext(patch.object(step_scene.street_vision, 'read_ring', new=lambda frame: None))
        self.task = Task(KEY, CHEST)
        self.hud = picture()
        f = key_vision._f_key()
        self.hud[548:548+len(f), 928:928+f.shape[1]] = f
        self.proof = Evidence('west', True, True, True)
        self.eyes = self.find()
        self.assertIsNotNone(self.eyes)

    def find(self):
        return VisualEyes.find(self.task, 'west', self.scene(),
                               verify=lambda frame, box: replace(self.proof, sent=self.sent))

    def scene(self, *, gone=False, dx=0):
        image = self.frame(gone=(watches.TARGET, watches.OTHER), dx=dx)
        if not gone:
            image[420:866, 425:735] //= 4
            draw(image)
            image[530:600, 900:1350] = self.hud[530:600, 900:1350]
        return image

    def test_not_wired(self):
        self.assertEqual(opens.NotWiredTests.mentions('chest_visual'), set())
        self.assertEqual(opens.NotWiredTests.mentions('chest_shape'), {'chest_visual.py', 'chest_silver.py'})
        self.assertEqual(opens.NotWiredTests.mentions('chest_silver'), {'chest_site.py'})
        self.assertEqual(opens.NotWiredTests.mentions('chest_site'), set())

    def test_bad_frame_cannot_start_or_resume(self):
        frame = self.scene()[:975]
        self.assertIsNone(VisualEyes.find(self.task, 'west', frame, verify=lambda *_: self.proof))
        self.assertFalse(self.eyes(frame).clear)
        self.assertFalse(self.eyes(self.scene()).clear)

    def test_required_proof(self):
        for proof in (Evidence('west'), replace(self.proof, target_id='east'), replace(self.proof, free=False),
                      replace(self.proof, ordinary_without_conditions=False), replace(self.proof, unobstructed=False)):
            with self.subTest(proof=proof):
                eyes = self.find()
                self.proof = proof
                self.assertFalse(eyes(self.scene()).clear)
                self.proof = Evidence('west', True, True, True)
                self.assertFalse(eyes(self.scene()).clear)

    def test_old_rewards_and_extra_marks(self):
        for failure in ('price', 'lock', 'old', 'missing', 'second'):
            with self.subTest(failure=failure):
                eyes, frame = self.find(), self.scene()
                self.task.words = KEY, CHEST
                if failure == 'price':
                    frame[555:575, 1190:1200] = 225
                elif failure == 'lock':
                    frame[550:570, 1010:1040] = 0
                elif failure == 'old':
                    self.task.words += RECEIPT
                elif failure == 'missing':
                    frame[540:590, 910:980] = 20
                elif failure == 'second':
                    draw(frame, 1500)
                self.assertIsNone(eyes(frame).prompt)

    def replay(self, scenario):
        clock = [10.]
        executor = SimpleNamespace(_last_frame_time=10.)

        def next_frame():
            executor._last_frame_time += .35
            clock[0] += .35
            self.reads += 1
            self.reads_after += int(self.sent)
            n = self.reads_after
            gone = n > 2
            frame = self.scene(gone=gone, dx=24 if gone and scenario == 'move' else 0)
            self.task.words = (KEY, CHEST) if not gone else ()
            if n >= 4 and scenario != 'missing':
                self.task.words = RECEIPT
                if scenario == 'conflict' and n > 5:
                    self.task.words = tuple(row('物品甲', 11) + row('物品乙', 100, 1))
            if scenario == 'return' and n == 7:
                frame = self.scene()
            if scenario == 'cover' and n == 5:
                self.proof = replace(self.proof, unobstructed=False)
            if scenario == 'flat' and gone:
                frame[self.eyes.area] = 50
            if scenario == 'wrong' and self.reads == 2:
                self.proof = replace(self.proof, target_id='east')
            return cv2.cvtColor(frame, cv2.COLOR_BGR2BGRA)

        self.task.executor = executor
        self.task.next_frame = next_frame
        self.task.sleep = lambda seconds: clock.__setitem__(0, clock[0] + seconds)
        self.task.check_runtime = lambda: None
        gateway = ActionGateway(self.task, self.root)
        gateway.clock = lambda: clock[0]
        return chest_open.open_once(self.task, gateway, self.lease, opens.Driver(self), self.eyes,
                                    target_id='west', at=self.eyes.at, key='f', check=self.check, done=self.done)

    def test_delayed_disappearance_and_listing(self):
        result = self.replay('normal')
        self.assert_released()
        self.assertTrue(result.opened, result)
        self.assertEqual(result.items, (('物品甲', 10), ('物品乙', 100)))
        self.assertEqual(self.done, {'west'})
        self.assertFalse(self.journal.has_pending())

    def test_target_changed_before_action(self):
        self.assertFalse(self.replay('wrong').pressed)
        self.assertFalse(self.keyboard.events or self.journal.has_pending())

    def pending(self, scenario):
        result = self.replay(scenario)
        self.assert_released()
        self.assertTrue(result.pending and self.journal.has_pending(), result)
        self.assertFalse(result.opened or self.done)

    def test_return_after_initial_change(self):
        self.pending('return')

    def test_no_listing(self):
        self.pending('missing')

    def test_flat_cover(self):
        self.pending('flat')

    def test_obstruction(self):
        self.pending('cover')

    def test_camera_move(self):
        self.pending('move')

    def test_list_conflict(self):
        self.pending('conflict')
