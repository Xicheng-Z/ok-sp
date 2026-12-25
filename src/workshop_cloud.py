"""工坊连接。浏览器处理 GitHub OAuth，桌面端只保留工坊会话。"""
from dataclasses import dataclass
from hashlib import sha256
from pathlib import Path
from tempfile import TemporaryDirectory
import json
import os
import re
import secrets

from src import workshop as ws

DEFAULT = 'https://ok-sp-workshop.3131763179.workers.dev'
MAX_ZIP = 8 * 1024 * 1024
LOCAL = 'http://127.0.0.1:8787'


@dataclass(frozen=True)
class Work(ws.Plugin):
    number: int = 0
    revision: int = 0
    author: str = ''
    tags: tuple = ()
    updated: int = 0
    downloads: int = 0
    likes: int = 0
    stars: int = 0
    ratings: int = 0
    rating: float = 0
    liked: bool = False
    saved: bool = False
    follow: bool = False
    notes: str = ''
    cover: bool = False
    status: str = 'published'
    reason: str = ''
    size: int = 0

    @property
    def code(self):
        return f'SP-{self.number}'

    def matches(self, query, category=''):
        haystack = ' '.join((self.id, self.name, self.description, self.category, '@'+self.author,
                              self.code, *self.tags)).casefold()
        return (not category or category == self.category) and all(
            q.lstrip('#') in haystack for q in query.casefold().split())


def parse(row):
    def string(key, maximum, empty=False):
        value = row[key]
        if not isinstance(value, str) or len(value) > maximum or (not empty and not value.strip()) or any(
                c in value for c in '<>\x00'):
            raise ValueError('作品信息不完整')
        return value

    def integer(key, start=0, end=10**12):
        value = row[key]
        if type(value) is not int or not start <= value <= end:
            raise ValueError('作品数值无效')
        return value

    slug, digest = string('slug', 64), string('hash', 64)
    if (not re.fullmatch(r'[a-z0-9][a-z0-9_-]*', slug) or slug.startswith('oksp-')
            or re.fullmatch(r'con|prn|aux|nul|com[1-9]|lpt[1-9]', slug)
            or not re.fullmatch('[a-f0-9]{64}', digest)):
        raise ValueError('作品标识无效')
    version, minimum = string('version', 22), string('minimum', 22)
    ws.version(version)
    ws.version(minimum)
    status = string('status', 16)
    if status not in ('published', 'pending', 'withdrawn', 'rejected'):
        raise ValueError('作品状态无效')
    tags = row['tags']
    if not isinstance(tags, list) or len(tags) > 8 or not all(
            isinstance(t, str) and t.isprintable() and len(t) <= 16 and not set('<>') & set(t) for t in tags):
        raise ValueError('标签无效')
    rating = float(row['rating'] or 0)
    if not 0 <= rating <= 5:
        raise ValueError('评分无效')
    return Work(slug, string('title', 48), string('description', 1600), string('category', 12), version,
                minimum=minimum, sha256=digest, number=integer('id', 1), revision=integer('revision', 1),
                author=string('author', 40), tags=tuple(tags), updated=integer('updated'),
                downloads=integer('downloads'), likes=integer('likes'), ratings=integer('ratings'),
                rating=rating, liked=row['liked']==1, saved=row['saved']==1, follow=row['follow']==1,
                stars=integer('stars', 0, 5), notes=string('notes', 500, True), cover=bool(row.get('cover')),
                status=status, reason=row.get('reason') or '', size=integer('bytes', 1, MAX_ZIP))


class Client:
    def __init__(self, origin=None, folder=None):
        self.origin = (origin or os.environ.get('OK_SP_WORKSHOP_URL') or DEFAULT).rstrip('/')
        if self.origin != LOCAL and not re.fullmatch(r'https://[A-Za-z0-9.-]+(?::\d{1,5})?', self.origin):
            raise ValueError('工坊需要 HTTPS 地址')
        directory = Path(folder or ws.ROOT.parent/'configs'/'workshop')
        self.path = directory/(sha256(self.origin.encode()).hexdigest()[:20]+'.bin')
        self.token = ''
        if self.path.exists() and os.name == 'nt':
            try:
                import win32crypt
                self.token = win32crypt.CryptUnprotectData(self.path.read_bytes(), self.origin.encode(), None, None, 1)[1].decode('ascii')
            except Exception:
                self.token = ''

    def request(self, endpoint, data=None, limit=2*1024*1024, binary=False, public=False):
        import requests
        headers = {'X-Workshop': '1'}
        if self.token and not public:
            headers['Authorization'] = 'Bearer '+self.token
        with requests.request('GET' if data is None else 'POST', self.origin+'/api/v1/'+endpoint,
                              headers=headers, json=data, stream=True, timeout=(5, 18), allow_redirects=False) as res:
            if res.status_code != 200:
                raise ValueError('请求未完成，请检查登录状态或刷新目录')
            buf = bytearray()
            for chunk in res.iter_content(65536):
                buf.extend(chunk)
                if len(buf) > limit:
                    raise ValueError('响应超过限制')
        return bytes(buf) if binary else json.loads(buf.decode('utf-8'))

    def listing(self, tab='all'):
        data = self.request('works?tab='+tab)
        user = data.get('user')
        rows = data['items']
        if not isinstance(rows, list) or len(rows) > 150:
            raise ValueError('无效的工坊目录')
        items = []
        for row in rows:
            try:
                items.append(parse(row))
            except (KeyError, TypeError, ValueError, OverflowError):
                # 单条异常投稿不能影响其他作者的作品。
                continue
        if rows and not items:
            raise ValueError('没有有效的工坊数据')
        return tuple(items), user['login'] if user else ''

    def vote(self, item, key, value):
        self.request(f'vote/{item.number}', {'key': key, 'value': value})

    def by_code(self, number):
        versions = self.request(f'works/{number}')['versions']
        return parse(next((v for v in versions if v['status']=='published'), versions[0]))

    def can_update(self, item, installed_version, directory):
        """同一服务、同一分享码、版本前进才可替换。用户从 ZIP 导入的同名包不归工坊接管。"""
        from ok.core.plugins import PLUGIN_SOURCE_FILE
        try:
            record = json.loads((Path(directory)/item.id/PLUGIN_SOURCE_FILE).read_text(encoding='utf8'))
            return (item.status == 'published' and item.compatible and record['workshop'] == self.origin
                    and record['work'] == item.number and ws.version(installed_version) < ws.version(item.version))
        except (KeyError, OSError, ValueError, TypeError):
            return False

    def cover(self, item):
        return self.request(f'cover/{item.revision}', limit=262144, binary=True)

    def pairing(self):
        secret = secrets.token_hex(32)
        challenge = sha256(secret.encode()).hexdigest()
        return secret, challenge[:8].upper(), self.origin+'/#pair='+challenge

    def poll(self, secret):
        data = self.request('auth/poll', {'secret': secret}, public=True)
        if data.get('pending'):
            return False
        token = data['token']
        if not re.fullmatch('[a-f0-9]{64}', token):
            raise ValueError('工坊会话无效')
        if os.name == 'nt':
            import win32crypt
            sealed = win32crypt.CryptProtectData(token.encode(), 'OK-SP', self.origin.encode(), None, None, 1)
            self.path.parent.mkdir(parents=True, exist_ok=True)
            tmp = self.path.with_suffix('.tmp')
            tmp.write_bytes(sealed)
            tmp.replace(self.path)
        self.token = token
        return True

    def logout(self):
        try:
            self.request('auth/logout', {})
        finally:
            self.token = ''
            self.path.unlink(missing_ok=True)

    def prepare(self, item):
        from ok.core.plugins import PreparedPlugin
        from ok.core.script_packager import inspect_script_archive
        if not item.compatible or item.status != 'published':
            raise ValueError('该版本不可安装')
        data = self.request(f'download/{item.revision}', limit=item.size, binary=True, public=True)
        if len(data) != item.size or sha256(data).hexdigest() != item.sha256:
            raise ValueError('作品大小或摘要错误')
        tmp = TemporaryDirectory(prefix='oksp-work-')
        path = Path(tmp.name)/'plugin.zip'
        try:
            path.write_bytes(data)
            manifest = inspect_script_archive(path)
            if (item.id != manifest['file_name'] or ws.version(item.version) != ws.version(manifest['version'])
                    or not (manifest.get('tasks') or manifest.get('custom_tabs'))):
                raise ValueError('清单与目录不一致')
            source = {'workshop': self.origin, 'work': item.number, 'revision': item.revision, 'sha256': item.sha256}
            return PreparedPlugin(str(path), manifest, tmp, source)
        except Exception:
            tmp.cleanup()
            raise
