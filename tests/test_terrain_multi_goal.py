"""多站位搜索回归，保留最短代价、封路、证据和专用通道权限。"""
from math import isclose
from unittest import TestCase

from src.daily_flow.modules.terrain_network import Passage, Scene, Terrain
from src.daily_flow.modules.terrain_walk import Body, Patch


class MultiGoalTests(TestCase):
    def setUp(self):
        self.columns = {(x, y): [(-2, 0, True), (38, 40, True)] for x in range(-35, 36) for y in range(-12, 13)}
        self.scene = Scene('local', 'v1')
        self.body = Body(10, 18, 6)
        self.start = (-30, 0, 0)
        self.goals = {(30, y, 0) for y in range(-5, 6)}

    def test_multiple_endpoints_can_fit_in_the_same_budget_as_a_single_goal(self):
        area = Patch(self.columns, cell=10, body=self.body)
        self.assertFalse(area.route(self.start, self.goals, max_nodes=60))
        for goals in ({(30, 0, 0)}, self.goals):
            path = area.route(self.start, goals, max_nodes=61)
            self.assertEqual(path, [(i, 0, 0) for i in range(-30, 31)])

        terrain = self.terrain()
        terrain.record(self.scene, 'walked', [(10*x, 0, 0) for x in range(-30, 31)])
        self.assertEqual(terrain.route(self.start, self.goals, max_nodes=61), path)

    def terrain(self):
        return Terrain(self.columns, cell=10, body=self.body, scene=self.scene, origin=(0, 0))

    def test_walked_preference_and_directed_block_match_cost_search(self):
        area = self.terrain()
        # 有实走记录的一排代价最低，途中有单向封路，另一层同位置不能借用。
        area.record(self.scene, 'walked', [(x*10, 20, 0) for x in range(-30, 31)])
        area.record(self.scene, 'npc', [(x*10, 0, 40) for x in range(-30, 31)])
        area.record(self.scene, 'road', [(x*10, 0, 0) for x in range(-30, 31)])
        blocked = {((0, 2, 0), (1, 2, 0))}
        goals = self.goals | {(24, 0, 40)}
        path = area.plan(self.start, goals, max_nodes=5000, blocked=blocked)[0].walk
        self.assertTrue(all(p[2] == 0 for p in path))
        self.assertIn((-10, 2, 0), path)
        self.assertTrue(blocked.isdisjoint(zip(path, path[1:])))

        def cost(walk):
            return sum(next(w for n, w, _ in area._options(a, ()) if n == b) for a, b in zip(walk, walk[1:]))

        area._min_weight = 0.
        reference = area.plan(self.start, goals, max_nodes=5000, blocked=blocked)[0].walk
        self.assertTrue(isclose(cost(path), cost(reference)))

    def test_multi_start_avoids_uncertain_cells_before_comparing_distance(self):
        area = self.terrain()
        starts = {self.start, (-31, 2, 0)}
        avoid = {(x, 0) for x in range(-30, 31)}
        path = area.connect(starts, self.goals, max_nodes=5000, avoid=avoid)
        self.assertEqual(path[0], (-31, 2, 0))
        self.assertIn(path[-1], self.goals)
        self.assertTrue(all(node[:2] not in avoid for node in path))

    def test_permitted_shortcut_behind_start_is_not_pruned(self):
        area = self.terrain()
        gate = Passage('west', 'portal', (-32, 0, 0), (30, 1, 0), 1.)
        area.register(self.scene, gate)
        self.assertFalse(area.plan(self.start, self.goals, max_nodes=30))
        first, second = area.plan(self.start, self.goals, max_nodes=30, permitted={'west'})
        self.assertEqual(first.action, gate)
        self.assertEqual(second.walk, (gate.exit,))
        self.assertFalse(area.plan(self.start, self.goals, max_nodes=30, permitted={'west'},
                                   blocked={(gate.entry, gate.exit)}))
