"""领奖阶段与已核验的消耗点数。是否提交、如何确认到账由各玩法判断。"""
from contextlib import contextmanager

NOT_SUBMITTED, PENDING, VERIFIED = '未提交', '已提交未确认', '已核验'


RECEIPT_SECONDS = 10.
MISSED_REWARD = '有 1 次领奖没看清结果'


class ReceiptTimeout(RuntimeError):
    """仅用于按下后只读核对到时。停止信号、窗口变化、预算异常不能走免费续局。"""


def receipt_frames(task, read, clock, interval):
    """只读复核同一笔，取帧时间也计入上限。异常时钟或 sleep 提早返回另有次数兜底。"""
    deadline = clock() + RECEIPT_SECONDS
    for _ in range(int(RECEIPT_SECONDS / interval) + 1):
        remaining = deadline - clock()
        if remaining <= 0:
            return
        task.sleep(min(interval, remaining))
        if clock() >= deadline:
            return
        after = read()
        if clock() > deadline:
            return
        yield after


def free_play(task, journal, reason):
    """继续非消费操作，仍共享同一轮的锁和预算。"""
    from src.daily_flow.journal import ActionJournal

    task.info_set('领奖结果', f'{MISSED_REWARD}，本轮不再领奖（{reason}）')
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
