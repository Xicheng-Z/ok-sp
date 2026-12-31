"""Exercise the export against temporary stores and the existing simulated game records."""
import json
import tempfile
import unittest
from pathlib import Path
from unittest.mock import Mock, patch

from src.gacha.mobile import prepare
from src.gacha.records import Store
from tests import test_gacha

UID = '0007'
ROW = dict(pool='2001', name='红蔷薇', time='2026-12-01 01:02:03', star=5, up=True)


class MobileExportTests(unittest.TestCase):
    def setUp(self):
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.store = Store(folder.name)

    def test_only_the_selected_account_and_original_fields_in_store_order(self):
        rows = [pull for pool, group in test_gacha.FlowTests.ROWS.items() for pull in test_gacha.pulls(pool, group)]
        rows += [ROW, dict(ROW, name='短剑', star=3, up=False), ROW]
        self.store.add(UID, [dict(row, seen_order=index, extra='private') for index, row in enumerate(rows)])
        self.store.add('8', [dict(ROW, name='other')])
        stored, saved = self.store.load(UID)
        expected = [{key: row[key] for key in ROW} for row in stored]

        result = prepare(self.store, UID)
        self.assertEqual((result.copy_error, result.file_error, result.partial_note), ('', '', ''))
        self.assertEqual((result.count, result.saved), (len(rows), saved))
        self.assertEqual(json.loads(result.text.encode('utf-8')), {'uid': UID, 'pulls': expected})
        self.assertIn('"name":"红蔷薇"', result.text)
        self.assertNotIn('"uid"', repr(result))

    def test_separate_fragments_never_fill_gaps_or_change_the_store(self):
        gap = dict(page=2, why='private', least=1, most=5, cut=True)
        self.store.keep(UID, '2001', [ROW], gap)
        self.store.keep(UID, '2001', [dict(ROW, time='2026-12-01 01:02:15')], gap)
        self.store.keep(UID, '3001', [], gap)
        empty = prepare(self.store, UID)
        self.assertEqual((empty.count, empty.text), (0, ''))
        self.assertTrue(empty.copy_error and empty.file_error)
        self.store.add(UID, [dict(ROW, time='2026-12-01 01:02:04')])
        before = self.store.snapshot(UID)
        result = prepare(self.store, UID)
        self.assertEqual(self.store.snapshot(UID), before)
        self.assertEqual(result.count, 1)
        self.assertEqual(json.loads(result.text)['pulls'], before[0])
        for part in ('限定角色', '限定武器', '2 条', '未计入'):
            self.assertIn(part, result.partial_note)
        self.assertNotIn('private', result.partial_note)

    def test_invalid_uid_and_read_failure_disclose_no_path(self):
        with patch.object(self.store, '_read', side_effect=PermissionError('private/' + UID)) as read:
            for uid in ('../7', '７', '1' * 25, ''):
                self.assertTrue(prepare(self.store, uid).copy_error)
            read.assert_not_called()
            result = prepare(self.store, UID)
            read.assert_called_once_with(UID)
        self.assertEqual(result.text, '')
        self.assertIn('读取', result.copy_error)
        self.assertEqual(result.copy_error, result.file_error)
        self.assertNotIn('private', repr(result))
        self.assertNotIn(UID, repr(result))

    def test_invalid_row_rejects_the_entire_export(self):
        store = Mock(spec=Store)
        for bad in (dict(time='2026-02-29 01:02:03'), dict(time=ROW['time'] + '.123456'), dict(star=2),
                    dict(name='𠮷' * 23), dict(name='\0'), dict(pool='0000'), dict(up='false')):
            with self.subTest(bad=bad):
                store.snapshot.return_value = ([ROW, ROW | bad], 1, {})
                result = prepare(store, UID)
                self.assertTrue(result.copy_error and result.file_error)
                self.assertEqual((result.count, result.text), (0, ''))

    def test_copy_and_file_use_the_same_text_and_never_overwrite_a_store(self):
        self.store.add(UID, [ROW])
        data = prepare(self.store, UID)
        clipboard = Mock()
        clipboard.setText.side_effect = RuntimeError('busy')
        self.assertFalse(data.copy_to(clipboard))
        clipboard.setText.side_effect = None
        clipboard.text.return_value = 'not updated'
        self.assertFalse(data.copy_to(clipboard))
        clipboard.text.return_value = data.text
        self.assertTrue(data.copy_to(clipboard))
        with tempfile.TemporaryDirectory() as out:
            target = Path(out) / 'sample.json'
            self.assertFalse(data.save_to('', self.store))
            self.assertFalse(data.save_to(str(self.store.folder / (UID + '.json')), self.store))
            self.assertTrue(data.save_to(str(target), self.store))
            self.assertEqual(target.read_bytes(), clipboard.setText.call_args.args[0].encode('utf-8'))
        self.assertEqual(self.store.load(UID)[0], [ROW])

    def test_empty_account_does_not_touch_clipboard_or_storage(self):
        clipboard, store = Mock(), Mock(spec=Store)
        empty = prepare(store, '')
        self.assertFalse(empty.copy_to(clipboard))
        self.assertFalse(empty.save_to('sample.json', store))
        self.assertEqual(empty.copy_error, '先点一键导入获取抽卡记录')
        self.assertFalse(clipboard.mock_calls or store.mock_calls)

    def test_pull_caps_are_inclusive(self):
        store = Mock(spec=Store)
        first = [dict(ROW, pool='4001')] * 50
        rows = first + [ROW] * 19_950
        store.snapshot.return_value = (rows, 1, {})
        self.assertEqual(prepare(store, UID).count, 20_000)
        store.snapshot.return_value = (rows + [ROW], 1, {})
        self.assertIn('20000', prepare(store, UID).copy_error)
        store.snapshot.return_value = (first + first[:1], 1, {})
        self.assertIn('50', prepare(store, UID).file_error)

    def test_text_is_strictly_shorter_in_utf16_but_file_may_equal_limit_in_bytes(self):
        self.store.add(UID, [dict(ROW, name='𠮷' * 22 + '甲')])
        text = prepare(self.store, UID).text
        self.assertTrue(text)
        units = len(text) + 22
        size = len(text.encode('utf-8'))
        with patch('src.gacha.mobile.SIZE_LIMIT', units):
            blocked = prepare(self.store, UID)
            self.assertTrue(blocked.copy_error and blocked.file_error)
            self.assertEqual(blocked.text, '')
        with patch('src.gacha.mobile.SIZE_LIMIT', units + 1):
            copy = prepare(self.store, UID)
            self.assertEqual((copy.copy_error, copy.text), ('', text))
            self.assertTrue(copy.file_error)
        with patch('src.gacha.mobile.SIZE_LIMIT', size):
            self.assertFalse(prepare(self.store, UID).file_error)
