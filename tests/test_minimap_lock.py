"""小地图方向和设置页。画面与键鼠均为替身。"""
import ast
from contextlib import nullcontext
from importlib.util import find_spec
from pathlib import Path
from types import SimpleNamespace as NS
import unittest
from unittest.mock import patch

import cv2
import numpy as np

from src.daily_flow import battle_mode, click_policy, failure, minimap_lock as lock


class PictureTests(unittest.TestCase):
    def test_only_four_turned_badges_allow_skipping_settings(self):
        frame = np.zeros((270, 340, 3), np.uint8)
        self.assertFalse(lock.rotating(frame))
        self.badges(frame)
        self.assertFalse(lock.rotating(frame))
        turn = cv2.getRotationMatrix2D((190, 142), 30, 1)
        self.assertTrue(lock.rotating(cv2.warpAffine(frame, turn, (340, 270))))
        frame[45:80] = 0
        self.assertFalse(lock.rotating(cv2.warpAffine(frame, turn, (340, 270))))

    def badges(self, frame):
        for point in ((190, 62), (270, 142), (190, 222), (110, 142)):
            cv2.circle(frame, point, 13, (125,)*3, -1)
            cv2.circle(frame, point, 7, (20,)*3, -1)
            cv2.circle(frame, point, 3, (85,)*3, -1)

    def test_west_below_means_the_camera_is_not_facing_north(self):
        frame = np.zeros((270, 340, 3), np.uint8)
        self.badges(frame)
        west = np.full((13, 13, 3), 20, np.uint8)
        strokes = np.array([(1, 3), (4, 10), (6, 3), (8, 10), (11, 3)])
        cv2.polylines(west, [strokes], False, (175,)*3, 1, cv2.LINE_AA)
        frame[216:229, 184:197] = np.rot90(cv2.GaussianBlur(west, (5, 5), .9), 2)
        self.assertTrue(lock.rotating(frame))
        turn = cv2.getRotationMatrix2D((190, 142), -90, 1)
        self.assertFalse(lock.rotating(cv2.warpAffine(frame, turn, (340, 270))))

    def test_row_arrow_and_unique_option_follow_the_text(self):
        frame = np.zeros((450, 1920, 3), np.uint8)
        labels = [('其他', (130, 76)), ('其他', (75, 135)), ('小地图锁定', (130, 224))]
        values = [(lock.FIXED, (1620, 224))]
        seen = {'settings_title', 'settings_close', 'settings_checked', 'settings_empty'}

        def read():
            with patch.object(lock.ocr, 'read', lambda f, t, box: labels if box[0] < 500 else values):
                return lock.other(frame, None, lambda key, *args: key in seen)

        self.assertIsNone(read())
        outline = np.array([(1800, 217), (1812, 231), (1824, 217), (1817, 217), (1812, 223), (1807, 217)])
        cv2.polylines(frame, [outline], True, (135,)*3, 1)
        self.assertEqual(read(), ('fixed', (1812, 224)))
        values.append((lock.VIEW, (1612, 309)))
        self.assertIsNone(read())
        values.append((lock.FIXED, (1620, 380)))
        self.assertEqual(read(), ('pick_view', (1612, 309)))
        for mark in sorted(seen):
            seen.remove(mark)
            self.assertIsNone(read())
            seen.add(mark)
        values.append(values[1])
        self.assertIsNone(read())
        values.pop()
        labels.pop()
        self.assertIsNone(read())


class EntryTests(unittest.TestCase):
    def test_only_bounty_and_street_use_the_check(self):
        from tests.test_import_cycles import runtime_imports

        root = Path(__file__).resolve().parents[1]
        callers = set()
        for package in ('src.tasks', 'src.daily_flow', 'src.daily_flow.modules'):
            for path in root.joinpath(*package.split('.')).glob('*.py'):
                tree = ast.parse(path.read_bytes())
                if any(name == lock.__name__ or name.startswith(lock.__name__+'.')
                       for _, name in runtime_imports(tree, package)):
                    callers.add(path.stem)
        self.assertEqual(callers, {'BountyTask', 'StreetHuntTask'})


class SettingsTests(unittest.TestCase):
    def setUp(self):
        self.now, self.page, self.actions, self.info = 0., 'world', [], {}
        self.follow, self.problem = False, ''
        self.next_page = {'world': 'menu', 'menu': 'settings', 'settings': 'simple', 'simple': 'menu',
                          'e': 'fixed', 'fixed': 'pick_view', 'pick_view': 'view', 'view': 'menu'}
        window = NS(hwnd=7)
        executor = NS(method=NS(hwnd_window=window), feature_set=None, check_enabled=lambda **kw: None)
        self.task = NS(executor=executor, next_frame=lambda: NS(shape=(1080, 1920, 3)),
                       sleep=self.advance, info_set=self.info.__setitem__, config={})
        native = NS(size=(1920, 1080), target=7, hwnd_window=window, check=self.check, clickable=self.check,
                    send_reward_point=self.click, send_reward_esc=self.esc, send_key=self.key)
        self.run = NS(task=self.task, native=native, lease=NS(assert_valid=lambda: None),
                      journal=NS(assert_clear=lambda: None), leave=lambda: None, world=lambda f: self.page == 'world',
                      frame=lambda: self.follow, run=lambda: self.actions.append('走路'))
        self.enterContext(patch.object(battle_mode, 'available', lambda: True))
        self.enterContext(patch.object(battle_mode, 'monotonic', lambda: self.now))
        self.enterContext(patch.object(battle_mode, 'classify', self.classify))
        self.enterContext(patch.object(lock, 'rotating', lambda frame: frame))
        self.enterContext(patch.object(lock, 'other', self.other))

    def advance(self, seconds):
        self.now += seconds

    def check(self):
        if self.page == 'pick_view' and self.problem:
            raise RuntimeError(self.problem)

    def classify(self, *args, **kwargs):
        at = {'world': None, 'menu': (1560, 315), 'settings': (1225, 60), 'simple': (1845, 60)}
        if self.page in at:
            return self.page, at[self.page]

    def other(self, frame, task, hit, hover):
        at = {'fixed': (1829, 216), 'pick_view': (1628, 304), 'view': (1630, 218)}
        if self.page in at:
            return self.page, at[self.page]

    def click(self, action, point, guard):
        guard()
        self.actions.append(click_policy.check_reward(action, point))
        self.page = self.next_page[self.page]

    def esc(self, guard):
        guard()
        self.actions.append('esc')
        self.page = 'world' if self.page == 'menu' else 'menu'

    def key(self, key, down_time):
        self.actions.append(key)
        self.page = self.next_page[key]

    def start(self):
        lock.prepare(self.run)
        self.run.run()

    def test_rotating_needs_no_input_beyond_the_existing_control_check(self):
        self.follow = True
        self.start()
        self.assertEqual(self.actions, ['esc', (1560, 315), (1225, 60), (1845, 60), '走路'])
        self.assertNotIn('小地图', self.info)

    def test_rotating_alone_sends_nothing_and_unreadable_cannot_walk_without_settings(self):
        with patch.object(battle_mode, 'available', lambda: False):
            self.follow = True
            lock.prepare(self.run)
            self.assertEqual(self.actions, [])
            self.follow = False
            self.stopped()

    def test_fixed_once_and_back_to_world_before_walking(self):
        self.start()
        self.assertEqual(self.actions, ['esc', (1560, 315), (1225, 60), 'e', (1829, 216), (1628, 304),
                                        'esc', 'esc', '走路'])
        self.assertEqual(self.page, 'world')
        self.assertIn(lock.VIEW, self.info['小地图'])

    def test_north_but_already_right(self):
        self.next_page['e'] = 'view'
        self.start()
        self.assertEqual(self.actions[3:], ['e', 'esc', 'esc', '走路'])
        self.assertNotIn('小地图', self.info)

    def test_one_reading_cannot_skip_settings(self):
        readings = iter((True, False))
        self.run.frame = lambda: next(readings)
        self.start()
        self.assertIn('e', self.actions)

    def test_starting_at_menu_also_checks_and_returns_to_world(self):
        self.page = 'menu'
        self.start()
        self.assertEqual(self.actions[:3], [(1560, 315), (1225, 60), 'e'])
        self.assertEqual(self.page, 'world')

    def stopped(self):
        with self.assertRaisesRegex(RuntimeError, lock.STOP):
            self.start()
        self.assertNotIn('走路', self.actions)
        self.assertIsNotNone(failure.known_cause(lock.STOP))

    def test_list_does_not_open(self):
        self.next_page['fixed'] = 'fixed'
        self.stopped()
        self.assertEqual(self.actions[3:], ['e', (1829, 216)])

    def test_value_did_not_change(self):
        self.next_page['pick_view'] = 'fixed'
        self.stopped()
        self.assertEqual(self.actions[3:], ['e', (1829, 216), (1628, 304)])
        self.assertEqual(self.info['小地图'], lock.STOP)

    def test_wrong_tab(self):
        self.next_page['e'] = 'unknown'
        self.stopped()
        self.assertEqual(self.actions[3:], ['e'])

    def test_f10(self):
        self.problem = '按下 F10，停止本次前台操作'
        self.stopped()
        self.assertEqual(self.info['小地图'], lock.STOP)
        self.assertEqual(self.actions[3:], ['e', (1829, 216)])

    def test_lost_focus(self):
        self.problem = '所选窗口不在前台，已停止输入。'
        self.stopped()
        self.assertEqual(self.actions[3:], ['e', (1829, 216)])

    def test_changed_after_two_readings(self):
        pages = iter([('fixed', (1829, 216))]*2 + [None])
        with patch.object(lock, 'other', lambda *args: next(pages)):
            self.stopped()
        self.assertEqual(self.actions[3:], ['e'])

    @unittest.skipUnless(find_spec('ok'), '需要 ok-script')
    def test_both_entries_stop_before_the_first_step(self):
        from src.tasks import BountyTask, StreetHuntTask
        self.next_page['e'] = 'unknown'
        with (patch.object(BountyTask.bounty, 'BountyRun', lambda *args: self.run),
              patch.object(StreetHuntTask.street_hunt, 'HuntRun', lambda *args, **kw: self.run),
              patch.object(StreetHuntTask, 'PlayerInput', nullcontext)):
            for entry in (BountyTask.BountyTask, StreetHuntTask.StreetHuntTask):
                self.page = 'world'
                with self.subTest(entry=entry), self.assertRaisesRegex(RuntimeError, lock.STOP):
                    entry.run_flow(self.task, self.run.native, self.run.lease, self.run.journal)
        self.assertNotIn('走路', self.actions)
