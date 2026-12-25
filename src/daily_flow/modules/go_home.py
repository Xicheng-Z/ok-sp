"""从认得的页面一页页退回大世界。一键日常接着跑别的任务时用：上一个任务做完，停在哪一页都有可能。

只认三种画面：大世界（到了）、主菜单（按一次 Esc）、有标题而且右上角是金色叉号或返回箭头的页面（点它）。
每一步都要连着两张新画面认出来才动，画面换了才算这一步做成。认不出就停下，不连着盲按 Esc，也不点别的按钮。"""
from src.daily_flow.modules.bounty import BountyRun
from src.daily_flow.modules.hotel_entry import _text
from src.daily_flow.modules.hotel_free import CORNER, HEADER, _button
from src.daily_flow.modules.reward_ui import HOME, MENU

PAGES = 6       # 旅馆的层级页 → 大厅 → 大世界，两三页就到；再多就是在原地打转
LOADING = 25    # 走出旅馆、咖啡店要读盘，最多等这么多秒


class HomeRun(BountyRun):
    """等画面、点击和窗口短暂失焦的处理都沿用自动悬赏的做法。"""
    NAME, KEY = '退回大世界', 'home'

    def __init__(self, task, native, lease, journal):
        super().__init__(task, native, lease, journal, None)

    def place(self, frame):
        """大世界、主菜单，或者（叉号还是返回箭头，标题）。都不是时为 None。"""
        page = self.task.main_page(frame, 'detective')
        if page:
            return page
        # 大世界里右上角的图标偶尔也像叉号，那里左上角是小地图，读不出标题。
        kind = _button(frame)
        title = _text(frame, self.task, HEADER) if kind else ''
        return (kind, title) if len(title) >= 2 else None

    def run(self):
        here = self.wait(self.place, LOADING, '没有认出能退回大世界的画面')
        for _ in range(PAGES):
            if here == HOME:
                return
            step = (lambda: self.native.send_reward_esc(self.guard)) if here == MENU else lambda: self.click('back', CORNER)
            here = self.act(step, lambda frame: self.place(frame) == here,
                            lambda frame: at if (at := self.place(frame)) != here else None, '没有退回大世界', seconds=LOADING)
        raise RuntimeError('退了几页还没有回到大世界')
