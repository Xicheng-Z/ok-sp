"""Offline import of user-supplied surface tiles and two read-only marker tables."""
import argparse
import csv
import hashlib
import io
import json
import math
import re
import stat
import struct
import tempfile
import zipfile
from pathlib import Path

SOURCE = '本机地图与探索资料包'
FILES = ('assets/map.png', 'map.json')
ROOT = Path(__file__).resolve().parent / 'local_maps'
_TABLES = ('c_maptable', 'c_maptile_sp', 'c_maplandmark', 'c_poiflag')
_TILE = 1024
_EXPORT = r'(?:__[0-9a-f]+_[0-9]+)?'
_NAME = re.compile(r'(c_maptable|c_maptile_sp|c_maplandmark|c_poiflag|SP_WP_[0-9]{4})'
                   + _EXPORT + r'\.(json|csv|png)', re.I | re.ASCII)


def _require(test, message):
    if not test:
        raise ValueError(message)


def _local(path):
    _require(path.resolve() == path, '缓存路径不能指向其他位置')
    return path


def _active():
    try:
        with _local(ROOT / 'active.txt').open('rb') as stream:
            value = stream.read(68).decode('ascii')
        if re.fullmatch(r'[0-9a-f]{64}(?:\r?\n)?', value):
            value = value.strip()
            _local(ROOT / value)
            return value
    except (OSError, ValueError, RuntimeError):
        pass
    return 'unconfigured'


REV = _active()
BASE = ROOT / REV


def _members(archive):
    selected = {}
    for info in archive.infolist():
        prefix, _, filename = info.orig_filename.replace('\\', '/').rpartition('/')
        match = _NAME.fullmatch(filename)
        if not match:
            continue
        stem, ext = (part.lower() for part in match.groups())
        image = stem.startswith('sp_wp_')
        if image != (ext == 'png'):
            continue
        folder = '图片' if image else '配置表'
        _require(prefix == '10_地图与探索/' + folder, '地图文件路径不符')
        _require(stat.S_IFMT(info.external_attr >> 16) in (0, stat.S_IFREG)
                 and not info.flag_bits & 1, '仅支持未加密的普通文件')
        _require(info.compress_type in (zipfile.ZIP_STORED, zipfile.ZIP_DEFLATED),
                 '仅支持存储和 Deflate 压缩的地图文件')
        key = stem, ext
        _require(key not in selected, '压缩包中有重复的 ' + stem + '.' + ext)
        _require(0 < info.file_size <= (8 if image else 1) * 1024**2, '地图文件大小异常')
        selected[key] = info
    return selected


def _unique(pairs):
    result = dict(pairs)
    _require(len(result) == len(pairs), '表中有重复的键')
    return result


def _parse(text, ext, stem):
    if ext == 'json':
        data = json.loads(text, object_pairs_hook=_unique)
        _require(isinstance(data, dict) and data.get('Name', stem) == stem, '表名不符')
        rows = data.get('Rows')
    else:
        reader = csv.DictReader(io.StringIO(text, newline=''), strict=True)
        keys = reader.fieldnames or []
        _require('Key' in keys and len(keys) == len(set(keys)), 'CSV 表头有误')
        rows = {}
        for row in reader:
            key = row.pop('Key')
            _require(key and key not in rows and None not in row and None not in row.values(),
                     'CSV 行不完整或重复')
            # Exported CSV cells contain JSON scalars and arrays.
            rows[key] = {k: json.loads(v, object_pairs_hook=_unique) for k, v in row.items() if v}
    _require(isinstance(rows, dict) and 0 < len(rows) <= 4096, '无效的地图表')
    for key, row in rows.items():
        _require(isinstance(row, dict) and re.fullmatch('[0-9]{1,20}', key)
                 and key == str(row.get('ID')), '地图行编号不符')
    return rows


def _tables(archive, members):
    result = {}
    for name in _TABLES:
        versions = []
        for ext in ('json', 'csv'):
            info = members.get((name, ext))
            if info:
                text = archive.read(info).decode('utf-8-sig')
                versions.append(_parse(text, ext, name))
        _require(versions and _digest(versions[0]) == _digest(versions[-1]), name + ' 缺失或两个版本不一致')
        result[name] = versions[0]
    return result


def _number(value):
    _require(type(value) in (int, float, str) and
             re.fullmatch(r'-?[0-9]{1,15}(?:\.[0-9]+)?(?:[eE][+-]?[0-9]+)?', str(value)), '坐标格式有误')
    number = float(value)
    _require(math.isfinite(number) and abs(number) <= 1e12, '坐标超出范围')
    return number


def _vector(value, size=3):
    tag = 'FVector' if size == 3 else 'FVector2D'
    _require(isinstance(value, list) and len(value) == size+1 and value[0] == tag, '缺少坐标分量')
    return tuple(_number(n) for n in value[1:])


def _grid(config, layout):
    geometries = set()
    for row in config.values():
        if not row.get('TileSheetName'):
            continue
        _require(str(row['TileSheetName']).lower() == 'c_maptile_sp' and
                 str(row.get('MapImagePath')).split('/')[-1] in ('SP_WP_%d', 'SP_WP_%d.SP_WP_%d'),
                 '未知的表或底图类型')
        _require(_vector(row.get('TileSize'), 2) == (_TILE, _TILE), '分块尺寸不符')
        rows, cols = row.get('TileRowNum'), row.get('TileColNum')
        _require(all(type(n) is int and 1 <= n <= 4096 for n in (rows, cols)), '网格尺寸不符')
        rate = _number(row.get('PixelSizeRate'))
        _require(rate >= 1e-9, '地图比例无效')
        geometries.add((rows, cols, rate, _vector(row.get('MapCenterPosInWorld'))[:2]))
    _require(len(geometries) == 1, '地图坐标配置缺失或冲突')
    rows, cols, rate, center = geometries.pop()
    cells = {}
    for line in layout.values():
        for field, value in line.items():
            if not field.startswith('ID_') or value == []:
                continue
            _require(re.fullmatch('ID_[0-9]{1,4}', field), '分块列编号无效')
            r, c = line['ID'], int(field[3:])
            _require(type(r) is int and 0 <= r < rows and 0 <= c < cols and (r, c) not in cells,
                     '分块越界或格子重复')
            # Only the first entry is the ground layer. Never read overlay assets.
            tile = value[0] if isinstance(value, list) else value
            _require(type(tile) is int and 1000 <= tile <= 9999, '无效的底图编号')
            cells[r, c] = tile
    _require(len(cells) == len(set(cells.values())) == 24, '需要 24 块编号不同的底图')
    top, left = min(cells)
    _require(all(top <= r < top+4 and left <= c < left+6 for r, c in cells), '分块没有铺满 6×4')
    return dict(format=1, width=6*_TILE, height=4*_TILE, tile_size=_TILE,
                center_world=list(center), units_per_px=rate,
                center_px=[(cols/2-left)*_TILE, (rows/2-top)*_TILE],
                tiles=[dict(row=r, col=c, id=n) for (r, c), n in sorted(cells.items())])


def world_to_map(meta, x, y):
    return tuple(p + (_number(v)-c)/meta['units_per_px']
                 for v, c, p in zip((x, y), meta['center_world'], meta['center_px']))


def map_to_world(meta, u, v):
    return tuple(c + (_number(v)-p)*meta['units_per_px']
                 for v, c, p in zip((u, v), meta['center_world'], meta['center_px']))


def _markers(meta, tables):
    for table, prefix, item, label in (('c_maplandmark', 'LM', 'landmark', '地标'),
                                      ('c_poiflag', 'POI', 'poi', 'POI')):
        for key, row in sorted(tables[table].items(), key=lambda pair: int(pair[0])):
            point = _vector(row.get('Position'))
            x, y = world_to_map(meta, *point[:2])
            zone = str(row.get('MapID'))
            _require(0 <= x < meta['width'] and 0 <= y < meta['height'] and
                     re.fullmatch('[0-9]{1,20}', zone), '地标不在当前地图内或地图编号有误')
            yield dict(id=prefix+key, item=item, name=label+' '+key, map_id=zone,
                       x=x, y=y, z=point[2], world=list(point), walkable=False)


def _render(archive, members, meta, path):
    from PIL import Image
    expected = {f'sp_wp_{t["id"]}' for t in meta['tiles']}
    _require(expected == {stem for stem, ext in members if ext == 'png'}, '分块清单与图片不一致')
    origin = meta['tiles'][0]
    with Image.new('RGBA', (meta['width'], meta['height'])) as image:
        for t in meta['tiles']:
            data = archive.read(members[f'sp_wp_{t["id"]}', 'png'])
            _require(len(data) >= 33 and data[:16] == b'\x89PNG\r\n\x1a\n\x00\x00\x00\rIHDR'
                     and struct.unpack('>II', data[16:24]) == (_TILE, _TILE), '底图像素格式或尺寸不符')
            with Image.open(io.BytesIO(data), formats=['PNG']) as tile:
                _require(not tile.is_animated and
                         tile.mode in ('RGB', 'RGBA') and data[24] == 8, '底图像素格式或尺寸不符')
                tile.verify()
            with Image.open(io.BytesIO(data), formats=['PNG']) as tile:
                x, y = t['col'] - origin['col'], t['row'] - origin['row']
                image.paste(tile, (x*_TILE, y*_TILE))
        image.save(path, format='PNG', compress_level=2)


def _digest(obj):
    raw = json.dumps(obj, allow_nan=False, ensure_ascii=False, sort_keys=True, separators=(',', ':'))
    return hashlib.sha256(raw.encode('utf8')).hexdigest()


def _image_hash(path):
    with _local(path).open('rb') as stream:
        return hashlib.file_digest(stream, 'sha256').hexdigest()


def _read_cache(base):
    path = _local(base / 'map.json')
    _require(path.stat().st_size < 8*1024**2, '地图索引过大')
    meta = json.loads(path.read_text('utf8'), object_pairs_hook=_unique)
    _require(isinstance(meta, dict) and meta.pop('rev', None) == base.name == _digest(meta),
             '地图索引与版本不符')
    _require((meta.get('format'), meta.get('width'), meta.get('height')) == (1, 6*_TILE, 4*_TILE)
             and meta.get('image_sha256') == _image_hash(base / 'assets/map.png'), '底图与索引不符')
    meta['rev'] = base.name
    return meta


def load_map():
    if REV == 'unconfigured':
        raise FileNotFoundError('尚未导入地图，请运行 python map_fetch.py 本地地图压缩包.zip')
    return _read_cache(BASE)


def import_map(path):
    """Publish one verified revision. Restart any callers holding imported BASE/REV."""
    global BASE, REV
    source = Path(path)
    _require(not source.drive.startswith('\\\\') and source.suffix.lower() == '.zip' and source.is_file(),
             '需要本机 ZIP 地图包')
    _local(ROOT).mkdir(exist_ok=True)
    with tempfile.TemporaryDirectory(dir=ROOT) as tmp:
        stage = Path(tmp) / 'map'
        (stage / 'assets').mkdir(parents=True)
        image = stage / 'assets/map.png'
        with zipfile.ZipFile(source) as archive:
            members = _members(archive)
            tables = _tables(archive, members)
            meta = _grid(tables['c_maptable'], tables['c_maptile_sp'])
            meta['points'] = list(_markers(meta, tables))
            meta['tables_sha256'] = _digest(tables)
            _render(archive, members, meta, image)
        meta['image_sha256'] = _image_hash(image)
        rev = meta['rev'] = _digest(meta)
        dest = _local(ROOT / rev)
        (stage / 'map.json').write_text(json.dumps(meta, ensure_ascii=False, allow_nan=False, indent=2), 'utf8')
        if not dest.exists():
            stage.rename(dest)
        _require(_read_cache(dest) == meta, '缓存与新导入的地图不一致')
        # Only switch readers once both files are complete and verified.
        pointer = Path(tmp) / 'active.txt'
        pointer.write_text(rev, 'ascii')
        pointer.replace(_local(ROOT / 'active.txt'))
        REV, BASE = rev, dest
    return meta


def main():
    parser = argparse.ArgumentParser(description='离线导入本机地图 ZIP。导入后重启助手。')
    parser.add_argument('archive', help='地图与探索资料包')
    args = parser.parse_args()
    try:
        meta = import_map(args.archive)
    except (ValueError, OSError, csv.Error, zipfile.BadZipFile, RuntimeError, EOFError) as exc:
        parser.error('无法导入地图，原版本未切换。' + str(exc))
    print(f"{meta['width']}×{meta['height']}，{len(meta['tiles'])} 张分块，"
          f"{len(meta['points'])} 个只读点位，版本 {meta['rev']}")


if __name__ == '__main__':
    main()
