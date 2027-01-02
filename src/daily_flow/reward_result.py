"""领奖阶段与已核验的消耗点数。是否提交、如何确认到账由各玩法判断。"""
from contextlib import contextmanager

from src.daily_flow.reconnect import recoveries

NOT_SUBMITTED, PENDING, VERIFIED = '未提交', '已提交未确认', '已核验'


RECEIPT_SECONDS = 10.
MISSED_REWARD = '有 1 次领奖没看清结果'


class ReceiptTimeout(RuntimeError):
    """仅用于按下后只读核对到时。停止信号、窗口变化、预算异常不能走免费续局。"""

    def __init__(self, reason: str, shares: int = 1):
        super().__init__(reason)
        self.shares = shares


def receipt_frames(task, read, clock, interval, *, deadline=None, retry=None):
    """只读复核同一笔。正常取帧计时，恢复后用 None 隔开中断前后的读数。"""
    if deadline is None:
        deadline = clock() + RECEIPT_SECONDS
    # 即使最后一次读帧才恢复，也给两次新读数留出次数；时钟异常时仍有上限。
    for _ in range(int(RECEIPT_SECONDS / interval) + 3):
        remaining = deadline - clock()
        if remaining <= 0:
            return
        task.sleep(min(interval, remaining))
        started = clock()
        if started >= deadline:
            return
        epoch = recoveries()
        waited = retry.waited if retry is not None else 0.
        after = read()
        finished = clock()
        if recoveries() > epoch or retry is not None and (retry.count or retry.waited > waited):
            # 只补当前时钟实际走过的时间，避免重复补回已扣除的断线时间。
            # 中断帧可能无效，至少留两次轮询和取帧的时间，不重开整个复核窗口。
            deadline = max(deadline + finished - started, finished + 3 * interval)
            if after is not None:
                yield None
        if finished > deadline:
            return
        yield after


def log_mismatch(task, reason: str) -> None:
    """一笔只报告最后一次冲突，即使后来恢复也留下原因。"""
    if reason and callable(getattr(task, 'info_set', None)):
        task.info_set('领奖复核', f'最后一次不符：{reason}')


def free_play(task, journal, reason):
    """继续非消费操作，仍共享同一轮的锁和预算。"""
    from src.daily_flow.journal import ActionJournal
    from src.daily_flow.reward_budget import shared_resource

    task.info_set('领奖结果', f'{MISSED_REWARD}，本轮不再领奖（{reason}）')
    record = journal.current
    shared = shared_resource(task, 'idle_trip')
    if not record or not record.uncertain or shared is not None and shared.pending != record.token:
        raise RuntimeError('领奖记录或共享预算已变化，停止本轮')
    navigation = ActionJournal(journal.path)
    navigation.join_round(journal)
    navigation.assert_clear()
    return navigation


class Claim(int):
    """单次领奖结果。按整数比较时与原接口相同（核验消耗点数），另带阶段和原因供提示。"""

    def __new__(cls, cost, stage, reason=None, text=''):
        value = super().__new__(cls, cost)
        value.stage, value.reason, value.text = stage, reason, text
        return value

    def __reduce__(self):
        # 复制和序列化时保留阶段与原因；默认的 int 归约会丢掉 __new__ 的必需参数。
        return (type(self), (int(self), self.stage, self.reason, self.text))


class ClaimClick:
    """只跟踪一笔操作。先撤销原件成功，才能释放同一 token 的预算。"""

    def __init__(self):
        self.possible = False

    @contextmanager
    def pressing(self):
        self.possible = True
        yield

    def send(self, native, name, point, guard):
        click = native.click_client
        if getattr(click, 'tracks_press', False) is True:
            # 三种正式驱动都在最终按下的边界进入 once。
            click(name, point, guard, once=self.pressing())
        else:
            # 旧接口只能确认按下前的 guard 自己拒绝。驱动内部报错不能按异常名猜测。
            refused = None
            checked = False

            def before():
                nonlocal refused, checked
                try:
                    guard()
                except Exception as error:
                    if not checked:
                        refused = error
                    raise
                checked = checked or getattr(native, 'point', True) is not None

            try:
                click(name, point, before)
            except Exception as error:
                self.possible |= error is not refused
                raise
        self.possible = True

    def withdraw(self, journal, token, budget=None):
        if self.possible:
            return False
        try:
            if journal.withdraw_unsent(token) is not True:
                return False
        except OSError:
            return False
        if budget is not None:
            budget.withdraw_unsent(token)
        return True


def click_recorded(native, name, point, guard, pending=None):
    """可选的已登记点击。仅包住这一下，不把后续等待或关闭弹窗当作本次派发。"""
    if pending is None:
        return native.click_client(name, point, guard)
    record, token = pending
    if not token:
        raise RuntimeError('未取得领取记录')
    click = ClaimClick()
    try:
        click.send(native, name, point, guard)
    except Exception:
        click.withdraw(record, token)
        raise
