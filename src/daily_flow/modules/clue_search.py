"""观察画面的下一步。调用方确认画面，发送输入，按实际结果记录步数。"""
from dataclasses import dataclass

FINISH = '结束观察'
CLICKS = 30
VERTICAL = 's'*6 + 'w'*9  # 从脸往下到脚，再往上回到脸
ROTATE = 'ddsw'*6 + 'aasw'*6  # 每转两步上下看一次，物件能否这样转还有待实测


@dataclass(frozen=True)
class Picture:
    count: str  # 未集齐时如「1/3」，集齐后为「结束观察」
    eyes: tuple[tuple[int, int], ...] = ()

    def step(self, views, moved, clicks):
        if self.count == FINISH:
            return 'finish', None
        if self.eyes:
            return ('clue', self.eyes[0]) if clicks < CLICKS else ('stop', None)
        if moved < len(views):
            return 'view', views[moved]
        return 'stop', None
