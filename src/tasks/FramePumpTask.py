"""常驻取帧任务：开启「启用模糊」后，按框架的模糊间隔取帧，使 blur_area 的模糊叠加保持刷新。

ok-script 的 blur 叠加依赖 executor 取帧来刷新；本任务只在叠加需要新画面时取帧、
不识别、不输入，默认启用但不在任务列表显示，避免打扰用户。
"""
from time import monotonic

from ok import TriggerTask

POLL, IDLE_POLL = .02, .2  # 开启、关闭模糊时，多久看一次是否需要取帧


class FramePumpTask(TriggerTask):
    requires_foreground = False

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        self.name = '模糊保持'
        self.description = '持续取帧以刷新 UID 模糊叠加（无识别、无输入）。'
        self.visible = False
        self.default_config['_enabled'] = True

    def should_trigger(self):
        """与 OK 的 BlurOverlayProcessor.next_frame 条件相同：它会丢弃的画面不取。"""
        blur = self.executor.blur_overlay_processor
        if blur is None:
            return False
        enabled = blur.enabled()
        self.trigger_interval = POLL if enabled else IDLE_POLL  # 执行器空闲时按它决定等多久
        super().should_trigger()  # 记录这次检查的时间
        if not enabled or not blur.visible:
            return blur.overlay_active  # 再送一张画面，让它清除叠加
        return monotonic() - blur.last_submitted >= max(0., float(blur.interval()))

    def run(self):
        self.next_frame()  # 驱动 executor 取帧，刷新 blur overlay
        return False  # 保持轮转，不结束
