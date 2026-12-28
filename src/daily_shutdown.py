"""普通桌面的一键日常收尾。先结束启动器，避免游戏退出触发 OK 提前退出。"""
import logging
import time

from src.daily_flow.player_input import f10_down, take_f10
from src.game_start import close_launcher_enabled, kill_official_launchers

SWITCH = '一键日常完成后关闭游戏和助手'
logger = logging.getLogger('ok')


def capture_daily_game(og):
    try:
        config = getattr(og, 'global_config', None)
        if config is not None and config.get_config('高级').get(SWITCH) is True:
            from src.windows import _capture_bound_game_info
            return _capture_bound_game_info(require_launcher_root=False)
    except Exception:
        logger.exception('一键日常无法绑定游戏，跳过自动退出')
    return None


def finish_daily(og, bound, report):
    # 关闭进程前也独立核对，不能只信任编排器先前给出的 overall_status。
    report.reconcile_completion()
    if (not bound or report.overall_status != 'completed' or report.pending
            or getattr(report, 'round_stopped', False)):
        logger.info('一键日常未完整完成，保留游戏和助手')
        return
    shutdown_bound_game(og, bound)


def _still_current(og, bound, *, check_launcher=False):
    from src.start_queue import onetime_tasks
    executor = getattr(og, 'executor', None)
    if executor is None or executor.exit_event.is_set():
        return False
    current = executor.current_task
    def active():
        return (current is not None and executor.current_task is current and current.enabled
                and not getattr(current, 'paused', False) and not getattr(executor, 'paused', False)
                and not executor.exit_event.is_set()
                and not any(task is not current for task in onetime_tasks(executor)))

    if not active():
        return False
    if take_f10(current) or f10_down():
        return False
    current_game = capture_daily_game(og)
    if not current_game or any(key not in bound or bound[key] != current_game.get(key)
                               for key in ('hwnd', 'pid', 'create_time', 'session_id', 'game_path')):
        return False
    if check_launcher and (not bound.get('launcher_root')
                           or current_game.get('launcher_root') != bound['launcher_root']):
        return False
    # 窗口身份核验期间也可能按下 F10；复用常驻任务记录的本轮短按。
    return active() and not (take_f10(current) or f10_down())


def shutdown_bound_game(og, bound):
    if not bound:
        return
    try:
        import psutil
        from ok.core.events import communicate
        executor = getattr(og, 'executor', None)
        current = getattr(executor, 'current_task', None)
        started = getattr(current, 'start_time', None)
        stopped = False

        def cancelled(*, check_launcher=False):
            nonlocal stopped
            # take_f10 会取走短按记录，一旦读到取消，本轮余下所有关闭操作都不得继续。
            stopped = (stopped or getattr(og, 'executor', None) is not executor
                       or getattr(executor, 'current_task', None) is not current
                       or getattr(current, 'start_time', None) is not started
                       or not _still_current(og, bound, check_launcher=check_launcher))
            return stopped

        if cancelled():
            logger.warning('自动退出已取消、任务已停止或游戏窗口已切换，保留现场')
            return
        game = psutil.Process(bound['pid'])
        if game.create_time() != bound['create_time']:
            return
        if bound.get('launcher_root') and close_launcher_enabled(og):
            # 助手通过 startfile 拉起的官方启动器也属于本轮。仍需路径、会话、创建时间核验。
            for attempt in range(2):
                if cancelled(check_launcher=True):
                    return
                if not close_launcher_enabled(og):
                    break
                killed = kill_official_launchers(
                    bound_game=bound, include_started=True,
                    cancelled=lambda: cancelled(check_launcher=True) or not close_launcher_enabled(og))
                logger.info('一键日常退出前清理启动器，第 %s 次结束 %s', attempt + 1, killed)
                if cancelled():
                    return
                if attempt == 0:
                    time.sleep(0.35)
        if cancelled():
            return
        game.kill()
        logger.info('一键日常完成，已关闭绑定游戏 pid=%s', bound['pid'])
        game.wait(timeout=5)
        communicate.quit.emit()
    except Exception:
        logger.exception('一键日常自动退出未完成，停止后续关闭操作')
