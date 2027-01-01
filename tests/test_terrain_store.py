"""三维采集本地缓存与绑定校验。"""
import json
from pathlib import Path
from tempfile import TemporaryDirectory
from types import SimpleNamespace as NS
from unittest import TestCase

import numpy as np

from src.daily_flow.modules import terrain_store as store
from src.daily_flow.modules.exploration.geo import MapGrid


class TestRegions(TestCase):
    def setUp(self):
        directory = TemporaryDirectory()
        self.addCleanup(directory.cleanup)
        self.root = Path(directory.name)
        self.data = NS(grid=MapGrid((100, 100), 1, 1, (10., 20.), 20., {(0, 0): 1}), version='test')
        self.ground = np.zeros((100, 100), np.uint8)
        self.columns = [(i, j, [[-10, 0, True]]) for i in range(-5, 6) for j in range(-5, 6)]
        self.row = dict(scene=store.WORLD, revision='r1', center=[10, 20, 0],
                        cell=20, radius_cm=100, columns=self.columns)

    def save(self, *rows):
        data = dict(format=1, map=store.identity(self.data, self.ground), revision='r1', regions=rows)
        (self.root / store.NAME).write_text(json.dumps(data), encoding='utf8')

    def read(self):
        return store.read_regions(self.root, self.data, self.ground)

    def test_optional_and_selected_before_standability(self):
        self.assertIsNone(self.read())
        self.save(self.row)
        lookup = self.read()
        area = lookup.select((50, 50), (54, 50))
        self.assertEqual(area.surfaces(0, 0), ((0, 0, 0),))
        self.assertFalse(area.surfaces(4, 0))
        self.assertIs(area, lookup.select((45, 45), (55, 55)))
        self.assertIsNone(lookup.select((50, 50), (56, 50)))

    def test_overlapping_tiles_prefer_larger_clearance(self):
        self.save(self.row, dict(self.row, center=[70, 20, 0]))
        self.assertEqual(self.read().select((52, 50), (54, 50)).origin, (70, 20))

    def test_wrong_layer_or_corrupt_cache_is_not_an_absent_cache(self):
        for value in (dict(scene='indoor'), dict(revision='old'), dict(cell=10),
                      dict(columns=[]), dict(radius_cm=float('inf'))):
            self.save(dict(self.row, **value))
            with self.assertRaises(RuntimeError):
                self.read()
        (self.root / store.NAME).write_bytes(b'{')
        with self.assertRaises(RuntimeError):
            self.read()

    def test_pixel_and_version_must_match(self):
        self.save(self.row)
        self.ground[0, 0] = 1
        with self.assertRaises(RuntimeError):
            self.read()
        self.ground[0, 0] = 0
        self.data.version = 'changed'
        with self.assertRaises(RuntimeError):
            self.read()
