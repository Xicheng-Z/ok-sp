"""月卡弹窗：买了月卡时，每个游戏日第一次进入大世界会出现。卡面上方写「剩余天数:23」，下方写「点击领取」。

它挡着大世界，启动时等不到可以开始任务的画面。弹窗还在就说明今天没有领，多点一次也不会多领，所以不写待核验记录。
连续两张新画面都认出、按下前再认一次，才点「点击领取」。认不出的画面不碰。
"""
import time
from unicodedata import normalize

from src.daily_flow.ocr import read_region_words

DAYS, BUTTON = (800, 262, 1140, 345), (870, 815, 1050, 885)  # 两处文字所在的区域，坐标为 1920×1080
CLAIM = '领取月卡', (960, 850)
CLICKS = 3    # 同一处最多点几次
RETRY = 5.0   # 点过以后还在，隔这么久再点
WAIT = 45.0   # 认出弹窗后，最多再等这么久回到大世界或主菜单
STUCK = '领取月卡时点了 3 次，弹窗还没有关掉，任务没有开始。请在游戏里领取并关掉它，回到大世界后再启动任务。'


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
        """这一处现在能不能点。刚点过的先等画面变化；点满次数还在就停止。"""
        count, again = self.sent.get(target, (0, 0.))
        if time.monotonic() < again:
            return False
        if count >= CLICKS:
            raise RuntimeError(STUCK)
        return True

    def clicked(self, target):
        """点击发出后登记，返回日志里的说法。"""
        count = self.sent.get(target, (0, 0.))[0] + 1
        self.sent[target] = count, time.monotonic() + RETRY
        return target[0] if count == 1 else f'{target[0]}（第 {count} 次）'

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
                driver.click_client('monthly_card', target[1], guard)
            except _Changed:
                return True
            self.task.log_info(self.clicked(target))
        return True


def check_before_tasks(executor):
    """本机从任务页开始时，弹窗可能已经挡着大世界：先领取再开始。子会话见 src/child_title.py。"""
    from src.child_session_runtime import ChildSessionAdapter, _task_needs_title_entry
    prepare = executor._prepare_task_for_run

    def _prepare_task_for_run(is_trigger_task):
        prepare(is_trigger_task)
        task, interaction = executor.current_task, executor.interaction
        if (not is_trigger_task and _task_needs_title_entry(task) and not isinstance(interaction, ChildSessionAdapter)
                and MonthlyCard(task).waiting()):
            from src.launcher import enter_game
            enter_game(interaction, task, already_running=True)
    executor._prepare_task_for_run = _prepare_task_for_run
