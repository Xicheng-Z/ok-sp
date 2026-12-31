"""#871 给缺失原目录版本名的本机灰度地图分配独立坐标版本。不会核准任何分区。"""
from dataclasses import replace
from hashlib import sha256
import json

from .resource_schema import DEFAULT_COORD_VERSION, MapResourceManifest

_PREFIX = 'local:survey-'
_VERSION = 'survey-v1-'


def _key(manifest: MapResourceManifest) -> str:
    if (manifest.source != 'local_dev_pack_export' or manifest.license != 'local_personal_use_only'
            or manifest.redistributable):
        raise ValueError('巡宝本机坐标版本仅用于本地导出的个人灰度地图')
    data = manifest.to_dict()
    # 不计人工核验状态。完整清单仍须与站点包的 map_digest 一致。
    geometry = {name: data[name] for name in ('manifest_version', 'map_id', 'floor', 'coord_system', 'grid')}
    geometry['tiles'] = sorted(data['tiles'], key=lambda t: (t['row'], t['col']))
    geometry['regions'] = {rid: sorted(spec.tile_ids) for rid, spec in manifest.regions.items()}
    return sha256(json.dumps(geometry, sort_keys=True, separators=(',', ':')).encode('ascii')).hexdigest()


def survey_manifest(manifest: MapResourceManifest) -> MapResourceManifest:
    """核验者从 #389 校验后的无版本导出包开始。另存新包，保留原包，分区须另行实测。"""
    if manifest.coord_version != 'unknown' or manifest.supported_regions:
        raise ValueError('只接受未标注版本且尚未核准任何分区的本机导出地图')
    key = _key(manifest)
    return replace(manifest, resource_id=_PREFIX + key, coord_version=_VERSION + key)


def load_survey_map(manager, resource_id):
    """通用分支继续要求原坐标版本。本机独立版本还要重算分块与坐标参数的完整摘要。"""
    if not resource_id.startswith(_PREFIX):
        loaded = manager.load_active(expected_coord_version=DEFAULT_COORD_VERSION)
    else:
        key = resource_id[len(_PREFIX):]
        loaded = manager.load_active(expected_coord_version=_VERSION + key)
        if key != _key(loaded.manifest):
            raise ValueError('巡宝地图分块或坐标参数变化，请重新核验')
    if loaded.manifest.resource_id != resource_id:
        raise ValueError('巡宝地图已切换，请重新选择区域')
    return loaded
