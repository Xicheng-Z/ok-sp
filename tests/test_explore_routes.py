"""#871 生成两个合成普通箱站的完整标定包。不包含游戏素材或输入操作。"""
from dataclasses import replace
from hashlib import sha256
from io import BytesIO
import json
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest import TestCase
from unittest.mock import patch
from zipfile import ZIP_DEFLATED, ZipFile, ZipInfo

import cv2
import numpy as np

from src.daily_flow.modules.exploration.chest_route import next_chest
from src.daily_flow.modules.exploration.explore_preview import preview_ordinary
from src.daily_flow.modules.exploration.explore_routes import _digest, available_regions, load_routes
from src.daily_flow.modules.exploration.locate import Fix
from src.daily_flow.modules.exploration.resources import MapResourceManager, write_synthetic_resource_pack
from src.daily_flow.modules.exploration.route import (
    MapResourceRef, Route, RoutePoint, RouteSegment, RouteStop, dumps_route,
)
from src.daily_flow.modules.exploration.survey_map import survey_manifest


class RouteBundleTests(TestCase):
    def setUp(self):
        self.root = Path(self.enterContext(TemporaryDirectory()))
        self.folder = self.root / 'exploration'
        self.folder.mkdir()
        self.index = self.folder / 'verified.json'
        self.manager = MapResourceManager(self.root / 'map_resources')
        self.rng = np.random.default_rng(871)
        self.source = write_synthetic_resource_pack(self.root / 'source')
        self.loaded = self.manager.import_pack(self.source)
        self.ref = MapResourceRef(self.loaded.manifest.resource_id, region_id='linhe', units_per_px=39.0625)
        self.frames = []
        self.legs = [self.leg('a', 80, 90), self.leg('b', 90, 100)]
        self.data = dict(version=1, resource_id=self.ref.resource_id, map_digest=_digest(self.loaded.manifest.to_dict()),
                         regions={'linhe': self.loaded.manifest.regions['linhe'].name}, legs=self.legs)
        self.save()

    def save(self):
        self.index.write_text(json.dumps(self.data), encoding='utf8')

    def store(self, blob, extension):
        key = sha256(blob).hexdigest()
        (self.folder / (key + extension)).write_bytes(blob)
        return key

    def image(self, pixels):
        return self.store(cv2.imencode('.png', pixels)[1].tobytes(), '.png')

    def leg(self, target, x, end):
        segment = RouteSegment('s', (RoutePoint(x, 80), RoutePoint(end, 80)))
        stop = RouteStop(target, '普通箱', 'chest_interact', end, 80, 's', 1)
        route = Route(target, self.ref, segment.points[0], (segment,), (stop,), route_id='route-' + target)
        ground = []
        for _ in range(2):
            frame = np.zeros((1080, 1920, 3), np.uint8)
            pair = []
            for left in (400, 1220):
                mark = self.rng.integers(0, 256, (48, 48, 3), dtype=np.uint8)
                frame[300:348, left:left + 48] = mark
                pair.append([left, 300, self.image(mark)])
            ground.append(pair)
            self.frames.append(frame)
        closed, empty = [self.image(self.rng.integers(0, 256, (90, 120, 3), dtype=np.uint8)) for _ in range(2)]
        return dict(route=self.store(dumps_route(route).encode(), '.json'), stop_id=target,
                    evidence='walked-ground-unique-free-ordinary', box=[640, 600, 120, 90],
                    closed=closed, empty=empty, ground=ground)

    def archive(self, extras=None, omit=()):
        buffer = BytesIO()
        with ZipFile(buffer, 'w', compression=ZIP_DEFLATED) as archive:
            for path in self.folder.iterdir():
                if path.name not in omit:
                    archive.writestr(path.name, path.read_bytes())
            for name, raw in extras or ():
                archive.writestr(name, raw)
        return buffer.getvalue()

    def preview(self, raw, kind='explore_chest', schema=1):
        return preview_ordinary(raw, kind=kind, schema=schema, root=self.root)

    def test_preview_local_work_without_installing_or_replacing_active_routes(self):
        raw = self.archive()
        self.index.unlink()
        before = {p.relative_to(self.root): p.read_bytes() for p in self.root.rglob('*') if p.is_file()}
        work = self.preview(raw)
        self.assertEqual(work.targets, ('a', 'b'))
        self.assertEqual(work.regions, ('合成临河区',))
        self.assertEqual(work.resource_id, self.ref.resource_id)
        self.assertEqual(work.digest, sha256(raw).hexdigest())
        self.assertEqual(before, {p.relative_to(self.root): p.read_bytes() for p in self.root.rglob('*') if p.is_file()})
        self.assertEqual(available_regions(root=self.root), ())
        self.manager.import_pack(write_synthetic_resource_pack(self.source, seed=9))
        with self.assertRaisesRegex(ValueError, '地图已变化'):
            self.preview(raw)

    def test_preview_rejects_unknown_type_extra_files_or_missing_proof(self):
        raw = self.archive()
        for kind, schema in (('plugin', 1), ('gather_route', 2), ('explore_chest', True), ('explore_chest', 2)):
            with self.assertRaises(ValueError):
                self.preview(raw, kind, schema)
        for name in ('../verified.json', 'progress.json', 'macro.py', 'a' * 64 + '.png'):
            with self.assertRaises(ValueError):
                self.preview(self.archive([(name, b'x')]))
        for invalid in (raw[:-32], self.archive(omit=(self.legs[0]['empty'] + '.png',))):
            with self.assertRaises(ValueError):
                self.preview(invalid)

    def test_preview_rejects_unknown_fields_even_in_a_rehashed_route(self):
        leg = self.legs[0]
        name = leg['route'] + '.json'
        route = json.loads((self.folder / name).read_bytes())
        route['segments'][0]['extra'] = {'input': 'x'}
        leg['route'] = self.store(json.dumps(route).encode(), '.json')
        self.save()
        with self.assertRaises(ValueError):
            self.preview(self.archive(omit=(name,)))

    def test_preview_rejects_appended_data_even_with_matching_image_hash(self):
        leg = self.legs[0]
        name = leg['closed'] + '.png'
        leg['closed'] = self.store((self.folder / name).read_bytes() + b'private', '.png')
        self.save()
        with self.assertRaises(ValueError):
            self.preview(self.archive(omit=(name,)))

    def test_preview_rejects_links_and_oversized_members(self):
        link = ZipInfo('a' * 64 + '.png')
        link.external_attr = 0o120777 << 16
        for key, value in ((link, b'path'), ('a' * 64 + '.png', bytes(1024 * 1024 + 1))):
            with self.assertRaises(ValueError):
                self.preview(self.archive([(key, value)]))

    def unknown_map(self):
        original = self.loaded.manifest
        region = replace(original.regions['linhe'], supported=False, verified_note='未验证')
        return replace(original, coord_version='unknown', source='local_dev_pack_export',
                       license='local_personal_use_only', redistributable=False, regions={'linhe': region})

    def import_map(self, manifest):
        (self.source / 'manifest.json').write_text(json.dumps(manifest.to_dict()), encoding='utf8')
        self.manager.import_pack(self.source)
        self.data.update(map_digest=_digest(manifest.to_dict()), resource_id=manifest.resource_id)
        self.save()

    def test_local_survey_cannot_approve_a_region_or_reuse_other_geometry(self):
        local = survey_manifest(self.unknown_map())
        self.assertFalse(local.supported_regions)
        self.ref = replace(self.ref, resource_id=local.resource_id, coord_version=local.coord_version)
        self.data['legs'] = [self.leg('a', 80, 90), self.leg('b', 90, 100)]
        self.import_map(local)
        with self.assertRaisesRegex(ValueError, '核准'):
            load_routes(root=self.root)
        checked = replace(local, regions=self.loaded.manifest.regions)
        self.import_map(checked)
        self.assertEqual(set(load_routes(root=self.root).stations), {'a', 'b'})
        x, y = checked.center_world
        self.import_map(replace(checked, center_world=(x + 1, y)))
        with self.assertRaisesRegex(ValueError, '坐标参数'):
            load_routes(root=self.root)

    def test_survey_only_accepts_unverified_personal_exports(self):
        unknown = self.unknown_map()
        for invalid in (replace(unknown, source='other'), replace(unknown, redistributable=True),
                        replace(unknown, coord_version=self.ref.coord_version),
                        replace(unknown, regions=self.loaded.manifest.regions)):
            with self.assertRaises(ValueError):
                survey_manifest(invalid)
        self.import_map(unknown)
        with self.assertRaises(ValueError):
            load_routes(root=self.root)

    def test_no_map_or_survey_performs_no_setup(self):
        root = self.root / 'absent'
        self.assertEqual(available_regions(root=root), ())
        with self.assertRaisesRegex(ValueError, '地图定位资源'):
            load_routes(root=root)
        self.assertFalse(root.exists())
        self.index.unlink()
        self.assertEqual(available_regions(root=self.root), ())
        with self.assertRaisesRegex(ValueError, '短线'):
            load_routes(root=self.root)

    def test_preview_is_metadata_only_even_if_asset_disappears(self):
        (self.folder / (self.legs[1]['closed'] + '.png')).unlink()
        with patch.object(MapResourceManager, 'load_active', side_effect=AssertionError):
            self.assertEqual(available_regions(root=self.root), ('合成临河区',))
        with self.assertRaises(ValueError):
            load_routes(root=self.root)

    def test_two_successive_choices_require_new_position(self):
        data = load_routes(root=self.root)
        self.assertEqual(set(data.stations), {'a', 'b'})
        self.assertEqual(data.tracker.matcher.spec.rotation_means, 'camera')
        options = dict(verified=data.verified, excluded=set(), epoch=1, after_stamp=1., blocked=set(), pending_review=False)

        def choose(x):
            fix = Fix(True, 'ok', 2., 1, (x, 80.))
            return next_chest(data.routes, data.loaded, self.ref, fix, **options)

        self.assertEqual(choose(80).stop.stop_id, 'a')
        options.update(excluded={('route-a', 'a')})
        self.assertEqual(choose(90).stop.stop_id, 'b')
        options.update(pending_review=True)
        self.assertIsNone(choose(90))

    def test_ground_needs_two_independent_landmarks_in_the_same_scene(self):
        data = load_routes(root=self.root)
        for frame in self.frames:
            self.assertEqual(data.observe_ground(frame), self.ref)
        frame = self.frames[0].copy()
        frame[:, 960:] = self.frames[1][:, 960:]
        self.assertIsNone(data.observe_ground(frame))
        self.assertIsNone(data.observe_ground(None))
        ref, left, right = data.landmarks[0]
        other = (replace(ref, region_id='south'), left, right)
        bad = replace(data, landmarks=(*data.landmarks, other))
        self.assertIsNone(bad.observe_ground(self.frames[0]))

    def test_route_or_evidence_mismatch_rejected(self):
        original, second = self.legs
        for invalid in (dict(second, evidence='open_prompt'), dict(second, route='../outside'),
                        dict(second, stop_id='a'), dict(second, closed=original['closed']),
                        dict(second, empty=second['closed']), dict(second, ground=[]),
                        self.leg('b', 95, 105), self.leg('b', 90, 93), self.leg('b', 90, 140)):
            with self.subTest(reason=invalid['route']):
                self.data['legs'] = [original, invalid]
                self.save()
                with self.assertRaises(ValueError):
                    load_routes(root=self.root)

    def test_content_change_invalidates_binding(self):
        self.legs.pop()
        self.save()
        single = load_routes(root=self.root)
        self.assertEqual(set(single.stations), {'a'})
        self.legs[0]['ground'].pop()
        self.save()
        self.assertNotEqual(load_routes(root=self.root).map_digest, single.map_digest)
        path = self.folder / (self.legs[0]['route'] + '.json')
        path.write_bytes(path.read_bytes() + b' ')
        with self.assertRaisesRegex(ValueError, '已变化'):
            load_routes(root=self.root)

    def test_map_replacement_with_same_id_refused(self):
        self.manager.import_pack(write_synthetic_resource_pack(self.source, seed=9))
        with self.assertRaisesRegex(ValueError, '地图已变化'):
            load_routes(root=self.root)
