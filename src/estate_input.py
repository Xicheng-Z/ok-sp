"""地产专用：目标按钮解析、旧提交记录和回执。"""


from src.estate_live import LiveInput
from src.estate_run import BONUS, ESC, INCOME, button


class EstateInput(LiveInput):
    journal = None

    def send(self, action, boxes):
        self.check()
        self.point = None
        if action == ESC:
            self.send_key('esc', down_time=.06)
            return
        point = button(action, boxes)
        if point is None:
            raise RuntimeError('缺少唯一的目标按钮，未点击。')
        x, y = point
        w, h = self.size
        client = round(x*w/1920), round(y*h/1080)
        background = getattr(self, 'is_background', False) is True
        if not background:
            self._settle_cursor(client, .09)
        if action in (BONUS, INCOME) and self.journal:
            self.token = self.journal.begin_estate(action)
            self.pending = action
        elif action in (BONUS, INCOME):
            if self.pending is not None:
                raise RuntimeError('上一笔提交尚未核验，未点击。')
            self.pending = action
        if background:
            return self.click_client(action, point, self.check)
        self._click_tol = self._cursor_tol()
        try:
            self.click(name=action, down_time=.06)
        finally:
            self._click_tol = 0

    def confirmed(self, action):
        if self.pending != action:
            raise RuntimeError('提交与回执不匹配。')
        if self.journal:
            self.journal.confirm(self.token, action)
        self.pending = None
