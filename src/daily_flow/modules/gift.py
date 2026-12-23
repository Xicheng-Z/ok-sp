"""每日送礼：主菜单 → 同谋 → 赠礼，从好感最高的同伴开始，把背包里的礼物送出去。

不买礼物，不挑人：同谋页本来就按好感排序，从第一个往后找。默认只送带爱心的（对方喜欢的）。
每次只选一件，提交后「今日可赠送」少一才算送出；没看到就留待核记录，不重送。
坐标为 1920×1080，取自 4K 实录（未入库）。"""
from dataclasses import dataclass
from time import monotonic
import re

from src.daily_flow.contracts import ActionPlan, EvidenceLevel, ModuleResult, ModuleStatus
from src.daily_flow.frame_gate import FrameGate
from src.daily_flow.key_runtime import check_key_runtime
from src.daily_flow.modules.pc_ui import read_pc
from src.daily_flow.modules.reward_ui import HOME, MENU
from src.resolution import supported_size

ENABLED, PEOPLE, EACH, ANY = '每日送礼', '每天送几个人', '每人送几个', '不喜欢的也送'
DESCRIPTIONS = {ENABLED: '从好感最高的同伴开始，送背包里他喜欢的礼物。不购买礼物。',
                PEOPLE: '没有喜欢的礼物的人会跳过，不占名额。',
                EACH: '每人每天最多收 3 个，手动送过的也算在内。',
                ANY: '关闭时只送带爱心标记的礼物。'}
DAILY_LIMIT = 3             # 每人每天最多收几个（游戏规则）
HEADS = [(488 + round(120.9 * i), 61) for i in range(8)]  # 同谋页顶部一屏的头像
ENTRY_AREA = (1070, 575, 1200, 625)
NAME_AREA, INVITE_AREA = (90, 60, 330, 95), (770, 215, 900, 275)
INVITE = (822, 285)         # 「赠礼」图标；文字会上下左右浮动，所以点固定位置
PROMPT_AREA, CONFIRM_AREA = (440, 495, 1480, 560), (1000, 610, 1260, 670)
OPTIONS_AREA, TALK_AREA = (1030, 480, 1250, 720), (1400, 530, 1640, 740)
TITLE_AREA, LEFT_AREA, TODAY_AREA = (90, 42, 260, 88), (1700, 733, 1900, 787), (1620, 785, 1880, 825)
SUBMIT_AREA = (1390, 960, 1870, 1020)
CARD_X, CARD_STEP, CARDS = 72, 95, 12


@dataclass(frozen=True)
class Card:
    point: tuple[int, int]
    liked: bool
    usable: bool


@dataclass(frozen=True)
class GiftPage:
    left: int               # 这个人今天还能收几个
    today: int              # 今天总共还能送几个
    cards: tuple[Card, ...]


def read(frame, task, area, *, scale=1):
    """一小块里的文字：[(去空白的文字, 中心点)]。"""
    x0, y0, x1, y1 = area
    crop = frame[y0:y1, x0:x1, :3]
    if scale != 1:
        import cv2
        crop = cv2.resize(crop, None, fx=scale, fy=scale, interpolation=cv2.INTER_CUBIC)
    boxes = task.ocr(frame=crop, threshold=.8, log=False, screenshot=False)
    return [(re.sub(r'\s', '', b.name), (round(x0 + (b.x + b.width/2)/scale), round(y0 + (b.y + b.height/2)/scale)))
            for b in boxes]


def find(frame, task, area, name):
    points = [point for text, point in read(frame, task, area) if text == name]
    return points[0] if len(points) == 1 else None


def companion(frame, task):
    """同谋页当前这个人的名字；页面没加载完时为 None。"""
    if find(frame, task, INVITE_AREA, '赠礼') is None:
        return None
    names = [text for text, _ in read(frame, task, NAME_AREA)]
    return names[0] if len(names) == 1 else None


def prompt(frame, task, name):
    """「是否…向某某赠送礼物？」的「确认」。人名和问句都对上才给。"""
    text = ''.join(text for text, _ in read(frame, task, PROMPT_AREA)).rstrip('?？')
    if not ('是否' in text and text.endswith(f'向{name}赠送礼物')):
        return None
    return find(frame, task, CONFIRM_AREA, '确认')


def row_selected(frame, y):
    """互动列表里这一行有没有被选中：选中行上下各有一条金线。"""
    def line(y0):
        area = frame[y0:y0+14, 1030:1250, :3].astype(int)
        return ((area[..., 2] - area[..., 0] > 35) & (area[..., 2] > 150)).mean(axis=1).max()
    return min(line(y-34), line(y+20)) > .8


def cards(frame):
    """礼物格子。底部有金色或紫色亮条才是能送的，暗的是对方不收；左上角粉红爱心表示喜欢。"""
    found = []
    for i in range(CARDS):
        x = CARD_X + CARD_STEP*i
        bar = frame[927:932, x+12:x+66, :3].astype(int).mean(axis=(0, 1))
        light, colour = bar.max(), bar.max() - bar.min()
        if light < 45 or colour < 15:
            break
        heart = frame[866:884, x+14:x+38, :3].astype(int)
        liked = ((heart[..., 2] > 225) & (abs(heart[..., 1] - 110) < 35) & (abs(heart[..., 0] - 110) < 40)).mean()
        found.append(Card((x+39, 892), bool(liked > .35), bool(light > 130 and colour > 35)))
    return tuple(found)


def gift_page(frame, task):
    if find(frame, task, TITLE_AREA, '赠送礼物') is None:
        return None
    today = [m for text, _ in read(frame, task, TODAY_AREA) if (m := re.search(r'可赠送[：:](\d+)$', text))]
    left = re.match(r'(\d)/(\d)', ''.join(text for text, _ in read(frame, task, LEFT_AREA, scale=2)))
    if len(today) != 1 or left is None or int(left[2]) != DAILY_LIMIT or int(left[1]) > DAILY_LIMIT:
        return None
    return GiftPage(int(left[1]), int(today[0][1]), cards(frame))


def choose(page, any_gift):
    """要送的格子。游戏把喜欢的、品质高的排在前面，取第一个能送的。"""
    return next((card for card in page.cards if card.usable and (card.liked or any_gift)), None)


def same(a, b):
    """两帧结果相同。位置允许差几个像素。"""
    if isinstance(a, tuple) and isinstance(b, tuple) and len(a) == len(b) == 2:
        return max(abs(x - y) for x, y in zip(a, b)) <= 4
    return a == b


class GiftRun:
    """一轮送礼。每一步都等到画面确认才走下一步；等不到就抛出，由模块报告停在哪里。"""

    def __init__(self, task, native, lease, gateway):
        self.task, self.native, self.lease, self.gateway = task, native, lease, gateway
        self.gate = FrameGate()
        self.given = {}

    def guard(self):
        self.lease.assert_valid()
        check_key_runtime(self.task)
        self.task.check_exit_policy()
        self.native.check()
        if self.gateway.expired():
            raise RuntimeError('超过总超时，停止送礼')
        if self.task.config.get(ENABLED) is not True:
            raise RuntimeError('每日送礼已关闭，停止送礼')
        window = self.task.executor.method.hwnd_window
        if (not supported_size(self.native.size) or window is not self.native.hwnd_window
                or window.hwnd != self.native.target):
            raise RuntimeError('送礼时窗口或客户区变化')

    def frame(self):
        self.guard()
        return self.gate.accept(self.task.next_frame(), self.task.executor, client_size=self.native.size)

    def wait(self, check, seconds, missing=None):
        """连续两帧结果相同才算数。超时返回 None；给了 missing 就抛出。"""
        end, previous = monotonic() + seconds, None
        while monotonic() < end:
            value = check(self.frame())
            if value and previous and same(value, previous):
                return value
            previous = value
            self.task.sleep(.15)
        if missing:
            raise RuntimeError(missing)
        return None

    def click(self, name, point):
        self.native.click_client('gift_' + name, point, self.guard)

    def act(self, action, check, missing, *, seconds=3., tries=3):
        """做一次动作并等结果。刚切页时游戏会吞掉点击，没反应再做。只用于不花东西的导航。"""
        for _ in range(tries):
            action()
            value = self.wait(check, seconds)
            if value:
                return value
        raise RuntimeError(missing)

    def pc_page(self, frame):
        return read_pc(frame, self.task, self.task.executor.feature_set, 'detective').page

    def home(self, frame):
        return self.pc_page(frame) == HOME

    def open_companions(self):
        task = self.task
        entry = lambda frame: self.pc_page(frame) == MENU and find(frame, task, ENTRY_AREA, '同谋')
        self.wait(self.home, 10, '没有回到大世界，未打开主菜单')
        point = self.act(lambda: self.native.send_reward_esc(self.guard), entry, '主菜单里没找到「同谋」', seconds=5)
        return self.act(lambda: self.click('companions', point), lambda frame: companion(frame, task),
                        '没有打开同谋页', seconds=12, tries=2)

    def person(self, index, seen):
        """切到第几个人，返回名字；没有更多人时返回 None。"""
        self.open_companions()

        def other(frame):
            name = companion(frame, self.task)
            return name if name and name not in seen else None
        for _ in range(2):
            self.click('head', HEADS[index])
            self.task.sleep(1)  # 点第一个人时名字可能还是上次看的那个
            found = self.wait(other, 4)
            if found:
                return found
        return None

    def visit(self, name):
        """从同谋页走到这个人的送礼页。"""
        task = self.task
        point = self.act(lambda: self.click('invite', INVITE), lambda frame: prompt(frame, task, name),
                         f'没有弹出向{name}送礼的提示')
        self.click('confirm', point)
        talk = lambda frame: find(frame, task, OPTIONS_AREA, '对话')
        row = self.wait(talk, 60, f'传送后没看到{name}的互动选项')
        for _ in range(4):
            if self.wait(lambda frame: talk(frame) and row_selected(frame, row[1]), .8):
                break
            self.native.option_scroll(self.guard)
        else:
            raise RuntimeError('没能选中「对话」')
        press = lambda: self.native.activity_keys(('f',), .06, self.guard)

        def offer(frame):
            point = find(frame, task, TALK_AREA, '赠送礼物')
            return point if point and abs(point[1] - 561) < 15 else None  # 第一项，已默认选中
        press()
        self.wait(offer, 12, '对话里没看到「赠送礼物」')
        return self.act(press, lambda frame: gift_page(frame, task), '没有打开送礼页', seconds=6, tries=2)

    def give(self, name, page, card):
        """送出一件并核对。返回送出后的页面。"""
        task = self.task

        def ready(frame):
            texts = dict(read(frame, task, SUBMIT_AREA))
            return texts.get('赠送') if '清空选择' in texts else None
        submit = self.act(lambda: self.click('card', card.point), ready, '没能选中礼物', seconds=2)
        if self.wait(lambda frame: gift_page(frame, task), 3, '选中礼物后读不到次数').today != page.today:
            raise RuntimeError('选中礼物后次数变化，未送出')
        journal = self.gateway.journal
        journal.assert_clear()
        plan = ActionPlan('gift', 'gift_give', 'gift', 'gift_submit',
                          f'今日可赠送 {page.today} → {page.today-1}', mutating=True)
        token = journal.begin(plan)
        try:
            self.click('submit', submit)

            def done(frame):
                after = gift_page(frame, task)
                return after if after and after.today < page.today else None
            after = self.wait(done, 40, '没看到剩余次数减少')
            if (after.today, after.left) != (page.today-1, page.left-1):
                raise RuntimeError('剩余次数变化不符')
        except Exception as error:
            journal.mark_uncertain(token, '送礼未核验：' + type(error).__name__)
            raise
        journal.confirm(token, plan.expected_effect)
        self.given[name] = self.given.get(name, 0) + 1
        return after

    def leave(self):
        self.act(lambda: self.native.send_reward_esc(self.guard), self.home, '送礼后没有回到大世界', seconds=8, tries=2)

    def run(self, people, each, any_gift):
        """返回说明文字。people 个人都送够、当天次数用完或没有更多人时结束。"""
        notes, seen, served = [], [], 0
        for index in range(len(HEADS)):
            name = self.person(index, seen)
            if name is None:
                self.leave()
                notes.append('同谋页这一屏没有更多人')
                break
            seen.append(name)
            page = self.visit(name)
            want = each - (DAILY_LIMIT - page.left)  # 今天手动送过的也算
            empty = not page.cards
            card = choose(page, any_gift)
            if want <= 0:
                served += 1
                notes.append(f'{name}今天已送过')
            elif card is None:
                notes.append(f'{name}没有可送的礼物' if any_gift else f'{name}没有喜欢的礼物')
            else:
                served += 1
                while want > 0 and page.today > 0 and card is not None:
                    page, want = self.give(name, page, card), want - 1
                    card = choose(page, any_gift)
            self.leave()
            if empty:
                notes.append('背包里没有礼物')
            if served >= people or empty or page.today <= 0:
                break
        gifts = '、'.join(f'{name} {count} 件' for name, count in self.given.items())
        return '；'.join(([f'已送{gifts}'] if gifts else []) + notes)


class GiftModule:
    module_id, title, config_key, order = 'gift', '每日送礼', ENABLED, 60
    evidence_level = EvidenceLevel.PC_TEST

    def run(self, task, lease, gateway):
        def result(status, note, home=False):
            count = sum(run.given.values()) if run else 0
            return ModuleResult(self.module_id, status, self.title, self.evidence_level, actions=count,
                                verified_actions=count, returned_home=home, note=note)

        run = None
        lease.assert_valid()
        gateway.journal.assert_clear()
        people, each, any_gift = (task.config.get(key) for key in (PEOPLE, EACH, ANY))
        if (type(people) is not int or not 1 <= people <= 4 or type(each) is not int
                or not 1 <= each <= DAILY_LIMIT or type(any_gift) is not bool):
            return result(ModuleStatus.NOT_AUTHORIZED, '送礼人数或件数设置无效')
        native = task.executor.interaction.foreground_input()
        try:
            run = GiftRun(task, native, lease, gateway)
            note = run.run(people, each, any_gift)
            return result(ModuleStatus.COMPLETED if run.given else ModuleStatus.SKIPPED_NO_WORK, note, True)
        except RuntimeError as error:
            if gateway.journal.has_pending():
                return result(ModuleStatus.UNCERTAIN, '送礼结果不明，已保留待核记录')
            return result(ModuleStatus.FAILED, str(error))
        finally:
            monitors = native.hwnd_window.visible_monitors
            if native in monitors:
                monitors.remove(native)
