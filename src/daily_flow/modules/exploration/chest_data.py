"""只读普通小箱点位。候选不代表可开、免费、与玩家同层或尚未领取。"""
from base64 import b32encode
from dataclasses import dataclass
from hashlib import sha256
import json
from math import hypot, isfinite
from pathlib import Path

from src.daily_flow.modules.exploration.route import unique_json_pairs

BUNDLED = Path(__file__).resolve().parents[4] / 'assets/exploration/chests.json'
FORMAT_VERSION = 1
DATA_VERSION = '20261230'
# 独立核对随包版本，防止数据和文件内摘要一起被替换。
DATA_SHA256 = '3c9ecae485eea692346cd77327b1d7dbd63a3d222eb719db3d7c86d01aa2f54c'
MAX_BYTES = 256 * 1024


@dataclass(frozen=True)
class ChestPoint:
    id: int
    xyz: tuple[float, float, float]
    direction: float
    region: str
    layer: str
    world: tuple[int, int]
    locked: bool
    state: int
    near: float  # 到最近其他收集物的平面距离，不含机关
    candidate: bool

    @property
    def target_id(self) -> str:
        """同一只主图小箱的稳定标识。只取公开收集物编号，不用坐标、排序或个人信息。"""
        encoded = b32encode(str(self.id).encode('ascii')).rstrip(b'=')
        return 'small-' + encoded.decode('ascii').lower()


@dataclass(frozen=True)
class ChestData:
    data_version: str
    points: tuple[ChestPoint, ...]

    def nearby(self, x: float, y: float, radius: float) -> tuple[ChestPoint, ...]:
        """世界坐标 XY 和半径均用世界单位。含边界，只返回地面候选，等距按编号排序。"""
        if not all(_finite(v) for v in (x, y, radius)) or radius < 0:
            raise ValueError('请提供有效的世界坐标和非负查询半径')
        hits = []
        for point in self.points:
            if point.candidate:
                distance = hypot(point.xyz[0] - x, point.xyz[1] - y)
                if distance <= radius:
                    hits.append((distance, point.id, point))
        return tuple(point for _, _, point in sorted(hits))


def _finite(value):
    try:
        return type(value) in (int, float) and isfinite(value)
    except OverflowError:
        return False


def checksum(payload: dict) -> str:
    """对除 sha256 外的完整内容求摘要，不受文件换行和字段顺序影响。"""
    text = json.dumps(payload, ensure_ascii=False, sort_keys=True, separators=(',', ':'), allow_nan=False)
    return sha256(text.encode('utf-8')).hexdigest()


def _point(row):
    xyz, world = row['xyz'], row['world']
    if (not isinstance(xyz, list) or len(xyz) != 3 or not all(map(_finite, xyz))
            or not isinstance(world, list) or len(world) != 2 or not all(type(n) is int for n in world)
            or not all(isinstance(row[k], str) and row[k].isdecimal() for k in ('region', 'layer'))
            or type(row['locked']) is not bool or type(row['state']) is not int
            or not _finite(row['dir']) or not _finite(row['near']) or row['near'] < 0):
        raise ValueError
    candidate = (not row['locked'] and row['state'] == 0 and row['region'] == row['layer'] and world == [100, 1])
    if row['candidate'] is not candidate:
        raise ValueError
    return ChestPoint(row['id'], tuple(xyz), row['dir'], row['region'], row['layer'], tuple(world),
                      row['locked'], row['state'], row['near'], candidate)


def load_chests(path: Path = BUNDLED, *, data_version: str = DATA_VERSION) -> ChestData:
    """仅接受已核对的随包数据。版本指资料日期，不能代替游戏版本核对。"""
    try:
        if path.is_symlink() or not path.is_file():
            raise OSError
        with path.open('rb') as stream:
            raw = stream.read(MAX_BYTES + 1)
    except OSError:
        raise ValueError('找不到或无法读取普通宝箱数据，请检查安装包是否完整') from None

    damaged = '普通宝箱数据损坏，请使用完整的安装包'
    try:
        if len(raw) > MAX_BYTES:
            raise ValueError
        doc = json.loads(raw.decode('utf-8'), object_pairs_hook=unique_json_pairs)
        if not isinstance(doc, dict) or not isinstance(doc['chests'], list) or not doc['chests']:
            raise ValueError
        ids = [row['id'] for row in doc['chests']]
        if not all(type(n) is int and n > 0 for n in ids):
            raise ValueError
        digest = doc.pop('sha256')
        actual = checksum(doc)
    except (KeyError, TypeError, ValueError, RecursionError, OverflowError):
        raise ValueError(damaged) from None
    if (type(doc.get('format_version')) is not int or doc['format_version'] != FORMAT_VERSION
            or doc.get('data_version') != DATA_VERSION or data_version != DATA_VERSION):
        raise ValueError('普通宝箱数据版本不匹配，请将助手和数据一起更新')
    if len(ids) != len(set(ids)):
        raise ValueError('普通宝箱编号重复，无法区分目标，请重新安装完整数据')
    if digest != actual or actual != DATA_SHA256:
        raise ValueError('普通宝箱数据校验失败，请使用未修改的安装包')
    try:
        return ChestData(DATA_VERSION, tuple(_point(row) for row in doc['chests']))
    except (KeyError, TypeError, ValueError):
        raise ValueError(damaged) from None
