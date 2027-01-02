"""普通桌面启动控制器连接成功后，由 OK 在所选任务之前执行登录。"""
from ok.task.exceptions import TaskDisabledException

from src import windows
from src.daily_flow.player_input import stopped_by_f10
from src.daily_flow.window_retry import hard_stop
from src.launcher import (
    UPDATE_RELAUNCH_FAILED,
    UPDATE_RESTART_REPEAT,
    UpdateRestart,
    enter_game,
    wait_for_game_exit,
)
from src.tasks.BaseSPTask import BaseSPTask, background_clicks
from src.windows import _start_game_device


class LauncherTask(BaseSPTask):
    connected_start = None

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        self.name = '启动白银之城'
        self.visible = False
        self.enable_after_start = True

    def _wants_background(self, interaction):
        # OK 先执行登录任务。跟随后面首个启用任务的输入方式，不能提前抢焦点。
        following = None
        queue = getattr(self.executor, 'onetime_task_queue', None)
        if isinstance(queue, list):
            with self.executor.lock:
                following = next((item for item in queue if item is not self and item.enabled), None)
        wants_background = getattr(following, 'wants_background', None)
        global_post = background_clicks(interaction)
        return (
            (global_post or (callable(wants_background) and wants_background() is True))
            and hasattr(interaction, 'background_input')
        )

    def _enter(self, *, restarted=False, probe=None):
        # 冷启动时，框架首次调用 on_run 后才会绑定游戏的交互对象。
        interaction = self.executor.interaction
        interaction.on_run()
        kwargs = {'already_running': self.already_running}
        if probe is not None:
            kwargs['probe'] = probe
        if restarted:
            kwargs['allow_update_restart'] = False
        if self._wants_background(interaction):
            self.info_set('登录检查', '后台 PostMessage')
            return enter_game(interaction, self, background=True, **kwargs)
        window = interaction.capture.hwnd_window
        if not window.is_foreground():
            window.bring_to_front()
        return enter_game(interaction, self, **kwargs)

    def confirm_connected(self, connection):
        """在与正常登录相同的置前和输入检查之后，只读确认一张新帧。"""
        return self._enter(probe=connection)

    def _task_stopped(self, controller):
        if not self.enabled or self.paused or getattr(self.executor, 'paused', False):
            return True
        exit_event = getattr(controller, 'exit_event', None)
        return bool(exit_event is not None and exit_event.is_set())

    def _start_cancelled(self, controller):
        if self._task_stopped(controller):
            return True
        check_cancelled = getattr(controller, '_cancelled', None)
        return bool(callable(check_cancelled) and check_cancelled())

    def run(self):
        from ok import og
        from src.config import child_selected
        # 子会话已由 OK 的 start_device 连接，不能再次启动宿主游戏。
        if child_selected(getattr(og, 'device_manager', None)):
            return
        connection, self.connected_start = self.connected_start, None
        controller = self._app.start_controller
        try:
            options = {'connection': connection} if connection is not None else {}
            if not _start_game_device(controller, task=self, **options):
                raise TaskDisabledException('游戏启动已取消或超时')
            if connection is not None and connection.confirmed:
                return
            result = self._enter()
            if not isinstance(result, UpdateRestart):
                return
            controller._oksp_update_restart = True
            self.info_set('登录检查', '更新完成，等待游戏退出后重启')
            wait_for_game_exit(
                result.identity,
                self,
                exited=windows._game_exited,
                cancelled=lambda: self._start_cancelled(controller),
                f10_pressed=windows._f10_pressed,
            )
            # 原进程已确认退出，清除上一轮启动的短时冷却，沿用现有启动流程重启一次。
            for attr in ('_oksp_last_launch', '_oksp_last_play'):
                if isinstance(getattr(controller, attr, None), (int, float)):
                    setattr(controller, attr, -999.0)
            if not _start_game_device(controller, task=self):
                if stopped_by_f10(self) or windows._f10_pressed():
                    raise hard_stop('按下 F10，停止本次前台操作')
                if self._task_stopped(controller):
                    raise TaskDisabledException('游戏启动已取消或超时')
                raise RuntimeError(UPDATE_RELAUNCH_FAILED)
            if isinstance(self._enter(restarted=True), UpdateRestart):
                raise RuntimeError(UPDATE_RESTART_REPEAT)
        except Exception:
            # OK 默认在单项失败后继续取队列，登录失败时不能继续运行日常。
            self.executor.pause()
            for task in self.executor.onetime_tasks:
                if task is not self and task.enabled:
                    task.disable()
            raise
        finally:
            controller._oksp_update_restart = False
