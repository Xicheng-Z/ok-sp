"""Shared launcher metadata and read-only control data. No session or input driver."""

LAUNCHER_TITLE = "白银之城"
LAUNCHER_NAMES = ("Launcher.exe", "SilverPalaceLauncherCN.exe", "SilverPalaceLauncherGlobal.exe")
LAUNCHER_EXES = {name.casefold() for name in LAUNCHER_NAMES}
GLOBAL_ROOT = "silverpalacelauncherglobal"
GLOBAL_GAMES = "silverpalacegamesglobal"  # 国际服启动器安装游戏的目录，与启动器目录分开
EPIC_ROOT = "silverpalacelauncherepic"
EPIC_GAME_DIR = "silver palace epic"
CN_ROOT = "silverpalacelaunchercn"
TAPTAP_ROOT = ("pc games", "754910", "taptap")  # TapTap 国服把启动器和游戏都放在这三级目录下


def global_install(game_path):
    """只匹配完整目录名，避免把备份目录或相似文件名当成国际服。"""
    if not game_path:
        return False
    parts = str(game_path).replace('\\', '/').casefold().split('/')
    return any(name in parts for name in (GLOBAL_ROOT, GLOBAL_GAMES, EPIC_ROOT, EPIC_GAME_DIR))


def _edition_flags(path_or_exe, title=""):
    parts = [part for part in str(path_or_exe or "").replace('\\', '/').casefold().split('/') if part]
    base = parts[-1] if parts else ""
    has_global = (GLOBAL_ROOT in parts or EPIC_ROOT in parts or EPIC_GAME_DIR in parts
                  or base == GLOBAL_ROOT + ".exe"
                  or "global" in str(title or "").casefold())
    has_cn = CN_ROOT in parts or base == CN_ROOT + ".exe"
    return has_global, has_cn


def launcher_edition_conflict(path_or_exe, title=""):
    """路径或文件名同时出现国服与国际服标识时为 True。"""
    has_global, has_cn = _edition_flags(path_or_exe, title)
    return has_global and has_cn


def launcher_edition(path_or_exe, title=""):
    """返回 'global'、'cn' 或 None（通用名且无明确归属）。"""
    has_global, has_cn = _edition_flags(path_or_exe, title)
    if has_global and not has_cn:
        return "global"
    if has_cn and not has_global:
        return "cn"
    return None


def client_edition(game_path):
    """已绑定的游戏属于 'cn' 还是 'global'，认不出或自相矛盾时为 None。

    TapTap 国服和国际服独立版的游戏不在官方启动器目录里，launcher_edition 认不出。
    那个函数还用来核对启动器，不能在那里放宽。"""
    parts = str(game_path or "").replace('\\', '/').casefold().split('/')
    size = len(TAPTAP_ROOT)
    taptap = any(tuple(parts[i:i + size]) == TAPTAP_ROOT for i in range(len(parts)))
    has_global, has_cn = _edition_flags(game_path)
    has_global = has_global or global_install(game_path)
    has_cn = has_cn or taptap
    if has_global == has_cn:  # 都没有，或同时像国服和国际服
        return None
    return "global" if has_global else "cn"


def launcher_button_status(button, uia, api):
    """Qt GameStatusButton 的文字在直接子控件上，矩形为屏幕坐标。"""
    children = button.FindAll(api.TreeScope_Children, uia.CreateTrueCondition())
    labels = []
    for index in range(children.Length):
        try:
            name = (children.GetElement(index).CurrentName or "").strip()
            if name:
                labels.append(name)
        except Exception:
            pass
    rect = button.CurrentBoundingRectangle
    return " ".join(labels), rect


def launcher_button_center(rect):
    return ((int(rect.left) + int(rect.right)) // 2,
            (int(rect.top) + int(rect.bottom)) // 2)
