"""实时辅助：开着就一直看画面，出现战斗才动手，结束后继续等。

玩家动键盘或鼠标就让开，松手约一秒后再接手。只在游戏窗口位于前台时工作；F10 停止全部实时辅助。"""
from ok import TriggerTask
from ok.ui.qt.kit import icon

from src import task_settings
from src.daily_flow.actions import acquire_window_lease
from src.daily_flow.journal import ActionJournal
from src.daily_flow.modules import combat
from src.daily_flow.player_input import player_idle, PlayerInput
from src.daily_flow.window_retry import INTERRUPTIONS, RetryExhausted, WindowTemporarilyBlocked
from src.tasks.CombatTask import CombatTask

QUIET = 1.         # 玩家松手多少秒后才接手
FIGHT_LOST = 8.    # 战斗画面消失多少秒算打完；大招演出实测约 6 秒，太短会重复接手并多按一次锁敌
# 只让开、不算出错：玩家在操作、窗口被挡或切走、单场到时间、用户暂停。其余错误照常停止并报告。
YIELD = ('手动', '按键或鼠标', '光标', '鼠标不在', '窗口失焦', '不在前台', '切换到前台', '允许切到前台',
         '总超时', '活动已暂停')


def f10_down():
    import win32api
    return bool(win32api.GetAsyncKeyState(0x79) & 0x8000)


class Assist(TriggerTask):
    """等待、接手和让开。子类给出 seen(frame) 和 engage(native, lease)。"""

    def on_foreground(self):
        import win32gui
        window = self.executor.method.hwnd_window
        return bool(window.hwnd) and win32gui.GetForegroundWindow() == window.hwnd

    def picture(self):
        from src.resolution import normalize_frame, unsupported_reason
        frame = self.frame
        if frame is None or unsupported_reason(frame.shape[:2][::-1]):
            return None
        frame = normalize_frame(frame)
        self.executor.feature_set.check_size(frame)
        return frame

    def run(self):
        if not self.on_foreground():
            self._hits = 0
            return False
        if f10_down():  # 等待时按下也一直停着，直到用户重新开始
            self._hits = 0
            self.executor.pause()
            self.info_set('状态', '已按 F10 停止实时辅助')
            return False
        frame = self.picture()
        self._hits = getattr(self, '_hits', 0) + 1 if frame is not None and self.seen(frame) else 0
        if self._hits < 2:  # 连续两次看到才接手
            return False
        if player_idle() < QUIET:
            return False
        self._hits = 0
        INTERRUPTIONS.clear()
        try:
            with acquire_window_lease() as lease:
                self.executor.interaction.on_run()  # OK 只替普通任务调用；不调就不会绑定游戏窗口
                native = self.executor.interaction.foreground_input()
                try:
                    result = self.engage(native, lease)
                    if result:
                        self.info_set('状态', result)
                finally:
                    monitors = native.hwnd_window.visible_monitors
                    if native in monitors:
                        monitors.remove(native)
        except RuntimeError as error:
            if f10_down():
                self.executor.pause()
                self.info_set('状态', '已按 F10 停止实时辅助')
            elif isinstance(error, (WindowTemporarilyBlocked, RetryExhausted)) or any(w in str(error) for w in YIELD):
                self.info_set('状态', f'先让开：{error}')
            else:
                raise  # 框架会关掉这一项的开关并报告
        return True


class CombatAssist(Assist, CombatTask):
    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        self.icon = icon('scan')
        self.name = '自动战斗（常驻）'
        self.description = '开着时，看到战斗就自动打，打完继续等。你一动键盘鼠标就让开，松手约一秒后接着打。'
        self.instructions = ('副本、剧情和街头揭发后的战斗都认；观察路人和按「揭发」仍由你来。'
                             '边打边看有没有开简化模式，没开会提醒，不停手。长按 F10 停止。')
        self.trigger_interval = .3
        self.arrange_settings()

    def seen(self, frame):
        from types import SimpleNamespace
        only = SimpleNamespace(config={combat.SINGLE: self.config.get(combat.SINGLE)})
        hit = combat.frame_hit(frame, self.executor.feature_set)
        return combat.Player(untimed=True).step(frame, only, hit)['page'] == 'combat'

    def engage(self, native, lease):
        journal = ActionJournal()
        journal.assert_clear()
        self.info_set('状态', '看到战斗，接手')
        with PlayerInput() as player:
            result = combat.run_combat(self, native, lease, journal, lost_after=FIGHT_LOST, untimed=True,
                                       player_acting=lambda: player.touched)
        return '战斗结束，继续等下一场' if result.startswith('战斗画面消失') else result
