"""补步前只能在原地调镜头。指令反馈由模拟器提供，不接触系统鼠标。"""
from unittest import TestCase

from src.daily_flow.modules.exploration.geo import MapGrid
from src.daily_flow.modules.harvest_terrain import GroundLeg
from src.daily_flow.modules.world_recovery import Event
from tests.test_harvest_terrain import make_area
from tests.test_terrain_finish import Accelerating
from tools.terrain_motion import Simulation


class TurningDriver(Accelerating):
    def __init__(self, leg, rate, failure):
        self.x, self.y = leg.metres((0, 0, 0))
        self.failure = failure
        self.rate, self.yaw = rate, 13.
        self.turns = []
        self.after = 0
        positions = [(self.x+d, self.y, 0.) for d in (0, 0, 0, 0, 0, .04, .06, .12, .2, .31, .51, .76)]
        positions.extend([(self.x+1.8, self.y, self.yaw)] + [(self.x+2.07, self.y, self.yaw)]*4)
        super().__init__(positions)

    def turn(self, units, guard):
        guard()
        assert not self.held
        self.turns.append(units)
        self.yaw += units*self.rate

    def read(self, guard, held):
        pose = super().read(guard, held)
        if len(self.keys) > 1:
            return self.x+3.2, self.y, self.yaw
        if not self.turns:
            return pose
        self.after += 1
        if self.after == 3:
            if self.failure == 'combat':
                self.event = Event.COMBAT
                return None
            if self.failure == 'gap':
                self.now += .29
                self.stamp = self.now
            if self.failure == 'moved':
                return self.x+2.3, self.y, self.yaw
            if self.failure == 'swing':
                return self.x+2.07, self.y, self.yaw-2
        return self.x+2.07, self.y, self.yaw


class AlignmentTests(TestCase):
    def run_turn(self, rate, failure=None):
        grid = MapGrid((100, 100), 1, 1, (0., 0.), 20., {(0, 0): 0})
        leg = GroundLeg(grid, make_area(), (66, 50), 0, 5.)
        sim = TurningDriver(leg, rate, failure)
        ok = leg.follow(sim, sim, lambda: None, leg.metres(leg.goal), .32, pause=sim.sleep, turn=sim.turn)
        self.assertFalse(sim.held)
        self.assertEqual(leg.confirmed((66, 50)), ok)
        return sim, ok

    def test_reselect_from_actual_heading_at_two_sensitivities(self):
        for rate, turns in ((.0062, 2), (.026, 1)):
            sim, ok = self.run_turn(rate)
            self.assertTrue(ok)
            self.assertEqual(len(sim.turns), turns)
            self.assertEqual(sim.keys, ['d', ('d', .05)])

    def test_short_approach_waits_for_turn_before_first_input(self):
        grid = MapGrid((100, 100), 1, 1, (0., 0.), 20., {(0, 0): 0})
        for speed, expected in ((.0062, True), (.026, True), (0., False)):
            leg = GroundLeg(grid, make_area(), (56, 50), 0, 3.)
            sim = Simulation(leg, (0, 0, 0), 12., .045, speed=5., reaction=.075, coast=.22, ramp=.64)
            turns = []

            def turn(units, guard):
                self.assertIsNone(sim.held)
                self.assertFalse(sim.holds)
                guard()
                turns.append(units)
                sim.yaw = (sim.yaw+units*speed) % 360.

            ok = leg.follow(sim, sim, lambda: None, leg.metres(leg.goal), .32, pause=sim.advance, turn=turn)
            self.assertTrue(1 <= len(turns) <= 3)
            self.assertEqual(ok, expected)
            self.assertEqual(sim.holds, int(expected))
            self.assertEqual(sim.collisions, 0)
            if ok:
                self.assertEqual(sim.here, leg.landing)
                self.assertTrue(leg.confirmed((sim.point[0]/leg.unit, -sim.point[1]/leg.unit)))

    def test_unexpected_two_metre_slide_invalidates_arrival_without_another_key(self):
        grid = MapGrid((100, 100), 1, 1, (0., 0.), 20., {(0, 0): 0})
        leg = GroundLeg(grid, make_area(), (56, 50), 0, 3.)
        sim = Simulation(leg, (0, 0, 0), 12., .045, speed=5., reaction=.075, coast=.40, ramp=.64)

        def turn(units, guard):
            guard()
            sim.yaw += .0062*units

        self.assertFalse(leg.follow(sim, sim, lambda: None, leg.metres(leg.goal), .32,
                                    pause=sim.advance, turn=turn))
        self.assertEqual(sim.holds, 1)
        self.assertIsNone(sim.held)
        self.assertEqual(sim.collisions, 0)
        self.assertGreaterEqual(sim.here[0], 9)
        self.assertFalse(leg.confirmed((56, 50)))

    def test_no_turn_or_press_without_post_turn_clearance(self):
        grid = MapGrid((100, 100), 1, 1, (0., 0.), 20., {(0, 0): 0})
        for area, budget in ((make_area(wall=(10,)), 3.), (make_area(), 2.)):
            leg = GroundLeg(grid, area, (56, 50), 0, budget)
            sim = Simulation(leg, (0, 0, 0), 12., .045)
            self.assertFalse(leg.follow(sim, sim, lambda: None, leg.metres(leg.goal), .32,
                                        pause=sim.advance, turn=lambda *_: self.fail('未核实净空')))
            self.assertEqual(sim.holds, 0)

    def test_lost_unstable_reversed_or_no_response_never_presses_again(self):
        for failure in ('gap', 'moved', 'swing', 'combat', None):
            for rate in ((.026,) if failure else (0., -.026, .07)):
                with self.subTest(failure=failure, rate=rate):
                    sim, ok = self.run_turn(rate, failure)
                    self.assertFalse(ok)
                    self.assertEqual(sim.keys, ['d'])
                    self.assertEqual(len(sim.turns), 1)
