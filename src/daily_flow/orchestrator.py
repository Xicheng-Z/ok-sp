"""一键日常总调度。只编排已有能力，不实现第二套截图、OCR、输入或任务队列。"""
from math import isfinite
from typing import Any, Iterable

from src.daily_flow.reconnect import monotonic
from src.daily_flow.actions import (
    ActionGateway,
    LeaseBusy,
    WindowLeaseManager,
    check_task_runtime,
    default_lease_manager,
)
from src.daily_flow.contracts import (
    AUTO_EVIDENCE,
    DailyModule,
    EvidenceLevel,
    ModuleResult,
    ModuleStatus,
)
from src.daily_flow import daily_order, extras
from src.daily_flow.journal import ActionJournal, lock_for
from src.daily_flow.journal_parse import DAILY
from src.daily_flow.report import DailyReport
from src.daily_flow.window_retry import INTERRUPTIONS, MAX_RESUMES, UNCLEAR_INPUT

_MISSING = object()
_AUTH = '自动执行授权'
_TIMEOUT = '总超时（秒）'
_DONE = (ModuleStatus.COMPLETED, ModuleStatus.SKIPPED_NO_WORK, ModuleStatus.SKIPPED_COOLDOWN)


def _receipts(result: ModuleResult) -> tuple[frozenset, frozenset] | None:
    """模块结果另带的回执身份 (已提交, 已核验)，用于窗口恢复后的计数交接（#105）。

    可选约定，未写入 contracts.py：结果对象若有 `submitted_receipts` 与 `verified_receipts`，
    二者须是该模块本轮至今全部回执的稳定身份（如回执序号）的累计集合，重进后会再次带上已报告过的回执；
    结果的 actions / verified_actions 应等于两集合大小。编排器对这类结果按身份取并集，只在本项最终结果计一次，
    中断那次不先加入总览。目前只有历练（`daily_training.TrainingResult`）提供。
    没有这两项的普通结果走原路径：被打断且真正重进时，先把该次计数加入总览，最终结果再由调用方加一次。
    """
    submitted = getattr(result, 'submitted_receipts', None)
    verified = getattr(result, 'verified_receipts', None)
    if submitted is None or verified is None:
        return None
    return frozenset(submitted), frozenset(verified)


class DailyOrchestrator:
    def __init__(self, task: Any, modules: Iterable[DailyModule], actions: ActionGateway, *,
                 config: dict | None = None, lease_manager: WindowLeaseManager | None = None,
                 clock=monotonic, propagate_exceptions: tuple[type[BaseException], ...] = (),
                 on_progress=None, extra_schedule: extras.Schedule | None = None):
        self.task = task
        self.modules = sorted(modules, key=lambda module: module.order)
        self.actions = actions
        self.config = config if config is not None else getattr(task, 'config', {})
        self.lease_manager = lease_manager or default_lease_manager()
        self.clock = clock
        self.propagate_exceptions = propagate_exceptions
        self.on_progress = on_progress
        self.extra_schedule = extra_schedule

    def _kind(self, key) -> str | None:
        """与 ok-script core/config_schema.resolve_config_type 一致：只写 options 的配置同样是下拉。

        照抄而不导入，避免调度层在顶层依赖 OK。
        """
        types = getattr(self.task, 'config_type', None)
        spec = types.get(key) if isinstance(types, dict) else None
        if not isinstance(spec, dict):
            return None
        if spec.get('type'):
            return spec['type']
        if 'buttons' in spec or 'callback' in spec:
            return 'button'
        if 'options' in spec:
            defaults = getattr(self.task, 'default_config', None)
            default = defaults.get(key) if isinstance(defaults, dict) else None
            return 'multi_selection' if isinstance(default, list) else 'drop_down'
        return None

    def _enabled(self, module: DailyModule) -> bool | None:
        """模块是否启用：True / False；配置格式无效时返回 None（#116）。

        OK 原生界面的开关只写入 True / False，其他值（字符串 "false"、数字、None 等）一律无效，
        不按真假值猜测。未出现的键沿用原约定视为开启。下拉选择类配置（如历练目标）不是开关：
        值在该项选项中即视为启用，是否真正执行由构建模块时的选择校验决定。
        """
        key = getattr(module, 'config_key', getattr(module, 'title', module.module_id))
        value = self.config.get(key, _MISSING)
        if value is _MISSING:
            return True
        if self._kind(key) == 'drop_down':
            # 选项内的值（包括历练的「不刷」）只表示「已配置」；build_modules 不会为「不刷」构建 DailyTraining，
            # 是否真正执行仍由构建模块时的选择校验决定。
            spec = self.task.config_type[key]
            options = spec.get('options')
            valid = isinstance(value, str) and isinstance(options, (list, tuple)) and value in options
            return True if valid else None
        return value if isinstance(value, bool) else None

    def _timeout(self) -> float | None:
        """总超时秒数；0 表示不设整轮时限（缺省同 0）。无效时返回 None（#117）。

        接受非负有限的 int / float，以及能转成这类数的字符串（如 "600"、" 1.5 "）。
        布尔值、None、空白或非法文本、NaN、正负无穷、负数和转换溢出都无效。
        """
        value = self.config.get(_TIMEOUT, 0)
        if isinstance(value, bool) or not isinstance(value, (int, float, str)):
            return None
        try:
            timeout = float(value)
        except (ValueError, OverflowError):
            return None
        if not isfinite(timeout) or timeout < 0:
            return None
        return timeout

    @staticmethod
    def _evidence(module: DailyModule) -> EvidenceLevel:
        return getattr(module, 'evidence_level', EvidenceLevel.BLOCKED)

    @staticmethod
    def _result(module: DailyModule, status: ModuleStatus, note: str = '',
                evidence: EvidenceLevel | None = None, **fields: Any) -> ModuleResult:
        return ModuleResult(
            module_id=module.module_id,
            title=getattr(module, 'title', ''),
            status=status,
            evidence_level=evidence or DailyOrchestrator._evidence(module),
            note=note,
            **fields,
        )

    def _run_once(self, module: DailyModule, lease, options: dict) -> ModuleResult:
        try:
            result = module.run(self.task, lease, self.actions, **options)
        except Exception as error:
            if self.propagate_exceptions and isinstance(error, self.propagate_exceptions):
                raise
            result = self._result(
                module, ModuleStatus.FAILED,
                f'{type(error).__name__}: {error}', returned_home=False)
        if not isinstance(result, ModuleResult):
            result = self._result(
                module, ModuleStatus.FAILED, '模块返回了无效结果。', returned_home=False)
        return result

    def _run_resumable(self, module: DailyModule, lease, options: dict,
                       report: DailyReport) -> tuple[ModuleResult, bool, int]:
        """弹窗或失焦打断本步骤时，只读等待窗口恢复，再从本步骤继续。

        已提交未确认的项目交给返回流程，不能重进。F10、玩家接管仍立即停。
        返回 (结果, 是否停止整轮, 已用恢复次数)。手动停止、继续次数用尽和等待失败都停止整轮：
        调用方不再走通用恢复，也不执行后续模块。普通失败保持原有处理。
        """
        wait = getattr(self.task, 'wait_window_ready', None)
        resumes = 0
        verified = 0
        seen = None  # 已出现过的回执身份 (提交, 核验)；只有带回执身份的模块（历练）才会有。
        while True:
            INTERRUPTIONS.clear()
            result = self._run_once(module, lease, options)
            own = (result.actions, result.verified_actions)
            receipts = _receipts(result)
            # 只认新增的已核验回执。无回执身份时保守地使用已核验数量的新高，
            # 防止每次重进重复报告同一笔就无限续期。
            if receipts is not None:
                if receipts[1] and (seen is None or receipts[1] - seen[1]):
                    resumes = 0
                seen = receipts if seen is None else (seen[0] | receipts[0], seen[1] | receipts[1])
            elif own[1] > verified:
                resumes = 0
                verified = own[1]
            if seen is not None:
                # 重进时模块会再次带上中断前的同一批回执：按身份取并集，只在本项最终结果里计一次。
                extra = own if receipts is None else (0, 0)
                result.actions = extra[0] + len(seen[0])
                result.verified_actions = extra[1] + len(seen[1])
            reason = INTERRUPTIONS.blocked
            if INTERRUPTIONS.hard_stop is not None:
                # 本轮已发生的手动停止信号不能被之后的检查替代，即使 F10 已松开。
                report.notes.append(f'「{module.title}」：{INTERRUPTIONS.hard_stop}，停止整轮自动输入。')
                if INTERRUPTIONS.hard_stop == UNCLEAR_INPUT and result.status in _DONE:
                    result.status = ModuleStatus.UNCONFIRMED  # 有操作结果不明，不能算完成
                return result, True, resumes
            if (result.status is ModuleStatus.NOT_RETURNED and result.verified_actions
                    and getattr(module, 'halt_on_failure', False) is True):
                return result, True, resumes
            if (not INTERRUPTIONS.resumable() or result.status in _DONE
                    or result.status is ModuleStatus.UNCERTAIN
                    or (result.status is ModuleStatus.UNCONFIRMED and result.actions > result.verified_actions)
                    or not callable(wait)
                    or (isinstance(self.actions.journal, ActionJournal) and self.actions.journal.skipped(module.module_id))
                    or self.actions.journal.has_pending() or self.actions.expired()):
                return result, False, resumes
            if resumes >= MAX_RESUMES:
                report.notes.append(f'「{module.title}」多次被窗口遮挡或失焦打断，连续恢复仍无新进展，停止整轮自动输入。')
                return result, True, resumes
            resumes += 1
            if hasattr(self.task, 'info_set'):
                self.task.info_set('窗口打断', f'「{module.title}」：{reason}，等待窗口恢复')
            daily_order.waiting(self.task, reason)
            try:
                ready = wait(lease, self.actions)
            finally:
                daily_order.waiting(self.task)
            if INTERRUPTIONS.hard_stop:
                report.notes.append(f'「{module.title}」：{INTERRUPTIONS.hard_stop}，停止整轮自动输入。')
                return result, True, resumes
            if not ready or self.actions.journal.has_pending() or self.actions.expired():
                result.note = (result.note + '；' if result.note else '') + '窗口持续遮挡或失焦，未继续输入'
                report.notes.append(f'「{module.title}」被打断后窗口未恢复，停止后续自动输入。')
                return result, True, resumes
            # 只有真正再进入一次时才把被打断那次计入报告；否则由调用方按最终结果计一次。
            # 带回执身份的计数已并入之后的结果，这里不再先加，避免同一回执计两次（#105）。
            if receipts is None:
                report.action_count += own[0]
                report.verified_count += own[1]
            report.notes.append(f'「{module.title}」被打断（{reason}），窗口恢复后从该项继续（第 {resumes} 次）。')

    def _return_after_skip(self, module, lease, options, report, resumes, pending, unchanged, recover, following):
        """只重识别返回路线，绝不重新运行结果不明的项目。与本项共用无进展恢复次数。"""
        wait = getattr(self.task, 'wait_window_ready', None)
        while not INTERRUPTIONS.hard_stop and not self.actions.expired() and unchanged():
            if INTERRUPTIONS.resumable():
                if not callable(wait) or resumes >= MAX_RESUMES:
                    return None
                resumes += 1
                daily_order.waiting(self.task, INTERRUPTIONS.blocked)
                try:
                    ready = wait(lease, self.actions, pending=pending) if pending else wait(lease, self.actions)
                finally:
                    daily_order.waiting(self.task)
                if not ready or INTERRUPTIONS.hard_stop or self.actions.expired() or not unchanged():
                    return None
                INTERRUPTIONS.finish_wait()
                report.notes.append(f'「{module.title}」窗口已恢复，只复核返回页面，不重复操作。')
            try:
                result = recover(following, lease, self.actions, **options)
            except Exception as error:
                if not INTERRUPTIONS.resumable() or isinstance(error, self.propagate_exceptions):
                    raise
                continue
            if not INTERRUPTIONS.resumable():
                return result

    def run(self) -> DailyReport:
        report = DailyReport.create()
        switches = [(module, self._enabled(module)) for module in self.modules]
        enabled = [module for module, on in switches if on is True]
        daily_order.follow(self.task, report, enabled)  # 任务页边跑边显示逐项结果
        invalid = [module for module, on in switches if on is None]
        authorized = self.config.get(_AUTH, False)

        # 只有真正的 True 才算授权；格式无效的授权或模块开关整轮不取租约、不调用模块（#116）。
        if authorized is not True and authorized is not False:
            note = f'自动执行授权设置无效（{type(authorized).__name__}），未发送任何输入。'
            report.notes.append(f'{note}请在设置中重新确认授权开关。')
            for module, on in switches:
                if on is not False:
                    report.modules.append(self._result(module, ModuleStatus.NOT_AUTHORIZED, note))
            return report.finish('not_authorized')

        if authorized is not True:
            for module in enabled:
                report.modules.append(self._result(
                    module, ModuleStatus.NOT_AUTHORIZED,
                    '未确认自动执行授权，未发送任何输入。'))
            report.notes.append('未确认自动执行授权；只读诊断请使用原有独立入口。')
            return report.finish('not_authorized')

        if invalid:
            names = '、'.join(f'「{getattr(module, "title", module.module_id)}」' for module in invalid)
            report.notes.append(f'{names}开关设置无效（应为开或关），整轮未执行；请在设置中重新切换该项。')
            for module, on in switches:
                if on is not False:
                    report.modules.append(self._result(
                        module, ModuleStatus.NOT_AUTHORIZED,
                        '开关设置无效，未发送任何输入。' if on is None else '其他开关设置无效，未执行。'))
            return report.finish('not_authorized')

        # 没有启用模块时沿用原路径（查待核验记录或 no_work），与 main 一致。
        timeout = self._timeout()
        if timeout is None and enabled:
            value = self.config.get(_TIMEOUT)
            # 超长整数的 repr 会触发 Python 的位数上限，只显示短值。
            short = (isinstance(value, float) or (isinstance(value, str) and len(value) <= 16)
                     or (type(value) is int and abs(value) < 10 ** 9))
            shown = repr(value) if short else type(value).__name__
            report.notes.append(f'{_TIMEOUT}设置无效（{shown}），未取输入租约、未执行任何模块；请重新填写秒数。')
            for module in enabled:
                report.modules.append(self._result(module, ModuleStatus.PENDING, '总超时设置无效，未执行。'))
            return report.finish('failed')

        root = self.actions.journal
        real = isinstance(root, ActionJournal) and root.kind == DAILY
        if root.has_pending():
            message = root.pending_message()
            for module in enabled:
                report.modules.append(self._result(module, ModuleStatus.UNCERTAIN, message))
            report.pending = True
            report.notes.append(message)
            return report.finish('uncertain')

        def records():
            return root.orchestration_locks() if isinstance(root, ActionJournal) else {}

        locks = records()
        report.initial_locks = locks.copy() if isinstance(root, ActionJournal) else None

        def locked(module):
            return lock_for(locks, module.module_id) is not None or (real and root.skipped(module.module_id))

        try:
            lease = self.lease_manager.acquire()
        except LeaseBusy as error:
            report.notes.append(str(error))
            return report.finish('busy')

        def _notify(stage, exc=None):
            if callable(self.on_progress):
                self.on_progress(report, stage, exc)

        try:
            if real:
                root.hold_for_daily()
            if not enabled:
                INTERRUPTIONS.clear()
                report.notes.append('没有启用任何模块，未执行。')
                if locks:
                    report.locked(locks.values())
                    return report.finish('uncertain')
                return report.finish('no_work')
            before = self.extra_schedule.split(enabled, self.config) if self.extra_schedule else {}
            if enabled[0].module_id in before:
                # 首项由单独任务在自身取得窗口并通过检查后激活断点。
                INTERRUPTIONS.clear()
            else:
                _notify('acquired')
            # 整轮只在这里算一次截止时间；窗口恢复后重进同一步骤沿用它，不重新计时。
            deadline = self.clock() + timeout if timeout > 0 else None
            self.actions.deadline = deadline
            self.actions.clock = self.clock
            stopped = timed_out = False
            continued = False
            handed = ''  # 上一项留下的共用页面，只交给紧接着的这一项
            for index, module in enumerate(enabled):
                check_task_runtime(self.task)
                batch = before.get(module.module_id)
                if batch and stopped:
                    report.modules.extend(extras.result(key, ModuleStatus.PENDING, extras.STOPPED) for key in batch)
                elif batch:
                    # 单独任务和退回大世界都要自己取得窗口，不能带着日常的租约进入。
                    lease.release()
                    lease = None
                    handed = ''
                    onward = extras.run(self.task, report, batch, active_locks=locks, expired=self.actions.expired)
                    timed_out = self.actions.expired()
                    stopped = not onward or timed_out or INTERRUPTIONS.hard_stop is not None
                    if timed_out:
                        report.notes.append(f'超过总超时，未开始「{module.title}」。')
                    if not stopped:
                        check_task_runtime(self.task)
                        try:
                            lease = self.lease_manager.acquire()
                        except LeaseBusy as error:
                            report.notes.append(str(error))
                            stopped = True
                        else:
                            if index == 0:
                                _notify('acquired')
                if stopped:
                    report.modules.append(self._result(
                        module, ModuleStatus.PENDING, '前序步骤停止，未执行。'))
                    continue
                start = getattr(self.task, 'start_daily', None)
                # 首批全被旧记录跳过时没有退页，仍需从当前页面启动日常。
                if (index == 0 and report.returned_home is None and callable(start) and not self.actions.expired()
                        and self._evidence(module) in AUTO_EVIDENCE):
                    INTERRUPTIONS.clear()
                    try:
                        start(lease, self.actions, locks, lambda: records() == locks)
                    except Exception as error:
                        if isinstance(error, self.propagate_exceptions):
                            raise
                        # 退页不成功就交给首项自己识别。待核记录仍在下面复查。
                    if INTERRUPTIONS.hard_stop is not None:
                        report.modules.append(self._result(
                            module, ModuleStatus.FAILED, INTERRUPTIONS.hard_stop, returned_home=False))
                        stopped = True
                        continue
                if root.has_pending() or records() != locks:
                    message = root.pending_message() or '回执与当前操作不匹配。'
                    report.pending = True
                    stopped = True
                    report.modules.append(self._result(
                        module, ModuleStatus.UNCERTAIN, message))
                    report.notes.append(message)
                    continue
                if locked(module):
                    note = f'{module.title}本轮已有未确认操作，跳过。'
                    report.modules.append(self._result(
                        module, ModuleStatus.SKIPPED_PENDING, note))
                    continue
                if deadline is not None and self.clock() >= deadline:
                    stopped = timed_out = True
                    report.modules.append(self._result(
                        module, ModuleStatus.PENDING, '超过总超时，未执行。'))
                    report.notes.append(f'超过总超时，未开始「{module.title}」。')
                    continue

                evidence = self._evidence(module)
                if evidence not in AUTO_EVIDENCE:
                    report.modules.append(self._result(
                        module, ModuleStatus.NOT_IMPLEMENTED,
                        f'尚未完成实机自动闭环（{evidence.value}），禁止自动输入。',
                        evidence=evidence))
                    continue

                if hasattr(self.task, 'info_set'):
                    self.task.info_set('当前模块', module.title)
                daily_order.begin(self.task, module)
                following = next((m for m in enabled[index+1:] if m.module_id in before or not locked(m)), None)
                # 菜单型模块不必把“结束”定义成大世界：最后一项也可以停在已确认的
                # 主菜单，下一次一键日常直接从同一菜单继续。只有后续模块确实
                # 支持菜单入口时才把交接意图传给它；不支持的项目仍各自回主界面。
                keep_menu = (getattr(module, 'supports_menu', False) is True
                             and (following is None or (
                                 following.module_id not in before
                                 and getattr(following, 'supports_menu', False) is True
                                 and self._evidence(following) in AUTO_EVIDENCE)))
                # 两项挨着、在同一个页面里做时，前一项做完留在那里，后一项用新画面确认后接着做。
                # 中间隔着别的项目，或后一项被锁定、不能执行时，照常各自回大世界。
                neighbour = enabled[index+1] if index + 1 < len(enabled) else None
                shared = getattr(module, 'shared_page', '')
                keep_page = bool(shared and neighbour is not None and neighbour.module_id not in before
                                 and not locked(neighbour)
                                 and getattr(neighbour, 'shared_page', '') == shared
                                 and self._evidence(neighbour) in AUTO_EVIDENCE)
                options = {name: value for name, value in (
                    ('keep_menu', keep_menu), ('keep_page', keep_page), ('start_page', handed)) if value}
                handed = ''
                scope = root.for_module(module.module_id) if isinstance(root, ActionJournal) else root
                self.actions.journal = scope
                result, stop_round, resumes = self._run_resumable(module, lease, options, report)
                self.actions.journal = root
                # 仅进入识别逻辑不能证明继续执行。只读完成与真正派发的动作都算进展。
                if locks and (result.status in _DONE or result.actions > 0 or result.verified_actions > 0):
                    continued = True
                # 同一轮的返回只允许交接，不得放开原项目或同资源的消费。
                current = records()
                own = current.get(module.module_id)
                if current != locks:
                    result.status = ModuleStatus.UNCERTAIN
                    if not own or own != scope.current or current != {**locks, own.kind: own}:
                        stop_round = True
                    else:
                        locks = current
                uncertain = real and result.status is ModuleStatus.UNCERTAIN
                if uncertain:
                    root.skip(module.module_id)
                    if own is not None:
                        result.pending_action = own.plan.action_id
                    what = f'{module.title}购买' if result.pending_action == 'gift_buy' else module.title
                    result.note = f'{what}没看清结果，本轮跳过。'
                    report.mark_unconfirmed(module.module_id)
                if INTERRUPTIONS.hard_stop:
                    stop_round = True
                return_only = real and root.skipped(module.module_id)
                if return_only and INTERRUPTIONS.blocked:
                    # 失焦前的页面不能用于交接。只允许等原窗口恢复、重新认路，绝不重进领奖模块。
                    result.returned_home = result.returned_menu = False

                # 模块已经用新画面确认停在主菜单时，不因为“本项部分完成”就把
                # 交接降级成回大世界。结果不明只允许交给能从该菜单启动的无关项目。
                # 仅导航且未提交时，操作未确认与已经复核主菜单可以同时成立。
                menu_verified = (result.status is ModuleStatus.UNCONFIRMED and result.navigation_only
                                 and not result.actions and not result.verified_actions)
                if result.returned_menu and not (keep_menu and (menu_verified or result.status in (
                        ModuleStatus.COMPLETED, ModuleStatus.SKIPPED_NO_WORK, ModuleStatus.PARTIAL) or uncertain)):
                    result.returned_menu = False
                    result.returned_home = False
                # 共用页面只在顺利做完时交接，其余情况按没有回到大世界处理。
                if result.returned_page:
                    result.returned_home = False
                    if keep_page and result.returned_page == shared and result.status in _DONE:
                        handed = shared
                    else:
                        result.returned_page = ''
                can_follow = next((m for m in enabled[index+1:] if not locked(m) and self._evidence(m) in AUTO_EVIDENCE), None)
                # 日常项都做完了，排在末尾的单独任务也算后面还有要做的。
                more = can_follow is not None or bool(self.extra_schedule and self.extra_schedule.tail)
                recover = getattr(self.task, 'recover_daily', None)
                halt = (getattr(module, 'halt_on_failure', False) is True
                        and result.status in (ModuleStatus.FAILED, ModuleStatus.PARTIAL,
                                              ModuleStatus.UNCONFIRMED, ModuleStatus.NOT_RETURNED,
                                              ModuleStatus.UNCERTAIN, ModuleStatus.NOT_IMPLEMENTED,
                                              ModuleStatus.NOT_AUTHORIZED))
                if uncertain and own and halt and not scope._returning:
                    # 明确要求停手的模块不能靠通用返回继续。
                    stop_round = True
                if uncertain and own and not scope._returning and not halt and callable(recover):
                    # 普通模块的异常退出不代替交接前的安全画面复核。
                    result.returned_home = result.returned_menu = False
                navigation_only = not own and result.navigation_only and not result.verified_actions
                if ((more or navigation_only or return_only) and callable(recover) and not stop_round
                        and not halt
                        and (own or uncertain or result.status in (ModuleStatus.FAILED, ModuleStatus.PARTIAL,
                                              ModuleStatus.UNCONFIRMED, ModuleStatus.NOT_RETURNED,
                                              ModuleStatus.NOT_AUTHORIZED, ModuleStatus.NOT_IMPLEMENTED))
                        and result.returned_home is not True and not result.returned_menu
                        and not self.actions.journal.has_pending() and not self.actions.expired()):
                    resume = None
                    # 后面还有要做的，才让本项先退出自己停留的页面；有一笔没看清结果时不动。
                    leave = getattr(module, 'leave_page', None) if more and not own else None
                    try:
                        if callable(leave) and not INTERRUPTIONS.blocked:
                            leave(self.task, lease, self.actions)
                        exit_page = getattr(module, 'pending_exit_page', None) if own else None
                        options = dict(exit_page=exit_page, pending=own) if exit_page else {}
                        if navigation_only or (uncertain and (not own or len(locks) > 1)):
                            # 原有的分项锁仍只挡相关项目。返回途中记录有任何变化就停手。
                            options['can_return'] = lambda: records() == locks
                        if return_only:
                            resume = self._return_after_skip(module, lease, options, report, resumes, own,
                                                             lambda: records() == locks, recover, can_follow)
                        else:
                            resume = recover(can_follow, lease, self.actions, **options)
                    except Exception as error:
                        if self.propagate_exceptions and isinstance(error, self.propagate_exceptions):
                            raise
                    if return_only and (INTERRUPTIONS.blocked or INTERRUPTIONS.hard_stop):
                        stop_round = True
                        why = INTERRUPTIONS.hard_stop or '窗口未能恢复'
                        report.notes.append(f'「{module.title}」{why}，停止后续自动输入。')
                    menu_ok = can_follow is None or getattr(can_follow, 'supports_menu', False)
                    if (not self.actions.journal.has_pending() and not self.actions.expired()
                            and INTERRUPTIONS.hard_stop is None and records() == locks
                            and not (INTERRUPTIONS.blocked and (own or return_only))
                            and (resume == 'home' or (resume == 'menu' and menu_ok))):
                        result.returned_home = resume == 'home'
                        result.returned_menu = resume == 'menu'
                        if result.status is ModuleStatus.NOT_RETURNED:
                            result.status = ModuleStatus.PARTIAL if result.verified_actions else ModuleStatus.FAILED
                        if more:
                            report.notes.append(f'{result.display_name()} 未完成；已确认可继续下一项。')
                report.modules.append(result)
                daily_order.finish(self.task)
                report.action_count += result.actions
                report.verified_count += result.verified_actions
                if result.status is ModuleStatus.UNCERTAIN:
                    report.pending = True
                    if (own or uncertain) and not stop_round and (result.returned_home or result.returned_menu):
                        if uncertain:
                            result.status = ModuleStatus.PARTIAL
                        _notify('module_done')
                        continue
                    stopped = True
                    if not own or can_follow:
                        report.notes.append(f'{result.display_name()} 结果不明，停止后续自动输入。')
                elif halt:
                    # 模块声明失败即硬停（例如周本已点击开战但战后未确认）：即使本项已回到
                    # 主界面、也不走上面的 recover 恢复续跑，后续模块全部保持未执行。
                    stopped = True
                    report.notes.append(
                        f'{result.display_name()} 未完成，按该模块要求停止后续自动输入。')
                elif result.returned_home is not True and not result.returned_menu and not handed:
                    stopped = True
                    report.notes.append(
                        f'{result.display_name()} 未确认返回主界面，停止后续自动模块。')
                elif stop_round:
                    # 手动停止、继续次数用尽或窗口未恢复：即使本项已回到主界面，也不继续后续模块。
                    stopped = True
                _notify('module_done')

            if self.actions.journal.has_pending():
                report.pending = True
            elif locks and records() == locks:
                report.locked(locks.values(), continued)
                report.initial_locks = locks.copy()

            if report.pending:
                status = 'uncertain'
            elif any(result.status is ModuleStatus.NOT_RETURNED
                     or (result.status not in {
                         ModuleStatus.NOT_IMPLEMENTED, ModuleStatus.PENDING, ModuleStatus.NOT_AUTHORIZED}
                         and result.returned_home is not True and not result.returned_menu
                         and not result.returned_page)
                     for result in report.modules):
                status = 'not_returned'
            elif timed_out:
                status = "timed_out"
            elif any(result.status is ModuleStatus.FAILED for result in report.modules):
                status = 'failed'
            elif any(result.status is ModuleStatus.UNCONFIRMED for result in report.modules):
                status = 'unconfirmed'
            elif any(result.status is ModuleStatus.NOT_AUTHORIZED for result in report.modules):
                progressed = report.verified_count > 0 or any(
                    result.status is ModuleStatus.COMPLETED for result in report.modules)
                status = 'partial' if progressed else 'not_authorized'
            elif all(result.status in (ModuleStatus.COMPLETED, ModuleStatus.SKIPPED_NO_WORK,
                                       ModuleStatus.SKIPPED_COOLDOWN) for result in report.modules):
                status = 'completed'
            else:
                status = 'partial'

            ends = [(result.returned_home, result.returned_menu) for result in report.modules
                    if result.returned_home is not None or result.returned_menu]
            report.returned_home = ends[-1][0] if ends else None
            report.returned_menu = bool(ends and ends[-1][1])
            # 末项停止时没有后续 PENDING 行。把停手决定交给追加任务，交接时再核对整轮时限。
            report.round_stopped = stopped or self.actions.expired()
            report.finish(status)
            _notify('orchestrator_done')
            return report
        except BaseException as exc:
            _notify('interrupted', exc)
            raise
        finally:
            self.actions.journal = root
            if lease is not None:
                lease.release()
