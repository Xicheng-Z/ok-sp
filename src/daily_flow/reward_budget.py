"""活动共享的单笔领取预算检查；每个玩法仍自行核验页面和费用。"""
from time import monotonic


def claim_allowed(config, budget, cost, *, max_count=10):
    """只认本轮领取次数，禁止旧开关、非整笔余额或超出次数的金额触发消费。"""
    count = config.get('领取次数', 0)
    return (type(count) is int and 1 <= count <= max_count
            and type(budget) is int and 0 < budget <= count * cost and budget % cost == 0)


IDLE_MAX_CLAIMS = 15  # 每次运行最多花 300 点，每笔 20 点。


TRIP_REGEN = 1


def confirm_trip(budget, token, cost, before, after):
    """只在玩法已确认回执时调用。精确扣减保存余额，恢复 1 点时按标价扣预算。"""
    gain = after - (before - cost)
    if gain not in (0, TRIP_REGEN):
        return False
    if budget is None:
        return True
    if gain:
        return budget.confirm_charge(token, cost, verified=True)
    return budget.confirm(token, balance=after, verified=True)


def idle_limit(config):
    # 速清的部分次数独立保存，旧版隐藏的 15 次不作为部分授权。
    mode = config.get('消耗模式', '全部')
    if mode == '全部':
        return IDLE_MAX_CLAIMS
    count = config.get('部分领取次数')
    if mode == '部分' and type(count) is int and 1 <= count <= IDLE_MAX_CLAIMS:
        return count
    return 0


# 上次读到余额后，每过这么多秒最多当作恢复 1 点。精力约 6 分钟 1 点，空闲行程的速度没有核实，按快一倍算。
REGEN_SECONDS = 180


def _points(value):
    return type(value) is int and value >= 0


def available_energy(balance, reserve, shared):
    """单项与共享预留都从实读余额算，同时受剩余额度和本轮限制约束。"""
    available = max(0, balance - reserve)
    return shared.available(balance=balance, authorized=available) if shared is not None else available


class ResourceBudget:
    """一轮中的一种资源。精力、空闲行程各持一份，跨任务沿用。

    authorized 是玩法已核实的剩余授权点数。调用方仍须检查原开关、单笔价格和待核记录。
    本对象只收紧额度。没有启用共享预算时，调用方沿用原检查，不创建本对象。
    """

    def __init__(self, limit, reserve):
        if not _points(limit) or not _points(reserve):
            raise ValueError('预算和预留须为非负整数')
        self._limit = limit
        self._reserve = reserve
        self._entries = {}
        self._pending = None
        self._spent = 0
        self._balance = None
        self.last_block = ''
        self.journal_locked = False

    @property
    def reserve(self):
        return self._reserve

    @property
    def limit(self):
        return self._limit

    def blocked(self, cost, *, balance, authorized):
        """返回本笔未能消费的原因，留在本轮摘要中。"""
        if self.pending or self.journal_locked:
            reason = '上笔消费未确认'
        elif not _points(cost) or not cost or not _points(authorized) or cost > authorized:
            reason = '单项授权不足'
        elif not _points(balance):
            reason = '余额未确认'
        else:
            return self._shortfall(cost, balance)
        self.last_block = reason
        return reason

    def _shortfall(self, cost, balance):
        reason = ''
        if cost > self.remaining:
            reason = f'共享额度剩余 {self.remaining}，不足 {cost}'
        elif balance is not None and balance - cost < self.reserve:
            reason = f'余额 {balance} 扣除 {cost} 后低于预留 {self.reserve}'
        self.last_block = reason or self.last_block
        return reason

    def exhausted(self, cost, balance=None):
        """共享额度或预留已确认不够付这一笔时返回原因，可以正常收尾；否则为空，照原来的规则处理。

        有操作回执、价格不明、余额本来就不够时都不算。没有余额读数时只看额度。"""
        if (self.pending or self.journal_locked or not _points(cost) or not cost
                or balance is not None and (not _points(balance) or balance < cost)):
            return ''
        return self._shortfall(cost, balance)

    def cannot_start(self, cost):
        """再开一局也领不了时返回原因。用上次核验的余额核对，留出读数之后可能恢复的点数；差得不多就照常开局，到结算页看实际余额。"""
        why = self.exhausted(cost)
        if why or self._balance is None or self.pending or self.journal_locked or not _points(cost) or not cost:
            return why
        regained = 1 + int((monotonic()-self._read_at) // REGEN_SECONDS)
        return self._shortfall(cost, self._balance) if self._balance + regained - cost < self.reserve else ''

    @property
    def balance(self):
        """最近一笔核验时实读的扣后余额；没有实读时为 None。"""
        return self._balance

    @property
    def settled_balance(self):
        """最近一笔核验后的余额。没有扣后实读时，用扣前核实的余额减去已核验的费用。

        只用来判断值不值得再开一局，不能当作余额读数去消费。没有记录或还在等核验时为 None。"""
        if self.pending or not self._entries:
            return None
        cost, before, after = self._entries[next(reversed(self._entries))]
        return before - cost if after == 'verified_charge' else after

    @property
    def spent(self):
        return self._spent

    @property
    def remaining(self):
        """账面剩余，存在操作回执时不可用于判断能否消费。"""
        return self._limit - self.spent

    @property
    def pending(self):
        return self._pending

    def available(self, *, balance, authorized):
        """当前可用点数。整笔或整份取整仍由玩法按实际价格处理。"""
        if self.pending or self.journal_locked or not _points(balance) or not _points(authorized):
            return 0
        return max(0, min(authorized, self.remaining, balance - self._reserve))

    def begin(self, token, cost, *, balance, authorized):
        """写入操作回执后、提交前绑定其唯一 token。拒绝时不得提交。"""
        if (not isinstance(token, str) or not token.strip() or token in self._entries
                or not _points(cost) or not 0 < cost <= self.available(balance=balance, authorized=authorized)):
            return False
        self._entries[token] = (cost, balance, None)
        self._pending = token
        return True

    def withdraw_unsent(self, token):
        """仅在原操作回执已确认未派发且成功撤回后，同步撤回本次占用。"""
        if self.pending and self.pending == token:
            del self._entries[token]
            self._pending = None

    def confirm(self, token, *, balance, verified):
        """只有既有流程已核验且余额精确匹配才入账。其余情况保留原锁。"""
        if not self.pending or token != self.pending or verified is not True or not _points(balance):
            return False
        cost, before, _ = self._entries[token]
        if before - balance != cost:
            return False
        self._balance, self._read_at = balance, monotonic()
        return self._record(token, balance)

    def confirm_charge(self, token, cost, *, verified):
        """玩法已核验固定费用和到账，但结算页不提供精确扣后余额。不得作为余额读数。"""
        if (not self.pending or token != self.pending or verified is not True
                or not _points(cost) or cost != self._entries[token][0]):
            return False
        self._balance = None
        return self._record(token, 'verified_charge')

    def _record(self, token, evidence):
        cost, before, _ = self._entries[token]
        self._entries[token] = (cost, before, evidence)
        self._spent += cost
        self._pending = None
        return True

    def snapshot(self):
        """供续跑保存的纯数据。不能替代操作回执、账号和周期检查。"""
        return {'limit': self._limit, 'reserve': self._reserve,
                'entries': [[token, *entry] for token, entry in self._entries.items()]}

    @classmethod
    def resume(cls, data):
        """按提交顺序重算已用量。格式或余额冲突时拒绝恢复，不自动新开一轮。"""
        if (not isinstance(data, dict) or set(data) != {'limit', 'reserve', 'entries'}
                or not isinstance(data['entries'], list)):
            raise ValueError('共享预算记录格式异常')
        budget = cls(data['limit'], data['reserve'])
        for entry in data['entries']:
            if not isinstance(entry, list) or len(entry) != 4:
                raise ValueError('共享预算明细格式异常')
            token, cost, before, after = entry
            if not budget.begin(token, cost, balance=before, authorized=cost):
                raise ValueError('共享预算明细重复、超限或尚未核验')
            if after == 'verified_charge':
                budget.confirm_charge(token, cost, verified=True)
            elif after is not None and not budget.confirm(token, balance=after, verified=True):
                raise ValueError('共享预算余额变化与消耗不符')
        return budget


FULL = 240
ENABLED = '跨任务共享预算'
TRIP_ENABLED = '_限制空闲行程'
ENERGY_LIMIT, ENERGY_RESERVE = '共享精力上限', '共享精力预留'
TRIP_LIMIT, TRIP_RESERVE = '共享空闲行程上限', '共享空闲行程预留'
# 这些是玩家可设置的预算和预留范围，不能用来判断画面中的余额。
MAXIMUM = {ENERGY_LIMIT: 840, ENERGY_RESERVE: 240, TRIP_LIMIT: 300, TRIP_RESERVE: 300}
DEFAULTS = {**dict.fromkeys(MAXIMUM, 0), ENABLED: True, ENERGY_LIMIT: FULL, TRIP_ENABLED: False}
CONFIG_TYPE = {ENABLED: {'hidden': True}, TRIP_ENABLED: {'hidden': True},
               **{key: {'min': 0, 'max': top, 'hidden': True} for key, top in MAXIMUM.items()}}


def migrate(raw, config):
    """原开关同时管两项。只在升级时拆开，绝不根据旧上限推算用药授权。"""
    if not raw or TRIP_ENABLED in raw:
        return []
    enabled = raw.get(ENABLED, False)
    if type(enabled) is not bool:
        raise ValueError('共享预算开关无效')
    config[ENABLED] = config[TRIP_ENABLED] = enabled
    if enabled:
        for key, maximum in MAXIMUM.items():
            value = raw.get(key, 0)
            # 旧版超过 480 本来不能启动，升级不能使它变成有效授权。
            if not _points(value) or value > (480 if key == ENERGY_LIMIT else maximum):
                raise ValueError(f'{key}设置无效')
            config[key] = value
    return ['精力和空闲行程已分开，保留原有上限与用药设置']


def _switches(config):
    energy = config.get(ENABLED, False)
    trip = config.get(TRIP_ENABLED, energy)
    if type(energy) is not bool or type(trip) is not bool:
        raise ValueError('共享预算开关无效')
    return energy, trip


class SharedBudget:
    """一键日常一轮内的两本账。属性供 daily_resume.BudgetSnapshot 读取。"""
    enabled = True

    def __init__(self, config):
        # 直接构造沿用旧接口，两项都建账；正常启动通过 start 核对开关。
        self.switches = _switches(config) if ENABLED in config or TRIP_ENABLED in config else (True, True)
        energy, trip = self.switches
        self.settings = {key: config.get(key, 0) for key in MAXIMUM}
        for key, value in self.settings.items():
            if not _points(value) or value > MAXIMUM[key]:
                raise ValueError(f'{key}须为 0 到 {MAXIMUM[key]} 的整数')
        self.energy = ResourceBudget(self.settings[ENERGY_LIMIT], self.settings[ENERGY_RESERVE]) if energy else None
        self.idle_trip = ResourceBudget(self.settings[TRIP_LIMIT], self.settings[TRIP_RESERVE]) if trip else None

    @classmethod
    def start(cls, config):
        return cls(config) if any(_switches(config)) else None

    def check(self, config):
        try:
            changed = _switches(config) != self.switches
        except ValueError:
            changed = True
        if (changed
                or any(not _points(config.get(k, 0)) or config.get(k, 0) != v for k, v in self.settings.items())):
            raise RuntimeError('共享预算设置已变更，已停止本轮')

    @property
    def locked(self):
        return any(a.pending or a.journal_locked for a in (self.energy, self.idle_trip) if a is not None)

    @property
    def confirmed(self):
        return not self.locked

    @property
    def energy_used(self):
        return self.energy.spent if self.energy is not None else 0

    @property
    def energy_remaining(self):
        return self.energy.remaining if self.energy is not None else None

    @property
    def idle_trip_used(self):
        return self.idle_trip.spent if self.idle_trip is not None else 0

    @property
    def idle_trip_remaining(self):
        return self.idle_trip.remaining if self.idle_trip is not None else None

    def check_records(self, journal):
        # ActionJournal 已按资源关联同类模块，包含此前中断遗留的待核记录。
        if self.energy is not None:
            self.energy.journal_locked = journal.for_module('training').has_pending()
        if self.idle_trip is not None:
            self.idle_trip.journal_locked = journal.for_module('coffee').has_pending()

    def summary(self):
        for name, account in (('精力', self.energy), ('空闲行程', self.idle_trip)):
            if account is None:
                yield f'{name}按各玩法设置消耗'
                continue
            note = f'{name}已核验消耗 {account.spent}，剩余额度 {account.remaining}，预留 {account.reserve}'
            if account.pending or account.journal_locked:
                note += '，有未确认消费，剩余额度已锁定'
            elif account.last_block:
                note += '，跳过原因：' + account.last_block
            yield note


def shared_resource(task, resource):
    """追加任务借用一键日常的账本。独立运行不继承上一轮的状态。"""
    owner = getattr(task, 'within', None) or task
    shared = getattr(owner, 'shared_budget', None)
    if not isinstance(shared, SharedBudget):
        return None
    shared.check(getattr(owner, 'energy_config', None) or owner.config)
    return {'energy': shared.energy, 'idle_trip': shared.idle_trip}[resource]
