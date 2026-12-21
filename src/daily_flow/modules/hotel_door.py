"""旅馆选门只读导航；只靠近已确认的房门，不触发钩索、购买或事件选项。"""
import re
from math import isfinite
from time import monotonic
from unicodedata import normalize

from src.daily_flow.ocr import read_region_words as _read

TURN_CENTER_PX = 36
_HARD = re.compile(r'辉煌岁月层级难度(III|II|IV|V)(?![IV])')
_EASY = '辉煌岁月层级难度I'
OBJECTIVE_START_BATTLE = '与目标交互后开启战斗'
OBJECTIVE_CHOOSE_DOOR = '选择一扇门进入下一房间'
OBJECTIVE_RANDOM_EVENT = '与目标交互后进行随机事件'
OBJECTIVE_CHECKOUT = '交互后结算本局'


def parse_progress(words):
    """Read exactly one consistent hotel counter; enemy objectives are not counters."""
    if '辉煌岁月层级' not in ''.join(words):
        return None
    # 原生 OCR 可能先返回数值，也可能先返回「进度」。不把远处的目标计数配给它。
    values = set()
    for i, word in enumerate(words):
        match = re.fullmatch(r'(?:进度)?([1-9][0-9]*)/([1-9][0-9]*)', word)
        if not match:
            continue
        if not word.startswith('进度') and '进度' not in words[max(i-1, 0):i+2]:
            return None
        values.add(tuple(map(int, match.groups())))
    if len(values) != 1:
        return None
    current, total = values.pop()
    return (current, total) if current <= total else None


def single_tier_bar(frame):
    import numpy as np
    band = frame[248:265, 241:288, :3]
    # 半透明 HUD 后的亮柱会产生竖线。保留浅金色字形及白色高光。
    bright = ((band.min(axis=2) > 145) & (band[:,:,1] >= 205)).sum(axis=0)
    columns = np.flatnonzero(bright >= 11)
    return bool(1 <= len(columns) <= 5 and columns[-1]-columns[0] < 5
                and 249 <= 241+columns.mean() <= 255 and (bright[19:] < 5).all())


def room_evidence(frame, task):
    if frame is None or frame.shape[:2] != (1080, 1920):
        return None, None
    words = _read(frame, task, 30, 108, 395, 281)
    progress = parse_progress(words)
    if progress is None:
        # 背景亮线可使宽裁区丢失分子。只补缺失值，不覆盖冲突的完整计数。
        text = ''.join(words)
        if ('辉煌岁月层级' not in text or '进度' not in text or text.count('/') > 1
                or any(re.search(r'\d+/\d+', word) for word in words)):
            return None, None
        detail = _read(frame, task, 38,108,329,278)
        progress = parse_progress(detail)
        if not progress:
            return None, None
        counter = _read(frame, task, 40,110,162,217)
        expected = f'{progress[0]}/{progress[1]}'
        if sorted(counter) != sorted(('进度',expected)) and tuple(counter) != ('进度'+expected,):
            return None, None
        for word in words:
            if '/' in word:
                left,right = word.removeprefix('进度').split('/')
                if (left and left!=str(progress[0])) or (right and right!=str(progress[1])):
                    return None, None
        if hard := _HARD.search(''.join(detail)):
            return progress, hard[1]

    # 强制保留明确的高难度；不能因后面有其他文字而降为局部残缺读数 I。
    wide = ''.join(words)
    if hard := _HARD.search(wide):
        return progress, hard[1]
    line = ''.join(_read(frame, task, 28, 235, 410, 280))
    if hard := _HARD.search(line):
        return progress, hard[1]
    # 靠近门时两处宽裁区都可能只读到「难度」。窄裁区仅用于拦截，不能授权。
    tight = ''.join(_read(frame, task, 30, 240, 290, 275))
    if hard := _HARD.fullmatch(tight):
        return progress, hard[1]
    # 720p 时 OCR 经常漏掉孤立的 I。两处完整标题加独立竖线及两侧空白复核。
    easy_reads = (_EASY, _EASY[:-1], _EASY[:-1]+'1', _EASY[:-1]+'|', _EASY[:-1]+'「', _EASY[:-1]+'!')
    if (line in easy_reads and tight in easy_reads
            and wide.endswith(easy_reads) and single_tier_bar(frame)):
        return progress, 'I'
    # I 可能是 III 的残缺读数。只有两处明确为 I 且大块读数无冲突才允许接手。
    if line == _EASY and (wide.endswith(_EASY) or (
            wide.endswith(('辉煌岁月层级', '辉煌岁月层级难度'))
            and ''.join(_read(frame, task, 50, 238, 370, 276)) == _EASY)):
        return progress, 'I'
    return progress, None


def read_progress(frame, task):
    return room_evidence(frame, task)[0]


def room_prompt(frame, task, *, progress=None):
    """Require the current frame's hotel counter and explicit next-room prompt."""
    if frame is None or frame.shape[:2] != (1080, 1920):
        return False
    prompt = OBJECTIVE_CHOOSE_DOOR
    words = _read(frame, task, 20, 280, 510, 335)
    if ''.join(words) != prompt:
        # 门名或浮动的 F 钩索会落进宽裁区。用任务栏本身独立复核，
        # 不把钩索当门标，也不允许单凭钩索开始扫视。
        if prompt not in ''.join(words) and not any(w in _DOOR_NAMES for w in words):
            return False
        if ''.join(_read(frame, task, 65, 284, 340, 332)) != prompt:
            return False
    progress = progress or read_progress(frame, task)
    return bool(progress and progress[0] < progress[1])


def read_room_objective(frame, task, *, progress=None):
    """读取当前房间左侧任务提示，区分开启战斗、选门、随机事件与退房结算。"""
    if room_prompt(frame, task, progress=progress):
        return OBJECTIVE_CHOOSE_DOOR
    if frame is None or getattr(frame, 'shape', ())[:2] != (1080, 1920):
        return None
    text = ''.join(_read(frame, task, 72, 287, 365, 328))
    if text in (OBJECTIVE_START_BATTLE, OBJECTIVE_RANDOM_EVENT, OBJECTIVE_CHECKOUT):
        return text
    return None


def _hourglass_below(frame, x, y, *, min_area=420):
    """核验「战斗」图标正下方是否存在蓝色发光沙漏，避免把开启战斗目标误判为战斗门。"""
    import cv2
    import numpy as np
    if frame is None or getattr(frame, 'shape', ())[:2] != (1080, 1920):
        return False
    top = max(0, y + 24)
    bottom = min(980, y + 520)
    left = max(0, x - 140)
    right = min(1920, x + 140)
    if bottom - top < 50 or right - left < 40:
        return False
    b, g, r = cv2.split(frame[top:bottom, left:right, :3].astype(np.int16))
    ice = ((b > 150) & (g > 130) & (b - r > 18) & (b >= g - 4)).astype('uint8')
    closed = cv2.morphologyEx(ice, cv2.MORPH_CLOSE, np.ones((11, 11), np.uint8))
    for u, v, w, h, area in cv2.connectedComponentsWithStats(closed)[2][1:]:
        u, v, w, h, area = map(int, (u, v, w, h, area))
        cx = left + u + w // 2
        if (area >= min_area and 20 <= w <= 260 and 45 <= h <= 420
                and h >= 1.05 * w and abs(cx - x) <= max(65, w)):
            return True
    return False


def _battle_marker(frame, x, y):
    # 录像中“战斗”正上方为浅色双剑和红色中心。文字和图标须同时存在。
    patch = frame[max(0,y-55):y-5, x-30:x+30, :3].astype('int16')
    b, g, r = (patch[:, :, i] for i in range(3))
    pale = (patch.min(axis=2) > 155) & (patch.max(axis=2)-patch.min(axis=2) < 70)
    # 排除金色门框和暖色墙面；图标中心偏紫红。
    red = (r > g+15) & (r > b+15) & (r > 100) & (b >= g-4)
    return pale.sum() >= 50 and red.sum() >= 25


def _supply_marker(frame, x, y):
    # 第三房出口的蓝色天平旁有紫色菱形。房内商人也叫补给商店，但无此门标。
    patch = frame[max(0,y-52):y-3,x-22:x+22,:3].astype('int16')
    b,g,r = (patch[:,:,i] for i in range(3))
    icon = (b > 110) & (b > r+28) & (b > g+10)
    if icon.sum() < 60 or (patch.min(axis=2)>155).sum() < 65:
        return False
    if y < 55:
        return _lit_portal(frame,x) is not None
    # 钩索菱形与天平在不同深度，经过仓库中心时会换侧。
    for start in (x+32,x-85):
        side = frame[y-54:y+6,start:start+53,:3].astype('int16')
        b,g,r = (side[:,:,i] for i in range(3))
        purple = (b > 85) & (b > g+24) & (r > g+8)
        if purple.sum() >= 35:
            return True
    # 钩索离屏后仍有天平和门槛。要求光带正对门名，中间为暗门洞，
    # 光带下方仍有暗边，避免把灯和仓库地板当成入口。
    import cv2
    import numpy as np
    area = frame[y+35:965,x-155:x+155,:3]
    b,g,r = cv2.split(area)
    gold = ((r>145)&(g>110)&(cv2.subtract(r,b)>50)&(cv2.subtract(g,b)>20)).astype('uint8')
    bars = cv2.morphologyEx(gold,cv2.MORPH_OPEN,np.ones((1,12),np.uint8))
    for u,v,w,h,n in cv2.connectedComponentsWithStats(bars)[2][1:]:
        u,v,w,h,n = map(int,(u,v,w,h,n))
        if (38 <= w <= 290 and 3 <= h <= .36*w and n >= 2*w
                and abs(u+w//2-155) <= max(22,.32*w) and 1.35*w <= v <= 4*w
                and v+h+15 < len(g) and (g[v-w:v-5,u:u+w]<90).mean()>.60
                and (g[v+h+5:v+h+15,u:u+w]<105).mean()>.55):
            return True
    return False


def _lit_portal(frame, x):
    """已知入口中轴附近，复核暗门扇两侧的灯、上沿亮度突变和脚下光雾。"""
    import cv2
    import numpy as np
    if not 480 <= x <= 1440:
        return None
    b,g,r = cv2.split(frame[:960,x-460:x+460,:3])
    gold = (r>135)&(g>100)&(cv2.subtract(r,b)>38)&(cv2.subtract(g,b)>15)
    if min(gold[95:390,:290].sum(),gold[95:390,630:].sum()) < 350:
        return None
    # 两盏壁灯同高且跨在门两侧。灯距随接近而增大，可估计门心和距离。
    lights = ((r[:420]>204)&(g[:420]>160)&(b[:420]>80)&(r[:420]>b[:420])).astype('uint8')
    lamps = [(int(u+w//2),int(v+h//2)) for u,v,w,h,n in cv2.connectedComponentsWithStats(lights)[2][1:]
             if 16 <= w <= 85 and 9 <= h <= 65 and n >= 145]
    pairs = [((l+rgt)//2,(y+z)//2,rgt-l) for l,y in lamps for rgt,z in lamps
             if 440<=rgt-l<=900 and abs(y-z)<=42 and abs((l+rgt)//2-460)<=80]
    if len(pairs)>1 and all(abs(px-pairs[0][0])<=22 and abs(py-pairs[0][1])<=40
                            for px,py,_ in pairs):
        pairs = [min(pairs,key=lambda p:p[1])]
    if len(pairs)==1:
        cx,cy,span = pairs[0]
        floor = gold[max(460,cy+int(.45*span)):940,cx-115:cx+115]
        dark = g[cy+60:cy+170,cx-40:cx+40]
        if (floor.sum(axis=1)>35).sum()>=12 and (dark<85).mean()>.65:
            return x+cx-460,cy,round(span/3)
    line = g[:450,415:520].mean(axis=1)
    rise = line[125:330]-line[113:318]
    top = int(rise.argmax())+125
    if rise.max()<22 or line[top:top+8].mean()<58 or line[top+50:top+110].mean()>60:
        return None
    rows = np.flatnonzero(gold[515:940,375:590].sum(axis=1)>38)
    if len(rows)<15 or rows[0]+515-top < 300:
        return None
    return x,top,210


def _gold_openings(frame, left, top, right, bottom, min_width, max_width):
    """双开门的门板可能遮住木框。核对金色上沿、暗门洞和同轴的底部光雾。"""
    import cv2
    import numpy as np
    area = frame[top:bottom, left:right, :3]
    if area.size == 0:
        return
    b,g,r = cv2.split(area)
    gold = ((r > 135) & (g > 100) & (cv2.subtract(r,b) > 38)
            & (cv2.subtract(g,b) > 15)).astype('uint8')
    joined = cv2.morphologyEx(gold, cv2.MORPH_CLOSE, np.ones((3, 9), np.uint8))
    _, _, stats, _ = cv2.connectedComponentsWithStats(joined, connectivity=8)
    for x,y,w,h,_ in stats[1:]:
        x,y,w,h = map(int,(x,y,w,h))
        if not min_width <= w <= max_width or not 2 <= h <= .45*w:
            continue
        if gold[y:y+h,x:x+w].any(axis=0).mean() < .70:
            continue
        lo,hi = x+w//6, x+w-w//6
        # 顶沿下方两侧都要有暗部，避免单个角色或灯柱误识别。
        mid = g[y+h:y+h+int(.7*w),lo:hi]
        if len(mid) < .6*w or any((p < 85).mean() < .65 for p in np.array_split(mid, 2, axis=1)):
            continue
        floor = gold[y+int(1.25*w):y+int(3.3*w),lo:hi]
        if len(floor) < 3 or (floor.mean(axis=1) > .34).sum() < max(3, w//30):
            continue
        yield left+x+w//2, top+y, w


def _curtain_under_label(frame, x, y):
    """仓库出口没有连续亮顶沿。核对门底横光带及上方分布在不同高度的光纹。"""
    import cv2
    import numpy as np
    area = frame[y+18:min(950,y+510), x-145:x+145,:3]
    if not area.size:
        return False
    b,g,r = cv2.split(area)
    mask = ((r>145) & (g>110) & (cv2.subtract(r,b)>50) & (cv2.subtract(g,b)>20)).astype('uint8')
    # 红毯延伸到门内时仅门底发光。核对同轴光带、其上暗芯和左右立柱。
    for u,v,w,h,n in cv2.connectedComponentsWithStats(mask)[2][1:]:
        u,v,w,h,n = map(int,(u,v,w,h,n))
        cx = u+w//2
        if not (60<=w<=205 and 8<=h<=.35*w and n>=5*w and 1.8*w<=v<=3.6*w
                and abs(cx-145)<=w*.26 and cx-w//2>=12 and cx+w//2+12<290):
            continue
        core = g[v-int(1.5*w):v-w//4,cx-w//4:cx+w//4]
        if (core<90).mean()>.75 and all((g[v-w:v,k:k+10]<75).mean()>.8
                                       for k in (u-12,u+w+2)):
            return True
    # 单侧门板遮住入口时，光幕上下沿和竖边连成一块，核对两端亮带与暗芯。
    glow = ((r>135)&(g>100)&(cv2.subtract(r,b)>38)&(cv2.subtract(g,b)>15)).astype('uint8')
    for u,v,w,h,n in cv2.connectedComponentsWithStats(glow)[2][1:]:
        u,v,w,h,n = map(int,(u,v,w,h,n))
        if not (38 <= w <= 245 and 1.55*w <= h <= 3.8*w and v <= 95
                and abs(u+w//2-145) <= max(24,w*.35) and n >= w*6):
            continue
        strip = glow[v:v+h,u:u+w]
        core = g[v+h//4:v+3*h//4,u+w//5:u+4*w//5]
        if ((core<85).mean()>.70 and all((part.sum(1)>.45*w).sum()>=3
                for part in (strip[:h//5],strip[-h//5:]))):
            return True
    # 仓库远门常有左右两盏灯，门底横带与两边灯分开，门内是暗底多段金纹。
    if 250 <= y <= 310:
        fog = frame[y+18:y+210,x-110:x+110,:3]
        bb,gg,rr = cv2.split(fog)
        warm = ((rr>135)&(gg>100)&(cv2.subtract(rr,bb)>38)&(cv2.subtract(gg,bb)>15)).astype('uint8')
        bars = cv2.morphologyEx(warm,cv2.MORPH_OPEN,np.ones((1,10),np.uint8))
        for u,v,w,h,n in cv2.connectedComponentsWithStats(bars)[2][1:]:
            u,v,w,h,n = map(int,(u,v,w,h,n))
            if not (35 <= w <= 85 and 2 <= h <= 12 and n >= 2*w
                    and 95 <= v <= 165 and abs(u+w//2-110) <= 22):
                continue
            marks = warm[v-80:v-5,u:u+w]
            if (all(.003 <= part.mean() < .35 for part in np.array_split(marks,3))
                    and (gg[v-80:v-5,u:u+w]<90).mean()>.55
                    and warm[v-95:v-45,10:70].sum()>40 and warm[v-95:v-45,155:215].sum()>40):
                return True
    lines = cv2.morphologyEx(mask, cv2.MORPH_OPEN, np.ones((1,15),np.uint8))
    for u,v,w,h,n in cv2.connectedComponentsWithStats(lines)[2][1:]:
        u,v,w,h,n = map(int,(u,v,w,h,n))
        if not (40 <= w <= 185 and 3 <= h <= .24*w and n >= w*2
                and abs(u+w//2-145) <= max(18,w*.28) and 1.4*w <= v <= 4*w):
            continue
        top = max(0, v-round(w*1.8))
        marks = mask[top:v-5,u:u+w]
        if (all(.012 <= part.mean() <= .4 for part in np.array_split(marks,3))
                and (g[top:v-5,u:u+w] < 95).mean() > .50):
            return True
    return False


def _opening_under_label(frame, x, y):
    return any(abs(cx-x) <= max(22, width//4) and cy-y <= 160
               for cx,cy,width in _gold_openings(frame, x-175, y+16, x+175, 1030, 40, 305))


_DOOR_NAMES = {'战斗':'战斗门', '精英战斗':'精英门', '菁英战斗':'精英门',
               '首领战斗':'首领门', '补给商店':'补给门', '随机事件':'事件门'}


# Normal battle is always preferred. Otherwise preserve the pre-existing
# elite/boss/shop/event order rather than inventing a new route preference.
_DOOR_PRIORITY = ('战斗门', '精英门', '首领门', '补给门', '事件门')
_FIGHT_ICONS = ('战斗门', '精英门')


def _choose_door(groups):
    candidates = [(kind, x, y) for kind in _DOOR_PRIORITY for x,y in groups[kind]]
    if len(candidates) < 2:
        return candidates[0] if candidates else None
    return min(candidates, key=lambda p: (_DOOR_PRIORITY.index(p[0]), abs(p[1]-960), p[1], p[2]))


def _marker(frame, x, y, kind):
    # 开启战斗沙漏与战斗门共用双剑图标和「战斗」字样；下方出现蓝色沙漏时绝非房门。
    if kind in _FIGHT_ICONS and _hourglass_below(frame, x, y):
        return False
    # 钩索菱形可能完全盖住双剑。门名或已锁定的文字模板仍在时，
    # 允许下方同轴的门楣、暗芯和门槛光雾复核；钩索本身不提供通行依据。
    if kind in _FIGHT_ICONS and _battle_marker(frame, x, y):
        return True
    if kind == '补给门' and _supply_marker(frame, x, y):
        return True
    # 电话旁角色可能挡住一半门槛。首领冠徽也有红白配色，须同时有同轴发光入口。
    if kind == '首领门' and _battle_marker(frame,x,y) and _lit_portal(frame,x):
        return True
    return _opening_under_label(frame, x, y) or _curtain_under_label(frame,x,y)


# 主裁区从 320 开始，左侧补读从 240 开始。跟踪须接受补读到的同一门。
MIN_LABEL_X = 300


def _edge_curtain(frame, left, right, cx_lo, cx_hi):
    """在左右边缘带内查找独立光幕线索，只用于单次小转复核，不推断门型，也不授权行走。"""
    import cv2
    import numpy as np
    if getattr(frame, 'shape', ())[:2] != (1080, 1920):
        return None
    b, g, r = cv2.split(frame[330:580, left:right, :3])
    mask = ((r > 145) & (g > 110) & (cv2.subtract(r, b) > 50) & (cv2.subtract(g, b) > 20)).astype('uint8')
    lines = cv2.morphologyEx(mask, cv2.MORPH_OPEN, np.ones((1, 15), np.uint8))
    found = []
    for u, v, w, h, n in cv2.connectedComponentsWithStats(lines)[2][1:]:
        u, v, w, h, n = map(int, (u, v, w, h, n))
        if not (45 <= w <= 115 and 3 <= h <= .24 * w and n >= w * 2 and v >= 1.35 * w):
            continue
        top = v - round(1.35 * w)
        marks = mask[top:v - 5, u:u + w]
        if (all(.012 <= part.mean() <= .4 for part in np.array_split(marks, 3))
                and (g[top:v - 5, u:u + w] < 95).mean() > .65):
            found.append((left + u + w // 2, 330 + v))
    if len(found) == 1 and cx_lo <= found[0][0] <= cx_hi:
        return found[0]
    return None


def left_curtain(frame):
    """只提供一次左转复核线索，不推断门型，也不授权行走。"""
    return _edge_curtain(frame, 180, 650, 260, 410)


def right_curtain(frame):
    """与左侧镜像对称的右边缘光幕复核线索，不推断门型，也不授权行走。"""
    return _edge_curtain(frame, 1270, 1740, 1510, 1660)


def side_curtain(frame):
    """左右对称检查单侧光幕复核线索；两侧同时出现视为不唯一并返回 None。"""
    left = left_curtain(frame)
    right = right_curtain(frame)
    if left and not right:
        return 'left', left
    if right and not left:
        return 'right', right
    return None


def _read_doors(frame, task, left, top, right, groups, *, near=False, seen=None):
    for word in task.ocr(frame=frame[top:(230 if near else 500),left:right,:3], threshold=.80,
                         log=False, screenshot=False) or ():
        name = getattr(word, 'name', None)
        if not isinstance(name, str):
            continue
        name = ''.join(normalize('NFKC', name).split())
        if name not in _DOOR_NAMES:
            continue
        values = tuple(getattr(word, key, None) for key in ('x','y','width','height'))
        if any(not isinstance(value, (int,float)) or not isfinite(value) for value in values):
            continue
        x, y, width, height = values
        center = round(x+width/2)+left
        label_y = round(y)+top
        if not (20 <= width <= 130 and 10 <= height <= 75
                and max(MIN_LABEL_X,left+45) <= center <= min(1780, right-45) and (65 if near else 145) <= label_y <= 440):
            continue
        if near and label_y >= 170:
            continue
        kind = _DOOR_NAMES[name]
        if seen is not None:
            seen.add((kind, center, label_y))
        if not _marker(frame, center, label_y, kind):
            continue
        positions = groups[kind]
        if not any(abs(center-u) <= 12 and abs(label_y-v) <= 15 for u,v in positions):
            positions.append((center,label_y))


def door_action(frame, task, *, verified_prompt=False, track=None):
    """先核对门标；多门时选可区分的目标，直到确认换房才解锁。"""
    if frame is None or frame.shape[:2] != (1080, 1920):
        return None
    if not verified_prompt and not room_prompt(frame, task):
        return None
    # 已锁定入口后只复核同一光幕，避免门标重读干扰最后几步。
    if (track is not None and track.compensate and track.close_approach and track.portal and track.kind == '光幕'
            and not track.prompt_missing and not track.block_search):
        action = track.follow_portal(frame)
        if action:
            track.door_counts = track.other_counts = (0,0)
            track.door_stage = '光幕连续跟踪'
            return action
    groups = {kind: [] for kind in _DOOR_PRIORITY}
    seen = set()
    picking = track is None or not track.kind or track.review_choice

    def read(left,top,right,**kw):
        _read_doors(frame, task, left, top, right, groups, seen=seen, **kw)

    def needs_more():
        if picking:
            return not groups['战斗门']
        return not any(abs(x-track.x) <= 80 and abs(y-track.y) <= 55
                       for x,y in groups.get(track.kind, ()))

    read(320, 140, 1880)
    if needs_more():
        read(350, 120, 1550)
    if needs_more():
        read(320, 65, 1880, near=True)
    if needs_more() and (picking or (not track.close_approach and track.x < 400)):
        # Even if a central boss/shop/elite/event is already readable, check
        # the left HUD edge before treating it as the only confirmed route.
        read(240, 140, 620)
    if track is not None and track.in_shop_room:
        # A merchant may carry the same label as a real shop door.
        groups['补给门'] = [(x,y) for x,y in groups['补给门'] if _supply_marker(frame,x,y)]
        seen = {p for p in seen if p[0] != '补给门' or (p[1],p[2]) in groups['补给门']}
    if track is not None:
        track.block_search = False
        track.door_counts = len(groups['战斗门']) + len(groups['精英门']), len(groups['补给门'])
        track.other_counts = len(groups['首领门']), len(groups['事件门'])
        track.door_stage = '未识别到经图标核对的门'
    # 重叠裁区对同一个标记读出了不同门型，禁止转向、扫视和移动。
    if any(abs(x-u) <= 24 and abs(y-v) <= 20
           for k, points in groups.items() for x,y in points
           for other, rivals in groups.items() if other != k for u,v in rivals):
        if track is not None:
            track.block_search = True
            track.door_stage = '同一门标类型冲突'
        return None
    # A separately located readable door name without matching visual
    # evidence is not a proven exit, but neither is the other door proven
    # unique. Re-read before committing to a non-normal route or bare glow.
    unresolved = {k for k,x,y in seen
                  if not any(abs(x-u) <= 36 and abs(y-v) <= 25 for u,v in groups[k])}
    choice = _choose_door(groups)
    if (picking and unresolved and not groups['战斗门'] and
            (choice is None or any(_DOOR_PRIORITY.index(k) <= _DOOR_PRIORITY.index(choice[0])
                                   for k in unresolved))):
        if track is not None:
            track.block_search = True
            track.door_stage = '候选门标未复核，等待重读'
        return None

    # The outer flow checks two frames before sending input. On that second
    # frame, let a newly confirmed normal fight supersede a tentative route;
    # never switch to a different door once movement has been confirmed.
    prefer_normal = (track is not None and track.review_choice and bool(groups['战斗门']))
    if prefer_normal:
        track.close_approach = False
    if track is not None and track.kind and not prefer_normal:
        if track.portal and track.close_approach:
            # 门槛坐标不能作为文字模板坐标，也不能凭新出现的其他门解锁。
            track.block_search = any(groups.values())
            track.door_stage = '近门等待门洞复核'
            if (sum(map(len,groups.values())) == 1 and groups.get(track.kind)
                    and not track.prompt_missing and track.compensate):
                lx,ly = groups[track.kind][0]
                if ly <= 165 and abs(lx-track.portal[0]) <= 80:
                    track.door_stage = '同轴门标复核门洞'
                    follow = track.follow_portal(frame)
                    if follow:
                        track.review_choice = False
                    return follow
            return None
        positions = groups.get(track.kind, ())
        nearby = [q for q in positions if abs(q[0]-track.x) <= 80 and abs(q[1]-track.y) <= 55]
        # 短退后同扇近门会回到顶边下方更低位置，若全图唯一可见门就是原门型且仍在原走廊横坐标带内，重新锁定原门。
        if (len(nearby) != 1 and getattr(track, 'post_reverse', False)
                and sum(map(len, groups.values())) == 1 and len(positions) == 1
                and not track.prompt_missing):
            rx, ry = positions[0]
            if abs(rx - track.x) <= 160 and ry >= track.y - 40:
                track.lock(frame, rx, ry, track.kind)
                track.close_approach = ry <= 165
                track.post_reverse = False
                track.review_choice = False
                track.door_stage = '短退后重新锁定原门'
                return track.direction()
        if len(nearby) != 1:
            any_door = any(groups.values())
            track.block_search = any_door
            track.door_stage = ('原锁定门附近有多个候选' if len(nearby) > 1 else
                                '只看到其他门，原锁定门不在局部' if any_door else '原锁定门未被识别')
            if (not any_door and track.kind in _FIGHT_ICONS and track.template_reads < 2
                    and not track.portal):
                track.template_reads += 1
                recovered = track.follow(frame)
                if recovered:
                    track.block_search = True
                    track.door_stage = '局部补读找回同门'
                    # 模板单独补回中线时继续等文字，不能从静止开始按 W。
                    return recovered if recovered[1].endswith('_small') else None
            return None
        # 用已锁定的门标模板确认同一对象，不能只靠另一次 OCR 坐标。
        previous = track.x, track.y, track.scale
        follow = track.follow(frame)
        if follow and max(abs(track.x-nearby[0][0]), abs(track.y-nearby[0][1])) <= 30:
            track.template_reads = 0
            track.door_stage = '同一门已续跟'
            track.review_choice = False
            return follow
        track.x, track.y, track.scale = previous
        track.door_stage = track.reason or 'OCR 与原门跟踪位置不一致'
        track.block_search = True
        return None
    # 同类双门按距中线、横坐标稳定排序，锁定后不随 OCR 返回顺序切换。
    if choice is None:
        if (track is not None and track.compensate and not track.prompt_missing
                and not track.block_search):
            return track.resume_threshold(frame, task)
        return None
    kind, x, y = choice
    if track is not None:
        track.lock(frame, x, y, kind)
        track.review_choice = kind != '战斗门'
        if (track.compensate and not track.prompt_missing and y <= 165
                and not unresolved and sum(map(len,groups.values())) == 1):
            portal = find_near_portal(frame, threshold=True)
            if not portal:
                portal = _lit_portal(frame,x)
            if portal and abs(portal[0]-x) <= 80:
                track.close_approach = True
                track.door_stage = '同轴门标复核门洞'
                return track.follow_portal(frame)
        track.door_stage = '首次锁定门标'
    return track.direction() if track is not None else _direction(x, kind)


def _direction(x, kind):
    offset = x-960
    # 门已靠近时也只微调，不因一次 OCR 偏差大幅甩过头。
    if abs(offset) <= 90:
        return '靠近'+kind, 'w'
    side = 'left' if offset < 0 else 'right'
    return '对准'+kind, side+'_small' if abs(offset) <= 300 else side


def aim_x_for(y, *, portal_width=0):
    """右越肩视角+左开实体门板补偿：越近越要把门标/光幕拉到人物正前方（屏幕偏左），避免撞左门板。"""
    if isinstance(portal_width, (int, float)) and not isinstance(portal_width, bool) and portal_width > 0:
        shift = min(210, max(100, round(portal_width * 0.65)))
        return 960 - shift
    if not isinstance(y, (int, float)) or isinstance(y, bool):
        return 932
    t = max(0.0, min(1.0, (280 - y) / 200.0))
    # 第 2 房起步目标原为 880，抵门时门洞只在 669。向画面中心收 32px。
    return round(932 - t * 140)


def _floor_portals(frame):
    """不依赖房型的近景金色光幕。先跨越头发、衣摆造成的窄间断，再核对暗门洞和地面。"""
    import cv2
    import numpy as np
    b,g,r = cv2.split(frame[420:950,320:1560,:3])
    gold = ((r>135)&(g>100)&(cv2.subtract(r,b)>38)&(cv2.subtract(g,b)>15)).astype('uint8')
    joined = cv2.morphologyEx(gold,cv2.MORPH_CLOSE,np.ones((5,91),np.uint8))
    for u,v,w,h,n in cv2.connectedComponentsWithStats(joined)[2][1:]:
        u,v,w,h,n = map(int,(u,v,w,h,n))
        if not (125 <= w <= 395 and 35 <= h <= 155 and w >= 1.65*h and n>=4200):
            continue
        x,y = 320+u+w//2,420+v
        raw = gold[v:v+h,u:u+w]
        # 棋盘地砖也有暖色反光，必须有成片饱和金光才能作为独立门槛。
        strong = cv2.subtract(r[v:v+h,u:u+w],b[v:v+h,u:u+w]) > 75
        if (strong & (raw>0)).sum() < 850:
            continue
        if raw.sum()<2800 or (raw.sum(axis=1)>w*.28).sum()<18:
            continue
        if ((frame[y-305:y-160,x-60:x+60,1]<85).mean()>.66
                and (frame[y+h+8:y+h+50,x-w//2-45:x+w//2+45,1]<100).mean()>.55
                and all((frame[y-150:y,l:l+30,1]<95).mean()>.6
                        for l in (320+u-35,320+u+w+5))):
            yield x,max(610,y),max(210,w)


def _panel_openings(frame):
    """双开门上沿与流光相连时，用水平开运算分离门楣，复核竖边及脚下光雾。"""
    import cv2
    import numpy as np
    b,g,r = cv2.split(frame[:950,320:1480,:3])
    gold = ((r>135) & (g>100) & (cv2.subtract(r,b)>38) & (cv2.subtract(g,b)>15)).astype('uint8')
    lintels = cv2.morphologyEx(gold[:330],cv2.MORPH_OPEN,np.ones((1,15),np.uint8))
    for x,y,w,h,n in cv2.connectedComponentsWithStats(lintels)[2][1:]:
        x,y,w,h,n = map(int,(x,y,w,h,n))
        if not (160 <= w <= 450 and 3 <= h <= .32*w and n >= 4*w and x>=45 and x+w+45<1160):
            continue
        bottom = y+h
        wall = g[bottom:bottom+130,x+25:x+w-25]
        if (wall<85).mean()<.67:
            continue
        if not any(gold[bottom:bottom+230,u-42:u+42].any(axis=1).mean()>.65 for u in (x,x+w)):
            continue
        floor = gold[610:910,x-30:x+w+30]
        rows = np.flatnonzero(floor.sum(axis=1) >= 32)
        if len(rows)>=30 and floor.sum()>=3000:
            yield 320+x+w//2, 610+int(rows[0]), max(210,w)


def _threshold_openings(frame, *, floor_only=False):
    """门楣被遮住时，用一侧金边、门槛光雾和两扇暗门板交叉定位。返回门槛的 y。"""
    import cv2
    import numpy as np

    if not floor_only:
        panels = list(_panel_openings(frame))
        if panels:
            yield from panels
            return
    floor_glows = []
    fragments = []
    split_glows = []
    slits = []
    tall_edges = []

    def regions(top, bottom, floor):
        b, g, r = cv2.split(frame[top:bottom, 320:1540, :3].astype(np.int16))
        red, green, rb, gb = (155,110,65,28) if floor else (110,76,48,19)
        mask = (r > red) & (g > green) & (r-b > rb) & (g-b > gb)
        for x, y, w, h, area in cv2.connectedComponentsWithStats(mask.astype('uint8'))[2][1:]:
            if floor:
                if (72 <= w <= 260 and 75 <= h <= 250 and .45*h <= w <= 2.3*h
                        and area >= 4400 and area >= w*h*.40):
                    # 贴门后竖边常被人物完全挡住。金光必须集中在下方，
                    # 两侧都是暗部，且上方不是一整面同色地板。
                    l, t, width, height = int(x)+320, int(y)+top, int(w), int(h)
                    rgt = l+width
                    sides = (frame[t:t+height, start:start+45, 1] for start in (l-50,rgt+5))
                    if (all((s < 75).mean() >= .55 for s in sides)
                            and frame[t-65:t-5,l:rgt,1].mean() < 105):
                        floor_glows.append((l+width//2, t, max(210, min(380, 2*width))))
                # 双开门右半侧光幕被手臂切断时，不能拿剩余亮块的中心当门心。
                # 保留候选，待同帧另一侧缝隙和门板竖沿共同验证。
                if 55 <= w <= 155 and 80 <= h <= 210 and area >= max(3000, w*h*.38):
                    split_glows.append((int(x)+320, int(y)+top, int(w), int(h)))
                if 8 <= w <= 32 and 18 <= h <= 110 and area >= max(165, w*h*.35):
                    slits.append((int(x+w//2)+320, int(y)+top))
                if 8 <= w <= 55 and 25 <= h <= 110 and area >= 165 and area >= w*h*.24:
                    fragments.append((int(x+w//2)+320, int(y)+top))
                if not (25 <= w <= 430 and h >= (35 if w >= 120 else 65) and area >= 1800 and area >= w*h*.24):
                    continue
            else:
                if h >= 185 and 3 <= w <= 48 and h >= 5*w and area >= 600:
                    tall_edges.append(int(x+w//2)+320)
                if not (h >= 85 and 2 <= w <= 32 and h >= 4*w and area >= 175):
                    continue
            yield int(x)+320, int(y)+top, int(w)

    lights = list(regions(610, 980, True))
    # 补给房出口为单扇木门，横向光带较扁。整条光带可见时直接使用两端中点。
    for left,top,width in lights:
        if not 120 <= width <= 350 or not 610 <= top <= 830:
            continue
        center = left+width//2
        b,g,r = cv2.split(frame[top:top+65,left:left+width,:3].astype(np.int16))
        band = (r>155)&(g>110)&(r-b>65)&(g-b>28)
        if ((band.sum(axis=1)>.55*width).sum() >= 15
                and (frame[260:440,center-60:center+60,1]<75).mean()>.75
                and all((frame[375:top,u:u+38,1]<80).mean()>.70 for u in (left-40,left+width))
                and (frame[top+88:top+115,left:left+width,1]<95).mean()>.70):
            floor_glows.append((center,top,max(width,210)))
    for left, top, width, height in split_glows:
        right = left + width
        gaps = [(x,y) for x,y in slits if 45 <= left-x <= 115
                and 135 <= right-x <= 220 and abs(y-top) <= 55]
        if len(gaps) != 1:
            continue
        # 内沿须自上而下连续且右侧为暗门板，排除地面反光和单点特效。
        panel = frame[370:top, right+15:right+80, 1]
        edge = frame[370:top, right-10:right+45, 1].astype(np.int16)
        if ((panel < 65).mean() < .8 or frame[top-65:top-5,left:right,1].mean() >= 105
                or (np.abs(edge[:,4:] - edge[:,:-4]) > 14).mean(axis=0).max() < .55):
            continue
        # 左缝为可见下界，右沿为上界。仅使用可见通道的中点，不外推被遮挡的边。
        center = (gaps[0][0]+right)//2
        floor_glows = [p for p in floor_glows if p[0] != left+width//2]
        floor_glows.append((center, top, 210))
    if floor_only:
        yield from floor_glows
        return
    if not lights and len(fragments) < 2:
        return
    edges = list(regions(336, 610, False))

    def dark_panels(left, right, y):
        # 门槛下的亮地面不属于门板。人物衣摆也会遮挡门板下段。
        return all((frame[445:min(y,805), start:start+50, 1] < 65).mean() >= .55
                   for start in (left-65, right+5))

    if not lights:
        # 近距离人物遮住了大部分门槛。只有一条长金边及门内两处独立光斑
        # 同时成立才估计中心，避免单个特效被当作出口。
        for edge in tall_edges:
            local = [(x,y) for x,y in fragments if 35 <= abs(x-edge) <= 235]
            if len(local) != 2:
                continue
            (a, y), (b, z) = sorted(local)
            if not (45 <= b-a <= 135 and abs(y-z) <= 65 and (a-edge)*(b-edge) > 0):
                continue
            center = (a+b)//2
            width = 2*abs(center-edge)
            if 170 <= width <= 340 and dark_panels(center-width//2, center+width//2, min(y,z)):
                yield center, min(y,z), width
        return

    yield from floor_glows
    for x, _, w in edges:
        edge = x + w//2
        for a, y, size in lights:
            # 人物可能将光雾分成两块。取远离可见金边的那一端。
            for left, right in ((edge, a+size), (a, edge)):
                width = right-left
                if not (170 <= width <= 460 and left-25 <= a and a+size <= right+25):
                    continue
                if not dark_panels(left, right, y):
                    continue
                yield (left+right)//2, y, width


def portal_aim(portal):
    # 已看到脚下门槛时人物位于画面左侧。避免按远处门楣的宽度将镜头拉过头。
    return 720 if portal[1] >= 610 else aim_x_for(None, portal_width=portal[2])


def _oblique_openings(frame, *, hint=None):
    """极端斜视或门扇遮挡时的可通行开口估计：综合门槛光雾、暗门洞、门框/门扇边界与画面裁边。

    左右完全镜像对称，兼容单开门与双开门；排除暗门扇本身，仅返回剩余可通行通道的中心。
    不接受单条孤立金线或无结构边界的纯暗背景亮斑。
    """
    import cv2
    import numpy as np

    if frame is None or frame.shape[:2] != (1080, 1920):
        return
    if hint is not None:
        pred_x, _, pred_w = hint
        span = max(280, min(520, round(max(180, pred_w) * 1.6)))
        win_l = max(80, int(pred_x - span))
        win_r = min(1840, int(pred_x + span))
    else:
        win_l, win_r = 140, 1780
    if win_r - win_l < 120:
        return

    b_f, g_f, r_f = cv2.split(frame[560:980, win_l:win_r, :3].astype(np.int16))
    gold_floor = ((r_f > 140) & (g_f > 105) & (r_f - b_f > 48) & (g_f - b_f > 20)).astype('uint8')
    closed = cv2.morphologyEx(gold_floor, cv2.MORPH_CLOSE, np.ones((3, 19), np.uint8))

    b_v, g_v, r_v = cv2.split(frame[220:760, win_l:win_r, :3].astype(np.int16))
    gold_vert = ((r_v > 110) & (g_v > 76) & (r_v - b_v > 42) & (g_v - b_v > 16)).astype('uint8')
    # 剥离下方宽横光带，避免竖直金色门框/光幕边缘与门槛底光连通后被滤掉。
    wide_horiz = cv2.morphologyEx(gold_vert, cv2.MORPH_OPEN, np.ones((1, 45), np.uint8))
    thin_vert = cv2.subtract(gold_vert, wide_horiz)
    vert_edges = []
    for u, v, w, h, area in cv2.connectedComponentsWithStats(thin_vert)[2][1:]:
        u, v, w, h, area = map(int, (u, v, w, h, area))
        if h >= 75 and 2 <= w <= 42 and h >= 3.2 * w and area >= 180:
            vert_edges.append((win_l + u + w // 2, 220 + v, 220 + v + h))

    b_t, g_t, r_t = cv2.split(frame[20:420, win_l:win_r, :3].astype(np.int16))
    gold_top = ((r_t > 130) & (g_t > 96) & (r_t - b_t > 38) & (g_t - b_t > 15)).astype('uint8')
    top_bars = cv2.morphologyEx(gold_top, cv2.MORPH_OPEN, np.ones((1, 15), np.uint8))
    lintels = []
    for u, v, w, h, area in cv2.connectedComponentsWithStats(top_bars)[2][1:]:
        u, v, w, h, area = map(int, (u, v, w, h, area))
        if w >= 55 and 2 <= h <= max(40, int(w * .45)) and area >= w * 2:
            lintels.append((win_l + u, win_l + u + w, 20 + v))

    def side_leaf_info(px0, px1, ex0, ex1, gy):
        px0, px1 = max(0, px0), min(1920, px1)
        ex0, ex1 = max(0, ex0), min(1920, ex1)
        top = max(260, gy - 260)
        if px1 - px0 < 20 or gy - top < 80:
            return False, False
        panel = frame[top:gy, px0:px1, 1]
        is_dark = panel.size >= 400 and (panel < 75).mean() >= .65
        has_boundary = False
        if ex1 - ex0 >= 8:
            strip = frame[top:gy, ex0:ex1, 1].astype(np.int16)
            has_boundary = (np.abs(strip[:, 4:] - strip[:, :-4]) > 14).mean(axis=0).max() >= .45
        return is_dark, has_boundary

    for u, v, w, h, area in cv2.connectedComponentsWithStats(closed)[2][1:]:
        u, v, w, h, area = map(int, (u, v, w, h, area))
        if not (45 <= w <= 440 and 26 <= h <= 260 and area >= max(1100, int(w * h * .28))):
            continue
        raw_gold = gold_floor[v:v + h, u:u + w]
        if int(raw_gold.sum()) < 750:
            continue
        col_counts = raw_gold.sum(axis=0)
        peak = int(col_counts.max())
        if peak < 8:
            continue
        active = np.flatnonzero(col_counts >= max(6, int(peak * .28)))
        if active.size < 40:
            continue
        # 找最宽连续活跃门槛段（容忍人物腿部/衣摆造成的 <=18px 窄间断），排除门扇反光尾翼。
        splits = np.where(np.diff(active) > 18)[0]
        starts = np.concatenate(([0], splits + 1))
        ends = np.concatenate((splits, [active.size - 1]))
        best_span = max(((int(active[s]), int(active[e])) for s, e in zip(starts, ends)),
                        key=lambda p: p[1] - p[0])
        open_l = win_l + u + best_span[0]
        open_r = win_l + u + best_span[1] + 1
        open_w = open_r - open_l
        if open_w < 42:
            continue
        gy = 560 + v
        cav_top = max(200, gy - 210)
        cav_bot = max(cav_top + 30, gy - 15)
        cavity = frame[cav_top:cav_bot, open_l:open_r, 1]
        if cavity.size == 0 or (cavity < 90).mean() < .58:
            continue
        if gy + h + 45 <= 1080:
            below = frame[gy + h + 8:gy + h + 45, open_l:open_r, 1]
            if below.size > 0 and (below < 115).mean() < .42:
                continue

        left_dark, left_boundary = side_leaf_info(open_l - 72, open_l - 8, open_l - 22, open_l + 18, gy)
        right_dark, right_boundary = side_leaf_info(open_r + 8, open_r + 72, open_r - 18, open_r + 22, gy)
        has_vert = any((abs(ex - open_l) <= 45 or abs(ex - open_r) <= 45) and ey1 >= gy - 140
                       for ex, _, ey1 in vert_edges)
        has_lintel = any(lx1 >= open_l - 35 and lx0 <= open_r + 35 and ly <= gy - 160
                         for lx0, lx1, ly in lintels)
        has_both_leaf_boundaries = (left_dark and left_boundary) and (right_dark and right_boundary)
        clipped_edge = open_l <= 165 or open_r >= 1755
        if not (has_vert or has_lintel or has_both_leaf_boundaries):
            continue
        if not (left_dark or right_dark or (clipped_edge and has_vert and has_lintel)):
            continue
        if not (left_dark and right_dark) and not (has_vert or has_lintel):
            continue

        cx = (open_l + open_r) // 2
        # 单侧门扇突出遮挡且开口偏窄时，沿剩余可通行通道远离门扇小幅修正（左右对称）。
        if open_w < 130:
            shift = min(12, open_w // 8)
            if left_dark and left_boundary and not right_boundary:
                cx = min(open_r - 12, cx + shift)
            elif right_dark and right_boundary and not left_boundary:
                cx = max(open_l + 12, cx - shift)
        est_w = max(160, min(380, open_w if open_w >= 160 else open_w * 2))
        yield cx, max(610, gy), est_w


def find_near_portal(frame, *, threshold=False, hint=None):
    """门标飞出顶边时的近门金色光幕严格检测：需同时具备亮顶沿、暗门洞、双侧木框及底部金色光雾。"""
    if frame is None or frame.shape[:2] != (1080, 1920):
        return None
    best = None
    for cx in range(520, 1481, 80):
        for top in (70, 120, 180, 240, 300):
            portal = _portal(frame, cx, top)
            if not portal:
                continue
            px, py, pw = portal
            if pw < 190:
                continue
            y1 = min(1000, py + round(pw * 1.2))
            y2 = min(1020, py + round(pw * 2.7))
            x1 = max(0, px - pw // 2 + 20)
            x2 = min(1920, px + pw // 2 - 20)
            if y2 <= y1 + 20 or x2 <= x1 + 40:
                continue
            sub = frame[y1:y2, x1:x2, :3].astype('int16')
            b, g, r = sub[:, :, 0], sub[:, :, 1], sub[:, :, 2]
            fog = ((r > 135) & (g > 105) & (r - b > 38) & (g - b > 18)).sum()
            if fog / max(1, sub.shape[0] * sub.shape[1]) >= 0.08:
                if best is not None and abs(px - best[0]) > 90:
                    return None  # 两扇不同的光幕，不能只凭宽度选门
                if best is None or pw > best[2]:
                    best = portal
    # 双开门的深色门板缺少连续棕色边线，改由上沿和门底光雾交叉定位。
    for candidate in _gold_openings(frame, 320, 12, 1680, 1020, 170, 500):
        cx, cy, width = candidate
        if cy > 330:
            continue
        if best is not None and abs(cx-best[0]) > 90:
            return None
        if best is None:
            best = candidate
    if threshold:
        floors = list(_floor_portals(frame))
        if floors and max(p[0] for p in floors)-min(p[0] for p in floors)>90:
            return None
        if floors and best and abs(floors[0][0]-best[0]) > 90:
            return None
        if floors:
            best = floors[0]
        for candidate in _threshold_openings(frame):
            if best is not None and abs(candidate[0]-best[0]) > 90:
                return None
            if best is None or best[1] < 610 or candidate[2] > best[2]:
                best = candidate
        if best is None:
            oblique = list(_oblique_openings(frame, hint=hint))
            if oblique:
                if max(p[0] for p in oblique) - min(p[0] for p in oblique) > 90:
                    return None
                cand = max(oblique, key=lambda p: p[2])
                if hint is not None:
                    max_dist = max(180, round(max(180, hint[2]) * .95))
                    if abs(cand[0] - hint[0]) > max_dist:
                        return None
                best = cand
    return best


def _portal(frame, x, top):
    """只在已确认的近门下方找发光横沿、暗色门洞及两侧木框。"""
    import numpy as np
    if not 320 <= x <= 1600:
        return None
    area = frame[:440,x-320:x+320,:3]
    line = area[:,280:360,1].mean(axis=1)
    lo, hi = max(0,top-64), min(len(line)-12, top+32)
    if lo >= hi:
        return None
    rise = line[lo+12:hi+12] - line[lo:hi]
    y = int(rise.argmax())+lo+6
    if y+110 > len(line) or rise.max() < 35 or line[y+80:y+110].mean() > 65:
        return None
    band = area[y+65:y+125].mean(axis=0)
    wood = band[:,2]-band[:,0] > 42
    edges = np.flatnonzero(np.convolve(wood.astype('int16'), np.ones(10), 'same') >= 9)
    left, right = edges[edges<320], edges[edges>=320]
    if not left.size or not right.size:
        return None
    l, r = int(left[-1]), int(right[0])
    if l > 265 or r < 375 or not 170 <= r-l <= 500:
        return None
    glow = area[y+6:y+20,l+35:r-35].mean(axis=(0,1))
    if glow[1] < 60 or glow[2]-glow[0] < 32:
        return None
    return x+(l+r)//2-320, y, r-l


class DoorTrack:
    """沿用刚确认的房号、选门提示和门标。持键时只比对局部画面，不等待 OCR。"""
    kind = None
    in_shop_room = False
    prompt_missing = False
    review_choice = False
    reason = ''
    block_search = False
    door_counts = (0, 0)
    other_counts = (0, 0)
    door_stage = ""

    def __init__(self, *, compensate=False):
        self.compensate = compensate
        self.close_approach = False
        self.side_steps = 0
        self.stalls = 0
        self.correct_stall = False
        self.midpoint_check = False
        self.portal = None
        self.last_portal = None
        self.last_turn_px = 0
        self.post_reverse = False
        self.portal_until = 0.
        self.crossing = False

    def hud_matches(self, frame):
        """只读核对当前帧与锁定时的房号/难度/选门提示 HUD 是否仍一致。"""
        import cv2
        if frame is None or getattr(frame, 'shape', ())[:2] != (1080, 1920):
            return False
        hud = getattr(self, 'hud', None)
        if not hud:
            return True
        return all(original.std() >= 10 and cv2.matchTemplate(current, original, cv2.TM_CCOEFF_NORMED).max() >= .82
                   for original, current in zip(hud, self._hud(frame)))

    def predicted_hint(self):
        """按上次锁定的门洞/门标位置与最近一次小转向预测局部搜索中心。"""
        base = self.portal or self.last_portal
        if base is None:
            if self.kind and self.close_approach and getattr(self, 'x', None) is not None:
                base = (self.x, getattr(self, 'y', 680), 210)
            else:
                return None
        px = max(120, min(1800, int(base[0] - self.last_turn_px)))
        return px, base[1], base[2]

    def direction(self, *, walking=False):
        if not self.compensate:
            return _direction(self.x, self.kind)
        # 起步、转向和持键使用同一越肩目标。持键时扩大容差，避免边缘反复松键。
        offset = self.x - aim_x_for(self.y)
        tolerance = 22 if self.midpoint_check else TURN_CENTER_PX
        if abs(offset) <= (125 if walking else tolerance):
            return '靠近' + self.kind, 'w'
        side = 'left' if offset < 0 else 'right'
        return '对准' + self.kind, side + '_small' if abs(offset) <= 300 else side

    @staticmethod
    def _hud(frame):
        import cv2
        # 取亮字，减少走动时墙面、光照对透明 HUD 的影响。
        for l,t,r,b in ((49,149,127,183), (52,243,267,270), (76,293,302,321)):
            yield cv2.threshold(cv2.cvtColor(frame[t:b,l:r,:3], cv2.COLOR_BGR2GRAY),
                                 135, 255, cv2.THRESH_TOZERO)[1]

    def lock(self, frame, x, y, kind):
        import cv2
        self.kind = kind
        self.hud = tuple(line[4:-4,4:-4] for line in self._hud(frame))
        # 战后或补给房已由房号和带图案门名确认。空提示行不能作模板，
        # 两条独立的房号、难度模板仍须逐帧匹配。
        if self.prompt_missing and self.hud[2].std() < 10:
            self.hud = self.hud[:2]
        self.x, self.y = x, y
        self.mark = cv2.cvtColor(frame[y-54:y+25,x-34:x+34,:3], cv2.COLOR_BGR2GRAY)
        # 远处战斗门逐渐放大，钩索光圈会独立移动。只缩放初次 OCR 确认的字样，
        # 各门型均可按字样缩放，独立复核图标或门洞，字样不清时匹配整块门标。
        text = cv2.GaussianBlur(self.mark, (5,5), 1)[54:78,11:-11]
        self.labels = []
        if text.std() >= 15:
            for i in range(-1, 19):
                scale = 1 + i*.08
                self.labels.append(cv2.resize(text, None, fx=scale, fy=scale))
        self.scale = 1
        self.template_reads = 0
        self.portal = None
        self.portal_until = 0.
        self.crossing = False

    def _locate(self, frame, reach):
        import cv2
        # 相邻帧只在当前尺寸附近搜索，不允许另一个相似目标接管跟踪。
        labels = self.labels[max(0,self.scale-1):self.scale+3]
        width = 64 if labels else 34
        left, right = max(240, self.x-reach-width), min(1880, self.x+reach+width)
        top = max(0, self.y-(80 if labels else 134))
        bottom = min(500, self.y+(130 if labels else 105))
        if bottom <= top or right <= left:
            return None
        area = cv2.cvtColor(frame[top:bottom,left:right,:3], cv2.COLOR_BGR2GRAY)
        if labels:
            area = cv2.GaussianBlur(area, (5,5), 1)
        threshold = .82 if labels else .72
        found = None
        for index, template in enumerate(labels or [self.mark], max(0,self.scale-1)):
            if area.shape[0] < template.shape[0] or area.shape[1] < template.shape[1]:
                continue
            scores = cv2.matchTemplate(area, template, cv2.TM_CCOEFF_NORMED)
            _, best, _, (u,v) = cv2.minMaxLoc(scores)
            if best < threshold:
                continue
            scores[max(0,v-16):v+17,max(0,u-16):u+17] = 0
            x = left+u+template.shape[1]//2
            y = top+v+(0 if labels else 54)
            if scores.max() >= threshold or (found and (abs(x-found[1]) > 16 or abs(y-found[2]) > 16)):
                self.reason = '门标不唯一'
                return None
            if not found or best > found[0]:
                found = best, x, y, index
        return found

    def begin_crossing(self):
        self.review_choice = False
        # 仅记录穿门阶段。每帧仍需核验门洞、方向和唯一性。
        if self.compensate and self.close_approach and self.portal:
            self.crossing = True

    def _threshold_direction(self, frame):
        action = self._portal_direction(walking=True)
        if action and not self.crossing and self.close_approach:
            # 仅在已锁定的门口、已按住 W 且宽光幕与前进线重合时记录穿门状态。
            # 不在这里重新按键或续期。房号、难度、停止键与焦点仍逐帧检查。
            glows = list(_threshold_openings(frame, floor_only=True))
            if len(glows) == 1 and abs(glows[0][0]-self.x) <= 60 and abs(glows[0][0]-720) <= 72:
                self.crossing = True
        return action

    def _continue_threshold(self, frame):
        """HUD 刚复核过。只允许近门已持有的 W 延续到唯一、位置相符的门槛。"""
        if not self.compensate or not self.close_approach or self.block_search:
            return None
        matches = [*_threshold_openings(frame), *_floor_portals(frame)]
        if not matches or max(p[0] for p in matches)-min(p[0] for p in matches) > 70:
            return None
        threshold = max(matches, key=lambda p: p[2])
        if abs(threshold[0]-self.x) > 90:
            return None
        if not self.portal:
            self.portal_until = monotonic() + 2.2
        self.portal = threshold
        self.last_portal = threshold
        self.last_turn_px = 0
        self.x, self.y = threshold[:2]
        self.reason = ''
        return self._threshold_direction(frame)

    def follow(self, frame, *, turning=False, walking=False):
        import cv2
        if turning or walking:
            self.review_choice = False
        self.reason = '画面无效'
        if not self.kind or frame is None or frame.shape[:2] != (1080,1920):
            return None
        self.reason = '房号、难度或选门提示变化'
        for original, current in zip(self.hud, self._hud(frame)):
            if original.std() < 10 or cv2.matchTemplate(current, original, cv2.TM_CCOEFF_NORMED).max() < .82:
                return None
        # 近门字样会从顶部移出。仅持键中可延续同一门洞，不能用门框起步或转向。
        if walking and self.portal:
            self.reason = '近门不再可见'
            x, top, width = self.portal
            if monotonic() > self.portal_until:
                return None
            if top >= 610:
                openings = list(_threshold_openings(frame))
                if not openings and self.compensate:
                    openings = list(_oblique_openings(frame, hint=self.predicted_hint()))
                if openings and max(p[0] for p in openings)-min(p[0] for p in openings) > 70:
                    self.reason = '门槛不唯一'
                    return None
                matches = [p for p in openings
                           if abs(p[0]-x) <= 90 and abs(p[1]-top) <= 110
                           and width-35 <= p[2] <= width+120]
                if not matches:
                    return None
                self.portal = max(matches, key=lambda p: p[2])
                self.last_portal = self.portal
                self.last_turn_px = 0
                self.x, self.y = self.portal[:2]
                self.reason = ''
                return self._threshold_direction(frame)
            current = _portal(frame, x, top)
            if not current and self.compensate:
                current = _lit_portal(frame,x)
            if not current:
                local = [p for p in _gold_openings(frame, max(0,x-370), max(0,top-100),
                                                   min(1920,x+370), 1020, 170, 510)
                         if abs(p[0]-x) <= 90 and p[1] <= top+20]
                if len(local) > 1:
                    return None
                current = local[0] if local else None
            if not current:
                return self._continue_threshold(frame)
            cx, cy, size = current
            if (not 520 <= cx <= 1300 or abs(cx-x) > 90 or cy > top+20
                    or not width-25 <= size <= width+120):
                return None
            self.portal = current
            if (self.compensate and size >= 235 and not self.crossing
                    and abs(cx-aim_x_for(65)) <= 52):
                self.crossing = True
            self.x, self.y = cx, cy
            self.reason = ''
            return self._portal_direction(walking=True)
        reach = 420 if turning else 80
        self.reason = '门标失配'
        found = self._locate(frame, reach)
        if not found:
            if walking and self.y <= 110 and self.reason == '门标失配':
                return self._continue_threshold(frame)
            return None
        _, x, y, index = found
        if abs(x-self.x) > reach or abs(y-self.y) > 80:
            return None
        self.reason = '门标图案未确认'
        if not (MIN_LABEL_X <= x <= 1780 and 55 <= y <= 440 and _marker(frame, x, y, self.kind)):
            if walking and self.y <= 110:
                return self._continue_threshold(frame)
            return None
        self.x, self.y, self.scale = x, y, index
        if walking:
            self.close_approach = y <= 165 and 620 <= x <= 1220
        if walking and self.close_approach:
            # 门标仍在顶边时就交接，避免下一帧文字出界、人物动画又遮住门槛。
            # 一旦接管，以门洞偏差决定保持 W 或松键，禁止退回门标继续转镜头。
            if self.compensate and y <= 110:
                transition = self._continue_threshold(frame)
                if self.portal:
                    return transition
            for offset_y in (110, 135):
                portal = _portal(frame, x, y + offset_y)
                if portal and 640 <= portal[0] <= 1280 and abs(portal[0]-x) <= 70:
                    self.portal = portal
                    self.portal_until = monotonic() + 2.2
                    if self.compensate:
                        return self._portal_direction(walking=True)
                    break
        self.reason = ''
        if not walking:
            self.portal = None
        if self.compensate:
            return self.direction(walking=walking)
        # Enter at the original +/-90. Only extend the margin for an already
        # tracked battle door while W is held (left margin allows parallax aim).
        if walking and self.kind in _FIGHT_ICONS:
            low_x = min(835, aim_x_for(y) - 125)
            if low_x <= x <= 1085:
                return '靠近'+self.kind, 'w'
        return _direction(x, self.kind)

    def _portal_direction(self, *, walking=False):
        cx, top, width = self.portal
        aim = portal_aim(self.portal)
        if self.compensate and top < 330 and width <= 300:
            aim = aim_x_for(65)
        offset = cx - aim
        if self.compensate:
            # 门槛近似人物前进线在门平面的投影。留出死区，避免一步跨过中心后左右振荡。
            margin = min(110 if top >= 610 else 70, max(35, round(width * .30)))
            if walking:
                margin += 14
            if self.kind == '光幕' and not self.correct_stall:
                # 短横移存在滑行。入口边缘之外先把镜头转正，穿门时只保持 W。
                if abs(offset) > max(margin, 90):
                    if walking:
                        self.reason = '偏离已确认光幕'
                        return None
                    return '对准近门光幕', 'left_small' if offset < 0 else 'right_small'
                margin = max(margin,90)
            # 卡住后只在最新门洞仍能给出明确方向时小步横移。居中则仅复走一次。
            if self.correct_stall and not walking:
                margin = min(margin, 24)
            if abs(offset) > margin:
                self.portal_until = 0.
                if walking:
                    self.reason = '偏离门洞中线，松开前进重新对齐'
                    return None
                if top >= 610 and abs(offset) <= min(220,width*.98):
                    return '横移对准门洞', 'a' if offset < 0 else 'd'
                return '对准近门光幕', 'left_small' if offset < 0 else 'right_small'
        elif abs(offset) > 75 and not walking:
            return '对准近门光幕', 'left_small' if offset < 0 else 'right_small'
        if not walking:
            self.portal_until = monotonic() + 2.5
        return '靠近'+self.kind, 'w'

    def resume_threshold(self, frame, task):
        # 已复核选门提示、当前房号且未发现其他门标。唯一近景光幕即可接手，
        # 不猜门型，不进入商店交互。外层仍需两帧同向和执行前新帧复核。
        portal = find_near_portal(frame, threshold=True)
        if not portal or portal[1] < 610 or not 260 <= portal[0] <= 1660:
            return None
        self.kind = '光幕'
        self.x,self.y = portal[:2]
        self.portal = portal
        self.last_portal = portal
        self.last_turn_px = 0
        self.post_reverse = False
        self.close_approach = True
        self.scale = 1
        self.template_reads = 0
        self.door_stage = '选门页唯一近景光幕'
        return self.follow_portal(frame)

    def follow_portal(self, frame):
        """已贴近门且文字移出顶边时，在确认 HUD 不变的前提下跟踪金色光幕中心并对齐人物正前方。"""
        import cv2
        self.reason = '画面无效'
        if frame is None or frame.shape[:2] != (1080, 1920):
            return None
        if not getattr(self, 'hud', None):
            self.hud = tuple(line[4:-4, 4:-4] for line in self._hud(frame))
        else:
            self.reason = '房号、难度或选门提示变化'
            for original, current in zip(self.hud, self._hud(frame)):
                if original.std() < 10 or cv2.matchTemplate(current, original, cv2.TM_CCOEFF_NORMED).max() < .82:
                    return None
        self.crossing = False
        use_threshold = bool(self.compensate and self.kind and self.close_approach)
        hint = self.predicted_hint() if use_threshold else None
        portal = find_near_portal(frame, threshold=use_threshold, hint=hint) if hint is not None else find_near_portal(frame, threshold=use_threshold)
        if not portal and use_threshold:
            ref_x = hint[0] if hint is not None else self.x
            portal = _lit_portal(frame, ref_x)
        if not portal:
            self.reason = '近门不再可见'
            return None
        cx, cy, width = portal
        if self.compensate and self.kind:
            ref_x = hint[0] if (hint is not None and self.last_turn_px) else self.x
            if abs(cx - ref_x) > 150:
                self.reason = '光幕偏离原锁定门'
                return None
        if self.compensate and not self.kind:
            self.reason = '没有原门锁定'
            return None
        self.kind = self.kind or '战斗门'
        self.portal = portal
        self.last_portal = portal
        self.last_turn_px = 0
        self.post_reverse = False
        self.close_approach = True
        self.x, self.y = cx, cy
        self.reason = ''
        return self._portal_direction()
