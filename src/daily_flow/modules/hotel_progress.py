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
        self.pending_card = None
        self.pending_names = None
        self.pending_choice = None

    def new_buff_group(self, kind, names):
        # 类别之间不共享已领记录。原页重现、换序或单个字误识别都不足以认定新组。
        old_groups = self.buff_groups.get(kind, ())
        return bool(names and old_groups and all(
            old and len(set(names) - set(old)) >= 2 for old in old_groups))

    def _reset_actions(self):
        self.sent.clear()
        self.buff_groups.clear()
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
