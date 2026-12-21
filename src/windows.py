"""将窗口元数据查询限制在程序路径，不查询命令行。"""
import os
import psutil
import win32process
import win32gui
import pywintypes
from src.wgc_compat import install as install_wgc_compat

install_wgc_compat()

from ok import DoNothingInteraction
from ok.util import win32_window


def image_path(hwnd):
    try:
        pid = win32process.GetWindowThreadProcessId(hwnd)[1]
        path = psutil.Process(pid).exe()
        return os.path.basename(path), path, ''
    except (psutil.Error, OSError, ValueError, pywintypes.error):
        return '', '', ''


class 只读(DoNothingInteraction):
    def __init__(self, capture, hwnd_window):
        # Windows 设备管理器额外传入窗口，原生空交互只需要截图对象。
        super().__init__(capture)


def ensure_host_binding(capture, *, fresh=True):
    """Delayed foreground bind for host capture only; refuses ChildSession/other captures."""
    from src.estate_live import Window, _selected, bind
    from src.config import game_window
    from ok.device.capture_methods.child_session import ChildSessionCaptureMethod
    if capture is None or isinstance(capture, ChildSessionCaptureMethod):
        raise RuntimeError('当前不是前台截图方式，未发送前台输入。')
    if fresh or _selected is None:
        hwnd, title, exe, path = game_window(win32_window.find_all_visible_windows(), win32gui.GetClassName)
        pid = win32process.GetWindowThreadProcessId(hwnd)[1]
        bind(hwnd, title, path, pid)
        import src.estate_live as _live_module
        if _live_module._selected is None:
            raise RuntimeError('游戏尚未绑定，未发送输入')
        selected_hwnd = _live_module._selected.hwnd
    else:
        selected_hwnd = _selected.hwnd
    window = getattr(capture, 'hwnd_window', None)
    if window is None or getattr(window, 'hwnd', 0) != selected_hwnd:
        raise RuntimeError('当前截图方式尚未连接到已绑定的游戏窗口，未发送输入')


class 地产前台键鼠(只读):
    _fresh_task = False

    def on_run(self):
        # OK 在入队与执行前均调用。只允许执行线程为新任务打开一次重连机会。
        from ok import og
        if og.executor.is_executor_thread():
            self._fresh_task = True

    def _new_input(self, driver):
        # ensure_host_binding below is defined in this module.
        initial, self._fresh_task = self._fresh_task, False
        # Delayed host binding: only active host input binds a visible game window.
        ensure_host_binding(self.capture, fresh=initial)
        return driver(self.capture, refresh=initial)

    def foreground_input(self):
        from src.estate_live import LiveInput
        return self._new_input(LiveInput)

    def estate_input(self):
        from src.estate_input import EstateInput
        return self._new_input(EstateInput)


# OK DeviceManager.available_capture_methods() always appends ChildSession
# once when child_session_config is present. Listing 'ChildSession' here as
# well duplicates that UI option. A falsy placeholder keeps the configured
# host capture list empty without making OK fall back to its 'windows' host
# capture entry; upstream filters falsy items before appending ChildSession.
CHILD_SESSION_CAPTURE_CONFIG = ['']


def prepare_desktop():
    # 与 OK 初始化时采用相同的物理像素坐标，避免绑定后客户区尺寸变化。
    import ctypes
    ctypes.windll.shcore.SetProcessDpiAwareness(2)


def focus_game(hwnd):
    import ctypes
    from contextlib import ExitStack

    import win32con
    import time

    if win32gui.IsIconic(hwnd):
        win32gui.ShowWindow(hwnd, win32con.SW_RESTORE)
    foreground = win32gui.GetForegroundWindow()
    if foreground == hwnd:
        return
    current = ctypes.windll.kernel32.GetCurrentThreadId()
    attach = ctypes.windll.user32.AttachThreadInput
    targets = {win32process.GetWindowThreadProcessId(window)[0]
               for window in (hwnd, foreground) if window}
    with ExitStack() as cleanup:
        for thread in targets - {current}:
            if attach(current, thread, True):
                cleanup.callback(attach, current, thread, False)
        try:
            win32gui.BringWindowToTop(hwnd)
            win32gui.SetForegroundWindow(hwnd)
        except pywintypes.error:
            if win32gui.GetForegroundWindow() != hwnd:
                raise
    time.sleep(.1)
    if win32gui.GetForegroundWindow() != hwnd:
        raise RuntimeError('游戏未保持前台，已停止输入')


def configure(config):
    if config.get('child_session'):
        from src.child_session_runtime import install as install_child_session
        install_child_session()
    win32_window.get_exe_by_hwnd = image_path
    config['windows'].setdefault('interaction', [只读])


def unified_config(*, initial_capture=None, start_exe=True):
    """One native OK configuration: host captures plus the optional ChildSession.

    The configured list is not the active mode. OK appends ChildSession once
    when child_session_config is present, so the visible list is exactly WGC,
    BitBlt_RenderFull, BitBlt, ChildSession. The active mode remains OK's
    devices config (_active_capture/_temp or saved capture), never forced here.
    """
    from src.config import build_config, child_session_config, GAME_CLASS, GAME_EXE, GAME_TITLE_PATTERN
    config = build_config(GAME_EXE, GAME_CLASS, GAME_TITLE_PATTERN, child_session=child_session_config())
    config['windows'].update(
        capture_method=['WGC', 'BitBlt_RenderFull', 'BitBlt'],
        interaction=[地产前台键鼠],
        start_exe=bool(start_exe),
    )
    if initial_capture:
        config['_ok_initial_capture'] = initial_capture
    return config


def connect_unified():
    """Ordinary no-argument launch: open the same OK window without probing for a game."""
    return unified_config()


def connect_host_only():
    """Explicit --no-child-session: the same direct GUI with host capture choices only."""
    from src.config import build_config, GAME_CLASS, GAME_EXE, GAME_TITLE_PATTERN
    # Build directly with the host interaction; never enumerate/bind a game window at launch.
    cfg = build_config(GAME_EXE, GAME_CLASS, GAME_TITLE_PATTERN)
    cfg['windows'].update(capture_method=['WGC', 'BitBlt_RenderFull', 'BitBlt'], interaction=[地产前台键鼠])
    return cfg


def connect_child_session():
    """Explicit --child-session: same unified window, initially active ChildSession."""
    return unified_config(initial_capture='ChildSession')


def connect_game(*, diagnostics=False):
    from src.config import build_config, game_window, GAME_CLASS, GAME_TITLE_PATTERN
    from src.estate_live import bind
    hwnd, title, exe, path = game_window(win32_window.find_all_visible_windows(), win32gui.GetClassName)
    if diagnostics:
        return build_config(exe, GAME_CLASS, title, diagnostics=True)
    bind(hwnd, title, path, win32process.GetWindowThreadProcessId(hwnd)[1])
    # bind/identity keeps the real title; framework matching uses anchored pattern.
    config = build_config(exe, GAME_CLASS, GAME_TITLE_PATTERN)
    config['windows'].update(capture_method=['WGC'], interaction=[地产前台键鼠])
    return config


def choose(tools=False, allow_child_session=True):
    from PySide6.QtCore import QTimer
    from PySide6.QtGui import QIcon
    from PySide6.QtWidgets import QApplication, QDialog, QHBoxLayout, QLabel, QPushButton, QVBoxLayout
    app = QApplication.instance()
    owns_app = app is None
    if owns_app:
        app = QApplication([])
        app.setWindowIcon(QIcon('assets/ok-sp.ico'))
    errors = (ValueError, RuntimeError, OSError, psutil.Error, pywintypes.error)
    message = '离线工具和独立测试窗口不会操作游戏。'
    game_detected = False
    if not tools:
        # Detection is read-only and does not bind the host game yet. The
        # foreground connection rechecks the live window only when clicked.
        try:
            from src.config import game_window
            game_window(win32_window.find_all_visible_windows(), win32gui.GetClassName)
        except errors as exc:
            message = str(exc)
        else:
            game_detected = True
            message = '已检测到游戏窗口。点击「连接前台游戏」会重新验证窗口；也可点击「子会话启动」或关闭窗口取消。'

    dialog = QDialog()
    dialog.setWindowTitle('ok-sp助手 · 本地工具' if tools else 'ok-sp助手 · 等待游戏窗口')
    layout = QVBoxLayout(dialog)
    layout.setContentsMargins(24, 20, 24, 20)
    status = QLabel(message)
    status.setMinimumWidth(440)
    status.setWordWrap(True)
    layout.addWidget(status)
    row = QHBoxLayout()
    layout.addLayout(row)
    result = None
    accepted = False

    def run(factory):
        nonlocal result, accepted
        if accepted:
            return
        try:
            candidate = factory()
        except errors as exc:
            status.setText(str(exc))
            return
        if candidate is None:
            status.setText('未取得启动配置，未启动。')
            return
        accepted = True
        result = candidate
        dialog.accept()

    def show_offline():
        from src.offline import OfflineDialog
        viewer = OfflineDialog(dialog)
        viewer.exec()
        viewer.deleteLater()

    after_check = []

    def show_check():
        # 只读自检；模态期间等待窗口暂停轮询连接（见 poll），关闭后重新计算等待时限。
        from src.connection_check import show_dialog
        check = show_dialog(dialog)
        check.exec()
        check.deleteLater()
        for hook in after_check:
            hook()

    from src.estate_local import launch
    check = QPushButton('连接自检（只读）')
    check.setAutoDefault(False)
    check.clicked.connect(show_check)
    row.addWidget(check)
    if tools:
        diagnostics = QPushButton('窗口诊断（只读）')
        diagnostics.clicked.connect(lambda: run(lambda: connect_game(diagnostics=True)))
        row.addWidget(diagnostics)
    for label, action in [('离线截图…', show_offline), ('自动地产 · 独立窗口', lambda: run(launch))]:
        button = QPushButton(label)
        button.clicked.connect(action)
        row.addWidget(button)
    if not tools and allow_child_session:
        child_session = QPushButton('子会话启动')
        child_session.setAutoDefault(False)
        child_session.setToolTip('不依赖宿主游戏窗口，直接以 Child Session 模式启动 ok-sp')
        child_session.clicked.connect(lambda: run(connect_child_session))
        row.addWidget(child_session)
    cleanup = None
    if not tools:
        from PySide6.QtCore import QElapsedTimer, QLockFile, QStandardPaths, QUrl
        from PySide6.QtGui import QDesktopServices
        from pathlib import Path
        from src.game_start import request_start

        start = QPushButton('启动游戏（TapTap）')
        start.setAutoDefault(False)
        row.addWidget(start)
        timer = QTimer(dialog)
        elapsed = QElapsedTimer()
        lock = QLockFile(str(Path(QStandardPaths.writableLocation(
            QStandardPaths.StandardLocation.TempLocation)) / 'ok-sp-taptap-754910.lock'))
        lock.setStaleLockTime(0)

        def release_lock():
            if lock.isLocked():
                lock.unlock()

        def poll():
            if accepted or app.activeModalWidget() not in (dialog, None):
                return
            if elapsed.elapsed() >= 120000:
                timer.stop()
                release_lock()
                status.setText('等待游戏窗口超时，未重复启动。请先完成登录或更新，再点「重试连接」。')
                return
            try:
                config = connect_game()
            except errors:
                return
            timer.stop()
            run(lambda: config)

        def start_game():
            if accepted or not start.isEnabled():
                return
            start.setEnabled(False)
            acquired = False
            try:
                if not lock.tryLock(0):
                    raise RuntimeError('已有助手正在等待游戏或无法取得启动锁，请手动连接。')
                acquired = True
                message = request_start(
                    QStandardPaths.writableLocation(QStandardPaths.StandardLocation.DesktopLocation),
                    psutil.process_iter(['name']),
                    lambda url: QDesktopServices.openUrl(QUrl(url)))
            except errors as exc:
                if acquired:
                    release_lock()
                status.setText(str(exc))
                return
            status.setText(message + '正在等待窗口。登录、验证码和更新请手动完成。')
            elapsed.start()
            timer.start(1500)

        timer.timeout.connect(poll)
        after_check.append(lambda: elapsed.restart() if timer.isActive() else None)
        start.clicked.connect(start_game)

        def finish_wait():
            timer.stop()
            release_lock()

        dialog.finished.connect(finish_wait)
        cleanup = finish_wait
        foreground = QPushButton('连接前台游戏' if game_detected else '重试连接')
        foreground.setToolTip('点击时重新验证游戏窗口，使用前台 WGC 方式连接' if game_detected else '重新查找并验证游戏窗口')
        foreground.clicked.connect(lambda: run(connect_game))
        foreground.setDefault(True)
        row.addWidget(foreground)
    try:
        dialog.exec()
    finally:
        if cleanup is not None:
            cleanup()
        if owns_app:
            app.shutdown()
    return result
