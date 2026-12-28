"""战后回传的合成页面。使用真实导航、领取流程和临时提交记录。"""
from pathlib import Path
from tempfile import TemporaryDirectory
from types import SimpleNamespace
import unittest
from unittest.mock import Mock, patch

from src.daily_flow.failure import Kind, known_cause
from src.daily_flow.journal import ActionJournal
from src.daily_flow.modules import training_nav, training_run as tr
from src.daily_flow.modules.training_vision import Scene


class ReturnToRewardTests(unittest.TestCase):
    def setUp(self):
        directory = TemporaryDirectory()
        self.addCleanup(directory.cleanup)
        root = Path(directory.name)
        self.journal = ActionJournal(root/'daily.json', root/'legacy.txt')
        self.task = SimpleNamespace(config={tr.ALLOW: True, tr.RATE: tr.SINGLE}, info_set=Mock(), sleep=Mock())
        self.receipt = tr.TrainingReceipt()
        self.actions = []
        self.listing = Scene('list', (872, 458), 120)
        self.travel = Scene('travel', (1624, 986))
        self.after = Scene('reward_adjacent', reward_marker=(815, 184))
        self.landing = Scene('reward_prompt')
        self.map_after = self.travel
        self.state = self.listing
        self.time = 0
        self.return_energy = 120

    def clock(self):
        self.time += .05
        return self.time

    def combat(self, *args, **kwargs):
        self.actions.append('battle')
        self.state = self.after
        return '模拟结束'

    def click(self, name, point, guard):
        guard()
        self.actions.append(name)
        returning = 'battle' in self.actions
        self.state = {
            'training_list': self.map_after if returning else self.travel,
            'training_travel': self.landing if returning else Scene('enter', (1675, 987), 120, 4),
            'training_enter': Scene('battle'),
            'esc': Scene('menu', (440, 300)),
            'roam_entry': Scene('roam', (640, 220)),
            'training_tab': Scene('prep', (440, 488), self.return_energy),
            'training_prep': self.listing,
            'f': Scene('single', (1132, 762), 120, alternate=(1314, 611)),
            'training_confirm': Scene('result', (708, 988)),
            'training_result': Scene('open_prompt'),
        }[name]

    def play(self):
        native = SimpleNamespace(click_client=self.click, send_reward_point=self.click,
                                 send_reward_esc=lambda check: self.click('esc', None, check),
                                 activity_keys=lambda keys, seconds, check: self.click(keys[0], None, check))
        with patch.object(tr, 'monotonic', self.clock), patch.object(training_nav, 'monotonic', self.clock), \
                patch.object(tr.combat, 'run_combat', self.combat):
            tr.run_rounds(tr.RunPolicy(30, 1, 30), self.task, native, Mock(spec=["assert_valid"]), self.journal,
                          lambda reward=False: self.state, lambda: None, target='凶手的执意',
                          direct_only=True, receipt=self.receipt, prepare=training_nav.prepare)

    def test_return_once_then_claim_original_round(self):
        self.play()
        self.assertEqual(self.actions, [
            'training_list', 'training_travel', 'training_enter', 'battle',
            'esc', 'roam_entry', 'training_tab', 'training_prep', 'training_list', 'training_travel',
            'f', 'training_confirm', 'training_result'])
        self.assertTrue(self.receipt.verified)
        self.assertFalse(self.journal.has_pending())

    def test_return_before_search_when_marker_is_off_screen(self):
        self.after = Scene('reward_world')
        self.play()
        self.assertEqual(self.actions.count('esc'), 1)
        self.assertTrue(self.receipt.verified)

    def test_already_in_range(self):
        self.after = Scene('reward_prompt')
        self.play()
        self.assertNotIn('esc', self.actions)
        self.assertTrue(self.receipt.verified)

    def test_unrecognized_destination(self):
        self.map_after = Scene()
        with self.assertRaisesRegex(RuntimeError, '直接快速移动'):
            self.play()
        self.assertEqual(self.actions.count('training_travel'), 1)
        self.assertFalse(self.receipt.submitted)

    def test_changed_return_energy_stops_before_second_travel_or_claim(self):
        self.return_energy = 90
        with self.assertRaisesRegex(RuntimeError, '战后回传时精力与入场基线不符') as stopped:
            self.play()
        self.assertEqual(known_cause(stopped.exception).kind, Kind.CONFLICT)
        self.assertEqual(self.actions.count('training_travel'), 1)
        self.assertNotIn('f', self.actions)
        self.assertFalse(self.receipt.submitted)

    def test_landing_at_challenge_prompt_never_starts_again(self):
        self.landing = Scene('open_prompt')
        with self.assertRaisesRegex(RuntimeError, '回传后') as stopped:
            self.play()
        self.assertEqual(known_cause(stopped.exception).kind, Kind.UNRECOGNIZED)
        self.assertEqual(self.actions.count('training_enter'), 1)
        self.assertNotIn('f', self.actions)
        self.assertFalse(self.receipt.submitted)
