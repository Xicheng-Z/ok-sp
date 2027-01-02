"""实时位置图的只读资源入口；仅返回已校验底图、网格与当前资源标识。"""
from dataclasses import dataclass

from src.daily_flow.modules.exploration import resources

DEFAULT_COORD_VERSION = resources.DEFAULT_COORD_VERSION


@dataclass(frozen=True)
class PositionMap:
    resource_id: str
    grid: object
    ground: object


def active_id() -> str | None:
    """只读当前选择，不加载分块、不修改资源库。"""
    return resources.MapResourceManager().active_id()


def load() -> PositionMap:
    """校验大世界资源与定位比例，不开放巡宝、路线或资源修改入口。"""
    data = resources.MapResourceManager().load_active(expected_coord_version=DEFAULT_COORD_VERSION)
    if data.manifest.map_id != 'main' or data.grid.units_per_px != 39.0625:
        raise ValueError('当前地图与大世界定位比例不匹配，请切回内置地图。')
    return PositionMap(data.manifest.resource_id, data.grid, resources.load_resource_ground(data))
