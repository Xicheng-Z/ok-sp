"""按默认路径访问随包底图，所有用户目录操作限定在临时目录内。"""
import json
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest import TestCase
from unittest.mock import Mock, patch

from src.daily_flow.modules.exploration import resources as res
from tests.test_explore_resources import _build_valid_route

BUILTIN = 'builtin:silverpalace_ground_20261218_222436'
LOCAL = 'local:silverpalace_ground_20261218_222436'


class BundledMapTest(TestCase):
    def setUp(self):
        self.root = Path(self.enterContext(TemporaryDirectory())).resolve()
        self.store = self.root / 'configs' / 'map_resources'
        self.enterContext(patch.object(res, '_DEFAULT_STORE', self.store))
        self.manager = res.MapResourceManager()

    def test_default_and_task_paths_see_checked_map_without_installing(self):
        for manager in (self.manager, res.MapResourceManager(self.store)):
            self.assertEqual(manager.active_id(), BUILTIN)
            self.assertEqual(manager.list_installed(), (BUILTIN,))
            status = manager.status()
            self.assertTrue(status.ready, status)
            self.assertEqual(status.installed_ids, (BUILTIN,))
            self.assertEqual(status.active_resource_id, BUILTIN)
            self.assertEqual(status.supported_regions, ())
            self.assertEqual(manager.status(expected_coord_version='wrong').code, 'version')
        loaded = self.manager.load_active(expected_coord_version=res.DEFAULT_COORD_VERSION)
        self.assertEqual(loaded.grid.size, (5120, 4096))
        self.assertEqual(loaded.grid.center_px, (2048., 2048.))
        self.assertEqual(len(loaded.tile_digests), 20)
        self.assertEqual(len(loaded.manifest.regions), 12)
        self.assertTrue(loaded.manifest.redistributable)
        self.assertIn('版权归游戏方', loaded.manifest.license)
        self.assertFalse(self.store.exists())

    def test_ground_decodes_and_is_grayscale(self):
        from importlib.util import find_spec
        if not find_spec('cv2'):
            self.skipTest('需要 OpenCV 解码')
        loaded = self.manager.load_active()
        for tile in loaded.tile_paths.values():
            self.assertEqual(tile.read_bytes()[24:26], b'\x08\x00')
        ground = res.load_resource_ground(loaded)
        self.assertEqual(ground.shape, (4096, 5120))
        self.assertGreater(ground.max(), ground.min())

    def test_no_region_authorizes_movement_even_with_valid_route(self):
        loaded = self.manager.load_active()
        for rid in loaded.manifest.regions:
            tracker = Mock()
            with self.assertRaisesRegex(res.ResourceError, '尚未完成实测'):
                self.manager.load_active(region_id=rid, require_supported_region=True, tracker=tracker)
            tracker.lose.assert_called()
        region = next(rid for rid, spec in loaded.manifest.regions.items() if 1001 in spec.tile_ids)
        route = _build_valid_route(resource_id=BUILTIN, region_id=region)
        self.assertEqual(self.manager.check_route(route).code, 'unverified_region')
        report = self.manager.check_route(route, require_supported_region=False)
        self.assertTrue(report.route_valid)
        self.assertTrue(report.can_view_route)
        self.assertFalse(report.region_verified)
        self.assertFalse(report.can_move)

    def test_local_selection_restart_remove_and_no_activate(self):
        source = res.write_synthetic_resource_pack(self.root / 'map', resource_id=LOCAL)
        self.manager.import_pack(source, activate=False)
        self.assertEqual(self.manager.active_id(), BUILTIN)
        self.assertEqual(self.manager.list_installed(), (BUILTIN, LOCAL))
        self.manager.set_active(LOCAL)
        restarted = res.MapResourceManager()
        self.assertEqual(restarted.active_id(), LOCAL)
        self.assertEqual(restarted.load_active().manifest.supported_regions, ('linhe',))
        tracker = Mock()
        restarted.set_active(BUILTIN, tracker=tracker)
        tracker.lose.assert_called_once()
        self.assertEqual(self.manager.active_id(), BUILTIN)
        self.assertIn(LOCAL, self.manager.list_installed())
        self.manager.import_pack(source)
        self.assertEqual(self.manager.active_id(), LOCAL)
        self.assertTrue(self.manager.remove(LOCAL))
        self.assertEqual(restarted.load_active().manifest.resource_id, BUILTIN)

    def test_custom_store_stays_isolated(self):
        manager = res.MapResourceManager(self.root / 'separate')
        self.assertIsNone(manager.active_id())
        self.assertEqual(manager.list_installed(), ())
        self.assertEqual(manager.status().code, 'missing')

    def test_broken_active_pack_or_index_does_not_silently_change_maps(self):
        source = res.write_synthetic_resource_pack(self.root / 'map', resource_id=LOCAL)
        local = self.manager.import_pack(source)
        next(iter(local.tile_paths.values())).write_bytes(b'broken')
        self.assertEqual(self.manager.status().code, 'corrupt')
        self.assertEqual(self.manager.active_id(), LOCAL)
        tracker = Mock()
        with self.assertRaises(res.ResourceError):
            self.manager.load_active(tracker=tracker)
        tracker.lose.assert_called()
        (self.store / res.INDEX_NAME).write_text('{"active":"lost","packs":{}}', encoding='utf-8')
        self.assertIsNone(self.manager.active_id())
        self.assertEqual(self.manager.status().code, 'corrupt')

    def test_builtin_cannot_be_removed_shadowed_or_modified_to_enable_movement(self):
        with self.assertRaisesRegex(res.ResourceError, '不能.*移除'):
            self.manager.remove(BUILTIN)
        source = res.write_synthetic_resource_pack(self.root / 'other', resource_id=BUILTIN)
        with self.assertRaisesRegex(res.ResourceError, '替换内置地图'):
            self.manager.import_pack(source)
        manifest = json.loads((res._BUNDLED / res.MANIFEST_NAME).read_bytes())
        next(iter(manifest['regions'].values()))['supported'] = True
        (source / res.MANIFEST_NAME).write_text(json.dumps(manifest), encoding='utf-8')
        with patch.object(res, '_BUNDLED', source):
            self.assertEqual(self.manager.status().code, 'corrupt')
            with self.assertRaisesRegex(res.ResourceError, '内置地图清单'):
                self.manager.set_active(BUILTIN)
        self.assertFalse(self.store.exists())
