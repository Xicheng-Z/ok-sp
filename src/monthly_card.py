"""月卡弹窗：买了月卡时，每个游戏日第一次进入大世界会出现。卡面上方写「剩余天数:23」，下方写「点击领取」。

它挡着大世界，启动时等不到可以开始任务的画面。弹窗还在就说明今天没有领，多点一次也不会多领，所以不写待核验记录。
连续两张新画面都认出、按下前再认一次，才点「点击领取」。点两次还在就按 Esc：实机上按 Esc 能关掉，当天也算领了。
认不出的画面不碰。
"""
import time
from unicodedata import normalize

from src.daily_flow.ocr import read_region_words

DAYS, BUTTON = (800, 262, 1140, 345), (870, 815, 1050, 885)  # 两处文字所在的区域，坐标为 1920×1080
CLAIM = '领取月卡', (960, 850)
TRIES = 3     # 同一处最多试几次
RETRY = 5.0   # 试过以后还在，隔这么久再试
WAIT = 45.0   # 认出弹窗后，最多再等这么久回到大世界或主菜单
STUCK = '领取月卡时试了 3 次，弹窗还没有关掉，任务没有开始。请在游戏里领取并关掉它，回到大世界后再启动任务。'


class _Changed(Exception):
    """按下前画面已经变了，没有点击。"""


def _on_screen(read):
    """read(左, 上, 右, 下) 返回那一块的文字。两处都在原位才算月卡弹窗。"""
    days = read(*DAYS)
    return '剩余天数' in days and any(char.isdigit() for char in days) and read(*BUTTON) == '点击领取'


class MonthlyCard:
    """一次任务启动里的月卡弹窗。本机启动和子会话的标题进入共用识别和点击次数。"""

    def __init__(self, task):
        self.task = task
        self.sent = {}        # 点过的地方：(次数, 什么时候可以再点)
        self.previous = None  # 上一张画面认出的
        self.until = None     # 认出弹窗后，启动最多等到什么时候

    def target(self, frame, boxes=None):
        """(要做的事, 位置)：弹窗上的「点击领取」；点过之后出现「已获得」时，是关掉它的空白处。其他画面返回 None。

        boxes 是整张画面已经认过的文字，没有时只认那两小块。"""
        from ok.task.exceptions import FinishedException, TaskDisabledException

        def words(*area):
            if boxes is None:
                return ''.join(read_region_words(frame, self.task, *area))
            left, top, right, bottom = area
            return ''.join(''.join(normalize('NFKC', box.name).split()) for box in boxes
                           if left <= box.x + box.width / 2 < right and top <= box.y + box.height / 2 < bottom)
        try:
            if self.sent:  # 不是自己点出来的「已获得」不关
                from src.daily_flow.modules.pc_ui import read_pc
                from src.daily_flow.modules.reward_ui import CLOSE
                close = read_pc(frame, self.task, self.task.executor.feature_set, 'roam').target(CLOSE)
                if close:
                    return '关闭「已获得」', close.point
            return CLAIM if _on_screen(words) else None
        except (FinishedException, TaskDisabledException):
            raise
        except Exception:  # 识别出错按没认出处理
            return None

    def waiting(self):
        """任务开始前读一张画面，看弹窗是不是已经挡着。读不到画面时照常开始，由任务自己说明。"""
        from ok.task.exceptions import FinishedException, TaskDisabledException
        from src.resolution import normalize_frame
        try:
            return self.target(normalize_frame(self.task.next_frame()))
        except (FinishedException, TaskDisabledException):
            raise
        except Exception:
            return None

    def ready(self, target):
        """这一处现在能不能点。刚点过的先等画面变化；试满次数还在就停止。"""
        count, again = self.sent.get(target, (0, 0.))
        if time.monotonic() < again:
            return False
        if count >= TRIES:
            raise RuntimeError(STUCK)
        return True

    def press(self, driver, target, guard):
        """点这一处，发出后登记，返回日志里的说法。「点击领取」最后一次改按 Esc。"""
        count = self.sent.get(target, (0, 0.))[0] + 1
        esc = target == CLAIM and count == TRIES
        if esc:
            driver.send_reward_esc(guard)
        else:
            driver.click_client('monthly_card', target[1], guard)
        self.sent[target] = count, time.monotonic() + RETRY
        return '点了没有反应，按 Esc 关掉月卡' if esc else target[0] if count == 1 else f'{target[0]}（第 {count} 次）'

    def handle(self, frame, driver, next_frame):
        """本机启动时每张新画面调用一次。返回 True 表示弹窗还挡着，这一轮不用再看别的。"""
        before, target = self.previous, self.target(frame)
        self.previous = target
        if target is None:
            return False
        if self.until is None:
            self.until = time.monotonic() + WAIT
        if target == before and self.ready(target):
            self.previous = None  # 点过以后重新认两张

            def guard():
                driver.check()
                if self.target(next_frame()) != target:
                    raise _Changed
            try:
                self.task.log_info(self.press(driver, target, guard))
            except _Changed:
                pass
        return True
