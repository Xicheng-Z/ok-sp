"""工坊连接测试。全部使用临时目录、内存 ZIP 和模拟请求。"""
from hashlib import sha256
from importlib.util import find_spec
from io import BytesIO
import json
from tempfile import TemporaryDirectory
from unittest import TestCase, skipUnless
from unittest.mock import patch
from zipfile import ZipFile

from src.workshop_cloud import Client, MAX_ZIP, parse


def record(**updates):
    data = dict(slug='helper', title='测试工具', description='计算', category='工具', version='1.2.0',
                minimum='0.0.1', hash='a'*64, id=18, revision=22, author='Helper', tags=['精力'],
                updated=10, downloads=4, likes=1, ratings=1, rating=5, liked=0, saved=0, follow=0,
                stars=0, notes='', status='published', bytes=12)
    return dict(data, **updates)


class CloudTests(TestCase):
    def setUp(self):
        self.folder = TemporaryDirectory()
        self.addCleanup(self.folder.cleanup)
        self.client = Client(folder=self.folder.name)

    def test_listing(self):
        with patch.object(self.client, 'request', return_value={'items': [record(), {}, record(slug='aux')]}):
            (work,), user = self.client.listing()
        self.assertFalse(user)
        self.assertTrue(work.matches('@helper SP-18 #精力', '工具'))
        self.assertFalse(work.matches('SP-20'))
        with patch.object(self.client, 'request', return_value={'items': [None]}):
            self.assertRaises(ValueError, self.client.listing)

    def test_validation(self):
        for field, value in [('bytes', MAX_ZIP+1), ('hash', 'Z'*64), ('slug', 'oksp-energy'),
                             ('slug', '../abc'), ('revision', True), ('title', '<img>'), ('rating', 'nan')]:
            with self.subTest(field=field):
                self.assertRaises(ValueError, parse, record(**{field: value}))
        self.assertRaises(ValueError, Client, 'http://example.org')

    def test_pairing(self):
        secret, code, url = self.client.pairing()
        challenge = sha256(secret.encode()).hexdigest()
        self.assertEqual(url, self.client.origin+'/#pair='+challenge)
        self.assertEqual(code, challenge[:8].upper())
        self.assertNotIn(secret, url)
        with patch.object(self.client, 'request', return_value={'pending': True}) as send:
            self.assertFalse(self.client.poll(secret))
            send.assert_called_once_with('auth/poll', {'secret': secret}, public=True)

    def test_published_only(self):
        versions = [record(status='pending'), record(revision=20)]
        with patch.object(self.client, 'request', return_value={'versions': versions}):
            self.assertEqual(self.client.by_code('18').revision, 20)

    @skipUnless(find_spec('ok') and find_spec('PySide6'), '需要桌面框架')
    def test_update_source(self):
        from ok.core.plugins import PLUGIN_SOURCE_FILE
        item = parse(record())
        directory = self.client.path.parent
        path = directory/item.id/PLUGIN_SOURCE_FILE
        path.parent.mkdir()
        def allowed(version='1.1.0'):
            return self.client.can_update(item, version, directory)
        self.assertFalse(allowed())
        for url, work, result in [(self.client.origin, 18, True), ('https://other.example', 18, False),
                                  (self.client.origin, 19, False)]:
            path.write_text(json.dumps(dict(workshop=url, work=work)), encoding='utf8')
            self.assertEqual(allowed(), result)
            self.assertFalse(allowed('1.2.0'))
            self.assertFalse(allowed('1.3.0'))

    @skipUnless(find_spec('ok') and find_spec('PySide6'), '需要桌面框架')
    def test_prepare(self):
        buf = BytesIO()
        with ZipFile(buf, 'w') as z:
            z.writestr('manifest.json', json.dumps(dict(file_name='helper', script_name='Helper',
                       version='1.2.0', tasks=[], custom_tabs=[['page', 'Page']])))
            z.writestr('page.py', 'raise RuntimeError()')
        data = buf.getvalue()
        row = record(bytes=len(data), hash=sha256(data).hexdigest())
        with patch.object(self.client, 'request', return_value=data) as download:
            for changes in [dict(status='pending'), dict(minimum='999.1.0')]:
                self.assertRaises(ValueError, self.client.prepare, parse(dict(row, **changes)))
            download.assert_not_called()
            for changes in [dict(hash='b'*64), dict(bytes=1), dict(slug='other'), dict(version='1.3.0')]:
                self.assertRaises(ValueError, self.client.prepare, parse(dict(row, **changes)))
            package = self.client.prepare(parse(row))
            package.close()
            download.assert_called_with('download/22', limit=len(data), binary=True, public=True)
