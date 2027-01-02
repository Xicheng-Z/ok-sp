from unittest import TestCase

from src.daily_flow.modules.terrain_data import load_terrain
from src.daily_flow.modules.terrain_journey import ARRIVED, STOP, WAIT, Journey
from src.daily_flow.modules.terrain_network import Scene
from src.daily_flow.modules.world_recovery import Event
from tests.test_terrain_network import BODY, SCENE, sample


class FollowTests(TestCase):
    def setUp(self):
        self.area = load_terrain(sample(), SCENE, BODY)
        self.journey = Journey(self.area, (2, 0, 35), deadline=30., permitted={'up'})
        self.now = 0.

    def observe(self, x, y=0, z=0, **kwargs):
        self.now += .1
        return self.journey.observe(SCENE, (100+10*x, 200+10*y, z), self.now, self.now, **kwargs)

    def board(self):
        self.assertEqual(self.observe(-3), WAIT)
        guide = self.observe(-3)
        self.assertEqual(guide.walk[-1], (0, 0, 0))
        self.assertEqual(self.observe(0), WAIT)
        guide = self.observe(0)
        self.assertEqual(guide.state, 'passage')
        self.assertEqual(guide.action.name, 'up')

    def test_requires_two_fresh_exit_observations_and_never_reissues_action(self):
        self.board()
        self.assertEqual(self.observe(0), WAIT)
        self.assertEqual(self.observe(0, z=35), WAIT)
        self.assertEqual(self.observe(0, z=35, exit_id='up'), WAIT)
        self.assertEqual(self.observe(0, z=35, exit_id='up').walk[-1], (2, 0, 35))
        self.assertEqual(self.observe(2, z=35), WAIT)
        self.assertEqual(self.observe(2, z=35), ARRIVED)

    def test_failure_to_confirm_is_terminal(self):
        self.board()
        self.assertEqual(self.observe(0, exit_id='up'), STOP)
        self.assertEqual(self.observe(0, z=35, exit_id='up'), STOP)

    def test_disconnected_level_and_changed_binding_stop(self):
        self.observe(-3)
        self.observe(-3)
        self.assertEqual(self.observe(-2, z=35), STOP)
        self.journey = Journey(self.area, (2, 0, 0), deadline=30.)
        self.assertEqual(self.journey.observe(Scene('bridge', 'v2'), (100, 200, 0), 1., 1.), STOP)

    def test_replan_excludes_only_confirmed_direction_on_this_floor(self):
        self.observe(-3)
        initial = self.observe(-3)
        self.assertEqual(self.journey.interrupt(Event.BLOCKED, self.now), WAIT)
        self.assertEqual(self.observe(-3), WAIT)
        changed = self.observe(-3)
        self.assertNotEqual(initial.walk[1], changed.walk[1])
        self.assertEqual(self.journey.blocked, {initial.walk[:2]})
        self.assertEqual(self.journey.interrupt(Event.MENU, self.now), WAIT)
        self.assertEqual(self.observe(-3), WAIT)
        self.assertEqual(self.observe(-3), changed)

    def test_stall_no_height_stale_and_timeout(self):
        self.assertEqual(self.journey.observe(SCENE, (70, 200), 0., 0.), WAIT)
        self.observe(-3)
        self.observe(-3)
        self.now += 2.1
        self.assertEqual(self.observe(-3), WAIT)
        self.assertEqual(len(self.journey.blocked), 1)
        self.assertEqual(self.observe(-3), WAIT)
        self.assertEqual(self.journey.observe(SCENE, (70, 200, 0), self.now, self.now), WAIT)
        self.now += 6.
        self.assertEqual(self.observe(-3), STOP)

    def test_no_permission_no_crossing(self):
        self.journey = Journey(self.area, (2, 0, 35), deadline=30.)
        self.observe(-3)
        self.assertEqual(self.observe(-3), STOP)

    def test_survey_does_not_fill_gaps_or_interrupted_edges(self):
        self.observe(-3)
        self.observe(-3)
        self.observe(-2)
        self.journey.interrupt(Event.COMBAT, self.now)
        self.observe(-1)
        self.observe(-1)
        self.now += .35
        self.observe(0)
        data = self.journey.survey()
        self.assertEqual(data['walks'], [((70, 200, 0), (80, 200, 0))])
        self.assertEqual(data['passages'], [])
        self.assertEqual(self.area.record(SCENE, 'walked', data['walks'][0]), 1)

    def test_trip_requires_exit_evidence_and_action_permission(self):
        from tools.terrain_trip import replay
        xyz = [(100, 200, 0)]*2 + [(100, 200, 35)]*2
        frames = [dict(scene=SCENE.resource, revision=SCENE.revision, xyz=p, stamp=i, now=i)
                  for i, p in enumerate(xyz, 1)]
        frames[2]['exit_id'] = frames[3]['exit_id'] = 'up'
        trip = dict(goal=xyz[-1], permitted=['up'], deadline=10, frames=frames)
        self.assertEqual([r['state'] for r in replay(self.area, trip)], ['wait', 'passage', 'wait', 'arrived'])
        self.assertEqual(list(replay(self.area, dict(trip, permitted=[])))[-1]['state'], 'stop')
