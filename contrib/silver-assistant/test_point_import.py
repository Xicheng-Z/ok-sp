"""Small synthetic point packs. No map or third-party files required."""
import csv
import hashlib
import io
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

import point_import as points


def csv_bytes(rows):
    stream = io.StringIO(newline='')
    writer = csv.writer(stream)
    writer.writerow([*points.FIELDS, 'extra'])
    for row in rows:
        writer.writerow([*row, 'discard-me'])
    return stream.getvalue().encode('utf8')


def row(key=1, kind=2, status='verified', sources='tracker', layer='surface'):
    return [str(key), '30.05', str(key), str(kind), 'fixture', status, layer, sources]


def digest(data):
    return hashlib.sha256(data).hexdigest()


class PointParser(unittest.TestCase):
    def test_only_verified_specific_types_can_be_approached(self):
        expected = {
            2: 'chest_white', 3: 'Chest_Medium', 4: 'chest_gold', 5: 'chest_safe',
            7: 'explore_wallgame', 8: 'explore_calibrate', 9: 'explore_scene',
            10: 'explore_grid', 19: 'explore_cell', 48: 'explore_restart',
            53: 'explore_repair', 59: 'explore_doorlock', 101: 'explore_pin',
        }
        rows = [row(n, n) for n in (*expected, 1, 16, 124, 505)]
        rows.extend([row(800, 3, 'site', 'wiki'), row(801, 2, 'community'),
                     row(802, 3, 'removed_on_tracker'), row(803, layer='sewer')])
        parsed = points._parse(csv_bytes(rows))
        self.assertEqual({int(p['id'][2:]): p['item'] for p in parsed if not p['uncertain']}, expected)
        self.assertEqual({p['id'] for p in parsed if p['uncertain']},
                         {'SP1', 'SP16', 'SP124', 'SP505', 'SP800', 'SP801'})
        self.assertNotIn(next(p for p in parsed if p['id'] == 'SP1')['item'], expected.values())
        self.assertNotIn(b'discard-me', points._encode(parsed))

    def test_reject_duplicate_invalid_or_untrusted_data(self):
        for invalid in (row(1), row(2, sources='wiki'), row(2, sources='tracker;tracker'),
                        row(2, sources='tracker;unknown'), row(2, status='site'),
                        row(2, layer='bad'), row(2, status='unchecked')):
            self.assertRaises(ValueError, points._parse, csv_bytes([row(), invalid]))
        for index, bad in ((0, '05'), (0, '../5'), (1, 'NaN'), (1, '6144'), (2, '4096'),
                           (2, '-1'), (3, '2.0')):
            invalid = row()
            invalid[index] = bad
            self.assertRaises(ValueError, points._parse, csv_bytes([invalid]))


class LocalCache(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        root = Path(tmp.name).resolve()
        self.csv = root / 'markers_merged.csv'
        self.license = root / 'LICENSE'
        self.rows = [row(i, 124, 'site', 'wiki') for i in range(1, 20)] + [row(25)]
        source = csv_bytes(self.rows)
        self.csv.write_bytes(source)
        self.license.write_bytes(b'synthetic license')
        self.expected = points._parse(source)
        self.rev = 'f' * 64
        self.meta = dict(rev=self.rev, width=6144, height=4096, tiles=list(range(24)),
                         points=[dict(item='landmark', x=30, y=i) for i in range(1, 20)])
        self.base = root / self.rev
        self.base.mkdir()
        self.cache = self.base / 'sp_points'
        self.enterContext(patch.multiple(points, MAP_REV=self.rev, CSV_HASH=digest(source),
                                         LICENSE_HASH=digest(self.license.read_bytes()),
                                         POINTS_HASH=digest(points._encode(self.expected))))
        self.enterContext(patch.multiple(points.maps, REV=self.rev, BASE=self.base))
        self.active = self.enterContext(patch.object(points.maps, '_active', return_value=self.rev))
        self.read_map = self.enterContext(patch.object(points.maps, 'load_map', return_value=self.meta))

    def test_publishes_minimal_data_and_can_reopen(self):
        self.assertEqual(points.load_points(self.meta), [])
        self.assertEqual(points.import_points(self.csv), self.expected)
        self.assertEqual(points.import_points(self.csv), self.expected)
        self.assertEqual({f.name for f in self.cache.iterdir()}, {'LICENSE', 'points.json', 'provenance.json'})
        self.assertEqual((self.cache/'LICENSE').read_bytes(), self.license.read_bytes())
        self.assertNotIn(b'discard-me', (self.cache/'points.json').read_bytes())
        self.assertEqual(set(points.load_points(self.meta)[-1]),
                         {'id', 'item', 'name', 'zone', 'x', 'y', 'uncertain'})

    def test_no_publication_with_different_input_or_license(self):
        for path in (self.csv, self.license):
            data = path.read_bytes()
            path.write_bytes(data + b' ')
            self.assertRaises(ValueError, points.import_points, self.csv)
            self.assertFalse(self.cache.exists())
            path.write_bytes(data)

    def test_landmarks_require_bijection_and_strict_distance(self):
        bad = [dict(p) for p in self.expected]
        bad[1]['y'] = bad[0]['y']
        self.assertRaises(ValueError, points._landmarks, self.meta, bad)
        self.assertRaises(ValueError, points._landmarks, self.meta, self.expected[1:])
        bad = [dict(p) for p in self.expected]
        bad[0]['x'] = 30.1
        self.assertRaises(ValueError, points._landmarks, self.meta, bad)
        self.meta['points'][0]['x'] += 1
        self.assertRaises(ValueError, points.import_points, self.csv)
        self.assertFalse(self.cache.exists())

    def test_reject_changed_map_or_wrong_revision(self):
        points.import_points(self.csv)
        self.assertRaises(ValueError, points.load_points, dict(self.meta, rev='b'*64))
        self.assertRaises(ValueError, points.load_points, dict(self.meta, tiles=[]))
        self.active.return_value = 'd'*64
        self.assertRaises(ValueError, points.load_points, self.meta)
        self.active.return_value = self.rev
        self.read_map.side_effect = ValueError('changed image')
        self.assertRaises(ValueError, points.load_points, self.meta)

    def test_local_manifest_cannot_override_a_pin(self):
        points.import_points(self.csv)
        for name in ('points.json', 'LICENSE', 'provenance.json'):
            file = self.cache / name
            old = file.read_bytes()
            file.write_bytes(old + b' ')
            self.assertRaises(ValueError, points.load_points, self.meta)
            self.assertRaises(ValueError, points.import_points, self.csv)
            file.write_bytes(old)
