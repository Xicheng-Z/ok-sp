"""普通小箱只读数据、查询边界和离线整理工具。"""
from dataclasses import FrozenInstanceError, replace
import json
from math import inf, nan, nextafter
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest import TestCase

from src.daily_flow.modules.exploration import chest_data as data
from tools import chest_data as export


class BundledTests(TestCase):
    def setUp(self):
        self.chests = data.load_chests()

    def test_all_points_and_candidates(self):
        points = self.chests.points
        self.assertEqual(self.chests.data_version, '20261230')
        self.assertEqual(len(points), 193)
        self.assertEqual(len({p.id for p in points}), 193)
        self.assertEqual(sum(p.layer != p.region for p in points), 28)
        self.assertEqual(sum(not p.locked and p.state == 0 for p in points), 190)
        expected = {p.id for p in points if not p.locked and p.state == 0
                    and p.region == p.layer and p.world == (100, 1)}
        found = self.chests.nearby(0, 0, 300000)
        self.assertEqual(len(found), 163)
        self.assertEqual({p.id for p in found}, expected)
        self.assertEqual([p.id for p in self.chests.nearby(95852, 75425, 5000)], [107012, 101314])
        with self.assertRaises(FrozenInstanceError):
            points[0].candidate = False

    def test_stable_keys_match_progress_and_open_contracts_without_input(self):
        from src.daily_flow.journal import ActionJournal
        from src.daily_flow.modules.exploration.chest_open import open_once
        from tests import test_chest_progress as progress

        points = self.chests.points
        self.assertEqual(len({p.target_id for p in points}), len(points))
        self.assertEqual(points[0].target_id, 'small-geydambsge')  # 100021
        self.assertEqual(replace(points[0], xyz=(1, 2, 3), near=1).target_id, points[0].target_id)
        keys = [p.target_id for p in points if p.candidate]
        with TemporaryDirectory() as tmp:
            root = Path(tmp)
            journal = ActionJournal(root / 'pending.json', root / 'legacy.txt')
            route = progress.route('test', *keys)
            book = progress.load(journal, (route,), ordinary=set(keys))
            self.assertEqual(book.report()[progress.Status.UNTRIED], keys)
            # 已处理分支在编号检查后立即返回，不能触及取帧、移动、输入或待核记录。
            for key in keys:
                result = open_once(None, None, None, None, None, target_id=key, at=None, key='f',
                                   check=self.fail, done={key})
                self.assertFalse(result.pressed)
                self.assertEqual(result.target_id, key)
            with self.assertRaisesRegex(ValueError, '目标编号'):
                open_once(None, None, None, None, None, target_id=str(points[0].id), at=None, key='f',
                          check=self.fail, done=set())
            self.assertFalse(list(root.iterdir()))

    def test_zero_radius_excludes_other_layers_and_locked_boxes(self):
        for p in self.chests.points:
            self.assertEqual(self.chests.nearby(*p.xyz[:2], 0), (p,) if p.candidate else ())

    def test_xy_only_includes_boundary_and_sorts_ties_by_id(self):
        sample = self.chests.points[0]
        a = replace(sample, id=2, xyz=(3, 4, 500))
        b = replace(sample, id=1, xyz=(-4, 3, -20))
        c = replace(sample, id=3, xyz=(0, 2, 100))
        group = data.ChestData(self.chests.data_version, (a, b, c))
        self.assertEqual(group.nearby(0, 0, 5), (c, b, a))
        self.assertEqual(group.nearby(0, 0, nextafter(5, 0)), (c,))
        self.assertEqual(group.nearby(0, 0, 0), ())

    def test_invalid_query(self):
        for args in ((0, 0, -1), (nan, 0, 5), (0, inf, 5), (0, 0, inf), (True, 1, 1), (1, 1, '3'), (10**400, 0, 0)):
            with self.subTest(args=args), self.assertRaisesRegex(ValueError, '坐标'):
                self.chests.nearby(*args)


class ValidationTests(TestCase):
    def setUp(self):
        self.path = Path(self.enterContext(TemporaryDirectory())) / 'chests.json'
        self.doc = json.loads(data.BUNDLED.read_bytes())

    def dump(self):
        self.path.write_text(json.dumps(self.doc, indent=1, sort_keys=True), encoding='utf-8', newline='\r\n')

    def test_reformatting_and_regenerating_header(self):
        self.dump()
        self.assertEqual(data.load_chests(self.path), data.load_chests())
        self.assertEqual(export.document(reversed(self.doc['chests']), 221), self.doc)

    def test_unknown_versions(self):
        with self.assertRaisesRegex(ValueError, '版本'):
            data.load_chests(data_version='20261229')
        for key, value in [('data_version', '20261229'), ('format_version', 2), ('format_version', True)]:
            original = self.doc[key]
            self.doc[key] = value
            self.dump()
            with self.subTest(key=key), self.assertRaisesRegex(ValueError, '版本'):
                data.load_chests(self.path)
            self.doc[key] = original

    def test_duplicate_ids_are_reported_before_checksum(self):
        self.doc['chests'][-1]['id'] = self.doc['chests'][0]['id']
        self.dump()
        with self.assertRaisesRegex(ValueError, '编号重复'):
            data.load_chests(self.path)

    def test_tampering_with_coordinates_even_with_new_digest(self):
        self.doc['chests'][0]['xyz'][1] += 1
        self.dump()
        with self.assertRaisesRegex(ValueError, '校验'):
            data.load_chests(self.path)
        del self.doc['sha256']
        self.doc['sha256'] = data.checksum(self.doc)
        self.dump()
        with self.assertRaisesRegex(ValueError, '校验'):
            data.load_chests(self.path)

    def test_missing_invalid_or_oversized_data(self):
        with self.assertRaisesRegex(ValueError, '找不到') as raised:
            data.load_chests(self.path)
        self.assertNotIn(str(self.path), str(raised.exception))
        for raw in [b'{', b'\xff', b'[]', b'{"chests":[null]}', b'{"chests":[],"chests":[]}',
                    data.BUNDLED.read_bytes() + b' ' * data.MAX_BYTES]:
            self.path.write_bytes(raw)
            with self.assertRaisesRegex(ValueError, '损坏'):
                data.load_chests(self.path)


class GeneratorTests(TestCase):
    def test_compares_worlds_and_uses_other_collectibles_for_near(self):
        row = dict(ID=1, BlockID='11', ClientBlockID='11', PosX=0., PosY=0., PosZ=9., Direction=5.)
        client = {'1': {'InitialState': 0}}
        maps = [{'11': dict(WorldID=100, WorldType=1)} for _ in range(4)]
        positions = [(1, 0, 0), (2, 3, 4), (3, 0, 17)]
        point = export._point(row, client, maps, positions)
        self.assertEqual(point['near'], 5)
        self.assertIs(point['candidate'], True)
        for change in (dict(UnlockParam=[1]), dict(CollectUnlockType=1), dict(BlockID='12')):
            self.assertIs(export._point(row | change, client, maps, positions)['candidate'], False)
        client['1']['InitialState'] = 1002
        self.assertIs(export._point(row, client, maps, positions)['candidate'], False)
        maps[0]['11']['WorldID'] += 1
        with self.assertRaisesRegex(ValueError, '世界不一致'):
            export._point(row, client, maps, positions)

    def test_incomplete_sources_refused(self):
        with TemporaryDirectory() as root, self.assertRaisesRegex(ValueError, '资料版本'):
            export.generate(Path(root))
