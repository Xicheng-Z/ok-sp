"""Offline fixtures for map_fetch. No local game or archive is required."""
import csv
import io
import json
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch
from zipfile import ZipFile

from PIL import Image

import map_fetch as maps


TABLES = '10_地图与探索/配置表/'
IMAGES = '10_地图与探索/图片/'
SIDE = 8


def tables():
    config = dict(ID=1, TileSheetName='C_MapTile_SP', TileSize=['FVector2D', SIDE, SIDE],
                  MapImagePath='/example/SP_WP_%d.SP_WP_%d', TileRowNum=7, TileColNum=10,
                  PixelSizeRate=2, MapCenterPosInWorld=['FVector', '30', '70', '0'])
    # Deliberately reverse the numbering. The second item is never a ground layer.
    layout = {str(r): dict(ID=r) for r in range(1, 5)}
    for i in range(24):
        layout[str(1 + i//6)]['ID_' + str(1 + i%6)] = [3023-i, 90000]
    return {
        'c_maptable': {'1': config},
        'c_maptile_sp': layout,
        'c_maplandmark': {'1': dict(ID=1, Position=['FVector', 20, 50, 5], MapID='100')},
        'c_poiflag': {'1': dict(ID='1', Position=['FVector', 38, 88, 0], MapID='102')},
    }


def csv_data(rows):
    stream = io.StringIO(newline='')
    writer = csv.writer(stream)
    fields = list(next(iter(rows.values())))
    writer.writerow(['Key'] + fields)
    for key, row in rows.items():
        writer.writerow([key] + [json.dumps(row[f]) for f in fields])
    return stream.getvalue()


def png(n, size=SIDE):
    data = io.BytesIO()
    Image.new('RGBA', (size, size), (n, 140, 77, 32)).save(data, 'PNG')
    return data.getvalue()


class OfflineMap(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.path = Path(tmp.name).resolve() / '测试.zip'
        root = self.path.parent / 'local_maps'
        self.enterContext(patch.multiple(maps, ROOT=root, _TILE=SIDE, REV='unconfigured',
                                         BASE=root / 'unconfigured'))
        self.data = tables()
        self.images = {IMAGES + f'SP_WP_{3000+n}__abcd_0.png': png(n) for n in range(24)}
        self.first = IMAGES + 'SP_WP_3000__abcd_0.png'

    def write(self, formats=('json',), extra=None):
        with ZipFile(self.path, 'w') as archive:
            for stem, rows in self.data.items():
                if 'json' in formats:
                    archive.writestr(TABLES + stem + '__abcd_0.json', json.dumps({'Rows': rows}))
                if 'csv' in formats:
                    archive.writestr(TABLES + stem + '__abcd_1.csv', csv_data(rows))
            for name, data in self.images.items():
                archive.writestr(name, data)
            for name, data in (extra or {}).items():
                archive.writestr(name, data)

    def test_geometry_only_selected_files_are_opened(self):
        ignored = {IMAGES+'SP_WP_90000.png': b'overlay', 'protocol.py': b'inert',
                   TABLES+'other.json': b'not JSON', IMAGES+'SP_WP_Mask_3000.png': b'not PNG'}
        self.write(('json', 'csv'), ignored)
        original = ZipFile.open

        def guard(archive, info, *args, **kwargs):
            self.assertNotIn(getattr(info, 'filename', info), ignored)
            return original(archive, info, *args, **kwargs)

        with patch.object(ZipFile, 'open', guard):
            meta = maps.import_map(self.path)
        self.assertEqual(maps.load_map(), meta)
        self.assertEqual(maps._active(), meta['rev'])
        self.assertEqual(meta['center_px'], [32, 20])
        self.assertEqual(maps.world_to_map(meta, 20, 50), (27, 10))
        self.assertEqual(maps.map_to_world(meta, 36, 29), (38, 88))
        self.assertEqual([(p['id'], p['x'], p['y'], p['walkable']) for p in meta['points']],
                         [('LM1', 27, 10, False), ('POI1', 36, 29, False)])
        with Image.open(maps.BASE / 'assets/map.png') as result:
            self.assertEqual(result.size, (6*SIDE, 4*SIDE))
            for i in range(24):
                self.assertEqual(result.getpixel((i%6*SIDE, i//6*SIDE)), (23-i, 140, 77, 32))

    def test_csv_and_json_equivalent_data_share_one_revision(self):
        self.write(('csv',))
        a = maps.import_map(self.path)
        self.write()
        self.assertEqual(maps.import_map(self.path), a)
        self.data['c_poiflag']['1']['Position'][1] += 1
        self.write()
        b = maps.import_map(self.path)
        self.assertNotEqual(a['rev'], b['rev'])
        self.images[self.first] = png(27)
        self.write()
        c = maps.import_map(self.path)
        self.assertNotEqual(b['rev'], c['rev'])

    def test_missing_bad_size_and_duplicate_tiles_preserve_previous_cache(self):
        self.write()
        original = maps.import_map(self.path)
        for bad in (None, b'not PNG', png(6, SIDE+1)):
            if bad is None:
                del self.images[self.first]
            else:
                self.images[self.first] = bad
            self.write()
            self.assertRaises(ValueError, maps.import_map, self.path)
            self.assertEqual(maps._active(), original['rev'])
            self.assertEqual(maps.load_map(), original)
        self.images[self.first] = png(0)
        self.write(extra={IMAGES+'SP_WP_3000.png': png(0)})
        self.assertRaises(ValueError, maps.import_map, self.path)
        self.assertEqual(maps._active(), original['rev'])

    def test_unsafe_path_duplicate_table_and_cross_format_conflict(self):
        alternate = tables()['c_maplandmark']
        alternate['1']['MapID'] = '103'
        for name, payload in (('../'+self.first, png(0)),
                              (TABLES+'c_maplandmark.json', b'{}'),
                              (TABLES+'c_maplandmark.csv', csv_data(alternate))):
            self.write(extra={name: payload})
            self.assertRaises(ValueError, maps.import_map, self.path)
        self.assertEqual(maps._active(), 'unconfigured')

    def test_invalid_geometry_and_conflicting_cells(self):
        for table, field, bad in (('c_maptable', 'TileRowNum', 3),
                                  ('c_maptable', 'PixelSizeRate', 0),
                                  ('c_maptile_sp', 'ID_1', [3022]),
                                  ('c_maptile_sp', 'ID_01', [3023]),
                                  ('c_maptile_sp', 'ID_1', []),
                                  ('c_maplandmark', 'Position', ['FVector', 'NaN', 0, 0]),
                                  ('c_poiflag', 'Position', ['FVector', 62, 70, 0])):
            with self.subTest(table=table, field=field, bad=bad):
                self.data = tables()
                self.data[table]['1'][field] = bad
                self.write()
                self.assertRaises(ValueError, maps.import_map, self.path)

    def test_invalid_pointer_and_cache_tampering(self):
        self.assertRaises(FileNotFoundError, maps.load_map)
        maps.ROOT.mkdir()
        (maps.ROOT / 'active.txt').write_text('../escape', 'ascii')
        self.assertEqual(maps._active(), 'unconfigured')
        self.write()
        maps.import_map(self.path)
        (maps.BASE / 'assets/map.png').write_bytes(png(100))
        self.assertRaises(ValueError, maps.load_map)
        (maps.BASE / 'map.json').write_text('{"rev":"bogus"}', encoding='utf8')
        self.assertRaises(ValueError, maps.load_map)
