"""非预设队伍的切人确认、奇袭补能和长按等待。"""
import unittest

from src.daily_flow.axis import parse
from src.daily_flow.axis_play import Play, Seen, wait_limit


def make(text):
    return Play(parse('队伍: 菲斯, 侦探, 汀思黎\n'+text))


class AxisTiming(unittest.TestCase):
    def test_ready_pair(self):
        for action, key in [('技能', 'e'), ('绝技', 'q'), ('长按技能 1秒', 'idle')]:
            play = make('侦探 '+action)
            self.assertEqual(play.next(Seen(1), 0.), '2')
            for t in (.03, .09):
                self.assertEqual(play.next(Seen(2, skill=True, ultimate=True), t), 'idle')
            self.assertEqual(play.next(Seen(2, skill=True, ultimate=True), .14), key)

    def test_incomplete_pair(self):
        for prior, lag in [(Seen(2), 0.), (Seen(2, skill=True), .08), (Seen(1, skill=True), 0.)]:
            play = make('侦探 技能')
            play.next(Seen(1), 0.)
            play.next(Seen(2), .03)
            play.next(prior, .09)
            self.assertEqual(play.next(Seen(2, skill=True), .14, lag), 'idle')

    def test_charge_and_full(self):
        play = make('汀思黎 奇袭{满能再切·短蓄补能·超时6秒}, 技能')
        events = play.plan(Seen(1), 0., False)
        self.assertEqual([(e.key, e.down) for e in events], [('left', True), ('left', False)])
        self.assertEqual(play.next(Seen(1, full=True), .15), '3')
        self.assertEqual(play.spent, 0.)

    def test_no_early_ambush(self):
        play = make('菲斯 等待 0.2秒\n侦探 奇袭{满能再切}')
        self.assertFalse(any(e.key == '2' for e in play.plan(Seen(1, full=True), 0., False)))

    def test_timeout_skips_wrong_character(self):
        play = make('侦探 奇袭{满能再切·超时0.2秒}, 技能\n汀思黎 绝技')
        self.assertEqual(play.next(Seen(1), 0.), 'attack')
        self.assertEqual(play.next(Seen(1, skill=True), .21), '3')
        self.assertTrue(play.notes)

    def test_loop_retries(self):
        play = make('[循环]\n侦探 奇袭{满能再切·超时0.2秒}, 技能')
        play.next(Seen(1), 0.)
        self.assertEqual(play.next(Seen(1, skill=True), .21), 'attack')
        self.assertEqual(play.next(Seen(1, full=True), .25), '2')

    def test_hold_timeout_does_not_shorten_hold(self):
        play = make('[启动]\n菲斯 长按技能 1秒{超时0.2秒}')
        play.next(Seen(1), 0.)
        self.assertEqual(play.next(Seen(1, skill=True), .16), 'hold_skill')
        self.assertEqual(play.next(Seen(1), .5), 'hold_skill')
        play = make('[启动]\n菲斯 长按技能 1秒{超时0.2秒}')
        play.next(Seen(1), 0.)
        play.next(Seen(1), .16)
        play.next(Seen(1), .24)
        self.assertIsNone(play.track.step)
        for note in ('超时0秒', '超时99秒', '备注超时2秒', '超时nan秒'):
            self.assertEqual(wait_limit(note, 7.), 7.)
