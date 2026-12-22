"""启动阶段的调窗判断（#144）。不导入 Windows 或 OK，调窗与取帧由 src.windows 执行。

顺序：核实窗口身份 → 调窗（最多一次）→ 句柄、客户区和连续新帧尺寸一致 → 才允许开始任务。
没有 --resize 且自动调窗关闭时不改变窗口，只说明原因。
"""
from src.daily_flow.frame_gate import FrameGate
from src.resolution import supported_size, unsupported_reason

CONFIRM_FRAMES = 2      # 调窗后须连续取得的新帧数
CONFIRM_SECONDS = 10.0  # 调窗后等待客户区与截图一致的时限，另加窗口稳定时间

READY, RESIZE, BLOCKED = 'ready', 'resize', 'blocked'
KEEP_HINT = ('自动调窗已关闭，未改动游戏窗口。请在游戏内改为 1280×720 至 3840×2160 的 16:9 无黑边窗口，'
             '或在「基本设置」开启「自动调整游戏分辨率」后重新点击开始。')


def requested_size(og):
    """--resize 指定的客户区尺寸；未指定时为 None。"""
    args = getattr(getattr(og, 'ok', None), 'args', None) or {}
    return args.get('resize') or None


def auto_resize_enabled(og):
    """OK「基本设置」中的自动调窗开关。读不到时按关闭处理。"""
    config = getattr(og, 'global_config', None)
    return config is not None and config.get_config('Basic Options').get('Auto Resize Game Window') is True


def release_enforced_size(window):
    """启动未成功时取消 OK 的尺寸保持，避免后台线程继续调整未核实的窗口。

    OK 3.0.26 的 HwndWindow.enforce_size 没有对应的取消接口，只能清空它的字段。"""
    if getattr(window, '_enforced_size', None) is not None:
        window._enforced_size = None


def _text(size):
    return f'{size[0]}×{size[1]}'


class StartupResize:
    """一次开始点击中的调窗状态。requested 为 --resize 尺寸，auto_enabled 返回自动调窗是否开启。"""

    def __init__(self, requested=None, auto_enabled=lambda: False):
        if requested is not None:
            requested = tuple(requested)
            reason = unsupported_reason(requested)
            if reason:
                raise RuntimeError(f'--resize 指定的尺寸不受支持：{reason}。未改动游戏窗口，未运行任务。')
        self.requested = requested
        self.auto_enabled = auto_enabled
        self.expected = None  # 调窗后应保持的客户区；None 表示本次没有调窗
        self.reason = ''
        self._deadline = None
        self._gate, self._fresh = FrameGate(), 0

    def _not_confirmed(self, reason):
        self._fresh = 0
        self.reason = reason
        return False

    def plan(self, size):
        """按已核实窗口的客户区决定下一步；BLOCKED 时原因见 reason。"""
        if self.expected is not None:
            if size == self.expected:
                return READY
            self._not_confirmed(f'客户区为 {_text(size)}，与调窗目标 {_text(self.expected)} 不一致')
            return BLOCKED
        if self.requested is not None:
            return RESIZE
        reason = unsupported_reason(size)
        if reason is None:
            return READY
        if self.auto_enabled():
            return RESIZE
        self.reason = f'{reason}。{KEEP_HINT}'
        return BLOCKED

    def window_agrees(self, window, target):
        """OK 记录的句柄和客户区与刚核实的窗口一致。不一致时原生调窗会按旧尺寸判断。"""
        if (window.hwnd, window.width, window.height) == (target.hwnd, *target.size):
            return True
        return self._not_confirmed('窗口信息尚未更新，请保持游戏窗口完整显示在主屏幕上')

    def resized(self, size, now, stable_for):
        """调窗后重新核实窗口得到的客户区。不采用原生返回值：它只比较外框，不看客户区。"""
        done = size == self.requested if self.requested is not None else supported_size(size)
        if not done:
            wanted = f'目标 {_text(self.requested)}，' if self.requested is not None else ''
            raise RuntimeError(f'调窗失败，{wanted}客户区仍为 {_text(size)}。可能是屏幕放不下或游戏拒绝，'
                               '请在游戏内调整分辨率。未运行任务。')
        self.expected = size
        self._deadline = now + stable_for + CONFIRM_SECONDS

    def confirm(self, window, target, grab):
        """调过窗时，每次取一张新帧核对，连续 CONFIRM_FRAMES 张一致才返回 True。"""
        if self.expected is None:
            return True
        if not self.window_agrees(window, target):
            return False
        try:
            frame = grab()
        except Exception:  # OK 的 CaptureException 直接继承 Exception；与取不到画面同样处理
            frame = None
        try:
            self._gate.accept(frame, client_size=target.size)
        except RuntimeError as exc:
            return self._not_confirmed(str(exc))
        self._fresh += 1
        self.reason = '等待调窗后的画面稳定'
        return self._fresh >= CONFIRM_FRAMES

    def check_deadline(self, now):
        """超过时限仍未确认时停止，不带着旧尺寸继续。"""
        if self._deadline is not None and now >= self._deadline and self._fresh < CONFIRM_FRAMES:
            raise RuntimeError(f'调窗后未能确认窗口与截图尺寸一致，未运行任务。{self.reason}')
