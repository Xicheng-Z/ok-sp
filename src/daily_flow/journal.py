"""一轮任务共享的内存回执。每次独立启动创建新实例，不读写操作文件。"""
from dataclasses import dataclass, field, replace
from pathlib import Path
import secrets

from src.daily_flow.contracts import ActionPlan
from src.daily_flow.journal_parse import COFFEE, DAILY, HOTEL_FREE, VINE_SHOP


class PendingOperationError(RuntimeError):
    """本轮已有未确认操作，或回执与本次提交不匹配。"""


_ENERGY = {'training', 'hotel', 'weekly_review'}
_TRIPS = {COFFEE, 'riding', 'vine', 'street'}
# 有效的单局记录只约束玩法内部动作，不参加整轮编排的锁快照。
_IN_GAME_SCOPES = frozenset({VINE_SHOP, 'hotel_refresh'})
_SCOPES = {
    COFFEE: '咖啡工坊领奖', VINE_SHOP: '红藤秘弈局内商店',
    'estate': '城市地产', 'estate_assist': '地产协助', 'mail': '邮件', 'signin': '活动签到', 'roam': '城中漫游/足迹',
    'reputation': '声望奖励', 'achievement': '成就奖励',
    'detective': '侦探行令', 'gift': '每日送礼', 'exploration': '探索开箱', 'street': '自动刷狼人领奖',
    'training': '自动历练', 'hotel': '旅馆宝箱', 'riding': '骑术领奖', 'vine': '红藤秘弈结算领奖',
    'weekly_review': '重案回顾',
    'hotel_perks': '旅馆会员特权', 'hotel_refresh': '旅馆三选一刷新',
    **{kind: '旅馆' + name for kind, name in HOTEL_FREE.items()},
}


def affects(kind, module):
    return kind == module or any(kind in group and module in group for group in (_ENERGY, _TRIPS))


def lock_for(locks, scope):
    """先查本项，再查共用同一资源的记录。"""
    return locks.get(scope) or next((record for kind, record in locks.items() if affects(kind, scope)), None)


@dataclass(frozen=True)
class PendingRecord:
    kind: str
    token: str
    operation: str
    target: str
    plan: ActionPlan
    uncertain: str = ''
    overlay: bool = False

    @property
    def title(self):
        return _SCOPES.get(self.kind, '当前操作')

    @property
    def message(self):
        return f'{self.title}没看清结果，本轮跳过。'


@dataclass
class _Round:
    records: dict = field(default_factory=dict)
    skipped: set = field(default_factory=set)
    daily: bool = False


class ActionJournal:
    """本轮每项最多一个在途操作；同一资源共用限制。path 仅供路线等模块定位配置目录。"""

    def __init__(self, path=Path('configs/config.json'), _unused=None, *, kind=DAILY):
        self.path = Path(path)
        self.kind = kind
        self._round = _Round()
        self._token = None
        self._returning = False

    def join_round(self, parent):
        if isinstance(parent, ActionJournal):
            self._round = parent._round
            self._token = None
            self._returning = False

    def hold_for_daily(self):
        self._round.daily = True

    @property
    def daily_active(self):
        return self._round.daily

    def for_module(self, module_id):
        if module_id == self.kind or module_id not in _SCOPES:
            return self
        scope = ActionJournal(self.path, kind=module_id)
        scope.join_round(self)
        return scope

    def coffee_reward(self):
        return self.for_module(COFFEE)

    def vine_shop(self):
        return self.for_module(VINE_SHOP)

    def skip(self, kind):
        self._round.skipped.add(kind)

    def skipped(self, kind):
        return any(affects(held, kind) for held in self._round.skipped)

    def submitted(self, record):
        return self._round.records.get(record.kind) == record

    def scoped_records(self):
        return self._round.records.copy()

    def orchestration_locks(self):
        return {k: r for k, r in self._round.records.items() if k not in _IN_GAME_SCOPES}

    def pending_message(self):
        held = lock_for(self._round.records, self.kind)
        if not held and self.kind == DAILY:
            held = self.current
        return held.message if held else ''

    def has_pending(self):
        return bool(self.pending_message())

    def assert_clear(self):
        if not self._returning and (message := self.pending_message()):
            raise PendingOperationError(message)

    @property
    def current(self):
        if self._token:
            if match := next((r for r in self._round.records.values() if r.token == self._token), None):
                return match
        return self._round.records.get(self.kind)

    def begin_estate(self, action):
        name = 'bonus' if action == '可获得奖励' else 'income'
        return self.begin(ActionPlan('estate', name, '城市地产', action, '核对地产收益和里程碑', mutating=True))

    def begin(self, plan: ActionPlan) -> str:
        kind = plan.module_id
        if kind == 'vine' and plan.action_id in ('shop_upgrade', 'shop_sell', 'shop_refresh'):
            kind = VINE_SHOP
        if kind not in _SCOPES:
            kind = self.kind
        if self.kind not in (DAILY, kind):
            raise PendingOperationError('回执与当前项目不匹配。')
        if self._returning or self.current or self.skipped(kind):
            raise PendingOperationError(self.pending_message() or '本轮已跳过该项。')
        if held := lock_for(self._round.records, kind):
            raise PendingOperationError(held.message)
        operation = f'{plan.module_id}:{plan.action_id}'
        self._token = f'{operation}:{secrets.randbits(64)}'
        self._round.records[kind] = PendingRecord(kind, self._token, operation, plan.target_key, plan)
        return self._token

    def _match(self, token):
        record = self.current
        if not record or record.token != token:
            raise PendingOperationError('回执与当前操作不匹配。')
        return record

    def confirm(self, token, evidence=''):
        record = self._match(token)
        if not isinstance(evidence, str) or not evidence.strip():
            raise PendingOperationError('缺少核验证据，不能确认操作。')
        del self._round.records[record.kind]
        self._token = None

    def mark_uncertain(self, token, reason):
        record = self._match(token)
        self._round.records[record.kind] = replace(record, uncertain=reason or "结果不明")

    def withdraw_unsent(self, token):
        record = self.current
        if not record or record.token != token or self._token != token or record.uncertain or record.overlay:
            return False
        del self._round.records[record.kind]
        self._token = None
        return True

    def check_overlay_close(self, token, module_id):
        record = self._match(token)
        allowed = {'signin': {'signin_claim', 'calendar_claim'},
                   'reputation': {'rep_claim'}, 'achievement': {'achievement_claim'},
                   'detective': {'pass_track_claim', 'pass_tasks_claim'},
                   'mail': {'mail_claim', 'mail_all'}, 'roam': {'footprint_claim'}}
        if record.kind != module_id or record.target not in allowed.get(module_id, ()) or record.overlay:
            raise PendingOperationError('本次弹层关闭权限无效')

    def reserve_overlay_close(self, token, module_id):
        self.check_overlay_close(token, module_id)
        self._round.records[module_id] = replace(self.current, overlay=True)

    def refresh_record(self):
        return self._round.records.get('hotel_refresh')

    def new_hotel_run(self, previous, lease):
        lease.assert_valid()
        return self._new_game('hotel_refresh', previous)

    def _new_game(self, kind, previous):
        if not previous or self._round.records.get(kind) != previous:
            return False
        del self._round.records[kind]
        return True

    def vine_shop_record(self):
        return self._round.records.get(VINE_SHOP)

    def new_vine_game(self, previous):
        return self._new_game(VINE_SHOP, previous)


def allow_return(gateway, lease):
    """只允许本项沿已识别路径返回。保留回执，begin 仍拒绝同项与同资源。"""
    from src.daily_flow.window_retry import INTERRUPTIONS
    journal = gateway.journal
    if (not isinstance(journal, ActionJournal) or not journal.daily_active or not journal.current
            or gateway.expired() or INTERRUPTIONS.hard_stop or INTERRUPTIONS.blocked):
        return False
    lease.assert_valid()
    journal._returning = True
    return True


def list_pending_records(journal=None):
    return list(journal.scoped_records().values()) if journal is not None else []


def blocks_all_inputs(record):
    return getattr(record, 'kind', record) == DAILY


def added_since_start(record, initial_tokens):
    return record.kind not in _IN_GAME_SCOPES and record.token not in initial_tokens


BLOCKED, KEPT = 'blocked', 'kept'


@dataclass(frozen=True)
class BlockInfo:
    kind: str
    file_name: str | None = None


def classify_block(message):
    if not isinstance(message, str):
        return BlockInfo('')
    if '没看清结果，本轮跳过' in message:
        return BlockInfo(BLOCKED)
    if '结果不明，本轮不再尝试' in message or '回执与当前' in message or '缺少核验证据' in message:
        return BlockInfo(KEPT)
    return BlockInfo('')


class NoPendingJournal:
    """独立回放窗口不读取真实游戏 pending，由 LocalInput 自己管理回执。"""

    def for_module(self, module_id):
        return self

    def has_pending(self) -> bool:
        return False

    def pending_message(self) -> str:
        return ''

    def assert_clear(self) -> None:
        return None
