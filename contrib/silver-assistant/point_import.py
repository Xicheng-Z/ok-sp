"""Import the audited SvinoPonos CSV locally. Never download or execute source content."""
import argparse
import csv
import hashlib
import io
import json
import math
from pathlib import Path
import re
import tempfile

import map_fetch as maps


SOURCE = ('https://github.com/gtkdmg/svinoponos/blob/'
          '69f7adeeec031563acea58c27881b1b8eaa49161/rust/data/bundled/markers_merged.csv')
CSV_HASH = '120709a798bceda49927c24d7e6fc55f1f41cd6799e1b190162f49e79e5186a4'
LICENSE_HASH = '61cfbbf4deb18325160679c45ba72322e766824f5a0f64422f0f5bb0bd41fc19'
MAP_REV = '505fae79e04d85da8282cf3cec36ff92b4ae802c9eaf6e1912cb743768f338fd'
# Pin the normalized bytes independently of the local manifest.
POINTS_HASH = 'ea17180cdfdb477ca49e9bb8e9d08e6b02515ba5ec027f2ca724d30be7428778'
SOURCES = {'tracker', 'silverpalace.gg', 'wiki'}
FIELDS = ('id', 'x', 'y', 'type_id', 'zone', 'status', 'layer', 'sources')

ZONES = {
    'Центральный тороид': '中央环区', 'Северный церковный квартал': '北教堂区',
    'Феликс': '菲利克斯区', 'Южный церковный квартал': '南教堂区', 'Луг': '丰草区',
    'Первая корона': '第一冠区', 'Набережная': '临河区', 'Мостовой форпост': '桥头岗区',
    'Страж': '守卫区', 'Финансовый квартал': '金融区', 'Бутик': '精品店区',
    'Квартал филиала UMI': 'UMI 分部区',
}

# Only verified points of these exact types can be approached.
APPROACH = {
    2: ('chest_white', '基础宝箱'), 3: ('Chest_Medium', '精工宝箱'),
    4: ('chest_gold', '珍藏宝箱'), 5: ('chest_safe', '锁箱'),
    7: ('explore_wallgame', '墙壁游戏'), 8: ('explore_calibrate', '校准'),
    9: ('explore_scene', '街景'), 10: ('explore_grid', '电网'),
    19: ('explore_cell', '失控电胞'), 48: ('explore_restart', '重启'),
    53: ('explore_repair', '修复'), 59: ('explore_doorlock', '电门'),
    101: ('explore_pin', '思维图钉'),
}
READ_ONLY = {
    1: '宝物线索', 6: '小型谜题', 12: '污染清理', 14: '人质救援', 15: '强敌',
    17: '遗失包裹', 18: '邮筒', 21: '文件与笔记', 22: '图片', 26: '城市委托',
    49: '联合巡逻', 50: '集体梦魇', 51: '侵蚀潮', 60: '旧闻', 61: '未解案件',
    64: '证据', 102: '街头传闻', 103: '特别行动', 104: '猫咪出逃', 105: '马术比赛',
    121: '商店', 122: '自动售货机', 123: '下水道出入口',
}


def _check(ok, message):
    if not ok:
        raise ValueError(message)


def _read(path, limit, digest):
    _check(path.resolve() == path and path.is_file(), '点位文件路径不符或文件缺失')
    with path.open('rb') as stream:
        data = stream.read(limit+1)
    _check(len(data) <= limit and hashlib.sha256(data).hexdigest() == digest,
           path.name + ' 与已核对版本不符')
    return data


def _map(meta):
    _check(meta.get('rev') == maps.REV == maps._active() == MAP_REV and
           (meta.get('width'), meta.get('height')) == (6144, 4096) and
           len(meta.get('tiles', [])) == 24, '当前底图与已核对点位版本不符')


def _landmarks(meta, points):
    anchors = [(p['x'], p['y']) for p in meta['points'] if p['item'] == 'landmark']
    matches = [(p['x'], p['y']) for p in points if p['item'] == 'landmark']
    _check(len(anchors) == len(matches) == 19, '需要两组完整的地标')
    used = set()
    for location in matches:
        near = [i for i, point in enumerate(anchors) if math.dist(location, point) < 0.1]
        _check(len(near) == 1 and near[0] not in used, '地标未能逐一对应当前底图')
        used.add(near[0])


def _parse(raw):
    reader = csv.reader(io.StringIO(raw.decode('utf-8-sig'), newline=''), strict=True)
    header = next(reader, [])
    _check(len(header) == len(set(header)) and set(FIELDS) <= set(header), '点位表头缺失或重复')
    indices = [header.index(key) for key in FIELDS]
    seen = set()
    points = []
    for row in reader:
        _check(len(row) == len(header), '点位数据列数异常')
        key, x, y, type_id, zone, status, layer, sources = (row[i] for i in indices)
        _check(re.fullmatch('[1-9][0-9]{0,12}', key) and key not in seen, '点位编号无效或重复')
        seen.add(key)
        tokens = sources.split(';')
        _check(len(tokens) == len(set(tokens)) and set(tokens) <= SOURCES, '未知或重复的点位来源')
        _check(status in ('verified', 'community', 'site', 'removed_on_tracker') and
               ('tracker' in tokens) == (status != 'site'), '点位来源与标记不符')
        _check(layer in ('surface', 'sewer'), '未知的点位图层')
        if layer != 'surface' or status == 'removed_on_tracker':
            continue
        _check(re.fullmatch('[1-9][0-9]{0,4}', type_id), '点位分类编号不正确')
        _check(all(re.fullmatch(r'[0-9]{1,4}(?:\.[0-9]{1,8})?', v) for v in (x, y))
               and 0 <= float(x) < 6144 and 0 <= float(y) < 4096, '点位坐标越界')
        code = int(type_id)
        if code in APPROACH:
            item, name = APPROACH[code]
        elif code == 16:
            item, name = 'chest_festive', '节庆宝箱'
        elif code == 124:
            item, name = 'landmark', '地标'
        else:
            item, name = f'sp_{code}', READ_ONLY.get(code, '其他点位')
        points.append(dict(id='SP'+key, x=float(x), y=float(y), item=item, name=name,
                           zone=ZONES.get(zone, '未分类区域'),
                           uncertain=code not in APPROACH or status != 'verified'))
    return points


def _encode(data):
    return json.dumps(data, ensure_ascii=False, allow_nan=False, sort_keys=True,
                      separators=(',', ':')).encode('utf8')


def _provenance(meta):
    return _encode(dict(format=1, source=SOURCE, csv_sha256=CSV_HASH, license_sha256=LICENSE_HASH,
                        points_sha256=POINTS_HASH, map_rev=meta['rev'], sources=sorted(SOURCES)))


def load_points(meta):
    """Only use the audited cache belonging to this active map revision."""
    root = maps.BASE / 'sp_points'
    if not root.exists():
        return []
    _map(meta)
    _check(meta == maps.load_map(), '当前地图已改变，请重新核对')
    _read(root / 'LICENSE', 8192, LICENSE_HASH)
    _read(root / 'provenance.json', 4096, hashlib.sha256(_provenance(meta)).hexdigest())
    points = json.loads(_read(root / 'points.json', 1024**2, POINTS_HASH))
    _landmarks(meta, points)
    return points


def import_points(csv_path):
    """Check both source files and all landmarks before publishing a new local cache."""
    source = Path(csv_path).absolute()
    _check(not source.drive.startswith('\\\\') and source.name == 'markers_merged.csv',
           '请选择本机 markers_merged.csv 和同目录 LICENSE')
    raw = _read(source, 1024**2, CSV_HASH)
    license_text = _read(source.with_name('LICENSE'), 8192, LICENSE_HASH)
    meta = maps.load_map()
    _map(meta)
    points = _parse(raw)
    _landmarks(meta, points)
    payload = _encode(points)
    _check(hashlib.sha256(payload).hexdigest() == POINTS_HASH, '点位归一化结果不符')
    dest = maps.BASE / 'sp_points'
    if not dest.exists():
        with tempfile.TemporaryDirectory(dir=maps.BASE) as tmp:
            stage = Path(tmp) / 'sp_points'
            stage.mkdir()
            (stage / 'points.json').write_bytes(payload)
            (stage / 'LICENSE').write_bytes(license_text)
            (stage / 'provenance.json').write_bytes(_provenance(meta))
            _map(meta)
            stage.rename(dest)
    return load_points(meta)


if __name__ == '__main__':
    parser = argparse.ArgumentParser(description='离线导入已核对的地面点位')
    parser.add_argument('csv', help='本机 markers_merged.csv，须与 LICENSE 同目录')
    try:
        rows = import_points(parser.parse_args().csv)
    except (ValueError, OSError, csv.Error) as exc:
        parser.error(str(exc))
    print(f'已导入 {len(rows)} 个地面点位，其中 {sum(not p["uncertain"] for p in rows)} 个可走近。')
