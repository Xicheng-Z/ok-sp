"""玩家最近一次键盘或鼠标输入。只读系统记录，不发送输入。"""
import ctypes


class _LastInput(ctypes.Structure):
    _fields_ = [('cbSize', ctypes.c_uint), ('dwTime', ctypes.c_uint)]


def last_input_tick():
    """最后一次输入的系统时刻（毫秒）。只用来比较前后是否变化。"""
    info = _LastInput(ctypes.sizeof(_LastInput), 0)
    ctypes.windll.user32.GetLastInputInfo(ctypes.byref(info))
    return info.dwTime


def player_idle():
    """距最后一次键盘或鼠标输入的秒数。"""
    return ((ctypes.windll.kernel32.GetTickCount() - last_input_tick()) & 0xffffffff) / 1000
