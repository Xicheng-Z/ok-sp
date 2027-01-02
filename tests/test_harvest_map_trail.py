"""Offline, real Qt map entry points. Only the position stream/atlas are fixtures."""
import importlib.util
import os
import sys
from pathlib import Path
from types import ModuleType, SimpleNamespace as NS
from unittest import TestCase, main
from unittest.mock import patch

if sys.platform.startswith('linux') and not os.environ.get('DISPLAY'):
    os.environ.setdefault('QT_QPA_PLATFORM', 'offscreen')

from PySide6.QtGui import QColor, QImage, QPainter
from PySide6.QtWidgets import QApplication

from src import harvest_overlay as overlay


class MapTrailTests(TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app = QApplication.instance() or QApplication([])

    def setUp(self):
        ground = NS(data=bytes([64])*(256*256), shape=(256,256), strides=(256,1))
        grid = NS(units_per_px=100, world_to_map=lambda x,y:(x,y))
        self.h = NS(pack=NS(load_pack=lambda _:NS(grid=grid),load_ground=lambda _:ground),
                    atlas_points=NS(ROOT='fixture',selectable=lambda:{'X · Test · 1':dict(x=82,y=80)}),
                    harvest_materials=NS(breakthrough_materials=lambda:{}),
                    visible_materials=lambda *_:[], harvest_locate=NS(Locator=None))
        # Import only the real map window, not the Windows game/task runtime.
        modules = ModuleType('src.daily_flow.modules')
        modules.harvest_run = self.h
        spec = importlib.util.spec_from_file_location('_map_trail_fixture', Path(overlay.__file__).with_name('harvest_map_view.py'))
        self.view = importlib.util.module_from_spec(spec)
        with patch.dict(sys.modules, {'src.daily_flow.modules':modules}):
            spec.loader.exec_module(self.view)
        self.enterContext(patch.multiple(overlay,_live=None,external_map=None,recording_material=None,recording_session=None))
        self.task = NS(executor=NS(can_capture=lambda:True,method=NS(get_frame=lambda **kw:object())))

    def open(self, automatic=False, material='material'):
        with patch.object(self.view.Thread,'start',lambda _:None):
            m = self.view.open_map(self.task,material,50,automatic=automatic)
        self.addCleanup(m.close)
        m.live_timer.stop()
        m.zoom=3
        return m

    def observe(self,m,samples):
        # Step through the actual observe -> live -> paint pipeline without controlling a game.
        now=[10.]
        poses=iter(samples)
        class Locator:
            def __init__(self,_): pass
            def sample(self,frame):
                pose=next(poses)
                self.reason='confirmed' if pose is not None else 'lost'
                return pose
        captures=[]
        class Steps:
            n=0
            def wait(self,delay):
                if delay!=.14:
                    return False
                if self.n:
                    m.live()
                    captures.append((m.pose,tuple(m.track),m.follow))
                if self.n==len(samples):
                    return True
                self.n+=1
                now[0]+=.2
                if overlay.recording_session is not None:
                    overlay.recording_session.map_frame=(now[0],object())
                return False
        with (patch.object(m,'stop',Steps()),patch.object(self.h.harvest_locate,'Locator',Locator),
              patch.object(self.view,'monotonic',lambda:now[0]),
              patch.dict(sys.modules,{'src.resolution':NS(normalize_frame=lambda f:f)})):
            m.observe()
        return captures

    def painted(self,m,point):
        image = m.canvas.grab().toImage()
        pixel = image.pixelColor((m.canvas.xy(point) * image.devicePixelRatio()).toPoint())
        return pixel.green()>180 and pixel.green()>pixel.red()+60 and pixel.blue()>140

    def test_position_map_uses_bundled_ground_without_catalog_or_recording_coordinates(self):
        from tempfile import TemporaryDirectory
        from src.daily_flow.modules.exploration import resources
        store = Path(self.enterContext(TemporaryDirectory()))
        self.enterContext(patch.object(resources, '_DEFAULT_STORE', store))
        from src.daily_flow.modules import live_material_points as layer
        self.enterContext(patch.object(layer, 'STORE', store / 'points.json'))
        self.enterContext(patch.object(layer.atlas_points, 'ROOT', store / 'missing'))
        with (patch.object(self.view.Thread, 'start'), patch.object(self.h.pack, 'load_pack', side_effect=AssertionError),
              patch.object(self.h.atlas_points, 'selectable', side_effect=AssertionError)):
            m = self.view.open_position_map(self.task)
            self.addCleanup(m.close)
            self.assertIs(self.view.open_position_map(self.task), m)
        m.live_timer.stop()
        self.assertEqual(m.ground.shape, (4096, 5120))
        self.assertTrue(m.sidebar.isHidden())
        self.assertFalse(m.points or m.ports)
        self.assertFalse(m.canvas.grab().isNull())
        poses = [(2010, 2050, 12), (2012, 2050, 13), None]
        captures = self.observe(m, poses)
        self.assertEqual([c[0] for c in captures], poses)
        self.assertEqual(m.center, poses[1][:2])
        self.assertIsNone(m.pose)
        m.switch_size()
        m.switch_size()
        self.assertTrue(m.sidebar.isHidden())
        overlay.recording_material = 'other'
        overlay.recording_session = NS()
        m.live()
        self.assertFalse(m.active)
        self.assertFalse(m.track)
        m.close()
        self.assertIsNone(overlay.external_map)

    def test_position_map_import_filter_nearest_and_restore(self):
        from tempfile import TemporaryDirectory
        from src.daily_flow.modules import live_material_points as layer
        from src.daily_flow.modules.exploration import resources
        root = Path(self.enterContext(TemporaryDirectory()))
        self.enterContext(patch.object(resources, '_DEFAULT_STORE', root))
        self.enterContext(patch.object(layer.atlas_points, 'ROOT', root / 'missing'))
        self.enterContext(patch.object(layer, 'STORE', root / 'saved.json'))
        self.enterContext(patch.object(self.view.Thread, 'start'))
        m = self.view.open_position_map(self.task)
        self.addCleanup(m.close)
        grid = m.point_bar.grid
        a, b = (2010, 2050), (2210, 2050)
        first = list(grid.map_to_world(*a))
        second = list(grid.map_to_world(*b))
        from src.daily_flow.modules import gather_route, gather_routes, harvest_lines
        routes = root / 'routes'
        routes.mkdir()
        self.enterContext(patch.object(gather_route, 'ROOT', routes))
        trajectory = {'version': 1, 'origin': {}, 'points': [[0, 0], [1, 0], [2, 0]], 'checks': []}
        gather_route.store(1, '轨迹', trajectory)
        route = gather_route.folder(1) / '轨迹.json'
        selected = root / gather_routes.FILE
        book = gather_routes.Routes(selected)
        book.saved['样本巡逻'] = {
            '巡逻点': next(iter(gather_routes.SPOT)), '日期': '2027-01-02 00:00:00',
            '轨迹': [{'位置': [0, y]} for y in range(0, 25, 2)],
        }
        book.save()
        planned = root / 'harvest_lines.json'
        planned.write_bytes(b'{"combos":{}}')
        self.enterContext(patch.object(harvest_lines, 'SOURCE', planned))
        originals = {path: path.read_bytes() for path in (route, selected, planned)}
        source = root / 'input.json'
        source.write_bytes(layer.encode({'花': [first, first], '果': [second]}))
        source_raw = source.read_bytes()
        with patch.object(self.view.QFileDialog, 'getOpenFileName', return_value=(str(source), '')):
            m.point_bar.import_points()
        self.assertEqual(m.points, (a, b))
        self.assertFalse(m.canvas.grab().isNull())
        m.point_bar.box.setCurrentIndex(2)
        self.assertEqual(m.points, (b,))
        self.observe(m, [(*a, 0)])
        self.assertIn('果', m.caption)
        self.assertIn('78 米', m.caption)
        m.point_bar.box.setCurrentIndex(3)
        self.assertFalse(m.points)
        self.assertEqual({path: path.read_bytes() for path in originals}, originals)
        self.assertEqual(gather_route.load(1, '轨迹'), trajectory)
        self.assertEqual(gather_routes.Routes(selected).saved, book.saved)
        self.assertEqual(source.read_bytes(), source_raw)
        m.close()
        source.unlink()
        reopened = self.view.open_position_map(self.task)
        self.addCleanup(reopened.close)
        self.assertEqual(reopened.points, (a, b))

    def test_position_map_reloads_grid_after_active_map_changes(self):
        from tempfile import TemporaryDirectory
        from src.daily_flow.modules.exploration import resources
        from src.daily_flow.modules import live_material_points as layer
        root = Path(self.enterContext(TemporaryDirectory())).resolve()
        self.enterContext(patch.object(resources, '_DEFAULT_STORE', root / 'maps'))
        self.enterContext(patch.object(layer, 'STORE', root / 'points.json'))
        self.enterContext(patch.object(layer.atlas_points, 'ROOT', root / 'missing'))
        self.enterContext(patch.object(self.view.Thread, 'start'))
        manager = resources.MapResourceManager()
        built = manager.load_active()
        world = built.grid.map_to_world(2010, 2050)
        layer.STORE.write_bytes(layer.encode({'花': [list(world)]}))
        first = self.view.open_position_map(self.task)
        self.addCleanup(first.close)
        first.live_timer.stop()
        self.observe(first, [(2010, 2050, 12)])
        self.assertEqual(first.points, ((2010, 2050),))
        self.assertIsNotNone(first.pose)

        source = resources.write_synthetic_resource_pack(root / 'incoming', center_world=world)
        local = manager.import_pack(source)
        first.live()
        self.assertIsNone(first.pose)
        self.assertFalse(first.track)
        self.assertTrue(first.stop.is_set())
        second = self.view.open_position_map(self.task)
        self.addCleanup(second.close)
        second.live_timer.stop()
        self.assertIsNot(first, second)
        self.assertEqual(second.ground.shape, (256, 256))
        self.assertEqual(second.points, (local.grid.world_to_map(*world),))
        self.assertIsNone(second.pose)
        self.assertFalse(second.track)

        self.observe(second, [(128, 128, 24)])
        self.assertIsNotNone(second.pose)
        manager.set_active(built.manifest.resource_id)
        # Reopen before the timer can observe the switch.
        third = self.view.open_position_map(self.task)
        self.assertTrue(second.stop.is_set())
        self.assertIsNone(second.pose)
        self.assertFalse(second.track)
        self.addCleanup(third.close)
        third.live_timer.stop()
        self.assertIsNot(second, third)
        self.assertEqual(third.ground.shape, (4096, 5120))
        self.assertEqual(third.points, ((2010, 2050),))
        self.assertIsNone(third.pose)
        self.assertFalse(third.track)

    def test_position_map_reports_invalid_resource_without_starting_capture(self):
        from src.daily_flow.modules.exploration import resources
        with (patch.object(resources.MapResourceManager, 'load_active', side_effect=ValueError('地图损坏')),
              patch.object(self.view.QMessageBox, 'warning') as warning, patch.object(self.view.Thread, 'start') as start):
            self.assertIsNone(self.view.open_position_map(self.task))
            warning.assert_called_once()
            start.assert_not_called()

    def test_paint_projects_edge_markers_but_skips_distant_points_after_pan(self):
        owner = NS(center=(100, 100), zoom=2, selected='near', focus=(100, 100), unit=1, reach=50)
        edge, far = (185, 100), (100, 300)
        owner.ports = [('near', edge), ('far', far)]
        owner.points = [edge, far]
        owner.matches = [NS(uv=edge, key='near'), NS(uv=far, key='far')]
        owner.catalog = NS(completed=set())
        owner.current = owner.matches[0]
        image = QImage(320, 240, QImage.Format_RGB32)
        for cls, count in ((self.view.Canvas, 2), (self.view.ClueCanvas, 1)):
            canvas = cls(owner)
            canvas.resize(320, 240)
            for center, visible in (((100, 100), edge), ((100, 300), far)):
                owner.center = center
                with patch.object(canvas, 'xy', wraps=canvas.xy) as project, QPainter(image) as painter:
                    canvas.paint_points(painter)
                    self.assertEqual([call.args[0] for call in project.call_args_list], [visible] * count)

    def test_clues_use_existing_pose_and_only_manual_progress(self):
        from pathlib import Path
        from tempfile import TemporaryDirectory
        from src.daily_flow.modules import atlas_clues as clues

        m = self.open()
        m.pose = (90, 74, 0)
        items = [clues.Marker('SP1', 5, '测试区', (90, 74), '0012', '高处'),
                 clues.Marker('SP2', 59, '测试区', (102, 83), '', '楼梯'),
                 clues.Marker('SP3', 2, '测试区', (123, 80), '', '楼层未知', 500, True),
                 clues.Marker('SP4', 3, '测试区', (133, 80), '', '楼层未知', 0, False),
                 clues.Marker('SP5', 2, '测试区', (633, 80), '', '楼层未知')]
        with TemporaryDirectory() as folder:
            catalog = clues.Catalog({p.key: p for p in items}, Path(folder)/'flags.json')
            with (patch.object(clues, 'load', return_value=catalog),
                  patch.object(self.view.QFileDialog, 'getOpenFileName', return_value=('fixture', '')),
                  patch.object(self.view.Thread, 'start', side_effect=AssertionError('不应另起取帧线程'))):
                m.open_clues()
                self.app.processEvents()
                panel = m.findChild(self.view.ClueMap)
                self.assertIsNotNone(panel)
                self.addCleanup(panel.close)
                self.assertFalse(panel.windowFlags() & self.view.Qt.WindowDoesNotAcceptFocus)
                panel.search.setText('0012')
                self.assertIn('0012', panel.description.text())
                self.assertEqual(panel.pose, m.pose)
                self.assertEqual(panel.current.key, 'SP1')
                self.assertFalse(catalog.path.exists())
                panel.arrived.click()
                self.assertTrue(panel.arrived.isChecked())
                self.assertFalse(panel.finished_flag.isChecked())
                panel.related(1)
                self.assertEqual(panel.current.key, 'SP2')
                panel.finished_flag.click()
                self.assertEqual(catalog.arrived, {'SP1'})
                self.assertEqual(catalog.completed, {'SP2'})
                panel.kind.setCurrentText(clues.WITH_CONDITION)
                self.assertEqual(panel.current.key, 'SP3')
                self.assertIn('全图条件资料覆盖 2/3 箱', panel.count.text())
                self.assertEqual(panel.results.count(), 1)
                self.assertIn('箱体高度 Z 500', panel.description.text())
                self.assertIn('有解锁条件', panel.description.text())
                self.assertIn('高差 -500', panel.links.itemText(1))
                self.assertEqual(catalog.completed, {'SP2'})
                panel.search.setText('无匹配')
                self.assertIn('匹配 0 个', panel.count.text())
                self.assertIn('全图条件资料覆盖 2/3 箱', panel.count.text())
                self.assertIsNone(panel.current)
                self.assertFalse(panel.finished_flag.isEnabled())
                m.pose = None
                panel.tick()
                self.assertFalse(panel.nearest.isEnabled())
                self.assertFalse(panel.canvas.grab().isNull())

    def test_condition_filter_distinguishes_unknown_from_no_matches(self):
        from pathlib import Path
        from tempfile import TemporaryDirectory
        from src.daily_flow.modules import atlas_clues as clues

        m = self.open()
        box = clues.Marker('SP1', 2, '测试区', (90, 74), '', '楼层未知')
        with TemporaryDirectory() as folder:
            catalog = clues.Catalog({box.key: box}, Path(folder)/'flags.json')
            panel = self.view.ClueMap(m, catalog)
            self.addCleanup(panel.close)
            panel.kind.setCurrentText(clues.WITH_CONDITION)
            self.assertIn('暂无可核对的宝箱条件资料', panel.count.text())
            self.assertIsNone(panel.current)
            self.assertFalse(panel.finished_flag.isEnabled())
            panel.kind.setCurrentIndex(0)
            self.assertIn('1 个地面点位', panel.count.text())
            self.assertEqual(panel.current, box)
            self.assertFalse(catalog.path.exists())

    def test_generic_map_keeps_ports_and_track_without_reading_materials(self):
        with patch.object(self.h.harvest_materials,'breakthrough_materials',side_effect=AssertionError):
            m=self.open(material=overlay.GENERIC)
            self.assertEqual(m.points, [])
            self.assertEqual(m.list.count(), 1)
            self.assertNotIn('材料', m.place.text())
            overlay.recording_material=overlay.GENERIC
            overlay.recording_session=NS(map_frame=None)
            feed=overlay._live=overlay.Feed(1,None)
            goal=({'name':overlay.GENERIC,'recording':1,'u':90,'v':60,'manual':True},1,1,1.)
            for x in (60,70):
                feed.update((x,60,0),goal)
                m.live()
            self.assertEqual(m.track, ((60,60),(70,60)))
            self.assertIn('录制中', m.status.text())
            self.assertNotIn('0 点', m.status.text())

    def test_open_map_draws_each_confirmed_sample_before_recording(self):
        m=self.open()
        a,b,c=(50,50,0),(60,50,0),(60,60,90)
        frames=self.observe(m,[a,b,c])
        self.assertEqual(frames[1][1],(a[:2],b[:2]))
        self.assertEqual(frames[2][1],(a[:2],b[:2],c[:2]))
        self.assertEqual(m.center,c[:2])
        self.assertTrue(self.painted(m,(55,50)))  # not the player marker or a planned route
        self.assertFalse(self.painted(m,(55,55))) # the corner was not shortcut

    def test_compact_waiting_map_keeps_manual_pan_and_breaks_after_loss(self):
        overlay.recording_session=NS(map_status='waiting for teleport',map_frame=None)
        overlay.recording_material='material'
        m=self.open(automatic=True)
        m.live()
        m.select(0)  # same paused-follow state as browsing
        saved_center=m.center
        a,b,c,d=(54,76,0),(64,76,0),(97,76,0),(107,76,0)
        frames=self.observe(m,[a,b,None,c,d])
        self.assertTrue(m.compact)
        self.assertEqual(m.center,saved_center)
        self.assertFalse(any(f[2] for f in frames))
        self.assertIsNone(frames[2][0])
        self.assertEqual(frames[-1][1],(a[:2],b[:2],None,c[:2],d[:2]))
        self.assertEqual(m.caption,overlay.recording_session.map_status)
        self.assertTrue(self.painted(m,(59,76)))
        self.assertFalse(self.painted(m,(82,76)))
        self.assertTrue(self.painted(m,(102,76)))

    def test_recording_map_breaks_on_time_gap_or_position_jump_without_bridging(self):
        overlay.recording_material='material'
        overlay.recording_session=NS(map_frame=None)
        feed=overlay._live=overlay.Feed(1,None)
        goal=({'name':'material','recording':1,'u':90,'v':60,'manual':True},1,1,1.)
        m=self.open(automatic=True)
        for stamp,xy in [(1,(20,60)),(1.1,(30,60)),(1.2,(80,60)),(1.3,(90,60)),
                         (3.,(95,60)),(3.1,(105,60))]:
            with patch.object(overlay,'monotonic',lambda:stamp),patch.object(self.view,'monotonic',lambda:stamp):
                feed.update((*xy,0),goal)
                m.live()
        self.assertEqual(m.track,((20,60),(30,60),None,(80,60),(90,60),None,(95,60),(105,60)))
        self.assertTrue(self.painted(m,(85,60)))
        self.assertFalse(self.painted(m,(65,60)))
        image=QImage(360,270,QImage.Format_RGB32)
        ground=QImage(200,200,QImage.Format_RGB32)
        ground.fill(QColor('black'))
        painter=QPainter(image)
        try:
            overlay.paint(painter,ground,feed.snapshot)  # original recording overlay also accepts gaps
        finally:
            painter.end()

    def test_recording_loss_keeps_old_segment_not_a_bridge_and_reset_still_clears(self):
        feed=overlay.Feed(0,None)
        goal=({'recording':1,'name':'material'},1,1,1.)
        feed.update((1,2,0),goal)
        feed.update((6,2,0),goal)
        feed.update(None,goal)
        self.assertTrue(feed.snapshot[2][0]['lost'])
        feed.update((7,4,0),goal)
        self.assertEqual(feed.snapshot[-1],((1,2),(6,2),None,(7,4)))
        feed.update(None,None)
        self.assertIsNone(feed.snapshot)
        self.assertFalse(feed.track)

    def test_fresh_session_never_displays_previous_previews(self):
        m=self.open()
        self.observe(m,[(50,50,0),(55,50,0)])
        overlay.recording_session=NS(map_status='waiting',map_frame=None)
        overlay.recording_material='material'
        with patch.object(self.view,'monotonic',lambda:10.45):
            m.live()
        self.assertEqual(m.track,())
        self.assertIsNone(m.pose)

    def test_exact_tip_is_live_stationary_updates_are_bounded(self):
        feed=overlay.Feed(0,None)
        goal=({'name':'a'},1,1,1.)
        for i in range(1000):
            feed.update((i*2,0,0),goal)
        self.assertLessEqual(len(feed.snapshot[-1]),500)
        for _ in range(100):
            feed.update((1998.5,0,90),goal)
        self.assertEqual(feed.snapshot[-1][-1],(1998.5,0))
        self.assertLessEqual(len(feed.snapshot[-1]),500)
        self.assertEqual(feed.snapshot[-1].count((1998.5,0)),1)


if __name__=='__main__':
    main()
