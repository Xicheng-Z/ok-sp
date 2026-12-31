"""剧情辅助：在剧情里自动点「跳过」，或打开游戏自带的自动播放。

只在识别到右上角剧情按钮、或「剧情梗概」确认框时点击；同一目标须连续两帧一致才点。
游戏窗口不在前台时只等待，不点击。剧情里出现带 F 徽标的选项时按 F 选当前项。"""
from src.daily_flow.reconnect import monotonic

from src.tasks.BaseSPTask import BaseSPTask
from ok.ui.qt.kit import icon

from src.daily_flow.actions import acquire_window_lease, check_task_runtime, task_input
from src.daily_flow.frame_gate import FrameGate, read_frame
from src.daily_flow.modules import qte, story
from src.daily_flow.player_input import PlayerInput
from src.daily_flow.window_retry import WindowTemporarilyBlocked

MODE = '模式'
SKIP, AUTO = '跳过', '自动播放'
STORY_OVER = 2.  # 与常驻入口一致，人物恢复可操作满 2 秒才算结束
CONTROL_GAP = .5  # 两张可操作画面间隔过长则从头计时
# 实机：过场式剧情里游戏不响应模拟点击（跳过、自动、记录按钮都点不动，键盘 Esc/Alt 和模拟移动也不行），
# 玩家亲手碰一下鼠标后才恢复。连点这么多次剧情还在，就停手等玩家碰鼠标，不再空点。
NUDGE_AFTER = 3
NUDGE_GRACE = 1.  # 恢复后短暂忽略纯移动，不延迟重认剧情按钮
NUDGE = '没点上，请移动一下鼠标，动了会自动继续'


class _MouseMoving(RuntimeError):
    """提示期间玩家又动了鼠标，这次还没点下。"""


class StoryTask(BaseSPTask):
    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        self.icon = icon('scan')
        self.name = '自动剧情'
        self.description = ('跳过：剧情一出现就点右上角跳过，并确认「跳过剧情」。'
                            '自动播放：自动播放没开时点开一次。两种模式遇到选项都按 F。'
                            '过场剧情里游戏有时不认模拟点击，会提示碰一下鼠标，碰后自动继续。开着就一直等剧情出现。')
        self.default_config.update({MODE: SKIP})
        self.config_type[MODE] = {'type': 'drop_down', 'options': [SKIP, AUTO]}

    def run(self):
        with acquire_window_lease() as lease:
            with task_input(self) as native:
                if getattr(native, 'is_child_session', False):
                    # 宿主键鼠不属于子会话，继续由子会话驱动检查人工操作和急停。
                    result = self.run_loop(native, lease)
                else:
                    watch = PlayerInput(foreground_target=native.target)
                    watch.yield_on_press = True
                    with watch as player:
                        result = self.run_loop(native, lease, player_acting=lambda: player.touched, player=player)
                self.info_set('结果', result)
                self.log_info(result)

    def run_loop(self, native, lease, lost_after=None, player_acting=None, *, player=None):
        """lost_after：剧情按钮消失这么多秒就返回本段跳过的次数；不给则一直等。

        player_acting 判断接管，player 提供过滤后的真实移动时刻。没有监听时不靠系统输入唤醒。"""
        mode = self.config[MODE]
        if mode not in (SKIP, AUTO):
            return f'未知模式：{mode}'
        gate = FrameGate()
        pending = None
        quiet_until = 0.
        skips = 0
        tries = 0  # 本段剧情里连续点了几次跳过/自动，剧情仍在
        waiting = None  # 提示时的动作和移动时刻
        grace_until = 0.
        notified = False
        story_seen = monotonic()
        control_since = None
        control_last = 0.

        def wait_for_motion(action):
            nonlocal pending, waiting
            if player is None:
                self.info_set('状态', '没点上，无法监听游戏内的鼠标移动，请手动继续剧情')
                return False
            pending = None
            player.ignore_motion = True
            waiting = action, player.move_last
            self.info_set('状态', NUDGE)
            return True

        def guard():
            lease.assert_valid()
            check_task_runtime(self)
            if (player is not None and player.ignore_motion and waiting is None
                    and monotonic() >= grace_until and not player.moving):
                player.ignore_motion = False
            if player_acting is not None and player_acting():
                raise RuntimeError('检测到手动操作键盘或鼠标')
            native.check()

        def click_guard():
            # 提示期间移动鼠标不算接管，所以点下前另外确认：正在动就不抢光标。
            guard()
            if player is not None and player.ignore_motion and player.moving:
                raise _MouseMoving

        while True:
            try:
                guard()
                frame = read_frame(gate, self, native, guard)
                if gate.resumed:
                    pending = control_since = None
                if frame.shape[:2] != (1080, 1920):
                    raise RuntimeError('画面不是受支持的 16:9 尺寸，已停止')
                if qte.unfinished(frame):  # 留给玩家按，圆盘消失前什么都不做
                    if lost_after:
                        return skips
                    pending = control_since = None
                    self.sleep(.1)
                    continue
                spot = qte.find(frame)
                if spot:
                    control_since = None
                    note = qte.play(self, native, lambda: read_frame(gate, self, native, guard), guard, spot)
                    if note:
                        self.info_set('状态', note)
                    pending, story_seen = None, monotonic()
                    continue
                now = monotonic()
                target = None
                in_story = story.skip_button(frame)[0] >= story.SKIP_SCORE
                if in_story:
                    story_seen = now
                elif lost_after and now - story_seen > lost_after:
                    return skips
                # 独立入口不退出循环。上一段自然结束后，下一段的同名按钮不能被旧提示挡住。
                if lost_after is None and waiting is not None and not in_story and story.in_control(frame):
                    if control_since is None or now - control_last > CONTROL_GAP:
                        control_since = now
                    control_last = now
                    if now - control_since >= STORY_OVER:
                        waiting = pending = control_since = None
                        quiet_until = grace_until = 0.
                        tries, notified = 0, False
                        player.ignore_motion = False
                        self.info_set('状态', '运行中')
                else:
                    control_since = None
                if not in_story and tries and waiting is None:
                    tries, notified = 0, False
                    self.info_set('状态', '运行中')
                # 不和玩家争光标。等这串移动停稳，再用新画面确认位置。
                if player is not None and player.ignore_motion and player.moving:
                    pending = None
                    self.sleep(.03)
                    continue
                if waiting is not None and player.move_last != waiting[1]:
                    # 每次提示只接受之后的新移动，重新识别两帧，不再等上一次点击的冷却。
                    waiting, tries, pending = None, 0, None
                    quiet_until, grace_until = now, now + NUDGE_GRACE
                    self.info_set('状态', '检测到鼠标移动，继续识别')
                if now >= quiet_until:
                    key_score, key_point = story.option_key(frame) if in_story else (0., None)
                    if key_score >= story.OPTION_SCORE:
                        # 需要选的选项：两种模式都按 F 选当前项，大世界（无剧情按钮）不按。
                        target = ('option', key_point)
                    elif mode == AUTO:
                        # 剧情按钮不在时，同一位置可能是别的圆形按钮，不看也不点。
                        state, point = story.auto_button(frame) if in_story else (None, None)
                        target = ('auto', point) if state == 'off' else None
                    else:
                        score, point = story.skip_button(frame)
                        if score >= story.SKIP_SCORE:
                            target = ('skip', point)
                        else:  # 确认框只读两小块文字，约 40ms，每帧都看
                            point = story.summary_skip(frame, self)
                            target = ('confirm', point) if point else None
                if waiting is not None and target is not None and target[0] == waiting[0]:
                    pending = None
                    self.sleep(.1)
                    continue
                same = (target is not None and pending is not None and pending[0] == target[0]
                        and max(abs(pending[1][0] - target[1][0]), abs(pending[1][1] - target[1][1])) <= 4)
                if not same:
                    pending = target
                    self.sleep(.03)
                    continue
                action, point = target
                if waiting is not None:  # 新目标已连续确认，例如第三次跳过后出现了确认框
                    waiting, tries, notified = None, 0, False
                if action == 'option':
                    try:
                        native.activity_keys(('f',), .06, guard)
                    except RuntimeError as error:
                        if '手动按键' not in str(error):
                            raise
                        # 玩家正在按键：这次不按，下一帧重新判断。
                        pending = None
                        continue
                else:
                    try:
                        native.click_client('story_' + action, point, click_guard)
                    except _MouseMoving:
                        pending = None  # 不计次数，停稳后重新确认两帧
                        continue
                    except RuntimeError as error:
                        if '归位光标' not in str(error):
                            raise
                        # 剧情里游戏会自己移动光标（鼠标没被玩家碰过时），这次不点，继续等。
                        if not wait_for_motion(action):
                            return skips
                        self.sleep(.1)
                        continue
                pending = None
                # 点完给游戏一点时间换画面，避免对同一个按钮连点。
                quiet_until = monotonic() + {'skip': .35, 'confirm': .5, 'auto': 2, 'option': .8}[action]
                if action == 'auto':
                    self.info_set('状态', '已打开自动播放')
                elif action == 'skip':
                    skips += 1
                    self.info_set('跳过次数', skips)
                if action in ('skip', 'auto'):
                    tries += 1
                    if tries >= NUDGE_AFTER:
                        if not wait_for_motion(action):
                            return skips
                        if not notified:
                            notified = True
                            self.notification('剧情里游戏没响应模拟点击，碰一下鼠标就会继续跳过。', tray=True)
            except WindowTemporarilyBlocked as blocked:
                if lost_after:
                    raise
                pending = control_since = None
                self.info_set('状态', f'等待游戏窗口回到前台：{blocked}')
                self.sleep(1)
