"""红藤领取次数为零时，只识别左侧无消耗的跳过或退出，不发送输入。"""
import re
from unicodedata import normalize

from src.daily_flow.ocr import read_region_words as _read

QUANTITY, DESCRIPTION = (899, 574, 1026, 628), (748, 623, 1176, 669)
# 退出前整块复读的范围：标题下方到底部按钮。避开右上角行程余额、回合数和左下角 UID。
PAGE = (300, 225, 1620, 1030)
HEADING_BOTTOM = 456
LEFT_BUTTON, RIGHT_BUTTON = (547, 959, 866, 1019), (1055, 959, 1374, 1019)
# 右侧按钮正上方只会出现领奖费用（两按钮和三按钮布局），此处有任何文字都不退出。
COST_STRIP = (1055, 891, 1410, 957)
# 「需要耗费空闲行程领取」「消耗」「份」等付费提示和确认弹窗的用字。OCR 可能只读出残句，按单字命中。
PAID_TEXT = re.compile('[消耗费领取空闲行程需份付购扣]|确定|确认|提示|是否')
# 份数的分隔符，或数字与其他字符混在一起（2/15、2|15、3O、消耗缺字后的 :5）。首通数量只会是纯数字。
SHARE_TEXT = re.compile(r'[/\\|:丨]|[0-9][^0-9]|[^0-9][0-9]')
ROUND_TEXT = re.compile(r'回合[0-9]{1,2}/[0-9]{1,2}')


def _button_style(frame, x):
    """核对新录像的底部两按钮金色轮廓及内底，避开文字和鼠标遮挡。"""
    crop = frame[959:1019, x:x+319, :3].astype('int16')
    b, g, r = (crop[:, :, i] for i in range(3))
    gold = (r > 135) & (g > 126) & (b > 90) & (r >= b)
    if (gold[:5].sum() < 150 or gold[-5:].sum() < 150
            or gold[:, :30].sum() < 70 or gold[:, -30:].sum() < 70):
        return None
    fill = frame[972:1005, x+35:x+90, :3].mean()
    if fill < 95:
        return 'dark'
    if fill > 165:
        return 'light'
    return None


def _page_words(frame, task):
    """整块只读一次，返回 (文字, (左, 上, 右, 下))，坐标为整页坐标。不分块，避免把数字切成两半。"""
    x, y, r, b = PAGE
    words = task.ocr(frame=frame[:, :, :3], x=x/1920, y=y/1080, to_x=r/1920, to_y=b/1080, threshold=.75)
    return tuple((''.join(normalize('NFKC', w.name).split()),
                  (int(w.x), int(w.y), int(w.x+w.width)+1, int(w.y+w.height)+1)) for w in words or ())


def _inside(rect, box):
    x, y = (rect[0]+rect[2])/2, (rect[1]+rect[3])/2
    return box[0] <= x < box[2] and box[1] <= y < box[3]


def _whole(box, words):
    """扩大读数框，直到不再切断任何文字。道具位置未知，切断的数字会被读成别的字符。"""
    while True:
        grown = box
        for _, (x, y, r, b) in words:
            if x < grown[2] and r > grown[0] and y < grown[3] and b > grown[1]:
                if x < grown[0] or y < grown[1] or r > grown[2] or b > grown[3]:
                    grown = (min(grown[0], x-8), min(grown[1], y-8), max(grown[2], r+8), max(grown[3], b+8))
        if grown == box:
            return box
        box = grown


def _plain(words):
    """只有首通数量：空、每段都是正整数，或一个数量被分成几段。"""
    return all(re.fullmatch('[1-9][0-9]{0,5}', w) for w in words) or bool(
        re.fullmatch('[1-9][0-9]{0,5}', ''.join(words)))


def _exit_block(frame, task):
    """按钮已确认为「退出」「重新挑战」后，返回仍不能退出的原因；没有付费迹象时返回 None。

    不看道具在哪、有几件、叫什么。首通数量只作为「不是付费份数」的判断，不代表已扣费或已到账。"""
    words = _page_words(frame, task)
    buttons = [''.join(t for t, rect in sorted(words, key=lambda w: w[1][0]) if _inside(rect, box))
               for box in (LEFT_BUTTON, RIGHT_BUTTON)]
    if buttons != ['退出', '重新挑战']:
        return '整页复读未确认两个按钮'
    for text, rect in words:
        if _inside(rect, LEFT_BUTTON) or _inside(rect, RIGHT_BUTTON):
            continue
        if PAID_TEXT.search(text) or '退出' in text or '重新挑战' in text:
            return '付费、确认提示或重复按钮'
        if _inside(rect, COST_STRIP):
            return '领取按钮上方仍有文字'
        if rect[1]+rect[3] >= 2*HEADING_BOTTOM and SHARE_TEXT.search(text) and not ROUND_TEXT.fullmatch(text):
            return '份数或无法确认的数字'
    # 份数和领取说明的固定位置再放大细读一遍。先扩框，避免切断旁边的首通数量。
    for box, reason in ((QUANTITY, '中央数量不是纯数字'), (DESCRIPTION, '领取说明处仍有文字')):
        if not _plain(_read(frame, task, *_whole(box, words))):
            return reason
    return None


def result_action(frame, task):
    """只返回 skip/exit。调用方须确认领取为零并用新帧复核后点击左按钮。"""
    if frame is None or frame.shape[:2] != (1080, 1920):
        return None
    # 避开标题上沿的金色装饰，防止 OCR 在「竞秘成功」前额外读出 D。
    if (_read(frame, task, 880, 175, 1048, 225) not in (('竞秘成功',), ('竞秘胜利',))
            or _read(frame, task, 883, 371, 1040, 456) != ('获得道具',)
            or _button_style(frame, 547) != 'dark'):
        return None
    left = ''.join(_read(frame, task, 620, 958, 785, 1020))
    right = ''.join(_read(frame, task, 1123, 958, 1310, 1020))
    quantity = ''.join(_read(frame, task, *QUANTITY))
    description = ''.join(_read(frame, task, *DESCRIPTION))
    cost = ''.join(_read(frame, task, 1140, 907, 1295, 957))
    right_style = _button_style(frame, 1055)
    preview = re.fullmatch(r'([1-9][0-9]{0,2})/([1-9][0-9]{0,2})', quantity)
    if (left == '跳过' and right == '领取奖励' and right_style == 'light'
            and preview and int(preview[1]) <= int(preview[2])
            and cost == f'消耗:{int(preview[1])*5}'
            and '需要耗费空闲行程领取' in description):
        return 'skip'
    if (left == '退出' and right == '重新挑战' and right_style == 'dark' and not cost
            and _exit_block(frame, task) is None):
        return 'exit'
    return None
