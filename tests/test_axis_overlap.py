"""长按技能后面连着切人（合轴）：能走了就走，不等按满。"""
import unittest

from src.daily_flow import axis, axis_advice, axis_record
from src.daily_flow.axis_follow import Follow
from src.daily_flow.axis_play import Play, Seen
from src.daily_flow.axis_sender import Replay

TEAM = '队伍: 摩戈, 侦探, 库拉蒂, 法索\n'


def fight(text, slot=1, simple=True, frame=.1, until=4.):
    """换人 0.1 秒后才看得到。返回 {键: [(按下, 松开), ...]}，不含左键。"""
    sender = Replay(Play(axis.parse(TEAM+'[启动]\n'+text)))
    change, seen, downs, t = None, 0, {}, 0.
    while t < until:
        sender.clock.advance(t)
        for event in sender.events[seen:]:
            if event.down and event.key.isdigit() and int(event.key) != slot:
                change = event.at+.1, int(event.key)
        seen = len(sender.events)
        if change and t >= change[0]:
            slot, change = change[1], None
        sender.fill(Seen(slot, skill=True), simple, False)
        t += frame
    sender.close()
    for event in sender.events:
        if event.key != 'left':
            downs.setdefault(event.key, []).append(event.at) if event.down else None
            if not event.down:
                downs[event.key][-1] = downs[event.key][-1], event.at
    return downs


class Overlap(unittest.TestCase):
    def test_joined_hold_leaves_as_soon_as_the_game_allows(self):
        for simple in (True, False):
            keys = fight('摩戈 技能长按 1.5秒\n+侦探 技能, 普攻 2秒', simple=simple)
            down, up = keys['e'][0]
            self.assertAlmostEqual(up-down, .5)
            self.assertAlmostEqual(keys['2'][0][0], up)
            self.assertLess(keys['e'][1][0]-down, 1.)  # 侦探的技能在摩戈原来要按满的 1.5 秒之前就放出来

    def test_hold_without_a_join_is_still_held_in_full(self):
        down, up = fight('摩戈 技能长按 1.5秒\n侦探 普攻 2秒')['e'][0]
        self.assertAlmostEqual(up-down, 1.5)

    def test_skill_that_needs_its_hold_is_never_cut(self):
        keys = fight('法索 技能长按 1.8秒\n+侦探 普攻 2秒', slot=4)
        self.assertAlmostEqual(keys['e'][0][1]-keys['e'][0][0], 1.8)

    def test_shorter_written_hold_is_not_lengthened(self):
        down, up = fight('摩戈 技能长按 0.3秒\n+侦探 普攻 2秒')['e'][0]
        self.assertAlmostEqual(up-down, .3)

    def test_joined_tap_waits_for_the_window_and_presses_once(self):
        keys = fight('摩戈 技能\n+侦探 普攻 2秒')
        self.assertEqual(len(keys['2']), 1)
        self.assertAlmostEqual(keys['2'][0][0]-keys['e'][0][0], .4, delta=.11)

    def test_joined_tap_of_others_keeps_the_short_gap(self):
        keys = fight('库拉蒂 技能\n+侦探 普攻 2秒', slot=3)
        self.assertLess(keys['2'][0][0]-keys['e'][0][0], .25)

    def test_join_between_two_skills_does_not_shorten_the_hold(self):
        found = axis.parse(TEAM+'摩戈 技能长按 1.5秒+绝技')
        self.assertEqual(axis_advice.lasts(found, 1), 1.5)

    def test_following_by_hand_accepts_the_early_release(self):
        for mark, step in (('+', 2), ('', 1)):
            follow = Follow(axis.parse(TEAM+f'摩戈 技能长按 1.5秒\n{mark}侦探 普攻 2秒'))
            follow.look(1, 0., skill=True)
            follow.press('e', .1)
            follow.release('e', .5)
            self.assertEqual(follow.track.n, step)

    def test_recording_ends_the_hold_where_the_player_switched(self):
        def record(switch, up):
            raw = axis_record.Recording(('摩戈', '侦探'))
            pictures = [(i/20, Seen(1 if i/20 < switch+.1 else 2, skill=True)) for i in range(60)]
            raw.pictures = [(t, seen, False) for t, seen in pictures]
            raw.keys = [(.5, 'e', True), (switch, '2', True), (switch+.05, '2', False), (up, 'e', False)]
            raw.end = 2.9
            return raw.order()
        order = record(1., 1.6)
        self.assertEqual([(s.kind, s.seconds) for s in order.loop][:3],
                         [('switch', 0.), ('hold_skill', .5), ('switch', 0.)])
        order = record(.6, 1.2)
        self.assertEqual([(s.kind, s.joined) for s in order.loop][1:3], [('skill', False), ('switch', True)])


if __name__ == '__main__':
    unittest.main()
