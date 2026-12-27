"""只认整屏压暗后、画面中央转花下方的网络重连提示。"""
import re

import numpy as np

from src.daily_flow.ocr import read_region_words


class Reconnected(Exception):
    """提示已消失。放弃还没发出的点击，重新读图决定。"""


def is_reconnecting(frame, task):
    if not hasattr(frame, '__array_interface__') or not callable(getattr(task, 'ocr', None)):
        return False
    # 提示出来时整屏压暗，连牌面的白色也只有 80 上下；平时的牌桌最低也有 108。不够暗或没有亮字就不读字。
    if np.percentile(frame[::16, ::16, 1], 97) > 100 or frame[618:666, 841:1079, 1].max() < 120:
        return False
    words = read_region_words(frame, task, 841, 618, 1079, 666)
    # 末尾的省略号会读成冒号，或者读不出来。字要一个不差。
    return re.fullmatch(r'网络重新连接中\W*', ''.join(words)) is not None
