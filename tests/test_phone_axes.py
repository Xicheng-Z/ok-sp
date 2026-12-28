"""从网页改轴：认得的都原样存回去，不认识的不收，别处改过的不覆盖。只用临时文件夹。"""
import importlib.util
import tempfile
import unittest
from pathlib import Path
from types import SimpleNamespace as NS

from src.daily_flow.axis import Axis, Step, Store
from src.phone.asking import Ask
from src.phone.axes import Axes

WHOLE = Axis('全都有', ('灰姑娘', '库拉蒂'), (Step('switch', 1), Step('hold_skill', 0, 1.25, True, True, '等黄圈')),
             (Step('switch', 2, joined=True), Step('attack', 0, 1.5, taps=4), Step('ultimate', optional=True)))


@unittest.skipUnless(importlib.util.find_spec('PySide6'), '电脑上的轴存取需要 PySide6')
class AxesTests(unittest.TestCase):
    def setUp(self):
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.store = Store(Path(folder.name) / 'axis')
        self.store.save(WHOLE)
        self.axes = Axes(NS(hooks=NS(ui=lambda work: work(), refresh=lambda what: None)))
        self.axes._store = lambda: self.store

    def open(self):
        return self.axes.getAxis({'name': WHOLE.name})['axis']

    def test_saving_without_a_change_changes_nothing(self):
        shown = self.open()
        self.axes.saveAxis({'name': WHOLE.name, 'mark': shown['mark'], 'axis': shown})
        self.assertEqual(self.store.load(WHOLE.name), WHOLE)

    def test_a_rotation_that_was_changed_elsewhere_is_kept(self):
        shown = self.open()
        self.axes.saveAxis({'name': WHOLE.name, 'mark': shown['mark'], 'axis': {**shown, 'opening': shown['opening'][:1]}})
        with self.assertRaises(ValueError):
            self.axes.saveAxis({'name': WHOLE.name, 'mark': shown['mark'], 'axis': shown})
        self.assertEqual(len(self.store.load(WHOLE.name).opening), 1)

    def test_strange_steps_are_refused(self):
        shown = self.open()
        for wrong in ({'kind': 'jump'}, {'slot': 9}, {'seconds': -1}, {'seconds': True}, {'taps': -1}, {'taps': 2.5}, {'note': '{'}, {'optional': 1}):
            with self.assertRaises(ValueError, msg=wrong):
                self.axes.saveAxis({'name': WHOLE.name, 'mark': shown['mark'], 'axis': {**shown, 'loop': [{**shown['loop'][1], **wrong}]}})
        for name in ('../全都有', '没有这套', None):
            with self.assertRaises(ValueError):
                self.axes.getAxis({'name': name})
        self.assertEqual(self.store.load(WHOLE.name), WHOLE)

    def test_a_new_one_is_used_and_deleting_asks_first(self):
        made = self.axes.newAxis({'from': 'copy', 'name': WHOLE.name})
        self.assertEqual(made['using'], made['name'])
        with self.assertRaises(Ask):
            self.axes.deleteAxis({'name': made['name']})
        self.assertIn(made['name'], self.store.names())


if __name__ == '__main__':
    unittest.main()
