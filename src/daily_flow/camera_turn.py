"""Shared, finite hotel camera commands for both Windows input backends."""
import time

from src.resolution import supported_size

# 按住方向键最多跑多少秒
RUN_LIMITS = {('w',): 6., ('w', 'a'): 6., ('w', 'd'): 6., ('a',): 2.5, ('d',): 2.5, ('s',): 1.2}


def check_run(keys, seconds, release_when):
    if not (callable(release_when) and 0 < seconds <= RUN_LIMITS.get(keys, 0)):
        raise RuntimeError('不支持的操作')


def check_view_turn(units, size):
    if type(units) is not int or not 0 < abs(units) <= 20000 or not supported_size(size):
        raise RuntimeError('视角转动量或尺寸不明')


def turn(native, units, guard):
    """转 units 个鼠标单位，右正左负。转多少度只跟单位数有关，和窗口多大无关，所以不按窗口大小缩放。

    大转角拆成几份，每份都从窗口正中出发、不到半个窗口宽，光标就不会出窗口。两份隔得太近会被游戏当成甩鼠标而放大。"""
    middle = native.size[0]//2, native.size[1]//2
    native.move(*middle)
    while units:
        part = max(1-middle[0], min(middle[0]-1, units))
        native.view_turn(part, guard)
        units -= part
        if units:
            time.sleep(.07)
