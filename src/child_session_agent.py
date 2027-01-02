"""Project wrapper around ok-script 3.0.26 child-session agent.

Runs inside the Windows child session in place of ok/child_session/agent.py.
The upstream capture, protocol, launcher helpers and pynput backend stay intact.
This wrapper only adds strict input preflight, held-key ownership, release on
input error, a read-only ok_probe command used by the host driver, exact game-title
matching, and a stricter replacement for the upstream startup-app cleanup
(child_session_guard).
"""
from __future__ import annotations

import ctypes
import os
import queue
import re
import subprocess
import sys
import threading
import time
from contextlib import ExitStack, suppress

# Host imports this as src.child_session_agent; the child also executes it by path.
if __package__:
    from .launcher_readonly import (
        LAUNCHER_EXES, LAUNCHER_TITLE,
        launcher_edition as _launcher_edition,
        launcher_edition_conflict as _launcher_edition_conflict,
        launcher_button_status as _launcher_button_status,
        launcher_button_center as _launcher_button_center,
    )
else:
    # 便携版隔离 Python 不自动搜索脚本目录。只在导入同目录的只读模块时临时加入它。
    sys.path.insert(0, os.path.dirname(os.path.realpath(__file__)))
    try:
        from launcher_readonly import (
            LAUNCHER_EXES, LAUNCHER_TITLE,
            launcher_edition as _launcher_edition,
            launcher_edition_conflict as _launcher_edition_conflict,
            launcher_button_status as _launcher_button_status,
            launcher_button_center as _launcher_button_center,
        )
    finally:
        sys.path.pop(0)

_SCRIPT = os.path.realpath(os.path.abspath(__file__))
_PATCHED = False
F10_VK = 0x79
LAUNCHER_CLASS = "Qt693QWindowOwnDCIcon"
LAUNCHER_START_LABELS = {"开始游戏", "start game"}
# 与 src.config.GAME_TITLE_RE 相同；agent 不导入 src.config（会加载宿主的识图依赖）。
GAME_TITLE_RE = re.compile(r"^\s*SilverPalace\s*\Z")


def _boot_log(message):
    """Log wrapper-only startup failures next to the project state directory."""
    try:
        project = _project_from_argv(list(sys.argv[1:])) or os.path.abspath(os.getcwd())
        from src.child_session_paths import state_dir
        folder = state_dir(project)
        os.makedirs(folder, exist_ok=True)
        with open(os.path.join(folder, "agent-boot.log"), "a", encoding="utf-8") as handle:
            handle.write(time.strftime("%Y-%m-%d %H:%M:%S ")
                         + f"pid={os.getpid()} " + str(message) + "\n")
    except Exception:
        pass
_VK_LIST = (
    0x01, 0x02, 0x04, 0x05, 0x06,
    0x10, 0x11, 0x12, 0x1B, 0x20,
    0x31, 0x32, 0x33, 0x34,
    0x41, 0x44, 0x45, 0x46, 0x4D, 0x51, 0x53, 0x56, 0x57,
    0x5B, 0x5C, 0x71, 0x79, 0xA0, 0xA1,
)


def _init_sta_apartment():
    """Match ok.rotypes.roapi's STA model on the dedicated WGC worker thread."""
    try:
        combase = ctypes.WinDLL("combase")
        hr = combase.RoInitialize(0)  # RO_INIT_SINGLETHREADED
        if hr in (0, 1):
            return lambda: combase.RoUninitialize()
    except Exception:
        pass
    return lambda: None


_DPI_UNAWARE = 0
_DPI_SYSTEM_AWARE = 1
_DPI_PER_MONITOR_AWARE = 2
_DPI_STATE_OK = "ok"
_DPI_STATE_INCOMPATIBLE = "incompatible"
_DPI_STATE_UNKNOWN = "unknown"
_DPI_COORDINATE_COMMANDS = frozenset({"click", "mouse_down", "move", "scroll", "swipe"})
_DPI_REASON = "DPI 坐标单位未确认：进程或当前线程不是逐显示器感知，或 DPI 状态不可读"


class _DpiUnitsUnconfirmed(RuntimeError):
    """Win32 客户区/光标与 WGC 画面无法证明使用同一套物理像素。"""


def _dpi_process_awareness():
    """Return 0 unaware / 1 system / 2 per-monitor for the process, or None if unreadable."""
    if os.name != "nt":
        return None
    try:
        get = ctypes.windll.shcore.GetProcessDpiAwareness
        get.argtypes = [ctypes.c_void_p, ctypes.POINTER(ctypes.c_int)]
        get.restype = ctypes.c_long
        value = ctypes.c_int(-1)
        if get(None, ctypes.byref(value)) != 0:
            return None
        return value.value if value.value in (0, 1, 2) else None
    except Exception:
        return None


def _dpi_thread_awareness():
    """Return the calling thread's effective awareness, or None if unreadable.

    GetThreadDpiAwarenessContext is per-thread: a worker can carry a different
    context from the thread that started it. Both per-monitor v1 and v2 report 2,
    and both return/accept physical pixels.
    """
    if os.name != "nt":
        return None
    try:
        user32 = ctypes.windll.user32
        get_context = user32.GetThreadDpiAwarenessContext
        get_context.argtypes = []
        get_context.restype = ctypes.c_void_p
        context = get_context()
        if not context:
            return None
        get_awareness = user32.GetAwarenessFromDpiAwarenessContext
        get_awareness.argtypes = [ctypes.c_void_p]
        get_awareness.restype = ctypes.c_int
        value = int(get_awareness(context))
        return value if value in (0, 1, 2) else None
    except Exception:
        return None


def _dpi_state():
    """Read the effective DPI mode of the process and the calling thread.

    Per-monitor modes return physical pixels from GetClientRect, ClientToScreen,
    SetCursorPos and SendInput and match WGC's physical frames. Unaware/system-aware
    threads get virtualized/logical coordinates instead. Never guess: unreadable is
    reported as unknown and callers treat it like a mismatch.
    """
    process = _dpi_process_awareness()
    thread = _dpi_thread_awareness()
    ok = process == _DPI_PER_MONITOR_AWARE and thread == _DPI_PER_MONITOR_AWARE
    if ok:
        state = _DPI_STATE_OK
    elif process is None or thread is None:
        state = _DPI_STATE_UNKNOWN
    else:
        state = _DPI_STATE_INCOMPATIBLE
    return {"ok": ok, "state": state, "process": process, "thread": thread}


def _dpi_label(value):
    return {0: "unaware", 1: "system-aware", 2: "per-monitor-aware"}.get(value, "unreadable")


def _dpi_summary(state):
    return (f"dpi={state['state']} process={_dpi_label(state['process'])} "
            f"thread={_dpi_label(state['thread'])}")


def _dpi_refusal(state):
    return f"{_DPI_REASON}（{_dpi_summary(state)}）"


class _WgcCaptureWorker:
    """Keep every WGC/WinRT/D3D2 lifecycle call on one persistent STA thread.

    UWP/WinRT activation and D3D device lifetime are thread-affine. Creating and
    destroying WGC from short-lived socket handler threads can disconnect COM
    objects and kill the agent process when the first frame is requested.
    """

    def __init__(self, agent, capture_factory=None):
        self._agent = agent
        self._capture_factory = capture_factory
        self._queue = queue.Queue()
        self._lock = threading.Lock()
        self._thread = None
        self._closed = False
        self._capture = None
        self._capture_hwnd = 0

    def _ensure_started(self):
        with self._lock:
            if self._closed:
                return
            if self._thread is None or not self._thread.is_alive():
                self._thread = threading.Thread(target=self._run, name="OkSpChildWgcWorker", daemon=True)
                self._thread.start()

    def _close_capture(self):
        capture, self._capture = self._capture, None
        self._capture_hwnd = 0
        if capture is not None:
            try:
                capture.close()
            except Exception:
                pass

    def _capture_once(self):
        dpi = _dpi_state()
        if not dpi["ok"]:
            # WGC frames are physical pixels. If this worker's Win32 view is logical,
            # crop offsets and client sizes no longer describe the same image.
            self._close_capture()
            self._agent._ok_stop_latch = True
            self._agent._ok_stop_reason = "dpi"
            raise _DpiUnitsUnconfirmed(_dpi_refusal(dpi))
        hwnd = self._agent.window.hwnd
        if not hwnd:
            self._close_capture()
            return None
        if self._capture is None or self._capture_hwnd != hwnd:
            self._close_capture()
            if self._capture_factory is not None:
                self._capture = self._capture_factory(self._agent.window)
            else:
                from ok.device.capture_methods.windows_graphics import WindowsGraphicsCaptureMethod
                self._capture = WindowsGraphicsCaptureMethod(self._agent.window)
            self._capture_hwnd = hwnd
        return self._capture.do_get_frame_wait(2)

    def _run(self):
        uninit = _init_sta_apartment()
        try:
            while True:
                op, reply_q = self._queue.get()
                if op == "close":
                    self._close_capture()
                    reply_q.put((None, None))
                    return
                try:
                    frame = self._capture_once()
                    reply_q.put((frame, None))
                except _DpiUnitsUnconfirmed as refused:
                    # A DPI mismatch cannot be cured by rebuilding the capture; do not retry.
                    reply_q.put((None, refused))
                except Exception as first:
                    self._agent.log(f"wgc capture reset after {first!r}")
                    self._close_capture()
                    try:
                        frame = self._capture_once()
                        reply_q.put((frame, None))
                    except Exception as second:
                        reply_q.put((None, second))
        finally:
            self._close_capture()
            try:
                uninit()
            except Exception:
                pass

    def capture_frame(self):
        self._ensure_started()
        if self._closed:
            return None
        reply_q = queue.Queue(maxsize=1)
        self._queue.put(("frame", reply_q))
        frame, error = reply_q.get(timeout=15.0)
        if error is not None:
            raise error
        return frame

    def close(self):
        with self._lock:
            if self._closed:
                return
            self._closed = True
            thread = self._thread
        if thread is not None and thread.is_alive():
            reply_q = queue.Queue(maxsize=1)
            self._queue.put(("close", reply_q))
            try:
                reply_q.get(timeout=6.0)
            except Exception:
                pass
            thread.join(timeout=2.0)


def _bootstrap(project_dir):
    if sys.stdout is None or sys.stderr is None:
        devnull = open(os.devnull, "w", encoding="utf-8")
        sys.stdout = sys.stdout or devnull
        sys.stderr = sys.stderr or devnull
    here = os.path.dirname(_SCRIPT)
    sys.path[:] = [p for p in sys.path if os.path.abspath(p or os.curdir) != here]
    if project_dir:
        if project_dir not in sys.path:
            sys.path.insert(0, project_dir)
        os.chdir(project_dir)


def _project_from_argv(argv):
    for index, value in enumerate(argv):
        if value == "--project" and index + 1 < len(argv):
            return os.path.abspath(argv[index + 1])
        if value.startswith("--project="):
            return os.path.abspath(value.split("=", 1)[1])
    return None


def _send_relative_mouse_input(dx, dy):
    from pynput._util.win32 import INPUT, MOUSEINPUT, INPUT_union, SendInput
    inp = INPUT(type=INPUT.MOUSE, value=INPUT_union(
        mi=MOUSEINPUT(dx=int(dx), dy=int(dy), mouseData=0, dwFlags=MOUSEINPUT.MOVE)))
    if SendInput(1, ctypes.byref(inp), ctypes.sizeof(INPUT)) != 1:
        raise OSError("relative mouse SendInput failed")


def _root_window(hwnd):
    import win32con
    import win32gui
    if not hwnd:
        return 0
    try:
        return int(win32gui.GetAncestor(hwnd, win32con.GA_ROOT) or hwnd)
    except Exception:
        return int(hwnd)


def _pressed_vks():
    import win32api
    return {vk for vk in _VK_LIST if int(win32api.GetAsyncKeyState(vk)) & 0x8000}


def _vks_for(agent, key):
    """Virtual keys Windows reports while pynput holds this key name."""
    name = str(key).lower() if isinstance(key, str) else ""
    aliases = {"shift": {16, 160}, "lshift": {16, 160}, "ctrl": {17, 162},
               "alt": {18, 164}, "space": {32}, "esc": {27}, "f": {70},
               "q": {81}, "e": {69}, "w": {87}, "a": {65}, "d": {68}, "s": {83},
               "f2": {113}, "left": {37}, "right": {39}, "up": {38}, "down": {40}}
    if name in aliases:
        return set(aliases[name])
    if len(name) == 1 and (name.isalpha() or name in "1234"):
        return {ord(name.upper())}
    try:
        ref = agent.input._key(key)
        vk = getattr(getattr(ref, "value", ref), "vk", None)
        return {int(vk)} if vk is not None else set()
    except Exception:
        return set()


_AIM_LOCK = threading.Lock()


def _aim_watch(agent, enabled):
    """原始输入注册属于整个进程，旧监听退出后才能安装下一次监听。"""
    with _AIM_LOCK:
        player = getattr(agent, '_ok_aim_player', None)
        if enabled and player is None:
            from src.daily_flow.player_input import PlayerInput
            agent._ok_aim_player = PlayerInput().__enter__()
        elif not enabled and player is not None:
            try:
                player.__exit__(None, None, None)
                player.listener.join(2)
                if player.listener.is_alive():
                    raise TimeoutError('aim listener still active')
            except Exception:
                agent._ok_stop_latch = True
                raise
            # 最后一次探测和监听线程退出之间仍可能收到真实输入。
            if player.touched:
                agent._ok_stop_latch = True
            agent._ok_aim_player = None
        return {'ok': True, 'aim_watched': getattr(agent, '_ok_aim_player', None) is not None,
                'safety_stop': bool(getattr(agent, '_ok_stop_latch', False))}


def _aim_taken(agent):
    player = getattr(agent, '_ok_aim_player', None)
    return player is not None and player.touched


def _manual_pressed(agent, extra=()):
    if _aim_taken(agent):
        return True
    return _pressed_vks() - set(getattr(agent, "_ok_owned_vk", set())) - set(extra)


def _latch_if_unsafe(agent, result, *, sizing=False, dpi_ok=True):
    down = set(result.get("down") or [])
    result['aim_watched'] = getattr(agent, '_ok_aim_player', None) is not None
    manual = _aim_taken(agent) or (sizing and bool(down))
    dpi_blocked = not dpi_ok
    # 刚启动时启动器可能还在前面。调窗探测不发送输入，也不能清除已有停止记录。
    lost_focus = not result.get("exists") or not result.get("foreground")
    if F10_VK in down or manual or dpi_blocked or (not sizing and lost_focus):
        if not getattr(agent, '_ok_stop_latch', False):
            agent._ok_stop_reason = ('F10' if F10_VK in down else 'manual' if manual else
                                     'dpi' if dpi_blocked else
                                     'missing' if not result.get('exists') else 'focus')
        agent._ok_stop_latch = True
    result["safety_stop"] = bool(getattr(agent, "_ok_stop_latch", False))
    result['stop_reason'] = getattr(agent, '_ok_stop_reason', None) if result['safety_stop'] else None


def _agent_probe(agent, req, *, sizing=False):
    """Read-only session state; never activates a window or sends input."""
    import psutil
    import win32api
    import win32gui
    import win32process
    hwnd = int(agent.window.hwnd or 0)
    dpi = _dpi_state()
    result = {"agent_pid": os.getpid(), "session": int(agent.session), "window_binding": True, "loading_probe": True,
              "elevated": bool(agent.elevated), "exists": False, "hwnd": hwnd,
              "title": "", "width": 0, "height": 0, "visible": False, "iconic": False,
              "foreground": False, "foreground_hwnd": int(win32gui.GetForegroundWindow() or 0),
              "match_count": 0, "match_hwnds": [], "target_matches_spec": False,
              "game_class": "", "game_pid": 0, "game_exe": "", "game_age": None, "cursor": None,
              "cursor_client": None, "cursor_inside": False, "cursor_on_game": False,
              "point_clear": False, "cursor_at_point": False, "down": [],
              "watched": list(_VK_LIST),  # 会查哪些键有没有被玩家按着
              "stopped_before": bool(getattr(agent, "_ok_stop_latch", False)),  # 不含这次核验自己触发的
              "dpi": dpi}
    for vk in _VK_LIST:
        try:
            if int(win32api.GetAsyncKeyState(vk)) & 0x8000:
                result["down"].append(vk)
        except Exception:
            # Unknown key state is reported as down so the host stops.
            result["down"].append(vk)
    try:
        cursor = win32gui.GetCursorPos()
        result["cursor"] = [int(cursor[0]), int(cursor[1])]
    except Exception:
        result["cursor"] = None
    try:
        matches = []
        hwnds = []
        win32gui.EnumWindows(lambda h, _: hwnds.append(h), None)
        for candidate in hwnds:
            if agent.window._matches(candidate):
                matches.append(int(candidate))
        result["match_count"] = len(matches)
        result["match_hwnds"] = matches
        result["target_matches_spec"] = bool(hwnd and hwnd in matches)
    except Exception:
        result["match_count"] = -1
    try:
        if not hwnd or not win32gui.IsWindow(hwnd):
            _latch_if_unsafe(agent, result, sizing=sizing, dpi_ok=dpi["ok"])
            return result
        visible = bool(win32gui.IsWindowVisible(hwnd))
        iconic = bool(win32gui.IsIconic(hwnd))
        left, top, right, bottom = win32gui.GetClientRect(hwnd)
        width, height = int(right - left), int(bottom - top)
        _, game_pid = win32process.GetWindowThreadProcessId(hwnd)
        try:
            game_path = psutil.Process(game_pid).exe()
            game_exe = os.path.basename(game_path)
            if os.path.isabs(game_path):
                result["game_path"] = game_path
        except Exception:
            game_exe = ""
        try:
            result["game_age"] = int(time.time() - psutil.Process(game_pid).create_time())
        except Exception:
            pass  # 只用来判断是否刚启动
        result.update({"exists": bool(visible and not iconic and width > 0 and height > 0),
                       "visible": visible, "iconic": iconic,
                       "title": win32gui.GetWindowText(hwnd) or "",
                       "width": width, "height": height, "game_pid": int(game_pid),
                       "game_exe": game_exe, "game_class": win32gui.GetClassName(hwnd) or "",
                       "foreground": int(win32gui.GetForegroundWindow() or 0) == hwnd})
        cursor = result.get("cursor")
        if cursor is not None:
            cx, cy = win32gui.ScreenToClient(hwnd, tuple(cursor))
            result["cursor_client"] = [int(cx), int(cy)]
            inside = bool(visible and not iconic and 0 <= cx < width and 0 <= cy < height)
            result["cursor_inside"] = inside
            result["cursor_window"] = int(win32gui.WindowFromPoint(tuple(cursor)) or 0)
            result["cursor_on_game"] = bool(inside and _root_window(result["cursor_window"]) == hwnd)
        if req.get("x") is not None and req.get("y") is not None:
            x, y = int(req["x"]), int(req["y"])
            destination = tuple(win32gui.ClientToScreen(hwnd, (x, y)))
            under = int(win32gui.WindowFromPoint(destination) or 0)
            result["point_clear"] = bool(visible and not iconic and _root_window(under) == hwnd)
            result["cursor_at_point"] = bool(cursor is not None and tuple(cursor) == destination)
    except Exception as exc:
        result["exists"] = False
        result["error"] = f"probe failed: {exc}"
    if req.get('loading') and result['exists'] and not result['foreground']:
        front = result['foreground_hwnd']
        result['launcher_in_front'] = bool(front and any(
            item[0] == front for item in _visible_launcher_entries(win32gui)))
    _latch_if_unsafe(agent, result, sizing=sizing, dpi_ok=dpi["ok"])
    return result


def _visible_launcher_entries(win32gui=None, win32process=None, psutil_module=None):
    """Return every visible official launcher window with verified full exe path.

    Each item is (hwnd, exe_basename_lower, title, exe_path). Unverifiable
    candidates are returned as (0, "", "", "") sentinels so callers refuse
    ambiguous or degraded state rather than guessing.
    """
    if win32gui is None:
        import win32gui
    if win32process is None:
        import win32process
    if psutil_module is None:
        import psutil as psutil_module
    launchers = []

    def collect(hwnd, _):
        try:
            if not win32gui.IsWindowVisible(hwnd):
                return
            if win32gui.GetClassName(hwnd) != LAUNCHER_CLASS:
                return
            title = win32gui.GetWindowText(hwnd) or ""
            if LAUNCHER_TITLE not in title:
                return
        except Exception:
            # Window identity could not be read at all; it might be a second
            # launcher, so report a sentinel instead of silently skipping it.
            launchers.append((0, "", "", ""))
            return
        try:
            _, pid = win32process.GetWindowThreadProcessId(hwnd)
            exe_path = str(psutil_module.Process(pid).exe() or "")
            exe = exe_path.replace("\\", "/").rsplit("/", 1)[-1].casefold()
            if not exe:
                launchers.append((0, "", "", ""))
                return
        except Exception:
            # A matching window whose executable cannot be verified must also
            # make the target ambiguous; never fall through to another window.
            launchers.append((0, "", "", ""))
            return
        if exe in LAUNCHER_EXES:
            launchers.append((int(hwnd), exe, title, exe_path))
    win32gui.EnumWindows(collect, None)
    return launchers


def _visible_launcher_windows(win32gui=None, win32process=None, psutil_module=None):
    """Return every visible official launcher window, in EnumWindows order.

    This is read-only and deliberately does not truncate: callers must reject
    zero or multiple matches rather than picking an arbitrary launcher.
    """
    return [(hwnd, exe, title) for hwnd, exe, title, _ in _visible_launcher_entries(
        win32gui, win32process, psutil_module)]


_DEFAULT_VISIBLE_LAUNCHER_WINDOWS = _visible_launcher_windows
VK_MENU = 0x12
KEYEVENTF_KEYUP = 0x0002


def _win32_errors():
    try:
        import pywintypes
        return (pywintypes.error, OSError)
    except ImportError:
        return (OSError,)


def _check_launcher_keys():
    down = _pressed_vks()
    if F10_VK in down:
        raise RuntimeError("F10 pressed, launcher click cancelled")
    if down:
        raise RuntimeError("manual key/button pressed")


def _focus_launcher_window(hwnd, win32gui, win_err):
    """仅在子会话内尝试激活启动器，最终以前台和落点复核为准。"""
    import win32con

    def activate():
        _check_launcher_keys()
        with suppress(*win_err):
            win32gui.BringWindowToTop(hwnd)
        with suppress(*win_err):
            win32gui.SetForegroundWindow(hwnd)

    _check_launcher_keys()
    if not win32gui.IsWindow(hwnd):
        return
    with suppress(*win_err):
        win32gui.ShowWindow(hwnd, win32con.SW_RESTORE if win32gui.IsIconic(hwnd) else win32con.SW_SHOW)
    activate()
    fg = win32gui.GetForegroundWindow()
    if fg == hwnd:
        return

    try:
        from win32api import GetCurrentThreadId
        from win32process import AttachThreadInput, GetWindowThreadProcessId
    except ImportError:
        return
    cur_tid = GetCurrentThreadId()
    tgt_tid = GetWindowThreadProcessId(hwnd)[0]
    if not cur_tid or not tgt_tid:
        return
    fg_tid = 0
    if fg:
        # 前台窗口可能已关闭，仍可尝试连接启动器线程。
        with suppress(*win_err):
            fg_tid = GetWindowThreadProcessId(fg)[0]

    _check_launcher_keys()
    with ExitStack() as cleanup:
        for tid in dict.fromkeys((fg_tid, tgt_tid)):
            if tid and tid != cur_tid:
                with suppress(*win_err):
                    AttachThreadInput(cur_tid, tid, True)
                    cleanup.callback(AttachThreadInput, cur_tid, tid, False)
        activate()

    # Alt 是全局输入。只在明确没有前台窗口时轻点，避免激活其他窗口的菜单。
    if win32gui.GetForegroundWindow() != 0:
        return
    _check_launcher_keys()
    if not win32gui.IsWindow(hwnd) or win32gui.GetForegroundWindow() != 0:
        return
    user32 = ctypes.windll.user32
    try:
        user32.keybd_event(VK_MENU, 0, 0, 0)
    finally:
        user32.keybd_event(VK_MENU, 0, KEYEVENTF_KEYUP, 0)
    time.sleep(0.02)
    if win32gui.GetForegroundWindow() == 0:
        activate()
    else:
        _check_launcher_keys()


def _click_launcher_button(hwnd, point, *, before_down=None, verify=None):
    import win32api
    import win32gui

    win_err = _win32_errors()

    def check_target():
        try:
            if not hwnd or win32gui.GetForegroundWindow() != hwnd:
                raise RuntimeError("launcher window is not in front")
        except win_err as exc:
            raise RuntimeError("launcher window is not in front") from exc
        try:
            if _root_window(win32gui.WindowFromPoint(point)) != hwnd:
                raise RuntimeError("launcher start button is covered")
            _check_launcher_keys()
        except win_err as exc:
            raise RuntimeError("cannot verify launcher click target") from exc

    # 普通桌面的 LauncherPlay 要求窗口已经在前台，不在失焦后抢回窗口。
    if before_down is None:
        try:
            if hwnd and win32gui.GetForegroundWindow() != hwnd:
                _focus_launcher_window(hwnd, win32gui, win_err)
        except win_err as exc:
            raise RuntimeError("launcher window is not in front") from exc
        time.sleep(0.35)
    check_target()
    try:
        win32api.SetCursorPos(point)
    except win_err as exc:
        raise RuntimeError("cursor did not land on launcher start button") from exc
    time.sleep(0.15)
    if before_down is not None and not before_down():
        return
    if verify is not None and not verify():
        raise RuntimeError("launcher or start button changed before click")
    try:
        cursor = tuple(win32gui.GetCursorPos())
    except win_err as exc:
        raise RuntimeError("cursor did not land on launcher start button") from exc
    if cursor != point:
        raise RuntimeError("cursor did not land on launcher start button")
    check_target()
    user32 = ctypes.windll.user32
    user32.mouse_event(0x0002, 0, 0, 0, 0)
    try:
        time.sleep(0.08)
    finally:
        user32.mouse_event(0x0004, 0, 0, 0, 0)


def _launcher_control_on_sta(invoke=False, expected_edition=None, expected_hwnd=None):
    """Inspect/click the official launcher; runs only on its persistent STA worker."""
    import win32gui
    try:
        # Resolve the window first, while staying on the persistent STA worker.
        # UIAutomation is initialized only after there is exactly one verifiable
        # target; ambiguous or unknown state must never inspect or click a guess.
        if _visible_launcher_windows is _DEFAULT_VISIBLE_LAUNCHER_WINDOWS:
            launchers = _visible_launcher_entries(win32gui)
        else:
            launchers = [
                (item[0], item[1], item[2], item[3] if len(item) > 3 else "")
                for item in _visible_launcher_windows(win32gui)
            ]
        if not launchers:
            return {"ok": False, "launcher_found": False}
        if len(launchers) != 1 or not launchers[0][0]:
            # Never guess which launcher the user meant. Refuse both inspection
            # and clicking until exactly one verifiable matching window is visible.
            hwnds = [item[0] for item in launchers if item[0]]
            return {"ok": False, "launcher_found": True, "ambiguous": True,
                    "match_count": len(launchers), "hwnds": hwnds,
                    "invoked": False,
                    "reason": "multiple matching launcher windows are visible"
                    if len(launchers) > 1 else "launcher window identity could not be verified"}
        hwnd, exe, title, exe_path = launchers[0]
        target = exe_path or exe
        conflict = _launcher_edition_conflict(target, title) or _launcher_edition_conflict(exe, title)
        edition = None if conflict else _launcher_edition(target, title)
        if conflict or (expected_edition and edition != expected_edition):
            reason = ("launcher edition conflict in process path/title" if conflict
                      else f"launcher edition mismatch: expected {expected_edition}, got {edition or 'unknown'}")
            return {"ok": False, "launcher_found": True, "hwnd": hwnd,
                    "launcher_exe": exe, "launcher_path": exe_path, "launcher_title": title,
                    "wrong_edition": True, "invoked": False,
                    "reason": reason}
        if expected_hwnd and hwnd != int(expected_hwnd):
            return {"ok": False, "launcher_found": True, "hwnd": hwnd,
                    "launcher_exe": exe, "launcher_path": exe_path, "launcher_title": title,
                    "invoked": False,
                    "reason": f"launcher window changed: expected {expected_hwnd}, got {hwnd}"}
        import comtypes.client
        uia_module = comtypes.client.GetModule("UIAutomationCore.dll")
        uia = comtypes.client.CreateObject(
            uia_module.CUIAutomation, interface=uia_module.IUIAutomation)
        root = uia.ElementFromHandle(hwnd)
        condition = uia.CreatePropertyCondition(
            uia_module.UIA_ClassNamePropertyId, "GameStatusButton")
        button = root.FindFirst(uia_module.TreeScope_Descendants, condition)
        if button is None:
            return {"ok": False, "launcher_found": True, "hwnd": hwnd,
                    "launcher_exe": exe, "launcher_path": exe_path, "launcher_title": title,
                    "invoked": False, "reason": "start button not found"}
        status, rect = _launcher_button_status(button, uia, uia_module)
        startable = status.casefold() in LAUNCHER_START_LABELS
        result = {"ok": True, "launcher_found": True, "hwnd": hwnd,
                  "launcher_exe": exe, "launcher_path": exe_path, "launcher_title": title,
                  "edition_guard": True,
                  "status": status, "startable": startable,
                  "rect": [int(rect.left), int(rect.top),
                           int(rect.right), int(rect.bottom)],
                  "invoked": False}
        if not invoke:
            return result
        if not startable:
            result["reason"] = f"launcher is not ready to start: {status!r}"
            return result
        try:
            if not bool(button.GetCurrentPropertyValue(
                    uia_module.UIA_IsEnabledPropertyId)):
                result["reason"] = "start button is disabled"
                return result
        except Exception:
            pass
        point = _launcher_button_center(rect)
        result["point"] = [point[0], point[1]]
        try:
            def still_startable():
                current = _launcher_control_on_sta(False, expected_edition, hwnd)
                return (current.get("startable") and current.get("rect") == result["rect"]
                        and current.get("launcher_path") == exe_path
                        and bool(button.GetCurrentPropertyValue(uia_module.UIA_IsEnabledPropertyId)))

            _click_launcher_button(hwnd, point, verify=still_startable)
            result["invoked"] = True
            result["method"] = "guarded_mouse_click"
            return result
        except Exception as exc:
            result["ok"] = False
            result["reason"] = {
                "launcher window is not in front": "启动器未能切到前台。请在子会话中点一下启动器窗口后重试。",
                "launcher start button is covered": "启动按钮被遮挡，请移开遮挡窗口后重试。",
                "F10 pressed, launcher click cancelled": "已按下 F10，取消点击启动按钮。",
                "manual key/button pressed": "检测到手动输入，已取消点击启动按钮。",
                "cursor did not land on launcher start button": "鼠标未停在启动按钮上，已取消点击。",
                "cannot verify launcher click target": "无法核实启动器窗口或输入状态，已取消点击。",
            }.get(str(exc), f"click failed: {exc}")
            return result
    except Exception as exc:
        return {"ok": False, "reason": f"launcher control failed: {exc}"}


_LAUNCHER_QUEUE = queue.Queue()
_LAUNCHER_LOCK = threading.Lock()
_LAUNCHER_THREAD = None


def _launcher_worker_loop():
    """Keep UIAutomation/comtypes objects alive on one STA thread.

    comtypes caches UIAutomation module objects per thread. Creating them on a
    short-lived socket handler and calling CoUninitialize there leaves dangling
    pointers and crashes pythonw in _ctypes.pyd later, even when idle.
    """
    import pythoncom
    pythoncom.CoInitialize()
    try:
        while True:
            item = _LAUNCHER_QUEUE.get()
            if len(item) == 2:
                invoke, reply_q = item
                expected_edition = expected_hwnd = None
            else:
                invoke, expected_edition, expected_hwnd, reply_q = item
            if invoke == "close":
                reply_q.put({"ok": True})
                return
            try:
                dpi = _dpi_state() if invoke else None
                if dpi is not None and not dpi["ok"]:
                    # The click runs on this STA worker, so its own DPI context matters.
                    result = {"ok": False, "invoked": False, "dpi_ok": False, "dpi": dpi,
                              "reason": _dpi_refusal(dpi)}
                elif expected_edition is None and expected_hwnd is None:
                    result = _launcher_control_on_sta(invoke)
                else:
                    result = _launcher_control_on_sta(
                        invoke, expected_edition=expected_edition, expected_hwnd=expected_hwnd)
            except Exception as exc:
                result = {"ok": False, "reason": f"launcher control failed: {exc}"}
            reply_q.put(result)
    finally:
        try:
            pythoncom.CoUninitialize()
        except Exception:
            pass


def _launcher_control(invoke=False, *, expected_edition=None, expected_hwnd=None):
    """Run launcher inspection/click on the persistent STA worker."""
    global _LAUNCHER_THREAD
    invoke = bool(invoke)
    with _LAUNCHER_LOCK:
        if _LAUNCHER_THREAD is None or not _LAUNCHER_THREAD.is_alive():
            _LAUNCHER_THREAD = threading.Thread(
                target=_launcher_worker_loop, name="OkSpChildLauncherWorker", daemon=True)
            _LAUNCHER_THREAD.start()
    reply_q = queue.Queue(maxsize=1)
    _LAUNCHER_QUEUE.put((invoke, expected_edition, expected_hwnd, reply_q))
    try:
        return reply_q.get(timeout=15.0)
    except queue.Empty:
        return {"ok": False, "reason": "launcher control timed out"}


def _guard_trusted_agent(agent):
    """Return the project exact-name guard only for a trusted live Agent."""
    try:
        from src import child_session_guard as guard
        return guard if guard.trusted_child_session(agent) is not None else None
    except Exception:
        return None


def _install_guard_on_agent(agent):
    """Disable upstream cleanup on every wrapped Agent; arm only a trusted one.

    Upstream run() schedules agent.close_startup_apps exactly once before serve().
    Replacing that target leaves one bounded cleanup thread; after a trust failure
    it is a no-op, never the unverified upstream loop.
    """
    agent.close_startup_apps = lambda: 0
    guard = _guard_trusted_agent(agent)
    if guard is None:
        agent.log("startup app cleanup disabled: child session could not be verified")
        return
    try:
        guard.arm_startup_cleanup(agent)
    except Exception as exc:
        agent.log(f"startup app cleanup disabled: {exc}")
        return
    agent.close_startup_apps = lambda: guard.run_startup_cleanup(agent)


def _install_game_window_title(agent_server):
    """Require the exact game title besides the upstream exe/class match.

    ok-script's window_spec only forwards string titles, so the compiled title of the
    unified config reaches the agent as None and upstream would match exe and class only.
    """
    Window = agent_server.GameWindow
    original_matches = Window._matches

    def matches(self, hwnd):
        if not original_matches(self, hwnd):
            return False
        import win32gui
        try:
            return GAME_TITLE_RE.search(win32gui.GetWindowText(hwnd) or "") is not None
        except Exception:
            return False
    Window._matches = matches


def _wait_game_size(agent, hwnd, pid, size, *, fullscreen=False):
    """等待游戏处理尺寸变化，连续确认客户区，换窗时立即停止。"""
    import win32gui
    import win32process
    deadline = time.monotonic() + 2.5
    stable = None
    actual = None
    while time.monotonic() < deadline:
        if not agent.window._matches(hwnd) or win32process.GetWindowThreadProcessId(hwnd)[1] != pid:
            return {'ok': False, 'reason': 'window changed'}
        if (_manual_pressed(agent) or getattr(agent, '_ok_stop_latch', False) is True):
            agent._ok_stop_latch = True
            return {'ok': False, 'reason': 'manual stop'}
        actual = win32gui.GetClientRect(hwnd)[2:]
        if actual == size and (not fullscreen or win32gui.ClientToScreen(hwnd, (0, 0)) == (0, 0)):
            if stable is None:
                stable = time.monotonic()
            elif time.monotonic() - stable >= .3:
                return {'ok': True, 'actual': actual}
        else:
            stable = None
        time.sleep(.1)
    return {'ok': False, 'reason': 'size timeout', 'actual': actual}


def _resize_game(agent, req):
    """只调刚确认的唯一游戏窗口。无边框铺满和退出前恢复不需要抢前台。"""
    import win32api
    import win32con
    import win32gui
    import win32process
    from ok.util.win32_window import resize_window
    from src.resolution import CHILD_DESKTOPS, CHILD_SIZES

    fullscreen = req.get('fullscreen') is True
    screen = win32api.GetSystemMetrics(0), win32api.GetSystemMetrics(1)
    if fullscreen and screen not in CHILD_DESKTOPS.values():
        return {'ok': False}
    size = screen if fullscreen else CHILD_SIZES.get(req.get('size'))
    probe = _agent_probe(agent, {}, sizing=True)
    hwnd = probe['hwnd']
    if (not size or not probe['exists'] or not probe['visible'] or probe['iconic']
            or probe['safety_stop'] or _manual_pressed(agent)
            or (not fullscreen and not probe['foreground'])
            or probe['match_count'] != 1 or not probe['target_matches_spec']
            or probe['game_pid'] <= 0
            or probe['game_age'] is None or not 0 <= probe['game_age'] <= 120
            or req.get('expected_window') != {k: probe[k] for k in ('hwnd', 'game_pid', 'width', 'height')}):
        return {'ok': False, 'reason': 'window or input guard', 'actual': (probe['width'], probe['height'])}
    left, top, right, bottom = win32gui.GetWindowRect(hwnd)
    width = size[0] + right - left - probe['width']
    height = size[1] + bottom - top - probe['height']
    if ((not fullscreen and (width > screen[0] or height > screen[1]))
            or not agent.window._matches(hwnd) or win32process.GetWindowThreadProcessId(hwnd)[1] != probe['game_pid']):
        return {'ok': False, 'reason': 'window changed or insufficient space'}
    if win32gui.GetWindowPlacement(hwnd)[1] == win32con.SW_SHOWMAXIMIZED:
        return {'ok': False, 'reason': 'maximized'}
    if fullscreen:
        # 只改本次新窗口的样式，不发送切换快捷键，不写游戏配置。
        style = win32gui.GetWindowLong(hwnd, win32con.GWL_STYLE)
        borderless = style & ~(win32con.WS_CAPTION | win32con.WS_THICKFRAME)
        flags = win32con.SWP_FRAMECHANGED | win32con.SWP_NOACTIVATE | win32con.SWP_NOZORDER
        applied = False
        try:
            if style != borderless:
                win32gui.SetWindowLong(hwnd, win32con.GWL_STYLE, borderless)
            win32gui.SetWindowPos(hwnd, 0, 0, 0, *screen, flags)
            result = _wait_game_size(agent, hwnd, probe['game_pid'], screen, fullscreen=True)
            applied = result['ok']
            return result
        finally:
            if (not applied and agent.window._matches(hwnd)
                    and win32process.GetWindowThreadProcessId(hwnd)[1] == probe['game_pid']
                    and win32gui.GetWindowLong(hwnd, win32con.GWL_STYLE) == borderless):
                win32gui.SetWindowLong(hwnd, win32con.GWL_STYLE, style)
                win32gui.SetWindowPos(hwnd, 0, left, top, right-left, bottom-top, flags)
    resize_window(hwnd, width, height)
    return _wait_game_size(agent, hwnd, probe['game_pid'], size)


def _install():
    global _PATCHED
    if _PATCHED:
        return
    from ok.child_session import agent_input, agent_server, host
    _install_game_window_title(agent_server)
    host.agent_script = lambda: _SCRIPT
    # The child-session profile may deny writes; both sides share this locator.
    # configure_child_state() honors OK_SP_CHILD_STATE_DIR; do not overwrite it
    # with a fixed directory here or the host and agent will use different files.
    from src.child_session_paths import configure as configure_child_state
    project = os.path.abspath(os.getcwd())
    configure_child_state(project)
    Input = agent_input.Input
    NotInFront = agent_input.NotInFront
    original = {"key_down": Input.key_down, "key_up": Input.key_up,
                "mouse_down": Input.mouse_down, "mouse_up": Input.mouse_up}
    # 每条连接由单独的线程处理，不能让另一条命令替换本次要核对的窗口。
    command = threading.local()

    def check_window(agent, hwnd):
        import win32gui
        import win32process
        try:
            left, top, right, bottom = win32gui.GetClientRect(hwnd)
            _, pid = win32process.GetWindowThreadProcessId(hwnd)
        except Exception as exc:
            agent._ok_stop_latch = True
            raise NotInFront("not sent: 窗口身份不匹配，未绑定游戏，未发送输入") from exc
        current = dict(hwnd=hwnd, game_pid=pid, width=right - left, height=bottom - top)
        if not hwnd or command.window != current:
            agent._ok_stop_latch = True
            raise NotInFront("not sent: 窗口、进程或客户区发生变化，已停止输入")

    def strict_front(self, hwnd, x=-1, y=-1):
        # 框架派发会重新取句柄，点击落点后也要再核对一次。
        check_window(self._probe_agent, hwnd)
        try:
            import win32gui
            if win32gui.IsIconic(hwnd):
                raise NotInFront("not sent: game window is minimized")
            foreground = win32gui.GetForegroundWindow()
            if foreground != hwnd:
                raise NotInFront("not sent: game window is not in front "
                                 f"(foreground: {self._describe(foreground)})")
            if x >= 0 and y >= 0:
                if _root_window(win32gui.WindowFromPoint(self._screen(hwnd, x, y))) != hwnd:
                    raise NotInFront("not sent: target point is covered")
        except NotInFront:
            raise
        except Exception as exc:
            raise NotInFront(f"not sent: cannot verify game window: {exc}") from exc

    def safe_click(self, hwnd, x=-1, y=-1, key="left", down_time=0.05):
        agent = getattr(self, "_probe_agent", None)
        if agent is not None and getattr(agent, "_ok_stop_latch", False):
            raise NotInFront("not sent: safety stop latched")
        self._front(hwnd, x, y)
        if x >= 0 and y >= 0:
            self._land(hwnd, x, y)
            self._front(hwnd, x, y)
        if agent is not None and _manual_pressed(agent):
            agent._ok_stop_latch = True
            raise NotInFront("not sent: manual key/button pressed")
        button = self._button(key)
        try:
            self.mouse.press(button)
            time.sleep(max(down_time, 0.01))
        finally:
            self.mouse.release(button)

    def key_down(self, hwnd, key):
        agent = getattr(self, "_probe_agent", None)
        vks = _vks_for(agent, key) if agent is not None else set()
        if agent is not None:
            self._front(hwnd)
            if _manual_pressed(agent):
                agent._ok_stop_latch = True
                raise NotInFront("not sent: manual key/button pressed")
        try:
            result = original["key_down"](self, hwnd, key)
        except NotInFront:
            raise
        except Exception:
            if agent is not None:
                try:
                    original["key_up"](self, hwnd, key)
                except Exception:
                    pass
            raise
        if agent is not None:
            agent._ok_owned_vk.update(vks)
        return result

    def key_up(self, hwnd, key):
        agent = getattr(self, "_probe_agent", None)
        vks = _vks_for(agent, key) if agent is not None else set()
        try:
            return original["key_up"](self, hwnd, key)
        finally:
            if agent is not None:
                agent._ok_owned_vk.difference_update(vks)

    def mouse_down(self, hwnd, x=-1, y=-1, key="left"):
        agent = getattr(self, "_probe_agent", None)
        vk = {"left": 1, "right": 2, "middle": 4, "mouse4": 5, "mouse5": 6,
              "xbutton1": 5, "xbutton2": 6}.get(str(key).lower(), 0)
        self._front(hwnd, x, y)
        if agent is not None:
            if _manual_pressed(agent):
                agent._ok_stop_latch = True
                raise NotInFront("not sent: manual key/button pressed")
            # Upstream mouse_down also lands the cursor; re-check after that landing.
            if x >= 0 and y >= 0:
                self._land(hwnd, x, y)
                self._front(hwnd, x, y)
                if _manual_pressed(agent):
                    agent._ok_stop_latch = True
                    raise NotInFront("not sent: manual key/button pressed")
        try:
            if agent is not None:
                result = self.mouse.press(self._button(key))
            else:
                result = original["mouse_down"](self, hwnd, x, y, key)
        except Exception:
            if agent is not None and vk:
                try:
                    original["mouse_up"](self, hwnd, key)
                except Exception:
                    pass
            raise
        if agent is not None and vk:
            agent._ok_owned_vk.add(vk)
        return result

    def mouse_up(self, hwnd, key="left"):
        agent = getattr(self, "_probe_agent", None)
        vk = {"left": 1, "right": 2, "middle": 4, "mouse4": 5, "mouse5": 6,
              "xbutton1": 5, "xbutton2": 6}.get(str(key).lower(), 0)
        try:
            return original["mouse_up"](self, hwnd, key)
        finally:
            if agent is not None and vk:
                # Only the exact button this release targets is no longer owned.
                agent._ok_owned_vk.discard(vk)

    def safe_send_key(self, hwnd, key, down_time=0.02):
        self.key_down(hwnd, key)
        try:
            time.sleep(max(down_time, 0.02))
        finally:
            # 按下被拒绝时不补松，已经按下的键即使失焦也要松开。
            try:
                self.key_up(hwnd, key)
            except Exception:
                agent = getattr(self, "_probe_agent", None)
                if agent is not None:
                    agent._ok_owned_vk.difference_update(_vks_for(agent, key))

    def move_relative(self, hwnd, dx, dy):
        self._front(hwnd)
        agent = getattr(self, "_probe_agent", None)
        if agent is not None and _manual_pressed(agent):
            agent._ok_stop_latch = True
            raise NotInFront("not sent: manual key/button pressed")
        _send_relative_mouse_input(int(dx), int(dy))

    Input._front = strict_front
    Input.click = safe_click
    Input.send_key = safe_send_key
    Input.key_down = key_down
    Input.key_up = key_up
    Input.mouse_down = mouse_down
    Input.mouse_up = mouse_up
    Input.move_relative = move_relative
    original_init = agent_server.Agent.__init__
    def agent_init(self, *args, **kwargs):
        self._ok_stop_latch = False
        self._ok_owned_vk = set()
        original_init(self, *args, **kwargs)
        self.input._probe_agent = self
        _install_guard_on_agent(self)
    agent_server.Agent.__init__ = agent_init
    original_serve = agent_server.Agent.serve

    def _get_wgc_worker(self):
        worker = getattr(self, "_ok_wgc_worker", None)
        if worker is None:
            lock = getattr(self, "_ok_wgc_lock", None)
            if lock is None:
                lock = threading.Lock()
                self._ok_wgc_lock = lock
            with lock:
                worker = getattr(self, "_ok_wgc_worker", None)
                if worker is None:
                    worker = _WgcCaptureWorker(self)
                    self._ok_wgc_worker = worker
        return worker

    def frame_worker(self):
        return _get_wgc_worker(self).capture_frame()

    agent_server.Agent.frame = frame_worker

    def serve_worker(self):
        try:
            return original_serve(self)
        finally:
            _aim_watch(self, False)
            if getattr(self, "_ok_guard_state", None) is not None:
                from src import child_session_guard as guard
                guard.stop_startup_cleanup(self)
            worker = getattr(self, "_ok_wgc_worker", None)
            if worker is not None:
                worker.close()
    agent_server.Agent.serve = serve_worker
    original_handle = agent_server.Agent.handle
    def handle(self, cmd, req):
        if cmd == "ok_probe":
            return _agent_probe(self, req), None
        if cmd == "ok_size_probe":
            return _agent_probe(self, req, sizing=True), None
        if cmd == "ok_game_size":
            dpi = _dpi_state()
            if not dpi["ok"]:
                self._ok_stop_latch = True
                self._ok_stop_reason = "dpi"
                return {"ok": False, "reason": "dpi units unconfirmed", "dpi": dpi}, None
            return _resize_game(self, req), None
        if cmd == "frame":
            dpi = _dpi_state()
            if not dpi["ok"]:
                self._ok_stop_latch = True
                self._ok_stop_reason = "dpi"
                return {"error": f"capture refused: {_dpi_refusal(dpi)}"}, None
            return original_handle(self, cmd, req)
        if cmd == "launcher_info":
            edition = req.get("expected_edition")
            return (_launcher_control(invoke=False, expected_edition=edition)
                    if edition is not None else _launcher_control(invoke=False)), None
        if cmd == "launcher_start":
            edition = req.get("expected_edition")
            hwnd = req.get("expected_hwnd")
            dpi = _dpi_state()
            if not dpi["ok"]:
                return {"ok": False, "invoked": False, "dpi_ok": False, "dpi": dpi,
                        "reason": _dpi_refusal(dpi)}, None
            if edition is None and hwnd is None:
                return _launcher_control(invoke=True), None
            return _launcher_control(invoke=True, expected_edition=edition, expected_hwnd=hwnd), None
        if cmd == "ok_aim_watch":
            return _aim_watch(self, req.get("enabled") is True), None
        if cmd == "ok_clear_stop":
            _aim_watch(self, False)
            # Only a fresh task may clear the latch. If a manual key or F10 is
            # still down, the very next probe/input re-latches it.
            self._ok_stop_latch = False
            self._ok_stop_reason = None
            return {"ok": True}, None
        if cmd in ("click", "send_key", "key_down", "mouse_down", "move", "move_relative",
                   "scroll", "swipe", "input_text"):
            if getattr(self, "_ok_stop_latch", False):
                return {"error": "not sent: safety stop latched"}, None
            try:
                if _manual_pressed(self):
                    self._ok_stop_latch = True
                    return {"error": "not sent: manual key/button pressed"}, None
            except Exception as exc:
                self._ok_stop_latch = True
                return {"error": f"not sent: cannot read key state: {exc}"}, None
            if cmd in _DPI_COORDINATE_COMMANDS:
                dpi = _dpi_state()
                if not dpi["ok"]:
                    self._ok_stop_latch = True
                    self._ok_stop_reason = "dpi"
                    return {"error": f"not sent: {_dpi_refusal(dpi)}"}, None
            command.window = req.get("expected_window")
            try:
                check_window(self, self.window.hwnd)
                reply, payload = original_handle(self, cmd, req)
            except NotInFront as exc:
                return {"error": str(exc)}, None
            finally:
                del command.window
            # 框架重新取句柄时窗口消失，会在调用输入方法之前直接返回。
            if reply.get("error") == "game window not found in the child session":
                self._ok_stop_latch = True
                return {"error": "not sent: 窗口身份已变化，未发送输入"}, None
            if reply.get("ok") is True:
                reply["window_checked"] = True
            return reply, payload
        return original_handle(self, cmd, req)
    agent_server.Agent.handle = handle

    def restart(self):
        flag = " --elevated" if self.elevated else ""
        command = (f'cmd.exe /c timeout /t 2 /nobreak >nul & start "" "{sys.executable}" '
                   f'"{_SCRIPT}" --project "{self.project_dir}"{flag}')
        subprocess.Popen(command, creationflags=subprocess.CREATE_NO_WINDOW)
        self.log("restarting")
        self.exit_event.set()
    agent_server.Agent.restart = restart

    def relaunch_elevated(project_dir, log):
        params = f'"{_SCRIPT}" --project "{project_dir}" --elevated'
        result = ctypes.windll.shell32.ShellExecuteW(None, "runas", sys.executable, params, project_dir, 0)
        if result > 32:
            log("relaunched elevated (UAC prompt in the child session)")
            return True
        log(f"elevated relaunch declined or failed ({result}); continuing without admin")
        return False
    agent_server._relaunch_elevated = relaunch_elevated
    _PATCHED = True


def _init_process_dpi():
    # 独立代理不经过 ok.App。让 GetClientRect 与 WGC、输入坐标都使用物理像素。
    if os.name == 'nt':
        try:
            return ctypes.windll.shcore.SetProcessDpiAwareness(2)
        except (OSError, AttributeError):
            return None


def main(argv=None):
    args = list(sys.argv[1:] if argv is None else argv)
    try:
        dpi_result = _init_process_dpi()
        project = _project_from_argv(args)
        _bootstrap(project)
        dpi = _dpi_state()
        if dpi_result != 0 or not dpi["ok"]:
            _boot_log(f"SetProcessDpiAwareness(2) returned {dpi_result}; {_dpi_summary(dpi)}")
        # An unconfirmed mode is not fatal to the wrapper: the agent must stay reachable
        # for read-only probes, release commands and takeover checks, while coordinate work
        # is refused by the guards above.
        import ok.child_session.agent as upstream
        _install()
        return upstream.main(args)
    except BaseException:
        import traceback
        _boot_log("wrapper failed:\n" + traceback.format_exc())
        raise


if __name__ == "__main__":
    sys.exit(main())
