"""抽卡账号只在临时目录里创建、切换和删除。"""
import tempfile
import unittest
from pathlib import Path

from src.gacha import GachaError
from src.gacha.records import Store


class AccountTests(unittest.TestCase):
    def setUp(self):
        self.root = Path(self.enterContext(tempfile.TemporaryDirectory()))
        self.store = Store(self.root/'gacha')

    def test_delete_cannot_escape_the_account_folder(self):
        self.store.folder.mkdir()
        outside = self.root/'42.json'
        outside.write_text('keep', 'utf-8')
        with self.assertRaises(GachaError):
            self.store.delete('../42')
        self.assertEqual(outside.read_text('utf-8'), 'keep')

    def test_invalid_uids_cannot_read_write_or_delete_files(self):
        self.store.folder.mkdir()
        for uid in ('', '  ', 'abc', '1 2', '1:2', '1*', '0'*25, '../42', r'..\42', str(self.root/'42'), None):
            for work in (self.store.load, self.store.partial, self.store.snapshot, self.store.delete,
                         self.store.ensure_account, lambda key: self.store.add(key, []),
                         lambda key: self.store.keep(key, '2001', [], {})):
                with self.subTest(uid=uid, work=work):
                    with self.assertRaises(GachaError) as caught:
                        work(uid)
                    self.assertEqual(caught.exception.kind, 'uid')
        self.assertEqual(list(self.store.folder.iterdir()), [])

    def test_new_account_is_empty_and_existing_files_are_untouched(self):
        self.assertEqual(self.store.ensure_account('  0007\t'), '0007')
        self.assertEqual(self.store.snapshot('0007'), ([], 0, {}))
        self.store.add(' 0007 ', [])
        path = self.store.folder/'0007.json'
        before = path.read_bytes()
        self.assertGreater(self.store.load('0007')[1], 0)
        self.store.ensure_account('0007')
        self.assertEqual(path.read_bytes(), before)
        self.store.delete(' 0007 ')
        self.assertFalse(path.exists())

    def test_old_digit_filenames_still_work_and_directories_are_ignored(self):
        self.store.folder.mkdir()
        (self.store.folder/'99.json').mkdir()
        for uid in ('０７', '0'*24):
            path = self.store.folder/f'{uid}.json'
            path.write_text('{"uid":"%s","savedAt":1000,"pulls":[]}' % uid, 'utf-8')
            self.assertEqual(self.store.accounts(), [uid])
            self.assertEqual(self.store.load(uid), ([], 1))
            self.store.delete(uid)
            self.assertFalse(path.exists())
