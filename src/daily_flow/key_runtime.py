"""持键生命周期与非阻塞停止检查，供各任务复用。"""
from contextlib import ExitStack, contextmanager
from time import monotonic, sleep


def hold_keys(controller, keys, seconds, guard, release_when=None):
    # 释放不要求窗口仍在前台。某一键释放异常也要继续释放其余键。
    with ExitStack() as held:
        for key in keys:
            guard()
            control, code = controller(key)
            held.callback(control.release, code)
            control.press(code)
        end = monotonic() + seconds
        while monotonic() < end:
            guard()
            if release_when and release_when():
                break
            sleep(min(.005 if release_when else .025, max(0, end-monotonic())))


def check_key_runtime(task):
    # OK 的 check_enabled() 默认会等暂停结束，持键期间必须使用非阻塞检查。
    executor = task.executor
    event = getattr(executor, 'exit_event', None)
    if event is not None and event.is_set():
        raise RuntimeError('助手正在退出，已停止活动按键')
    if getattr(task, 'paused', False) or getattr(executor, 'paused', False):
        raise RuntimeError('活动已暂停，停止按键')
    executor.check_enabled(check_pause=False)


@contextmanager
def foreground_input(task):
    """临时使用当前会话的前台驱动，退出时释放输入并移除窗口监听。"""
    driver = task.executor.interaction.foreground_input()
    try:
        yield driver
    finally:
        driver.on_destroy()
        monitors = driver.hwnd_window.visible_monitors
        if driver in monitors:
            monitors.remove(driver)


def return_to_world_step(task):
    """用当前会话的输入驱动按一次 Esc，复核任务状态和窗口绑定。"""
    with foreground_input(task) as driver:
        def guard():
            check_key_runtime(task)
            driver.check()

        driver.send_reward_esc(guard)
