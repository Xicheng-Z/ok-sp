"""活动共享的单笔领取预算检查；每个玩法仍自行核验页面和费用。"""


def claim_allowed(config, budget, cost, *, max_count=10):
    """只认本轮领取次数，禁止旧开关、非整笔余额或超出次数的金额触发消费。"""
    count = config.get('领取次数', 0)
    return (type(count) is int and 1 <= count <= max_count
            and type(budget) is int and 0 < budget <= count * cost and budget % cost == 0)


IDLE_MAX_CLAIMS = 15  # 300 点行程，每笔 20 点。


def idle_limit(config):
    # 速清的部分次数独立保存，旧版隐藏的 15 次不作为部分授权。
    mode = config.get('消耗模式', '全部')
    if mode == '全部':
        return IDLE_MAX_CLAIMS
    count = config.get('部分领取次数')
    if mode == '部分' and type(count) is int and 1 <= count <= IDLE_MAX_CLAIMS:
        return count
    return 0


def _points(value):
    return type(value) is int and value >= 0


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

    @property
    def spent(self):
        return self._spent

    @property
    def remaining(self):
        """账面剩余，存在待核记录时不可用于判断能否消费。"""
        return self._limit - self.spent

    @property
    def pending(self):
        return self._pending

    def available(self, *, balance, authorized):
        """当前可用点数。整笔或整份取整仍由玩法按实际价格处理。"""
        if self.pending or not _points(balance) or not _points(authorized):
            return 0
        return max(0, min(authorized, self.remaining, balance - self._reserve))

    def begin(self, token, cost, *, balance, authorized):
        """写入待核记录后、提交前绑定其唯一 token。拒绝时不得提交。"""
        if (not isinstance(token, str) or not token.strip() or token in self._entries
                or not _points(cost) or not 0 < cost <= self.available(balance=balance, authorized=authorized)):
            return False
        self._entries[token] = (cost, balance, None)
        self._pending = token
        return True

    def confirm(self, token, *, balance, verified):
        """只有既有流程已核验且余额精确匹配才入账。其余情况保留原锁。"""
        if not self.pending or token != self.pending or verified is not True or not _points(balance):
            return False
        cost, before, _ = self._entries[token]
        if before - balance != cost:
            return False
        self._entries[token] = (cost, before, balance)
        self._spent += cost
        self._pending = None
        return True

    def snapshot(self):
        """供续跑保存的纯数据。不能替代待核记录、账号和周期检查。"""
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
            if after is not None and not budget.confirm(token, balance=after, verified=True):
                raise ValueError('共享预算余额变化与消耗不符')
        return budget
