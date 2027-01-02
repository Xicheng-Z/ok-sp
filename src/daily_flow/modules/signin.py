"""活动签到入口。"""
from src.daily_flow.modules.signin_reader import (
    replace, OPENING_CELLS, REWARD_OVERLAY,
    parse_sign, RECHECKS, RECHECK_GAP, PATIENCE, ENTRY_TEMPLATE, readable, template_loaded, recheck, unread_note,
)
from src.daily_flow.modules.reward_types import SIGN, Snapshot, Target, READY, DONE, WAIT
from src.daily_flow.modules.reward_cycle import RewardModule


class SignInModule(RewardModule):
    module_id, title, config_key, order = 'signin', '活动签到', '活动签到', 20
    mode, page, claim_key = 'signin', SIGN, 'signin_claim'

    @staticmethod
    def pending_exit_page(frame, task) -> str | None:
        """城中大事须同时认出整页图标和开幕签到或十四日推演的页头。"""
        from src.daily_flow.modules.go_home import page_icons, reward_exit_page
        from src.daily_flow.modules.reward_types import EVENTS
        if page_icons(frame):
            return reward_exit_page(frame, task, 'signin', SIGN, EVENTS)
        return None

    def decision(self, before):
        states = before.payload
        if len(states) != 7:
            return 'unknown'
        if READY not in states:
            # All waiting is not proof of today's completion.
            return 'skip' if DONE in states else 'unknown'
        return 'claim' if states.count(READY) == 1 and before.target(self.claim_key) else 'unknown'

    def verified(self, before, after):
        if after.page != SIGN or len(after.payload) != 7 or before.payload.count(READY) != 1:
            return False
        expected = list(before.payload)
        expected[expected.index(READY)] = DONE
        return after.payload == tuple(expected)
