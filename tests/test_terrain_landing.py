"""三维站位边界复核和转向两步的独立模拟。"""
from unittest import TestCase

from src.daily_flow.modules.exploration.geo import MapGrid
from src.daily_flow.modules.harvest_terrain import GroundLeg
from src.daily_flow.modules.world_recovery import Event
from tests.test_harvest_terrain import Driver, make_area
from tools.terrain_motion import Simulation


class LandingTests(TestCase):
    def setUp(self):
        self.grid = MapGrid((100, 100), 1, 1, (0., 0.), 20., {(0, 0): 0})

    def at_edge(self, offsets, *, cancel=False):
        leg = self.leg = GroundLeg(self.grid, make_area(), (51, 50), 0, 3.)
        x, y = leg.metres((0, 0, 0))
        poses = [(x+mm/1000, y, 0.) if isinstance(mm, int) else mm for mm in [101, 101, *offsets]]
        driver = Driver(poses)

        def guard():
            if cancel and len(driver.observed) >= 3:
                raise RuntimeError('手动接管')

        result = leg.follow(driver, driver, guard, leg.metres(leg.goal), .32, pause=driver.sleep)
        self.assertFalse(driver.keys)
        self.assertFalse(any(driver.observed))
        return result

    def test_initial_pair_across_boundary_recomputed_without_recording_a_step(self):
        self.assertTrue(self.at_edge([94, 92, 99, 83, 101, 87]))
        self.assertEqual(self.leg.landing, (0, 0, 0))
        self.assertTrue(self.leg.confirmed((50.46, 50)))
        self.assertFalse(self.leg.confirmed((51, 50)))
        self.assertFalse(self.leg.observed)

    def test_no_receipt_for_uncertain_displaced_or_interrupted_fixes(self):
        for offsets in ([94, 96, 101, 98, 101, 109], [142], [99, Event.COMBAT], [Event.LOST]):
            with self.subTest(offsets=offsets):
                self.assertFalse(self.at_edge(offsets))
                self.assertFalse(self.leg.confirmed((50.51, 50)))
                self.assertIsNone(self.leg.landing)
                self.assertFalse(self.leg.observed)

    def test_unresolved_interval_gets_more_frames_without_discarding_earlier_fixes(self):
        ambiguous = [100, 101, 99, 100, 101, 99]
        self.assertTrue(self.at_edge([*ambiguous, 98, 83]))
        self.assertEqual(self.leg.landing, (0, 0, 0))
        self.assertFalse(self.at_edge([*ambiguous, Event.COMBAT, 83]))
        self.assertFalse(self.at_edge([*ambiguous, 114, 83]))
        self.assertFalse(self.at_edge([*ambiguous]*3+[83]))

    def test_manual_takeover_during_verification_revokes_receipt(self):
        with self.assertRaisesRegex(RuntimeError, '手动接管'):
            self.at_edge([98], cancel=True)
        self.assertFalse(self.leg.arrived)
        self.assertIsNone(self.leg.landing)
        self.assertIsNone(self.leg._receipt)

    def test_recheck_both_steps_after_turning_before_a_bridge(self):
        for budget, expected in ((3., True), (2.55, False)):
            area = make_area([*range(3, 8), *range(13, 30)])
            leg = GroundLeg(self.grid, area, (60, 50), 0, budget, target=dict(u=68, v=50, z=0))
            sim = Simulation(leg, (0, 0, 0), 27., .045, speed=5., reaction=.075, coast=.22, ramp=.64)
            turns = []

            def turn(units, guard):
                self.assertIsNone(sim.held)
                self.assertFalse(sim.holds)
                guard()
                turns.append(units)
                sim.yaw += units*.0062

            ok = leg.follow(sim, sim, lambda: None, leg.approach[0], 1.6, pause=sim.advance, turn=turn)
            self.assertEqual(bool(turns), expected)
            self.assertEqual(ok, expected)
            self.assertEqual(sim.holds, 2 if expected else 0)
            self.assertFalse(sim.collisions)
            if ok:
                self.assertEqual(leg.landing, sim.here)
                self.assertTrue(leg.confirmed((sim.point[0]/leg.unit, -sim.point[1]/leg.unit)))
