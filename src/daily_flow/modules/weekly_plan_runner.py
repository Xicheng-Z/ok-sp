"""按新的周本消耗计划执行多场重案回顾。

每周最多三次、两个周本：次数消耗/全部消耗都给出按顺序的 (周本, 次数) 清单。
每次开战仍走 weekly_review_runner.WeeklyReviewModule 的同一套实机识别、开战、
领奖确认与待核账本；本模块只负责逐场调用、累计回执、在次数用尽时跳过该周本，
并在任何未核验结果上立即停手。发布前只做过离线 Fake 验证，不是实机成功证据。
"""
from __future__ import annotations

from src.daily_flow import consumption_plan as consumption, reward_budget
from src.daily_flow.contracts import EvidenceLevel, ModuleResult, ModuleStatus
from src.daily_flow.modules import energy_refill, weekly_review, weekly_review_runner
from src.daily_flow.modules.weekly_review import WeeklyLedger
from src.daily_flow.window_retry import INTERRUPTIONS


DAILY_WEEKLY_TOGGLE_KEY = '自动重案回顾'


class WeeklyPlanModule:
    module_id = weekly_review_runner.WeeklyReviewModule.module_id
    config_key = weekly_review_runner.INTERACTION_KEY
    order = weekly_review_runner.WeeklyReviewModule.order
    evidence_level = EvidenceLevel.PC_TEST
    supports_menu = True
    halt_on_failure = True

    def __init__(self, entries, ledger=None):
        self.entries = tuple((dungeon, count) for dungeon, count in entries if count > 0)
        self.ledger = ledger or WeeklyLedger()
        self.title = '重案回顾（每周）'
        # 按副本保存本轮已核验领奖次数与身份/周次锚点：窗口失焦恢复重进时先核对同客户端、
        # 同账号、同周次，确认一致后才沿用本轮进度只补差额；未知或变化立即停止。
        self._claimed: dict[str, int] = {}
        self._run_progress: tuple[str, dict[str, int]] | None = None
        self._available = consumption.WEEKLY_MAX_COUNT
        self._started = None
        self._owner = ''
        self._client = ''
        self._week_key: str | None = None
        self._last_remaining: int | None = None
        self._opened: tuple[str, ...] = ()      # 上一次开打前失焦时，本轮打开过的页面，只交给紧接着的重进

    def _result(self, status, note, *, home=True, actions=0, verified=0):
        return ModuleResult(self.module_id, status, self.title, self.evidence_level,
                            actions=actions, verified_actions=verified,
                            returned_home=home, returned_menu=False, note=note)

    def _current_plan(self, task):
        plan = consumption.weekly_plan(getattr(task, 'config', None) or {})
        if not plan.ok:
            return None, plan.error
        planned = tuple((dungeon, count) for dungeon, count in plan.allocations if count > 0)
        if planned != self.entries:
            return None, '周本次数设置在本轮运行中已变化，未再发送输入。'
        return plan, None

    def _claim_authorized(self, task, started):
        """领奖前/提交前动态复核：当前入口开关 + 本轮周本计划仍然有效。"""
        server = self.ledger.server
        if weekly_review.week_key(server=server) != weekly_review.week_key(started, server=server):
            return False, '已到周一刷新时间，停止上周计划。'
        if getattr(task, 'weekly_only', False) is not True:
            config = getattr(task, 'config', None) or {}
            if config.get(DAILY_WEEKLY_TOGGLE_KEY) is not True:
                return False, f'一键日常的「{DAILY_WEEKLY_TOGGLE_KEY}」已关闭'
        plan, problem = self._current_plan(task)
        if plan is None:
            return False, problem or '当前周本计划无效'
        return True, ''

    def run(self, task, lease, gateway, *, keep_menu=False):
        self.halt_on_failure = True
        plan, problem = self._current_plan(task)
        if plan is None:
            return self._result(ModuleStatus.NOT_AUTHORIZED, problem)
        if self._started is None:
            self._started = weekly_review.local_now()
        started = self._started
        # 分关次数要等绑定客户端、账号和详情页都核对后才能抵扣。
        task._weekly_owner = ''
        self.ledger.owner = ''
        completed_total = sum(self._claimed.values())
        need_detail_check = False
        if completed_total:
            # 恢复重进：在跳过任何副本或继续执行前，必须核对原轮次的客户端与账号；
            # 已登记周次刷新规则时核对同周次，未登记时改由本轮详情页剩余次数与上一场领奖后严格一致作证。
            if not self._owner or not self._client:
                return self._result(
                    ModuleStatus.PARTIAL,
                    '周本恢复前未绑定原轮次客户端或账号，已停止（未沿用旧进度）。',
                )
            try:
                current_owner = weekly_review_runner.current_weekly_owner(task, lease, gateway, self.ledger)
            except RuntimeError as error:
                if INTERRUPTIONS.resumable():
                    return self._result(ModuleStatus.FAILED, str(error), home=False)
                return self._result(
                    ModuleStatus.PARTIAL,
                    f'周本恢复前核对客户端/账号失败（{error}），已停止（未沿用旧进度）。',
                    home=False,
                )
            current_client = current_owner.partition(':')[0] if ':' in current_owner else ''
            if not current_owner or current_client != self._client or current_owner != self._owner:
                return self._result(
                    ModuleStatus.PARTIAL,
                    '周本恢复前检测到客户端/账号未知或已变化，已停止（未沿用旧进度）。',
                )
            current_week = weekly_review.week_key(weekly_review.local_now(), server=self._client)
            if self._week_key is not None or current_week is not None:
                if self._week_key is None or current_week is None or current_week != self._week_key:
                    return self._result(
                        ModuleStatus.PARTIAL,
                        '周本恢复前周次未知或已跨周，已停止（未沿用上一轮进度）。',
                    )
            else:
                has_remaining_work = any(count > self._claimed.get(d, 0) for d, count in self.entries)
                if self._last_remaining is None or not has_remaining_work:
                    return self._result(
                        ModuleStatus.PARTIAL,
                        '周本恢复前缺少上一场剩余次数记录，无法核对本轮进度，已停止（未沿用旧进度）。',
                    )
                need_detail_check = True
            self.ledger.owner = current_owner
            task._weekly_owner = current_owner
        run_progress = self._run_progress
        available = self._available
        remaining = self.entries
        actions = verified = 0
        notes = []
        budget_note = None
        for entry_index, (dungeon, count) in enumerate(remaining):
            already = self._claimed.get(dungeon, 0)
            need = max(0, count - already)
            for _index in range(need):
                # 每场开战前重新核对入口授权与清单：关闭日常总开关、改动次数/模式
                # 都在新一场开战前立即停手；独立入口不受日常总开关限制。
                allowed, problem = self._claim_authorized(task, started)
                if not allowed:
                    status = ModuleStatus.PARTIAL if completed_total else ModuleStatus.NOT_AUTHORIZED
                    return self._result(status, '\n'.join([*notes, problem]),
                                        actions=actions, verified=verified)
                # 共享预算在结算页才拦住的话，这一场已经白打且只能按未确认硬停。
                # 用最近一笔核验余额与账面剩余逐场预检；额度已尽或按已知余额
                # 已低于预留时，这是可预见的计划边界，不再进入下一场。
                shared = reward_budget.shared_resource(task, 'energy')
                budget_stop = shared.cannot_start(weekly_review_runner.CLAIM_COST) if shared is not None else ''
                if budget_stop and not energy_refill.can_cover(
                        task, lease, getattr(shared, 'balance', None), weekly_review_runner.CLAIM_COST, shared=shared):
                    budget_note = (f'共享精力预算不允许再领一场（{budget_stop}），'
                                   '未进入下一场；按已核验场次收尾。')
                    break
                single = weekly_review_runner.WeeklyReviewModule(
                    self.ledger, dungeon=dungeon, claim_allowed=True)
                # 单场执行器在战后领奖前、提交确认前再次调用，按当前入口配置和
                # 本轮 entries 重核授权；中期改次数/模式/关日常开关立即停手。
                single.plan_count = count
                single.run_progress = run_progress
                single.expected_remaining = self._last_remaining if need_detail_check else None
                single.remaining_after = None
                single.dungeon_claims = 0
                single.claim_authorizer = lambda current: self._claim_authorized(current, started)
                single.opened = self._opened
                result = single.run(task, lease, gateway, keep_menu=keep_menu)
                self._opened = single.opened
                actions += result.actions
                verified += result.verified_actions
                if result.status is ModuleStatus.SKIPPED_COOLDOWN:
                    if need_detail_check and single.remaining_after != self._last_remaining:
                        return self._result(
                            ModuleStatus.PARTIAL,
                            '\n'.join([*notes, '周本恢复后详情页剩余次数与上一场领奖后不一致，已暂停（未沿用旧进度）。']),
                            home=bool(result.returned_home),
                            actions=actions, verified=verified,
                        )
                    need_detail_check = False
                    if single.remaining_after == 0:
                        available = self._available = completed_total
                    notes.append(result.note)
                    break
                if result.status is ModuleStatus.SKIPPED_NO_WORK:
                    if need_detail_check and single.remaining_after != self._last_remaining:
                        return self._result(
                            ModuleStatus.PARTIAL,
                            '\n'.join([*notes, '周本恢复后未能核对详情页剩余次数与上一场领奖后一致，已暂停（未沿用旧进度）。']),
                            home=bool(result.returned_home),
                            actions=actions, verified=verified,
                        )
                    need_detail_check = False
                    budget_note = result.note       # 精力不够，另一个副本也一样领不到：到此收尾，不算失败
                    break
                if result.status is not ModuleStatus.COMPLETED:
                    self.halt_on_failure = getattr(single, 'halt_on_failure', True)  # 没领到但已安全退出来时，不挡后面的项目
                    status = ModuleStatus.PARTIAL if (completed_total and result.status is ModuleStatus.NOT_AUTHORIZED) else result.status
                    stopped = self._result(status, '\n'.join([*notes, result.note]),
                                           home=bool(result.returned_home),
                                           actions=actions, verified=verified)
                    stopped.navigation_only = result.navigation_only
                    return stopped
                need_detail_check = False
                self._claimed[dungeon] = self._claimed.get(dungeon, 0) + 1
                completed_total = sum(self._claimed.values())
                run_progress = self._run_progress = single.run_progress
                if not self._owner:
                    bound = ((run_progress[0] if run_progress else '')
                             or self.ledger.owner
                             or getattr(task, '_weekly_owner', ''))
                    if bound and ':' in bound:
                        self._owner = bound
                        self._client = bound.partition(':')[0]
                        self._week_key = weekly_review.week_key(started, server=self._client)
                if single.remaining_after is not None:
                    self._last_remaining = single.remaining_after
                    available = self._available = min(available, completed_total + single.remaining_after)
                notes.append(f'第 {completed_total} 场 · {dungeon}：{result.note}')
                if completed_total == available:
                    notes.append(weekly_review.FULL_NOTE)
                    break
                # 固定价格领奖使用到账核验 confirm_charge 后不会保留精确扣后余额（自然恢复
                # 1–2 点也会使精确相减不成立）。此时不能把余额未知当成可再开一场：在已经
                # 有核验成功的场次后，把计划正常收尾，不进入下一场。
                dungeon_done = max(self._claimed[dungeon], single.dungeon_claims) >= count
                has_next = not dungeon_done or entry_index + 1 < len(remaining)
                if shared is not None and shared.balance is None and has_next:
                    budget_note = ('扣费已核验、余额读数受自然恢复影响，无法精确预检下一场，未进入下一场。')
                    break
                if dungeon_done:
                    break
            if budget_note or completed_total == available:
                break
        if budget_note:
            notes.append(budget_note)
        if need_detail_check:
            return self._result(
                ModuleStatus.PARTIAL,
                '\n'.join([*notes, '周本恢复后未核对详情页剩余次数，已停止（未沿用旧进度）。']),
                actions=actions, verified=verified,
            )
        planned = min(available, sum(count for _, count in remaining))
        if completed_total == 0:
            if any(weekly_review.PLAN_DONE in note or '用尽' in note or '为 0' in note for note in notes):
                return self._result(ModuleStatus.SKIPPED_COOLDOWN, '\n'.join(notes))
            return self._result(ModuleStatus.SKIPPED_NO_WORK,
                                '\n'.join(notes) or '周本计划没有可执行场次。')
        return self._result(
            ModuleStatus.COMPLETED,
            f'重案回顾（每周）：按计划最多 {planned} 场，已核验领奖并回到大世界 {completed_total} 场。\n'
            + '\n'.join(notes),
            actions=actions, verified=verified)
