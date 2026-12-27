"""城中漫游和足迹领奖入口。"""
from collections import deque
from datetime import datetime, timezone
import re

from src.daily_flow.checkpoint_identity import account_mark, local_cycle
from src.daily_flow.journal import archive_checked_record
from src.daily_flow.ocr import uid
from src.daily_flow.window_retry import INTERRUPTIONS
from src.daily_flow.modules.reward_types import (
    ESC, HOME, MENU, OVERLAY, ROAM, UNKNOWN, TODO_TRAINING, Snapshot, Target,
)
from src.daily_flow.modules.roam_reader import (
    DONE, READY, TIERS, TODO, Word, _list_tasks, words_from_boxes, _red, page, roam_paging,
    _claims, _rows_all_read, _footprint_total, read_roam, _full_receipt, ARRIVED, SWEPT, REASONS,
    _tiers_legal, _more_below, receipt_evidence, SETTLED_SECONDS, Arrival, JITTER_PX, receipt_same,
    recheck_reason, ReceiptWatch,
)
from src.daily_flow.modules.reward_cycle import RewardModule


class RoamModule(RewardModule):
    module_id, title, config_key, order = 'roam', '城中漫游/足迹', '城中漫游/足迹', 40
    mode, page = 'roam', ROAM
    resume_pages = frozenset({ROAM, TODO_TRAINING})

    @staticmethod
    def verified(before, after):
        # 足迹增量等于已消失行合计、目标行已消失、礼盒档位合法；足迹已满时走列表变化分支。
        # 连同看不到的行一起领取的，还要看足迹是否停稳，见 Arrival。
        return receipt_evidence(before, after)[0] == ARRIVED

    def claim_effect(self, before, key, task, journal, frame):
        """礼盒写明档位、领取前的足迹、游戏日和账号摘要。账号读不到照样领，只是没看清结果时要人工核对。"""
        if key != 'footprint_claim' or frame is None:
            return super().claim_effect(before, key, task, journal, frame)
        total, _, gifts, done = before.payload[:4]
        try:
            account = account_mark(journal, uid(frame, task), create=True)
        except Exception:
            account = None  # 识别引擎出错不影响领取，提交前网关仍会查停止和窗口
        return (f'足迹礼盒 {gifts[0]} 档，足迹 {total}，已领 {"/".join(map(str, done)) or "无"}，'
                f'游戏日 {local_cycle(datetime.now(timezone.utc)) or "未确认"}，账号 {account or "未读到"}')

    def check_pending(self, task, lease, gateway, record, add_note):
        """只核对开跑前留下的一笔礼盒领取：重新打开漫游页，看同一天、同一账号的这一档是已领还是仍可领。"""
        def keep(reason):
            add_note(f'足迹旧记录没有自动核对：{reason}。记录保留，请人工核对。')
            return False

        journal = gateway.journal
        match = EFFECT.fullmatch(journal.for_module(self.module_id).pending_effect(record))
        if not match:
            return keep('记录里没有可核对的礼盒档位、游戏日或账号')
        tier, total = int(match['tier']), int(match['total'])
        done = {int(level) for level in match['done'].split('/')} if match['done'] != '无' else set()
        if not {tier, *done} <= {level for level in TIERS if level <= total} or tier in done:
            return keep('记录里的档位和足迹对不上')

        def same_day():
            now = datetime.now(timezone.utc)
            created = datetime.fromisoformat(record.created_at)
            return created <= now and local_cycle(created) == local_cycle(now) == match['day']
        if not same_day():
            return keep('不是同一个游戏日，或正处在 04:00 至 05:00')

        review = RoamReview(self.profile)
        result = review.run(task, lease, gateway, keep_menu=True)
        if INTERRUPTIONS.hard_stop or INTERRUPTIONS.blocked or not (result.returned_home or result.returned_menu):
            keep(f'核对中途停止（{result.note}）')
            raise RuntimeError('核对足迹旧记录时停止')  # 总调度据此不再继续后面的项目
        if review.seen is None:
            return keep(f'没有读清漫游页（{result.note}）')
        now_total, _, gifts, now_done = review.seen
        if len(review.frames) != 2 or any(account_mark(journal, uid(frame, task)) != match['account']
                                          for frame in review.frames):
            return keep('账号不同或没读清')
        if not same_day():
            return keep('核对时换了游戏日')
        if now_total < total or not done <= set(now_done) or (tier in now_done) == (tier in gifts):
            return keep('页面上的足迹或档位和记录对不上')
        claimed = tier in now_done
        archive_checked_record(
            record, journal=journal, lease=lease,
            basis=f'同一账号，游戏日 {match["day"]}，重新打开漫游页，连续两张新画面显示 {tier} 档'
                  + ('已领取' if claimed else '仍可领取'),
            note='已核对这一档的状态，不区分是助手还是玩家领的，不计入本轮已核验次数。' if claimed else
                 '上次没有领到。本轮重新读取页面后，按正常流程决定是否领取。')
        add_note(f'足迹 {tier} 档的旧记录已核对：' + ('已领取。' if claimed else '上次没有领到，仍可领取。'))
        return True


EFFECT = re.compile(r'足迹礼盒 (?P<tier>\d{2,3}) 档，足迹 (?P<total>\d{2,3})，已领 (?P<done>无|\d{2,3}(?:/\d{2,3})*)，'
                    r'游戏日 (?P<day>cn:\d{4}-\d{2}-\d{2})，账号 (?P<account>[0-9a-f]{24})', re.ASCII)


class RoamReview(RoamModule):
    """只读核对用：打开漫游页，记下连续两张一致的画面，再退回主菜单。不领取。"""
    seen = None

    def execute(self, task, lease, gateway, driver, read, **options):
        self.frames = deque(maxlen=2)

        def look():
            view = read()
            if self.seen is None:
                self.frames.append(read.frame)
            return view
        return super().execute(task, lease, gateway, driver, look, **options)

    def collect(self, current, counts, goto, move, claim):
        # 上次停在漫游页时先退出，只认重新打开后的读数。
        if current.page in self.resume_pages:
            current = goto(current, ESC, {MENU, HOME})
        if current.page == HOME:
            current = goto(current, ESC, {MENU})
        if not current.target('roam_entry'):
            return current, '菜单入口未匹配，未点击', True
        current = goto(current, 'roam_entry', self.resume_pages)
        if current.page == TODO_TRAINING:
            current = goto(current, 'roam_tab', {ROAM})
        self.seen = current.payload[:4]
        return goto(current, ESC, {MENU, HOME}), '', True
