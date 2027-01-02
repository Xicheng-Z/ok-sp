"""创意工坊目录。只读数据，浏览时不下载或导入插件代码。"""
from functools import cached_property
from dataclasses import dataclass, field, fields
import hashlib
import json
from pathlib import Path
import re

from src.config import VERSION

ROOT = Path(__file__).resolve().parents[1] / 'workshop'
CATALOG_URL = 'https://raw.githubusercontent.com/Xicheng-Z/ok-sp/main/workshop/catalog.json'
LIMIT = 256 * 1024
REPO = re.compile(r'[A-Za-z0-9][A-Za-z0-9-]{0,38}/[a-zA-Z0-9][a-zA-Z0-9_.-]{0,99}')
NUMBER = re.compile(r'v?(\d{1,6})\.(\d{1,6})\.(\d{1,6})')


def version(value):
    m = NUMBER.fullmatch(value)
    if not m:
        raise ValueError('版本应为三段数字')
    return tuple(map(int, m.groups()))


@dataclass(frozen=True)
class WorkInfo:
    id: str
    name: str
    description: str
    category: str
    version: str
    minimum: str = field(default='0.0.0', kw_only=True)

    @property
    def compatible(self):
        return version(VERSION.partition('-')[0]) >= version(self.minimum)


@dataclass(frozen=True)
class Plugin(WorkInfo):
    repo: str = ''
    asset: str = ''
    sha256: str = ''

    @property
    def release(self):
        return f'https://github.com/{self.repo}/releases/tag/{self.version}'

    @cached_property
    def _search_text(self):
        fields = (self.id, self.name, self.description, self.category, self.repo)
        return ' '.join(fields).casefold()

    def matches(self, query, category=''):
        if category and category != self.category:
            return False
        if not query:
            return True
        return all(word in self._search_text for word in query.casefold().split())


def parse_catalog(data):
    if len(data) > LIMIT:
        raise ValueError('目录过大')
    doc = json.loads(data.decode('utf-8-sig'))
    if (not isinstance(doc, dict) or doc.get('schema') != 1 or not isinstance(doc.get('plugins'), list)
            or len(doc['plugins']) > 150):
        raise ValueError('目录格式不支持')
    seen = set()
    items = []
    for row in doc['plugins']:
        if not isinstance(row, dict) or set(row) != {f.name for f in fields(Plugin)}:
            raise ValueError('目录字段不完整')
        if not all(isinstance(x, str) and x.strip() == x and x and x.isprintable()
                   and not any(c in x for c in '<>') for x in row.values()):
            raise ValueError('无效的目录文字')
        p = Plugin(**row)
        if (not re.fullmatch(r'[a-z0-9][a-z0-9_-]{0,63}', p.id) or p.id in seen or p.id.startswith('oksp-')
                or re.fullmatch(r'con|prn|aux|nul|com[1-9]|lpt[1-9]', p.id)
                or not REPO.fullmatch(p.repo) or not re.fullmatch(r'[\w.-]{1,120}\.(?:okscript|zip)', p.asset, re.ASCII)
                or not re.fullmatch(r'[0-9a-f]{64}', p.sha256)
                or len(p.name) > 36 or len(p.description) > 160 or len(p.category) > 12):
            raise ValueError('目录条目无效或重复')
        version(p.minimum)
        version(p.version)
        seen.add(p.id)
        items.append(p)
    return tuple(items)


def refresh_catalog():
    import requests
    with requests.get(CATALOG_URL, timeout=(5, 10), stream=True, allow_redirects=False) as res:
        if res.status_code != 200:
            raise ValueError('未能获取社区目录')
        data = bytearray()
        for chunk in res.iter_content(16384):
            data.extend(chunk)
            if len(data) > LIMIT:
                raise ValueError('目录过大')
    return parse_catalog(data)


def prepare(p):
    """仅用户确认后调用。目标由仓库、版本、附件构造，不接受目录提供的任意 URL。"""
    if not isinstance(p, Plugin):
        raise ValueError('仅支持本地目录插件')
    from ok.core.plugins import download_plugin
    if not p.compatible:
        raise ValueError('请先升级 OK-SP')
    package = download_plugin({
        'repository': p.repo, 'tag': p.version, 'name': p.asset,
        'url': f'https://github.com/{p.repo}/releases/download/{p.version}/{p.asset}',
    })
    try:
        manifest = package.manifest
        with open(package.path, 'rb') as stream:
            digest = hashlib.file_digest(stream, 'sha256').hexdigest()
        if (digest != p.sha256 or manifest['file_name'] != p.id
                or version(manifest['version']) != version(p.version)
                or not (manifest.get('tasks') or manifest.get('custom_tabs'))):
            raise ValueError('插件内容与目录不一致')
        return package
    except Exception:
        package.close()
        raise
