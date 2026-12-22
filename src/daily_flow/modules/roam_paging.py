"""城中漫游列表的覆盖判断与翻页决策（#169）。只看已读出的行，不取画面、不发送输入。

翻页默认关闭：没有获准的漫游列表素材，能否滚动、滚动幅度和底部样子均未核实。
输入层也没有接入 DOWN / UP，原生驱动会按不支持的动作拒绝。接入前的条件见 tasks/169-roam-list/TASK.md。"""
from src.daily import DONE, TODO
from src.daily_flow.daily_plan import TIERS
from src.daily_flow.modules.reward_ui import ROAM, Target

# 内部开关，不是用户设置。素材核实并接好滚动输入后才能改为 True。
SCROLL_ENABLED = False

FINISHED, ENDED, UNCONFIRMED = '已领完五档', '已查到末尾', '未确认剩余列表'
DOWN, UP = 'roam_scroll_down', 'roam_scroll_up'
# 列表中部，避开右侧按钮列。未经实机校准，启用前须核对。
SCROLL_POINT = (1080, 575)
MAX_CLAIMS = 12              # 与漫游每轮提交上限一致，翻页不增加次数
MAX_SCROLLS = 12             # 含核对末尾用的上翻和下翻
MAX_SECONDS = 90             # 从第一次翻页算起，超过后不再翻页
SETTLE_SECONDS = .4          # 滚动后先等画面响应，与历练列表相同
SETTLE_FRAMES, SETTLE_BUDGET = 4, 24   # 连续 4 张完全相同的新帧才算停稳

SAME, MOVED_DOWN, MOVED_UP, UNCLEAR = 'same', 'down', 'up', 'unclear'


def coverage(total, done, *, ended=False):
    """五档已领只看足迹合计与五个勾选；没有到底证据时一律为未确认。"""
    if total >= max(TIERS) and set(done) == TIERS:
        return FINISHED
    return ENDED if ended else UNCONFIRMED


def row_ids(items):
    """完整行的身份：名称、目标数与足迹奖励，不含当前进度和领取状态。有重复即无法核对，返回空。"""
    ids = tuple((item.name, item.value.partition('/')[2]) for item in items)
    return ids if len(set(ids)) == len(ids) else ()


def can_scroll(payload):
    """已确认的漫游页，有足迹缺口，没有可领的行和礼盒，且每一行都读清为未完成或已领取。"""
    if len(payload) != 5:
        return False
    total, rows, gifts, _, items = payload
    return (total < max(TIERS) and not rows and not gifts and bool(row_ids(items))
            and all(item.state in (TODO, DONE) for item in items))


def scroll_targets(payload, all_read):
    """只由读屏在同一帧交付。all_read 表示除顶部半行外，画面里每条进度行都读成了完整的一行。"""
    return tuple(Target(key, SCROLL_POINT) for key in (DOWN, UP)) if all_read and can_scroll(payload) else ()


def _shifted(old, new):
    # 旧页的后段恰为新页的前段，顶部少了行、底部多了没见过的行。至少重叠一行，才能说明中间没有漏行。
    return any(new[:len(old)-drop] == old[drop:] and len(new) > len(old)-drop
               and not set(new[len(old)-drop:]) & set(old) for drop in range(1, len(old)))


def movement(before, after):
    """按行身份比较翻页前后。没有重叠、只少了行或次序不符都算无法核对，不当作已翻动。"""
    old, new = row_ids(before), row_ids(after)
    if not old or not new:
        return UNCLEAR
    if old == new:
        return SAME
    return MOVED_DOWN if _shifted(old, new) else MOVED_UP if _shifted(new, old) else UNCLEAR


class Paging:
    """一轮漫游的翻页状态。step 给出下一次翻页方向，landed 按停稳后的新页决定能否继续。

    末尾的证据：下翻不动，上翻一次确有移动，再下翻回到同一页，紧接着又下翻不动。
    只有「不动」时分不清到底还是滚动无效，不能算末尾。"""

    def __init__(self, *, from_top, clock):
        self.from_top, self.clock = from_top, clock
        self.scrolls, self.started = 0, None
        self.probe, self.bottom = 0, ()   # 0 正常下翻；1 待上翻；2 待翻回；3 待再次下翻
        self.claimed = False              # 翻页后又领取过，列表可能重排，不再能证明末尾
        self.ended, self.reason, self.stopped = False, '', False

    def _stop(self, reason=''):
        self.stopped, self.reason = True, reason
        return False

    def step(self, view, claims):
        """下一次翻页的动作名；None 表示不再翻页。"""
        if self.stopped or view.page != ROAM or claims >= MAX_CLAIMS:
            return None
        if not can_scroll(view.payload) or view.target(DOWN) is None or view.target(UP) is None:
            self._stop('有任务行未读清')
            return None
        if self.scrolls >= MAX_SCROLLS:
            self._stop('达到翻页次数上限')
            return None
        now = self.clock()
        if self.started is not None and now-self.started >= MAX_SECONDS:
            self._stop('达到翻页时限')
            return None
        self.started = now if self.started is None else self.started
        self.scrolls += 1
        return UP if self.probe == 1 else DOWN

    def claim_verified(self):
        """已核验一笔领取。翻页后领取过，列表可能重排，从当前页重新下翻，且不再认末尾。"""
        self.claimed |= self.scrolls > 0
        self.probe = 0

    def landed(self, before, after):
        """翻页后停稳的新页。返回 True 才可使用新页上的目标或继续翻页。"""
        if len(after.payload) != 5 or after.payload[0] != before.payload[0] or after.payload[2:4] != before.payload[2:4]:
            return self._stop('翻页后足迹或礼盒变化')   # 翻页不能带来足迹，不当作到账
        moved = movement(before.payload[4], after.payload[4])
        if moved == MOVED_DOWN and self.probe != 1:
            back = self.probe == 2 and row_ids(after.payload[4]) == self.bottom
            self.probe = 3 if back else 0
            return True
        if moved == MOVED_UP and self.probe == 1:
            self.probe = 2
            return True
        if moved == SAME and can_scroll(after.payload):
            if self.probe == 3:
                self.ended = True
                return self._stop()
            if self.probe == 0 and self.from_top and not self.claimed:
                self.probe, self.bottom = 1, row_ids(after.payload[4])
                return True
        return self._stop('翻页后列表未移动' if moved == SAME else '翻页后列表变化无法核对')
