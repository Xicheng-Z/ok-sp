"""只从已核验的官方国服入口启动。不直接执行游戏客户端或读取进程命令行。"""
from dataclasses import dataclass
import os
from pathlib import Path
import re
import subprocess
import time

from src.config import GAME_EXE

TAPTAP_URL = ('taptap://taptap.com/app?app_id=754910&auto_launch=true'
              '&ch_src=desktop---&game_type=pc&platform=pc')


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
        suffix = ('silverpalacelaunchercn', 'silver palace', 'silverpalace',
                  'binaries', 'win64', GAME_EXE.casefold())
        if not game.is_file() or tuple(p.casefold() for p in game.parts[-len(suffix):]) != suffix:
            return None
        launcher = game.parents[4] / 'Launcher.exe'
        if launcher.is_file() and launcher.resolve(strict=True) == launcher:
            return launcher
    except (OSError, RuntimeError, ValueError):
        return None
    return None


def trusted_native_launcher(launcher):
    """让 Windows 校验 Authenticode，并核对已确认的发行者。"""
    script = (
        "$s = Get-AuthenticodeSignature -LiteralPath $env:OKSP_LAUNCHER_TO_VERIFY -ErrorAction Stop; "
        "if ($s.Status -eq 'Valid' -and $s.SignerCertificate.Subject -match "
        "'^CN=上海乐元素世界科技有限公司(,|$)') { exit 0 }; exit 1"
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
        return result.returncode == 0
    except (OSError, subprocess.TimeoutExpired):
        return False


def request_start(desktop, processes, open_url, *, game_path=None, open_launcher=None):
    """仅请求一次正常启动。已有客户端或启动器时，不再启动第二个。"""
    for proc in processes:
        name = (proc.info.get('name') or '').casefold()
        if name == GAME_EXE.casefold():
            return '检测到游戏进程，等待游戏窗口。'
        if name == 'silverpalacelaunchercn.exe':
            return '官方启动器已在运行。请在启动器完成启动、登录或更新。'
        if name == 'launcher.exe':
            try:
                path = (proc.exe() or '').replace('\\', '/').casefold()
            except Exception:
                # psutil.NoSuchProcess / AccessDenied 都可能发生；不依赖 psutil 类型，无法核对时按启动器已运行处理。
                path = ''
            if not path or path.endswith(('/pc games/754910/taptap/launcher.exe',
                                          '/silverpalacelaunchercn/launcher.exe')):
                return '启动器已在运行。请在启动器完成启动、登录或更新。'
    launcher = native_launcher(game_path) if open_launcher else None
    if launcher is not None:
        if not trusted_native_launcher(launcher):
            raise RuntimeError('无法核验白银之城官方启动器的签名，未启动。请从官方入口打开游戏后重试。')
        if not open_launcher(launcher):
            raise RuntimeError('Windows 未接受启动器请求，请从官方入口打开游戏后重试。')
        return '已请求打开白银之城官方启动器。登录或更新请在启动器处理。'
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


def _foreground_launcher(launcher):
    """只找同一官方安装目录下的前台主窗口，不枚举其他窗口控件。"""
    import psutil
    import pywintypes
    import win32gui
    import win32process

    try:
        hwnd = win32gui.GetForegroundWindow()
        if (not hwnd or not win32gui.IsWindow(hwnd) or not win32gui.IsWindowVisible(hwnd)
                or win32gui.IsIconic(hwnd) or not win32gui.IsWindowEnabled(hwnd)
                or win32gui.GetAncestor(hwnd, 2) != hwnd or win32gui.GetWindow(hwnd, 4)):
            return None  # 非主窗口，或前台已被有所有者的弹窗占用
        pid = win32process.GetWindowThreadProcessId(hwnd)[1]
        process = psutil.Process(pid)
        exe = Path(process.exe()).resolve(strict=True)
        if exe != launcher and not (
            exe.name.casefold() == 'silverpalacelaunchercn.exe'
            and exe.parent.parent == launcher.parent
            and re.fullmatch(r'\d+(?:\.\d+){3}', exe.parent.name)
        ):
            return None
        stat = exe.stat()
        return LauncherWindow(hwnd, pid, process.create_time(), exe,
                              (stat.st_ino, stat.st_size, stat.st_mtime_ns))
    except (OSError, ValueError, RuntimeError, psutil.Error, pywintypes.error):
        return None


def _game_process_present():
    import psutil
    return any((p.info.get('name') or '').casefold() == GAME_EXE.casefold()
               for p in psutil.process_iter(['name']))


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
        return _with_uia_client(client, inspect)
    finally:
        if initialized:
            comtypes.CoUninitialize()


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


class LauncherPlay:
    """每次用户点击助手开始，最多尝试调用一次官方「开始游戏」。"""

    def __init__(self, launcher):
        self.launcher = launcher
        self.attempted = False
        self.disabled = False
        self._verified = None
        self._next_poll = 0.0

    def poll(self, stop):
        now = time.monotonic()
        if self.attempted or self.disabled or now < self._next_poll or stop():
            return None
        self._next_poll = now + 1.0
        try:
            target = _foreground_launcher(self.launcher)
            if target is None or _game_process_present():
                return None
            if self._verified != target:
                if not trusted_native_launcher(target.exe):
                    self.disabled = True
                    return 'manual'
                self._verified = target
            if stop() or _foreground_launcher(self.launcher) != target:
                return None
            return _run_uia(lambda automation, api: self._inspect(automation, api, target, stop))
        except Exception:
            # Invoke 即使报错也可能已送达，绝不再点第二次。
            self.disabled = True
            return 'uncertain' if self.attempted else 'manual'

    def _inspect(self, automation, api, target, stop):
        root = automation.ElementFromHandle(target.hwnd)
        if not root or root.CurrentProcessId != target.pid or not root.CurrentIsEnabled:
            return None
        modal = automation.CreatePropertyCondition(api.UIA_WindowIsModalPropertyId, True)
        if root.FindFirst(api.TreeScope_Descendants, modal):
            return None
        exactly_play = automation.CreateAndCondition(
            automation.CreatePropertyCondition(api.UIA_NamePropertyId, '开始游戏'),
            automation.CreatePropertyCondition(api.UIA_ControlTypePropertyId, api.UIA_ButtonControlTypeId),
        )
        matches = root.FindAll(api.TreeScope_Descendants, exactly_play)
        if not matches or matches.Length != 1:
            return None
        button = matches.GetElement(0)
        if not self._usable(button, api, target):
            return None
        pattern = button.GetCurrentPattern(api.UIA_InvokePatternId)
        if not pattern:
            return None
        invoke = pattern.QueryInterface(api.IUIAutomationInvokePattern)
        if (stop() or _game_process_present() or _foreground_launcher(self.launcher) != target
                or root.FindFirst(api.TreeScope_Descendants, modal)
                or not self._usable(button, api, target)
                or _foreground_launcher(self.launcher) != target or stop()):
            return None
        self.attempted = True
        invoke.Invoke()
        return 'invoked'

    @staticmethod
    def _usable(button, api, target):
        return (button and button.CurrentProcessId == target.pid
                and button.CurrentName == '开始游戏' and button.CurrentControlType == api.UIA_ButtonControlTypeId
                and button.CurrentIsEnabled and not button.CurrentIsOffscreen
                and _exposed(button, target))
