import unittest

from src.daily_flow.modules.exploration.grid_approach import approach
from src.daily_flow.modules.exploration.grid_layout import Layout
from src.daily_flow.modules.exploration.terrain_walk import Body, Patch


class GridPlanTest(unittest.TestCase):
    def setUp(self):
        # Only a narrow, straight walkway can connect the two objects.
        self.columns = {(x, y): [(-1, 0, True)] for x in range(-1, 18) for y in (-1, 0, 1)}
        self.layout = Layout((100, 80, 6), (260, 80, 0), (260, 80, 8), (270, 80, 0), (280, 80, 0))

    def plan(self, avoid, buffer=0):
        patch = Patch(self.columns, cell=10, body=Body(10, 18, 6))
        return approach(patch, (100, 80), self.layout, near=20, far=30, eye=14, above=12,
                        avoid=avoid, buffer=buffer, max_nodes=100)

    def test_starts_at_pedestal_and_stops_before_core(self):
        route = self.plan(set())
        self.assertEqual(route.excluded, 0)
        self.assertEqual(route.survey[0], (230, 80, 0))
        self.assertEqual(route.survey[-1], (130, 80, 0))

    def test_stand_back_from_uncertain_core(self):
        route = self.plan({(2, 0), (3, 0)}, buffer=1)
        self.assertEqual(route.excluded, 2)
        self.assertEqual(route.survey[-1], (150, 80, 0))
        self.assertIsNone(self.plan({(2, 0), (3, 0)}, buffer=2))

    def test_no_shortcut_across_uncertain_section(self):
        self.assertIsNone(self.plan({(8, 0)}))
        self.assertIsNone(self.plan({(13, 0), (14, 0)}))

    def test_target_blocked_by_wall_or_drop(self):
        self.columns[(1, 0)].append((3, 18, False))
        self.assertIsNone(self.plan(set()))
        self.columns[(1, 0)].pop()
        self.columns.pop((7, 1))
        self.assertIsNone(self.plan(set()))

    def test_recheck_sight_after_inset(self):
        self.columns[(4, 0)].append((6, 18, False))
        self.assertIsNone(self.plan({(2, 0), (3, 0)}))
