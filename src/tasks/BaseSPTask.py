"""白银之城任务共用的取画面和页面判断。"""
from ok import BaseTask

from src.daily_flow import mode_prompt, reward_budget
from src.daily_flow.modules.reward_ui import HOME, MENU


def start_energy_run(task):
    """独立入口取得运行权后，读已加载的日常配置，本轮只新建账本，不借用上一次的余额。"""
    if getattr(task, 'within', None):
        return
    executor = task.executor
    find = getattr(executor, 'get_task_by_class_name', None)
    daily = find('DailyUnifiedTask') if callable(find) else None
    if callable(find) and getattr(daily, 'config', None) is None:
        raise RuntimeError('未找到日常的精力与体力药设置，已停止本轮')
    if not isinstance(getattr(daily, 'config', None), dict):
        # 兼容只提供任务列表的执行器。没有任务注册表时沿用新安装的限制。
        daily = next((t for t in getattr(executor, 'onetime_tasks', ())
                      if type(t).__name__ == 'DailyUnifiedTask'), None)
    config = daily.config if daily is not None else reward_budget.DEFAULTS
    task.energy_config = config
    task.shared_budget = reward_budget.SharedBudget.start(config)
    task._sp_bottles = 0
    task._sp_unspent = None


def background_clicks(interaction) -> bool:
    """当前交互对象是否启用全局后台点击，不含任务自己的后台开关。"""
    return getattr(interaction, 'post_enabled', lambda: False)() is True


def stop_for_camera(task, name):
    from ok.task.exceptions import TaskDisabledException
    task.log_warning(f'{name}可能需要转视角，后台点击不支持。请在左上角窗口菜单选择「前台键鼠」后重试。',
                     notify=True, screenshot=False)
    raise TaskDisabledException()


class BaseSPTask(BaseTask):
    def next_frame(self):
        """取新画面。「模式切换」弹窗随时会自己弹出来，各任务都从这里取画面，所以只在这里关掉它。"""
        return mode_prompt.next_frame(self, super().next_frame)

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

    def exit_after_task_enabled(self) -> bool:
        """检查任务、执行器或任务配置中是否启用了「完成后退出」。"""
        return bool(getattr(self, 'exit_after_task', False)
                    or getattr(self.executor, 'exit_after_task', False)
                    or getattr(self, 'config', {}).get('Exit After Task'))
