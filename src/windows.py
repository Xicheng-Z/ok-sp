"""将窗口元数据查询限制在程序路径，不查询命令行。"""
import os
import threading
import time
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

    def __init__(self, capture, hwnd_window=None):
        super().__init__(capture, hwnd_window)
        self.hwnd_window = hwnd_window

    def on_run(self):
        # OK 在入队与执行前均调用。只允许执行线程为新任务打开一次重连机会。
        from ok import og
        if og.executor.is_executor_thread():
            self._fresh_task = True

    def _new_input(self, driver):
        from ok import og
        initial, self._fresh_task = self._fresh_task, False
        if _use_child_backend(getattr(og, 'device_manager', None)):
            raise RuntimeError('子会话模式禁止使用宿主输入。')
        capture = self.capture
        if (initial and not _capture_ready(capture, self.hwnd_window)
                and (capture is None or getattr(og, 'device_manager', None) is not None)):
            capture = ensure_capture()
            self.capture = capture
            self.hwnd_window = getattr(capture, 'hwnd_window', self.hwnd_window)
        return driver(capture, refresh=initial)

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


def unified_config(*, initial_capture=None, start_exe=False):
    """One native OK configuration: host captures plus the optional ChildSession.

    The configured list is not the active mode. OK appends ChildSession once
    when child_session_config is present, so the visible list is exactly WGC,
    ChildSession. The active mode remains OK's
    devices config (_active_capture/_temp or saved capture), never forced here.
    """
    from src.config import child_session_config
    config = game_config()
    config['child_session'] = child_session_config()
    config['windows']['start_exe'] = bool(start_exe)
    if initial_capture:
        config['_ok_initial_capture'] = initial_capture
    return config


def connect_unified():
    """Ordinary no-argument launch: open the same OK window without probing for a game."""
    return unified_config()


def connect_host_only():
    """Explicit --no-child-session: the same direct GUI with host capture choices only."""
    return game_config()


def connect_child_session():
    """Explicit --child-session: same unified window, initially active ChildSession."""
    return unified_config(initial_capture='ChildSession', start_exe=True)


def connect_game(*, diagnostics=False):
    from src.config import build_config, game_window, GAME_CLASS, GAME_TITLE_PATTERN
    from src.estate_live import bind
    hwnd, title, exe, path = game_window(win32_window.find_all_visible_windows(), win32gui.GetClassName)
    if diagnostics:
        return build_config(exe, GAME_CLASS, title, diagnostics=True)
    bind(hwnd, title, path, win32process.GetWindowThreadProcessId(hwnd)[1])
    # bind/identity keeps the real title; framework matching uses anchored pattern.
    config = build_config(exe, GAME_CLASS, GAME_TITLE_PATTERN)
    config['windows'].update(capture_method=['WGC'], interaction=[地产前台键鼠], start_exe=False)
    return config


def game_config(*, diagnostics=False):
    from src.config import build_config, GAME_CLASS, GAME_EXE, GAME_TITLE_RE
    config = build_config(GAME_EXE, GAME_CLASS, GAME_TITLE_RE, diagnostics=diagnostics)
    if not diagnostics:
        config['windows'].update(capture_method=['WGC'], interaction=[地产前台键鼠])
        config.update(game_name='白银之城', start_timeout=120, oksp_start_from_ui=True)
    return config


def _capture_ready(capture, hwnd_window=None):
    from ok.device.capture_methods.windows_graphics import WindowsGraphicsCaptureMethod
    if not isinstance(capture, WindowsGraphicsCaptureMethod):
        return False
    try:
        if not capture.connected():
            return False
        window = getattr(capture, 'hwnd_window', None)
        if window is None or not getattr(window, 'exists', False) or not getattr(window, 'hwnd', 0):
            return False
        if hwnd_window is not None and window is not hwnd_window:
            return False
        hwnd = window.hwnd
        return getattr(capture, 'capture_hwnd', 0) in (0, hwnd)
    except Exception:
        return False


def _find_game():
    from src.config import game_window
    try:
        return game_window(win32_window.find_all_visible_windows(), win32gui.GetClassName)
    except RuntimeError as exc:
        raise RuntimeError('未找到白银之城。请先打开游戏并保持窗口可见，然后重新运行任务。') from exc


def ensure_capture(timeout=6.0):
    """新任务开始前同步确认 WGC 已连上当前游戏窗口。"""
    from ok import og
    dm = getattr(og, 'device_manager', None)
    if dm is None:
        raise RuntimeError('设备管理器尚未就绪，请稍后重新运行任务。')
    hwnd_window = getattr(dm, 'hwnd_window', None)
    capture = getattr(dm, 'capture_method', None)
    if _capture_ready(capture, hwnd_window):
        return capture
    hwnd = _find_game()[0]
    _clear_stale_selected(dm)
    try:
        dm.refresh()
    except Exception:
        pass
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        hwnd_window = getattr(dm, 'hwnd_window', None)
        capture = getattr(dm, 'capture_method', None)
        if (_capture_ready(capture, hwnd_window)
                and getattr(hwnd_window, 'hwnd', 0) == hwnd):
            return capture
        time.sleep(0.05)
    _find_game()
    raise RuntimeError('已找到游戏窗口，但 WGC 截图尚未连接成功。请确认游戏窗口可见且未最小化，然后重新运行任务。')


_auto_lock = threading.Lock()
_auto_timer = None
_auto_last_request = 0.0
_hook_installed = False


def _task_running():
    from ok import og
    executor = getattr(og, 'executor', None)
    controller = getattr(getattr(og, 'app', None), 'start_controller', None)
    if getattr(controller, 'starting', False):
        return True
    if executor is None:
        return False
    return (getattr(executor, 'current_task', None) is not None
            or getattr(executor, 'current_job', None) is not None)


def _clear_stale_selected(dm):
    config = getattr(dm, 'config', None)
    if not (hasattr(config, 'get') and hasattr(config, '__setitem__')):
        return
    hwnd = config.get('selected_hwnd')
    valid_int = isinstance(hwnd, int) and not isinstance(hwnd, bool)
    if hwnd is None or not valid_int or (hwnd and not win32gui.IsWindow(hwnd)):
        config['selected_hwnd'] = 0


def _use_child_backend(dm):
    if getattr(dm, '_ok_switch_failed', False) is True:
        raise RuntimeError('截图方式切换失败，请先重试。')
    uses_child = getattr(dm, 'uses_child_session', None)
    return callable(uses_child) and uses_child() is True

def _maybe_auto_connect():
    from ok import og
    exit_event = getattr(og, 'exit_event', None)
    if exit_event is not None and exit_event.is_set():
        return
    dm = getattr(og, 'device_manager', None)
    if dm is None:
        return
    if _use_child_backend(dm):
        return
    hwnd_window = getattr(dm, 'hwnd_window', None)
    if (hwnd_window is None or not getattr(hwnd_window, 'exists', False)
            or not getattr(hwnd_window, 'hwnd', 0)):
        return
    if _capture_ready(getattr(dm, 'capture_method', None), hwnd_window):
        return
    if _task_running():
        return
    global _auto_last_request
    with _auto_lock:
        now = time.monotonic()
        if now - _auto_last_request < 2.0:
            return
        _auto_last_request = now
    _clear_stale_selected(dm)
    try:
        dm.refresh()
    except Exception:
        pass


def _auto_worker():
    global _auto_timer
    try:
        _maybe_auto_connect()
    except Exception:
        pass
    finally:
        with _auto_lock:
            _auto_timer = None


def _schedule_auto_connect(*_args):
    global _auto_timer
    try:
        from ok import og
        exit_event = getattr(og, 'exit_event', None)
        if exit_event is not None and exit_event.is_set():
            return
        with _auto_lock:
            if _auto_timer is not None:
                return
            timer = threading.Timer(0.25, _auto_worker)
            timer.daemon = True
            _auto_timer = timer
            timer.start()
    except Exception:
        pass


def install_auto_connect():
    """主窗口显示后监听窗口变化，游戏启动时自动刷新并建立 WGC。"""
    global _hook_installed
    if _hook_installed:
        return
    try:
        from ok.core.events import communicate
        communicate.window.connect(_schedule_auto_connect)
        _hook_installed = True
    except Exception:
        return
    try:
        from ok import og
        dm = getattr(og, 'device_manager', None)
        if dm is not None:
            _clear_stale_selected(dm)
    except Exception:
        pass
    _schedule_auto_connect()


def _visible_game():
    from src.config import game_window
    return game_window(win32_window.find_all_visible_windows(), win32gui.GetClassName, allow_missing=True)


def _start_lock():
    from pathlib import Path
    from PySide6.QtCore import QLockFile, QStandardPaths
    path = Path(QStandardPaths.writableLocation(QStandardPaths.StandardLocation.TempLocation))
    lock = QLockFile(str(path / 'ok-sp-taptap-754910.lock'))
    lock.setStaleLockTime(0)
    return lock


def _f10_pressed():
    """F10 是独立于 OK 可配置 Start/Stop 热键的紧急停止。"""
    import win32api
    return bool(win32api.GetAsyncKeyState(0x79) & 0x8000)


def _start_game_device(controller, *, initial_refresh_done=False):
    """OK 开始按钮的 Windows 启动步骤。任何交互任务仍由原控制器排队。"""
    from PySide6.QtCore import QStandardPaths
    from ok import og
    from ok.core.events import communicate
    from src.estate_live import Window, approve_start
    from pynput import keyboard
    from src.game_start import LauncherPlay, native_launcher, request_start
    from src.resolution import supported_size

    manager = og.device_manager
    locked = False
    lock = None
    play = None
    confirmed = None
    previous = None
    stable_since = 0.0
    next_refresh = 0.0
    reason = '未找到游戏窗口。若未自动开始或遇到登录、更新，请在官方启动器继续。'
    deadline = time.monotonic() + controller.start_timeout

    emergency_stop = threading.Event()
    listener = None
    stop_requested = False

    def watch_f10(message, key):
        # 仅记录 F10 按下，松开不清除。跳过 pynput 的键名转换，不拦截系统按键。
        if message in (0x100, 0x104) and key.vkCode == 0x79:
            emergency_stop.set()
        return False

    def cancelled():
        nonlocal stop_requested
        if stop_requested:
            return True
        if controller.exit_event.is_set() or controller._cancelled():
            return True
        if emergency_stop.is_set() or _f10_pressed():
            stop_requested = True
            # 取消整次等待并丢弃排队任务；_cancelled() 负责发出结束启动状态的通知。
            controller.cancel_start()
            controller._cancelled()
            return True
        return False

    def verify_client(match):
        nonlocal confirmed, reason
        if not match:
            return None
        changed = '游戏客户端已变化，已取消本次启动。请确认窗口后重新点击开始。'
        if confirmed and (match[0], match[3]) != (confirmed.hwnd, confirmed.path):
            raise RuntimeError(changed)
        try:
            target = Window.identify(match[0])
        except (RuntimeError, OSError, psutil.Error, pywintypes.error) as exc:
            reason = str(exc)
            return None
        if confirmed and (target.pid, target.started, target.path) != (
                confirmed.pid, confirmed.started, confirmed.path):
            raise RuntimeError(changed)
        if (target.title, target.path) != (match[1], match[3]):
            return None
        # 短暂失联和尺寸变化只重置稳定计时，不解除本次启动的绑定。
        if confirmed is None:
            confirmed = target
        return target

    def dispatch(path, **options):
        if cancelled():
            return False
        os.startfile(str(path), **options)
        controller._oksp_last_launch = time.monotonic()
        return True

    try:
        if cancelled():
            return False
        listener = keyboard.Listener(win32_event_filter=watch_f10)
        listener.start()
        listener.wait()
        original = _visible_game()
        match = original
        if original is None:
            lock = _start_lock()
            locked = lock.tryLock(0)
            if not locked:
                raise RuntimeError('另一个助手正在等待白银之城，未重复启动。')
            match = _visible_game()
            if match is None and not cancelled():
                game_path = manager.config.get('pc_full_path')
                launcher = native_launcher(game_path)
                if launcher and time.monotonic() - getattr(controller, '_oksp_last_play', -999.0) >= 20:
                    play = LauncherPlay(launcher)
                if time.monotonic() - getattr(controller, '_oksp_last_launch', -999.0) < 20:
                    message = '已发送启动请求，正在等待，未重复启动。'
                else:
                    desktop = QStandardPaths.writableLocation(QStandardPaths.StandardLocation.DesktopLocation)
                    message = request_start(
                        desktop, psutil.process_iter(['name']), dispatch,
                        game_path=game_path, open_launcher=lambda path: dispatch(path, cwd=str(path.parent)),
                    )
                if play:
                    message += '会尝试点击前台官方启动器的「开始游戏」，不处理登录或更新。'
                communicate.notification.emit(message, '白银之城启动', False, True, 'start', None, None)

        if match:
            verify_client(match)
        stable_for = .4 if original else controller.window_stable_seconds
        while not cancelled():
            now = time.monotonic()
            if now >= deadline:
                raise RuntimeError(f'等待白银之城超时，未运行任务。{reason}')
            match = _visible_game()
            if not match and play and confirmed is None:
                result = play.poll(lambda: cancelled() or time.monotonic() >= deadline)
                if result in ('invoked', 'uncertain'):
                    controller._oksp_last_play = time.monotonic()
                if result:
                    messages = {
                        'invoked': '已调用官方「开始游戏」，等待游戏窗口。',
                        'uncertain': '无法确认「开始游戏」的回执，未重复点击。请检查官方启动器。',
                        'manual': '不能核验「开始游戏」按钮。请切到官方启动器手动继续。',
                    }
                    communicate.notification.emit(messages[result], '白银之城启动', False, True, 'start', None, None)
            target = verify_client(match)
            if target is None:
                previous = None
            elif not supported_size(target.size):
                reason = f'客户区 {target.size} 尚不受支持，请使用游戏内无黑边的 16:9 窗口。'
                previous = None
            elif target != previous:
                previous, stable_since = target, now
            elif now - stable_since >= stable_for:
                window = getattr(manager, 'hwnd_window', None)
                capture = getattr(manager, 'capture_method', None)
                if (getattr(window, 'hwnd', 0) == target.hwnd
                        and getattr(window, 'pos_valid', False)
                        and _capture_ready(capture, window)):
                    error = controller.check_device_error()
                    if not error and not cancelled() and time.monotonic() < deadline:
                        current_window = getattr(manager, 'hwnd_window', None)
                        if (getattr(current_window, 'hwnd', 0) == target.hwnd
                                and _capture_ready(getattr(manager, 'capture_method', None), current_window)
                                and verify_client(_visible_game()) == target):
                            controller.resize_to_requested_size()
                            if cancelled():
                                return False
                            final_target = verify_client(_visible_game())
                            if final_target is None:
                                raise RuntimeError('调窗后无法确认游戏窗口，请重新点击开始。')
                            if time.monotonic() >= deadline:
                                raise RuntimeError('等待白银之城超时，未运行任务。')
                            if cancelled():
                                return False
                            approve_start(final_target)
                            communicate.starting_emulator.emit(True, None, 0)
                            return True
                    reason = error or '窗口身份已变化，等待再次核验。'
                else:
                    reason = '已找到游戏窗口，等待 WGC。请保持窗口可见且未最小化。'
                    if now >= next_refresh:
                        _clear_stale_selected(manager)
                        manager.do_refresh(True)
                        next_refresh = now + 1.0
            communicate.starting_emulator.emit(False, None, max(0, int(deadline - now)))
            controller.exit_event.wait(min(.25, max(0, deadline - time.monotonic())))
        return False
    except (RuntimeError, ValueError, OSError, psutil.Error, pywintypes.error) as exc:
        if not cancelled():
            controller.cancel_start()
            communicate.starting_emulator.emit(True, str(exc), 0)
        return False
    finally:
        if listener is not None:
            listener.stop()
        if locked:
            lock.unlock()


def install_game_start(app):
    """只为正常 GUI 运行替换此实例的启动步骤，不改 OK 包或诊断入口。"""
    from functools import partial
    if not app or not app.config.get('oksp_start_from_ui'):
        return
    controller = app.start_controller
    if getattr(controller, '_oksp_ui_start', False):
        return
    if app.config.get('child_session'):
        native_start = controller.start_device

        def start_device(initial_refresh_done=False):
            from ok import og
            if _use_child_backend(og.device_manager):
                return native_start(initial_refresh_done=initial_refresh_done)
            return _start_game_device(controller, initial_refresh_done=initial_refresh_done)

        controller.start_device = start_device
    else:
        controller.start_device = partial(_start_game_device, controller)
    controller.start_exe = True  # 保留 OK 的等待/排队分支，不启用原生直接启动 EXE。
    controller._oksp_ui_start = True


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
        from src.game_start import request_start

        start = QPushButton('启动游戏（TapTap）')
        start.setAutoDefault(False)
        row.addWidget(start)
        timer = QTimer(dialog)
        elapsed = QElapsedTimer()
        lock = _start_lock()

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
