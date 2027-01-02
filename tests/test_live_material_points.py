"""只用合成点位核对投影、资料来源与坏文件保护。"""
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest import TestCase
from unittest.mock import patch

from src.daily_flow.modules import live_material_points as layer
from src.daily_flow.modules.exploration import resources


class PointsTests(TestCase):
    def setUp(self):
        self.root = Path(self.enterContext(TemporaryDirectory()))
        self.enterContext(patch.object(layer, 'STORE', self.root / 'saved.json'))
        self.enterContext(patch.object(resources, '_DEFAULT_STORE', self.root))
        self.grid = resources.MapResourceManager().load_active().grid
        self.xy = list(self.grid.map_to_world(400, 800))

    def test_installed_catalog_uses_world_coordinates_and_skips_outside_crop(self):
        x, y = self.xy
        outside = list(self.grid.map_to_world(-10, 20))
        catalog = {'样本': [dict(x=x, y=y, u=1, v=2), dict(x=outside[0], y=outside[1])]}
        from copy import deepcopy
        original = deepcopy(catalog)
        with (patch.object(layer.atlas_points, 'ROOT', self.root),
              patch.object(layer.harvest_materials, 'materials', return_value=catalog)):
            self.assertEqual(layer.load(self.grid), {'样本': ((400, 800),)})
        self.assertEqual(catalog, original)
        self.assertFalse(layer.STORE.exists())

    def test_bad_document_never_replaces_previous_points(self):
        source = self.root / 'new.json'
        original = layer.encode({'花': [self.xy]})
        layer.STORE.write_bytes(original)
        for raw in (b'{}', b'[]', b'{' * (layer.LIMIT + 1), original.replace(b'20261218', b'20001218'),
                    original.replace(b'"materials":', b'"materials":{},"materials":'),
                    layer.encode({'<img>': [self.xy]}), layer.encode({'果': [[True, 3]]}),
                    layer.encode({'C:/Users/private': [self.xy]}), layer.encode({'x' * 49: [self.xy]}),
                    layer.encode({'果': [[123456789, 3]]}).replace(b'123456789', b'NaN'),
                    layer.encode({'果': [list(self.grid.map_to_world(-2, 3))]})):
            source.write_bytes(raw)
            with self.assertRaises(ValueError):
                layer.read(source, self.grid, install=True)
            self.assertEqual(layer.STORE.read_bytes(), original)
