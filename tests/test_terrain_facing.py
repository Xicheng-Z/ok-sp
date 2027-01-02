from unittest import TestCase

import cv2
import numpy as np

from src.daily_flow.modules.exploration.geo import MapGrid
from src.daily_flow.modules.harvest_locate import facing
from src.daily_flow.modules.harvest_terrain import GroundLeg
from src.daily_flow.modules.world_tracking import Tracking
from tests.test_harvest_terrain import make_area
from tests.test_terrain_finish import Accelerating


def arrow(angle):
    image = np.zeros((1080, 1920, 3), np.uint8)
    rotation = cv2.getRotationMatrix2D((0, 0), 90-angle, 1)[:, :2]
    for shape in ([(14, 0), (-8, 10), (-7, 7), (6, 0), (-7, -7), (-8, -10)],
                  [(-14, 0), (-7, 4), (-1, 0), (-7, -4)]):
        points = np.round(np.array(shape)@rotation.T+(190, 143)).astype(np.int32)
        cv2.fillPoly(image, [points], (187, 236, 244))
    return image


class FacingTests(TestCase):
    def test_heading_needs_tip_and_tail(self):
        for angle in (-90, 0, 45, 90, 135, 180):
            self.assertAlmostEqual(facing(arrow(angle)), angle, delta=.5)
        frame = arrow(90)
        frame[138:149, 175:190] = 0
        self.assertIsNone(facing(frame))
        self.assertIsNone(facing(arrow(0)[:720]))

    def test_only_current_frame_is_published(self):
        frames = iter([arrow(90), None])
        with Tracking(lambda: next(frames), lambda _: 1, lambda _, value: value) as run:
            self.assertEqual(run.read(lambda: None, False), 1)
            self.assertEqual(facing(run.frame), 90.)
            self.assertIsNone(run.read(lambda: None, False))
            self.assertIsNone(run.frame)
        self.assertIsNone(run.frame)


    def drive(self, side, *, cells=10, wall=(), layers=(), budget=3., angles=None, motion=2.):
        grid = MapGrid((100, 100), 1, 1, (0., 0.), 20., {(0, 0): 0})
        leg = GroundLeg(grid, make_area(layers, wall), (62+side*cells, 50), 0, budget)
        x, y = leg.metres((12, 0, 0))
        frames = iter(arrow(a) if a is not None else None for a in (angles or [-90*side]*2))

        class WithHeading(Accelerating):
            def read(self, guard, held):
                self.frame = next(frames, None)
                return super().read(guard, held)

            def run_route_action(self, *args):
                raise AssertionError('不能退回长按')

        sim = WithHeading([(x+side*d, y, 0.) for d in (0., 0., .6, motion, motion, motion, motion)])
        done = leg.follow(sim, sim, lambda: None, leg.metres(leg.goal), .32, pause=sim.sleep)
        self.assertEqual(done, leg.confirmed((62+side*cells, 50)))
        return sim.keys, done

    def test_reverse_once_and_require_actual_arrival(self):
        for side, key in ((1, 'd'), (-1, 'a')):
            self.assertEqual(self.drive(side), ([(key, .05)], True))
            self.assertEqual(self.drive(side, motion=1.2), ([(key, .05)], False))
            self.assertEqual(self.drive(side, cells=6), ([], False))
            self.assertEqual(self.drive(side, cells=6, angles=[90*side]*2, motion=1.2), ([(key, .05)], True))

    def test_flat_corridor_cannot_hide_an_intermediate_step(self):
        area = make_area()
        for y in range(-6, 7):
            area.columns[17, y] = ((-100, 10, True),)
        segment = ((12, 0, 0), (22, 0, 0), (12, 0), (22, 0), ())
        self.assertTrue(area.segment(*segment, unique=True))
        self.assertFalse(area.segment(*segment, unique=True, flat=True))

    def test_reversal_requires_clearance_and_budget(self):
        for opts in (dict(wall=(25,)), dict(layers=range(14, 21)), dict(layers=range(19, 26)), dict(budget=2.25)):
            with self.subTest(**opts):
                self.assertEqual(self.drive(1, **opts), ([], False))

    def test_missing_or_unstable_heading_cannot_authorize_lateral_pulse(self):
        for angles in ((None, -90), (-90, None), (-90, 90), (None, None), (-90, -84)):
            for cells in (6, 10):
                with self.subTest(angles=angles, cells=cells):
                    self.assertEqual(self.drive(1, cells=cells, angles=angles), ([], False))
