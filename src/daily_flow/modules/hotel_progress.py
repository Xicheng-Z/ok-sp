"""State retained for one hotel task, independent of its eventual room count."""


class HotelProgress:
    def __init__(self):
        self.room = None
        self.candidate = None
        self.conflict = False
        self.door_walked = False
        self.provisional = False
        self.sent = set()
        self.buff_groups = {}
        self.last_confirmed_cards = {}
        self.last_reshape = None
        self.pending_card = None
        self.pending_names = None
        self.pending_choice = None

    def new_buff_group(self, kind, names):
        # 类别之间不共享已领记录。原页重现、换序或单个字误识别都不足以认定新组。
        old_groups = self.buff_groups.get(kind, ())
        return bool(names and old_groups and all(
            old and len(set(names) - set(old)) >= 2 for old in old_groups))

    def can_start_next_group(self, kind, names, raw_names=None, *, page_reset=False):
        """判断连续选卡时是否属于新一组：先用严格卡名差集，再结合确认后离页重置防误拦。"""
        if '确认' + kind not in self.sent:
            return True
        if self.new_buff_group(kind, names):
            return True
        if not page_reset:
            return False
        old_groups = self.buff_groups.get(kind, ())
        if names:
            if any(old and set(names) == set(old) for old in old_groups):
                return False
            last = self.last_confirmed_cards.get(kind)
            if last:
                # 经确认动画离开再回到全新的未选中页，且本组三张有效卡名与上一组不完全相同。
                return set(names) != set(last)
            return True
        if raw_names and len(raw_names) == 3 and all(raw_names):
            last = self.last_confirmed_cards.get(kind)
            if last and len(set(raw_names) - set(last)) >= 2:
                return True
        return False

    def record_confirmed_group(self, kind, names, raw_names=None):
        self.buff_groups.setdefault(kind, []).append(names)
        self.last_confirmed_cards[kind] = names or (raw_names if raw_names and all(raw_names) else None)

    def can_confirm_reshape(self, sig, *, page_reset=False):
        """防止催化剂重塑重复按 F；仅在未确认过或出现新重塑目标时放行。"""
        if '确认催化剂重塑' not in self.sent:
            return True
        if not sig or len(sig) < 2 or not all(sig[:2]):
            return False
        if self.last_reshape is None:
            return bool(page_reset)
        # 相同源/目标卡名组合一律视为旧画面残留，绝不重复确认；不同有效卡对才允许连续重塑。
        return tuple(sig[:2]) != tuple(self.last_reshape[:2])

    def record_confirmed_reshape(self, sig):
        self.last_reshape = tuple(sig[:2]) if (sig and len(sig) >= 2 and all(sig[:2])) else None

    def _reset_actions(self):
        self.sent.clear()
        self.buff_groups.clear()
        self.last_confirmed_cards.clear()
        self.last_reshape = None
        self.pending_card = None
        self.pending_names = self.pending_choice = None

    def observe(self, raw):
        """Latch a number only on two consecutive fresh reads. Never infer +1."""
        stable = raw is not None and raw == self.candidate
        self.candidate = raw
        if raw is None or raw == self.room or not stable:
            return False
        if self.room is not None:
            current, total = self.room
            if not self.door_walked or raw != (current + 1, total):
                self.conflict = True
                return False
        was_none = self.room is None
        self.room = raw
        self.door_walked = False
        # A battle/cards started provisionally after seeing the transition
        # belong to the newly verified room, not a second copy of that room.
        # Pre-room card dedup records also survive into the first confirmed room.
        if not self.provisional and not was_none:
            self._reset_actions()
        self.provisional = False
        return True

    def begin_provisional(self):
        if not self.provisional:
            self.provisional = True
            self._reset_actions()
