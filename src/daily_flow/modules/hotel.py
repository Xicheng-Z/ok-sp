"""希尔伯特旅馆 · 辉煌岁月。仅操作已识别的入口、战斗、免费选卡和战斗门。"""
import re
from time import monotonic

from src.daily_flow import battle_mode
from src.daily_flow.char_catalog import zh_name as _char_zh
from src.daily_flow.char_recog import CharacterRecognizer
from src.daily_flow.key_runtime import check_key_runtime
from src.daily_flow.frame_gate import FrameGate
from src.daily_flow.modules import (
    combat,
    hotel_cards,
    hotel_difficulty,
    hotel_door,
    hotel_entry,
    hotel_roster,
    hotel_special,
    hotel_strategy,
)
from src.daily_flow.modules.hotel_progress import HotelProgress
from src.daily_flow.ocr import read_region_words as _read
from src.daily_flow.template_match import Feature, unique_hit

MOVE_TARGETS = ('left', 'right', 'left_small', 'right_small', 'w', 'a', 'd', 'reverse')
ROOM_WALK_SECONDS = 14.
WALK_SECONDS = 6.
# 两次日志从起步到门标消失约 4 秒。按实际按住 W 的累计时长估计半程。
FIRST_LEG_SECONDS = 2.
MAX_TURNS = 40
MAX_STEPS = 45
MAX_SCANS = 18
MAX_RELOCKS = 8
MAX_REVERSE_STEPS = 3
TURN_MIN_STEP = 30
TURN_DEADBAND_PX = 16
TURN_OVERSHOOT_STOP_PX = 26
TURN_FIRST_MAX_STEP = 320
TURN_MAX_STEP = 760
TURN_MAX_SHIFT_PX = 260.0
TURN_CENTER_PX = hotel_door.TURN_CENTER_PX
STEER_DEADBAND_PX = 25
STEER_MAX_STEP = 55
STEER_INTERVAL = .055
SCAN_SHIFT_PX = 520.0
SCAN_MIN_STEP = 320
SCAN_MAX_STEP = 1500
_STALE_LOCK_STAGES = frozenset({
    '房号、难度或选门提示变化',
    '只看到其他门，原锁定门不在局部',
    'OCR 与原门跟踪位置不一致',
    '门标失配',
    '门标图案未确认',
    '旧模板失配，复核同门重采样',
})
_PORTAL_MUTATION_KEYWORDS = ('拒绝单帧覆盖', '偏离原锁定', '冲突', '不唯一', '两扇不同')
STAGNATION_RELOCK_SECONDS = 10.0
_BOSS_TITLE = re.compile(r'击败[\u4e00-\u9fffA-Za-z0-9·・\-]{2,16}')


class _TurnController:
    """自适应比例视角转向控制器：按门标像素偏差换算相对步长并在线校准灵敏度。"""

    def __init__(self, px_per_unit=0.32):
        self.px_per_unit = px_per_unit
        self.calibrated = False

    def deadband(self, *, overshot=False, max_deadband=None):
        band = max(TURN_DEADBAND_PX, round(TURN_MIN_STEP * self.px_per_unit * 0.75))
        if overshot:
            band = max(band, TURN_OVERSHOOT_STOP_PX)
        if max_deadband is not None:
            band = min(band, max(0, int(max_deadband)))
        return band

    def compute_step(self, offset_px, *, overshot=False, max_deadband=None):
        if offset_px == 0:
            return 0
        # 剩余偏差小于有效死区时停止微调；当调用方传入当前对齐容差 align_tol 时，死区不得大于该容差，避免零步长循环。
        if abs(offset_px) <= self.deadband(overshot=overshot, max_deadband=max_deadband):
            return 0
        sign = 1 if offset_px > 0 else -1
        damping = 0.60 if overshot else 0.82
        desired = min(abs(offset_px) * damping, TURN_MAX_SHIFT_PX)
        cap = TURN_MAX_STEP if self.calibrated else TURN_FIRST_MAX_STEP
        step = max(TURN_MIN_STEP, min(cap, round(desired / self.px_per_unit)))
        return sign * step

    def observe(self, old_x, new_x, sent_step):
        if not sent_step:
            return
        dx = new_x - old_x
        # 鼠标右移 (sent_step > 0) 时画面门标左移 (dx < 0)，方向相反才视为有效反馈。
        if dx * sent_step >= 0 or abs(dx) < 10:
            return
        measured = abs(dx) / abs(sent_step)
        if 0.12 <= measured <= 3.0:
            weight = 0.6 if not self.calibrated else 0.5
            self.px_per_unit = max(0.22, min(1.5, (1.0 - weight) * self.px_per_unit + weight * measured))
            self.calibrated = True

    def scan_step(self):
        return max(SCAN_MIN_STEP, min(SCAN_MAX_STEP, round(SCAN_SHIFT_PX / self.px_per_unit)))


class _ChangedBeforeClick(Exception):
    """鼠标移到目标后画面改变，尚未点击。"""


def _static_bg_patch(frame):
    """提取中上部静态背景缩略图（避开左侧 HUD 与下方角色/特效），用于评估移动后的真实画面变化。"""
    import cv2
    shape = getattr(frame, 'shape', ())
    if len(shape) != 3 or shape[:2] != (1080, 1920) or shape[2] < 3 or not hasattr(frame, '__array_interface__'):
        return None
    return cv2.resize(frame[120:520, 280:1640, 1], (68, 20), interpolation=cv2.INTER_AREA)


def _bg_change(before_patch, after_patch):
    """计算前后两帧静态背景区域的平均绝对差异。"""
    import cv2
    if before_patch is None or after_patch is None:
        return None
    return float(cv2.absdiff(before_patch, after_patch).mean())


class _PortalMotion:
    """只比较人物两侧的静态场景。光幕粒子、衣摆、固定 HUD 不作为前进依据。"""
    def __init__(self):
        self.anchor = None

    def stalled(self, frame, portal, now):
        import cv2
        x, y, _ = portal
        if frame is None or frame.shape[:2] != (1080, 1920) or y < 610 or not 160 <= x <= 1760:
            self.anchor = None
            return False
        if self.anchor is not None:
            start, old, reference = self.anchor
            if now-start < 1.1:
                return False
            if max(abs(a-b) for a,b in zip(old, portal)) > 12:
                self.anchor = None
            else:
                x = old[0]
        if 430 <= x <= 1490:
            strip_xs = (x - 410, x + 250)
        elif x < 430:
            strip_xs = (min(1760, x + 250), min(1760, x + 460))
        else:
            strip_xs = (max(0, x - 620), max(0, x - 410))
        strips = [cv2.resize(frame[370:600, l:l+160, 1], (40, 58), interpolation=cv2.INTER_AREA)
                  for l in strip_xs]
        if self.anchor is not None:
            if all(a.std() >= 8 and cv2.absdiff(a,b).mean() < 3
                   for a,b in zip(reference, strips)):
                return True
        self.anchor = now, portal, strips
        return False


def _walk(native, guard, track, action, seconds, *, turn_ctrl=None, side=None):
    """按住 W 时只取有时限的新帧；边走边轻量微调抵抗越肩视差，任何异常都由 hold_keys 退出栈松键。"""
    gate = FrameGate()
    reason = '达到本段时限'
    steer = getattr(native, 'hotel_steer', None)
    can_steer = callable(steer)
    last_steer = -1.
    motion = _PortalMotion()

    def release():
        nonlocal reason, last_steer
        live = native.capture.get_frame_for_probe(.080)
        if live is None:
            reason = '取帧超时'
            return True
        frame = gate.accept(live, client_size=native.size)
        if track.follow(frame, walking=True) != action:
            offset = getattr(track, 'x', None)
            aim = hotel_door.aim_x_for(getattr(track, 'y', None)) if turn_ctrl else 960
            reason = track.reason or (
                f'门标偏离（{offset-aim:+d}px）' if offset is not None else '门标偏离')
            return True
        if isinstance(getattr(track, 'portal', None), tuple) and motion.stalled(frame, track.portal, monotonic()):
            track.stalls += 1
            track.correct_stall = True
            reason = '门槛与两侧场景未移动，疑似卡墙'
            return True
        # 已认出门洞后只直走，偏出中线由 follow 松键，再单独横移。
        if can_steer and not getattr(track, 'portal', None):
            now = monotonic()
            if now - last_steer >= STEER_INTERVAL:
                center_x = getattr(track, 'x', None)
                target_x = hotel_door.aim_x_for(getattr(track, 'y', None))
                if isinstance(center_x, (int, float)) and not isinstance(center_x, bool):
                    err = center_x - target_x
                    if abs(err) >= STEER_DEADBAND_PX:
                        px_per_unit = turn_ctrl.px_per_unit if turn_ctrl is not None else 0.32
                        raw = round(err * 0.55 / px_per_unit)
                        delta = max(-STEER_MAX_STEP, min(STEER_MAX_STEP, raw))
                        if abs(delta) >= 12:
                            steer(delta, guard)
                            last_steer = now
        return False

    native.activity_keys(('w',side) if side else ('w',), seconds, guard, release_when=release)
    return reason


def _reacquire(task, sample, track, action, reason):
    """松键后短暂等待特效或门扇瞬时遮挡消退；只有连续两帧重新确认同房同门才能恢复。"""
    transient = ('门标失配', '门标图案未确认')
    if track.portal:
        portal_transient = ('近门不再可见', '取帧超时', *transient)
        if reason not in portal_transient:
            return False
        follow_fn = getattr(track, 'follow_portal', None)
        if not callable(follow_fn):
            follow_fn = track.follow
        fatal_reasons = ('房号、难度或选门提示变化', '门槛不唯一', '门标不唯一', '光幕偏离原锁定门')
        start = monotonic()
        matched = False
        while monotonic() - start < .45:
            task.sleep(.03)
            current = follow_fn(sample()[0])
            if current == action:
                if matched and (reason == '取帧超时' or monotonic() - start >= .12):
                    return monotonic() - start < .50
                matched = True
            elif current or getattr(track, 'reason', '') in fatal_reasons:
                return False
            else:
                matched = False
        return False
    if reason not in (*transient, '取帧超时'):
        return False
    start = monotonic()
    matched = False
    while monotonic()-start < .65:
        task.sleep(.03)
        current = track.follow(sample()[0])
        if current == action:
            if matched and (reason == '取帧超时' or monotonic()-start >= .32):
                return monotonic()-start < .7
            matched = True
        elif current or track.reason not in transient:
            return False
        else:
            matched = False
    return False


_ENTRY_JITTER_LABELS = frozenset({'打开待办事项', '切换希尔伯特旅馆页签', '点击希尔伯特旅馆卡片'})


def _same_step(old, new):
    if not old or old[:2] != new[:2]:
        return False
    if old[3:] != new[3:]:
        return False
    a, b = old[2], new[2]
    if a == b:
        return True
    # 允许待办事项入口动态 OCR 框微浮动，最终使用最新帧坐标。
    return (a and b and a[0] == b[0] and a[0] in _ENTRY_JITTER_LABELS
            and isinstance(a[1], tuple) and isinstance(b[1], tuple)
            and all(abs(x-y) <= 8 for x,y in zip(a[1], b[1])))


class BossObjective:
    """只有已见计时器且普通目标都未命中时，才核对旅馆首领文字。"""
    def __init__(self, task):
        self.task = task
        self.last = None
        self.checked = -1.

    def __call__(self, frame):
        import cv2
        now = monotonic()
        line = frame[249:291, 72:260, :3]
        if self.last is not None and now - self.checked < 2:
            if cv2.matchTemplate(line, self.last, cv2.TM_CCOEFF_NORMED)[0,0] > .78:
                return True
        if now - self.checked < .4:
            return False
        self.checked = now
        self.last = None
        title = ''.join(_read(frame, self.task, 45,238,390,315))
        if _BOSS_TITLE.fullmatch(title):
            self.last = line.copy()
            return True
        return False


def run_hotel(task, native, lease, journal):
    gate = FrameGate()
    features = task.executor.feature_set
    boss = BossObjective(task)
    detector = combat.Player(extra_objective=boss, timed_only=True)

    def guard():
        lease.assert_valid()
        check_key_runtime(task)
        task.check_exit_policy()
        native.check()
        journal.assert_clear()

    def sample():
        guard()
        frame = gate.accept(task.next_frame(), task.executor, client_size=native.size)
        if (task.executor.method.hwnd_window is not native.hwnd_window
                or native.hwnd_window.hwnd != native.target):
            raise RuntimeError('旅馆任务窗口发生变化')
        def hit(key,x,y,r,b,threshold=.90):
            spec = Feature('sp_auto_'+key, (x/1920,y/1080,r/1920,b/1080))
            return unique_hit(frame,features,spec,threshold)
        return frame, hit

    run = HotelProgress()
    prepared = authorized = registered = roster_registered = difficulty_confirmed = False
    expected = hotel_difficulty.target(task.config, None)
    last_tier_room = None
    previous = last_entry = last_problem = None
    turns = seeks = steps = misses = door_misses = scans = 0
    card_teleporting = card_left_todo = False
    wagon_entering = wagon_left_prompt = False
    relocks = lock_misses = reverse_steps = 0
    stale_lock_seen = False
    ineffective_moves = useless_reverses = 0
    pending_feedback = None
    last_objective = None
    last_turn_shift_text = ''
    diag_shots = 0
    diag_shot_times = {}
    portal_adjust_dirs = []
    turn_ctrl = _TurnController()
    step_turn = getattr(native, 'hotel_turn_step', None)
    use_step_turn = callable(step_turn)
    can_reverse = callable(getattr(native, 'hotel_reverse_step', None))
    track = hotel_door.DoorTrack(compensate=use_step_turn)
    remaining_walk = ROOM_WALK_SECONDS
    first_leg_left = FIRST_LEG_SECONDS
    task.info_set('旅馆寻路版本', '斜角开口估计 + 有界短退恢复，首段上限 2 秒' if use_step_turn else '兼容转向，未启用半程校正')
    search_anchor = None
    stale_turns = 0
    retries = {}
    last_sent = {}
    missing_mode = False
    changed = monotonic()
    last_door_progress = changed
    diagnostic_key = None
    last_diagnostic = ''
    char_recog = None
    wheel_learned = False
    roster_ready_msg = None
    shop_wait = False
    checkout_steps = checkout_scans = 0
    battle_approach_steps = battle_approach_scans = 0
    room_battle_pending = False
    room_card_confirmed = False
    card_gap_frames = {k: 0 for k in ('催化剂', '礼宾卡', '纪念品', '催化剂重塑')}
    last_page_reject = None
    last_reshape_pair = None
    in_shop_room = False
    picked_tags = []
    task._hotel_team = None
    task._hotel_preferred_tags = hotel_roster.parse_style_pref(task.config.get(hotel_roster.CFG_STYLE, '自动'))
    task._hotel_picked_tags = picked_tags
    task._hotel_last_choice = None

    def get_char_recog():
        nonlocal char_recog
        if char_recog is None:
            char_recog = CharacterRecognizer()
        return char_recog

    def update_team(team):
        if team is None or not team.active:
            return
        prev = getattr(task, '_hotel_team', None)
        task._hotel_team = team
        if prev != team:
            members_text = ' / '.join(_char_zh(m) for m in team.members if m)
            task.info_set('旅馆队伍', f'主控={_char_zh(team.active)}（{members_text}，来源={team.source}）')

    def sync_team_from_frame(cur_frame):
        nonlocal wheel_learned
        shape = getattr(cur_frame, 'shape', ())
        if len(shape) != 3 or shape[:2] != (1080, 1920) or shape[2] < 3 or not hasattr(cur_frame, '__array_interface__'):
            return
        team = getattr(task, '_hotel_team', None)
        if team is not None and not wheel_learned and run.room:
            recog = get_char_recog()
            saved = recog.learn_wheel_from_frame(cur_frame, team.members)
            if saved:
                wheel_learned = True
        elif team is None and run.room:
            recog = get_char_recog()
            detected = recog.recognize_wheel(cur_frame)
            if detected is not None:
                update_team(detected)

    def portal_detail_text():
        parts = []
        src = getattr(track, 'portal_source', '')
        ref = getattr(track, 'portal_ref_type', '')
        if src or ref:
            parts.append(f'候选来源={src or "无"}({ref or "无"})')
        fbox = getattr(track, 'frame_box', None)
        tpos = getattr(track, 'threshold_pos', None)
        if fbox is not None:
            parts.append(f'门框={fbox}')
        if tpos is not None:
            parts.append(f'门槛={tpos}')
        ev = getattr(track, 'evidence_summary', '')
        if ev:
            parts.append(f'依据={ev}')
        rej = getattr(track, 'reject_reason', '')
        if rej:
            parts.append(f'拒绝原因={rej}')
        chg = getattr(track, 'target_change', '')
        if chg:
            parts.append(f'目标变化={chg}')
        return '，'.join(parts)

    def track_diag_text():
        parts = []
        ocr_ev = getattr(track, 'ocr_evidence', '')
        if ocr_ev:
            parts.append(f'OCR={ocr_ev}')
        tscore = getattr(track, 'template_score', None)
        if tscore is not None:
            parts.append(f'模板分={tscore:.3f}')
        cand = getattr(track, 'last_candidate', None)
        if cand is not None:
            parts.append(f'候选={cand}')
        if last_turn_shift_text:
            parts.append(f'转向位移={last_turn_shift_text}')
        if lock_misses > 0:
            parts.append(f'失联累计={lock_misses}')
        return '，'.join(parts)

    def save_diag_screenshot(tag, cur_frame):
        nonlocal diag_shots
        if diag_shots >= 12 or not is_real_frame(cur_frame):
            return
        save = getattr(task, 'screenshot', None)
        if not callable(save):
            return
        key = (run.room, tag)
        now = monotonic()
        if now - diag_shot_times.get(key, -10.0) < 3.0:
            return
        guard()
        # ok-script 保存时经 screenshot_processor 只遮左下 UID，这里交原始帧。
        save(name=f'旅馆诊断_{tag}', frame=cur_frame)
        diag_shot_times[key] = now
        diag_shots += 1

    def diagnose(stage, raw, *, detail='', tier=None, objective=None):
        nonlocal diagnostic_key, last_diagnostic
        lock = (f'{track.kind}@({track.x},{track.y})'
                if track.kind else '无')
        obj_text = objective or '未读到'
        text = (f'{stage}；任务目标={obj_text}，确认房号={run.room}，本帧={raw}，'
                f'本帧难度={tier or "未读到"}，锁定门={lock}；{detail}')
        last_diagnostic = text
        key = run.room, obj_text, stage, detail
        if key != diagnostic_key:
            task.info_set('旅馆定位', text)
            diagnostic_key = key

    def stop(message):
        if run.room and last_diagnostic:
            task.info_set('旅馆停止前证据', last_diagnostic)
        task.info_set('旅馆停止', message)
        save = getattr(task, 'screenshot', None)
        if callable(save):
            guard()
            # ok-script 保存时经 screenshot_processor 遮挡一次，这里交原始帧。
            save(name='旅馆待接手', frame=frame)
        return message

    def is_real_frame(cur_frame):
        shape = getattr(cur_frame, 'shape', ())
        return len(shape) == 3 and shape[:2] == (1080, 1920) and shape[2] >= 3 and hasattr(cur_frame, '__array_interface__')

    def free_choice(frame, reason):
        souvenir = reason == hotel_special.SOUVENIR_STOP
        if reason and not souvenir:
            return None
        reader = hotel_special.free_souvenir if souvenir else hotel_cards.cards_action
        if run.pending_card:
            kind, slot = run.pending_card
            if souvenir != (kind == '纪念品'):
                return None
            if souvenir:
                cards = reader(frame, task, selected_x=slot)
            else:
                cards = reader(frame, task, selected_x=slot, pending_kind=kind)
                # 游戏已跳到另一种已核实的未选页（例如用户手动确认了旧卡）。
                # 只能重新选新卡；不补发旧确认、不把旧卡算作获得。
                if cards and cards[0].startswith('选择') and cards[0][2:] in hotel_cards.BUFF_KINDS - {kind}:
                    return cards
            return cards if cards and cards[0] == '确认' + kind else None
        if is_real_frame(frame):
            cards = reader(frame, task, takeover=True)
            if cards and cards[0][:2] in ('选择', '确认'):
                return cards
            return None
        cards = reader(frame, task)
        return cards if cards and cards[0].startswith('选择') else None

    def can_check_exit(raw):
        # 禁止仅凭开局或未开战时的选卡记录放行寻门；仅在已知补给房或本房战后已选卡且非开启战斗阶段允许补查出口。
        if not raw or raw != run.room or raw[0] >= raw[1] or run.provisional:
            return False
        if room_battle_pending or run.pending_card:
            return False
        return bool(in_shop_room or shop_wait or room_card_confirmed)

    def exit_visible(frame, raw):
        if not can_check_exit(raw):
            return False
        probe = hotel_door.DoorTrack(compensate=use_step_turn)
        probe.in_shop_room = True
        action = hotel_door.door_action(frame,task,verified_prompt=True,track=probe)
        return bool(action and probe.kind)

    def event_overlay(frame, raw):
        if (not run.room or run.door_walked or run.pending_card or run.provisional
                or run.room[0]>=run.room[1] or raw not in (None,run.room)
                or '电话开启随机事件' not in run.sent or hotel_special.EVENT_CONTINUE[0] in run.sent):
            return None
        confirmed = max((last_sent[k] for k in ('确认纪念品','确认礼宾卡','确认催化剂')
                         if k in run.sent and k in last_sent),default=None)
        if confirmed is None or not 1.2 <= monotonic()-confirmed <= 12:
            return None
        return hotel_special.event_continue(frame,task,hud_visible=raw is not None)

    def has_hotel_combat_identity(cur_frame, cur_tier):
        """无房号战斗接手必须具备本局登记、旅馆局内选卡/重塑或当前帧旅馆专属层级证据，配置难度本身不算入住证据。"""
        if registered:
            return True
        if any(k in run.sent for k in ('确认催化剂', '确认礼宾卡', '确认纪念品', '确认催化剂重塑')):
            return True
        if cur_tier is not None:
            return expected is not None and cur_tier == expected
        if (is_real_frame(cur_frame) and expected is not None
                and callable(getattr(task, 'ocr', None))):
            line = ''.join(_read(cur_frame, task, 28, 235, 410, 280))
            if hotel_entry.LAYER in line:
                return True
        return False

    def propose(frame, hit, raw, reason, *, tier=None):
        nonlocal track, door_misses, lock_misses, relocks, search_anchor, stale_turns
        nonlocal room_battle_pending, last_objective, last_page_reject, last_reshape_pair
        nonlocal stale_lock_seen, last_door_progress, last_turn_shift_text
        last_page_reject = None
        if raw is not None and raw != run.room:
            if run.room:
                diagnose('本帧房号变化，等待再次读到', raw)
            door_misses = 0
            lock_misses = 0
            stale_lock_seen = False
            return None
        if '退房离店' in run.sent:
            # F 仅派发一次。切页时不再接管战斗、选牌、商店或寻门。
            return hotel_special.summary_exit(frame,task,run.room) if not reason and raw is None else None
        if not reason and raw is None and (not registered or run.room):
            if hotel_special.summary_exit(frame,task,run.room):
                return hotel_special.SUMMARY_EXIT
        if reason == hotel_special.SHOP_PAGE:
            if (run.room and authorized) or hotel_special.hotel_shop_identity(frame, task):
                return hotel_special.SHOP_EXIT
            return None
        if reason == hotel_special.SOUVENIR_STOP:
            return free_choice(frame, reason)
        # 战斗冲突优先于免费选卡：战斗帧不调用三选一策略或读取卡名。
        can_detect_combat = is_real_frame(frame) or type(detector).__name__ != 'Player'
        in_combat = (not reason and can_detect_combat and detector.step(frame, task, hit)['page'] == 'combat')
        if in_combat:
            room_battle_pending = False
            if run.room:
                if authorized and (not run.door_walked or (raw is None and run.room[0] < run.room[1])):
                    return '旅馆战斗', 'combat'
                if not authorized:
                    diagnose('难度或接手状态未确认', raw)
                return None
            if has_hotel_combat_identity(frame, tier):
                return '旅馆战斗', 'combat'
            diagnose('未核实旅馆登记或房间身份，拒绝接管通用战斗', raw, tier=tier)
            return None
        if not reason:
            choice = free_choice(frame, reason)
            if choice:
                diagnose('已识别免费选卡页', raw, detail=f'依据=完整三选一布局与免费确认区，候选动作={choice[0]}')
                return choice
            reshape_act, reshape_pair, reshape_err = hotel_cards.catalyst_reshape_inspect(frame, task)
            if reshape_act:
                last_reshape_pair = reshape_pair
                pair_txt = f'{reshape_pair[0]}->{reshape_pair[1]}' if reshape_pair else '已确认'
                diagnose('已识别催化剂重塑页', raw,
                         detail=f'依据=左上标题+顶部提示+双卡对比+中间箭头+免费金底F确认，重塑={pair_txt}，候选动作=f')
                return reshape_act
            if reshape_err:
                last_page_reject = f'催化剂重塑页未通过核验：{reshape_err}'
                diagnose('催化剂重塑页核验未通过，继续复核', raw, detail=f'拒绝原因={reshape_err}')
                return None
            if (raw is None and is_real_frame(frame)
                    and callable(getattr(task, 'ocr', None))):
                page_title = ''.join(_read(frame, task, *hotel_special.ROOM_TITLE))
                if page_title in ('催化剂选择', '礼宾卡选择', '纪念品选择'):
                    rej = hotel_cards.card_page_reject_reason(frame, task, page_title)
                    last_page_reject = f'{page_title}页未通过核验：{rej}'
                    diagnose('选卡页要素未齐，继续复读', raw, detail=f'页面={page_title}，拒绝原因={rej}')
                    return None
        if not run.room:
            nonlocal roster_ready_msg
            nonlocal card_teleporting, card_left_todo, wagon_entering, wagon_left_prompt
            if roster_registered:
                return None  # 选人页已提交登记，等待进房载入，禁止重复点击。
            decision = hotel_roster.roster_action(frame, task, recognizer=get_char_recog())
            if decision is not None:
                if expected is None:
                    roster_ready_msg = '无法确认最高已解锁档，请从旅馆大厅或登记页启动。'
                    return None
                if decision.status == 'unavailable':
                    roster_ready_msg = decision.reason
                    return None
                if decision.team is not None:
                    update_team(decision.team)
                if decision.status == 'ready' and not task.config.get(hotel_roster.CFG_AUTO_REGISTER, True):
                    roster_ready_msg = f'已完成旅馆选人排位（{decision.reason}），等待外部脚本接管。'
                    return None
                if decision.status == 'register' and not difficulty_confirmed:
                    roster_ready_msg = f'从选人页直接接手无法核实当前已选难度是否为 {expected}，未点击登记入住，请人工确认难度或从旅馆大厅/登记页启动。'
                    return None
                if decision.status == 'blocked':
                    task.info_set('旅馆选人', decision.reason)
                    return None
                if decision.action is not None:
                    task.info_set('旅馆选人', decision.reason)
                    return decision.action
                return None
            if registered:
                return None  # 已提交，等待载入或切入选人页。禁止再次点击登记或返回入口。
            action = hotel_entry.entry_action(frame, task, hit)
            entry_rej = None
            if action is None and is_real_frame(frame):
                entry_rej = hotel_entry.todo_entry_reject_reason(frame, task)
                if entry_rej:
                    last_page_reject = f'待办事项旅馆入口未就绪：{entry_rej}'
                    diagnose('待办事项旅馆页暂未就绪，等待复核', raw, detail=f'拒绝原因={entry_rej}')
            if card_teleporting:
                still_on_todo = (
                    (action is not None and action[0] in ('切换希尔伯特旅馆页签', '点击希尔伯特旅馆卡片'))
                    or entry_rej is not None
                )
                if not still_on_todo:
                    card_left_todo = True
            if wagon_entering and (action is None or action[0] != '进入希尔伯特旅馆'):
                wagon_left_prompt = True
            if action and action[0] == '第一房开启战斗':
                return None
            if action and action[1] == 'esc' and last_entry and last_entry[1] != 'esc':
                return None
            if card_teleporting and action:
                if action[0] in ('打开主菜单', '打开待办事项'):
                    diagnose('已点击旅馆卡片，等待传送完成', raw,
                             detail=f'拒绝动作={action[0]}，传送中禁止重新打开菜单')
                    return None
                if card_left_todo and action[0] in ('切换希尔伯特旅馆页签', '点击希尔伯特旅馆卡片'):
                    diagnose('已触发旅馆传送，等待落地', raw,
                             detail=f'拒绝动作={action[0]}，禁止重复点击卡片')
                    return None
            if wagon_entering and action:
                if action[0] in ('打开主菜单', '打开待办事项', '切换希尔伯特旅馆页签', '点击希尔伯特旅馆卡片'):
                    diagnose('已触发马车入场，等待旅馆大厅', raw,
                             detail=f'拒绝动作={action[0]}，加载动画期间禁止重开菜单')
                    return None
                if wagon_left_prompt and action[0] == '进入希尔伯特旅馆':
                    diagnose('已进入旅馆入场过渡，禁止重复按F', raw,
                             detail='拒绝动作=进入希尔伯特旅馆')
                    return None
            return action
        if not authorized:
            diagnose('难度或接手状态未确认', raw)
            return None
        if raw is None:
            if (not reason and not run.door_walked and not run.pending_card
                    and '确认纪念品' not in run.sent):
                dialogue = hotel_special.phone_dialogue(frame, task, run.room)
                if dialogue:
                    return dialogue
            diagnose('本帧房号未读到', raw)
        if raw == run.room:
            objective = None if run.provisional else hotel_door.read_room_objective(frame, task, progress=raw)
            last_objective = objective
            prompt = objective == hotel_door.OBJECTIVE_CHOOSE_DOOR
            if prompt:
                room_battle_pending = False
            # 开启战斗阶段：优先接近蓝色沙漏并按 F 开启战斗；严禁进入寻门、光幕跟踪、短退找门或设置 door_walked。
            if (not run.door_walked and not reason and not prompt and not in_shop_room
                    and (objective == hotel_door.OBJECTIVE_START_BATTLE or hotel_entry.room_start(frame, task))):
                room_battle_pending = True
                door_misses = lock_misses = 0
                stale_lock_seen = False
                last_door_progress = monotonic()
                if track.kind:
                    track = hotel_door.DoorTrack(compensate=use_step_turn)
                if hotel_entry.room_start(frame, task):
                    diagnose('开启战斗交互就绪', raw, objective=hotel_door.OBJECTIVE_START_BATTLE,
                             detail='依据=左侧开启战斗任务与F开启战斗提示，候选动作=f')
                    return '开启旅馆战斗', 'f'
                approach = hotel_entry.battle_start_action(frame, task, tracked=battle_approach_steps > 0)
                if approach:
                    diagnose('接近战斗沙漏', raw, objective=hotel_door.OBJECTIVE_START_BATTLE,
                             detail=f'依据=识别蓝沙漏/战斗目标，候选动作={approach[1]}')
                    return approach
                diagnose('等待战斗沙漏定位', raw, objective=hotel_door.OBJECTIVE_START_BATTLE,
                         detail='拒绝=未确认唯一沙漏或出现冲突交互条，禁止寻门')
                return None
            if (raw[0] == raw[1] and not run.provisional and not reason and use_step_turn
                    and not run.door_walked and not run.pending_card):
                checkout = hotel_special.checkout_action(frame,task,tracked=checkout_steps>0)
                if checkout:
                    diagnose('退房离店引导', raw, objective=objective or hotel_door.OBJECTIVE_CHECKOUT,
                             detail=f'依据=末房退房目标，候选动作={checkout[1]}')
                    return checkout
            if (not run.door_walked and not reason and use_step_turn
                    and not prompt and '电话开启随机事件' not in run.sent
                    and (objective == hotel_door.OBJECTIVE_RANDOM_EVENT or objective is None)):
                event = hotel_special.event_target(frame,task)
                if event:
                    diagnose('随机事件电话引导', raw, objective=objective or hotel_door.OBJECTIVE_RANDOM_EVENT,
                             detail=f'依据=随机事件任务与电话目标，候选动作={event[1]}')
                    return event
            if not prompt and room_battle_pending:
                diagnose('等待开启战斗任务复核', raw, objective=objective,
                         detail='拒绝=本房尚处于开启战斗阶段，任务提示漏读时不退回寻门')
                return None
            action = None
            if prompt or can_check_exit(raw):
                track.in_shop_room = in_shop_room
                track.prompt_missing = not prompt
                action = hotel_door.door_action(frame, task, verified_prompt=True, track=track)
                if not prompt and not (action and track.kind and track.door_stage in (
                        '首次锁定门标', '同一门已续跟')):
                    # 无提示时不得因补读失败向旧坐标转向，也不能拦截后续选卡。
                    action = None
            if prompt or action or (can_check_exit(raw) and run.door_walked and track.close_approach):
                battles, supplies = track.door_counts
                bosses, events = track.other_counts
                visible = battles + supplies + bosses + events
                extra_parts = [p for p in (track_diag_text(), portal_detail_text()) if p]
                extra = '；'.join(extra_parts)
                diagnose(track.door_stage or '选门提示已确认', raw, objective=objective,
                         detail=f'战斗门={battles}，补给门={supplies}，首领门={bosses}，事件门={events}，'
                                f'候选动作={action[1] if action else "无"}' + (f'；{extra}' if extra else ''))
                if action:
                    door_misses = 0
                    # 仅在目标真正重新确认（首次锁定/续跟/模板刷新/短退重锁/光幕跟踪/同轴原门标恢复）时清失联记录。
                    if track.door_stage in (
                            '首次锁定门标', '同一门已续跟', '同门模板已刷新', '短退后重新锁定原门',
                            '同轴门标复核门洞', '同轴原门标恢复对齐', '同轴原门标核实开口前进', '光幕连续跟踪'):
                        lock_misses = 0
                        stale_lock_seen = False
                    if (search_anchor is not None and track.door_stage in ('同一门已续跟', '同门模板已刷新')
                            and max(abs(track.x-search_anchor[0]), abs(track.y-search_anchor[1])) >= 8):
                        search_anchor, stale_turns = None, 0
                    return action
                if (use_step_turn and (run.door_walked or track.portal or track.wide_recovery) and track.kind and track.close_approach
                        and not visible and not track.block_search):
                    portal_action = track.follow_portal(frame)
                    pinfo = portal_detail_text()
                    if portal_action:
                        door_misses = 0
                        lock_misses = 0
                        stale_lock_seen = False
                        if '宽域重定位' in getattr(track, 'target_change', ''):
                            save_diag_screenshot('宽域重定位', frame)
                        if (track.correct_stall and portal_action[1] == 'w'
                                and can_reverse and reverse_steps < MAX_REVERSE_STEPS and useless_reverses < 2
                                and (not is_real_frame(frame) or track.hud_matches(frame))):
                            diagnose('卡墙后门洞居中仍受阻，准备短退避让', raw, objective=objective,
                                     detail=f'光幕={track.portal}，候选动作=reverse，短退={reverse_steps}/{MAX_REVERSE_STEPS}'
                                            + (f'；{pinfo}' if pinfo else ''))
                            return '短退避让' + track.kind, 'reverse'
                        diagnose('门标已移出顶边，改用门洞多线索引导', raw, objective=objective,
                                 detail=f'光幕={track.portal}，候选动作={portal_action[1]}，短退={reverse_steps}/{MAX_REVERSE_STEPS}'
                                        + (f'；{pinfo}' if pinfo else ''))
                        return portal_action
                    rej_text = getattr(track, 'reject_reason', '')
                    if rej_text and any(kw in rej_text for kw in _PORTAL_MUTATION_KEYWORDS):
                        save_diag_screenshot('门洞突变拦截', frame)
                if track.close_approach and (run.door_walked or track.portal or track.wide_recovery):
                    # 近门最后一帧可能在 (691,56)，门标会从画面顶边移出。
                    # 区分竞争门/冲突、换房中、短暂遮挡与持续遮挡，禁止甩头盲扫。
                    door_misses += 1
                    pinfo = portal_detail_text()
                    same_door_only = (
                        visible == 1
                        and getattr(track, 'same_door_label', None) is not None
                        and not track.block_search
                    )
                    competing = bool((visible and not same_door_only) or track.block_search
                                     or track.reason in ('门槛不唯一', '门标不唯一', '光幕偏离原锁定门'))
                    if (door_misses >= 3 and prompt and raw == run.room
                            and (visible == 1 or not run.door_walked)
                            and track.kind == '光幕' and relocks < MAX_RELOCKS):
                        track = hotel_door.DoorTrack(compensate=use_step_turn)
                        relocks += 1
                        door_misses = lock_misses = stale_turns = 0
                        search_anchor = None
                        diagnose('光幕丢失，重新识别可见门标', raw, objective=objective,
                                 detail=f'重锁={relocks}/{MAX_RELOCKS}，短退={reverse_steps}/{MAX_REVERSE_STEPS}')
                        return None
                    if competing:
                        # 若仅因漂移偏离旧坐标且无可见竞争门，允许下一帧解除旧坐标束缚做宽域结构重定位。
                        if not visible and not track.block_search and track.reason == '光幕偏离原锁定门':
                            track.wide_recovery = True
                        diagnose('近门发现竞争门或冲突，停止恢复', raw, objective=objective,
                                 detail=f'原因={track.reason or track.door_stage}，短退={reverse_steps}/{MAX_REVERSE_STEPS}'
                                        + (f'；{pinfo}' if pinfo else ''))
                        return None
                    if is_real_frame(frame) and getattr(track, 'hud', None) and not track.hud_matches(frame):
                        diagnose('近门画面或房号变化，等待确认', raw, objective=objective,
                                 detail=f'短退={reverse_steps}/{MAX_REVERSE_STEPS}')
                        return None
                    # 首次丢失先放开宽域结构复核，避免机械消耗短退次数。
                    if door_misses == 1:
                        track.wide_recovery = True
                    if (door_misses >= 2 and can_reverse and reverse_steps < MAX_REVERSE_STEPS
                            and useless_reverses < 2
                            and track.kind and (prompt or can_check_exit(raw))):
                        diagnose('近门持续遮挡，准备短退复核', raw, objective=objective,
                                 detail=f'原因={track.reason or track.door_stage}，候选动作=reverse，短退={reverse_steps}/{MAX_REVERSE_STEPS}'
                                        + (f'；{pinfo}' if pinfo else ''))
                        return '短退重找' + track.kind, 'reverse'
                    stage = ('连续短退无改善，停止机械短退' if (door_misses >= 2 and useless_reverses >= 2)
                             else '近门短暂遮挡，原地复核' if door_misses < 2 else '近门等待原门洞或换房')
                    diagnose(stage, raw, objective=objective,
                             detail=f'原因={track.reason or track.door_stage}，短退={reverse_steps}/{MAX_REVERSE_STEPS}'
                                    + (f'；{pinfo}' if pinfo else ''))
                    return None
                door_misses += 1
                in_stale_stage = bool(track.kind and track.door_stage in _STALE_LOCK_STAGES)
                if in_stale_stage:
                    stale_lock_seen = True
                # OCR 漏读与门标失配交替出现时统一视为原目标未恢复，不再把 lock_misses 清零造成死循环。
                stale_lock = bool(
                    track.kind and (
                        (in_stale_stage and ((track.block_search and visible) or (not run.door_walked and turns == 0)))
                        or (stale_lock_seen and track.door_stage in ('原锁定门未被识别', *_STALE_LOCK_STAGES))
                    )
                )
                if stale_lock:
                    lock_misses += 1
                    if lock_misses == 3 and track.door_stage in ('门标失配', '旧模板失配，复核同门重采样'):
                        save_diag_screenshot('连续失配', frame)
                    if lock_misses >= 4:
                        if relocks < MAX_RELOCKS:
                            stale_stage = track.door_stage or '交替失联'
                            lost_count = lock_misses
                            track = hotel_door.DoorTrack(compensate=use_step_turn)
                            relocks += 1
                            lock_misses = 0
                            stale_lock_seen = False
                            door_misses = 0
                            stale_turns = 0
                            search_anchor = None
                            last_turn_shift_text = ''
                            last_door_progress = monotonic()
                            diagnose('原锁定门已失效，重置重新锁定', raw, objective=objective,
                                     detail=f'重锁原因={stale_stage}，失联累计={lost_count}，重锁 {relocks}/{MAX_RELOCKS}')
                            task.info_set('旅馆找门诊断', f'原锁定门已失效（{stale_stage}，失联累计={lost_count}），重置重新锁定 {relocks}/{MAX_RELOCKS}')
                            return None
                        save_diag_screenshot('重锁失败', frame)
                # 长期无实际进展监测：避免站在原地反复闪烁等到 75 秒总超时。
                stagnated = (
                    track.kind and not track.close_approach and door_misses >= 3
                    and monotonic() - last_door_progress >= STAGNATION_RELOCK_SECONDS
                )
                if stagnated:
                    if relocks < MAX_RELOCKS:
                        save_diag_screenshot('长期无进展', frame)
                        stale_stage = track.door_stage or '长期无进展'
                        lost_count = max(lock_misses, door_misses)
                        track = hotel_door.DoorTrack(compensate=use_step_turn)
                        relocks += 1
                        lock_misses = 0
                        stale_lock_seen = False
                        door_misses = 0
                        stale_turns = 0
                        search_anchor = None
                        last_turn_shift_text = ''
                        last_door_progress = monotonic()
                        diagnose('原锁定门长期无进展，重置重新定位', raw, objective=objective,
                                 detail=f'重锁原因=无进展超时({stale_stage})，失联累计={lost_count}，重锁 {relocks}/{MAX_RELOCKS}')
                        task.info_set('旅馆找门诊断', f'原锁定门长期无进展（{stale_stage}），重置重新定位 {relocks}/{MAX_RELOCKS}')
                        return None
                    save_diag_screenshot('重锁失败', frame)
                # 先补读；未曾确认目标、出现多解或原目标已在中间时不猜方向。
                if (door_misses >= 3 and track.kind and not track.block_search
                        and abs(track.x-960) > 90 and stale_turns < 2 and seeks < 8):
                    search_label = '寻找' + track.kind
                    return search_label, 'left_small' if track.x < 960 else 'right_small'
                if (door_misses >= (2 if use_step_turn else 3) and not track.kind and not track.block_search
                        and not visible and scans < MAX_SCANS
                        and turns < MAX_TURNS):
                    if use_step_turn and turns == 0:
                        clue = hotel_door.side_curtain(frame)
                        if clue:
                            clue_side, _ = clue
                            return ('复核左侧光幕', 'left_small') if clue_side == 'left' else ('复核右侧光幕', 'right_small')
                    return '扫视寻找门', 'right'
                if stale_turns >= 2 and not track.block_search:
                    if use_step_turn and track.kind and door_misses >= 4 and relocks < MAX_RELOCKS:
                        stale_stage = track.door_stage or '原锁定门长期未找回'
                        track = hotel_door.DoorTrack(compensate=use_step_turn)
                        relocks += 1
                        lock_misses = 0
                        door_misses = 0
                        stale_turns = 0
                        search_anchor = None
                        diagnose('失联锁定门已过期，重置重新寻门', raw,
                                 detail=f'原因={stale_stage}，重锁 {relocks}/{MAX_RELOCKS}')
                        task.info_set('旅馆找门诊断', f'失联锁定门已过期（{stale_stage}），重置重新寻门 {relocks}/{MAX_RELOCKS}')
                        return None
                    diagnose('门标坐标未更新，只补读不再转向', raw)
                return None
            door_misses = 0
            if in_shop_room and not run.door_walked:
                diagnose('补给房跳过商人，等待选门提示', raw, objective=objective)
                return None
            diagnose('已读到当前房号，但未见可执行任务提示', raw, objective=objective,
                     detail='拒绝=任务目标未确认，等待新帧复核，不盲目寻门')
        if not run.door_walked or run.provisional:
            if not reason:
                overlay = event_overlay(frame,raw)
                if overlay:
                    return overlay
            if (reason or not use_step_turn or turns or run.door_walked
                    or track.kind or track.block_search or in_shop_room or not can_check_exit(raw)):
                return None
            clue = hotel_door.side_curtain(frame)
            if clue:
                clue_side, _ = clue
                return ('复核左侧光幕', 'left_small') if clue_side == 'left' else ('复核右侧光幕', 'right_small')
        return None

    def stop_reason(frame, raw, tier):
        if raw is not None and expected is None:
            return '房间内无法核实最高已解锁档，请从旅馆大厅或登记页启动。'
        if raw is not None and tier not in (None, expected):
            return f'当前显示难度 {tier}，与目标难度 {expected} 不符，已停止。'
        return hotel_special.stop_reason(frame, task)

    def signature_for(frame, raw, tier, action):
        names = None
        if action and action[0] in ('复核左侧光幕', '复核右侧光幕'):
            clue = hotel_door.side_curtain(frame)
            if clue:
                x, y = clue[1]
                names = clue[0], round(x/24), round(y/24)
        if action and action[0][:2] in ('选择', '确认') and action[0][2:] in hotel_cards.BUFF_KINDS:
            kind = action[0][2:]
            if '确认' + kind in run.sent:
                names = hotel_cards.group_names(frame, task, kind)
        elif action and action[0] == '选择纪念品' and '确认纪念品' in run.sent and is_real_frame(frame):
            names = hotel_special.souvenir_names(frame, task)
        elif action and action[0] == '确认催化剂重塑':
            _, pair_now, _ = hotel_cards.catalyst_reshape_inspect(frame, task)
            names = pair_now or last_reshape_pair
        # 房间已授权且错误难度已由 stop_reason 拦截，移动动作不因难度文字在 None/已授权间闪烁丢帧。
        effective_tier = (None if run.room and authorized and action
                          and (action[1] in MOVE_TARGETS
                               or (isinstance(action[1], str) and action[1].startswith(('checkout_', 'battle_'))))
                          else tier)
        return raw, effective_tier, action, names

    while True:
        frame, hit = sample()
        raw, tier = hotel_door.room_evidence(frame, task)
        if pending_feedback is not None:
            fb = pending_feedback
            pending_feedback = None
            after_bg = _static_bg_patch(frame)
            bg_diff = _bg_change(fb['before_bg'], after_bg)
            bg_txt = f'{bg_diff:.1f}' if bg_diff is not None else '未测'
            if raw != fb['before_room']:
                ineffective_moves = 0
                useless_reverses = 0
                task.info_set('旅馆移动反馈', f'按键={fb["keys"]}，结果=房间或界面已切换({fb["before_room"]}->{raw})，背景变化={bg_txt}')
            elif fb['kind'] == 'reverse':
                if bg_diff is not None and bg_diff < 2.8:
                    useless_reverses += 1
                    task.info_set('旅馆移动反馈', f'按键={fb["keys"]}，结果=短退后背景几乎未变化({useless_reverses}/2)，背景变化={bg_txt}')
                else:
                    useless_reverses = 0
                    task.info_set('旅馆移动反馈', f'按键={fb["keys"]}，结果=短退已产生有效视角/距离变化，背景变化={bg_txt}')
            elif fb['kind'] in ('walk', 'strafe'):
                # 用新帧评估前进/横移后的静态背景变化与门洞靠近/对准效果。
                stalled_bg = bg_diff is not None and bg_diff < 2.6
                if stalled_bg:
                    ineffective_moves += 1
                    task.info_set('旅馆移动反馈', f'按键={fb["keys"]}，结果=静态背景未明显移动（疑似受阻，连续无改善={ineffective_moves}），背景变化={bg_txt}')
                    if ineffective_moves >= 2 and track.close_approach:
                        save_diag_screenshot('移动无改善', frame)
                        track.portal = None
                        track.wide_recovery = True
                        portal_adjust_dirs.clear()
                        ineffective_moves = 0
                        task.info_set('旅馆重定位', '连续移动无改善，停止沿原方向重复并放开宽域重定位')
                else:
                    ineffective_moves = 0
                    task.info_set('旅馆移动反馈', f'按键={fb["keys"]}，结果=画面已有效推进，背景变化={bg_txt}')
        # 中途接手必须在同一房号连续核实难度；登记后暂时漏读可沿用已复核的目标。
        if raw and expected and tier == expected and last_tier_room == raw:
            authorized = True
        last_tier_room = raw if expected and tier == expected else None
        if run.observe(raw):
            card_teleporting = card_left_todo = False
            wagon_entering = wagon_left_prompt = False
            in_shop_room = shop_wait or track.kind == '补给门'
            if in_shop_room:
                task.info_set('旅馆补给', '跳过商人，不按 F，直接寻找下一扇门')
            turns = seeks = steps = door_misses = stale_turns = scans = 0
            relocks = lock_misses = reverse_steps = 0
            stale_lock_seen = False
            ineffective_moves = useless_reverses = 0
            pending_feedback = None
            last_turn_shift_text = ''
            last_door_progress = monotonic()
            battle_approach_steps = battle_approach_scans = 0
            room_battle_pending = False
            room_card_confirmed = False
            portal_adjust_dirs.clear()
            search_anchor = None
            track = hotel_door.DoorTrack(compensate=use_step_turn)
            remaining_walk = ROOM_WALK_SECONDS
            first_leg_left = FIRST_LEG_SECONDS
            if not run.sent:
                retries.clear()
                last_sent.clear()
            changed = monotonic()
            task.info_set('旅馆房间', f'{raw[0]}/{raw[1]}')
            sync_team_from_frame(frame)
        elif run.room and (getattr(task, '_hotel_team', None) is None or not wheel_learned):
            sync_team_from_frame(frame)
        if run.conflict:
            return stop('房号或总数与已确认进度不符，未继续输入。')
        # 找门保持总上限，不因原地转向反复续期。
        loading = ((registered and not run.room) or (run.door_walked and raw is None)
                   or card_teleporting or wagon_entering)
        if ((run.door_walked or track.portal or track.wide_recovery) and track.close_approach and raw == run.room
                and not run.provisional):
            if can_reverse and useless_reverses >= 2 and door_misses >= 3:
                return stop('连续短退未产生有效位移且仍未确认门洞，已松键停止。')
            if can_reverse and reverse_steps >= MAX_REVERSE_STEPS and door_misses >= 4:
                return stop(f'近门连续遮挡，短退 {MAX_REVERSE_STEPS} 次后仍未确认原门洞，已松键停止。')
            if door_misses >= 8:
                return stop('近门连续丢失，未确认原门洞或换房，已松键停止扫视。')
        if monotonic()-changed > (75 if turns or steps or scans or loading else 30):
            if shop_wait:
                return stop('退出补给商店后未核实房号和选门提示，未重复按 Esc。')
            if missing_mode:
                return stop('未确认简化战斗界面，未发送战斗按键。请先开启简化模式。')
            if wagon_entering and not run.room:
                return stop('已按 F 进入希尔伯特旅馆，未核实加载完成或旅馆大厅，未重复按键。')
            if card_teleporting and not run.room:
                return stop('已点击希尔伯特旅馆卡片，未核实传送到达马车或旅馆大厅，未重复点击。')
            if registered and not run.room:
                return stop('已点击登记入住，未核实房间进度，未重复提交。')
            if run.room and run.room[0] == run.room[1]:
                return stop('已读到末房，未核实成功结算或领奖。请检查当前界面。')
            if run.room and not authorized:
                return stop(f'未确认辉煌岁月难度 {expected}。请从旅馆大厅或显示房间进度和难度的页面启动。')
            return stop('未确认旅馆下一步，已停止输入。请检查当前界面。')

        reason = stop_reason(frame, raw, tier)
        if reason and reason not in (hotel_special.SOUVENIR_STOP, hotel_special.SHOP_PAGE):
            if reason == last_problem:
                return stop(reason)
            last_problem = reason
            previous = None
            task.sleep(.12)
            continue
        last_problem = None
        if shop_wait:
            if (reason is None and authorized and raw and raw == run.room
                    and (hotel_door.room_prompt(frame, task, progress=raw) or exit_visible(frame, raw))):
                shop_wait = False
                in_shop_room = True
                task.info_set('旅馆补给', '已回到旅馆选门画面，继续寻门')
            else:
                previous = None
                task.sleep(.12)
                continue

        action = propose(frame, hit, raw, reason, tier=tier)
        if roster_ready_msg:
            return stop(roster_ready_msg)
        if not action:
            for k in card_gap_frames:
                if '确认' + k in run.sent:
                    card_gap_frames[k] += 1
            previous = None
            misses += 1
            if misses == 3:
                if last_page_reject:
                    task.info_set('旅馆复核', f'{last_page_reject}，房间={run.room}，难度={tier or "未读到"}')
                else:
                    stage = (
                        '等待旅馆加载与入场动画' if wagon_entering else
                        '等待旅馆传送完成' if card_teleporting else
                        '等待房间进度' if loading else '等待页面稳定'
                    )
                    task.info_set('旅馆复核', f'{stage}，房间={run.room}，难度={tier or "未读到"}')
            task.sleep(.12)
            continue
        misses = 0
        label, target = action
        checkout_move = isinstance(target,str) and target.startswith('checkout_')
        battle_move = isinstance(target, str) and target.startswith('battle_')
        move = target in MOVE_TARGETS or checkout_move or battle_move
        pending_battle = target == 'combat' and run.door_walked and not run.provisional
        signature = signature_for(frame, raw, tier, action)
        is_card_action = label[2:] in ('礼宾卡', '催化剂', '纪念品', '催化剂重塑')
        if not is_card_action:
            for k in card_gap_frames:
                if '确认' + k in run.sent:
                    card_gap_frames[k] += 1
        else:
            for k in card_gap_frames:
                if k != label[2:] and '确认' + k in run.sent:
                    card_gap_frames[k] += 1
        next_group = (label[:2] in ('选择', '确认') and label[2:] in ('催化剂', '礼宾卡', '纪念品', '催化剂重塑')
                      and '确认' + label[2:] in run.sent)
        if next_group:
            kind = label[2:]
            page_reset = bool(is_real_frame(frame) and label.startswith('选择') and card_gap_frames.get(kind, 0) >= 2)
            raw_card_names = (hotel_cards.card_names(frame, task, kind)
                              if (is_real_frame(frame) and kind in hotel_cards.BUFF_KINDS) else None)
            if kind in hotel_cards.BUFF_KINDS:
                allowed_next = run.can_start_next_group(kind, signature[3], raw_card_names, page_reset=page_reset)
            elif kind == '催化剂重塑':
                allowed_next = run.can_confirm_reshape(signature[3], page_reset=card_gap_frames.get(kind, 0) >= 2)
            else:
                # 连续免费纪念品：仅在实帧看到确认离页重置且三张卡名完整不同时放行。
                last_souv = run.last_confirmed_cards.get('纪念品')
                allowed_next = bool(page_reset and signature[3] and all(signature[3])
                                    and (not last_souv or set(signature[3]) != set(last_souv)))
            if not allowed_next:
                if kind == '催化剂重塑':
                    last_page_reject = '旧催化剂重塑画面残留未切换，等待新帧，禁止重复按F'
                    diagnose('旧重塑画面未切换，等待新帧', raw,
                             detail=f'拒绝原因={last_page_reject}，已确认重塑={run.last_reshape}')
                previous = None
                task.sleep(.12)
                continue
        repeated = (((run.room or is_card_action) and not move and not pending_battle and label in run.sent)
                    or (not run.room and not is_card_action and last_entry and label == last_entry[0]))
        # 只重试明确仍停在原页的无消费操作。确认、登记、返回不可重复派发；传送与入场加载期间严禁重复点击或连按 F。
        retryable = (label in ('打开主菜单', '打开待办事项', '切换希尔伯特旅馆页签',
                               '选择辉煌岁月层级', '开启旅馆战斗', '靠近随机事件',
                               '对准事件电话', '横移靠近电话', '清空编队')
                     or (label == '点击希尔伯特旅馆卡片' and not card_left_todo)
                     or (label == '进入希尔伯特旅馆' and not wagon_left_prompt)
                     or label.startswith(('选择难度', '上阵', '选中')))
        retry_cooldown = (
            6.0 if label == '点击希尔伯特旅馆卡片' else
            4.0 if label == '进入希尔伯特旅馆' else
            2.0
        )
        if repeated and not next_group and (not retryable or retries.get(label, 0) >= 3
                         or monotonic() - last_sent[label] < retry_cooldown):
            previous = None
            task.sleep(.12)
            continue
        if not _same_step(previous, signature):
            if move:
                diagnose('候选动作尚未连续两帧一致', raw, tier=tier, objective=last_objective,
                         detail=f'上一帧候选={previous[2] if previous else None}，本帧候选={action}')
            previous = signature
            task.sleep(.09)
            continue
        previous = None

        if not run.room and not prepared and label in ('打开主菜单', '打开待办事项'):
            if not battle_mode.available():
                return '缺少简化战斗设置模板，未进入旅馆。'
            battle_mode.ensure_simple(task, native, lease, journal)
            prepared = True
            changed = monotonic()
            continue

        # 连续两帧已核对目标。转向和前进用局部跟踪复查，避免第三轮 OCR 让门的位置过期。
        matcher = hit
        if (checkout_move or battle_move or target == 'reverse' or label in ('复核左侧光幕', '复核右侧光幕')
                or (not move and target != 'combat')):
            current, matcher = sample()
            current_raw, current_tier = hotel_door.room_evidence(current, task)
            current_reason = stop_reason(current, current_raw, current_tier)
            latest = propose(current, matcher, current_raw, current_reason, tier=current_tier) if current_reason == reason else None
            if not _same_step(signature, signature_for(current, current_raw, current_tier, latest)):
                run.candidate = current_raw
                task.sleep(.12)
                continue
            action = latest
            label, target = action
        guard()

        if target == 'combat':
            if not prepared:
                mode = battle_mode.classify(matcher)
                if not mode or mode[0] != 'in_combat':
                    missing_mode = True
                    task.sleep(.12)
                    continue
                missing_mode = False
                prepared = True
            if pending_battle:
                run.begin_provisional()
                retries.clear()
                last_sent.clear()
            # 子循环还会自行重新核对战斗 HUD，再开始按键。
            result = combat.run_combat(task, native, lease, journal, extra_objective=boss,
                                       allow_manual_skills=False, hotel=True)
            task.info_set('战斗结果', result)
            # 子循环超时不等于战斗已结束。仅允许本房重新核实两帧 HUD 后接回一次。
            if result == combat.HOTEL_HUD_TIMEOUT and not retries.get('恢复旅馆战斗'):
                retries['恢复旅馆战斗'] = 1
                changed = monotonic()
                task.info_set('旅馆复核', '战斗画面超时，等待重新核实战斗或战后页面')
                task.sleep(.12)
                continue
        elif target == 'esc':
            native.send_reward_esc(guard)
            if action == hotel_special.SHOP_EXIT:
                shop_wait = True
                previous = None
                door_misses = 0
                track = hotel_door.DoorTrack(compensate=use_step_turn)
                task.info_set('旅馆补给', '已按一次 Esc，等待房号和选门提示，不购买')
        elif battle_move:
            # 战斗沙漏接近完全独立于选门流程，绝不修改 door_walked、门锁或短退额度。
            if target == 'battle_scan':
                if battle_approach_scans >= MAX_SCANS:
                    return stop('未找到开启战斗沙漏目标，已停止扫视。')
                battle_approach_scans += 1
                if use_step_turn:
                    step_turn(SCAN_MAX_STEP, guard)
                else:
                    native.hotel_turn('right', guard)
                changed = monotonic()
                task.sleep(.22)
                continue
            if battle_approach_steps >= 18:
                return stop('接近战斗沙漏未到交互范围，已停止移动。')
            battle_approach_steps += 1
            marker = hotel_entry.battle_start_marker(current, task)
            if target == 'battle_walk':
                def stop_battle_walk():
                    live = sample()[0]
                    if hotel_entry.room_start(live, task):
                        return True
                    if hotel_door.read_room_objective(live, task, progress=run.room) != hotel_door.OBJECTIVE_START_BATTLE:
                        return True
                    seen = hotel_entry.battle_start_marker(live, task)
                    return seen is None or abs(seen[0]) > 155
                dur = .85 if (marker is None or marker[1] < 95) else .32
                native.activity_keys(('w',), dur, guard, release_when=stop_battle_walk)
            elif target in ('battle_a', 'battle_d'):
                native.activity_keys((target[-1],), .12, guard)
            elif marker is not None:
                if use_step_turn:
                    step_turn(max(-700, min(700, round(marker[0] * 2.2))), guard)
                else:
                    native.hotel_turn('left_small' if marker[0] < 0 else 'right_small', guard)
            changed = monotonic()
            task.sleep(.18)
        elif checkout_move:
            if target == 'checkout_scan':
                if checkout_scans >= MAX_SCANS:
                    return stop('未找到退房离店标记，已停止扫视。')
                checkout_scans += 1
                step_turn(SCAN_MAX_STEP, guard)
                task.sleep(.25)
                continue
            if checkout_steps >= 14:
                return stop('退房离店未到交互范围，已停止移动。')
            checkout_steps += 1
            marker = hotel_special.checkout_marker(current)
            if target == 'checkout_walk':
                def lost_exit():
                    seen = hotel_special.checkout_marker(sample()[0])
                    return not seen or abs(hotel_special.checkout_offset(seen))>155
                native.activity_keys(('w',), .85 if marker[2]<120 else .32, guard, release_when=lost_exit)
            elif target in ('checkout_a','checkout_d'):
                native.activity_keys((target[-1],), .12, guard)
            else:
                offset = hotel_special.checkout_offset(marker)
                step_turn(max(-700,min(700,round(offset*2.4))),guard)
            task.sleep(.18)
        elif target in ('phone_a','phone_d'):
            native.activity_keys((target[-1],), .12, guard)
            task.sleep(.2)
        elif target in ('phone_left', 'phone_right'):
            offset,_ = hotel_special.phone_marker(current)
            step_turn(max(-700,min(700,round(offset*2.5))),guard)
            task.sleep(.18)
        elif target == 'event_step':
            # 自身移动时电话可能偏出前进线。短段结束后重新核对任务与交互按钮。
            def phone_lost():
                marker = hotel_special.phone_marker(sample()[0])
                return marker is None or abs(marker[0])>170
            native.activity_keys(('w',), .55, guard, release_when=phone_lost)
        elif target == 'f':
            task.info_set('旅馆复核通过', f'确认动作={action}，任务目标={last_objective or "未读到"}')
            task.info_set('旅馆派发按键', f'实际按键=F，动作={label}')
            native.activity_keys(('f',), .06, guard)
            if label == '进入希尔伯特旅馆':
                card_teleporting = card_left_todo = False
                wagon_entering = True
                wagon_left_prompt = False
        elif move:
            if target == 'reverse':
                if not can_reverse or not track.kind or not track.close_approach or reverse_steps >= MAX_REVERSE_STEPS:
                    return stop(f'近门连续遮挡，短退 {MAX_REVERSE_STEPS} 次后仍未确认原门洞，已松键停止。')
                if useless_reverses >= 2:
                    return stop('连续短退未产生有效位移，不再机械消耗短退次数，已松键停止。')
                save_diag_screenshot('短退复核', current)
                task.info_set('旅馆复核通过', f'确认动作={action}，任务目标={last_objective or "未读到"}，{portal_detail_text()}')
                task.info_set('旅馆派发按键', f'实际按键=S(短退)，动作={label}')
                pending_feedback = {
                    'kind': 'reverse',
                    'before_bg': _static_bg_patch(current),
                    'before_room': run.room,
                    'keys': 'S(短退)',
                }
                native.hotel_reverse_step(guard)
                reverse_steps += 1
                door_misses = 0
                track.correct_stall = False
                track.portal = None
                track.post_reverse = True
                track.wide_recovery = True
                track.portal_until = 0.
                portal_adjust_dirs.clear()
                changed = monotonic()
                task.info_set('旅馆短退恢复', f'{track.kind} 第 {reverse_steps}/{MAX_REVERSE_STEPS} 次短退，重新取帧判断方向')
                task.sleep(.16)
                continue
            if (turns >= MAX_TURNS or steps >= MAX_STEPS or remaining_walk <= 0
                    or (label.startswith('寻找') and seeks >= 8)
                    or (label == '扫视寻找门' and scans >= MAX_SCANS)):
                return stop('未确认换房进度，已停止移动。')
            if label in ('复核左侧光幕', '复核右侧光幕'):
                # 三帧同房同位置，轻转一次使门名移出 HUD 或视野边缘，然后重新读门名和图标。
                delta = -TURN_FIRST_MAX_STEP if label == '复核左侧光幕' else TURN_FIRST_MAX_STEP
                outcome = step_turn(delta, guard)
                turns += 1
                task.info_set('旅馆找门诊断', f'{label}，{outcome}，等待完整门标')
                task.sleep(.15)
            elif label.startswith('寻找'):
                if search_anchor is None:
                    search_anchor = track.x, track.y
                outcome = native.hotel_turn(target, guard)
                turns += 1
                seeks += 1
                stale_turns += outcome == 'turned'
                door_misses = 0
                if outcome == 'turned' and hasattr(track, 'note_turn_shift'):
                    est_dx = -90 if 'right' in target else 90
                    track.note_turn_shift(est_dx)
                    last_turn_shift_text = f'{target}(预期{est_dx:+d}px)'
                task.info_set('旅馆找门诊断', f'搜索 {target}，{outcome}，坐标未更新转向 {stale_turns}/2，失联累计 {lock_misses}，尝试 {turns}/{MAX_TURNS}')
            elif label == '扫视寻找门':
                if use_step_turn:
                    while scans < MAX_SCANS and turns < MAX_TURNS:
                        step = turn_ctrl.scan_step()
                        outcome = step_turn(step, guard)
                        turns += 1
                        if outcome == 'turned':
                            scans += 1
                        door_misses = 0
                        task.info_set(
                            '旅馆找门诊断',
                            f'扫视 step={step:+d}，{outcome}，扫视 {scans}/{MAX_SCANS}，尝试 {turns}/{MAX_TURNS}',
                        )
                        if outcome != 'turned':
                            break
                        task.sleep(.14)
                        scan_frame, _ = sample()
                        scan_raw, scan_tier = hotel_door.room_evidence(scan_frame, task)
                        if (scan_raw != run.room
                                or stop_reason(scan_frame, scan_raw, scan_tier)
                                or not hotel_door.room_prompt(scan_frame, task, progress=scan_raw)):
                            break
                        probe = hotel_door.door_action(scan_frame, task, verified_prompt=True, track=track)
                        if probe or any(track.door_counts + track.other_counts) or track.block_search:
                            diagnose(
                                '扫视发现门标，停止扫视', scan_raw, tier=scan_tier,
                                detail=f'战斗门={track.door_counts[0]}，补给门={track.door_counts[1]}',
                            )
                            break
                else:
                    outcome = native.hotel_turn(target, guard)
                    turns += 1
                    if outcome == 'turned':
                        scans += 1
                    door_misses = 0
                    task.info_set('旅馆找门诊断', f'扫视 {target}，{outcome}，扫视 {scans}/{MAX_SCANS}，尝试 {turns}/{MAX_TURNS}')
            else:
                portal_mode = (label in ('对准近门光幕', '横移对准门洞')
                               or (use_step_turn and bool(getattr(track, 'portal', None))
                                   and target == 'w' and (track.door_stage == '同轴门标复核门洞'
                                   or not any(track.door_counts + track.other_counts))))
                follow_fn = track.follow_portal if portal_mode else (lambda f, turning=False: track.follow(f, turning=turning))
                # 起步前复查最新帧。微调后同一门标须连续两帧指向同一动作。
                pre_frame = sample()[0]
                pre_action = follow_fn(pre_frame)
                if pre_action != action:
                    diagnose('执行前局部复核失败，未移动', raw, tier=tier, objective=last_objective,
                             detail=f'拒绝原因={track.reject_reason or track.reason or "同一扇门的方向已变化"}，候选={action}，复核={pre_action}')
                    task.sleep(.04)
                    continue
                task.info_set('旅馆复核通过', f'确认动作={action}，任务目标={last_objective or "未读到"}，{portal_detail_text()}')
                attempts = 1 if (not portal_mode and track.door_stage == '局部补读找回同门') else (8 if use_step_turn else 4)
                overshot = False
                for attempt in range(attempts):
                    label, target = action
                    cur_x = getattr(track, 'x', 960)
                    cur_portal = getattr(track, 'portal', None)
                    portal_w = cur_portal[2] if portal_mode and cur_portal else 0
                    target_x = (
                        hotel_door.portal_aim_x(cur_portal, compensate=use_step_turn)
                        if (portal_mode and cur_portal)
                        else (hotel_door.aim_x_for(getattr(track, 'y', None)) if use_step_turn else 960)
                    )
                    align_tol = (
                        hotel_door.portal_tolerance(
                            cur_portal,
                            compensate=use_step_turn,
                            kind=track.kind or '',
                            correct_stall=getattr(track, 'correct_stall', False),
                        )
                        if (portal_mode and cur_portal)
                        else track.direction_margin()
                    )
                    if target in ('a', 'd'):
                        if not portal_mode or not cur_portal or not track.close_approach:
                            break
                        if track.side_steps >= 3 or remaining_walk < .12:
                            return stop('横移后仍未对准门洞，已停止移动。')
                        portal_adjust_dirs.append('L' if target == 'a' else 'R')
                        if (len(portal_adjust_dirs) >= 4
                                and portal_adjust_dirs[-4:] in (['L', 'R', 'L', 'R'], ['R', 'L', 'R', 'L'])):
                            return stop('近门反复左右偏移未能对准，已松键停止。')
                        track.side_steps += 1
                        task.info_set('旅馆门洞对齐', f'保持 W，短按 {target.upper()}，偏移 {cur_portal[0]-target_x:+d}px')
                        action = ('靠近'+track.kind,'w')
                    side = target if target in ('a','d') else None
                    if target == 'w' or side:
                        if not side:
                            portal_adjust_dirs.clear()
                        if not use_step_turn or track.close_approach or cur_portal:
                            first_leg_left = 0.
                        duration = min(first_leg_left or WALK_SECONDS, remaining_walk)
                        if track.midpoint_check:
                            task.info_set('旅馆半程校正', f'复核完成，门标 x={cur_x}，目标 x={target_x}，继续前进')
                            track.midpoint_check = False
                        track.correct_stall = False
                        if portal_mode:
                            track.begin_crossing()
                        keys_desc = f'W+{side.upper()}' if side else 'W'
                        task.info_set('旅馆派发按键', f'实际按键={keys_desc}，动作={label}，时限={duration:.2f}s')
                        before_walk_bg = _static_bg_patch(pre_frame)
                        started = monotonic()
                        why = _walk(native, guard, track, action, duration,
                                    turn_ctrl=turn_ctrl if use_step_turn else None, side=side)
                        elapsed = monotonic()-started
                        pending_feedback = {
                            'kind': 'strafe' if side else 'walk',
                            'before_bg': before_walk_bg,
                            'before_room': run.room,
                            'keys': keys_desc,
                        }
                        if track.crossing:
                            task.info_set('旅馆穿门', f'已对准黄色光幕并保持 W，松键原因={why}')
                            track.crossing = False
                        remaining_walk -= max(.12, elapsed)
                        run.door_walked = True
                        steps += 1
                        if elapsed >= .12:
                            last_door_progress = monotonic()
                        location = (f'门洞={track.portal}' if track.portal else
                                    f'门标=({getattr(track,"x",None)},{getattr(track,"y",None)})')
                        task.info_set('旅馆连续前进', f'{elapsed:.2f} 秒，{why}，{location}，本房剩余 {max(0,remaining_walk):.2f} 秒')
                        if track.correct_stall:
                            if track.stalls >= 2:
                                return stop('两次前进场景均未移动，未确认换房，已松键。')
                            save_diag_screenshot('移动卡墙', pre_frame)
                            task.info_set('旅馆卡墙', '松开 W，重新核对房号和入口偏移，最多恢复一次')
                            previous = None
                            task.sleep(.15)
                            break
                        if first_leg_left:
                            first_leg_left = max(0., first_leg_left - elapsed)
                            if first_leg_left < .05 or why == '达到本段时限':
                                first_leg_left = 0.
                                if not track.close_approach and not track.portal:
                                    track.midpoint_check = True
                                    task.info_set('旅馆半程校正', f'松开 W，重新核对原门，门标 x={getattr(track,"x",None)}，y={getattr(track,"y",None)}')
                                    task.sleep(.12)
                                break  # 回到外层复查房号、提示和同一扇门，再决定转向或直走。
                        if (attempt < 3 and remaining_walk > 0 and steps < MAX_STEPS
                                and _reacquire(task, sample, track, action, why)):
                            continue
                        break
                    old_x = cur_x
                    offset = old_x - target_x
                    before_turn_bg = _static_bg_patch(pre_frame)
                    if use_step_turn:
                        # 已进入可通行容差或方向与偏差矛盾时立刻停止微调，交由新帧决定前进。
                        if abs(offset) <= align_tol:
                            task.info_set('旅馆移动反馈', f'偏差 {offset:+d}px 已在可通行容差 ±{align_tol}px 内，停止微调')
                            break
                        if ((target in ('right', 'right_small') and offset <= 0)
                                or (target in ('left', 'left_small') and offset >= 0)):
                            task.info_set('旅馆移动反馈', f'动作 {target} 与偏差 {offset:+d}px 方向不一致，停止转向重新核对')
                            break
                        # 近门不能一次甩出同一门洞的复核范围；死区上限与当前对齐容差 align_tol 一致，避免零步长死循环。
                        portal_cap = max(100, align_tol + 1)
                        correction = max(-portal_cap, min(portal_cap, offset)) if portal_mode else offset
                        step = turn_ctrl.compute_step(correction, overshot=overshot, max_deadband=align_tol)
                        if step == 0:
                            task.info_set('旅馆移动反馈', f'偏差 {offset:+d}px 进入转向死区，停止微调等待新帧')
                            break
                        if portal_mode:
                            portal_adjust_dirs.append('L' if step < 0 else 'R')
                            if (len(portal_adjust_dirs) >= 4
                                    and portal_adjust_dirs[-4:] in (['L', 'R', 'L', 'R'], ['R', 'L', 'R', 'L'])):
                                return stop('近门反复左右偏移未能对准，已松键停止。')
                        task.info_set('旅馆派发按键', f'实际按键=鼠标转向({step:+d})，动作={label}，偏移={offset:+d}px')
                        outcome = step_turn(step, guard)
                        turns += 1
                        if outcome == 'turned':
                            last_door_progress = monotonic()
                            if portal_mode:
                                track.last_turn_px = round(step * turn_ctrl.px_per_unit)
                            elif hasattr(track, 'note_turn_shift'):
                                est_dx = -round(step * turn_ctrl.px_per_unit)
                                track.note_turn_shift(est_dx)
                                last_turn_shift_text = f'step={step:+d}(预期{est_dx:+d}px)'
                        task.info_set(
                            '旅馆找门诊断',
                            f'{target} step={step:+d}，门标偏移 {offset:+d}px（目标x={target_x}），增益={turn_ctrl.px_per_unit:.2f}，{outcome}，尝试 {turns}/{MAX_TURNS}',
                        )
                    else:
                        step = 0
                        task.info_set('旅馆派发按键', f'实际按键=转向({target})，动作={label}，偏移={offset:+d}px')
                        outcome = native.hotel_turn(target, guard)
                        turns += 1
                        if outcome == 'turned':
                            last_door_progress = monotonic()
                        task.info_set('旅馆找门诊断', f'{target}，门标偏移 {offset:+d}px，{outcome}，尝试 {turns}/{MAX_TURNS}')
                    if turns >= MAX_TURNS or attempt == attempts-1 or outcome != 'turned':
                        break
                    task.sleep(.15 if use_step_turn else .11)
                    next_frame = sample()[0]
                    next_action = follow_fn(next_frame) if portal_mode else track.follow(next_frame, turning=True)
                    if not next_action:
                        break
                    if use_step_turn:
                        new_x = getattr(track, 'x', old_x)
                        new_portal = getattr(track, 'portal', None)
                        new_target_x = (
                            hotel_door.portal_aim_x(new_portal, compensate=True)
                            if (portal_mode and new_portal)
                            else hotel_door.aim_x_for(getattr(track, 'y', None))
                        )
                        new_tol = (
                            hotel_door.portal_tolerance(
                                new_portal,
                                compensate=True,
                                kind=track.kind or '',
                                correct_stall=getattr(track, 'correct_stall', False),
                            )
                            if (portal_mode and new_portal)
                            else track.direction_margin()
                        )
                        new_offset = new_x - new_target_x
                        turn_ctrl.observe(old_x, new_x, step)
                        last_turn_shift_text = f'step={step:+d}(实测{new_x - old_x:+d}px)'
                        if abs(new_offset) < abs(offset) - 4 or abs(new_offset) <= new_tol:
                            last_door_progress = monotonic()
                        overshot = (old_x - target_x) * new_offset < 0
                        bg_diff = _bg_change(before_turn_bg, _static_bg_patch(next_frame))
                        bg_txt = f'{bg_diff:.1f}' if bg_diff is not None else '未测'
                        if portal_mode:
                            if abs(new_offset) <= new_tol or (next_action and next_action[1] == 'w'):
                                ineffective_moves = 0
                                task.info_set(
                                    '旅馆移动反馈',
                                    f'按键=鼠标转向({step:+d})，结果=已进入可通行容差(±{new_tol}px)，背景变化={bg_txt}，偏差={offset:+d}px->{new_offset:+d}px',
                                )
                                pre_frame = next_frame
                                action = next_action
                                break
                            if abs(new_offset) < abs(offset) - 6:
                                ineffective_moves = 0
                                fb_res = '偏差减小（改善）'
                            elif abs(new_offset) > abs(offset) + 10:
                                ineffective_moves += 1
                                fb_res = f'偏差增大（连续无改善={ineffective_moves}）'
                            else:
                                ineffective_moves += 1
                                fb_res = f'偏差无改善（连续无改善={ineffective_moves}）'
                            task.info_set(
                                '旅馆移动反馈',
                                f'按键=鼠标转向({step:+d})，结果={fb_res}，背景变化={bg_txt}，偏差={offset:+d}px->{new_offset:+d}px',
                            )
                            if ineffective_moves >= 2:
                                save_diag_screenshot('移动无改善', next_frame)
                                track.wide_recovery = True
                                ineffective_moves = 0
                                if not overshot:
                                    track.portal = None
                                    task.info_set('旅馆重定位', '近门连续转向无改善，停止沿原方向重复并放开宽域重定位')
                                    break
                    pre_frame = next_frame
                    action = next_action
                    task.sleep(.035)
                    if follow_fn(sample()[0]) != action:
                        break
        elif isinstance(target, tuple):
            registering = label.startswith('登记入住难度')
            roster_submitting = label == '选人登记入住'
            reshape_confirm = label == '确认催化剂重塑'
            card_action = label[2:] in ('礼宾卡', '催化剂', '纪念品', '催化剂重塑')
            buff_kind = label[2:] if card_action and label[2:] in hotel_cards.BUFF_KINDS else None
            group_names = hotel_cards.group_names(current, task, buff_kind) if buff_kind else None
            if (buff_kind and label.startswith('确认') and run.pending_names and group_names
                    and run.pending_names != group_names):
                previous = None  # 类型相同但牌面已变，不在新一组上补按旧的确认。
                task.sleep(.12)
                continue
            def before_click():
                guard()
                if action == hotel_special.EVENT_CONTINUE and getattr(native, 'point', None) is not None:
                    fresh, _ = sample()
                    room_now, tier_now = hotel_door.room_evidence(fresh,task)
                    if (stop_reason(fresh,room_now,tier_now) or room_now != raw
                            or event_overlay(fresh,room_now) != action):
                        raise _ChangedBeforeClick
                    guard()
                if action == hotel_special.SUMMARY_EXIT and getattr(native, 'point', None) is not None:
                    fresh, _ = sample()
                    if hotel_special.summary_exit(fresh,task,run.room) != action:
                        raise _ChangedBeforeClick
                    guard()
                if label.startswith('电话对白·') and getattr(native, 'point', None) is not None:
                    fresh, _ = sample()
                    if (hotel_special.stop_reason(fresh,task)
                            or hotel_special.phone_dialogue(fresh,task,run.room) != action):
                        raise _ChangedBeforeClick
                    guard()
                if card_action and getattr(native, 'point', None) is not None:
                    fresh, _ = sample()
                    if (free_choice(fresh, hotel_special.stop_reason(fresh, task)) != action
                            or (next_group and hotel_cards.group_names(fresh, task, buff_kind) != signature[3])):
                        raise _ChangedBeforeClick
                    guard()
                if (registering or label in _ENTRY_JITTER_LABELS) and getattr(native, 'point', None) is not None:
                    fresh, matches = sample()
                    latest_entry = hotel_entry.entry_action(fresh, task, matches)
                    if not latest_entry or latest_entry[0] != label:
                        raise _ChangedBeforeClick
                    if (label not in _ENTRY_JITTER_LABELS and latest_entry != action):
                        raise _ChangedBeforeClick
                    if (label in _ENTRY_JITTER_LABELS
                            and (not isinstance(latest_entry[1], tuple)
                                 or any(abs(x - y) > 8 for x, y in zip(latest_entry[1], target)))):
                        raise _ChangedBeforeClick
                    guard()
                if roster_submitting and getattr(native, 'point', None) is not None:
                    fresh, _ = sample()
                    fresh_dec = hotel_roster.roster_action(fresh, task, recognizer=get_char_recog())
                    if not fresh_dec or fresh_dec.action != action:
                        raise _ChangedBeforeClick
                    guard()
            try:
                if label in ('选择礼宾卡','选择纪念品'):
                    # 目标已连续复核三帧。用槽位快捷键，避免移鼠触发金边动画。
                    centers = hotel_special.SOUVENIR_CENTERS if label == '选择纪念品' else hotel_cards.CARD_CENTERS
                    slot = centers.index(target) + 1
                    native.activity_keys((str(slot),), .06, guard)
                elif card_action and label.startswith('确认'):
                    # 第三帧已核实 F 确认、空费用栏和选中状态/重塑布局。避免悬停或误点右卡刷新箭头。
                    task.info_set('旅馆复核通过', f'确认动作={action}，重塑/牌组={signature[3]}')
                    task.info_set('旅馆派发按键', f'实际按键=F，动作={label}')
                    native.activity_keys(('f',), .06, guard)
                else:
                    native.click_client('hotel_'+label, target, before_click)
            except _ChangedBeforeClick:
                task.info_set('旅馆复核', '页面或目标发生变化，未点击，重新识别')
                task.sleep(.12)
                continue
            if action == hotel_special.SUMMARY_EXIT:
                task.info_set('旅馆操作',label)
                return '已点击退房结算页退出，未操作奖励或重新挑战。'
            if card_action:
                if reshape_confirm:
                    run.record_confirmed_reshape(signature[3])
                    card_gap_frames['催化剂重塑'] = 0
                    pair = signature[3]
                    task.info_set('旅馆重塑', f'{pair[0]} -> {pair[1]}' if pair and len(pair) >= 2 else '已确认重塑')
                    # 重塑完成后不假定下一步是寻门，重新识别后续页面（可能仍为选卡/重塑/开启战斗/选门）。
                elif label.startswith('选择'):
                    run.pending_card = label[2:], target[0]
                    run.pending_names = group_names
                    run.pending_choice = getattr(task, '_hotel_last_choice', None)
                    columns = (tuple(x for x, _ in hotel_special.SOUVENIR_CENTERS)
                               if label == '选择纪念品' else hotel_cards.CLICK_X)
                    task.info_set('旅馆选牌', f'{label[2:]} 第 {columns.index(target[0]) + 1} 张')
                else:
                    raw_confirmed = (hotel_cards.card_names(current, task, buff_kind)
                                     if (buff_kind and is_real_frame(current))
                                     else (hotel_special.souvenir_names(current, task)
                                           if (label == '确认纪念品' and is_real_frame(current)) else None))
                    if buff_kind:
                        run.record_confirmed_group(buff_kind, group_names or run.pending_names, raw_confirmed)
                    elif label == '确认纪念品':
                        run.record_confirmed_group('纪念品', raw_confirmed, raw_confirmed)
                    card_gap_frames[label[2:]] = 0
                    if run.room is not None and not room_battle_pending:
                        room_card_confirmed = True
                    # 只用已成功执行的选择，不用中间 OCR 过渡帧留下的候选。
                    if run.pending_card is not None:
                        task._hotel_last_choice = run.pending_choice
                        pending_key = run.pending_card
                    else:
                        last_choice = getattr(task, '_hotel_last_choice', None)
                        pending_key = last_choice[:2] if last_choice and last_choice[0] == label[2:] else None
                    picked_tags.extend(hotel_strategy.consume_selection_tags(task, pending_key))
                    run.pending_card = run.pending_names = run.pending_choice = None
            if label == '点击希尔伯特旅馆卡片':
                card_teleporting = True
                card_left_todo = False
                wagon_entering = wagon_left_prompt = False
            if label == '选择辉煌岁月层级' or registering or roster_submitting:
                card_teleporting = card_left_todo = False
                wagon_entering = wagon_left_prompt = False
            if registering:
                expected = label.removeprefix('登记入住难度')
                registered = authorized = difficulty_confirmed = True
                task.info_set('旅馆目标难度', expected)
            if roster_submitting:
                registered = roster_registered = True
            if next_group:
                if label.startswith('选择'):
                    run.sent.discard('确认' + label[2:])
                repeated = False
        else:
            return stop('未确认旅馆操作。')

        if (run.room or is_card_action) and not move:
            run.sent.add(label)
        elif not run.room:
            last_entry = action
        task.info_set('旅馆操作', label)
        if not move:
            last_sent[label] = monotonic()
            if repeated:
                retries[label] = retries.get(label, 0) + 1
                task.info_set('旅馆重试', f'{label} {retries[label]}/3')
            else:
                changed = last_sent[label]
        task.sleep(.04 if target == 'w' else .12 if move else .20)
