"""普通桌面 GUI 和命令行共用的标题页登录。"""
import time

from src import game_start
from src.daily_flow.frame_gate import FrameGate
from src.daily_flow.window_retry import INTERRUPTIONS, WindowTemporarilyBlocked, wait_until_ready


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
            return b.center()
        return None
    # 提示未出现时，仍需看到唯一的区服栏，避免把加载过程当作可唤醒的标题。
    return TITLE_ENTRY_CENTER if server_labels else None


class TitleChanged(Exception):
    """国际服标题特效可能短暂遮住提示。"""


class Login:
    """一次启动的登录检查，失焦恢复后沿用原有时限和点击次数。"""

    def __init__(self, task, driver, already_running):
        self.task = task
        self.driver = driver
        self.already_running = already_running
        self.international = game_start._global_install(getattr(getattr(driver, 'identity', None), 'path', None))
        self.gate = FrameGate()
        self.previous = None
        self.attempts = 0
        self.retry_at = 0

    def ensure_main(self):
        from src.child_session_runtime import TITLE_LOAD_TIMEOUT

        deadline = time.monotonic() + TITLE_LOAD_TIMEOUT
        while (remaining := deadline - time.monotonic()) > 0:
            try:
                if self.task.wait_until(self.is_main, time_out=remaining, settle_time=0,
                                        pre_action=self.driver.check, post_action=lambda: self.task.sleep(1)):
                    return
                break
            except WindowTemporarilyBlocked:
                self.task.log_info("登录期间暂时失焦，等待原游戏窗口恢复")
                from src.estate_live import window_ready
                self.previous = None
                if not wait_until_ready(window_ready, check=self.still_bound, sleep=self.task.sleep,
                                        clock=time.monotonic, timeout=max(deadline - time.monotonic(), 0)):
                    break
        if not self.attempts:
            raise RuntimeError("未确认大世界或主菜单，且未发送进入点击，请检查游戏窗口是否在前台及登录状态")
        raise RuntimeError("未确认大世界或主菜单，请检查登录或加载状态")

    def is_main(self):
        from src.child_session_runtime import _task_start_page

        frame = self.gate.accept(self.task.frame, self.task.executor, client_size=self.driver.size)
        point = self.title_target(frame) if self.already_running else None
        if self.already_running and not point:
            return True
        self.already_running = False
        page = _task_start_page(frame, self.task)
        if page and page == self.previous:
            self.driver.check()
            self.task.log_info(f"已确认游戏页面 {page}")
            return True
        self.previous = page
        if not page:
            self.check_login(frame, point)
        return False

    def check_login(self, frame, point=None):
        if self.attempts >= 2 or time.monotonic() < self.retry_at:
            return
        point = point or self.title_target(frame)
        if not point:
            return
        self.task.log_info("识别到标题页，等待 3 秒复核")
        self.task.sleep(3)
        if not self.matches(point):
            return
        try:
            self.driver.click_client("title_entry", point, lambda: self.guard(point))
        except TitleChanged:
            return
        except WindowTemporarilyBlocked:
            self.task.log_info("进入点击前失焦或被遮挡，未发出点击")
            raise
        self.attempts += 1
        self.retry_at = time.monotonic() + 10
        self.task.log_info(f"已发送第 {self.attempts} 次进入点击，等待大世界或主菜单")

    def title_target(self, frame):
        from src.child_session_runtime import TITLE_ENTRY_CENTER, _title_entry_snapshot, _title_screen

        if self.international:
            state, boxes = _title_screen(frame, self.task)
            return _global_title_point(boxes) if state == 'other' else None
        return TITLE_ENTRY_CENTER if _title_entry_snapshot(frame, self.task) else None

    def matches(self, point):
        self.driver.check()
        frame = self.gate.accept(self.task.next_frame(), self.task.executor, client_size=self.driver.size)
        current = self.title_target(frame)
        return current and max(abs(a - b) for a, b in zip(current, point)) <= 8

    def guard(self, point):
        if not self.matches(point):
            if self.international:
                raise TitleChanged
            raise RuntimeError("登录画面已变化，取消点击")

    def still_bound(self):
        try:
            self.driver.check()
        except WindowTemporarilyBlocked:
            pass  # window_ready 负责报告失焦，F10 和窗口身份变化仍立即中止。


def enter_game(interaction, task, *, already_running):
    driver = interaction.foreground_input()
    try:
        Login(task, driver, already_running).ensure_main()
    finally:
        INTERRUPTIONS.blocked = None
        INTERRUPTIONS.blocked_point = None
        monitors = driver.hwnd_window.visible_monitors
        if driver in monitors:
            monitors.remove(driver)
