"""红藤领取次数为零时，只识别左侧无消耗的跳过或退出，不发送输入。"""
import re

from src.daily_flow.ocr import read_region_words as _read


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
    quantity = ''.join(_read(frame, task, 899, 574, 1026, 628))
    description = ''.join(_read(frame, task, 748, 623, 1176, 669))
    cost = ''.join(_read(frame, task, 1140, 907, 1295, 957))
    right_style = _button_style(frame, 1055)
    preview = re.fullmatch(r'([1-9][0-9]{0,2})/([1-9][0-9]{0,2})', quantity)
    if (left == '跳过' and right == '领取奖励' and right_style == 'light'
            and preview and int(preview[1]) <= int(preview[2])
            and cost == f'消耗:{int(preview[1])*5}'
            and '需要耗费空闲行程领取' in description):
        return 'skip'
    plain_quantity = quantity == '' or bool(re.fullmatch(r'[1-9][0-9]{0,5}', quantity))
    if (left == '退出' and right == '重新挑战' and right_style == 'dark'
            and plain_quantity and not (description or cost)):
        return 'exit'
    return None
