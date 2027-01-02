"""主菜单里的声望和成就奖励。只看履迹当前页和成就总览。"""
import re

from src.daily import Word, words_from_boxes
from src.daily_flow.modules.pc_ui import page
from src.daily_flow.modules.reward_cycle import RewardModule
from src.daily_flow.modules.reward_cycle import FlowError
from src.daily_flow.modules.reward_types import UNKNOWN, UNREAD
from src.daily_flow.modules.reward_ui import ESC, HOME, MENU, Snapshot, Target

SECOND = 'menu_second'
REPUTATION = 'reward_reputation'
ACHIEVEMENT = 'reward_achievement'
# 只翻页或选级的动作：点的时候在哪一页、点哪里。都不在领取按钮上。
TURNS = {'reputation': {(MENU, 'rep_entry'), (REPUTATION, 'rep_level'), (SECOND, 'menu_back')},
         'achievement': {(MENU, 'menu_arrow'), (SECOND, 'achievement_entry'), (SECOND, 'menu_back')}}
# 记录写盘时的字段和次序，见 ActionJournal.begin。
FIELDS = ('token', 'module_id', 'action_id', 'target_key', 'expected_page', 'expected_effect', 'created_at', 'uncertain')
CLAIM_ALL = '全部领取', '一键领取'  # 成就总览右下角，12 月 26 日的客户端写「全部领取」
CONFLICT = Snapshot(payload=('成就', '冲突'))


class MenuReader:
    def __init__(self, mode):
        self.mode = mode
        self.achievement_point = None

    @staticmethod
    def overlay_title(frame, task):
        # 一键日常一打开就会载入本模块，识图库等真要读字时再取。
        from src.daily_flow.ocr import region_is
        return region_is(frame, task, (874, 182, 1046, 284), '获得道具')

    def __call__(self, frame, task, hit, home, menu, label):
        if self.mode not in TURNS:
            # 待核退页时下一项也可能没有翻页逻辑。首页仍由它自己的入口识别。
            return read_menu(frame, task, hit, self.mode, bool(label)) if menu and not home else None
        title = hit('rep_title' if self.mode == 'reputation' else 'achievement_title', 94, 37, 183, 96)
        if title:
            if home or menu or label or frame[51:81, 108:162, :3].max() < 200:
                return CONFLICT if self.achievement_point else Snapshot()
            if self.mode == 'reputation':
                result = read_reputation(frame, task, hit)
                return Snapshot(UNREAD, payload=('履迹',)) if result.page == UNKNOWN else result
            result = read_achievement(frame, task, hit)
            if result.page == UNKNOWN:
                # 保留明确的冲突，只有空读数可以在领取前重新取帧。
                return result if self.achievement_point else Snapshot(UNREAD, payload=('成就',))
            if target := result.target('achievement_claim'):
                self.achievement_point = target.point
            elif self.achievement_point and result.payload in (('gone',), ('grey',), ('成就', '漏字')):
                # 原位仍亮只允许重新读字，不能给出点击目标，也不能当作按钮消失。
                if button_state(frame, *self.achievement_point) == 'ready':
                    return CONFLICT if result.payload == ('grey',) else Snapshot(UNREAD, payload=('成就',))
            return result
        if menu and not home:
            return read_menu(frame, task, hit, self.mode, bool(label))


def _words(frame, task):
    boxes = task.ocr(frame=frame[:, :, :3], threshold=.75, log=False, screenshot=False)
    return tuple(words_from_boxes(boxes, frame.shape[1], frame.shape[0]))


def _level(frame, task):
    words = _words(frame, task)
    if len(words) == 1 and re.fullmatch('[1-9][0-9]{0,2}', words[0].text):
        return int(words[0].text)


def _selected(frame, task):
    """选中的等级，大号细字。「40」在原图上常常一个字都找不到，再把彩色横条压暗、缩小一半读一次。"""
    import cv2
    if level := _level(frame[552:655, 1734:1864], task):
        return level
    grey = cv2.convertScaleAbs(cv2.subtract(frame[540:670, 1715:1885, :3].min(-1), 40), alpha=2.2)
    grey = cv2.resize(grey, None, fx=.5, fy=.5, interpolation=cv2.INTER_AREA)
    return _level(cv2.cvtColor(grey, cv2.COLOR_GRAY2BGR), task)


def _menu_level(crop, task):
    # 声望数字是亮白色，背后转动的金色纹样会让 OCR 偶尔把 43 读成 843。
    # 只压暗主菜单的底纹，保留数字的灰度边缘。履迹页使用原图。
    import cv2
    gray = cv2.cvtColor(crop, cv2.COLOR_BGR2GRAY)
    digits = cv2.convertScaleAbs(cv2.subtract(gray, 110), alpha=2)
    return _level(cv2.cvtColor(digits, cv2.COLOR_GRAY2BGR), task)


def _arrow(hit, **side):
    """主菜单左右两侧的翻页箭头。那一页有新内容时，右上角的「新」字盖住箭头上面三分之一，就只比露出来的部分，门槛不变。"""
    place = 'menu_arrow', 214, 490, 268, 544
    return hit(*place, threshold=.85, **side) or hit(*place, threshold=.85, below=10, **side)


def read_menu(frame, task, hit, mode, first):
    back = _arrow(hit)
    entry = hit('achievement_entry', 1420, 398, 1514, 510, threshold=.85)
    if back or entry:
        if first or not (back and entry):
            return Snapshot()
        return page(SECOND, (Target('menu_back', back), Target('achievement_entry', entry)))
    if not first:
        return Snapshot()
    if mode not in TURNS:
        return None
    if mode == 'reputation':
        # 国际服 4K 切到 1080p 后文字略大。只重试静态标签，保留原门槛和等级核对。
        reputation = 'rep_entry', 914, 251, 1006, 300
        if hit(*reputation, threshold=.85) or hit(*reputation, threshold=.85, scale=1.025):
            level = _menu_level(frame[168:257, 880:1040], task)
            if level:
                return page(MENU, (Target('rep_entry', (960, 210)),), (level,))
    else:
        # 第二页的左箭头与首页右箭头方向相反。只比较箭头，不带右上角红点。
        arrow = _arrow(hit, mirror=True)
        if arrow:
            return page(MENU, (Target('menu_arrow', (1919-arrow[0], arrow[1])),))
    return page(MENU)


def button_state(frame, x, y):
    """只认字两侧都亮的底色。两侧都暗且接近灰色才算灰按钮。"""
    if not (80 <= x < 1840 and 14 <= y < 1066):
        return 'unknown'
    sides = [frame[y-10:y+10, a:a+16, :3].mean(axis=(0, 1)) for a in (x-76, x+60)]
    if all(color.mean() > 160 for color in sides):
        return 'ready'
    if all(color.mean() < 92 and color.max()-color.min() < 25 for color in sides):
        return 'grey'
    return 'unknown'


def _claim_words(frame, task, x, y):
    crop = frame[max(0, y-30):y+30, max(0, x-160):x+160]
    words = _words(crop, task)
    # 画面已归一到 1920×1080。保留整块查价格，只排除距中心约 110 像素的菱形误读。
    if crop.shape[:2] != (60, 320) or not any(
            w.text in ('领取', *CLAIM_ALL) and abs(w.x*320-160) <= 8 for w in words):
        return words
    return tuple(w for w in words if not (
        w.text == '1' and 102 <= abs(w.x*320-160) <= 118 and abs(w.y*60-30) <= 8))


def read_reputation(frame, task, hit, wanted=None):
    from src.daily_flow.ocr import region_is
    current = (89, 133, 260, 183)
    if not hit('rep_current', *current) and not region_is(frame, task, current, '当前声望等级'):
        return Snapshot()
    level = _level(frame[177:249, 103:206], task)
    selected = _selected(frame, task)
    if level and not selected and _level(frame[670:726, 1765:1836], task) == level:
        # 列表里夹着危情等级升级的徽章，刚升过级时打开就停在它上面，没有大号数字和「已领取」。当前等级在它下面一行。
        return page(REPUTATION, (Target('rep_level', (1798, 698)),), ('badge', level, None, level))
    words = _claim_words(frame, task, 1540, 990)
    if level and selected and not words:
        state = button_state(frame, 1540, 990)
        if state == 'grey':
            return Snapshot(UNREAD, payload=('履迹', '漏字', level, selected))
        if state == 'ready':
            return Snapshot(UNREAD, payload=('履迹', '按钮漏字', level, selected))
    if not level or not selected or len(words) != 1:
        return Snapshot()
    word = words[0]
    if not (.38 <= word.x <= .62 and .2 <= word.y <= .8):
        return Snapshot()
    label = word.text
    targets = []
    if label == '未达到该等级' and selected > level:
        return page(REPUTATION, payload=('locked', level, selected))
    if selected > level:
        # 声望过了 40 级，打开履迹时右侧列表停在最上面，大号数字的位置读到的是 80。右下角仍是当前等级的奖励。
        # 要看到列表从这一级往下连着三级，才按当前等级算。
        if tuple(_level(frame[y-28:y+28, 1765:1836], task) for y in (636, 696, 756)) != (selected, selected-1, selected-2):
            return Snapshot()
        selected = level
    if label == '已领取' and button_state(frame, 1540, 990) == 'grey':
        state = 'done'
    elif label in ('领取', '一键领取') and button_state(frame, 1540, 990) == 'ready':
        state = 'ready'
        targets.append(Target('rep_claim', (1540, 990)))
    else:
        return Snapshot()

    # 普通流程会跳过已打勾的行。核对低等级时只认同一行的数字和勾。
    rows = (698, 758, 818, 878)
    if wanted and wanted < selected:
        hits = [y for y in rows if _level(frame[y-28:y+28, 1765:1836], task) == wanted]
        if len(hits) != 1:
            return Snapshot()
        y = hits[0]
        if hit('rep_tick', 1734, y-17, 1770, y+17):
            return page(REPUTATION, payload=('tick', level, selected, wanted))
        return page(REPUTATION, (Target('rep_level', (1798, y)),), (state, level, selected, wanted))

    # 较低的等级从选中行下方开始。只选最近的一行，切换后按新画面重新读。
    next_level = None
    for y in rows:
        if hit('rep_tick', 1734, y-17, 1770, y+17):
            continue
        number = _level(frame[y-28:y+28, 1765:1836], task)
        if number and number < selected:
            targets.append(Target('rep_level', (1798, y)))
            next_level = number
            break
    return page(REPUTATION, tuple(targets), (state, level, selected, next_level))


def _achievement_words(frame, task):
    # 整页缩小认字容易漏掉「一」。分区留出按钮宽度，交界处按文字中心只收一次。
    for x, y in ((0, 440), (760, 440), (760, 0)):
        for word in _words(frame[y:y+640, x:x+1160], task):
            cx, cy = x+word.x*1160, y+word.y*640
            if (cx >= 960) == bool(x) and (cy >= 540) == bool(y):
                yield Word(word.text, cx/1920, cy/1080)


def read_achievement(frame, task, hit):
    total = 'achievement_total', 102, 920, 249, 986
    if not (hit(*total) or hit(*total, scale=1.025)):
        return Snapshot()
    words = tuple(_achievement_words(frame, task))
    if any(any(key in w.text for key in ('商城', '破幕', '购买', '消耗', '确认', '取消', '获得道具')) for w in words):
        return CONFLICT
    buttons = [w for w in words if '领取' in w.text]
    has_total = any(w.text == '达成总数' and w.x < .15 and w.y > .8 for w in words)
    if not has_total:
        # 整页 OCR 漏字时单独核对左下角。不能仅凭标题和图标交付领取目标。
        from src.daily_flow.ocr import region_is
        has_total = region_is(frame, task, (116, 928, 228, 981), '达成总数')
    if not buttons:
        return page(ACHIEVEMENT, payload=('gone',)) if has_total else Snapshot(UNREAD, payload=('成就', '漏字'))
    if len(buttons) != 1 or buttons[0].text not in CLAIM_ALL:
        return CONFLICT
    button = buttons[0]
    x, y = round(button.x*1920), round(button.y*1080)
    if any(w is not button and abs(w.x*1920-x) < 170 and abs(w.y*1080-y) < 40 for w in words):
        return CONFLICT
    state = button_state(frame, x, y)
    if state == 'grey' and has_total:
        return page(ACHIEVEMENT, payload=('grey',))
    if state == 'ready':
        # 再单独看按钮，防止总览缩小识别时漏读旁边的小字或价格。
        local = _claim_words(frame, task, x, y)
        if local and (len(local) != 1 or local[0].text != button.text):
            return CONFLICT
        if not has_total or not local:
            return Snapshot(UNREAD, payload=('成就', '按钮漏字', (x, y)))
        return page(ACHIEVEMENT, (Target('achievement_claim', (x, y)),), ('ready',))
    return CONFLICT


class MenuReward(RewardModule):
    jitter_retries = 2
    menu_pages = resume_pages = {SECOND}
    page_reader = MenuReader

    @staticmethod
    def empty_gap(previous, view):
        if view.page != UNREAD or view.targets or any(t.key != ESC for t in previous.targets):
            return False
        if previous.page == ACHIEVEMENT and previous.payload in (('gone',), ('grey',)):
            return view.payload == ('成就', '漏字')
        return (previous.page == REPUTATION and previous.payload[:1] in (('done',), ('locked',))
                and view.payload == ('履迹', '漏字', *previous.payload[1:3]))

    @staticmethod
    def claim_gap(previous: Snapshot, view: Snapshot) -> bool:
        """只允许只读复核。成就可短暂丢失整帧，不能跨过弹窗、目标变化或冲突。"""
        if view.page == UNKNOWN:
            return (previous.page == ACHIEVEMENT and previous.target('achievement_claim') is not None
                    and not view.targets and not view.payload)
        if view.page != UNREAD or view.targets:
            return False
        if previous.page == ACHIEVEMENT:
            target = previous.target('achievement_claim')
            return target is not None and view.payload in (('成就',), ('成就', '按钮漏字', target.point))
        return (previous.page == REPUTATION and previous.target('rep_claim') is not None
                and view.payload == ('履迹', '按钮漏字', *previous.payload[1:3]))

    @property
    def turns(self):
        return TURNS[self.mode]

    def collect(self, current, counts, goto, move, claim, leave=None):
        if current.page == HOME:
            current = goto(current, ESC, {MENU, SECOND})
        partial = False
        if self.mode == 'achievement':
            if current.page == MENU:
                current = move(current, 'menu_arrow', lambda v: v.page == SECOND)
            current = move(current, 'achievement_entry', lambda v: v.page == ACHIEVEMENT)

            def done(view):
                return (view.page == ACHIEVEMENT and view.payload in (('gone',), ('grey',))
                        and not view.target('achievement_claim'))

            if current.payload == ('ready',):
                current = claim(current, 'achievement_claim', done, require_overlay=True)
            elif not done(current):
                raise FlowError('未确认成就领取状态')
            note = '成就奖励已领取' if counts.verified else '没有可领的成就奖励'
        else:
            if current.page == SECOND:
                current = move(current, 'menu_back', lambda v: v.page == MENU)
            if not current.target('rep_entry'):
                raise FlowError('菜单入口未匹配，未点击')
            level, = current.payload
            wanted = level

            def selected(view):
                return (view.page == REPUTATION and view.payload[1:3] == (level, wanted)
                        and view.payload[0] in ('ready', 'done'))

            def opened(view):
                # 打开履迹时可能停在「未达到该等级」或升级徽章。只确认翻页，不能作为选级或领取回执。
                return selected(view) or (view.page == REPUTATION
                                          and view.payload[:2] in (('locked', level), ('badge', level)))

            current = move(current, 'rep_entry', opened)
            if current.payload[0] == 'badge':
                current = move(current, 'rep_level', selected)
            while True:
                if current.payload[0] == 'ready':
                    current = claim(current, 'rep_claim', lambda v: selected(v) and v.payload[0] == 'done'
                                    and not v.target('rep_claim'), require_overlay=True)
                if not current.target('rep_level'):
                    break
                if counts.verified >= 10:
                    partial = True
                    break
                lower = current.payload[3]
                if not lower or lower >= wanted:
                    raise FlowError('未确认声望等级或领取状态')
                wanted = lower
                current = move(current, 'rep_level', selected)
            note = f'声望奖励已领取 {counts.verified} 次' if counts.verified else '没有可领的声望奖励'
            if partial:
                note = '已领满本轮 10 次，还有声望等级未检查'
        if leave is not None:
            current, pressed = leave(current, {HOME, MENU, SECOND})
            if pressed:
                note = f'{note}，Esc 后未及时切页，补按 {pressed} 次后返回'
        else:
            current = goto(current, ESC, {HOME, MENU, SECOND})
        if current.page == SECOND:
            current = move(current, 'menu_back', lambda v: v.page == MENU)
        return current, note, partial


class ReputationModule(MenuReward):
    module_id = mode = 'reputation'
    title = config_key = '声望奖励'
    exit_title = '履迹'
    order = 31

class AchievementModule(MenuReward):
    # 实机每帧最多约 3.5 秒。漏读帧、连续两帧确认和按下前的新帧共用一次时限。
    claim_timeout = 16.0
    module_id = mode = 'achievement'
    title = config_key = '成就奖励'
    exit_title = '成就'
    order = 32
