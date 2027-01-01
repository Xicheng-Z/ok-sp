import unittest

from src.daily_flow.modules.terrain_data import load_terrain
from src.daily_flow.modules.terrain_network import Passage, Scene
from src.daily_flow.modules.terrain_walk import Body


SCENE = Scene('bridge', 'v1')
BODY = Body(10, 18, 6)


def sample():
    return {
        'scene': 'bridge',
        'revision': 'v1',
        'columns': [[x, y, [[-1, 0, True], [34, 35, True]]] for x in range(-9, 10) for y in range(-6, 7)],
        'center': [100, 200, 0],
        'cell': 10,
        'passages': [{'kind': 'elevator', 'name': 'up', 'entry': [100, 200, 0], 'exit': [100, 200, 35], 'cost': 20}],
    }


class TerrainTests(unittest.TestCase):
    def test_actions_require_direction_and_permission_and_preserve_both_stops(self):
        area = load_terrain(sample(), SCENE, BODY)
        start, end = (-3, 0, 0), (2, 0, 35)
        self.assertFalse(area.route(start, {end}, max_nodes=900))
        self.assertFalse(area.plan(start, {end}, max_nodes=900))
        self.assertFalse(area.plan(start, {end}, max_nodes=900, permitted='up'))
        self.assertFalse(area.plan(end, {start}, max_nodes=900, permitted={'up'}))
        first, second = area.plan(start, {end}, max_nodes=900, permitted={'up'})
        self.assertEqual(first.action.kind, 'elevator')
        self.assertEqual((first.walk[0], first.walk[-1]), (start, (0, 0, 0)))
        self.assertEqual((second.walk[0], second.walk[-1]), ((0, 0, 35), end))
        self.assertIsNone(second.action)
        self.assertFalse(area.plan(start, {end}, max_nodes=900, permitted={'up'},
                                   blocked={((0, 0, 0), (0, 0, 35))}))

    def test_special_movement_not_silently_converted_to_walking(self):
        area = load_terrain(sample(), SCENE, BODY)
        passage = Passage('down', 'duct', (1, 0, 35), (2, 1, 0), 8)
        area.register(SCENE, passage)
        stages = area.plan((0, 0, 0), {(2, 1, 0)}, max_nodes=900, permitted={'up', 'down'})
        self.assertEqual(len(stages), 1)  # 正常步行更短
        stages = area.plan((0, 0, 35), {(2, 1, 0)}, max_nodes=900, permitted={'down'})
        self.assertEqual(stages[0].action, passage)
        self.assertEqual(stages[1].walk, ((2, 1, 0),))

    def test_invalid_link_endpoint_or_source_is_rejected(self):
        for xyz in ([100, 200, 1], [100, 200], [100, 200, False], [100, 200, float('inf')], [180, 280, 35]):
            row = sample()
            row['passages'][0]['entry'] = xyz
            with self.assertRaises(ValueError):
                load_terrain(row, SCENE, BODY)
        old = Scene('bridge', 'v0')
        with self.assertRaises(ValueError):
            load_terrain(sample(), old, BODY)
        area = load_terrain(sample(), SCENE, BODY)
        with self.assertRaises(ValueError):
            area.record(old, 'npc', [])
        for name, kind, cost in [('up', 'duct', 3), ('go', 'walk', 3), ('go', 'duct', -2)]:
            with self.assertRaises(ValueError):
                area.register(SCENE, Passage(name, kind, (1, 0, 0), (1, 0, 35), cost))

    def test_closed_edges_are_directional_and_floor_specific(self):
        area = load_terrain(sample(), SCENE, BODY)
        a, b = (0, 0, 0), (1, 0, 0)
        blocked = {(a, b)}
        around, = area.plan(a, {b}, blocked=blocked, max_nodes=100)
        self.assertGreater(len(around.walk), 2)
        back, = area.plan(b, {a}, blocked=blocked, max_nodes=100)
        self.assertEqual(back.walk, (b, a))
        above, = area.plan((0, 0, 35), {(1, 0, 35)}, blocked=blocked, max_nodes=100)
        self.assertEqual(len(above.walk), 2)

    def test_only_collision_supported_edges_receive_preferences(self):
        row = sample()
        row['columns'] = [c for c in row['columns'] if c[0] != 3]
        row['traces'] = [{'source': 'npc', 'points': [[x, 200, 0] for x in range(100, 161, 10)]}]
        area = load_terrain(row, SCENE, BODY)
        self.assertFalse(area.plan((0, 0, 0), {(6, 0, 0)}, max_nodes=800))
        self.assertEqual(len(area.evidence), 2)
        self.assertEqual(area.record(SCENE, 'stairs', [(100, 200, 0), (100, 200, 35)]), 0)
        self.assertEqual(area.record(SCENE, 'road', [(100, 200, 0), (110, 200, 0)]), 0)
        self.assertEqual(area.record(SCENE, 'walked', [(100, 200, 0), (110, 200, 0)]), 1)
        self.assertEqual(area.record(SCENE, 'walked', [(100, 200, 0), (150, 200, 0)]), 0)
        self.assertEqual(area.record(SCENE, 'walked', [(110, 200, 0), None, (100, 200, 0)]), 0)

    def test_verified_walk_changes_choice_without_changing_floor(self):
        row = sample()
        row['traces'] = [{'source': 'walked', 'points': [(x, 210, 0) for x in range(30, 171, 10)]}]
        area = load_terrain(row, SCENE, BODY)
        path = area.route((-7, 0, 0), {(7, 0, 0)}, max_nodes=500)
        self.assertIn((0, 1, 0), path)
        self.assertIn((0, 0, 35), area.route((-7, 0, 35), {(7, 0, 35)}, max_nodes=500))
        self.assertIn((0, 0, 0), area.route((7, 0, 0), {(-7, 0, 0)}, max_nodes=500))
