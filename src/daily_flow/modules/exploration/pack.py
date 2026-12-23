"""读取用户本机的地图数据包。只解析 JSON 表中需要的字段和 PNG 分块，不执行其中任何内容。

数据包不随仓库分发。所有数值都来自用户的表；这里只写表名、字段名和卡面已公开的版本号。
"""
from dataclasses import dataclass
import json
import math
import os
from pathlib import Path
import re
import struct

from src.daily_flow.modules.exploration.geo import MapGrid

SUPPORTED_VERSION = '20261218_222436'  # 任务卡 #188 写明的资料版本
TABLES = ('10_地图与探索', '配置表')
IMAGES = ('10_地图与探索', '图片')
POINTS = ('99_待确认', '配置表')
MAX_JSON_BYTES = 32 * 1024 * 1024
MAX_PNG_BYTES = 32 * 1024 * 1024
MAX_MAP_PIXELS = 100_000_000


class PackError(ValueError):
    """code：missing 缺失、incomplete 不完整、version 版本不符、invalid 内容异常、unsafe 路径不安全。

    文字只含文件名或表名，不含本机路径。"""

    def __init__(self, code, message):
        super().__init__(message)
        self.code = code


@dataclass(frozen=True)
class Pack:
    root: Path
    version: str | None
    grid: MapGrid
    images: dict  # {(row, col): Path}


def _folder(root, parts):
    folder = root.joinpath(*parts)
    if not folder.is_dir():
        raise PackError('incomplete', f'数据包不完整：缺少目录 {"/".join(parts)}')
    if not folder.resolve().is_relative_to(root):
        raise PackError('unsafe', f'目录 {"/".join(parts)} 指向数据包之外，已拒绝')
    return folder


def _exported(folder, stem, suffix):
    """按导出命名「名称__散列_序号.后缀」找唯一文件。"""
    pattern = re.compile(re.escape(stem) + r'__[0-9a-f]+_\d+' + re.escape(suffix), re.I)
    with os.scandir(folder) as entries:
        names = [e.name for e in entries if pattern.fullmatch(e.name)]
    if not names:
        raise PackError('incomplete', f'数据包不完整：缺少 {stem}{suffix}')
    if len(names) > 1:
        raise PackError('invalid', f'{stem}{suffix} 有 {len(names)} 份，无法确定用哪一份')
    return folder / names[0]


def _bytes(root, path, stem, limit):
    if not path.resolve().is_relative_to(root):
        raise PackError('unsafe', f'{stem} 指向数据包之外，已拒绝')
    if not path.is_file():
        raise PackError('unsafe', f'{stem} 不是普通文件，已拒绝')
    try:
        with path.open('rb') as stream:
            data = stream.read(limit + 1)
    except OSError:
        raise PackError('invalid', f'{stem} 无法读取') from None
    if len(data) > limit:
        raise PackError('invalid', f'{stem} 超过大小上限，已拒绝')
    return data


def _rows(root, folder, table):
    data = _bytes(root, _exported(folder, table, '.json'), table, MAX_JSON_BYTES)
    try:
        rows = json.loads(data.decode('utf-8-sig'))['Rows']
    except (ValueError, KeyError, TypeError, RecursionError):
        raise PackError('invalid', f'{table} 不是可识别的表') from None
    if not isinstance(rows, dict) or not rows or not all(isinstance(r, dict) for r in rows.values()):
        raise PackError('invalid', f'{table} 没有有效的行')
    return rows


def _number(value, what):
    if isinstance(value, bool) or not isinstance(value, (int, float, str)):
        raise PackError('invalid', f'{what} 不是数值')
    try:
        number = float(value)
    except (ValueError, OverflowError):
        number = math.nan
    if not math.isfinite(number):
        raise PackError('invalid', f'{what} 不是有效数值')
    return number


def _count(value, what):
    number = _number(value, what)
    if number != int(number) or not 0 < number <= 100_000:
        raise PackError('invalid', f'{what} 须为正整数')
    return int(number)


def _vector(value, n, what):
    """导出格式为 ["FVector2D", "x", "y"]。"""
    if not isinstance(value, list) or len(value) != n + 1:
        raise PackError('invalid', f'{what} 格式不符')
    return [_number(v, what) for v in value[1:]]


def _map_config(rows):
    """选出带分块表的地图配置。多行时几何参数须一致，否则不猜用哪一行。"""
    found = set()
    for row in rows.values():
        sheet = row.get('TileSheetName')
        if not sheet:
            continue
        image = row.get('MapImagePath')
        prefix = re.search(r'/([A-Za-z0-9_]+)_%d(?:\.[^/]*)?$', image) if isinstance(image, str) else None
        if not isinstance(sheet, str) or not re.fullmatch(r'[A-Za-z0-9_]+', sheet) or not prefix:
            raise PackError('invalid', 'c_maptable 的分块表名或图片名格式不符')
        tw, th = (_count(v, 'TileSize') for v in _vector(row.get('TileSize'), 2, 'TileSize'))
        cx, cy, _ = _vector(row.get('MapCenterPosInWorld'), 3, 'MapCenterPosInWorld')
        units = _number(row.get('PixelSizeRate'), 'PixelSizeRate')
        if units <= 0:
            raise PackError('invalid', 'PixelSizeRate 须为正数')
        found.add((sheet.lower(), prefix[1], (tw, th), (cx, cy), units,
                   _count(row.get('TileRowNum'), 'TileRowNum'), _count(row.get('TileColNum'), 'TileColNum')))
    if not found:
        raise PackError('invalid', 'c_maptable 没有带分块表的地图')
    if len(found) > 1:
        raise PackError('invalid', 'c_maptable 有多套不同的地图参数，无法确定用哪一套')
    return found.pop()


def _tiles(rows):
    """行的 ID 为 row，字段 ID_n 的 n 为 col；列表第一个编号是底图，其余是叠加层，不读取。"""
    tiles = {}
    for row in rows.values():
        for key, value in row.items():
            match = re.fullmatch(r'ID_(\d{1,4})', key)
            if not match:
                continue
            ids = value if isinstance(value, list) else [value]
            if not ids:
                continue
            if type(row.get('ID')) is not int or type(ids[0]) is not int or ids[0] < 0:
                raise PackError('invalid', '分块表的编号格式不符')
            cell = row['ID'], int(match[1])
            if cell in tiles:
                raise PackError('invalid', '分块表有重复的格子')
            tiles[cell] = ids[0]
    if len(set(tiles.values())) != len(tiles):
        raise PackError('invalid', '分块表有重复的分块编号')
    return tiles


def _png_size(root, path, stem):
    if not path.resolve().is_relative_to(root) or not path.is_file():
        raise PackError('unsafe', f'{stem} 不是数据包内的普通文件，已拒绝')
    with path.open('rb') as stream:
        head = stream.read(24)
    if len(head) < 24 or head[:8] != b'\x89PNG\r\n\x1a\n' or head[12:16] != b'IHDR':
        raise PackError('invalid', f'{stem} 不是有效的 PNG')
    return struct.unpack('>II', head[16:24])


def load_pack(root, *, expected_version=SUPPORTED_VERSION):
    """读取并核对数据包，不解码图片。expected_version=None 表示调用方明确接受任意版本。

    版本只能从目录名末尾的「日期_时间」读出；目录改过名时无法确认，同样报告版本不符。
    """
    try:
        root = Path(root).expanduser()
        exists = root.is_dir()
    except (TypeError, ValueError, OSError, RuntimeError):
        exists = False
    if not exists:
        raise PackError('missing', '没有找到地图数据包，请指定资料包的版本目录')
    root = root.resolve()
    match = re.search(r'(?<!\d)(\d{8}_\d{6})$', root.name)
    version = match[1] if match else None
    if expected_version is not None and version != expected_version:
        raise PackError('version', f'数据包版本为 {version or "未知"}，当前核对过的是 {expected_version}')
    tables, images = _folder(root, TABLES), _folder(root, IMAGES)
    sheet, prefix, size, center, units, rows, cols = _map_config(_rows(root, tables, 'c_maptable'))
    tiles = _tiles(_rows(root, tables, sheet))
    try:
        grid = MapGrid(size, rows, cols, center, units, tiles)
    except ValueError as error:
        raise PackError('invalid', f'分块表与地图配置不符：{error}') from None
    if grid.size[0] * grid.size[1] > MAX_MAP_PIXELS:
        raise PackError('invalid', '地图过大，已拒绝')
    paths = {}
    for cell, number in sorted(tiles.items()):
        stem = f'{prefix}_{number}'
        path = _exported(images, stem, '.png')
        if _png_size(root, path, stem) != size:
            raise PackError('version', f'{stem} 的尺寸与配置表不符，可能来自其他版本')
        paths[cell] = path
    return Pack(root, version, grid, paths)


def load_ground(pack):
    """逐块解码并拼成一张灰度地图。只保留这一份数组。"""
    import cv2
    import numpy as np
    width, height = pack.grid.size
    tw, th = pack.grid.tile_size
    ground = np.empty((height, width), np.uint8)
    for (row, col), path in pack.images.items():
        data = np.frombuffer(_bytes(pack.root, path, '地图分块', MAX_PNG_BYTES), np.uint8)
        tile = cv2.imdecode(data, cv2.IMREAD_GRAYSCALE) if data.size else None
        if tile is None or tile.shape != (th, tw):
            raise PackError('invalid', f'第 {row} 行第 {col} 列的地图分块无法解码')
        u, v = pack.grid.tile_to_map(row, col)
        ground[int(v):int(v) + th, int(u):int(u) + tw] = tile
    return ground


# 坐标轴的八种可能对应方式，用来对照核对。第一项是本模块采用的方式。
AXES = {
    'X→右 Y→下': lambda x, y: (x, y), 'X→左 Y→下': lambda x, y: (-x, y),
    'X→右 Y→上': lambda x, y: (x, -y), 'X→左 Y→上': lambda x, y: (-x, -y),
    'X→下 Y→右': lambda x, y: (y, x), 'X→上 Y→右': lambda x, y: (y, -x),
    'X→下 Y→左': lambda x, y: (-y, x), 'X→上 Y→左': lambda x, y: (-y, -x),
}


def check_axes(pack):
    """用采集点自带的分区核对坐标轴：换算后应落在该分区列出的分块内。

    返回 (点数, {对应方式: 落在正确分块内的点数})。只能确认轴方向和大致位置，不能确认像素级偏差。
    """
    regions = {}
    for key, row in _rows(pack.root, _folder(pack.root, TABLES), 'c_mapregioninfo_sp').items():
        ids = row.get('TileIDList')
        if isinstance(ids, list):
            regions[str(key)] = set(i for i in ids if type(i) is int)
    total, hits, grid = 0, dict.fromkeys(AXES, 0), pack.grid
    for row in _rows(pack.root, _folder(pack.root, POINTS), 'p_worldcollectobjtable').values():
        allowed = regions.get(str(row.get('BlockID')))
        if allowed is None:
            continue
        total += 1
        x = _number(row.get('PosX'), 'PosX') - grid.center_world[0]
        y = _number(row.get('PosY'), 'PosY') - grid.center_world[1]
        for name, turn in AXES.items():
            dx, dy = turn(x, y)
            tile = grid.map_to_tile(*grid.world_to_map(grid.center_world[0] + dx, grid.center_world[1] + dy))
            hits[name] += tile is not None and grid.tiles[tile[:2]] in allowed
    return total, hits
