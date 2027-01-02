"""直段和八向搜索使用相同的邻格、斜边与支撑面约束。"""
from unittest import TestCase
from unittest.mock import patch

from src.daily_flow.modules.terrain_data import load_terrain
from tests.test_terrain_network import BODY, SCENE, sample


class TraceTests(TestCase):
    def setUp(self):
        self.area = load_terrain(sample(), SCENE, BODY)
        self.start = (0, 0, 0)

    def test_stacked_destinations_trace_one_direction_once(self):
        with patch.object(self.area, '_can_step', wraps=self.area._can_step) as edge:
            landed = self.area.glide_target(self.start, (0, 0), (4, 0), ())
        self.assertEqual(landed, (4, 0, 0))
        # 四次越界各查询新列的两个支撑面，不按终点的候选层数重复走一遍。
        self.assertEqual(edge.call_count, 8)
        self.assertFalse(self.area.segment(self.start, (4, 0, 35), (0, 0), (4, 0), ()))
        self.assertFalse(self.area.segment(self.start, landed, (0, 0), (4, 0), (), unique=True))

    def test_same_cell_preserves_standing_layer_and_half_even_rounding(self):
        self.assertEqual(self.area.glide_target(self.start, (0, 0), (.5, .5), ()), self.start)
        self.assertEqual(self.area.glide_target(self.start, (0, 0), (-1.5, .5), ()), (-2, 0, 0))
        self.assertIsNone(self.area.glide_target((0, 0, 1), (0, 0), (.1, 0), ()))
        self.assertIsNone(self.area.glide_target(self.start, (.500002, 0), (0, 0), ()))
        self.assertTrue(self.area.segment(self.start, self.start, (0, 0), (.500001, 0), (), unique=True))

    def test_rounding_cannot_skip_a_missing_column(self):
        x = 2**53
        # 这一量级的两个相邻半格边界在双精度下重合。中间一格确实缺失。
        stands = {(u, 0): ((u, 0, 0),) for u in (x, x+2, x+3, x+4)}
        with patch.dict(self.area._cache, stands):
            self.assertIsNone(self.area.glide_target((x, 0, 0), (x, 0), (x+4, 0), ()))

    def test_exact_corner_needs_both_side_columns_like_search(self):
        end = (1, 1, 0)
        for side in ((0, 1), (1, 0)):
            with self.subTest(side=side), patch.dict(self.area._cache, {side: ((*side, 35),)}):
                self.assertNotIn(end, dict(self.area._edges(self.start)))
                self.assertFalse(self.area.segment(self.start, end, (0, 0), (1, 1), ()))
                self.assertIsNone(self.area.glide_target(self.start, (0, 0), (1, 1), ()))

    def test_ambiguous_step_cannot_be_resolved_by_endpoint_or_flat_filter(self):
        a, b = (1, 0, 0), (1, 0, 5)
        with patch.dict(self.area._cache, {(1, 0): (a, b)}):
            self.assertFalse(self.area.segment(self.start, a, (0, 0), (1, 0), (), flat=True))
            self.assertIsNone(self.area.glide_target(self.start, (0, 0), (1, 0), ()))
            blocked = {(self.start, b)}
            self.assertEqual(self.area.glide_target(self.start, (0, 0), (1, 0), blocked), a)
            self.assertFalse(self.area.segment(self.start, a, (0, 0), (1, 0), blocked, unique=True))
            self.assertTrue(self.area.segment(self.start, a, (0, 0), (1, 0), blocked, flat=True))
