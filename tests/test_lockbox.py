"""合成盘面、真实取帧门禁与待核验记录；不向窗口发送按键。"""
from pathlib import Path
import tempfile
from types import SimpleNamespace as NS
import unittest
from unittest.mock import Mock, patch

import numpy as np

from src.daily_flow import key_runtime
from src.daily_flow.actions import ActionGateway, WindowLeaseManager
from src.daily_flow.journal import ActionJournal, PendingOperationError, list_pending_records
from src.daily_flow.modules.exploration import lockbox as lb
from src.daily_flow.modules.exploration.lockbox_read import Dials, Payout, read


class Reading(unittest.TestCase):
    def test_partial_or_ambiguous(self):
        frame = np.zeros((1080, 1920, 3), np.uint8)
        labels = ['选择密码', '切换', 'W', 'S', 'A', 'D'] + ['0004']*4
        ocr = NS(ocr=lambda blocks, det: [[(x, .95) for x in labels]])
        self.assertIsNone(read(frame, ocr))
        frame[458:654, 810:820] = (100, 215, 250)
        self.assertEqual(read(frame, ocr), Dials('0004', 1))
        for i, change in [(0, '重置密码'), (3, 'F'), (-1, '1004')]:
            old = labels[i]
            labels[i] = change
            self.assertIsNone(read(frame, ocr))
            labels[i] = old
        frame[458:654, 580:590] = (100, 215, 250)
        self.assertIsNone(read(frame, ocr))
        labels[:] = ['已获得', '20', '4000']
        self.assertEqual(read(frame, ocr), Payout(20, 4000))
        labels[0] = '可能获得'
        self.assertIsNone(read(frame, ocr))
        self.assertIsNone(read(frame[:800], ocr))

    def test_steps(self):
        for goal in ('0004', '9999', '0505', '5555', '5027', '1532'):
            for start in range(4):
                panel = Dials('0000', start)
                for _ in range(26):
                    turn = lb.next_turn(panel, goal)
                    if turn is None:
                        break
                    key, panel = turn
                    self.assertIn(key, 'wasd')
                self.assertEqual(panel.digits, goal)
        self.assertEqual(lb.next_turn(Dials('0000', 0), '9000'), ('s', Dials('9000', 0)))
        for invalid in (1234, '22', '十001', '１２３４', '0000\n'):
            with self.assertRaises(ValueError):
                lb.next_turn(Dials('0000', 0), invalid)


class Run(unittest.TestCase):
    def setUp(self):
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.root = ActionJournal(Path(folder.name)/'test.json', Path(folder.name)/'legacy.txt')
        self.log = self.root.for_module('exploration')
        self.lease = WindowLeaseManager().acquire()
        self.addCleanup(self.lease.release)
        self.keys, self.released = [], []
        self.panel = Dials('0000', 0)
        self.frame = NS(shape=(1080, 1920, 3))
        self.stale = False
        self.after = [Payout(20, 4000)]*2 + [None, None]
        self.opened = True
        self.interrupt = self.ignore = self.race = False
        self.reads = 0

    def observe(self, frame, engine):
        self.reads += 1
        if self.race and self.reads == 3:
            return Dials('0001', 0)
        if self.panel.digits == self.goal:
            return self.after.pop(0) if self.after else None
        return self.panel

    def press(self, key):
        self.assertTrue(self.log.path.is_file())
        self.keys.append(key)
        if self.ignore:
            return
        digits, pos = list(self.panel.digits), self.panel.selected
        if key in ('a', 'd'):
            pos += 1 if key == 'd' else -1
        else:
            digits[pos] = str((int(digits[pos]) + (1 if key == 'w' else -1)) % 10)
        self.panel = Dials(''.join(digits), pos)

    def play(self, goal):
        self.goal = goal
        executor = NS(_last_frame_time=100., ocr_lib=lambda _: None)

        def capture():
            executor._last_frame_time += 1
            return self.frame if self.stale else NS(shape=self.frame.shape)

        def check():
            if self.keys and self.interrupt:
                raise RuntimeError('F10')

        keyboard = NS(press=self.press, release=self.released.append)
        task = NS(executor=executor, check_runtime=lambda: None, next_frame=capture, sleep=lambda _: None)
        native = NS(size=(1920, 1080), check=Mock(),
                    run=lambda keys, duration, guard, stop: key_runtime.hold_keys(
                        lambda k: (keyboard, k), keys, .001, guard, stop))
        self.gateway = ActionGateway(task, self.root)
        with patch.object(lb, 'read', self.observe):
            return lb.solve(task, self.gateway, self.lease, native, target_id='test-12', answer=goal,
                            check=check, opened=lambda frame, target: self.opened and target == 'test-12')

    def test_confirmed(self):
        self.assertEqual(self.play('0279'), Payout(20, 4000))
        self.assertEqual(self.panel.digits, '0279')
        self.assertEqual(self.keys, self.released)
        self.assertFalse(self.log.path.exists())
        self.assertIs(self.root, self.gateway.journal)

    def test_f10(self):
        self.interrupt = True
        with self.assertRaisesRegex(RuntimeError, 'F10'):
            self.play('1000')
        self.assertEqual(self.released, ['w'])
        self.assertTrue(self.log.path.is_file())
        self.assertIs(self.root, self.gateway.journal)

    def test_stale_or_changed_before_input(self):
        self.stale = True
        with self.assertRaises(RuntimeError):
            self.play('9701')
        self.stale, self.race, self.reads = False, True, 0
        with self.assertRaises(RuntimeError):
            self.play('9701')
        self.assertFalse(self.keys)
        self.assertFalse(self.log.path.exists())

    def test_no_replay(self):
        self.ignore = True
        with self.assertRaisesRegex(RuntimeError, '不重按'):
            self.play('2000')
        self.assertTrue(self.log.path.is_file())
        records = list_pending_records(self.root)
        self.assertEqual([(r.kind, r.archivable) for r in records], [('exploration', True)])
        with self.assertRaises(PendingOperationError):
            self.play('2000')
        self.assertEqual(self.keys, ['w'])

    def test_conflict(self):
        self.after[1] = Payout(50, 4000)
        with self.assertRaisesRegex(RuntimeError, '冲突'):
            self.play('9000')
        self.assertTrue(self.log.path.is_file())

    def test_no_same_target(self):
        self.opened = False
        with self.assertRaisesRegex(RuntimeError, '未确认'):
            self.play('1000')
        self.assertTrue(self.log.path.is_file())
