"""从认得的页面一页页退回大世界。一键日常接着跑别的任务时用：上一个任务做完，停在哪一页都有可能。

只认以下画面：大世界（到了）、主菜单（按一次 Esc）、有标题而且右上角是金色叉号或返回箭头的页面（点它）、
咖啡和红藤的结算页（点左边的「退出」，本轮咖啡打完停在首通页时点「跳过」，不碰「重新挑战」和要花行程的「领取奖励」）、「是否退出咖啡工坊？」（点「退出」）。
每一步都要连着两张新画面认出来才动，画面换了才算这一步做成。认不出就停下，不连着盲按 Esc，也不点别的按钮。"""
from contextlib import contextmanager, suppress

from src.daily_flow.daily_catalog import UNCLAIMED
from src.daily_flow.loading import loading_percent
from src.daily_flow.modules import coffee, coffee_business, coffee_reward
from src.daily_flow.modules.detective_reader import reward_popup_visible
from src.daily_flow.page_run import PageRun
from src.daily_flow.modules.esc_retry import settled_after_retry
from src.daily_flow.modules.hotel_entry import _ocr_boxes, _text
from src.daily_flow.modules.hotel_free import CORNER, HEADER, _button
from src.daily_flow.modules.reward_types import HOME, MENU, Target
from src.daily_flow.window_retry import INTERRUPTIONS, hard_stop

PAGES = 6       # 旅馆的层级页 → 大厅 → 大世界，两三页就到；再多就是在原地打转
LOADING = 25    # 不含已认出的加载画面
RECHECK = 2.5   # 发送前单帧复核不符时，同一步原地重读的短时限（秒）
RECHECK_FRAMES = 25
BUTTONS = 430, 955, 1500, 1024      # 结算页最下面那一排按钮
RESULT = '结算页'
FIRST_COFFEE = '咖啡首通·跳过行程领奖'
SKIPS = 3       # 首通页的「跳过」最多发几次。点击可能被吞，只在新画面证实仍停在原页时才补
CAFE = '是否退出咖啡工坊'


def leave_button(frame, task):
    """结算页左边「退出」的位置。同一排还有「重新挑战」才算，别的页面上单独的「退出」不点。"""
    words = {text: center for text, center, _ in _ocr_boxes(frame, task, *BUTTONS)}
    found = [words[text] for text in ('退出', '跳过并退出') if text in words]
    if len(found) == 1 and '重新挑战' in words and found[0][0] < words['重新挑战'][0]:
        return found[0]


class _SkipMiss(Exception):
    """鼠标移到「跳过」后重看，已不是刚才那一页：这次没有点，重新识别。"""


def coffee_skip(frame, task):
    """咖啡首通页「跳过」的位置，与咖啡工坊自己退出时认法相同。报错框盖着时，底下的按钮看得见也不算。"""
    from src.daily_flow.template_match import Feature, unique_hit

    def find(key, x, y, r, b, threshold=.90):
        return unique_hit(frame, task.executor.feature_set, Feature.auto('coffee_' + key, x, y, r, b), threshold)

    try:
        if not coffee_reward.error_dialog(frame) and find('complete', 839, 151, 1080, 244):
            return coffee.first_skip(frame, task, find)
    except RuntimeError as error:
        if str(error) != '视觉目标存在多个匹配':     # 这一张没认清，换新画面重看
            raise


class HomeRun(PageRun):
    """等画面、点击和窗口恢复使用公共能力，不加载悬赏和地图导航。"""
    NAME, KEY = '退回大世界', 'home'
    skips = 0       # 首通页的「跳过」还能发几次

    def __init__(self, task, native, lease, journal, leave=True, *, skip_coffee=False):
        """leave：停在结算页时要不要点「退出」。没领的奖励退出后就没了，上一个任务没有正常结束时留给用户处理。
        skip_coffee：本轮咖啡刚打完，可以在首通页点「跳过」。"""
        super().__init__(task, native, lease, journal)
        self.skips = SKIPS if skip_coffee else 0
        self.leave, self.exit = leave, None     # exit：结算页上「退出」在哪

    def place(self, frame):
        """大世界、主菜单、（叉号还是返回箭头，标题）或结算页。都不是时为 None。"""
        page = self.task.main_page(frame, 'detective')
        if page:
            return page
        # 大世界里右上角的图标偶尔也像叉号，那里左上角是小地图，读不出标题。
        kind = _button(frame)
        self.exit = leave_button(frame, self.task) if not kind or not self.leave else None
        if self.exit:
            return RESULT
        if not kind and self.leave and self.skips:
            self.exit = coffee_skip(frame, self.task)
            if self.exit:
                return FIRST_COFFEE
        title = _text(frame, self.task, HEADER) if kind else ''
        if len(title) >= 2:
            return kind, title
        if not kind:    # 点了关卡列表的叉号会问一句。标题、正文和两个按钮的字都对才点「退出」
            self.exit = coffee_business.end_step(frame, self.task, 'workshop').get('click')
            return CAFE if self.exit else None

    @contextmanager
    def _skipped(self):
        """驱动真正按下前才记一次。窗口被挡、重看不符都没有点出去，不算。"""
        self.skips -= 1
        yield

    def skip(self):
        """点首通页的「跳过」。鼠标移到位后再看一张新画面，仍是同一页同一位置才按下。"""
        point = self.exit

        def verify():
            self.guard()
            if getattr(self.native, 'point', None) is not None:
                if self.place(self.frame()) != FIRST_COFFEE or self.exit != point:
                    raise _SkipMiss
                self.guard()

        with suppress(_SkipMiss):
            self.native.click_client('home_back', point, verify, once=self._skipped())

    def run(self):
        here = self.wait(self.place, LOADING, '没有认出能退回大世界的画面')
        for _ in range(PAGES):
            if here == HOME:
                return
            if here == RESULT and not self.leave:
                raise RuntimeError(UNCLAIMED)
            step = ((lambda: self.native.send_reward_esc(self.guard)) if here == MENU
                    else self.skip if here == FIRST_COFFEE
                    else lambda: self.click('back', self.exit if here in (RESULT, CAFE) else CORNER))
            here = self.act(step, lambda frame: self.place(frame) == here,
                            lambda frame: at if (at := self.place(frame)) != here else None, '没有退回大世界', seconds=LOADING)
        raise RuntimeError('退了几页还没有回到大世界')


def page_icons(frame):
    """归一到 1080p 后，右上角同时有亮金色房子和叉号。主菜单只有叉号。"""
    if _button(frame) != 'close':
        return False
    b, g, r = frame[31:91, 1740:1800, :3].astype('int16').transpose(2, 0, 1)
    gold = (r > 195) & (g > 160) & (b > 85) & (r-b > 45)
    cells = gold.reshape(6, 10, 6, 10).sum(axis=(1, 3))
    # 屋顶在中间，左右两面墙在下半部，周围留空。
    return (cells[2, 2:4].min() >= 38 and cells[2, (1, 4)].max() <= 5
            and cells[3, 1:5].min() >= 10 and cells[4, 1:5].min() >= 23
            and 285 <= gold.sum() <= 440)


def obstructed(frame, task):
    from src.daily_flow.mode_prompt import dialog_buttons
    from src.daily_flow.modules import fight_icon
    from src.daily_flow.ocr import read

    if dialog_buttons(frame) or fight_icon.visible(frame) or fight_icon.simple_mode(frame):
        return True
    blocked = ('获得道具', '点击空白')
    return any(key in text for text, _ in read(frame, task, (350, 155, 1570, 915)) for key in blocked)


def reward_exit_page(frame, task, mode: str, expected: str, *other_pages: str) -> str | None:
    """仅从当前帧确认指定领奖整页且无遮挡时，交付可安全退出的页面名。"""
    from src.daily_flow.modules.pc_ui import read_pc

    view = read_pc(frame, task, task.executor.feature_set, mode)
    # 活动页可能只露出左侧签到入口，不能据此退出其他活动。
    if view.page in (expected, *other_pages) and view.payload != ('other',) and not obstructed(frame, task):
        return view.page
    return None


PASS = '侦探行令'
PASS_TABS = PASS + '行录', PASS + '纪事', PASS + '动机预览'  # 左上角两行字连着读出来


def full_page(frame, task):
    from src.daily_flow.template_match import Feature, unique_hit

    if not page_icons(frame):
        return None
    titles = (('rep_title', '履迹'), ('achievement_title', '成就'), ('mail_anchor', '邮件'))
    region = (48, 22, 222, 115)
    matched = [label for key, label in titles
               if unique_hit(frame, task.executor.feature_set, Feature.auto(key, *region), .84)]
    if len(matched) > 1:
        return None
    title = matched[0] if matched else _text(frame, task, HEADER)
    if title in PASS_TABS:
        title = PASS
    # 行令弹窗变暗时仍露出页头。普通退页和待核退页都不能向底层整页发 Esc。
    if title == PASS and reward_popup_visible(frame, task):
        return None
    if title not in ('履迹', '成就', '邮件', '同谋', PASS):
        if '商' in title or '交换' in title or _text(frame, task, (770, 215, 900, 275)) != '赠礼':
            return None
        title = '同谋'
    if not obstructed(frame, task):
        return title


class DailyHome(HomeRun):
    """一键日常只退已确认的整页或点击已核对的返回目标。沿用当前租约，不点结算按钮。"""

    def __init__(self, task, native, lease, journal, check):
        super().__init__(task, native, lease, journal, leave=False)
        self.check = check

    def guard(self):
        if INTERRUPTIONS.hard_stop or INTERRUPTIONS.blocked:
            raise RuntimeError(INTERRUPTIONS.hard_stop or INTERRUPTIONS.blocked)
        self.journal.assert_clear()
        self.check()
        super().guard()

    def frame(self):
        from src.daily_flow.frame_gate import read_frame
        self.guard()
        return read_frame(self.gate, self.task, self.native, self.guard, capture=self.task.executor.next_frame)

    def place(self, frame):
        page = self.task.daily_start_page(frame)
        if isinstance(page, Target) and obstructed(frame, self.task):
            return None
        return page or full_page(frame, self.task)

    def _recheck(self, *, world_only=False, last_esc=None, loaded=False):
        """发送前复核不符时在短时限内原地重读两帧，不沿用旧目标，不延长截止时间。"""
        now = self._loading().now
        end, previous = now() + RECHECK, None
        for _ in range(RECHECK_FRAMES):
            if now() >= end:
                break
            self.task.sleep(.1)
            frame = self.frame()
            if now() >= end:
                break
            if self.gate.resumed or loading_percent(frame, self.task):
                loaded = True
                previous = None
                continue
            value = self.place(frame)
            # 已经按过 Esc 又见过加载时，原页可能只是过场残留，只等新页。
            if loaded and value == last_esc:
                value = None
            elif value in (HOME, MENU) and obstructed(frame, self.task):
                value = None
            elif world_only and value not in (HOME, MENU):
                value = None
            if value and value == previous and now() < end:
                return value
            previous = value
        raise RuntimeError('返回前页面变化，本次未发送。')

    def _leave_pages(self):
        here = self.wait(self.place, 2, '没有认出能退回大世界的画面')
        previous = None
        for presses in range(5):
            if here in (HOME, MENU):
                break
            frame = self.frame()
            loaded = self.gate.resumed or bool(loading_percent(frame, self.task))
            fresh = None if loaded else self.place(frame)
            if fresh != here:
                fresh = self._recheck(last_esc=previous, loaded=loaded)
                if fresh in (HOME, MENU):
                    here = fresh
                    break
                here = fresh
            if isinstance(fresh, Target) and fresh.point != CORNER:
                self.native.send_reward_point(fresh.key, fresh.point, self.guard)
                self.sent = True
                here = self.wait(lambda frame: self.task.main_page(frame, 'detective'), LOADING, '没有退回大世界')
                break
            if presses == 4:
                raise RuntimeError('退了几页还没有回到大世界')
            if isinstance(fresh, Target):
                self.click('back', CORNER)
                self.sent = True
                here = self.wait(lambda frame: at if (at := self.place(frame)) != fresh else None, LOADING)
                if not here:  # 没看清点击结果，不能交给首项再点一次。
                    raise hard_stop('没有退回大世界')
                continue
            if here == previous:
                self.retried = True
            previous = here
            self.native.send_reward_esc(self.guard)
            self.sent = True
            # 等过场，只有原页仍能连续确认才允许再按。
            self.task.sleep(1.5)
            loader = self._loading()
            here = self.wait(self.place, LOADING, '没有退回大世界', loader=loader)
            if loader.spent and here == previous:
                raise RuntimeError('没有退回大世界')
        return here

    def _settled_page(self):
        loader = self._loading()

        def read():
            self.task.sleep(.15)
            frame = self.frame()
            while loader.wait(loading_percent(frame, self.task)):
                frame = self.frame()
            return None if self.gate.resumed or loader.delay else self.place(frame)

        here = settled_after_retry(read)
        if here not in (HOME, MENU):
            raise hard_stop('补按 Esc 后页面未稳定')
        return here

    def run(self, *, world_only=False):
        self.sent = self.retried = False
        try:
            here = self._leave_pages()
            if self.retried:
                here = self._settled_page()
            if not world_only or here == HOME:
                return here
            frame = self.frame()
            if (self.gate.resumed or loading_percent(frame, self.task)
                    or self.place(frame) != MENU or obstructed(frame, self.task)):
                here = self._recheck(world_only=True)
                if here == HOME:
                    if self.retried and self._settled_page() != HOME:
                        raise RuntimeError('没有退回大世界')
                    return HOME
            self.native.send_reward_esc(self.guard)
            self.sent = True
            self.wait(self.world, LOADING, '没有退回大世界')
            if self.retried and self._settled_page() != HOME:
                raise RuntimeError('没有退回大世界')
            return HOME
        except Exception as error:
            # 还没发出操作才交给首项自己识别，不能让它重复操作。
            if not self.sent or INTERRUPTIONS.hard_stop or isinstance(error, self.task.stop_exceptions):
                raise
            stop = hard_stop('没有退回大世界')
            self.task.log_warning(f'退页后核验失败：{error}', screenshot=False)
            raise stop from error
