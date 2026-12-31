"""#871 合成普通箱站。替换大世界 HUD、文字引擎、帧来源和输入设备，保留网关和待核记录。"""
from dataclasses import replace
from types import SimpleNamespace
from unittest.mock import patch

import cv2
import numpy as np

from src.daily_flow import key_vision
from src.daily_flow.actions import ActionGateway
from src.daily_flow.modules.exploration import chest_open, chest_view, step_scene
from src.daily_flow.modules.exploration.chest_station import Station, StationEyes
from tests import test_chest_open as opens, test_chest_watch as watches
from tests.test_chest_read import CHEST, KEY, Task, picture, row, word

BOX = (695, 671, 180, 150)
RECEIPT = tuple(row('物品甲', 10) + row('物品乙', 100, 1))


class StationTests(opens.Scene):
    frame, ground = watches.WatchCase.frame, watches.GROUND

    def setUp(self):
        super().setUp()
        watches.WatchCase.setUp(self)
        self.enterContext(patch.object(chest_view, 'Watch', new=watches.start))
        self.enterContext(patch.object(step_scene, '_blocked', new=lambda frame, task, ring: None))
        self.enterContext(patch.object(step_scene.street_vision, 'read_ring', new=lambda frame: None))
        x, y, w, h = BOX
        self.roi = np.s_[y:y+h, x:x+w]
        self.station = Station('west', BOX, watches.noise(h, w, 45), self.frame()[self.roi])
        self.task = Task(KEY, CHEST)
        self.eyes = StationEyes(self.task, self.station)
        self.hud = picture()
        f = key_vision._f_key()
        self.hud[548:548+len(f), 928:928+f.shape[1]] = f

    def scene(self, *, gone=False):
        image = self.frame(gone=(watches.TARGET, watches.OTHER))
        if not gone:
            image[self.roi] = self.station.closed
            image[530:600, 900:1350] = self.hud[530:600, 900:1350]
        return image

    def test_invalid_station(self):
        for changes in (dict(target_id=''), dict(box=(960, 510, 180, 150)), dict(box=(1750, 900, 180, 150)),
                        dict(empty=self.station.closed), dict(empty=np.zeros_like(self.station.empty)),
                        dict(closed=self.station.closed[:, :, 0])):
            with self.assertRaises(ValueError):
                replace(self.station, **changes)
        with self.assertRaises(ValueError):
            StationEyes(self.task, self.station, key='g')

    def test_reject_flat_quadrant_on_either_reference(self):
        for name in ('closed', 'empty'):
            image = getattr(self.station, name).copy()
            h, w = image.shape[:2]
            image[:h//2, :w//2] = 100
            with self.assertRaisesRegex(ValueError, '四象限'):
                replace(self.station, **{name: image})

    def test_one_verified_chest_only(self):
        self.assertEqual(self.eyes.at, (785, 746))
        self.assertEqual(self.eyes(self.scene()).prompt, chest_open.Prompt(0, True, 'f', True))
        for name in ('duplicate', 'price', 'lock', 'other', 'no-key', 'popup', 'different'):
            with self.subTest(name=name):
                frame = self.scene()
                self.task.words = KEY, CHEST
                if name == 'duplicate':
                    frame[655:805, 1300:1480] = self.station.closed
                elif name == 'price':
                    frame[555:575, 1190:1200] = 225
                elif name == 'lock':
                    frame[550:570, 1010:1040] = 0
                elif name == 'other':
                    self.task.words += (word('查看', 1062, 612),)
                elif name == 'no-key':
                    frame[540:590, 910:980] = 20
                elif name == 'popup':
                    self.task.words += (word('购买', 1234, 564),)
                elif name == 'different':
                    frame[self.roi] = watches.CHESTS[watches.OTHER]
                view = self.eyes(frame)
                self.assertFalse(view.prompt and view.prompt.free)

    def run_station(self, blocked):
        clock = [10.]
        executor = SimpleNamespace(_last_frame_time=10.)

        def next_frame():
            executor._last_frame_time += .35
            clock[0] += .35
            self.task.words = RECEIPT if self.sent else (KEY, CHEST)
            frame = self.scene(gone=self.sent)
            if self.sent and blocked:
                frame[self.roi][:75, :90] = 0
            return cv2.cvtColor(frame, cv2.COLOR_BGR2BGRA)
        self.task.executor = executor
        self.task.next_frame = next_frame
        self.task.sleep = lambda seconds: clock.__setitem__(0, clock[0] + seconds)
        self.task.check_runtime = lambda: None
        gateway = ActionGateway(self.task, self.root)
        gateway.clock = lambda: clock[0]
        return chest_open.open_once(self.task, gateway, self.lease, opens.Driver(self), self.eyes,
                                    target_id='west', at=self.eyes.at, key='f', check=self.check, done=self.done)

    def test_empty_ground_and_new_listing(self):
        result = self.run_station(False)
        self.assert_released()
        self.assertEqual((result.opened, result.items, self.done), (True, (('物品甲', 10), ('物品乙', 100)), {'west'}))
        self.assertFalse(self.journal.has_pending())

    def test_disappearing_prompt_and_receipt_without_clear_ground(self):
        result = self.run_station(True)
        self.assert_released()
        self.assertTrue(result.pending and self.journal.has_pending())
        self.assertFalse(result.opened or self.done)
