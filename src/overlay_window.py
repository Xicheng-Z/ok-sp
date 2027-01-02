"""日志和打轴提示小窗的位置与恢复。"""


def place_overlay(widget, place: tuple[int, int, int, int]) -> bool:
    """在 Qt 主线程按屏幕物理像素（左、上、右、下）置顶小窗，不抢焦点。

    更新小窗的 rect_now，返回是否因系统隐藏或最小化而重建了画面。
    """
    import win32con
    import win32gui
    from PySide6.QtCore import Qt

    if not widget.isVisible():
        widget.show()
    hwnd = int(widget.winId())
    restored = bool(win32gui.IsIconic(hwnd)) or not win32gui.IsWindowVisible(hwnd)
    if restored:
        # 显示桌面时系统可能把小窗藏起来，Qt 仍认为它可见。
        widget.hide()
        win32gui.ShowWindow(hwnd, win32con.SW_SHOWNOACTIVATE)
        widget.setWindowState(Qt.WindowState.WindowNoState)
        widget.show()
        widget.rect_now = None
    if place != widget.rect_now or win32gui.GetWindowRect(hwnd) != place:
        x, y, right, bottom = place
        flags = win32con.SWP_NOACTIVATE | win32con.SWP_NOOWNERZORDER
        win32gui.SetWindowPos(hwnd, win32con.HWND_TOPMOST, x, y, right - x, bottom - y, flags)
        widget.rect_now = place
    return restored
