"""普通桌面 GUI 和命令行共用的标题页登录。"""
import time

from src import game_start


def _global_title_point(boxes):
    """按简中标题和侧栏识别。区服栏只核对布局，不匹配区服名称。"""
    from src.child_session_runtime import TITLE_ENTRY_CENTER
    labels = set()
    server_labels = 0
    prompts = []
    for b in boxes:
        name = ''.join(b.name.split())
        x, y = b.x + b.width / 2, b.y + b.height / 2
        if 1800 < x < 1910 and 210 < y < 620 and name in ('公告', '设置', '登出', '修复'):
            labels.add(name)
        elif (860 < x < 1060 and 850 < y < 920 and 0 < b.width <= 360 and 0 < b.height <= 50):
            server_labels += 1
        elif 820 < x < 1100 and 400 < y < 560 and name == '白银之城':
            labels.add(name)
        elif name.upper() == 'CLICKTOSTART':
            prompts.append(b)
        elif b.x < 1650 and b.x + b.width > 270 and b.y < 975 and b.y + b.height > 140:
            return None
    if server_labels > 1 or len(labels) != 5:
        return None
    if prompts:
        # 区服条在提示下方；国内标题判定会把它当弹窗，独立检查提示范围。
        if len(prompts) != 1:
            return None
        b = prompts[0]
        if (b.confidence >= .9 and b.x >= 640 and b.x + b.width <= 1280
                and 580 < b.y and b.y + b.height < 840 and b.width >= 100 and b.height >= 12):
            return (round(b.x + b.width / 2), round(b.y + b.height / 2))
        return None
    # 提示未出现时，仍需看到唯一的区服栏，避免把加载过程当作可唤醒的标题。
    return TITLE_ENTRY_CENTER if server_labels else None


def login_target(task, frame):
    """识别标题入口，返回点击位置和是否为国际服。"""
    from src.child_session_runtime import TITLE_ENTRY_CENTER, _title_screen

    state, boxes = _title_screen(frame, task)
    if state == 'title':
        return TITLE_ENTRY_CENTER, False
    if state == 'other' and (point := _global_title_point(boxes)):
        return point, True


def click_login(task, target, gate, size):
    """核对绑定的客户端与标题页一致，再复用启动流程的点击保护。"""
    from src.daily_flow.key_runtime import foreground_input

    point, international = target
    with foreground_input(task) as driver:
        if game_start._global_install(driver.identity.path) != international:
            return False
        if driver.size != size:
            raise RuntimeError("登录时客户区尺寸变化，取消点击")
        return _click_title(task, driver, gate, point, international)


def _title_target(frame, task, international):
    from src.child_session_runtime import TITLE_ENTRY_CENTER, _title_entry_snapshot, _title_screen

    if international:
        state, boxes = _title_screen(frame, task)
        return _global_title_point(boxes) if state == 'other' else None
    return TITLE_ENTRY_CENTER if _title_entry_snapshot(frame, task) else None


def _click_title(task, driver, gate, point, international):
    """延迟后和按下前分别用新帧确认同一个标题入口。"""
    from src.daily_flow.window_retry import WindowTemporarilyBlocked

    class TitleChanged(Exception):
        """国际服特效可能短暂遮住入口。"""

    def matches():
        driver.check()
        frame = gate.accept(task.next_frame(), task.executor, client_size=driver.size)
        current = _title_target(frame, task, international)
        return current and max(abs(a - b) for a, b in zip(current, point)) <= 8

    def guard():
        if not matches():
            if international:
                raise TitleChanged
            raise RuntimeError("登录画面已变化，取消点击")

    task.log_info("识别到标题页，等待 3 秒复核")
    task.sleep(3)
    if not matches():
        return False
    try:
        driver.click_client("title_entry", point, guard)
    except TitleChanged:
        return False
    except WindowTemporarilyBlocked:
        task.log_info("进入点击前失焦或被遮挡，未发出点击")
        raise
    return True


def enter_game(interaction, task, *, already_running):
    from src.child_session_runtime import TITLE_LOAD_TIMEOUT, _task_start_page
    from src.daily_flow.frame_gate import FrameGate
    from src.daily_flow.window_retry import (
        INTERRUPTIONS,
        WindowTemporarilyBlocked,
        wait_until_ready,
    )

    driver = interaction.foreground_input()
    international = game_start._global_install(getattr(getattr(driver, 'identity', None), 'path', None))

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
                    if not _title_target(frame, task, international):
                        return
                    already_running = False
                page = _task_start_page(frame, task)
                if page and page == previous:
                    driver.check()
                    task.log_info(f"已确认游戏页面 {page}")
                    return
                previous = page
                if (
                    not page
                    and attempts < 2
                    and time.monotonic() >= retry_at
                    and (point := _title_target(frame, task, international))
                ):
                    if not _click_title(task, driver, gate, point, international):
                        continue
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
