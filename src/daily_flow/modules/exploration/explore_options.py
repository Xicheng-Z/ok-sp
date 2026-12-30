"""路线页的只读探索设置。列出本机资料中的候选区域，启动时重新验包。"""
from .explore_routes import available_regions

REVIEW = '进度核对码'
ALL = '全部已支持区域'
REGIONS = (ALL, *available_regions())


def availability() -> str:
    regions = available_regions()
    if not regions:
        return '缺少已核实的普通箱短线和站点资料。请安装对应版本的探索资料，当前不能自动巡宝。'
    return '普通箱候选区域：' + '、'.join(regions) + '。仅走当前区域已验证的地面短线，尚不跨区。'
