"""城中漫游和足迹领奖入口。"""
from src.daily_flow.modules.reward_types import ROAM, TODO_TRAINING
from src.daily_flow.modules.roam_reader import (
    DONE, READY, TIERS, TODO, Word, _list_tasks, words_from_boxes, _red, page, roam_paging,
    _claims, _rows_all_read, _footprint_total, read_roam, _full_receipt, ARRIVED, SWEPT, REASONS,
    _tiers_legal, _more_below, receipt_evidence, SETTLED_SECONDS, Arrival, JITTER_PX, receipt_same,
    recheck_reason, ReceiptWatch,
)
from src.daily_flow.modules.reward_cycle import RewardModule

UNREAD, UNREAD_TRAINING = 'roam_unread', 'roam_unread_training'  # 只确认了标题


class RoamModule(RewardModule):
    module_id, title, config_key, order = 'roam', '城中漫游/足迹', '城中漫游/足迹', 40
    mode, page = 'roam', ROAM
    resume_pages = frozenset({ROAM, TODO_TRAINING})

    @staticmethod
    def pending_exit_page(frame, task):
        """领取结果不明时，只允许从重新认出的漫游整页退回。"""
        from src.daily_flow.modules.go_home import obstructed
        from src.daily_flow.modules.pc_ui import read_pc
        view = read_pc(frame, task, task.executor.feature_set, 'roam')
        if view.page == ROAM and not obstructed(frame, task):
            return ROAM

    @staticmethod
    def verified(before, after):
        # 足迹增量等于已消失行合计、目标行已消失、礼盒档位合法；足迹已满时走列表变化分支。
        # 连同看不到的行一起领取的，还要看足迹是否停稳，见 Arrival。
        return receipt_evidence(before, after)[0] == ARRIVED
