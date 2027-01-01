"""从 AutoEstateTask 提取的共享地产执行循环，不改变 EstateRun 的判定规则。"""
from dataclasses import dataclass, replace
from typing import Any, Callable, Iterable

from src.daily_flow import reconnect
from src.daily_flow.reconnect import monotonic
from src.daily_flow.actions import check_task_runtime
from src.daily_flow.contracts import ActionPlan
from src.daily_flow.window_retry import INTERRUPTIONS
from src.estate import ESTATE, UNKNOWN, amount_stable, pair, same_stage
from src.estate_run import BONUS, ESC, INCOME, PARTIAL, button

PRESEND_RECHECK_SECONDS = 3.0
PRESEND_RECHECK_FRAMES = 6
_PRESEND_GATEWAY_ERROR = '动作前页面或目标变化，本次未发送。'


class PresendCheckError(RuntimeError):
    """动作前视觉复核不符，尚未进入输入驱动。"""


class PageMoved(PresendCheckError):
    """按 Esc 前的复读已经不是原来那一页，没有发送。"""


class _DriverProbe:
    """只记录是否进入过驱动，原样转发 pending 和 send。"""

    def __init__(self, driver: Any):
        self._driver = driver
        self.entered = False

    @property
    def pending(self):
        return getattr(self._driver, 'pending', None)

    def send(self, action: str, boxes: Any) -> None:
        self.entered = True
        self._driver.send(action, boxes)


@dataclass
class EstateCycleResult:
    report: str
    home: bool
    pending: str | None
    actions: int
    mutating_actions: int
    verified_actions: int
    incomplete_evidence: bool = False
    skipped_cooldown: bool = False
    locked_actions: tuple[str, ...] = ()
    error: str = ''
    notes: tuple[str, ...] = ()
    presend_rejected: bool = False


def estate_error_types() -> tuple[type[BaseException], ...]:
    try:
        import psutil
        import pywintypes
    except ImportError:
        return (RuntimeError, OSError)
    return (RuntimeError, OSError, psutil.Error, pywintypes.error)


def run_estate_cycle(task: Any, flow: Any, driver: Any, next_image: Callable[[], tuple[Any, Any, Any]], *,
                     gateway: Any, lease: Any, live: bool, scope: str,
                     allowed_actions: Iterable[str] | None = None,
                     error_types: tuple[type[BaseException], ...] = (RuntimeError, OSError)) -> EstateCycleResult:
    allowed = None if allowed_actions is None else frozenset(allowed_actions)
    observe = getattr(flow, 'observe', None)
    read_page = next_image

    def next_image():
        # 一键日常与独立入口共用：记下本帧拒绝分类，标题已确认但读数不全时换成 PARTIAL（#90）。
        before = reconnect.recoveries()
        view, boxes, logs = read_page()
        if before != reconnect.recoveries():
            flow.session.last = None
        return (observe(view, logs) if callable(observe) else view), boxes, logs

    action_count = verified_actions = mutating_dispatched = action_seq = 0
    if live:
        driver.journal = gateway.journal
    locked_actions: list[str] = []
    error = ''
    presend_rejected = False
    try:
        while not flow.finished:
            check_task_runtime(task)
            expired = getattr(gateway, 'expired', None)
            if callable(expired) and expired():
                raise RuntimeError('超过总超时，未发送输入。')
            view, boxes, _ = next_image()
            check_task_runtime(task)
            task.info_set('识别页面', view.page)
            if view == PARTIAL:
                # 已确认地产页但读数不全（#79），不显示 '? / ?' 或 None。
                for name in ('普通收益', '余额', '里程碑可领', '冷却秒数'):
                    task.info_set(name, '读数不全')
            elif view.page == ESTATE:
                task.info_set('普通收益', pair(view.amount))
                task.info_set('余额', pair(view.balance))
                task.info_set('里程碑可领', str(view.milestone_ready))
                task.info_set('冷却秒数', str(view.cooldown))
            tick_view = view
            locked_milestone = allowed is not None and BONUS not in allowed and view.milestone_ready is True
            if locked_milestone:
                tick_view = replace(view, milestone_ready=False)
            pending = flow.pending
            notes_before = len(flow.notes)
            view_now, view_wall = monotonic(), reconnect.wall_time()
            action = flow.tick(tick_view, view_now, real_now=view_wall)
            if locked_milestone:
                if BONUS not in locked_actions:
                    locked_actions.append(BONUS)
                for index in range(notes_before, len(flow.notes)):
                    if flow.notes[index] == '里程碑未亮，跳过。':
                        flow.notes[index] = '里程碑操作未纳入统一入口证据范围，已锁定。'
                        break
            if pending and pending != flow.pending:
                driver.confirmed(pending)
                verified_actions += 1
                if pending == INCOME and getattr(flow, 'income_status_only', False):
                    task.info_set('普通收益', '已进入冷却')
                else:
                    task.info_set('到账核验', pending)
            if action:
                if allowed is not None and action not in allowed:
                    raise RuntimeError(f'操作 {action} 未纳入统一入口证据范围，未发送。')
                check_task_runtime(task)
                action_seq += 1
                mutating = action in (BONUS, INCOME)

                def _backfill_stage(current: Any) -> None:
                    if (action == INCOME and getattr(flow, 'income_status_only', False)
                            and getattr(flow, 'before', None) is not None
                            and flow.before.stage is None and current.stage is not None):
                        flow.before = replace(flow.before, stage=current.stage)

                def _check_frame(current: Any, fresh: Any):
                    if monotonic() >= flow.deadline:
                        # 补按还没发出去就过了这一步的时限：不发送，交给本步自己停下，不另报一次超时。
                        if action == ESC and getattr(flow, 'extra', False):
                            raise PageMoved('补按前已过这一步时限，本次未发送。')
                        raise RuntimeError('点击前复读超时（超过本步时限），本次未发送。')
                    if action == ESC:
                        if current.page == view.page:
                            return 'ok'
                        err = PageMoved('返回前页面变化，本次未发送。')
                        if getattr(flow, 'extra', False) or current.page != UNKNOWN:
                            return 'stop', err
                        return 'retry', err
                    if action == INCOME and getattr(flow, 'income_status_only', False):
                        # 收益仍可领取、阶段（若已读出）及里程碑状态未变化才允许使用当前帧的真实按钮。
                        state_ok = (current.page == ESTATE and current != PARTIAL
                                    and current.ready and view.ready
                                    and same_stage(view, current)
                                    and current.milestone_ready == view.milestone_ready)
                        if state_ok and button(action, fresh) is not None:
                            return 'ok'
                        err = PresendCheckError('点击前地产状态已变化，本次未点击。')
                        if current.page == UNKNOWN or current == PARTIAL or state_ok:
                            return 'retry', err
                        return 'stop', err
                    if action == BONUS:
                        fresh_elapsed = max(0.0, monotonic() - view_now, reconnect.wall_time() - view_wall)
                        cd_ok = ((view.cooldown is None and current.cooldown is None)
                                 or (view.cooldown is not None and current.cooldown is not None
                                     and 0 < current.cooldown <= view.cooldown
                                     and view.cooldown - current.cooldown <= max(3.0, fresh_elapsed + 1.5)))
                        state_ok = (replace(current, amount=view.amount, cooldown=view.cooldown) == view
                                    and cd_ok and amount_stable(view, current, fresh_elapsed))
                        if state_ok and button(action, fresh) is not None:
                            return 'ok'
                        err = PresendCheckError('点击前页面或目标变化，本次未点击。')
                        if current.page == UNKNOWN or current == PARTIAL or state_ok:
                            return 'retry', err
                        return 'stop', err
                    if current == view and button(action, fresh) is not None:
                        return 'ok'
                    err = PresendCheckError('点击前页面或目标变化，本次未点击。')
                    if current.page == UNKNOWN or current == PARTIAL or current == view:
                        return 'retry', err
                    return 'stop', err

                def observe_fresh() -> tuple[Any, Any]:
                    if not live:
                        return view, boxes
                    recheck_end = min(flow.deadline, monotonic() + PRESEND_RECHECK_SECONDS)
                    checked = getattr(flow, 'checked', None)
                    online = reconnect.recoveries()
                    prev_ok = last_error = None
                    for attempt in range(PRESEND_RECHECK_FRAMES + 1):
                        if attempt:
                            if monotonic() >= recheck_end:
                                break
                            lease.assert_valid()
                            check_task_runtime(task)
                            if callable(expired) and expired():
                                raise RuntimeError('超过总超时，未发送输入。')
                            if INTERRUPTIONS.blocked is not None or INTERRUPTIONS.hard_stop is not None:
                                raise RuntimeError(INTERRUPTIONS.hard_stop or INTERRUPTIONS.blocked)
                            task.sleep(.15)
                            if monotonic() >= recheck_end:
                                break
                        current, fresh, _ = next_image()
                        if callable(checked):
                            checked(current, monotonic())
                        # 取帧可能等待重连。恢复首帧只作新证据的起点，不沿用断线前的候选。
                        resumed = online != reconnect.recoveries()
                        if resumed:
                            online = reconnect.recoveries()
                            prev_ok = None
                            if action == ESC and getattr(flow, 'extra', False):
                                raise PageMoved('返回前页面变化，本次未发送。')
                        verdict = _check_frame(current, fresh)
                        # 正常首帧沿用步骤时限，只有补读或重连后的新证据受短时限约束。
                        if (attempt or resumed) and monotonic() >= recheck_end:
                            break
                        if verdict != 'ok':
                            kind, last_error = verdict
                            if kind == 'stop':
                                raise last_error
                            prev_ok = None
                            continue
                        if prev_ok is not None and not same_stage(prev_ok, current):
                            raise PresendCheckError('点击前地产状态已变化，本次未点击。')
                        if prev_ok is not None or (not attempt and not resumed):
                            _backfill_stage(current)
                            return current, fresh
                        prev_ok = current
                    if monotonic() >= flow.deadline or last_error is None:
                        raise RuntimeError('点击前复读超时（超过本步时限），本次未发送。')
                    raise last_error

                def target_ok(current: Any, fresh: Any) -> bool:
                    if current.page != view.page:
                        return False
                    return action == ESC or button(action, fresh) is not None

                plan = ActionPlan(
                    module_id='estate',
                    action_id=f'estate-{action_seq}-{action}',
                    expected_page=view.page,
                    target_key=action,
                    expected_effect='等待新画面核验' if mutating else '等待新页面稳定',
                    timeout=max(0.0, flow.deadline - monotonic()),
                    mutating=mutating,
                )
                probe = _DriverProbe(driver)
                try:
                    gateway.dispatch(plan, lease, driver=probe, observe_fresh=observe_fresh,
                                     target_ok=target_ok, driver_managed_pending=True)
                except PageMoved:
                    if getattr(flow, 'extra', False):
                        flow.extra = False  # 这一下没发出去，不占补按次数
                        continue  # 补按前画面自己动了：上一次 Esc 刚生效，不用再按，接着看到了哪一页
                    presend_rejected = (not probe.entered and mutating_dispatched == 0
                                        and not getattr(driver, 'pending', None)
                                        and INTERRUPTIONS.blocked is None and INTERRUPTIONS.hard_stop is None
                                        and not (callable(expired) and expired()))
                    raise
                except RuntimeError as exc:
                    if (isinstance(exc, PresendCheckError)
                            or (type(exc) is RuntimeError and str(exc) == _PRESEND_GATEWAY_ERROR)):
                        presend_rejected = (not probe.entered and mutating_dispatched == 0
                                            and not getattr(driver, 'pending', None)
                                            and INTERRUPTIONS.blocked is None and INTERRUPTIONS.hard_stop is None
                                            and not (callable(expired) and expired()))
                    raise
                # 驱动已发送：入页计时从这里开始，发送前复读和前台核对不占用等待时间（#90）。
                dispatched = getattr(flow, 'dispatched', None)
                if callable(dispatched):
                    dispatched(action, monotonic(), real_now=reconnect.wall_time())
                action_count += 1
                if mutating:
                    mutating_dispatched += 1
                task.info_set('本次操作', action)
            if not flow.finished:
                task.sleep(.15)
    except error_types as exc:
        error = str(exc)
        flow.notes.append(error)
        if getattr(driver, 'pending', None):
            flow.notes.append('未核实提交结果，停止领取。')
        task.log_info(str(exc))

    report = flow.report(scope)
    task.info_set('任务结果', report)
    pending = getattr(driver, 'pending', None)
    if mutating_dispatched > verified_actions and not pending:
        pending = '结果不明'
    return EstateCycleResult(
        report=report,
        home=flow.home,
        pending=pending,
        actions=action_count,
        mutating_actions=mutating_dispatched,
        verified_actions=verified_actions,
        incomplete_evidence=getattr(flow, 'incomplete_evidence', False),
        skipped_cooldown=getattr(flow, 'skipped_cooldown', False),
        locked_actions=tuple(locked_actions),
        error=error,
        notes=tuple(flow.notes),
        presend_rejected=presend_rejected,
    )
