"""按真实地图表逐段离线核验；不启动游戏或发送输入。"""
from math import dist
from unittest import TestCase, skipUnless
from unittest.mock import Mock,patch

from src.daily_flow.modules import atlas_points, harvest_lines, harvest_nav, harvest_run
from src.daily_flow.modules.exploration import pack


class BundledLines(TestCase):
    def test_catalog(self):
        names = list(harvest_lines.catalog())
        self.assertEqual(len(names), 23)
        self.assertEqual(len(harvest_lines.COMBOS), 3)
        self.assertEqual(harvest_lines.selection(names + list(harvest_lines.COMBOS)), names)


@skipUnless(atlas_points.ROOT.is_dir() and harvest_nav.v4_available(), '需要本机地图和 V4 网格')
class MapLines(TestCase):
    @classmethod
    def setUpClass(cls):
        grid = pack.load_pack(atlas_points.ROOT).grid
        cls.ports = [(p,grid.world_to_map(p['x'],p['y'])) for p in atlas_points.selectable().values()]
        cls.names = list(harvest_lines.catalog())
        cls.lines = [harvest_lines.plans([name],cls.ports)[0] for name in cls.names]

    def test_all_steps_and_height(self):
        from src.daily_flow.modules.harvest_nav_v4 import NavV4Config
        e = harvest_nav._v4()
        cfg = NavV4Config(start_projection_enabled=False, approach_extra_m=0)
        used = set()
        for line in self.lines:
            c = line.candidate
            pos = c.entrance_pos
            for leg in c.legs:
                t = leg.target
                self.assertNotIn(t['id'],used)
                used.add(t['id'])
                self.assertLess(dist(pos,leg.path_uv[0]),0.001)
                self.assertLessEqual(dist(leg.approach_uv,(t['u'],t['v']))*harvest_nav.UNIT,1.5)
                cells = [e.uv_to_grid(*pt) for pt in leg.path_uv]
                if pos == c.entrance_pos:
                    snap = e._snap_to_walkable_safe(*(c.entrance[k] for k in 'xyz'),cfg)
                    self.assertLessEqual(snap[2],2)
                    if cells[0] != snap[:2]:
                        cells = cells[1:]
                    self.assertEqual(cells[0],snap[:2])
                x,y = cells[-1]
                self.assertLessEqual(abs(e.height_m[y,x]-t['z']/100),cfg.max_pickup_dz_m)
                for a,b in zip(cells,cells[1:]):
                    self.assertLessEqual(dist(a,b),1.42)
                    self.assertTrue(e._step_ok(*a,*b,cfg)[0],(a,b))
                pos = leg.approach_uv
        self.assertEqual(len(used),78)

    def simulation(self):
        r = object.__new__(harvest_run.Run)
        r.native = r.lease = r.task = Mock()
        r.unit = harvest_nav.UNIT
        r.ports,r.visits,r.excluded = self.ports,[],set()
        r.check = r.note = Mock()
        r.frame = r.pose = r.ground = None
        def land(t,options):
            r.here = options[0][1]
            return '确认'
        def walk(mover,t,radius,path,planned):
            self.assertTrue(planned)
            r.here = path[-1]
            return True
        r.jump = Mock(side_effect=land)
        r._fresh_uv = lambda:r.here
        r.walk_target = walk
        r.record = lambda t,via,reached:r.visits.append((t['name'],t['id'],reached))
        return r

    def test_all_blocked_is_not_a_success(self):
        r = self.simulation()
        r.walk_target = Mock(return_value=False)
        with patch.object(harvest_nav, 'plan_auto',return_value=None):
            with self.assertRaisesRegex(RuntimeError,'没有靠近'):
                r.collect_lines(self.names[:1])

    def test_mixed_material_execution(self):
        r = self.simulation()
        with patch.object(harvest_nav,'plan_auto',side_effect=AssertionError('不应偏离预置线')):
            r.collect_lines(self.names)
        self.assertEqual(r.jump.call_count,22)
        self.assertEqual(r.visits,[(p['name'],p['id'],True) for line in harvest_lines.plans(self.names,self.ports) for p in line.members])

    def test_missing_and_duplicate_lines(self):
        self.assertEqual(harvest_lines.selection(self.names*2),self.names)
        with self.assertRaises(ValueError):
            harvest_lines.plans(self.names,[])
        with self.assertRaises(ValueError):
            harvest_lines.selection(['不存在'])

    def test_combos_are_exact_and_do_not_repeat_individual_lines(self):
        for name,(count,stops,metres) in zip(harvest_lines.COMBOS,[(3,18,278),(5,39,702),(6,24,756)],strict=True):
            names = harvest_lines.selection([name,self.names[0]])
            plans = harvest_lines.plans(names,self.ports)
            self.assertEqual(len(plans),count)
            self.assertEqual(sum(len(p.members) for p in plans),stops)
            self.assertEqual(round(sum(p.candidate.total_walk_m for p in plans)),metres)

    def test_linked_route_reuses_exact_endpoint_and_real_grid(self):
        from src.daily_flow.modules.harvest_nav_v4 import NavV4Config
        e = harvest_nav._v4()
        cfg = NavV4Config(start_projection_enabled=False)
        a,b = self.names[22],self.names[19]
        for pair in ([a,b],[b,a]):
            plan, = harvest_lines.plans(pair,self.ports)
            self.assertEqual(len(plan.members),4)
            first,link,third,_ = plan.candidate.legs
            self.assertEqual(first.approach_uv,link.path_uv[0])
            self.assertEqual(link.approach_uv,third.start_uv)
            coords = [e.uv_to_grid(*p) for p in link.path_uv]
            for p,q in zip(coords,coords[1:]):
                self.assertLessEqual(dist(p,q),1.42)
                self.assertTrue(e._step_ok(*p,*q,cfg)[0])
            self.assertLess(plan.candidate.total_walk_m,285)
