import unittest
from dataclasses import replace

from src.daily_flow import axis_edit as edit
from src.daily_flow.axis import Axis, check, dump, make, parse

TEAM = '灰姑娘', '汀思黎'


def kinds(steps):
    return [s.kind for s in steps]


class EditTests(unittest.TestCase):
    def setUp(self):
        self.steps = [make('switch', 1), replace(make('charge'), seconds=2.5, joined=True, note='等黄圈'), make('switch', 2), make('attack')]

    def sound(self, steps):
        """改完要能开打，存成文字再读回来也一样。"""
        axis = Axis('测试', TEAM, (), tuple(steps))
        self.assertEqual(check(axis), [])
        self.assertEqual(parse(dump(axis)).loop, axis.loop)

    def test_two_ways_for_the_left_button(self):
        self.assertEqual([word for _, word in edit.ways(make('attack'))], ['普通', '蓄力'])
        self.assertEqual({edit.way(make(kind)) for kind in ('charge', 'hold', 'release')}, {'charge'})
        self.assertEqual(edit.ways(make('ultimate')), ())

    def test_carry_adds_both_halves_and_takes_them_away_again(self):
        on, i = edit.carry(self.steps, 1, True)
        self.assertEqual((kinds(on), i), (['switch', 'hold', 'switch', 'wait', 'release', 'attack'], 1))
        self.assertEqual((edit.pair(on, 1), edit.pair(on, 4), edit.seconds(on, 1)), ((1, 4), (1, 4), 2.5))
        self.sound(on)
        for i in (1, 4):
            self.assertEqual(edit.carry(on, i, False), (self.steps, 1))

    def test_carry_over_two_switches(self):
        steps = [make('switch', 1), make('charge'), make('switch', 2), make('ambush', 1), make('skill')]
        on, _ = edit.carry(steps, 1, True)
        self.assertEqual(kinds(on), ['switch', 'hold', 'switch', 'ambush', 'wait', 'release', 'skill'])
        self.sound(on)

    def test_carry_needs_a_switch_right_behind(self):
        steps = [make('switch', 1), make('charge'), make('attack')]
        self.assertFalse(edit.can_carry(steps, 1))
        self.assertEqual(edit.carry(steps, 1, True), (steps, 1))
        self.assertFalse(edit.can_carry([make('switch', 1), make('charge')], 1))

    def test_time_of_a_carried_charge_is_the_wait_before_letting_go(self):
        on, _ = edit.carry(self.steps, 1, True)
        for i in (1, 4):
            longer, at = edit.retime(on, i, 3.)
            self.assertEqual((edit.seconds(longer, at), kinds(longer), at), (3., kinds(on), i))
        none, at = edit.retime(on, 4, 0)
        self.assertEqual((kinds(none), at), (['switch', 'hold', 'switch', 'release', 'attack'], 3))
        self.sound(none)
        again, at = edit.retime(none, at, 1.5)
        self.assertEqual((edit.seconds(again, at), again[at].kind, kinds(again)), (1.5, 'release', kinds(on)))

    def test_other_ways_keep_link_and_note(self):
        steps, i = edit.turn(edit.carry(self.steps, 1, True)[0], 4, 'gauge')
        self.assertEqual((kinds(steps), i), (['switch', 'gauge', 'switch', 'attack'], 1))
        self.assertEqual((steps[1].joined, steps[1].note), (True, '等黄圈'))
        self.sound(steps)
        skill = [replace(make('skill'), optional=True)]
        self.assertTrue(edit.turn(skill, 0, 'hold_skill')[0][0].optional)
        self.assertEqual(edit.turn([make('switch', 2)], 0, 'ambush')[0], [make('ambush', 2)])

    def test_drop_takes_both_halves_and_keeps_the_switch(self):
        on, _ = edit.carry(self.steps, 1, True)
        for i in (1, 4):
            left, _ = edit.drop(on, i)
            self.assertEqual(kinds(left), ['switch', 'switch', 'attack'])
        self.assertEqual(kinds(edit.drop(on, 5)[0]), kinds(on)[:-1])
        self.assertEqual(edit.drop([make('attack')], 0), ([], -1))

    def test_a_lone_half_from_an_old_file_can_be_repaired(self):
        broken = [make('switch', 1), make('hold'), make('attack')]
        self.assertIsNone(edit.pair(broken, 1))
        self.assertEqual(kinds(edit.carry(broken, 1, False)[0]), ['switch', 'charge', 'attack'])
        self.assertEqual(kinds(edit.drop(broken, 1)[0]), ['switch', 'attack'])

    def test_stages_fit_character_time(self):
        for who, taps, seconds in (('灰姑娘', 4, 3.), ('未知', 3, 2.4)):
            step = edit.by_count(replace(make('attack'), seconds=3.1), True, who)
            self.assertEqual((step.taps, step.seconds), (taps, 0))
            self.assertEqual(edit.by_count(step, False, who).seconds, seconds)
            found = Axis('测试', TEAM, (), (make('switch', 1), step))
            self.assertNotIn('秒', dump(found))
            self.assertEqual(parse(dump(found)), found)

    def test_by_count(self):
        step = edit.by_count(replace(make('attack'), seconds=2.), True)
        self.assertEqual((step.taps, step.counts), (5, 0))
        self.assertEqual(edit.by_count(replace(step, counts=3), False), replace(make('attack'), seconds=2.))
        self.assertGreaterEqual(edit.by_count(replace(make('attack'), seconds=.05), True).taps, 1)
        self.sound([make('switch', 1), step])


if __name__ == '__main__':
    unittest.main()
