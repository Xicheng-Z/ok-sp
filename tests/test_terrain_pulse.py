"""近端角度来自本次位姿，不能被离散路径第一段覆盖。"""
from unittest import TestCase

from src.daily_flow.modules.exploration.geo import MapGrid
from src.daily_flow.modules.harvest_terrain import GroundLeg
from tests.test_harvest_terrain import make_area
from tests.test_terrain_finish import Accelerating


class PulseTests(TestCase):
    def test_subcell_short_step_keeps_verified_key(self):
        for side, key in ((-1, 'a'), (1, 'd')):
            with self.subTest(side=side):
                grid = MapGrid((100, 100), 1, 1, (0., 0.), 20., {(0, 0): 0})
                leg = GroundLeg(grid, make_area(), (60+side*5, 51), 0, 2.6)
                target = leg.metres(leg.goal)
                pose = (target[0]-side*1.023, target[1]+.103, (side*6.25) % 360)
                final = (target[0]+side*.09, target[1]-.02, pose[2])
                sim = Accelerating([pose]*2 + [final]*8)
                ok = leg.follow(sim, sim, lambda: None, target, .32, pause=sim.sleep,
                                turn=lambda *_: self.fail('方向匹配时无须转镜头'))
                self.assertEqual(sim.keys, [(key, .05)])
                self.assertTrue(ok)
                self.assertTrue(leg.confirmed((final[0]/leg.unit, -final[1]/leg.unit)))
