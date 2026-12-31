"""#871 本地普通箱作品联调。只预览校验结果，不安装、不授予通行或操作权限。"""
from dataclasses import dataclass
from hashlib import sha256
from io import BytesIO
import json
from pathlib import Path
import re
import stat
from tempfile import TemporaryDirectory
from zipfile import BadZipFile, ZIP_DEFLATED, ZIP_STORED, ZipFile
import zlib

from .explore_routes import _CONFIGS, _MAX_FILE_BYTES, _MAX_INDEX_BYTES, _load
from .resources import MapResourceManager
from .route import loads_route, route_to_dict, unique_json_pairs

KIND = 'explore_chest'
SCHEMA = 1
_LIMIT = 8 * 1024 * 1024
_NAME = re.compile(r'[0-9a-f]{64}\.(?:png|json)')
_ERROR = '普通箱作品格式不符，未安装'


@dataclass(frozen=True)
class Preview:
    digest: str
    resource_id: str
    coord_version: str
    regions: tuple[str, ...]
    targets: tuple[str, ...]


def _plain_png(raw):
    """作品只携带校准像素，不接受文本块、附带文件或额外元数据。尺寸与像素另由站点加载校验。"""
    offset = 8
    while offset + 12 <= len(raw):
        size = int.from_bytes(raw[offset:offset + 4], 'big')
        name = raw[offset + 4:offset + 8]
        if name not in (b'IHDR', b'IDAT', b'IEND') or (offset == 8) != (name == b'IHDR'):
            return False
        offset += 12 + size
        if name == b'IEND':
            return size == 0 and offset == len(raw)
    return False


def _unpack(payload, folder):
    names = set()
    remaining = _LIMIT
    with ZipFile(BytesIO(payload)) as archive:
        # 索引、32 站各一条路线和两张箱图、256 对地标。只创建单层普通文件。
        if archive.comment or len(archive.infolist()) > 1 + 32 * 3 + 256 * 2:
            raise ValueError(_ERROR)
        for item in archive.infolist():
            name = item.orig_filename
            index = name == 'verified.json'
            limit = min(remaining, _MAX_INDEX_BYTES if index else _MAX_FILE_BYTES)
            if (item.comment or item.extra or item.is_dir() or item.external_attr & 0x10
                    or name != item.filename or name in names or not (index or _NAME.fullmatch(name))
                    or item.compress_type not in (ZIP_STORED, ZIP_DEFLATED) or item.flag_bits & 1
                    or stat.S_IFMT(item.external_attr >> 16) not in (0, stat.S_IFREG)
                    or not 0 < item.file_size <= limit):
                raise ValueError(_ERROR)
            with archive.open(item) as stream:
                raw = stream.read(limit + 1)
            if len(raw) != item.file_size or (name.endswith('.png') and not _plain_png(raw)):
                raise ValueError(_ERROR)
            remaining -= len(raw)
            if not index and name.endswith('.json'):
                text = raw.decode('utf8')
                route = loads_route(text)
                if json.loads(text, object_pairs_hook=unique_json_pairs) != route_to_dict(route):
                    raise ValueError('请使用标准路线导出，不能附带额外字段')
            (folder / name).write_bytes(raw)
            names.add(name)
    return names


def preview_ordinary(payload: bytes, *, kind: str, schema: int, root: Path | None = None) -> Preview:
    """仅接收外层明确指定普通箱及支持版本的本地副本，使用当前已激活的地图验包。"""
    if (kind != KIND or type(schema) is not int or schema != SCHEMA
            or not isinstance(payload, bytes) or not 0 < len(payload) <= _LIMIT):
        raise ValueError(_ERROR)
    manager = MapResourceManager((_CONFIGS if root is None else root) / 'map_resources')
    try:
        with TemporaryDirectory() as temp:
            folder = Path(temp) / 'exploration'
            folder.mkdir()
            names = _unpack(payload, folder)
            data = _load(Path(temp), manager)
            # _load 已核验全部引用、摘要、地图和实走短线。再拒绝任何未引用的附件。
            index = json.loads((folder / 'verified.json').read_bytes(), object_pairs_hook=unique_json_pairs)
            expected = {'verified.json'}
            for leg in index['legs']:
                expected.add(leg['route'] + '.json')
                expected.update(leg[field] + '.png' for field in ('closed', 'empty'))
                expected.update(mark[2] + '.png' for pair in leg['ground'] for mark in pair)
            if expected != names:
                raise ValueError('普通箱作品包含未使用的附件')
            manifest = data.loaded.manifest
            return Preview(sha256(payload).hexdigest(), manifest.resource_id, manifest.coord_version,
                           tuple(sorted(index['regions'].values())), tuple(data.stations))
    except (BadZipFile, zlib.error, OSError, RuntimeError, TypeError, KeyError, UnicodeError, OverflowError, EOFError):
        raise ValueError(_ERROR) from None


if __name__ == '__main__':
    import argparse

    parser = argparse.ArgumentParser(description='仅校验本地普通箱作品与当前激活地图，不安装或启动')
    parser.add_argument('archive', type=Path, help='普通箱作品 ZIP')
    args = parser.parse_args()
    try:
        if not args.archive.is_file() or args.archive.is_symlink():
            raise ValueError(_ERROR)
        with args.archive.open('rb') as source:
            result = preview_ordinary(source.read(_LIMIT + 1), kind=KIND, schema=SCHEMA)
    except OSError:
        parser.error('无法读取普通箱作品')
    except ValueError as exc:
        parser.error(str(exc))
    print('普通箱 · 仅本地校验通过，未安装或启动')
    print('区域', '、'.join(result.regions), '目标数', len(result.targets))
    print('地图', result.resource_id, '坐标版本', result.coord_version)
    print('作品 SHA-256', result.digest)
