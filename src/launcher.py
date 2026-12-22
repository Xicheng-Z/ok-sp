"""普通桌面的命令行任务在 OK 初始化前连接游戏。"""

import logging
import os
import subprocess
import time
from pathlib import Path

from src.child_session_agent import LAUNCHER_EXES, _launcher_control
from src.config import GAME_EXE, game_window


LOG = logging.getLogger(__name__)
CACHE = Path("configs/official_launcher.txt")
UNINSTALL_KEY = (
    r"SOFTWARE\Microsoft\Windows\CurrentVersion\Uninstall\SilverPalaceLauncherCN"
)


def _registered_paths():
    import winreg

    folders, icons = [], []
    for root in (winreg.HKEY_CURRENT_USER, winreg.HKEY_LOCAL_MACHINE):
        for view in (winreg.KEY_WOW64_64KEY, winreg.KEY_WOW64_32KEY):
            try:
                with winreg.OpenKey(
                    root, UNINSTALL_KEY, 0, winreg.KEY_READ | view
                ) as key:
                    for name, bucket in (
                        ("InstallLocation", folders),
                        ("DisplayIcon", icons),
                    ):
                        try:
                            value, kind = winreg.QueryValueEx(key, name)
                        except FileNotFoundError:
                            continue
                        if kind in (winreg.REG_SZ, winreg.REG_EXPAND_SZ):
                            bucket.append(os.path.expandvars(value.strip()))
            except FileNotFoundError:
                continue
            except OSError as exc:
                LOG.warning("读取启动器注册表失败 %s", exc)
    for folder in folders:
        for exe in ("Launcher.exe", "SilverPalaceLauncherCN.exe"):
            yield Path(folder.strip('"')) / exe
    for icon in icons:
        path, comma, index = icon.rpartition(",")
        if comma and index.strip().lstrip("-").isdigit():
            icon = path.rstrip()
        yield Path(icon.strip('"'))


def _valid_path(path):
    return (
        path.is_absolute() and path.name.casefold() in LAUNCHER_EXES and path.is_file()
    )


def _official(path):
    # 自动发现的路径可能来自用户可写的注册表或缓存。
    script = """
    $ErrorActionPreference = 'Stop'
    $file = Get-Item -LiteralPath $env:SP_LAUNCHER_CHECK
    $sig = Get-AuthenticodeSignature -LiteralPath $file.FullName
    if ($sig.Status -ne 'Valid' -or $file.VersionInfo.ProductName -ne 'SilverPalace Launcher' -or
        $sig.SignerCertificate.Subject -notmatch 'SERIALNUMBER=91310104MA7GFL126H(,|$)') { exit 1 }
    """
    shell = (
        Path(os.environ["SystemRoot"])
        / "System32/WindowsPowerShell/v1.0/powershell.exe"
    )
    # 避免 Windows PowerShell 加载 pwsh 的不兼容模块。
    env = os.environ.copy()
    env.pop("PSMODULEPATH", None)
    env["SP_LAUNCHER_CHECK"] = str(path)
    try:
        result = subprocess.run(
            [str(shell), "-NoProfile", "-NonInteractive", "-Command", script],
            env=env,
            creationflags=subprocess.CREATE_NO_WINDOW,
            timeout=15,
            check=False,
        )
    except (OSError, subprocess.TimeoutExpired) as exc:
        LOG.warning("无法核验启动器 %s: %s", path, exc)
        return False
    if result.returncode:
        LOG.warning("启动器签名或产品身份不匹配 %s", path)
        return False
    return True


def _cache_path(path):
    try:
        CACHE.parent.mkdir(parents=True, exist_ok=True)
        CACHE.write_text(str(path), encoding="utf8")
    except OSError as exc:
        LOG.warning("无法缓存启动器位置 %s", exc)


def launcher_path():
    override = os.environ.get("OK_SP_LAUNCHER_PATH", "").strip()
    if override:
        path = Path(override)
        if not _valid_path(path):
            raise RuntimeError("OK_SP_LAUNCHER_PATH 必须指向官方启动器的完整路径")
        if not _official(path):
            raise RuntimeError(
                "OK_SP_LAUNCHER_PATH 指定的启动器未通过签名或产品身份验证"
            )
        return path

    for path in dict.fromkeys(_registered_paths()):
        if _valid_path(path) and _official(path):
            _cache_path(path)
            return path
    try:
        path = Path(CACHE.read_text(encoding="utf8").strip())
    except FileNotFoundError:
        LOG.debug("尚未缓存启动器位置")
    except (OSError, UnicodeError) as exc:
        LOG.warning("无法读取启动器缓存 %s", exc)
    else:
        if _valid_path(path) and _official(path):
            return path
    raise RuntimeError("未找到可验证的官方启动器，请设置 OK_SP_LAUNCHER_PATH")


def game_running():
    import psutil

    return any(
        (p.info["name"] or "").casefold() == GAME_EXE.casefold()
        for p in psutil.process_iter(["name"])
    )


def restore(hwnd):
    import win32con
    import win32gui

    if win32gui.IsIconic(hwnd):
        win32gui.PostMessage(hwnd, win32con.WM_SYSCOMMAND, win32con.SC_RESTORE, 0)
        return True
    return False


def start_game():
    opened = False
    deadline = time.monotonic() + 600
    while time.monotonic() < deadline:
        if game_running():
            return
        info = _launcher_control()
        if info.get("ambiguous", False) or "launcher_found" not in info:
            raise RuntimeError(info.get("reason", "无法确认启动器窗口"))
        if not info["launcher_found"]:
            if not opened and not game_running():
                path = launcher_path()
                subprocess.Popen([str(path)], cwd=path.parent)
                opened = True
        else:
            opened = True
            if (
                "hwnd" in info
                and not restore(info["hwnd"])
                and info.get("startable", False)
            ):
                if game_running():
                    return
                result = _launcher_control(invoke=True)
                if not result.get("invoked", False):
                    raise RuntimeError(result.get("reason", "启动器点击失败"))
                return
        time.sleep(1)
    raise RuntimeError("启动器未就绪，请检查登录或更新进度")


def game_geometry():
    from src.windows import win32_window, win32gui

    window = game_window(
        win32_window.find_all_visible_windows(),
        win32gui.GetClassName,
        allow_missing=True,
    )
    if window and not restore(window[0]):
        _, _, width, height = win32gui.GetClientRect(window[0])
        if min(width, height) > 200:
            return window[0], width, height
    return None


def connect_task():
    from src.windows import connect_game, prepare_desktop

    prepare_desktop()

    running = game_running()
    if not running:
        start_game()
    deadline = time.monotonic() + (120 if running else 600)
    stable_since = None
    previous = None
    while time.monotonic() < deadline:
        current = game_geometry()
        if current != previous:
            previous = current
            stable_since = time.monotonic()
        if current and (running or time.monotonic() - stable_since >= 8):
            config = connect_game()
            install_task_entry(already_running=running)
            return config
        time.sleep(1)
    raise RuntimeError("等待白银之城窗口超时，未重复点击启动器")


def enter_game(interaction, task, *, already_running):
    from src.child_session_runtime import (
        TITLE_ENTRY_CENTER,
        TITLE_LOAD_TIMEOUT,
        _task_start_page,
        _title_entry_snapshot,
    )

    from src.daily_flow.frame_gate import FrameGate
    from src.daily_flow.modules.reward_ui import HOME, MENU
    from src.daily_flow.window_retry import (
        INTERRUPTIONS,
        WindowTemporarilyBlocked,
        wait_until_ready,
    )

    driver = interaction.foreground_input()
    try:
        deadline = time.monotonic() + TITLE_LOAD_TIMEOUT
        previous = None
        attempts = 0
        retry_at = 0

        gate = FrameGate()

        def next_frame():
            return gate.accept(
                task.next_frame(), task.executor, client_size=driver.size
            )

        def guard():
            driver.check()
            if not _title_entry_snapshot(next_frame(), task):
                raise RuntimeError("登录画面已变化，取消点击")

        def still_bound():
            # 失焦本身由 window_ready 报告；这里只让 F10、用户接管、窗口身份变化抛出。
            try:
                driver.check()
            except WindowTemporarilyBlocked:
                pass

        def recovered():
            from src.estate_live import window_ready

            # 与一键日常相同：只读等待原窗口连续 2 秒可用，并复查被遮挡的点击位置。
            return wait_until_ready(
                window_ready,
                check=still_bound,
                sleep=task.sleep,
                clock=time.monotonic,
                timeout=max(deadline - time.monotonic(), 0),
            )

        # 只有 WindowTemporarilyBlocked 可在原窗口恢复后继续；F10、用户接管、窗口身份
        # 变化等其他异常直接向外抛出。暂停与恢复沿用同一截止时间和点击次数。
        while time.monotonic() < deadline:
            try:
                driver.check()
                frame = next_frame()
                # 游戏已运行时，仅在标题页进入登录流程。
                if already_running:
                    if not _title_entry_snapshot(frame, task):
                        return
                    already_running = False
                page = _task_start_page(frame, task)
                if page in (HOME, MENU) and page == previous:
                    driver.check()
                    task.log_info(f"已确认游戏页面 {page}")
                    return
                previous = page
                if (
                    not page
                    and attempts < 2
                    and time.monotonic() >= retry_at
                    and _title_entry_snapshot(frame, task)
                ):
                    task.log_info("识别到标题页，等待 3 秒复核")
                    task.sleep(3)
                    driver.check()
                    if not _title_entry_snapshot(next_frame(), task):
                        continue
                    # 前台输入只在按下鼠标前抛出 WindowTemporarilyBlocked（LiveInput 的
                    # check/clickable/遮挡检查，ok-script 的 click 先调 clickable 再按下），
                    # 此时未发出点击，不计次。按下后的其他异常直接抛出，不会补点。
                    try:
                        driver.click_client("title_entry", TITLE_ENTRY_CENTER, guard)
                    except WindowTemporarilyBlocked:
                        task.log_info("进入点击前失焦或被遮挡，未发出点击")
                        raise
                    attempts += 1
                    retry_at = time.monotonic() + 10
                    task.log_info(f"已发送第 {attempts} 次进入点击，等待大世界或主菜单")
            except WindowTemporarilyBlocked:
                task.log_info("登录期间暂时失焦，等待原游戏窗口恢复")
                # 失焦前的识别作废，恢复后重新核对窗口并取新帧。
                previous = None
                if not recovered():
                    break
                continue
            task.sleep(1)
        if not attempts:
            raise RuntimeError(
                "未确认大世界或主菜单，且未发送进入点击，请检查游戏窗口是否在前台及登录状态"
            )
        raise RuntimeError("未确认大世界或主菜单，请检查登录或加载状态")
    finally:
        # 本函数的失焦记录不留给后续任务；硬停止记录保留。
        INTERRUPTIONS.blocked = None
        INTERRUPTIONS.blocked_point = None
        monitors = driver.hwnd_window.visible_monitors
        if driver in monitors:
            monitors.remove(driver)


def install_task_entry(*, already_running):
    from ok.task.TaskExecutor import TaskExecutor
    from src.child_session_runtime import _task_needs_title_entry
    from src.windows import focus_game

    original = TaskExecutor._prepare_task_for_run

    def prepare(executor, is_trigger_task):
        task = executor.current_task
        if is_trigger_task or not _task_needs_title_entry(task):
            return original(executor, is_trigger_task)
        # 仅为本次命令行启动接管首个游戏任务，后续手动任务沿用 OK 原流程。
        TaskExecutor._prepare_task_for_run = original
        wait_for_capture(executor)
        original(executor, is_trigger_task)
        interaction = executor.interaction
        hwnd = interaction.capture.hwnd_window.hwnd
        task.log_info(f"游戏截图已连接，切换前台 hwnd={hwnd}")
        focus_game(hwnd)
        enter_game(interaction, task, already_running=already_running)

    TaskExecutor._prepare_task_for_run = prepare


def wait_for_capture(executor):
    deadline = time.monotonic() + 10
    while time.monotonic() < deadline:
        executor.check_enabled()
        if executor.interaction is not None and executor.connected():
            return
        time.sleep(0.1)
    raise RuntimeError("等待游戏截图连接超时，未发送输入")
