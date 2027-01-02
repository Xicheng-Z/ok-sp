"""维护者离线整理普通小箱。python -I tools/chest_data.py <资料根目录> <新文件.json>"""
import argparse
import json
from math import hypot
from pathlib import Path
import sys

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from src.daily_flow.modules.exploration import chest_data
from src.daily_flow.modules.exploration.route import unique_json_pairs


def _tables(root, group, name, count=1):
    paths = sorted(root.glob(f'{group}_*/configs/{name}__*_0.json'))
    if len(paths) != count:
        raise ValueError(f'{name} 应有 {count} 份，请核对资料版本')
    return [json.loads(p.read_text(encoding='utf-8-sig'), object_pairs_hook=unique_json_pairs)['Rows'] for p in paths]


def _check_template(root):
    templates = _tables(root, 12, 'p_collectiontable', 3)
    template = templates[0]['200']
    if not all(rows['200'] == template for rows in templates):
        raise ValueError('小箱模板不一致')
    entries, = _tables(root, 13, 'c_interactingobjectentrytable')
    actors, = _tables(root, 13, 'c_interactingactortypetable')
    types, = _tables(root, 13, 'c_interactingobjecttypetable')
    entry = entries[str(template['UUID'])]
    if ('ChestSmall' not in actors[str(entry['InteractingActorTypeID'])]['TargetActorPath']
            or 'ChestSmall' not in types[str(entry['StateLoaderTypeID'])]['StateLoaderPath']):
        raise ValueError('无法确认普通小箱类型')


def _point(row, client, maps, positions):
    layer = row['ClientBlockID']
    worlds = {(m[layer]['WorldID'], m[layer]['WorldType']) for m in maps}
    if len(worlds) != 1:
        raise ValueError('分区所属世界不一致')
    world, = worlds
    locked = bool(row.get('CollectUnlockType') or row.get('UnlockParam'))
    state = client[str(row['ID'])]['InitialState']
    near = min(hypot(row['PosX'] - x, row['PosY'] - y) for i, x, y in positions if i != row['ID'])
    return dict(id=row['ID'], xyz=[row['PosX'], row['PosY'], row['PosZ']], dir=row['Direction'],
                region=row['BlockID'], layer=layer, world=list(world), locked=locked, state=state,
                near=round(near, 1), candidate=(row['BlockID'] == layer and world == (100, 1) and not locked and state == 0))


def document(points, total):
    """按编号稳定排序。只记录世界位置，裁剪底图的像素原点由实际 MapGrid 决定。"""
    rows = sorted(points, key=lambda row: row['id'])
    counts = dict(small_all=total, small_main=len(rows),
                  main_unlisted=sum(not r['locked'] and r['state'] == 0 for r in rows),
                  candidates=sum(r['candidate'] for r in rows),
                  other_layer=sum(r['region'] != r['layer'] for r in rows))
    doc = dict(format_version=chest_data.FORMAT_VERSION, data_version=chest_data.DATA_VERSION,
               game_version=None, map_id='main', kind='ChestSmall', counts=counts, chests=rows)
    doc['sha256'] = chest_data.checksum(doc)
    return doc


def generate(root):
    _check_template(root)
    objects, = _tables(root, 12, 'p_worldcollectobjtable')
    client, = _tables(root, 12, 'c_worldcollectclientdata')
    constants, = _tables(root, 12, 'c_collectsystemconst')
    regions, = _tables(root, 14, 'c_mapregioninfo_sp')
    maps = _tables(root, 14, 'p_mapdatatable', 4)
    if (len(objects) != 3531 or objects.keys() != client.keys() or constants['1']['ServerUnlockedStateID'] != 0
            or not all(str(r['ID']) == key for key, r in objects.items())):
        raise ValueError('收集物编号、数量或初始状态不符，请核对资料版本')
    positions = [(r['ID'], r['PosX'], r['PosY']) for r in objects.values()]
    small = [r for r in objects.values() if r['TemplateID'] == 200 and r['CollectType'] == 1]
    rows = [_point(r, client, maps, positions) for r in small if r['BlockID'] in regions]
    doc = document(rows, len(small))
    if doc['sha256'] != chest_data.DATA_SHA256:
        raise ValueError(f'与已核对版本不一致，请先检查来源和差异。生成摘要为 {doc["sha256"]}')
    return doc


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('root', type=Path)
    parser.add_argument('output', type=Path)
    args = parser.parse_args()
    try:
        doc = generate(args.root)
        text = json.dumps(doc, ensure_ascii=False, separators=(',', ':'), allow_nan=False)
        with args.output.open('x', encoding='utf-8', newline='\n') as stream:
            stream.write(text + '\n')
    except (OSError, ValueError, KeyError, TypeError, IndexError, OverflowError) as error:
        parser.error(f'整理失败，请核对资料和输出文件（不会覆盖旧文件）。{error}')
    print(doc['counts'], doc['sha256'])


if __name__ == '__main__':
    main()
