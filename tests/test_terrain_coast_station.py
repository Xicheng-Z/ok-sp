"""实际滑行停在规划线旁边。站位只由新的实测确定，补步只给一次。"""
from unittest import TestCase

from src.daily_flow.modules.exploration.geo import MapGrid
from src.daily_flow.modules.harvest_terrain import GroundLeg
from src.daily_flow.modules.terrain_journey import Journey
from src.daily_flow.modules.world_recovery import Event
from tests.test_harvest_terrain import make_area
from tests.test_terrain_finish import Accelerating
from tools.terrain_motion import Simulation


class StationAfterCoastTests(TestCase):
    def setUp(self):
        self.grid = MapGrid((100, 100), 1, 1, (0., 0.), 20., {(0, 0): 0})
        self.target = dict(u=70, v=50, z=0)
        self.area = make_area(range(16, 32))

    def test_arrival_off_the_planned_line_requires_an_independent_station(self):
        leg = GroundLeg(self.grid, self.area, (65, 50), 0, 3., target=self.target)
        sim = Simulation(leg, (0, 0, 0), 111., .045, speed=5., reaction=.075, coast=.2, ramp=.64)
        self.assertTrue(leg.follow(sim, sim, lambda: None, leg.approach[0], 1.6, pause=sim.advance))
        self.assertEqual((sim.holds, sim.collisions), (1, 0))
        self.assertEqual(leg.station, sim.here)
        self.assertNotEqual(leg.station, leg.goal)
        self.assertFalse(any(b == sim.here for a, b in leg.observed))
        self.assertTrue(leg.confirmed((sim.point[0]/leg.unit, -sim.point[1]/leg.unit)))
        self.assertFalse(leg.confirmed((70, 50)))

    def test_no_substitute_when_station_to_target_edge_is_blocked(self):
        leg = GroundLeg(self.grid, self.area, (65, 50), 0, 3., target=self.target)
        journey = Journey(self.area, leg.goal, deadline=4.)
        for t in (.05, .1):
            journey.observe(self.area.scene, (160, 0, 0), t, t)
        xyz = (280, 40, 0)
        node = (14, 2, 0)
        self.assertTrue(journey.coast(xyz, .52, .55))
        journey.blocked.add((node, (15, 2, 0)))
        self.assertIsNone(leg._coast_station(journey, leg.metres(node), xyz, leg.approach[0], 1.6, 2., .56))
        self.assertEqual(journey.goal, leg.goal)
        self.assertFalse(journey.verify_stop((14, 1, 0), .56, 200))
        self.assertFalse(journey.verify_stop(node, .56, 100))
        self.assertFalse(journey.verify_stop(node, .92, 200))
        self.assertFalse(journey.walked)

    def drive(self, *, interrupt=None, budget=3., no_progress=False):
        leg = GroundLeg(self.grid, self.area, (63, 50), 0, budget, target=self.target)
        x, y = leg.metres((0, 0, 0))
        start = [(x+d, y, 0.) for d in (0, 0, 0, 0, 0, .04, .06, .12, .2, .31, .51, .76)]
        rest = (x+1.6, y-.2, 0.)
        final = rest if no_progress else (x+2.73, y-.2, 0.)
        pair = [rest, rest if interrupt is None else interrupt]

        class Coasting(Accelerating):
            def run_route_action(self, step, extra, guard, steer):
                self.keys.append(step)
                self.held = True
                try:
                    for _ in range(10):
                        guard()
                        if not steer(step):
                            break
                finally:
                    self.held = False

            def run(self, *args):
                if len(self.observed) < len(start)+5:
                    raise AssertionError('补步时没有停稳后的新双帧')
                super().run(*args)

        sim = Coasting(start+[(x+1.37, y-.16, 0.), rest, rest]+pair+[final]*24)
        ok = leg.follow(sim, sim, lambda: None, leg.approach[0], 1.6, pause=sim.sleep)
        self.assertFalse(sim.held)
        self.assertEqual(ok, leg.confirmed((final[0]/leg.unit, -final[1]/leg.unit)))
        return ok, sim.keys

    def test_replan_only_one_short_step_from_new_pair(self):
        self.assertEqual(self.drive(), (True, ['d', ('d', .05)]))
        self.assertEqual(self.drive(no_progress=True), (False, ['d', ('d', .05)]))
        self.assertEqual(self.drive(budget=2.75), (False, ['d']))

    def test_interrupted_pair_never_restarts_movement(self):
        for error in (Event.COMBAT, Event.MENU, Event.LOST, (11.6, -10.2, 15.), (11.69, -10.2, 0.)):
            with self.subTest(error=error):
                self.assertEqual(self.drive(interrupt=error), (False, ['d']))
