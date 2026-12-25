"""白银之城任务共用的页面判断。"""
from ok import BaseTask

from src.daily_flow.key_runtime import return_to_world_step
from src.daily_flow.modules.reward_ui import HOME, MENU
from src.resolution import normalize_frame


class BaseSPTask(BaseTask):
    def main_page(self, frame=None, mode='roam'):
        """默认读取框架当前帧。仅返回大世界或主菜单，无法确认时返回 None。"""
        from src.daily_flow.modules import pc_ui

        if frame is None:
            frame = self.frame
        if frame is None:
            return None
        page = pc_ui.read_pc(frame, self, self.executor.feature_set, mode).page
        return page if page in (HOME, MENU) else None

    def in_world(self, frame=None, mode='roam'):
        """判断当前帧是否在大世界。"""
        return self.main_page(frame, mode) == HOME

    def in_menu(self, frame=None, mode='roam'):
        """判断当前帧是否在主菜单第一页。"""
        return self.main_page(frame, mode) == MENU

    def ensure_main(self, esc=True, time_out=30):
        """等待大世界稳定出现。esc=False 时仍处理标题页。"""
        if not self.wait_until(lambda: self.is_main(esc), time_out=time_out, settle_time=0.25):
            raise RuntimeError('等待回到大世界超时')

    def is_main(self, esc=True):
        """检查当前帧，允许返回时对主菜单和未识别页面限频按 Esc。"""
        frame = self.frame
        if frame is None:
            return False
        page = self.main_page(normalize_frame(frame))
        if page == HOME:
            return True
        if page != MENU and self.check_login(frame):
            return False
        if esc and self.check_interval(2):
            return_to_world_step(self)
        return False

    def check_login(self, frame=None):
        """识别并处理标题页。返回 True 表示本轮不要再按 Esc。"""
        from src.child_session_runtime import ChildSessionAdapter
        from src.daily_flow.frame_gate import FrameGate
        from src.launcher import click_login, login_target

        frame = self.frame if frame is None else frame
        if frame is None:
            return False
        gate = FrameGate()
        target = login_target(self, gate.accept(frame, self.executor))
        if not target:
            return False
        # 子会话由 TitleEntry 处理，不能激活宿主窗口。
        if isinstance(self.executor.interaction, ChildSessionAdapter):
            return True
        if not self.hwnd.is_foreground():
            self.ensure_in_front()
            self.sleep(2)
        if click_login(self, target, gate, frame.shape[:2][::-1]):
            self.sleep(3)
        return True
