"""大世界地图定位资源适配与校验离线测试（#389）。

只使用纯代码合成资源与临时目录，不依赖开发机资料库，不连接游戏，不发送输入。
"""
import contextlib
import hashlib
import importlib.util
import io
import json
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch

from src.config import build_config
from src.daily_flow.modules.exploration import pack as dev_pack
from src.daily_flow.modules.exploration.resources import (
    COORD_SYSTEM_MAP_PX,
    DEFAULT_COORD_VERSION,
    GROUND_FLOOR,
    MANIFEST_NAME,
    MapResourceManager,
    ResourceError,
    ResourceReference,
    check_route_compatibility,
    load_manifest,
    load_resource_ground,
    verify_reference_points,
    verify_resource_dir,
    write_synthetic_resource_pack,
)
from tools import map_resource as cli


class _DummyTracker:
    """无 OpenCV 环境下验证失锁联动保护的最小替身。"""

    def __init__(self):
        self.locked = True
        self.epoch = 1
        self.lost_reasons = []

    def lose(self, reason='external'):
        if self.locked:
            self.epoch += 1
        self.locked = False
        self.lost_reasons.append(reason)


class PortableResourceLifecycleTests(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.tmp = Path(tmp.name).resolve()
        self.store = self.tmp / 'portable_app' / 'configs' / 'map_resources'

    def test_clean_portable_dir_import_restart_rollback_remove_and_other_tasks_unaffected(self):
        # 1. 全新干净目录：未装地图资源时 status 清晰报 missing，且其他任务正常配置注册
        mgr = MapResourceManager(self.store)
        st0 = mgr.status()
        self.assertFalse(st0.ready)
        self.assertEqual(st0.code, 'missing')
        self.assertIn('不受影响', st0.message)

        cfg = build_config('test.exe')
        task_names = [name for _, name in cfg['onetime_tasks']]
        self.assertIn('DailyUnifiedTask', task_names)
        self.assertIn('HotelTask', task_names)

        # 2. 导入合法合成资源包
        src_pack = write_synthetic_resource_pack(
            self.tmp / 'incoming_v1',
            resource_id='synth:linhe_ground_v1',
            coord_version=DEFAULT_COORD_VERSION,
            region_id='linhe',
            supported=True,
        )
        loaded = mgr.import_pack(src_pack)
        self.assertEqual(loaded.manifest.resource_id, 'synth:linhe_ground_v1')
        self.assertEqual(loaded.grid.size, (256, 256))

        # 索引与清单不得写入本机绝对路径
        index_text = (self.store / 'index.json').read_text(encoding='utf-8')
        self.assertNotIn(str(self.tmp), index_text)
        self.assertNotIn(self.tmp.name, index_text)

        # 3. 模拟重启：新建 MapResourceManager 实例，自动识别并加载已激活资源
        restarted = MapResourceManager(self.store)
        st1 = restarted.status(expected_coord_version=DEFAULT_COORD_VERSION)
        self.assertTrue(st1.ready)
        self.assertEqual(st1.active_resource_id, 'synth:linhe_ground_v1')
        self.assertEqual(st1.supported_regions, ('linhe',))
        active = restarted.load_active(region_id='linhe', require_supported_region=True)
        self.assertEqual(active.grid.units_per_px, 39.0625)

        # 4. 失败回退：导入损坏包（篡改分块摘要）必须拒绝且保留原可用资源
        bad_pack = write_synthetic_resource_pack(
            self.tmp / 'incoming_bad',
            resource_id='synth:linhe_ground_v1',
            seed=9,
        )
        first_tile = next((bad_pack / 'tiles').glob('*.png'))
        first_tile.write_bytes(first_tile.read_bytes() + b'corrupt')
        with self.assertRaises(ResourceError) as ctx:
            restarted.import_pack(bad_pack)
        self.assertEqual(ctx.exception.code, 'corrupt')
        self.assertTrue(restarted.status().ready)
        self.assertEqual(restarted.load_active().manifest.resource_id, 'synth:linhe_ground_v1')

        # 5. 移除后恢复干净未安装状态，且同步作废旧定位
        tracker = _DummyTracker()
        self.assertTrue(restarted.remove('synth:linhe_ground_v1', tracker=tracker))
        self.assertFalse(tracker.locked)
        self.assertEqual(tracker.lost_reasons, ['external'])
        st2 = MapResourceManager(self.store).status()
        self.assertFalse(st2.ready)
        self.assertEqual(st2.code, 'missing')

    def test_error_matrix_missing_digest_traversal_region_unverified_and_version_mismatch(self):
        pack_dir = write_synthetic_resource_pack(
            self.tmp / 'base_pack',
            resource_id='synth:linhe_ground_v1',
            coord_version=DEFAULT_COORD_VERSION,
            region_id='linhe',
            supported=False,  # 默认未实测区域不可标为支持
        )
        loaded = verify_resource_dir(pack_dir)
        self.assertEqual(loaded.manifest.supported_regions, ())

        # 未验证区域：路线基础信息可查看，但严格阻止移动并作废定位
        ref = ResourceReference(
            resource_id='synth:linhe_ground_v1',
            coord_version=DEFAULT_COORD_VERSION,
            region_id='linhe',
            floor=GROUND_FLOOR,
            units_per_px=39.0625,
        )
        t1 = _DummyTracker()
        rep_unverified = check_route_compatibility(ref, loaded, require_supported_region=True, tracker=t1)
        self.assertFalse(rep_unverified.compatible)
        self.assertFalse(rep_unverified.can_move)
        self.assertTrue(rep_unverified.can_view_route)
        self.assertEqual(rep_unverified.code, 'unverified_region')
        self.assertFalse(t1.locked)

        # 错误分区、坐标版本不匹配、资源标识不匹配、比例不匹配、非地面楼层均阻断移动但保留路线可读
        for label, bad_ref, expected_code in (
            ('错误分区', ResourceReference('synth:linhe_ground_v1', DEFAULT_COORD_VERSION, 'unknown_region'), 'region'),
            ('坐标版本不匹配', ResourceReference('synth:linhe_ground_v1', '20250101_000000', 'linhe'), 'version'),
            ('资源标识不匹配', ResourceReference('synth:other_v2', DEFAULT_COORD_VERSION, 'linhe'), 'resource_mismatch'),
            ('比例不匹配', ResourceReference('synth:linhe_ground_v1', DEFAULT_COORD_VERSION, 'linhe', units_per_px=50.0), 'scale_mismatch'),
            ('非地面楼层', ResourceReference('synth:linhe_ground_v1', DEFAULT_COORD_VERSION, 'linhe', floor='upper_1'), 'floor'),
        ):
            with self.subTest(label=label):
                tr = _DummyTracker()
                rep = check_route_compatibility(bad_ref, loaded, require_supported_region=False, tracker=tr)
                self.assertFalse(rep.can_move)
                self.assertTrue(rep.can_view_route)
                self.assertEqual(rep.code, expected_code)
                self.assertFalse(tr.locked)
                self.assertTrue(rep.fix_hint)

        # 缺失资源时仍允许查看路线基础信息，但阻止移动
        t_miss = _DummyTracker()
        rep_miss = check_route_compatibility(ref, None, tracker=t_miss)
        self.assertFalse(rep_miss.can_move)
        self.assertTrue(rep_miss.can_view_route)
        self.assertEqual(rep_miss.code, 'missing')
        self.assertFalse(t_miss.locked)

        # 路线引用不得夹带底图或本机路径
        with self.assertRaises(ResourceError) as ctx:
            ResourceReference.from_dict({'resource_id': 'a', 'coord_version': 'v1', 'region_id': 'r1', 'tiles': []})
        self.assertEqual(ctx.exception.code, 'invalid')
        for bad_id in (r'C:\dev\pack', '/Users/test/pack', '../escape'):
            with self.subTest(bad_id=bad_id), self.assertRaises(ResourceError) as ctx:
                ResourceReference(bad_id, DEFAULT_COORD_VERSION, 'linhe')
            self.assertEqual(ctx.exception.code, 'unsafe')

        # 路径越界（../）与重复 JSON 键拒绝
        raw = json.loads((pack_dir / MANIFEST_NAME).read_text(encoding='utf-8'))
        traversal_dir = self.tmp / 'traversal_pack'
        traversal_dir.mkdir()
        raw_bad = json.loads(json.dumps(raw))
        raw_bad['tiles'][0]['file'] = '../escape.png'
        (traversal_dir / MANIFEST_NAME).write_text(json.dumps(raw_bad), encoding='utf-8')
        with self.assertRaises(ResourceError) as ctx:
            load_manifest(traversal_dir)
        self.assertEqual(ctx.exception.code, 'unsafe')

        dup_dir = self.tmp / 'dup_pack'
        dup_dir.mkdir()
        (dup_dir / MANIFEST_NAME).write_text('{"manifest_version": 1, "manifest_version": 1}', encoding='utf-8')
        with self.assertRaises(ResourceError) as ctx:
            load_manifest(dup_dir)
        self.assertEqual(ctx.exception.code, 'corrupt')

        # 缺分块文件
        missing_tile_dir = write_synthetic_resource_pack(self.tmp / 'missing_tile_pack')
        next((missing_tile_dir / 'tiles').glob('*.png')).unlink()
        with self.assertRaises(ResourceError) as ctx:
            verify_resource_dir(missing_tile_dir)
        self.assertEqual(ctx.exception.code, 'incomplete')

        # 不支持的清单版本
        ver_dir = write_synthetic_resource_pack(self.tmp / 'bad_ver_pack')
        m_ver = json.loads((ver_dir / MANIFEST_NAME).read_text(encoding='utf-8'))
        m_ver['manifest_version'] = 99
        (ver_dir / MANIFEST_NAME).write_text(json.dumps(m_ver), encoding='utf-8')
        with self.assertRaises(ResourceError) as ctx:
            load_manifest(ver_dir)
        self.assertEqual(ctx.exception.code, 'version')

    def test_reference_points_coordinate_consistency(self):
        pack_dir = write_synthetic_resource_pack(
            self.tmp / 'ref_pack',
            resource_id='synth:ref_v1',
            region_id='linhe',
            supported=True,
            tile_size=(128, 128),
            rows=2,
            cols=2,
            units_per_px=39.0625,
            center_world=(95852.190247, 75424.949745),
        )
        loaded = verify_resource_dir(pack_dir)
        grid = loaded.grid
        # 覆盖中心、分块接缝与各象限参考点
        uv_samples = [(128.0, 128.0), (64.0, 64.0), (128.0, 64.0), (192.5, 192.5), (10.0, 245.0)]
        refs = []
        for u, v in uv_samples:
            wx, wy = grid.map_to_world(u, v)
            refs.append({'world_x': wx, 'world_y': wy, 'expected_u': u, 'expected_v': v, 'region_id': 'linhe'})
        summary = verify_reference_points(loaded, refs, tolerance_px=0.01)
        self.assertTrue(summary['passed'])
        self.assertEqual((summary['total'], summary['in_region'], summary['within_tolerance']), (5, 5, 5))
        self.assertEqual(summary['max_error_px'], 0.0)

        # 错位参考点必须失败
        bad_refs = [dict(refs[0], expected_u=refs[0]['expected_u'] + 5.0)]
        self.assertFalse(verify_reference_points(loaded, bad_refs, tolerance_px=1.0)['passed'])

    @unittest.skipUnless(importlib.util.find_spec('cv2') and importlib.util.find_spec('numpy'),
                         '需要 cv2 与 numpy 以运行灰度拼图与 #188 定位回放校验')
    def test_ground_loading_tamper_protection_real_tracker_and_dev_pack_export(self):
        import cv2
        import numpy as np
        from src.daily_flow.modules.exploration.locate import GROUND, Matcher, MinimapSpec, Rules, Tracker
        from src.daily_flow.modules.exploration.replay import Look, render

        # 1. 导入合成资源并用 #188 真实 Matcher + Tracker 回放定位
        mgr = MapResourceManager(self.store)
        pack_dir = write_synthetic_resource_pack(
            self.tmp / 'tracker_pack',
            resource_id='synth:tracker_v1',
            region_id='linhe',
            supported=True,
            seed=19,
            tile_size=(128, 128),
            rows=2,
            cols=2,
        )
        loaded = mgr.import_pack(pack_dir)
        ground = load_resource_ground(loaded)
        self.assertEqual(ground.shape, (256, 256))

        spec = MinimapSpec(scale=1.0, outer=36.0, inner=4.0, rotates=False)
        matcher = Matcher(ground, spec, Rules(confirm_frames=2))
        tracker = Tracker(matcher)
        rng = np.random.default_rng(3)
        truth = (128.0, 128.0, 0.0)
        fix = None
        for i in range(3):
            crop = render(ground, spec, truth, Look(noise=2.0, blur=0.3, icons=2), rng=rng)
            fix = tracker.observe(crop, 1.0 + i * 0.2, floor=GROUND)
        self.assertTrue(fix.confirmed)
        self.assertTrue(tracker.is_current(fix, 1.45))
        err = ((fix.position[0] - truth[0]) ** 2 + (fix.position[1] - truth[1]) ** 2) ** 0.5
        self.assertLess(err, 2.0)

        # 2. 导入后磁盘分块被篡改：load_resource_ground 报错并立即作废真实 Tracker 的旧位置
        any_tile = next(iter(loaded.tile_paths.values()))
        any_tile.write_bytes(any_tile.read_bytes() + b'tampered')
        with self.assertRaises(ResourceError) as ctx:
            load_resource_ground(loaded, tracker=tracker)
        self.assertEqual(ctx.exception.code, 'corrupt')
        self.assertFalse(tracker.locked)
        self.assertFalse(tracker.is_current(fix, 1.45))

        # 3. 模拟本机开发资料包（纯合成 PNG）离线导出为标准资源包，验证默认全部未标为支持且无路径泄露
        dev_root = self.tmp / f'资料_{DEFAULT_COORD_VERSION}'
        tables = dev_root.joinpath(*dev_pack.TABLES)
        images = dev_root.joinpath(*dev_pack.IMAGES)
        tables.mkdir(parents=True)
        images.mkdir(parents=True)
        (tables / 'c_maptable__0a1b_0.json').write_text(json.dumps({
            'Rows': {
                '1': {
                    'TileSheetName': 'c_maptile_sp',
                    'MapImagePath': '/Game/Map/Part_%d.Part_%d',
                    'TileSize': ['FVector2D', '64', '64'],
                    'MapCenterPosInWorld': ['FVector', '1000', '2000', '0'],
                    'PixelSizeRate': '39.0625',
                    'TileRowNum': '4',
                    'TileColNum': '4',
                }
            }
        }), encoding='utf-8')
        (tables / 'c_maptile_sp__0a1b_0.json').write_text(json.dumps({
            'Rows': {
                '1': {'ID': 1, 'ID_1': [11], 'ID_2': [12]},
                '2': {'ID': 2, 'ID_1': [21], 'ID_2': [22]},
            }
        }), encoding='utf-8')
        (tables / 'c_mapregioninfo_sp__0a1b_0.json').write_text(json.dumps({
            'Rows': {
                '100001001001': {'ID': 100001001001, 'TileIDList': [11, 12, 21, 22]},
            }
        }), encoding='utf-8')
        for tid in (11, 12, 21, 22):
            img = np.full((64, 64, 3), tid * 5, dtype=np.uint8)
            (images / f'Part_{tid}__0a1b_0.png').write_bytes(cv2.imencode('.png', img)[1].tobytes())

        mgr2 = MapResourceManager(self.tmp / 'dev_export_store')
        exported = mgr2.import_from_dev_pack(dev_root, region_ids=('100001001001',))
        self.assertFalse(exported.manifest.redistributable)
        self.assertEqual(exported.manifest.supported_regions, ())  # 未实测区域默认不可标为支持
        self.assertEqual(exported.grid.size, (128, 128))
        manifest_text = (exported.root / MANIFEST_NAME).read_text(encoding='utf-8')
        self.assertNotIn(str(self.tmp), manifest_text)
        self.assertNotIn(self.tmp.name, manifest_text)

    def test_cli_end_to_end_and_error_redaction(self):
        def run_cli(*args):
            out, err = io.StringIO(), io.StringIO()
            with contextlib.redirect_stdout(out), contextlib.redirect_stderr(err):
                code = cli.main(['--store', str(self.store), *[str(a) for a in args]])
            return code, out.getvalue(), err.getvalue()

        code, out, err = run_cli('status')
        self.assertEqual((code, err), (0, ''))
        self.assertEqual(json.loads(out)['code'], 'missing')

        pack_dir = write_synthetic_resource_pack(
            self.tmp / 'cli_pack',
            resource_id='synth:cli_v1',
            region_id='linhe',
            supported=True,
        )
        code, out, _ = run_cli('verify', pack_dir)
        self.assertEqual((code, json.loads(out)['valid']), (0, True))

        code, out, _ = run_cli('import', pack_dir)
        self.assertEqual((code, json.loads(out)['imported']), (0, True))
        self.assertNotIn(str(self.tmp), out)

        route_file = self.tmp / 'sample_route.json'
        route_file.write_text(json.dumps({
            'schema_version': 1,
            'resource': {
                'resource_id': 'synth:cli_v1',
                'coord_version': DEFAULT_COORD_VERSION,
                'coord_system': COORD_SYSTEM_MAP_PX,
                'map_id': 'main',
                'region_id': 'linhe',
                'floor': GROUND_FLOOR,
            },
        }), encoding='utf-8')
        code, out, _ = run_cli('check-route', route_file)
        rep = json.loads(out)
        self.assertEqual((code, rep['compatible'], rep['can_move']), (0, True, True))

        code, out, _ = run_cli('remove', 'synth:cli_v1')
        self.assertEqual((code, json.loads(out)['removed']), (0, True))

        # 异常时不泄露本机路径
        with patch.object(cli.res, 'verify_resource_dir', side_effect=PermissionError(13, 'denied', str(self.tmp))):
            code, out, err = run_cli('verify', pack_dir)
        self.assertEqual((code, out), (2, ''))
        self.assertIn('意外错误', err)
        self.assertNotIn(self.tmp.name, err)


if __name__ == '__main__':
    unittest.main()
