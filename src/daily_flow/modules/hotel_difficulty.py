"""辉煌岁月的五个难度槽。档位与房间数量无关。"""

MODE = '旅馆难度'
OFFSET = 'X（降低档数）'
OPTIONS = ('最低', '最高', '最高-X')
TIERS = ('I', 'II', 'III', 'IV', 'V')
CENTERS = (99, 383, 666, 949, 1232)


def configure(task):
    task.default_config.update({MODE: OPTIONS[0], OFFSET: 1})
    task.config_type[MODE] = {'type': 'drop_down', 'options': list(OPTIONS),
                              'sub_configs': {OPTIONS[2]: [OFFSET]}}
    task.config_type[OFFSET] = {'min': 1, 'max': len(TIERS)-1}
    task.config_description[MODE] = '按本次登记页已解锁的档位选择。最高-X 最低降到难度 I。'


def target(config, highest):
    mode = config.get(MODE, OPTIONS[0])
    if mode == OPTIONS[0]:
        return 'I'
    if highest not in TIERS:
        return None
    if mode == OPTIONS[1]:
        return highest
    offset = config.get(OFFSET, 1)
    if mode == OPTIONS[2] and type(offset) is int and 1 <= offset < len(TIERS):
        return TIERS[max(0, TIERS.index(highest)-offset)]
    return None


def _slot(frame, x):
    # 左侧大号罗马数字独立于鼠标可能遮挡的小字；锁定档有暗徽章与锁身、锁梁。
    badge = frame[940:994, x-26:x+26, :3].min(axis=2)
    name = frame[969:996, x+28:x+115, :3].min(axis=2)
    if (badge > 170).sum() >= 165 and (name > 155).sum() >= 160:
        # 选中态沿底边有蓝白光带和下溢的蓝光。避开上方移动的粒子与场景亮部。
        stripe = frame[1001:1009, x-25:x+139, 0]
        glow = frame[1009:1017, x-25:x+125, 0]
        if (stripe > 150).sum() >= 65 and glow.mean() >= 54:
            return 'selected'
        if (stripe > 150).sum() < 55 and glow.mean() < 51:
            return 'open'
        return None
    # 层级按钮点完后光标会停在第五档徽章下半部，锁标本身仍须完整。
    if (badge[:34] > 125).sum() > 30 or (name > 185).sum() > 40:
        return None
    lock = frame[958:989, x+57:x+86, :3].min(axis=2)
    bright = lock > 60
    if (100 <= bright.sum() <= 340 and bright[:12].sum() >= 20
            and bright[12:, :8].sum() >= 16 and bright[12:, -8:].sum() >= 16
            and bright[12:23, 8:21].sum() < 60):
        return 'locked'
    return None


def read_slots(frame):
    """仅接受连续解锁、唯一选中的布局。漏读不能当作锁定来推算最高档。"""
    states = [_slot(frame, x) for x in CENTERS]
    if None in states or states.count('selected') != 1:
        return None
    count = len(states) - states.count('locked')
    if 'locked' in states[:count]:
        return None
    return TIERS[states.index('selected')], TIERS[count-1]


def two_bars(bright):
    """按每列亮点数找两条竖线，周围和中间都要干净。"""
    import numpy as np
    columns = np.flatnonzero(bright >= 11)
    if not len(columns):
        return False
    bars = np.split(columns, np.flatnonzero(np.diff(columns) > 1)+1)
    clear = np.ones(len(bright), bool)
    for bar in bars:
        clear[max(0, bar[0]-1):bar[-1]+2] = False
    return bool(len(bars) == 2 and max(map(len, bars)) <= 4 and (bright[clear] < 5).all()
                and 5 <= bars[1].mean()-bars[0].mean() <= 9)


def title_matches(frame, text, selected):
    if text != '难度' + selected:
        return False
    if selected in ('I', 'II', 'III'):
        # OCR 偶尔把 III 截成 II 或 I。核对标题中各条竖线及紧随其后的空白。
        ink = frame[142:168, 1487:1524, :3].min(axis=2) > 105
        bars = [ink[:, i:i+9].sum(axis=0).max() >= 10 for i in (0, 9, 18, 27)]
        return bars == [i < len(selected) for i in range(4)]
    return True
