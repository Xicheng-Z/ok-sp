"""只从已核验的官方入口启动。不直接执行游戏客户端或读取进程命令行。"""
from dataclasses import dataclass
import logging
import os
from pathlib import Path
import re
import subprocess
import time

from src.child_session_agent import LAUNCHER_EXES, LAUNCHER_TITLE
from src.config import GAME_EXE

logger = logging.getLogger(__name__)

TAPTAP_URL = ('taptap://taptap.com/app?app_id=754910&auto_launch=true'
              '&ch_src=desktop---&game_type=pc&platform=pc')

PLAY_LABEL, PLAY_CLASS = '开始游戏', 'GameStatusButton'
GLOBAL_ROOT = 'silverpalacelauncherglobal'
GLOBAL_EXE = GLOBAL_ROOT + '.exe'
GLOBAL_TITLE = '白银之城Global'
CLOSE_LAUNCHER_SWITCH = '游戏关闭后关闭启动器'
_CN_ROOT = 'silverpalacelaunchercn'
_CN_EXE = _CN_ROOT + '.exe'
_CN_MONITOR_EXE = 'silverpalacemonitorcn.exe'
_LAUNCHER_WEB_HELPER_EXE = 'epicwebhelper.exe'
_LAUNCHER_PATH_SUFFIXES = (
    '/pc games/754910/taptap/launcher.exe',
    f'/{_CN_ROOT}/launcher.exe',
    f'/{GLOBAL_ROOT}/launcher.exe',
)
_LAUNCHER_ROOT_NAMES = (_CN_ROOT, GLOBAL_ROOT)
# Qt 主窗口类名含 Qt 版本号，独立版实测为 Qt693QWindowOwnDCIcon。菜单、提示等小窗口不带 Icon。
LAUNCHER_CLASS_RE = re.compile(r'Qt\d+QWindow\w*Icon')
_LAUNCHER_MIN_SIZE = (400, 250)
_OCR_MIN_SCORE = 0.75
_OCR_BOTTOM_RATIO = 0.50
_MAX_ACTIVATE_ATTEMPTS = 4
_ACTIVATE_WAIT = 0.25
_CURSOR_TOLERANCE_PX = 8
_OCR_FALLBACK_STATES = frozenset({'no_button', 'no_invoke', 'unread_ui'})


def validate_shortcut(path):
    # 仅借桌面快捷方式确认用户使用该渠道，绝不执行文件中读取到的路径或参数。
    if not path.is_file() or path.stat().st_size > 4096:
        return False
    data = path.read_bytes()
    try:
        text = data.decode('utf-16' if data[:2] in (b'\xff\xfe', b'\xfe\xff') else 'utf-8-sig')
    except UnicodeDecodeError:
        return False
    lines = [s.strip() for s in text.splitlines() if s.strip()]
    sections = [s for s in lines if s.startswith('[')]
    urls = [s for s in lines if s.partition('=')[0].strip().lower() == 'url']
    return (lines[:1] == sections == ['[InternetShortcut]']
            and urls == ['URL=' + TAPTAP_URL])


def native_launcher(game_path):
    """只接受已保存的官方独立版客户端标准目录旁的 Launcher.exe。"""
    if not game_path:
        return None
    try:
        game = Path(game_path).resolve(strict=True)
        suffix = ('silver palace', 'silverpalace', 'binaries', 'win64', GAME_EXE.casefold())
        if not game.is_file() or tuple(p.casefold() for p in game.parts[-len(suffix):]) != suffix:
            return None
        root = game.parents[len(suffix) - 1]
        if root.name.casefold() not in ('silverpalacelaunchercn', GLOBAL_ROOT):
            return None
        if _global_install(game_path) != (root.name.casefold() == GLOBAL_ROOT):
            return None
        launcher = root / 'Launcher.exe'
        if launcher.is_file() and launcher.resolve(strict=True) == launcher:
            return launcher
    except (OSError, RuntimeError, ValueError):
        return None
    return None


def _global_install(game_path):
    return bool(game_path) and GLOBAL_ROOT in str(game_path).replace('\\', '/').casefold().split('/')


def check_launch_install(saved, actual):
    """冷启动期间 OK 会刷新设备路径，用启动前的记录防止串服。"""
    if saved and (_global_install(saved) or _global_install(actual)):
        if not actual or os.path.normcase(os.path.normpath(saved)) != os.path.normcase(os.path.normpath(actual)):
            raise RuntimeError('游戏窗口与启动前的安装目录不符，已取消启动。请确认客户端后重新连接。')


def _global_launcher(path):
    if path.name.casefold() == GLOBAL_EXE:
        return (path.parent.parent.name.casefold() == GLOBAL_ROOT
                and re.fullmatch(r'[0-9]+(?:\.[0-9]+){3}', path.parent.name) is not None)
    return path.name.casefold() == 'launcher.exe' and path.parent.name.casefold() == GLOBAL_ROOT


def trusted_native_launcher(launcher):
    """让 Windows 校验 Authenticode，并核对已确认的发行者。没能完成核验（超时、命令出错）时返回 None。"""
    if _global_launcher(launcher):
        identity = (
            r"$s.SignerCertificate.Subject -match '^CN=ELEMENTA GAMES PTE\. LTD\.,.* SERIALNUMBER=202027011D(,|$)' "
            " -and $file.VersionInfo.ProductName -eq 'SilverPalaceGlobal Launcher' "
            "-and $file.VersionInfo.OriginalFilename -eq $file.Name"
        )
    elif launcher.name.casefold() == GLOBAL_EXE:
        return False
    else:
        identity = "$s.SignerCertificate.Subject -match '^CN=上海乐元素世界科技有限公司(,|$)'"
    script = (
        "try { $file = Get-Item -LiteralPath $env:OKSP_LAUNCHER_TO_VERIFY -ErrorAction Stop; "
        "$s = Get-AuthenticodeSignature -LiteralPath $file.FullName -ErrorAction Stop; "
        f"if ($s.Status -eq 'Valid' -and {identity}) {{ exit 0 }}; exit 1 }} catch {{ exit 2 }}"
    )
    powershell = Path(os.environ.get('SystemRoot', r'C:\Windows')) / 'System32/WindowsPowerShell/v1.0/powershell.exe'
    # 仅清理子进程的模块搜索路径；PowerShell 7 的模块不能交给系统 Windows PowerShell。
    environment = {k: v for k, v in os.environ.items() if k.upper() != 'PSMODULEPATH'}
    environment['OKSP_LAUNCHER_TO_VERIFY'] = str(launcher)
    try:
        result = subprocess.run(
            [str(powershell), '-NoLogo', '-NoProfile', '-NonInteractive', '-Command', script],
            env=environment,
            stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
            creationflags=getattr(subprocess, 'CREATE_NO_WINDOW', 0), timeout=8, check=False,
        )
        return {0: True, 1: False}.get(result.returncode)
    except (OSError, subprocess.TimeoutExpired):
        return None


def request_start(desktop, processes, open_url, *, game_path=None, open_launcher=None):
    """仅请求一次正常启动。已有客户端或启动器时，不再启动第二个。"""
    for proc in processes:
        name = (proc.info.get('name') or '').casefold()
        if name == GAME_EXE.casefold():
            return '检测到游戏进程，等待游戏窗口。'
        if name in ('silverpalacelaunchercn.exe', GLOBAL_EXE):
            return '官方启动器已在运行。请在启动器完成启动、登录或更新。'
        if name == 'launcher.exe':
            try:
                path = (proc.exe() or '').replace('\\', '/').casefold()
            except Exception:
                # psutil.NoSuchProcess / AccessDenied 都可能发生；不依赖 psutil 类型，无法核对时按启动器已运行处理。
                path = ''
            if not path or path.endswith(('/pc games/754910/taptap/launcher.exe',
                                          '/silverpalacelaunchercn/launcher.exe',
                                          f'/{GLOBAL_ROOT}/launcher.exe')):
                return '启动器已在运行。请在启动器完成启动、登录或更新。'
    launcher = native_launcher(game_path) if open_launcher else None
    if launcher is not None:
        trusted = trusted_native_launcher(launcher)
        if trusted is None:
            raise RuntimeError('没能完成白银之城官方启动器的签名核验，未启动。请稍后重试，或从官方入口打开游戏。')
        if not trusted:
            raise RuntimeError('无法核验白银之城官方启动器的签名，未启动。请从官方入口打开游戏后重试。')
        if not open_launcher(launcher):
            raise RuntimeError('Windows 未接受启动器请求，请从官方入口打开游戏后重试。')
        return '已请求打开白银之城官方启动器。登录或更新请在启动器处理。'
    if _global_install(game_path):
        raise RuntimeError('无法核对国际服安装目录，未启动。请从国际服官方启动器打开游戏后重试。')
    if not desktop or not validate_shortcut(Path(desktop) / '白银之城.url'):
        raise RuntimeError('未找到可核验的官方启动入口。请先从官方启动器进入游戏一次，助手会连接现有窗口。')
    if not open_url(TAPTAP_URL):
        raise RuntimeError('TapTap 未接受启动请求，请从官方入口打开游戏后重试。')
    return '已向 TapTap 发送启动请求。登录或更新请在官方窗口完成。'


@dataclass(frozen=True)
class LauncherWindow:
    hwnd: int
    pid: int
    started: float
    exe: Path
    stamp: tuple[int, int, int]
    owned: bool = False  # 有所有者的窗口是弹窗，不能当主窗口
    titled: bool = True  # 标题含「白银之城」。同一发行者的其他游戏签名和文件名都可能相同


def _launcher_windows(*, include_hidden=False):
    """枚举启动器窗口，不依赖保存的路径。只核对窗口类和进程文件名，标题和签名由调用方判断。

    返回 (窗口列表, 是否有标题相符但读不到进程的窗口)。无标题的窗口是阴影、托盘等辅助窗口，不计。"""
    import psutil
    import pywintypes
    import win32gui
    import win32process

    found, unreadable = [], []

    def collect(hwnd, _):
        title = ''
        try:
            visible = bool(win32gui.IsWindowVisible(hwnd))
            if not visible and not include_hidden:
                return True
            if not LAUNCHER_CLASS_RE.fullmatch(win32gui.GetClassName(hwnd)):
                return True
            if not visible:
                left, top, right, bottom = win32gui.GetWindowRect(hwnd)
                if (right - left) < _LAUNCHER_MIN_SIZE[0] or (bottom - top) < _LAUNCHER_MIN_SIZE[1]:
                    return True
            title = win32gui.GetWindowText(hwnd).strip()
            if not title:
                return True
            pid = win32process.GetWindowThreadProcessId(hwnd)[1]
            process = psutil.Process(pid)
            exe = Path(process.exe()).resolve(strict=True)
            if exe.name.casefold() not in LAUNCHER_EXES and exe.name.casefold() != GLOBAL_EXE:
                return True
            titled = (title == GLOBAL_TITLE if exe.name.casefold() == GLOBAL_EXE or _global_launcher(exe)
                      else LAUNCHER_TITLE in title)
            stat = exe.stat()
            found.append(LauncherWindow(hwnd, pid, process.create_time(), exe,
                                        (stat.st_ino, stat.st_size, stat.st_mtime_ns),
                                        bool(win32gui.GetWindow(hwnd, 4)), titled))
        except (OSError, ValueError, RuntimeError, AttributeError, psutil.Error, pywintypes.error):
            if LAUNCHER_TITLE in title:
                unreadable.append(hwnd)
        return True

    win32gui.EnumWindows(collect, None)
    return found, bool(unreadable)


def focus_window(hwnd, *, restore=False):
    """尝试将指定窗口置顶并切到前台；遇 Windows 前台锁时以 AttachThreadInput 回退一次。"""
    import pywintypes
    import win32api
    import win32con
    import win32gui
    import win32process

    try:
        win32gui.BringWindowToTop(hwnd)
        win32gui.SetForegroundWindow(hwnd)
    except pywintypes.error:
        fg = win32gui.GetForegroundWindow()
        cur_tid = win32api.GetCurrentThreadId()
        fg_tid = win32process.GetWindowThreadProcessId(fg)[0] if fg else 0
        tgt_tid = win32process.GetWindowThreadProcessId(hwnd)[0]
        attached_fg = False
        attached_tgt = False
        try:
            if fg_tid and fg_tid != cur_tid:
                win32process.AttachThreadInput(cur_tid, fg_tid, True)
                attached_fg = True
            if tgt_tid and tgt_tid != cur_tid:
                win32process.AttachThreadInput(cur_tid, tgt_tid, True)
                attached_tgt = True
            win32gui.BringWindowToTop(hwnd)
            if restore:
                win32gui.ShowWindow(hwnd, win32con.SW_RESTORE if win32gui.IsIconic(hwnd) else win32con.SW_SHOW)
            win32gui.SetForegroundWindow(hwnd)
        except pywintypes.error:
            pass
        finally:
            if attached_tgt:
                try:
                    win32process.AttachThreadInput(cur_tid, tgt_tid, False)
                except pywintypes.error:
                    pass
            if attached_fg:
                try:
                    win32process.AttachThreadInput(cur_tid, fg_tid, False)
                except pywintypes.error:
                    pass
    return win32gui.GetForegroundWindow() == hwnd


def _activate_launcher_window(target):
    """尝试还原并前置已核验的官方启动器窗口。返回 'foreground' / 'shown' / 'reopen' / None。"""
    import pywintypes
    import win32con
    import win32gui

    hwnd = target.hwnd
    try:
        if not hasattr(win32gui, 'ShowWindow') or not hasattr(win32gui, 'SetForegroundWindow'):
            return None
        if not win32gui.IsWindowVisible(hwnd):
            win32gui.ShowWindow(hwnd, win32con.SW_SHOW)
        if win32gui.IsIconic(hwnd):
            win32gui.ShowWindow(hwnd, win32con.SW_RESTORE)
        else:
            win32gui.ShowWindow(hwnd, win32con.SW_SHOW)
        if not win32gui.IsWindowVisible(hwnd):
            return 'reopen'
        if win32gui.GetForegroundWindow() == hwnd:
            return 'foreground'
        return 'foreground' if focus_window(hwnd, restore=True) else 'shown'
    except (AttributeError, OSError, pywintypes.error):
        return None


def _capture_launcher_rect(hwnd):
    """截取前台启动器窗口画面（BGR ndarray）和屏幕外框。"""
    import numpy as np
    from PIL import ImageGrab
    import pywintypes
    import win32gui

    try:
        if (not hwnd or not win32gui.IsWindow(hwnd)
                or not win32gui.IsWindowVisible(hwnd) or win32gui.IsIconic(hwnd)):
            return None
        left, top, right, bottom = win32gui.GetWindowRect(hwnd)
        if (right - left) < _LAUNCHER_MIN_SIZE[0] or (bottom - top) < _LAUNCHER_MIN_SIZE[1]:
            return None
        image = ImageGrab.grab(bbox=(left, top, right, bottom), all_screens=True)
        rgb = np.asarray(image)
        if rgb.ndim != 3 or rgb.shape[2] < 3:
            return None
        bgr = rgb[:, :, :3][:, :, ::-1].copy()
        return bgr, (left, top, right, bottom)
    except (AttributeError, OSError, ValueError, RuntimeError, pywintypes.error):
        return None


def _get_ocr_lib(*, allow_init=False):
    try:
        from ok import og
        executor = getattr(og, 'executor', None)
        if executor is None:
            return None
        loaded = getattr(executor, '_ocr_lib', None)
        if isinstance(loaded, dict) and 'default' in loaded:
            return loaded['default']
        if allow_init:
            return executor.ocr_lib('default')
        return None
    except Exception:
        return None


def _extract_play_box(detections, width, height):
    """从 OCR 检测框中定位下半区唯一的「开始游戏」按钮中心（图像坐标）。

    返回 (中心, 未定位的原因)。原因会写进日志，只含数量和置信度，不带读到的其他文字（可能有账号信息）。"""
    matches = []
    scores = []
    for item in detections or ():
        if not item or len(item) < 2:
            continue
        points, rec = item[0], item[1]
        if not points or not rec or len(rec) < 2:
            continue
        text, score = rec[0], rec[1]
        if not isinstance(text, str):
            continue
        try:
            score = float(score)
        except (TypeError, ValueError):
            continue
        xs = [float(pt[0]) for pt in points]
        ys = [float(pt[1]) for pt in points]
        cx = sum(xs) / len(xs)
        cy = sum(ys) / len(ys)
        norm = ''.join(text.split())
        if norm == PLAY_LABEL and 0 <= cx < width and height * _OCR_BOTTOM_RATIO <= cy < height:
            scores.append(round(score, 2))
            if score >= _OCR_MIN_SCORE:
                matches.append((cx, cy))
    if len(matches) != 1:
        return None, f'读到 {len(scores)} 处，置信度 {scores}' if scores else '没有读到'
    return matches[0], None


def _ocr_find_play_point(target, *, allow_init=False):
    """返回 (屏幕坐标, 截图时的窗口矩形, 未定位的原因)。坐标只在窗口仍是这个矩形时有效。"""
    captured = _capture_launcher_rect(target.hwnd)
    if captured is None:
        return None, None, None
    frame, rect = captured
    left, top, right, bottom = rect
    ocr_lib = _get_ocr_lib(allow_init=allow_init)
    if ocr_lib is None:
        return None, rect, 'ocr_not_ready'
    img_h, img_w = frame.shape[:2]
    y_offset = int(img_h * _OCR_BOTTOM_RATIO)
    crop = frame[y_offset:, :]
    result = ocr_lib.ocr(crop)
    detections = result[0] if result else []
    shifted = []
    for item in detections or ():
        if item and len(item) >= 2 and item[0]:
            shifted.append(([[pt[0], pt[1] + y_offset] for pt in item[0]], item[1]))
    center, reason = _extract_play_box(shifted, img_w, img_h)
    if center is None:
        return None, rect, reason
    rect_w, rect_h = right - left, bottom - top
    sx = left + round(center[0] * rect_w / img_w)
    sy = top + round(center[1] * rect_h / img_h)
    return (sx, sy), rect, None


def _window_rect(hwnd):
    import pywintypes
    import win32gui

    try:
        return win32gui.GetWindowRect(hwnd)
    except (AttributeError, OSError, pywintypes.error):
        return None


def _point_belongs_to_window(hwnd, point, pid=None):
    import pywintypes
    import win32gui
    import win32process

    try:
        hit = win32gui.WindowFromPoint(point)
        if not hit or win32gui.GetAncestor(hit, 2) != hwnd:
            return False
        if pid is not None and win32process.GetWindowThreadProcessId(hit)[1] != pid:
            return False
        return True
    except (AttributeError, OSError, pywintypes.error):
        return False


def _user_input_busy():
    try:
        import win32api
        # 鼠标按下或 Esc / F10 按下时不抢焦点或鼠标
        return any(win32api.GetAsyncKeyState(k) & 0x8000 for k in (1, 2, 4, 27, 0x79))
    except Exception:
        return False


def _click_screen_point(hwnd, point, *, rect, pid=None):
    """在识别出的位置点一次。rect 是识别时的窗口矩形，移动光标前和按下前都要与现在相同，否则返回 False 重新识别。"""
    import win32api
    import win32con
    import win32gui

    if _user_input_busy():
        logger.info('跳过点击: 检测到鼠标按键或 Esc/F10 按下')
        return False
    if win32gui.GetForegroundWindow() != hwnd:
        logger.info('跳过点击: 启动器不在前台')
        return False
    if not _point_belongs_to_window(hwnd, point, pid):
        logger.info(f'跳过点击: 目标点 {point} 被其他窗口遮挡')
        return False
    if _window_rect(hwnd) != rect:
        logger.info('跳过点击: 识别期间启动器移动或改变了大小')
        return False
    win32api.SetCursorPos(point)
    time.sleep(0.02)
    if _user_input_busy():
        logger.info('跳过点击: 移动后检测到鼠标按键或 Esc/F10 按下')
        return False
    if win32gui.GetForegroundWindow() != hwnd:
        logger.info('跳过点击: 移动后启动器失去前台焦点')
        return False
    cur = win32gui.GetCursorPos()
    if (abs(cur[0] - point[0]) > _CURSOR_TOLERANCE_PX
            or abs(cur[1] - point[1]) > _CURSOR_TOLERANCE_PX):
        logger.info(f'跳过点击: 光标偏移 cur={cur} target={point}')
        return False
    if not _point_belongs_to_window(hwnd, cur, pid):
        logger.info(f'跳过点击: 落点 {cur} 被其他窗口遮挡')
        return False
    if _window_rect(hwnd) != rect:
        logger.info('跳过点击: 按下前启动器移动或改变了大小')
        return False
    win32api.mouse_event(win32con.MOUSEEVENTF_LEFTDOWN, 0, 0, 0, 0)
    try:
        time.sleep(0.03)
    finally:
        win32api.mouse_event(win32con.MOUSEEVENTF_LEFTUP, 0, 0, 0, 0)
    return True


def _game_process_present():
    import psutil
    return any((p.info.get('name') or '').casefold() == GAME_EXE.casefold()
               for p in psutil.process_iter(['name']))


def close_launcher_enabled(og=None):
    """读取「高级 → 游戏关闭后关闭启动器」，默认关闭。"""
    if og is None:
        return False
    global_config = getattr(og, 'global_config', None)
    if global_config is None:
        return False
    return global_config.get_config('高级').get(CLOSE_LAUNCHER_SWITCH, False) is True


def _launcher_root_from_game(game_path):
    launcher = native_launcher(game_path)
    if launcher is None:
        return ''
    return str(launcher.parent).replace('\\', '/').casefold().rstrip('/')


def _is_official_launcher_process(name, exe_path='', *, launcher_root=''):
    """识别白银之城官方启动器进程：1 为主进程，2 为辅助进程，0 为不匹配。"""
    low_name = (name or '').strip().casefold()
    low_path = (exe_path or '').replace('\\', '/').casefold()
    root = (launcher_root or '').replace('\\', '/').casefold().rstrip('/')
    in_root = bool(root) and low_path.startswith(root + '/')
    if low_name in (_CN_EXE, GLOBAL_EXE):
        return 1
    if low_name == 'launcher.exe':
        if in_root or any(low_path.endswith(suffix) for suffix in _LAUNCHER_PATH_SUFFIXES):
            return 1
        return 0
    if low_name == _CN_MONITOR_EXE:
        return 2
    if low_name == _LAUNCHER_WEB_HELPER_EXE:
        if in_root or any(f'/{item}/' in low_path for item in _LAUNCHER_ROOT_NAMES):
            return 2
        return 0
    return 0


def kill_official_launchers(*, game_path=None, process_iter=None, self_pid=None):
    """直接强制结束白银之城官方启动器及其同目录辅助进程。"""
    if process_iter is None:
        import psutil
        process_iter = lambda: psutil.process_iter(['pid', 'name', 'exe'])
        error_types = (psutil.Error, OSError)
    else:
        error_types = (OSError, RuntimeError)
    if self_pid is None:
        self_pid = os.getpid()
    launcher_root = _launcher_root_from_game(game_path) if game_path else ''
    targets = []
    for proc in process_iter():
        try:
            info = getattr(proc, 'info', None) or {}
            pid = info.get('pid', getattr(proc, 'pid', None))
            if pid == self_pid:
                continue
            name = info.get('name') or ''
            if not name:
                continue
            low_name = name.strip().casefold()
            if low_name not in (_CN_EXE, GLOBAL_EXE, 'launcher.exe', _CN_MONITOR_EXE, _LAUNCHER_WEB_HELPER_EXE):
                continue
            exe_path = info.get('exe') or ''
            if not exe_path:
                try:
                    exe_path = proc.exe() or ''
                except Exception:
                    exe_path = ''
            priority = _is_official_launcher_process(name, exe_path, launcher_root=launcher_root)
            if priority:
                targets.append((priority, pid, name, proc))
        except error_types:
            continue
    targets.sort(key=lambda item: (item[0], item[1] or 0))
    killed = []
    for _, pid, name, proc in targets:
        try:
            proc.kill()
            killed.append((pid, name))
            logger.info(f'已强制关闭官方启动器进程: {name} (pid={pid})')
        except error_types as exc:
            logger.warning(f'强制关闭官方启动器进程失败: {name} (pid={pid}): {exc}')
    return killed


def wait_and_kill_launchers(*, timeout=30.0, poll_interval=0.25, game_path=None, should_run=None,
                            sleep=time.sleep, clock=time.monotonic, game_present=None, killer=None):
    """等待游戏进程退出后再强杀官方启动器；超时仍在运行或开关被关则放弃。"""
    if game_present is None:
        game_present = _game_process_present
    if killer is None:
        killer = lambda: kill_official_launchers(game_path=game_path)
    check = (lambda: True) if should_run is None else should_run
    deadline = clock() + max(0.0, float(timeout))
    while game_present():
        if not check() or clock() >= deadline:
            return False
        remaining = deadline - clock()
        if remaining <= 0:
            return False
        sleep(min(poll_interval, remaining))
    if not check():
        return False
    killer()
    return True


class UiaError(RuntimeError):
    """读取启动器界面失败。只带错误类型，不引用 COM 对象。"""


def _run_uia(inspect):
    # UIA 在 OK 的启动工作线程上运行，不在 Qt 主线程操作。供方失联时限时退回手动。
    import comtypes
    from comtypes import client

    initialized = False
    try:
        try:
            comtypes.CoInitializeEx(comtypes.COINIT_MULTITHREADED)
            initialized = True
        except OSError as exc:
            if getattr(exc, 'winerror', None) not in (-2147417850, 0x80010106):
                raise
            # 工作线程已由其他 Windows 组件初始化，可以沿用其 COM apartment。
        result, failure = _released(client, inspect)
    finally:
        if initialized:
            comtypes.CoUninitialize()
    if failure:
        raise UiaError(failure)
    return result


def _released(client, inspect):
    """返回 (结果, 错误类型名)。返回时 UIA 对象都已释放。

    异常的回溯会一直引用各层局部变量里的 COM 指针。若让它穿过 CoUninitialize，指针会在反初始化之后才释放，
    可能使进程崩溃，因此在这里丢弃原异常，只留类型名。"""
    try:
        return _with_uia_client(client, inspect), ''
    except Exception as exc:
        failure = type(exc).__name__
    return None, failure


def _with_uia_client(client, inspect):
    path = Path(os.environ.get('SystemRoot', r'C:\Windows')) / 'System32/UIAutomationCore.dll'
    api = client.GetModule(str(path))
    automation = client.CreateObject(api.CUIAutomation8, interface=api.IUIAutomation2)
    automation.ConnectionTimeout = 1500
    automation.TransactionTimeout = 1500
    return inspect(automation, api)


def _exposed(button, target):
    """按钮包围框内多点命中测试都属于官方启动器窗口；被任何其他窗口遮挡时不激活。"""
    import win32gui
    import win32process

    try:
        rect = button.CurrentBoundingRectangle
        left, top, right, bottom = int(rect.left), int(rect.top), int(rect.right), int(rect.bottom)
        if right - left < 5 or bottom - top < 5:
            return False
        # 以不超过 8 像素的间距覆盖整个内框，避免只测中心时漏掉局部覆盖按钮的浮层。
        xs = list(range(left + 1, right - 1, 8))
        ys = list(range(top + 1, bottom - 1, 8))
        if xs[-1] != right - 2:
            xs.append(right - 2)
        if ys[-1] != bottom - 2:
            ys.append(bottom - 2)
        for y in ys:
            for x in xs:
                point = (x, y)
                hit = win32gui.WindowFromPoint(point)
                if not hit or win32gui.GetAncestor(hit, 2) != target.hwnd:
                    return False
                if win32process.GetWindowThreadProcessId(hit)[1] != target.pid:
                    return False
        return True
    except Exception:
        return False


def play_controls(root, automation, api):
    """启动器里与「开始游戏」有关的控件：名称就是「开始游戏」的，或类名为 GameStatusButton 的。

    后者见于子会话的实机记录：按钮自身没有名称，文字在子元素上。"""
    found = root.FindAll(api.TreeScope_Descendants, automation.CreateOrCondition(
        automation.CreatePropertyCondition(api.UIA_NamePropertyId, PLAY_LABEL),
        automation.CreatePropertyCondition(api.UIA_ClassNamePropertyId, PLAY_CLASS)))
    return [found.GetElement(i) for i in range(found.Length)] if found else []


def control_labels(control, automation, api):
    """返回 (自身名称, 子元素文字列表)，只含非空文字。"""
    inner = control.FindAll(api.TreeScope_Descendants, automation.CreateTrueCondition())
    names = [inner.GetElement(i).CurrentName for i in range(inner.Length)] if inner else []
    return (control.CurrentName or '').strip(), [n.strip() for n in names if n and n.strip()]


# 等待期间的状态与说明。{} 处填按钮当前文字。
STATES = {
    'region': '当前启动器与保存的游戏安装目录不符。请手动打开目标客户端后重新连接。',
    'missing': '没有发现白银之城官方启动器。请确认 TapTap 已登录并打开了启动器，或手动打开启动器。',
    'untrusted': '启动器的签名未通过核验，没有操作。请从官方入口打开启动器，手动点击「开始游戏」。',
    'unchecked': '没能完成启动器的签名核验，没有操作。助手会再检查几次，也可以手动点击「开始游戏」。',
    'unreadable': '有一个「白银之城」窗口无法核对来源，没有操作。请关闭它，或以管理员身份运行助手。',
    'several': '同时打开了多个官方启动器，没有操作。请只保留一个。',
    'popup': '启动器有弹窗，没有操作。请先在启动器处理登录、更新等提示。',
    'minimized': '启动器已最小化。请还原启动器窗口。',
    'background': '启动器不在前台。请点一下启动器窗口，助手会在它位于前台时点击「开始游戏」。',
    'no_button': '启动器已打开，但没有读到唯一的「开始游戏」按钮。请在启动器处理登录、更新或修复，或手动点击。',
    'label': '启动器已打开，但还不能开始游戏，按钮当前显示「{}」。请在启动器处理。',
    'disabled': '启动器已打开，但「开始游戏」按钮暂时不可用。请查看启动器的提示。',
    'covered': '启动器的「开始游戏」按钮被遮挡或不在屏幕内。请移开挡住它的窗口。',
    'no_invoke': '启动器的「开始游戏」按钮不支持自动点击。请手动点击。',
    'unread_ui': '暂时读不到启动器界面。请手动点击「开始游戏」。',
    'recent': '刚才已经点击过「开始游戏」，稍后再检查启动器。',
    'running': '游戏进程已启动，但还没有出现可用的游戏窗口。若游戏已最小化，请还原。',
    'closed': '游戏启动后又关闭了。没有重复点击，请查看启动器的提示，处理后重新点击开始。',
    'invoked': '已点击「开始游戏」，但没有出现游戏窗口。没有重复点击，请查看启动器的提示。',
    'uncertain': '已尝试点击「开始游戏」，但无法确认结果，也没有出现游戏窗口。没有重复点击，请查看启动器。',
}
NOT_A_PROBLEM = {'recent', 'invoked', 'uncertain'}  # 正常等待，或点击时已另行提示


SIGNATURE_CHECKS, SIGNATURE_RETRY = 4, 10.0  # 核验没能完成时，隔 10 秒再查，一次启动最多查 4 次


class LauncherPlay:
    """找到唯一可信的官方启动器，每次点击助手的开始最多调用一次「开始游戏」。"""

    def __init__(self, not_before=0.0, *, game_path=None):
        self.game_path = game_path
        self.attempted = False
        self.state, self.label = 'missing', ''
        self._outcome = ''
        self._signed = {}
        self._ran = False  # 点击后出现过游戏进程
        self._seen = None
        self._next_poll = not_before
        self._activate_attempts = 0
        self._reopen_attempted = False
        self._ocr_polls = 0
        self._last_ocr_log = None
        if time.monotonic() < not_before:
            self.state = 'recent'

    @property
    def reason(self):
        return STATES[self.state].format(self.label)

    @property
    def hint(self):
        """需要玩家处理的原因及其标识。下载进度等数字变化不算新的原因。"""
        if self.state in NOT_A_PROBLEM:
            return None
        return self.state, re.sub(r'\d+', '', self.label)

    def _wait(self, state, label=''):
        self.state, self.label = state, label

    def _trusted(self, window):
        """每个程序文件得出结果后不再核验；None 表示还没能完成。"""
        key = window.exe, window.stamp
        result, count, retry_at = self._signed.get(key, (None, 0, 0.0))
        if result is None and count < SIGNATURE_CHECKS and (not count or time.monotonic() >= retry_at):
            result = trusted_native_launcher(window.exe)
            self._signed[key] = result, count + 1, time.monotonic() + SIGNATURE_RETRY
        return result

    def _region_matches(self, target):
        """保存过安装路径时，只接受与它同一区服、同一安装目录的启动器。"""
        if not self.game_path or not (_global_install(self.game_path) or _global_launcher(target.exe)):
            return True
        expected = native_launcher(self.game_path)
        if not expected or not _global_launcher(expected) or not _global_launcher(target.exe):
            return False
        root = target.exe.parent.parent if target.exe.name.casefold() == GLOBAL_EXE else target.exe.parent
        return root == expected.parent

    def find(self):
        """返回唯一可信启动器的主窗口。没有、有多个或有弹窗时返回 None，并记下原因。"""
        windows, unreadable = self._seen = _launcher_windows()
        checks = [(window, self._trusted(window)) for window in windows if window.titled]
        trusted = [window for window, result in checks if result]
        if unreadable:
            return self._wait('unreadable')
        if any(result is None for _, result in checks):
            return self._wait('unchecked')
        if not trusted:
            return self._wait('untrusted' if checks else 'missing')
        target = trusted[0]
        if any((window.pid, window.started) != (target.pid, target.started) for window in trusted):
            return self._wait('several')
        # 同一进程的其他窗口（登录、更新等）标题不一定含游戏名，也算弹窗。
        if target.owned or sum((window.pid, window.started) == (target.pid, target.started) for window in windows) > 1:
            return self._wait('popup')
        if not self._region_matches(target):
            return self._wait('region')
        return target

    def already_open(self):
        """已有启动器窗口（包括无法核对来源的）时不再拉起第二个。"""
        try:
            if _game_process_present():
                return False  # 交给 request_start 说明游戏已在运行，它不会再拉起
            return self.find() is not None or self.state not in ('missing', 'untrusted')
        except Exception:
            return False  # request_start 仍会按进程检查

    def _try_activate_target(self, target, stop):
        if self._activate_attempts >= _MAX_ACTIVATE_ATTEMPTS or stop() or _user_input_busy():
            return None
        if _game_process_present():
            return None
        state = _activate_launcher_window(target)
        if state is None:
            return None
        self._activate_attempts += 1
        logger.info(
            f'尝试唤起官方启动器窗口 hwnd={target.hwnd} pid={target.pid} '
            f'state={state} ({self._activate_attempts}/{_MAX_ACTIVATE_ATTEMPTS})'
        )
        if state == 'reopen' and not self._reopen_attempted:
            self._reopen_attempted = True
            if self._trusted(target) is True:
                try:
                    os.startfile(str(target.exe), cwd=str(target.exe.parent))
                    logger.info(f'官方启动器处于隐藏托盘，已再次请求单实例唤起: {target.exe}')
                except OSError as exc:
                    logger.warning(f'单实例唤起官方启动器失败: {exc}')
        self._next_poll = time.monotonic() + _ACTIVATE_WAIT
        return None

    def _try_activate_hidden(self, stop):
        if self._activate_attempts >= _MAX_ACTIVATE_ATTEMPTS or stop() or _user_input_busy():
            return None
        windows, unreadable = _launcher_windows(include_hidden=True)
        if unreadable:
            return None
        checks = [(window, self._trusted(window)) for window in windows if window.titled and not window.owned]
        if any(result is None for _, result in checks):
            return None
        trusted = [window for window, result in checks if result]
        if not trusted:
            return None
        target = trusted[0]
        if any((window.pid, window.started) != (target.pid, target.started) for window in trusted):
            return None
        if not self._region_matches(target):
            return None
        return self._try_activate_target(target, stop)

    def _try_ocr_click(self, target, stop):
        if _game_process_present():
            return self._wait('running')
        if stop() or not self._in_front(target) or _launcher_windows() != self._seen:
            return None
        self._ocr_polls += 1
        point, rect, info = _ocr_find_play_point(target, allow_init=self._ocr_polls >= 4)
        if point is None:
            if info and info != self._last_ocr_log:
                self._last_ocr_log = info
                logger.info(f'启动器 OCR 暂未定位唯一「开始游戏」: {info}')
            return None
        if _game_process_present():
            return self._wait('running')
        if stop() or not self._in_front(target) or _launcher_windows() != self._seen:
            return None
        if not _point_belongs_to_window(target.hwnd, point, target.pid):
            logger.info(f'启动器「开始游戏」坐标 {point} 被其他窗口遮挡，本次跳过')
            return None
        self.attempted = True
        try:
            clicked = _click_screen_point(target.hwnd, point, rect=rect, pid=target.pid)
        except Exception as exc:
            logger.warning(f'点击启动器「开始游戏」失败 {point}: {exc}')
            self._outcome = 'uncertain'
            self._wait(self._outcome)
            return self._outcome
        if not clicked:
            # 尚未执行鼠标按下，允许下轮再检
            self.attempted = False
            logger.info('点击前检测到窗口移动、焦点变化或键鼠占用，取消本次点击')
            return None
        logger.info(f'已通过 OCR 点击官方启动器「开始游戏」 hwnd={target.hwnd} point={point}')
        self._outcome = 'invoked'
        self._wait(self._outcome)
        return self._outcome

    def poll(self, stop, *, expected=None):
        """未就绪时可以反复调用。只有真正调用过按钮才返回 'invoked' 或 'uncertain'。"""
        now = time.monotonic()
        if now < self._next_poll:
            return None
        self._next_poll = now + 1.0
        try:
            if _game_process_present():
                self._ran = self.attempted
                return self._wait('running')
            if self.attempted:
                return self._wait('closed' if self._ran else self._outcome)
            target = self.find()
            if expected is not None and target != expected:
                return self._wait('region')
            if target is None:
                if self.state == 'missing':
                    self._try_activate_hidden(stop)
                return None
            if not self._in_front(target):
                if self.state in ('minimized', 'background'):
                    self._try_activate_target(target, stop)
                return None
            if stop():
                return None
            try:
                _run_uia(lambda automation, api: self._inspect(automation, api, target, stop))
            except Exception as exc:
                if self.attempted:
                    if self._outcome:
                        return None
                    self._outcome = 'uncertain'
                    self._wait(self._outcome)
                    return self._outcome
                logger.warning(f'启动器 UIA 查询失败，尝试 OCR 回退: {exc}')
                self._wait('unread_ui')
            if self.attempted:
                self._outcome = 'invoked'
                self._wait(self._outcome)
                return self._outcome
            if self.state in _OCR_FALLBACK_STATES and not stop():
                return self._try_ocr_click(target, stop)
            return None
        except Exception:
            if not self.attempted:
                return self._wait('unread_ui')  # 启动器正在关闭或重建界面，下次重新读取
            if self._outcome:
                return None  # 点击结果早已记下，这次只是查询进程失败
            self._outcome = 'uncertain'  # 报错时也可能已送达，绝不再点第二次
        self._wait(self._outcome)
        return self._outcome

    def _in_front(self, target):
        import win32gui
        if win32gui.IsIconic(target.hwnd):
            self._wait('minimized')
        elif not win32gui.IsWindowEnabled(target.hwnd):
            self._wait('popup')  # 模态弹窗会禁用主窗口
        elif win32gui.GetForegroundWindow() != target.hwnd:
            self._wait('background')
        else:
            return True
        return False

    def _inspect(self, automation, api, target, stop):
        root = automation.ElementFromHandle(target.hwnd)
        if not root or root.CurrentProcessId != target.pid:
            return self._wait('unread_ui')
        controls = play_controls(root, automation, api)
        if _global_launcher(target.exe) and not any(
                c.CurrentControlType == api.UIA_ButtonControlTypeId for c in controls):
            return self._global_button(root, automation, api, target, stop)
        button = self._button(root, automation, api, target, controls)
        if button is None:
            return None
        pattern = button.GetCurrentPattern(api.UIA_InvokePatternId)
        if not pattern:
            return self._wait('no_invoke')
        invoke = pattern.QueryInterface(api.IUIAutomationInvokePattern)
        # 调用前全部重查：按钮文字未变、没有弹窗、未被遮挡，启动器窗口没有增减或变化，游戏未启动，仍在前台。
        if not self._ready(root, button, automation, api, target) or _launcher_windows() != self._seen:
            return None
        if _game_process_present():
            return self._wait('running')
        if not self._in_front(target) or stop():
            return None
        self.attempted = True
        invoke.Invoke()

    def _global_button(self, root, automation, api, target, stop):
        """国际服 Qt 暴露自定义状态控件，沿用国服的 UIA 标签读取和受保护点击。"""
        from src.child_session_agent import _click_launcher_button, _launcher_button_center, _launcher_button_status

        def position():
            controls = play_controls(root, automation, api)
            buttons = [c for c in controls if c.CurrentClassName == PLAY_CLASS]
            if len(buttons) != 1 or sum(c.CurrentName == PLAY_LABEL for c in controls) > 1:
                return self._wait('no_button')
            button = buttons[0]
            if not self._ready(root, button, automation, api, target, custom=True):
                return None
            status, rect = _launcher_button_status(button, automation, api)
            if status != PLAY_LABEL:
                return self._wait('no_button')
            return _launcher_button_center(rect)

        point = position()
        if not point or not self._in_front(target) or stop():
            return

        def before_down():
            if (position() != point or _launcher_windows() != self._seen or _game_process_present()
                    or not self._in_front(target) or stop()):
                return False
            self.attempted = True
            return True

        _click_launcher_button(target.hwnd, point, before_down=before_down)

    def _button(self, root, automation, api, target, controls):
        """唯一的「开始游戏」按钮。相关控件的文字有任何一处不是「开始游戏」都不算就绪。"""
        buttons = []
        for control in controls:
            is_button = control.CurrentControlType == api.UIA_ButtonControlTypeId
            if not is_button and control.CurrentClassName != PLAY_CLASS:
                continue  # 按钮里的文字元素等
            if not self._says_play(control, automation, api):
                return None
            if is_button:
                buttons.append(control)
        if len(buttons) != 1:
            return self._wait('no_button')
        return buttons[0] if self._ready(root, buttons[0], automation, api, target) else None

    def _says_play(self, control, automation, api):
        own, inner = control_labels(control, automation, api)
        labels = {own, *inner} - {''}
        if labels == {PLAY_LABEL}:
            return True
        other = ' '.join(sorted(labels - {PLAY_LABEL}))
        if other:
            self._wait('label', ' '.join(other.split())[:20])
        else:
            self._wait('no_button')
        return False

    def _ready(self, root, button, automation, api, target, *, custom=False):
        modal = automation.CreatePropertyCondition(api.UIA_WindowIsModalPropertyId, True)
        if not self._says_play(button, automation, api):
            pass
        elif root.FindFirst(api.TreeScope_Descendants, modal):
            self._wait('popup')
        elif (button.CurrentProcessId != target.pid
              or (not custom and button.CurrentControlType != api.UIA_ButtonControlTypeId)):
            self._wait('no_button')
        elif not root.CurrentIsEnabled or not button.CurrentIsEnabled:
            self._wait('disabled')
        elif button.CurrentIsOffscreen or not _exposed(button, target):
            self._wait('covered')
        else:
            return True
        return False
