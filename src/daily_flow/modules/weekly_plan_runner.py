"""按新的周本消耗计划执行多场重案回顾。

每周最多三次、两个周本：次数消耗/全部消耗都给出按顺序的 (周本, 次数) 清单。
每次开战仍走 weekly_review_runner.WeeklyReviewModule 的同一套实机识别、开战、
领奖确认与待核账本；本模块只负责逐场调用、累计回执、在次数用尽时跳过该周本，
并在任何未核验结果上立即停手。发布前只做过离线 Fake 验证，不是实机成功证据。
"""
from __future__ import annotations

from src.daily_flow import consumption_plan as consumption, reward_budget
from src.daily_flow.contracts import EvidenceLevel, ModuleResult, ModuleStatus
from src.daily_flow.modules import weekly_review, weekly_review_runner
from src.daily_flow.modules.weekly_review import WeeklyLedger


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
        # 按副本保存本轮已核验领奖次数与进度：窗口失焦恢复重进时只补差额，不重复领奖。
        self._claimed: dict[str, int] = {}
        self._run_progress: tuple[str, dict[str, int]] | None = None
        self._available = consumption.WEEKLY_MAX_COUNT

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
        started = weekly_review.local_now()
        # 分关次数要等绑定客户端、账号和详情页都核对后才能抵扣。
        task._weekly_owner = ''
        self.ledger.owner = ''
        run_progress = self._run_progress
        available = self._available
        remaining = self.entries
        actions = verified = 0
        completed_total = sum(self._claimed.values())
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
                if budget_stop:
                    budget_note = (f'共享精力预算不允许再领一场（{budget_stop}），'
                                   '未进入下一场；按已核验场次收尾。')
                    break
                single = weekly_review_runner.WeeklyReviewModule(
                    self.ledger, dungeon=dungeon, claim_allowed=True)
                # 单场执行器在战后领奖前、提交确认前再次调用，按当前入口配置和
                # 本轮 entries 重核授权；中期改次数/模式/关日常开关立即停手。
                single.plan_count = count
                single.run_progress = run_progress
                single.remaining_after = None
                single.dungeon_claims = 0
                single.claim_authorizer = lambda current: self._claim_authorized(current, started)
                result = single.run(task, lease, gateway, keep_menu=keep_menu)
                actions += result.actions
                verified += result.verified_actions
                if result.status is ModuleStatus.SKIPPED_COOLDOWN:
                    if single.remaining_after == 0:
                        available = self._available = completed_total
                    notes.append(result.note)
                    break
                if result.status is ModuleStatus.SKIPPED_NO_WORK:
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
                self._claimed[dungeon] = self._claimed.get(dungeon, 0) + 1
                completed_total = sum(self._claimed.values())
                run_progress = self._run_progress = single.run_progress
                if single.remaining_after is not None:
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
