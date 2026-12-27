"""普通桌面的一键日常收尾。先结束启动器，避免游戏退出触发 OK 提前退出。"""
import logging
import time

from src.game_start import close_launcher_enabled, kill_official_launchers

SWITCH = '一键日常完成后关闭游戏和助手'
logger = logging.getLogger('ok')


def capture_daily_game(og):
    try:
        config = getattr(og, 'global_config', None)
        if config is not None and config.get_config('高级').get(SWITCH) is True:
            from src.windows import _capture_bound_game_info
            return _capture_bound_game_info()
    except Exception:
        logger.exception('一键日常无法绑定游戏，跳过自动退出')
    return None


def finish_daily(og, bound, report):
    if (not bound or report.overall_status != 'completed' or report.pending
            or getattr(report, 'round_stopped', False)):
        logger.info('一键日常未完整完成，保留游戏和助手')
        return
    shutdown_bound_game(og, bound)


def _still_current(og, bound):
    from src.start_queue import onetime_tasks
    executor = getattr(og, 'executor', None)
    if executor is None or executor.exit_event.is_set():
        return False
    current = executor.current_task
    if not current or not current.enabled or any(task is not current for task in onetime_tasks(executor)):
        return False
    return capture_daily_game(og) == bound


def shutdown_bound_game(og, bound):
    if not bound:
        return
    try:
        import psutil
        from ok.core.events import communicate
        if not _still_current(og, bound):
            logger.warning('自动退出已关闭或游戏窗口已切换，取消退出')
            return
        game = psutil.Process(bound['pid'])
        if game.create_time() != bound['create_time']:
            return
        if close_launcher_enabled(og):
            # 助手通过 startfile 拉起的官方启动器也属于本轮。仍需路径、会话、创建时间核验。
            for attempt in range(2):
                killed = kill_official_launchers(
                    bound_game=bound, include_started=True,
                    cancelled=lambda: not close_launcher_enabled(og) or not _still_current(og, bound))
                logger.info('一键日常退出前清理启动器，第 %s 次结束 %s', attempt + 1, killed)
                if attempt == 0:
                    time.sleep(0.35)
        if not _still_current(og, bound):
            return
        logger.info('一键日常完成，关闭绑定游戏 pid=%s', bound['pid'])
        game.kill()
        game.wait(timeout=5)
        communicate.quit.emit()
    except Exception:
        logger.exception('一键日常自动退出未完成，停止后续关闭操作')
