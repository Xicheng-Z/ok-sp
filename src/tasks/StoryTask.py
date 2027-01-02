"""剧情辅助：在剧情里自动点「跳过」，或打开游戏自带的自动播放。

只在识别到右上角剧情按钮、或「剧情梗概」确认框时点击；同一目标须连续两帧一致才点。
游戏窗口不在前台时只等待，不点击。两种模式遇到带 F 徽标的选项都先按 F 选当前项，没有跳过按钮的分支对话也按。"""
from src.daily_flow.reconnect import monotonic

from src.tasks.BaseSPTask import BaseSPTask
from ok.ui.qt.kit import icon

from src.daily_flow.actions import acquire_window_lease, check_task_runtime, task_input
from src.daily_flow.frame_gate import FrameGate, read_frame
from src.daily_flow.modules import qte, story
from src.daily_flow.modules.bounty_ui import talk_blocked
from src.daily_flow.player_input import PlayerInput
from src.daily_flow.window_retry import WindowTemporarilyBlocked
from src.start_queue import onetime_active

MODE = '模式'
SKIP, AUTO = '跳过', '自动播放'
STORY_OVER = 2.  # 与常驻入口一致，人物恢复可操作满 2 秒才算结束
CONTROL_GAP = .5  # 两张可操作画面间隔过长则从头计时
# 实机：过场式剧情里游戏不响应模拟点击（跳过、自动、记录按钮都点不动，键盘 Esc/Alt 和模拟移动也不行），
# 玩家亲手碰一下鼠标后才恢复。连点这么多次剧情还在，就停手等玩家碰鼠标，不再空点。
NUDGE_AFTER = 3
NUDGE_GRACE = 1.  # 恢复后短暂忽略纯移动，不延迟重认剧情按钮
NUDGE = '没点上，请移动一下鼠标，动了会自动继续'
OPTION_TRIES = 5  # 同一个选项最多试几次：按 F 可能被游戏吞掉，文字也可能一时没读清
OPTION_GAP = .8   # 两次之间隔多少秒
OPTION_GONE = .5  # 连续这么多秒看不到才算选项消失，偶尔漏认一张不重新计数
OPTION_BLOCKED = '选项提到商店或消费，或者文字看不清，请自己选'
OPTION_STUCK = '按 F 没反应，请自己选一下'


class _MouseMoving(RuntimeError):
    """提示期间玩家又动了鼠标，这次还没点下。"""


def option_point(frame, in_story: bool, control: bool | None = None) -> tuple[int, int] | None:
    """接手和按键共用：要按 F 的选项在哪。没有跳过图标时，须不能操作人物且另认出自动播放按钮。"""
    if not in_story:
        if control is None:
            control = story.in_control(frame)
        if control or story.auto_button(frame)[0] is None:
            return None
    score, point = story.option_key(frame)
    return point if score >= story.OPTION_SCORE else None


def _same_point(first, second):
    return second is not None and max(abs(first[0] - second[0]), abs(first[1] - second[1])) <= 4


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
        option_quiet_until = 0.
        skips = 0
        tries = 0  # 本段剧情里连续点了几次跳过/自动，剧情仍在
        option_tries, option_at, option_seen = 0, None, 0.  # 同一个选项试了几次、在哪、最后看到的时刻
        option_note = ''  # 一直没选上时告诉玩家的话
        option_told = False
        # 常驻辅助重新接手时换了监听器，只比较本次监听到的真实移动。
        self._waiting_move = waiting_action = None
        if player is not None and getattr(self, '_stuck_tick', None) is not None:
            player.ignore_motion = True
            self._waiting_move = player.move_last
        grace_until = 0.
        notified = False
        story_seen = monotonic()
        control_since = None
        control_last = 0.

        def wait_for_motion(action):
            nonlocal pending, waiting_action
            if player is None:
                self.info_set('状态', '没点上，无法监听游戏内的鼠标移动，请手动继续剧情')
                return False
            pending = None
            player.ignore_motion = True
            self._waiting_move, waiting_action = player.move_last, action
            self.info_set('状态', NUDGE)
            return True

        def guard():
            lease.assert_valid()
            check_task_runtime(self)
            if (player is not None and player.ignore_motion and self._waiting_move is None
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

        def next_picture():
            frame = read_frame(gate, self, native, guard)
            if frame.shape[:2] != (1080, 1920):
                raise RuntimeError('画面不是受支持的 16:9 尺寸，已停止')
            return frame

        while True:
            try:
                guard()
                frame = next_picture()
                if gate.resumed:
                    pending = control_since = None
                if qte.unfinished(frame):  # 留给玩家按，圆盘消失前什么都不做
                    if lost_after:
                        return skips
                    pending = control_since = None
                    self.sleep(.1)
                    continue
                spot = qte.find(frame)
                if spot:
                    control_since = None
                    note = qte.play(self, native, next_picture, guard, spot)
                    if note:
                        self.info_set('状态', note)
                    pending, story_seen = None, monotonic()
                    continue
                now = monotonic()
                target = None
                skip_score, skip_point = story.skip_button(frame)
                in_story = skip_score >= story.SKIP_SCORE
                control = not in_story and story.in_control(frame)
                key_point = option_point(frame, in_story, control)
                if in_story or key_point is not None:
                    story_seen = now
                elif lost_after and now - story_seen > lost_after:
                    return skips
                if key_point is not None:
                    if now - option_seen > OPTION_GONE or not _same_point(key_point, option_at):
                        option_tries, option_at, option_told, option_note = 0, key_point, False, ''
                    option_seen = now
                # 试够次数还是同一个选项：受阻（商店/消费或看不清）时始终留给玩家；
                # 仅按 F 没反应且有跳过/自动按钮时才改用按钮，没有就留给玩家选。
                option_left = key_point is not None and option_tries >= OPTION_TRIES and now >= option_quiet_until
                option_blocked = option_note == OPTION_BLOCKED and (
                    key_point is not None or (option_at is not None and now - option_seen <= OPTION_GONE))
                if option_left and not option_told:
                    option_told = True
                    self.info_set('状态', option_note)
                    if option_note == OPTION_STUCK:
                        self.notification(option_note, tray=True)
                if lost_after and (option_left or self._waiting_move is not None) and onetime_active(self.executor):
                    return skips  # OK 不会打断常驻任务。只是在等玩家时交出去，别让排队的任务一直等
                # 独立入口不退出循环。上一段自然结束后，下一段的同名按钮不能被旧提示挡住。
                if lost_after is None and self._waiting_move is not None and not in_story and control:
                    if control_since is None or now - control_last > CONTROL_GAP:
                        control_since = now
                    control_last = now
                    if now - control_since >= STORY_OVER:
                        self._waiting_move = pending = control_since = None
                        quiet_until = option_quiet_until = grace_until = 0.
                        tries, notified = 0, False
                        player.ignore_motion = False
                        self.info_set('状态', '运行中')
                else:
                    control_since = None
                if not in_story and tries and self._waiting_move is None:
                    tries, notified = 0, False
                    self.info_set('状态', '运行中')
                # 不和玩家争光标。等这串移动停稳，再用新画面确认位置。
                if player is not None and player.ignore_motion and player.moving:
                    pending = None
                    self.sleep(.03)
                    continue
                if self._waiting_move is not None and player.move_last != self._waiting_move:
                    # 每次提示只接受之后的新移动，重新识别两帧，不再等上一次点击的冷却。
                    self._waiting_move, tries, pending = None, 0, None
                    quiet_until, grace_until = now, now + NUDGE_GRACE
                    self.info_set('状态', '检测到鼠标移动，继续识别')
                if key_point is not None and not option_left:
                    # 选项不受点击冷却阻塞。滑动入场或按键冷却中也不回落点别的按钮。
                    if now >= option_quiet_until:
                        target = ('option', key_point)
                elif option_blocked:
                    # 受阻的选项（商店/消费或文字不清）保持人工选择，不回落去点其他按钮。
                    pass
                elif self._waiting_move is not None and (in_story or waiting_action != 'skip'):
                    # 跳过按钮没了就往下看：可能是最后一次点击其实有效，确认框晚一点才弹出。
                    pending = None
                    self.sleep(.1)
                    continue
                elif now >= quiet_until:
                    if mode == AUTO and in_story:
                        state, point = story.auto_button(frame)
                        target = ('auto', point) if state == 'off' else None
                    elif in_story:
                        target = ('skip', skip_point)
                    elif mode == SKIP:
                        point = story.summary_skip(frame, self)
                        target = ('confirm', point) if point else None
                same = (target is not None and pending is not None and pending[0] == target[0]
                        and _same_point(pending[1], target[1]))
                if not same:
                    pending = target
                    self.sleep(.03)
                    continue
                action, point = target
                if action == 'confirm' and self._waiting_move is not None:
                    self._waiting_move, tries, notified = None, 0, False
                if action == 'option':
                    pending = None
                    # 无论是否有跳过按钮，按下前统一取新帧，核对同一选项及商店/消费/可读性。
                    latest = next_picture()
                    guard()
                    if gate.resumed or qte.unfinished(latest) or qte.find(latest):
                        continue
                    latest_in_story = story.skip_button(latest)[0] >= story.SKIP_SCORE
                    latest_point = option_point(latest, latest_in_story)
                    if not _same_point(point, latest_point):
                        continue
                    if talk_blocked(latest, self, latest_point):
                        option_tries, option_note = option_tries + 1, OPTION_BLOCKED
                        option_seen = monotonic()
                        option_quiet_until = option_seen + OPTION_GAP
                        continue
                    guard()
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
                if action == 'option':
                    option_tries += 1
                    option_note = '按 F 没反应，改点「跳过」' if latest_in_story and mode == SKIP else OPTION_STUCK
                    option_seen = monotonic()
                    option_quiet_until = option_seen + OPTION_GAP
                else:
                    quiet_until = monotonic() + {'skip': .35, 'confirm': .5, 'auto': 2}[action]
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
