"""工坊路线选用状态损坏时不阻断路线库和采集入口，仍可重新选择。"""
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest import TestCase
from unittest.mock import patch

from src import workshop_routes as library
from src.daily_flow.modules import atlas_icons, atlas_points, gather_route, harvest_materials
from tests.test_workshop_community_routes import shared


class ChoicesCorruptionTests(TestCase):
    def setUp(self):
        tmp = TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        root = Path(tmp.name) / '采集路线'
        (root / '工坊').mkdir(parents=True)
        self.root = root
        self.enterContext(patch.object(gather_route, 'ROOT', root))
        self.enterContext(patch.object(atlas_points, 'selectable',
                                       return_value={'测试入口 · 12': {'x': 10000, 'y': 20000}}))
        self.enterContext(patch.object(atlas_points, 'landing_xy',
                                       return_value=[10000, 20000]))
        self.enterContext(patch.object(atlas_icons, 'has_template', return_value=True))
        self.enterContext(patch.object(library, 'catalog',
                                       return_value=({'材料甲'}, {'测试入口 · 12'})))
        self.choices_file = root / '工坊选用.json'

    def test_corrupt_choices_do_not_block_route_list_or_selection(self):
        self.choices_file.write_bytes(b'{broken')
        self.assertEqual(library.choices(), {})
        self.assertIsNone(library.selected('材料甲'))
        self.assertEqual(library.chosen('材料甲', ['missing']), [])

    def test_selected_route_still_resolves_after_recovery(self):
        data = shared()
        key = library.identity(data)
        library.save_shared(data)
        for content in (b'{broken', b'\xff\xfe', b'[]'):
            self.choices_file.write_bytes(content)
            self.assertEqual(library.choices(), {})
            library.select('材料甲', None)
            self.assertEqual(library.choices(), {})
        library.routes._save(self.choices_file, library.encode({'材料甲': key}))
        self.assertEqual(library.selected('材料甲'), data)
