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


def _gold_pixels(b, g, r, *, red=135, green=100, rb=38, gb=15):
    """暖金色门洞/光雾辅助像素掩码：排除极端烈焰橙红特效，不单独充当门洞判据。"""
    rg = r - g
    gb_diff = g - b
    # 真实金色光幕/门槛以黄-金分布为主；烈焰橙红长发/火焰特效表现为高 R-G 且红差压过绿蓝差。
    fiery = (rg > 72) & (rg > gb_diff)
    return (r > red) & (g > green) & (r - b > rb) & (gb_diff > gb) & (~fiery)


def _is_avatar_effect_blob(frame, l, t, rgt, bot):
    """结合颜色分布与纵向前景连续性，排除角色头发、衣摆、武器与技能火焰特效。"""
    import numpy as np
    if frame is None or getattr(frame, 'shape', ())[:2] != (1080, 1920):
        return False
    x0, x1 = max(0, int(l)), min(1920, int(rgt))
    y0, y1 = max(0, int(t)), min(1070, int(bot))
    if x1 - x0 < 16 or y1 - y0 < 16:
        return False
    ext_y1 = min(1070, y1 + 80)
    patch = frame[y0:ext_y1, x0:x1, :3].astype(np.int16)
    b, g, r = patch[:, :, 0], patch[:, :, 1], patch[:, :, 2]
    # 高饱和烈焰橙红占比过高：典型如灰姑娘发光长发/火环特效。
    fiery = (r > 175) & ((r - g) > 68) & ((r - g) > (g - b) * 0.95)
    if float(fiery.mean()) >= 0.14:
        return True
    # 角色前景特效常纵向直通底边（y=920..1070），而真实门槛下方有较暗地面分隔。
    if y1 >= 760:
        bottom_band = frame[min(1020, y1 + 10):1070, x0:x1, :3].astype(np.int16)
        if bottom_band.size >= 400:
            bb, bg, br = bottom_band[:, :, 0], bottom_band[:, :, 1], bottom_band[:, :, 2]
            warm_tail = (br > 150) & (bg > 90) & (br - bb > 55)
            fiery_tail = (br > 170) & ((br - bg) > 62)
            if float(warm_tail.mean()) >= 0.55 and float(fiery_tail.mean()) >= 0.18:
                return True
    return False


def _lit_portal(frame, x):
    """已知入口中轴附近，复核暗门扇两侧的灯、上沿亮度突变、暗门洞内部与脚下光雾。"""
    import cv2
    import numpy as np
    if not 480 <= x <= 1440:
        return None
    patch = frame[:960, x-460:x+460, :3].astype(np.int16)
    b, g, r = patch[:, :, 0], patch[:, :, 1], patch[:, :, 2]
    gold = _gold_pixels(b, g, r, red=135, green=100, rb=38, gb=15)
    if min(gold[95:390, :290].sum(), gold[95:390, 630:].sum()) < 350:
        return None
    # 两盏壁灯同高且跨在门两侧。灯距随接近而增大，可估计门心和距离。
    lights = ((r[:420] > 204) & (g[:420] > 160) & (b[:420] > 80) & (r[:420] > b[:420])).astype('uint8')
    lamps = [(int(u+w//2), int(v+h//2)) for u, v, w, h, n in cv2.connectedComponentsWithStats(lights)[2][1:]
             if 16 <= w <= 85 and 9 <= h <= 65 and n >= 145]
    pairs = [((l+rgt)//2, (y+z)//2, rgt-l) for l, y in lamps for rgt, z in lamps
             if 440 <= rgt-l <= 900 and abs(y-z) <= 42 and abs((l+rgt)//2-460) <= 80]
    if len(pairs) > 1 and all(abs(px-pairs[0][0]) <= 22 and abs(py-pairs[0][1]) <= 40
                              for px, py, _ in pairs):
        pairs = [min(pairs, key=lambda p: p[1])]
    if len(pairs) == 1:
        cx, cy, span = pairs[0]
        floor = gold[max(460, cy+int(.45*span)):940, cx-115:cx+115]
        dark = g[cy+60:cy+170, cx-40:cx+40]
        if ((floor.sum(axis=1) > 35).sum() >= 12 and (dark < 85).mean() > .65
                and not _is_avatar_effect_blob(frame, x+cx-460-115, max(460, cy+int(.45*span)), x+cx-460+115, 940)):
            return x+cx-460, cy, round(span/3)
    line = g[:450, 415:520].mean(axis=1)
    rise = line[125:330] - line[113:318]
    top = int(rise.argmax()) + 125
    if rise.max() < 22 or line[top:top+8].mean() < 58 or line[top+50:top+110].mean() > 60:
        return None
    # 结构复核：门楣下方必须为连续暗门洞内部空间，而非高纹理砖墙或局部砖缝阴影。
    cav_y0, cav_y1 = top + 35, min(450, top + 185)
    cavity_gray = cv2.cvtColor(frame[cav_y0:cav_y1, x-65:x+65, :3], cv2.COLOR_BGR2GRAY)
    if cavity_gray.size < 1200 or (cavity_gray < 75).mean() < .68:
        return None
    gx = cv2.Sobel(cavity_gray, cv2.CV_32F, 1, 0, ksize=3)
    gy = cv2.Sobel(cavity_gray, cv2.CV_32F, 0, 1, ksize=3)
    if float(np.hypot(gx, gy).mean()) > 22.0:
        return None
    if _is_avatar_effect_blob(frame, x-85, 515, x+130, 940):
        return None
    rows = np.flatnonzero(gold[515:940, 375:590].sum(axis=1) > 38)
    if len(rows) < 15 or rows[0]+515-top < 300:
        return None
    # 实测暗腔横向中点，不再盲目原样回传已漂移的输入 x。
    wide_cav = g[cav_y0:cav_y1, 320:600]
    dark_cols = np.flatnonzero((wide_cav < 72).mean(axis=0) >= .65)
    if dark_cols.size < 80:
        return None
    measured_cx = x - 460 + 320 + int((dark_cols[0] + dark_cols[-1]) // 2)
    if abs(measured_cx - x) > 65:
        return None
    return measured_cx, top, 210


def _gold_openings(frame, left, top, right, bottom, min_width, max_width):
    """双开门的门板可能遮住木框。核对金色上沿、暗门洞和同轴的底部光雾。"""
    import cv2
    import numpy as np
    area = frame[top:bottom, left:right, :3]
    if area.size == 0:
        return
    b, g, r = cv2.split(area.astype(np.int16))
    gold = _gold_pixels(b, g, r, red=135, green=100, rb=38, gb=15).astype('uint8')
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
_FUZZY_DOOR_TARGETS = (
    ('补给商店', '补给门'),
    ('精英战斗', '精英门'),
    ('菁英战斗', '精英门'),
    ('首领战斗', '首领门'),
    ('随机事件', '事件门'),
)
_NON_DOOR_TOKENS = ('钩索', '交互', '开启', '离开', '商人', '对话', '确认', '取消', '商店购买')


def _fuzzy_door_kind(text: str) -> str | None:
    """钩索或特效遮挡时的四字门标容错：允许单字错识或单字缺失，显式排除钩索与非门提示。"""
    if not text or any(tok in text for tok in _NON_DOOR_TOKENS) or 'F' in text or 'f' in text:
        return None
    n = len(text)
    if n not in (3, 4):
        return None
    matched = set()
    for target, kind in _FUZZY_DOOR_TARGETS:
        if n == 4:
            if sum(a == b for a, b in zip(text, target)) >= 3:
                matched.add(kind)
        else:
            # 3 字缺字子序列（如「补商店」「给商店」「补给店」「补给商」），保留顺序且排除歧义。
            it = iter(target)
            if all(ch in it for ch in text):
                matched.add(kind)
    return next(iter(matched)) if len(matched) == 1 else None


def _strong_door_visual(frame, x, y, kind) -> bool:
    """容错或分框合并后的门标必须同时具备门型图标与门洞/光幕结构，排除房内商人及孤立钩索。"""
    if kind in _FIGHT_ICONS and _hourglass_below(frame, x, y):
        return False
    has_door_structure = (
        _curtain_under_label(frame, x, y)
        or _opening_under_label(frame, x, y)
        or (_lit_portal(frame, x) is not None)
    )
    if kind == '补给门':
        return _supply_marker(frame, x, y) and has_door_structure
    return _marker(frame, x, y, kind) and has_door_structure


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


def _read_doors(frame, task, left, top, right, groups, *, near=False, seen=None, evidence=None):
    raw_words = []
    boxes = task.ocr(frame=frame[:, :, :3], x=left/1920, y=top/1080,
                     to_x=right/1920, to_y=(230 if near else 500)/1080, threshold=.80)
    for word in boxes or ():
        name = getattr(word, 'name', None)
        if not isinstance(name, str):
            continue
        name = ''.join(normalize('NFKC', name).split())
        values = tuple(getattr(word, key, None) for key in ('x', 'y', 'width', 'height'))
        if any(not isinstance(value, (int, float)) or not isfinite(value) for value in values):
            continue
        x, y, width, height = values
        conf = getattr(word, 'confidence', None)
        conf_val = float(conf) if isinstance(conf, (int, float)) and isfinite(conf) else None
        raw_words.append((name, conf_val, x, y, width, height))

    def try_add(name, conf_val, x, y, width, height, *, fuzzy=False):
        center = round(x + width / 2)
        label_y = round(y)
        if not (20 <= width <= 145 and 10 <= height <= 75
                and max(MIN_LABEL_X, left + 45) <= center <= min(1780, right - 45)
                and (65 if near else 145) <= label_y <= 440):
            return
        if near and label_y >= 170:
            return
        if not fuzzy:
            if name not in _DOOR_NAMES:
                return
            kind = _DOOR_NAMES[name]
            if seen is not None:
                seen.add((kind, center, label_y))
            ok = _marker(frame, center, label_y, kind)
        else:
            kind = _fuzzy_door_kind(name)
            if not kind:
                return
            ok = _strong_door_visual(frame, center, label_y, kind)
        if not ok:
            return
        positions = groups[kind]
        if not any(abs(center - u) <= 12 and abs(label_y - v) <= 15 for u, v in positions):
            positions.append((center, label_y))
            if evidence is not None:
                c_txt = f'{conf_val:.2f}' if conf_val is not None else '-'
                tag = '容错' if fuzzy else '精确'
                evidence.append(f'{name}({c_txt},{tag})@({center},{label_y})')

    # 第一轮：标准精确门标匹配（保持原 0.80 阈值语义不变）。
    for name, conf_val, x, y, width, height in raw_words:
        if name in _DOOR_NAMES and width <= 130:
            try_add(name, conf_val, x, y, width, height, fuzzy=False)

    # 第二轮：钩索/特效遮挡导致的单字错识、缺字或同行分框，须经强视觉门洞结构复核。
    for name, conf_val, x, y, width, height in raw_words:
        if name not in _DOOR_NAMES:
            try_add(name, conf_val, x, y, width, height, fuzzy=True)
    # 同行相邻分框合并（例如「补给」+「商店」被钩索切分为两框）。
    ordered = sorted(raw_words, key=lambda item: (item[3], item[2]))
    for i, (n1, c1, x1, y1, w1, h1) in enumerate(ordered):
        if n1 in _DOOR_NAMES or len(n1) > 3:
            continue
        for n2, c2, x2, y2, w2, h2 in ordered[i + 1:]:
            if n2 in _DOOR_NAMES or len(n2) > 3:
                continue
            gap = x2 - (x1 + w1)
            if abs(y2 - y1) <= 18 and -6 <= gap <= 48:
                merged_name = n1 + n2
                mw = (x2 + w2) - x1
                mh = max(y1 + h1, y2 + h2) - min(y1, y2)
                if 24 <= mw <= 145 and 10 <= mh <= 75 and len(merged_name) in (3, 4):
                    mconf = min(c1, c2) if (c1 is not None and c2 is not None) else (c1 or c2)
                    exact_hit = merged_name in _DOOR_NAMES
                    if exact_hit:
                        # 分框合并即使拼出完整字样，仍要求强视觉门洞结构复核。
                        kind = _DOOR_NAMES[merged_name]
                        center = round(x1 + mw / 2)
                        label_y = round(min(y1, y2))
                        if (max(MIN_LABEL_X, left + 45) <= center <= min(1780, right - 45)
                                and (65 if near else 145) <= label_y <= 440
                                and (not near or label_y < 170)
                                and _strong_door_visual(frame, center, label_y, kind)):
                            positions = groups[kind]
                            if not any(abs(center - u) <= 12 and abs(label_y - v) <= 15 for u, v in positions):
                                positions.append((center, label_y))
                                if evidence is not None:
                                    c_txt = f'{mconf:.2f}' if mconf is not None else '-'
                                    evidence.append(f'{n1}+{n2}({c_txt},分框)@({center},{label_y})')
                    else:
                        try_add(merged_name, mconf, x1, min(y1, y2), mw, mh, fuzzy=True)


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
    evidence = []
    picking = track is None or not track.kind or track.review_choice

    def read(left, top, right, **kw):
        _read_doors(frame, task, left, top, right, groups, seen=seen, evidence=evidence, **kw)

    exp_x = (max(MIN_LABEL_X, min(1780, track.x + getattr(track, 'last_turn_dx', 0)))
             if (track is not None and track.kind and getattr(track, 'x', None) is not None) else None)
    tol_x = 80 + min(220, abs(getattr(track, 'last_turn_dx', 0))) if exp_x is not None else 80

    def needs_more():
        if picking:
            return not groups['战斗门']
        return not any(abs(x - exp_x) <= tol_x and abs(y - track.y) <= 55
                       for x, y in groups.get(track.kind, ()))

    read(320, 140, 1880)
    if needs_more():
        read(350, 120, 1550)
    if needs_more():
        read(320, 65, 1880, near=True)
    if needs_more() and (picking or (not track.close_approach and (exp_x or track.x) < 400)):
        # Even if a central boss/shop/elite/event is already readable, check
        # the left HUD edge before treating it as the only confirmed route.
        read(240, 140, 620)
    if track is not None and track.in_shop_room:
        # A merchant may carry the same label as a real shop door.
        groups['补给门'] = [(x, y) for x, y in groups['补给门'] if _supply_marker(frame, x, y)]
        seen = {p for p in seen if p[0] != '补给门' or (p[1], p[2]) in groups['补给门']}
    if track is not None:
        track.block_search = False
        track.door_counts = len(groups['战斗门']) + len(groups['精英门']), len(groups['补给门'])
        track.other_counts = len(groups['首领门']), len(groups['事件门'])
        track.door_stage = '未识别到经图标核对的门'
        track.ocr_evidence = ' / '.join(evidence[:3]) if evidence else ''
        track.last_candidate = None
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
        track.same_door_label = None
        if track.portal and track.close_approach:
            # 门槛坐标不能作为文字模板坐标，也不能凭新出现的其他门解锁。
            total_doors = sum(map(len, groups.values()))
            same_group = groups.get(track.kind, ())
            same_axis_only = False
            if total_doors == 1 and len(same_group) == 1 and not unresolved and not track.prompt_missing and track.compensate:
                lx, ly = same_group[0]
                if ly <= 260 and abs(lx - track.portal[0]) <= 130:
                    same_axis_only = True
            if same_axis_only:
                # 场上唯一可见门标与原锁定门同型同轴，不能将其计为竞争门。
                track.block_search = False
                track.same_door_label = (lx, ly)
                track.door_stage = '同轴门标复核门洞'
                follow = track.follow_portal(frame)
                if follow:
                    track.review_choice = False
                    return follow
                # 门洞暂时识别失败（如短退后人物遮挡门槛）时，允许恢复原门标跟踪和视角对齐；
                # 但不能仅凭门标盲按 W，居中前进前仍须核实门标下方存在实际可通行开口。
                track.refresh_template(frame, lx, ly)
                track.portal = None
                track.portal_until = 0.
                track.post_reverse = False
                track.close_approach = (ly <= 165 and 620 <= lx <= 1220)
                dir_act = track.direction()
                if dir_act and dir_act[1] != 'w':
                    track.door_stage = '同轴原门标恢复对齐'
                    track.reject_reason = ''
                    track.review_choice = False
                    return dir_act
                opening = _structural_opening_below(frame, lx, ly)
                if opening is not None:
                    track.door_stage = '同轴原门标核实开口前进'
                    track.reject_reason = ''
                    track.review_choice = False
                    return '靠近' + track.kind, 'w'
                track.door_stage = '同轴原门标待核实开口'
                track.reject_reason = '同轴门标下方未核实到可通行门洞，禁止盲按W'
                return None
            track.block_search = bool(total_doors or unresolved)
            track.door_stage = '近门等待门洞复核'
            return None
        positions = groups.get(track.kind, ())
        nearby = [q for q in positions if abs(q[0] - exp_x) <= tol_x and abs(q[1] - track.y) <= 55]
        if len(nearby) == 1:
            track.last_candidate = nearby[0]
        elif len(positions) == 1:
            track.last_candidate = positions[0]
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
        if follow and max(abs(track.x - nearby[0][0]), abs(track.y - nearby[0][1])) <= 30:
            track.template_reads = 0
            track.last_turn_dx = 0
            track._refresh_candidate = None
            track.door_stage = '同一门已续跟'
            track.review_choice = False
            return follow
        track.x, track.y, track.scale = previous
        # 通用模板刷新：旧模板因钩索/特效遮挡或大步转向失配，但同房 HUD 一致且全图唯一可靠门标就是原门型时，
        # 连续两帧确认同坐标后允许刷新跟踪模板（保留原始锁定坐标防漂移，适用于全部 5 种门型）。
        nx, ny = nearby[0]
        origin_x = getattr(track, 'origin_x', track.x)
        within_drift = (abs(nx - origin_x) <= 260 if getattr(track, 'last_turn_dx', 0) == 0
                        else abs(nx - exp_x) <= tol_x)
        can_refresh = (
            track.reason == '门标失配'
            and not track.prompt_missing
            and sum(map(len, groups.values())) == 1
            and not unresolved
            and getattr(track, 'refresh_count', 0) < 3
            and within_drift
            and track.hud_matches(frame)
            and _marker(frame, nx, ny, track.kind)
            and (track.kind != '补给门' or _supply_marker(frame, nx, ny))
        )
        if can_refresh:
            prev_cand = getattr(track, '_refresh_candidate', None)
            if prev_cand is not None and abs(nx - prev_cand[0]) <= 24 and abs(ny - prev_cand[1]) <= 20:
                track.refresh_template(frame, nx, ny)
                track.door_stage = '同门模板已刷新'
                track.review_choice = False
                return track.direction()
            track._refresh_candidate = (nx, ny)
            track.door_stage = '旧模板失配，复核同门重采样'
            track.block_search = True
            return None
        track._refresh_candidate = None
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
    b, g, r = cv2.split(frame[420:950, 320:1560, :3].astype(np.int16))
    gold = _gold_pixels(b, g, r, red=135, green=100, rb=38, gb=15).astype('uint8')
    joined = cv2.morphologyEx(gold, cv2.MORPH_CLOSE, np.ones((5, 91), np.uint8))
    for u, v, w, h, n in cv2.connectedComponentsWithStats(joined)[2][1:]:
        u, v, w, h, n = map(int, (u, v, w, h, n))
        if not (125 <= w <= 395 and 35 <= h <= 155 and w >= 1.65*h and n >= 4200):
            continue
        x, y = 320+u+w//2, 420+v
        if _is_avatar_effect_blob(frame, 320+u, y, 320+u+w, y+h):
            continue
        raw = gold[v:v+h, u:u+w]
        # 棋盘地砖也有暖色反光，必须有成片饱和金光才能作为独立门槛。
        strong = (r[v:v+h, u:u+w] - b[v:v+h, u:u+w]) > 75
        if (strong & (raw > 0)).sum() < 850:
            continue
        if raw.sum() < 2800 or (raw.sum(axis=1) > w*.28).sum() < 18:
            continue
        if ((frame[y-305:y-160, x-60:x+60, 1] < 85).mean() > .66
                and (frame[y+h+8:y+h+50, x-w//2-45:x+w//2+45, 1] < 100).mean() > .55
                and all((frame[y-150:y, l:l+30, 1] < 95).mean() > .6
                        for l in (320+u-35, 320+u+w+5))):
            yield x, max(610, y), max(210, w)


def _panel_openings(frame):
    """双开门上沿与流光相连时，用水平开运算分离门楣，复核竖边及脚下光雾。"""
    import cv2
    import numpy as np
    b, g, r = cv2.split(frame[:950, 320:1480, :3].astype(np.int16))
    gold = _gold_pixels(b, g, r, red=135, green=100, rb=38, gb=15).astype('uint8')
    lintels = cv2.morphologyEx(gold[:330], cv2.MORPH_OPEN, np.ones((1, 15), np.uint8))
    for x, y, w, h, n in cv2.connectedComponentsWithStats(lintels)[2][1:]:
        x, y, w, h, n = map(int, (x, y, w, h, n))
        if not (160 <= w <= 450 and 3 <= h <= .32*w and n >= 4*w and x >= 45 and x+w+45 < 1160):
            continue
        bottom = y+h
        wall = g[bottom:bottom+130, x+25:x+w-25]
        if (wall < 85).mean() < .67:
            continue
        if not any(gold[bottom:bottom+230, u-42:u+42].any(axis=1).mean() > .65 for u in (x, x+w)):
            continue
        floor = gold[610:910, x-30:x+w+30]
        rows = np.flatnonzero(floor.sum(axis=1) >= 32)
        if len(rows) >= 30 and floor.sum() >= 3000 and not _is_avatar_effect_blob(frame, 320+x, 610+int(rows[0]), 320+x+w, 910):
            yield 320+x+w//2, 610+int(rows[0]), max(210, w)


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
        red, green, rb, gb = (155, 110, 65, 28) if floor else (110, 76, 48, 19)
        mask = _gold_pixels(b, g, r, red=red, green=green, rb=rb, gb=gb)
        for x, y, w, h, area in cv2.connectedComponentsWithStats(mask.astype('uint8'))[2][1:]:
            if floor:
                l, t, width, height = int(x)+320, int(y)+top, int(w), int(h)
                if _is_avatar_effect_blob(frame, l, t, l+width, t+height):
                    continue
                if (72 <= w <= 260 and 75 <= h <= 250 and .45*h <= w <= 2.3*h
                        and area >= 4400 and area >= w*h*.40):
                    # 贴门后竖边常被人物完全挡住。金光必须集中在下方，
                    # 两侧都是暗部，且上方不是一整面同色地板。
                    rgt = l+width
                    sides = (frame[t:t+height, start:start+45, 1] for start in (l-50, rgt+5))
                    if (all((s < 75).mean() >= .55 for s in sides)
                            and frame[t-65:t-5, l:rgt, 1].mean() < 105):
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


def portal_aim_x(portal, *, compensate=True):
    """统一门洞瞄准中心，供方向判定、转向执行、过冲检测与移动反馈共用。"""
    if not portal:
        return 960
    _, top, width = portal
    # 已看到脚下门槛时人物位于画面左侧；门楣/门框按当前宽度换算透视偏移，避免中距门被拉过头。
    return 720 if top >= 610 else aim_x_for(None, portal_width=width)


def portal_aim(portal):
    return portal_aim_x(portal, compensate=True)


def portal_tolerance(portal, *, compensate=True, walking=False, kind='', correct_stall=False):
    """统一门洞可通行水平容差，与方向判定、转向终止条件完全一致。"""
    if not portal:
        return 75
    _, top, width = portal
    if not compensate:
        return 75
    margin = min(110 if top >= 610 else 70, max(35, round(width * .30)))
    if walking:
        margin += 14
    if kind == '光幕' and not correct_stall:
        margin = max(margin, 90)
    if correct_stall and not walking:
        margin = min(margin, 24)
    return margin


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
    gold_floor = _gold_pixels(b_f, g_f, r_f, red=140, green=105, rb=48, gb=20).astype('uint8')
    closed = cv2.morphologyEx(gold_floor, cv2.MORPH_CLOSE, np.ones((3, 19), np.uint8))

    b_v, g_v, r_v = cv2.split(frame[220:760, win_l:win_r, :3].astype(np.int16))
    gold_vert = _gold_pixels(b_v, g_v, r_v, red=110, green=76, rb=42, gb=16).astype('uint8')
    # 剥离下方宽横光带，避免竖直金色门框/光幕边缘与门槛底光连通后被滤掉。
    wide_horiz = cv2.morphologyEx(gold_vert, cv2.MORPH_OPEN, np.ones((1, 45), np.uint8))
    thin_vert = cv2.subtract(gold_vert, wide_horiz)
    vert_edges = []
    for u, v, w, h, area in cv2.connectedComponentsWithStats(thin_vert)[2][1:]:
        u, v, w, h, area = map(int, (u, v, w, h, area))
        if h >= 75 and 2 <= w <= 42 and h >= 3.2 * w and area >= 180:
            vert_edges.append((win_l + u + w // 2, 220 + v, 220 + v + h))

    b_t, g_t, r_t = cv2.split(frame[20:420, win_l:win_r, :3].astype(np.int16))
    gold_top = _gold_pixels(b_t, g_t, r_t, red=130, green=96, rb=38, gb=15).astype('uint8')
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
        if _is_avatar_effect_blob(frame, open_l, gy, open_r, gy + h):
            continue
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


_LAST_PORTAL_META = {}


def last_portal_detail():
    """返回最近一次 find_near_portal 识别的门洞元数据副本（来源、参照系、门框、门槛、依据、拒绝原因）。"""
    return dict(_LAST_PORTAL_META)


def _set_portal_meta(*, portal=None, source='', ref_type='', confidence=0,
                     frame_box=None, threshold_pos=None, evidence='', reject_reason=''):
    _LAST_PORTAL_META.clear()
    _LAST_PORTAL_META.update({
        'portal': portal,
        'source': source,
        'ref_type': ref_type,
        'confidence': confidence,
        'frame_box': frame_box,
        'threshold_pos': threshold_pos,
        'evidence': evidence,
        'reject_reason': reject_reason,
    })


def _soft_portal_glow(frame, x0, y0, x1, y1):
    """计算门洞下方柔和金色光雾/亮走廊地板占比，主动剔除高饱和红橙色角色火焰特效。"""
    import numpy as np
    if frame is None or frame.shape[:2] != (1080, 1920):
        return 0.0
    x0, x1 = max(0, int(x0)), min(1920, int(x1))
    y0, y1 = max(0, int(y0)), min(1080, int(y1))
    if x1 - x0 < 20 or y1 - y0 < 20:
        return 0.0
    sub = frame[y0:y1, x0:x1, :3].astype(np.int16)
    b, g, r = sub[:, :, 0], sub[:, :, 1], sub[:, :, 2]
    fire = (r > 185) & (r - g > 60) & (r - b > 95)
    soft = (r > 115) & (g > 90) & (r - b > 22) & (g - b > 10) & ((r - g) < 52) & (~fire)
    soft_ratio = float(soft.mean())
    fire_ratio = float(fire.mean())
    if fire_ratio >= 0.08 and fire_ratio > soft_ratio * 1.6:
        return 0.0
    return soft_ratio


def _geometric_door_openings(frame):
    """材质无关的通用门框几何识别：适配白色石膏拱门、暗色双开门、单开门、亮走廊与角色遮挡门槛。

    综合四类几何与连通线索：深暗低纹理门洞内部、水平门楣亮度下降沿、双侧竖向门框边界、
    以及剔除角色火焰后的门下柔和光雾/走廊地面连通性；完全左右镜像对称，主动排除壁纸墙板与砖墙。
    """
    import cv2
    import numpy as np

    if frame is None or getattr(frame, 'shape', ())[:2] != (1080, 1920):
        return
    gray = cv2.cvtColor(frame[:600, :, :3], cv2.COLOR_BGR2GRAY)
    gx = cv2.Sobel(gray, cv2.CV_32F, 1, 0, ksize=3)
    gy = cv2.Sobel(gray, cv2.CV_32F, 0, 1, ksize=3)
    mag = np.hypot(gx, gy)

    band_g = gray[180:420, 120:1800]
    band_mag = mag[180:420, 120:1800]
    col_dark = (band_g < 75).mean(axis=0)
    col_mean = band_g.mean(axis=0)
    col_grad = band_mag.mean(axis=0)
    interior_col = ((col_dark >= 0.65) & (col_mean <= 68) & (col_grad <= 32)).astype(np.uint8)
    closed = cv2.morphologyEx(interior_col[None, :], cv2.MORPH_CLOSE, np.ones((1, 25), np.uint8))[0]
    padded = np.concatenate(([0], closed, [0]))
    starts = np.flatnonzero((padded[1:] == 1) & (padded[:-1] == 0))
    ends = np.flatnonzero((padded[1:] == 0) & (padded[:-1] == 1))

    for s, e in zip(starts, ends):
        x0, x1 = 120 + int(s), 120 + int(e)
        w = x1 - x0
        if not (130 <= w <= 560):
            continue
        inner_l = x0 + max(14, w // 10)
        inner_r = x1 - max(14, w // 10)
        if inner_r - inner_l < 70:
            continue
        # 水平门楣下降沿（亮门框/石膏拱门/木框 -> 暗门洞内部），壁纸暗墙板此处 < 10。
        row_drop = (-gy[:340, inner_l:inner_r]).mean(axis=1)
        best_y = int(row_drop[35:320].argmax()) + 35
        lintel_edge = float(row_drop[max(30, best_y - 6):min(330, best_y + 7)].max())
        if lintel_edge < 20.0:
            continue
        cav_y0 = min(440, best_y + 20)
        cav_y1 = min(520, best_y + 200)
        if cav_y1 - cav_y0 < 80:
            continue
        cav_g = gray[cav_y0:cav_y1, inner_l:inner_r]
        cav_m = mag[cav_y0:cav_y1, inner_l:inner_r]
        cav_bgr = frame[cav_y0:cav_y1, inner_l:inner_r, :3].astype(np.int16)
        cav_rb = float((cav_bgr[:, :, 2] - cav_bgr[:, :, 0]).mean())
        if (cav_g < 80).mean() < 0.72 or float(cav_g.mean()) > 58.0 or cav_rb > 35.0 or float(cav_m.mean()) > 24.0:
            continue
        # 双侧竖向门框/门扇边界（左右完全对称）。
        ym0 = min(500, best_y + 20)
        ym1 = min(580, best_y + 280)
        left_edge = float(np.abs(gx[ym0:ym1, max(0, x0 - 35):min(1920, x0 + 30)]).mean(axis=0).max())
        right_edge = float(np.abs(gx[ym0:ym1, max(0, x1 - 30):min(1920, x1 + 35)]).mean(axis=0).max())
        if min(left_edge, right_edge) < 20.0 or max(left_edge, right_edge) < 42.0:
            continue
        # 下方地面连通性：剔除高红橙火焰特效后，仍须看到门洞柔和光雾或门内走廊亮地面。
        gy0 = max(460, best_y + 180)
        gy1 = min(1010, best_y + round(w * 2.8))
        soft_glow = _soft_portal_glow(frame, x0, gy0, x1, gy1)
        if soft_glow < 0.055:
            continue
        yield (x0 + x1) // 2, best_y, w, (x0, best_y, x1, min(1010, gy1))


def _structural_opening_below(frame, lx, ly):
    """核实已确认门标正下方是否存在真实可通行门洞开口，防止仅凭门标盲按 W 撞墙。"""
    if frame is None or getattr(frame, 'shape', ())[:2] != (1080, 1920):
        return None
    portal = find_near_portal(frame, threshold=True, allow_upper_frame=True)
    if portal and abs(portal[0] - lx) <= 140:
        return portal
    # 若画面中无独立完整门洞，则沿门标中轴检查是否存在“暗洞腔+双侧竖框+门下柔和光雾”局部通行开口。
    import cv2
    import numpy as np
    half = 110
    x0, x1 = max(60, int(lx) - half), min(1860, int(lx) + half)
    y0 = max(60, int(ly) + 70)
    y1 = min(560, y0 + 220)
    if x1 - x0 < 120 or y1 - y0 < 100:
        return None
    gray = cv2.cvtColor(frame[:600, :, :3], cv2.COLOR_BGR2GRAY)
    cav = gray[y0:y1, x0 + 20:x1 - 20]
    if cav.size == 0 or (cav < 85).mean() < 0.65:
        return None
    gx = cv2.Sobel(gray, cv2.CV_32F, 1, 0, ksize=3)
    left_edge = float(np.abs(gx[y0:y1, max(0, x0 - 60):min(1920, x0 + 40)]).mean(axis=0).max())
    right_edge = float(np.abs(gx[y0:y1, max(0, x1 - 40):min(1920, x1 + 60)]).mean(axis=0).max())
    if min(left_edge, right_edge) < 22.0:
        return None
    if _soft_portal_glow(frame, x0 - 30, min(900, y1), x1 + 30, min(1000, y1 + 360)) < 0.055:
        return None
    return int(lx), y0, x1 - x0


def _upper_frame_openings(frame):
    """下半门槛被角色长发/衣摆/轮盘遮挡时，通过上半门框、深暗低纹理内部空间、水平门楣与双侧竖框定位真实门洞。

    完全左右镜像对称，不依赖固定门槛颜色，主动排除高纹理砖墙、纯黑载入页与局部暗角。
    """
    import cv2
    import numpy as np

    if frame is None or getattr(frame, 'shape', ())[:2] != (1080, 1920):
        return
    gray = cv2.cvtColor(frame[:460, :, :3], cv2.COLOR_BGR2GRAY)
    b, g, r = cv2.split(frame[:460, :, :3].astype(np.int16))
    gx = cv2.Sobel(gray, cv2.CV_32F, 1, 0, ksize=3)
    gy = cv2.Sobel(gray, cv2.CV_32F, 0, 1, ksize=3)
    mag = np.hypot(gx, gy)

    band_g = gray[120:340, 120:1800]
    band_mag = mag[120:340, 120:1800]
    col_dark = (band_g < 70).mean(axis=0)
    col_mean = band_g.mean(axis=0)
    col_grad = band_mag.mean(axis=0)
    interior_col = ((col_dark >= 0.76) & (col_mean <= 54) & (col_grad <= 30)).astype(np.uint8)
    closed = cv2.morphologyEx(interior_col[None, :], cv2.MORPH_CLOSE, np.ones((1, 25), np.uint8))[0]
    padded = np.concatenate(([0], closed, [0]))
    starts = np.flatnonzero((padded[1:] == 1) & (padded[:-1] == 0))
    ends = np.flatnonzero((padded[1:] == 0) & (padded[:-1] == 1))

    for s, e in zip(starts, ends):
        if not (150 <= int(e - s) <= 580):
            continue
        core_cols = np.flatnonzero((col_dark[s:e] >= 0.78) & (col_grad[s:e] <= 22))
        if core_cols.size < 130:
            continue
        splits = np.where(np.diff(core_cols) > 22)[0]
        cs = np.concatenate(([0], splits + 1))
        ce = np.concatenate((splits, [core_cols.size - 1]))
        best = max(((int(core_cols[a]), int(core_cols[b])) for a, b in zip(cs, ce)),
                   key=lambda p: p[1] - p[0])
        open_l = 120 + int(s) + best[0]
        open_r = 120 + int(s) + best[1] + 1
        w = open_r - open_l
        if not (140 <= w <= 540):
            continue
        inner_l, inner_r = open_l + max(15, w // 10), open_r - max(15, w // 10)
        if inner_r - inner_l < 80:
            continue
        # 找从上到下「亮/木门楣 -> 暗门洞内部」的水平下降沿（-gy 峰值），避免误选门楣顶边。
        row_drop = (-gy[:260, inner_l:inner_r]).mean(axis=1)
        best_y = int(row_drop[35:210].argmax()) + 35
        lintel_edge = float(row_drop[max(30, best_y - 6):min(220, best_y + 7)].max())
        above_band = gray[max(0, best_y - 45):max(1, best_y - 6), inner_l:inner_r]
        below_band = gray[best_y + 25:min(440, best_y + 210), inner_l:inner_r]
        if above_band.size < 200 or below_band.size < 1000:
            continue
        above_rb = float((r[max(0, best_y - 45):max(1, best_y - 6), inner_l:inner_r]
                          - b[max(0, best_y - 45):max(1, best_y - 6), inner_l:inner_r]).mean())
        below_rb = float((r[best_y + 25:min(440, best_y + 210), inner_l:inner_r]
                          - b[best_y + 25:min(440, best_y + 210), inner_l:inner_r]).mean())
        if lintel_edge < 22:
            continue
        if not (above_band.mean() >= below_band.mean() + 10 or above_rb >= below_rb + 16):
            continue
        if (below_band < 70).mean() < 0.82 or float(mag[best_y + 30:min(420, best_y + 200), inner_l:inner_r].mean()) > 18.0:
            continue
        y0, y1 = best_y + 10, min(420, best_y + 260)
        left_edge = float(np.abs(gx[y0:y1, max(0, open_l - 35):min(1920, open_l + 25)]).mean(axis=0).max())
        right_edge = float(np.abs(gx[y0:y1, max(0, open_r - 25):min(1920, open_r + 35)]).mean(axis=0).max())
        if min(left_edge, right_edge) < 20:
            continue
        ext_left = gray[y0:y1, max(0, open_l - 150):max(1, open_l - 35)]
        ext_right = gray[y0:y1, min(1919, open_r + 35):min(1920, open_r + 150)]
        ext_l_bright = ext_left.size > 400 and float(ext_left.mean()) >= float(below_band.mean()) + 20
        ext_r_bright = ext_right.size > 400 and float(ext_right.mean()) >= float(below_band.mean()) + 20
        jamb_l_rb = (float((r[y0:y1, max(0, open_l - 55):max(1, open_l - 5)]
                            - b[y0:y1, max(0, open_l - 55):max(1, open_l - 5)]).mean())
                     if open_l >= 55 else 0.0)
        jamb_r_rb = (float((r[y0:y1, min(1919, open_r + 5):min(1920, open_r + 55)]
                            - b[y0:y1, min(1919, open_r + 5):min(1920, open_r + 55)]).mean())
                     if open_r <= 1865 else 0.0)
        has_frame_cue = (above_rb >= 16 and max(jamb_l_rb, jamb_r_rb) >= 16) or (
            min(left_edge, right_edge) >= 34 and lintel_edge >= 32
        )
        if not ((ext_l_bright or ext_r_bright) and has_frame_cue):
            continue
        yield (open_l + open_r) // 2, best_y, w, (open_l, best_y, open_r, y1)


def find_near_portal(frame, *, threshold=False, hint=None, allow_upper_frame=False):
    """门标飞出顶边时的近门门洞多线索检测：区分门楣/门框与门槛参照系，高可信结构不被低可信候选覆盖。"""
    _set_portal_meta()
    if frame is None or frame.shape[:2] != (1080, 1920):
        _set_portal_meta(reject_reason='画面尺寸无效')
        return None
    best_lintel = None
    best_lintel_src = ''
    best_lintel_box = None
    for cx in range(360, 1561, 80):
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
            fog = _gold_pixels(b, g, r, red=135, green=105, rb=38, gb=18).sum()
            if fog / max(1, sub.shape[0] * sub.shape[1]) >= 0.08:
                if best_lintel is not None and abs(px - best_lintel[0]) > 90:
                    _set_portal_meta(reject_reason='存在两扇不同门框光幕')
                    return None  # 两扇不同的光幕，不能只凭宽度选门
                if best_lintel is None or pw > best_lintel[2]:
                    best_lintel = portal
                    best_lintel_src = 'frame_portal'
                    best_lintel_box = (max(0, px - pw // 2), py, min(1920, px + pw // 2), min(1000, py + round(pw * 1.5)))
    # 双开门的深色门板缺少连续棕色边线，改由上沿和门底光雾交叉定位。
    for candidate in _gold_openings(frame, 320, 12, 1680, 1020, 170, 500):
        cx, cy, width = candidate
        if cy > 330:
            continue
        if best_lintel is not None and abs(cx - best_lintel[0]) > 90:
            _set_portal_meta(reject_reason='门楣候选存在竞争目标')
            return None
        if best_lintel is None:
            best_lintel = candidate
            best_lintel_src = 'gold_opening'
            best_lintel_box = (max(0, cx - width // 2), cy, min(1920, cx + width // 2), min(1000, cy + round(width * 1.5)))

    best_threshold = None
    best_threshold_src = ''
    best_threshold_conf = 0
    if threshold:
        floors = list(_floor_portals(frame))
        if floors and max(p[0] for p in floors) - min(p[0] for p in floors) > 90:
            _set_portal_meta(reject_reason='地面光幕候选不唯一')
            return None
        if floors and best_lintel and abs(floors[0][0] - best_lintel[0]) > 90:
            _set_portal_meta(reject_reason='地面光幕与门楣横坐标冲突')
            return None
        if floors:
            best_threshold = floors[0]
            best_threshold_src = 'floor_portal'
            best_threshold_conf = 2
        for candidate in _threshold_openings(frame):
            if best_lintel is not None and abs(candidate[0] - best_lintel[0]) > 90:
                _set_portal_meta(reject_reason='门槛与门楣横坐标冲突')
                return None
            if best_threshold is not None and abs(candidate[0] - best_threshold[0]) > 90:
                _set_portal_meta(reject_reason='门槛候选不唯一')
                return None
            if best_threshold is None or best_threshold_conf < 3 or candidate[2] > best_threshold[2]:
                best_threshold = candidate
                best_threshold_src = 'threshold_opening'
                best_threshold_conf = 3
        if best_lintel is None and best_threshold is None:
            oblique = list(_oblique_openings(frame, hint=hint))
            if oblique:
                if max(p[0] for p in oblique) - min(p[0] for p in oblique) > 90:
                    _set_portal_meta(reject_reason='斜角门槛候选不唯一')
                    return None
                cand = max(oblique, key=lambda p: p[2])
                if hint is not None:
                    max_dist = max(180, round(max(180, hint[2]) * .95))
                    if abs(cand[0] - hint[0]) > max_dist:
                        _set_portal_meta(reject_reason='斜角候选超出局部预测窗')
                        return None
                best_threshold = cand
                best_threshold_src = 'oblique_opening'
                best_threshold_conf = 2

    # 区分门楣与门槛语义：高可信门楣结构（置信度 4）不被低可信门槛候选覆盖，同时保留门槛坐标供诊断。
    if best_lintel is not None:
        evidence = '木门框+暗门洞+底部光雾' if best_lintel_src == 'frame_portal' else '金色门楣+分侧暗门洞+底部光雾'
        _set_portal_meta(
            portal=best_lintel,
            source=best_lintel_src,
            ref_type='lintel',
            confidence=4,
            frame_box=best_lintel_box,
            threshold_pos=best_threshold,
            evidence=evidence,
        )
        return best_lintel

    if best_threshold is not None:
        evidence_map = {
            'threshold_opening': '门槛光雾+暗门板/竖边结构',
            'floor_portal': '成片饱和门槛光雾+上方暗门洞+下方暗地',
            'oblique_opening': '斜角可通行门槛段+门框/门扇边界+暗门洞',
        }
        _set_portal_meta(
            portal=best_threshold,
            source=best_threshold_src,
            ref_type='threshold',
            confidence=best_threshold_conf,
            frame_box=None,
            threshold_pos=best_threshold,
            evidence=evidence_map.get(best_threshold_src, '门槛光雾'),
        )
        return best_threshold

    if threshold or allow_upper_frame:
        uppers = list(_upper_frame_openings(frame))
        geo_used = False
        if not uppers:
            uppers = list(_geometric_door_openings(frame))
            geo_used = bool(uppers)
        if uppers:
            if max(p[0] for p in uppers) - min(p[0] for p in uppers) > 120:
                _set_portal_meta(reject_reason='上半门框候选不唯一')
                return None
            cx, cy, w, fbox = max(uppers, key=lambda p: p[2])
            if hint is not None and not allow_upper_frame:
                max_dist = max(200, round(max(180, hint[2]) * 1.15))
                if abs(cx - hint[0]) > max_dist:
                    _set_portal_meta(reject_reason=f'上半门框({cx})偏离预测中心({hint[0]})')
                    return None
            portal = (cx, cy, w)
            _set_portal_meta(
                portal=portal,
                source='geometric_frame' if geo_used else 'upper_frame',
                ref_type='upper_frame',
                confidence=3,
                frame_box=fbox,
                threshold_pos=None,
                evidence=('通用门框几何+暗门洞+双侧竖框+柔和地面光雾' if geo_used
                          else '上半门楣+深暗低纹理门洞+双侧竖框+外墙对比'),
            )
            return portal

    _set_portal_meta(reject_reason='未检测到有效门框或门槛结构')
    return None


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
        self.origin_x = None
        self.origin_y = None
        self.last_turn_dx = 0
        self.template_score = None
        self.ocr_evidence = ''
        self.last_candidate = None
        self.refresh_count = 0
        self._refresh_candidate = None
        self.portal_source = ''
        self.portal_ref_type = ''
        self.portal_confidence = 0
        self.frame_box = None
        self.threshold_pos = None
        self.evidence_summary = ''
        self.reject_reason = ''
        self.target_change = ''
        self.wide_recovery = False
        self._pending_portal = None
        self.same_door_label = None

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

    def direction_margin(self, *, walking=False):
        if not self.compensate:
            return 90
        tolerance = 22 if self.midpoint_check else TURN_CENTER_PX
        return 125 if walking else tolerance

    def direction(self, *, walking=False):
        if not self.compensate:
            return _direction(self.x, self.kind)
        # 起步、转向和持键使用同一越肩目标。持键时扩大容差，避免边缘反复松键。
        offset = self.x - aim_x_for(self.y)
        if abs(offset) <= self.direction_margin(walking=walking):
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

    def note_turn_shift(self, dx_px):
        """记录相机转向引起的预期画面门标水平位移（右转步长为正时门标左移，dx_px 为负）。"""
        self.last_turn_dx = max(-420, min(420, int(dx_px)))

    def _build_templates(self, frame, x, y):
        import cv2
        self.x, self.y = x, y
        y0, y1 = max(0, y - 54), min(1080, y + 25)
        x0, x1 = max(0, x - 34), min(1920, x + 34)
        self.mark = cv2.cvtColor(frame[y0:y1, x0:x1, :3], cv2.COLOR_BGR2GRAY)
        # 远处战斗门逐渐放大，钩索光圈会独立移动。只缩放初次 OCR 确认的字样，
        # 各门型均可按字样缩放，独立复核图标或门洞，字样不清时匹配整块门标。
        text = cv2.GaussianBlur(self.mark, (5, 5), 1)[54:78, 11:-11]
        self.labels = []
        if text.size and text.std() >= 15:
            for i in range(-1, 19):
                scale = 1 + i * .08
                self.labels.append(cv2.resize(text, None, fx=scale, fy=scale))
        self.scale = 1

    def refresh_template(self, frame, x, y):
        """保留原始锁定坐标与 HUD 模板的前提下，用已通过结构与连续帧复核的当前门标刷新跟踪模板。"""
        self._build_templates(frame, x, y)
        self.refresh_count += 1
        self.last_turn_dx = 0
        self._refresh_candidate = None
        self.template_reads = 0

    def lock(self, frame, x, y, kind):
        self.kind = kind
        self.hud = tuple(line[4:-4, 4:-4] for line in self._hud(frame))
        # 战后或补给房已由房号和带图案门名确认。空提示行不能作模板，
        # 两条独立的房号、难度模板仍须逐帧匹配。
        if self.prompt_missing and self.hud[2].std() < 10:
            self.hud = self.hud[:2]
        self.origin_x, self.origin_y = x, y
        self._build_templates(frame, x, y)
        self.template_reads = 0
        self.last_turn_dx = 0
        self.template_score = None
        self.refresh_count = 0
        self._refresh_candidate = None
        self.portal = None
        self.portal_until = 0.
        self.crossing = False
        self.portal_source = ''
        self.portal_ref_type = ''
        self.portal_confidence = 0
        self.frame_box = None
        self.threshold_pos = None
        self.evidence_summary = ''
        self.reject_reason = ''
        self.target_change = ''
        self.wide_recovery = False
        self._pending_portal = None
        self.same_door_label = None

    def _locate(self, frame, reach):
        import cv2
        # 相邻帧只在当前尺寸及转向预期位移附近搜索，不允许另一个相似目标接管跟踪。
        labels = self.labels[max(0, self.scale - 1):self.scale + 3]
        width = 64 if labels else 34
        shift_dx = getattr(self, 'last_turn_dx', 0)
        search_x = max(MIN_LABEL_X, min(1780, self.x + shift_dx))
        eff_reach = reach + min(220, abs(shift_dx))
        left, right = max(240, search_x - eff_reach - width), min(1880, search_x + eff_reach + width)
        top = max(0, self.y - (80 if labels else 134))
        bottom = min(500, self.y + (130 if labels else 105))
        self.template_score = None
        if bottom <= top or right <= left:
            return None
        area = cv2.cvtColor(frame[top:bottom, left:right, :3], cv2.COLOR_BGR2GRAY)
        if labels:
            area = cv2.GaussianBlur(area, (5, 5), 1)
        threshold = .82 if labels else .72
        found = None
        peak_score = -1.0
        for index, template in enumerate(labels or [self.mark], max(0, self.scale - 1)):
            if area.shape[0] < template.shape[0] or area.shape[1] < template.shape[1]:
                continue
            scores = cv2.matchTemplate(area, template, cv2.TM_CCOEFF_NORMED)
            _, best, _, (u, v) = cv2.minMaxLoc(scores)
            if best > peak_score:
                peak_score = float(best)
            if best < threshold:
                continue
            scores[max(0, v - 16):v + 17, max(0, u - 16):u + 17] = 0
            x = left + u + template.shape[1] // 2
            y = top + v + (0 if labels else 54)
            if scores.max() >= threshold or (found and (abs(x - found[1]) > 16 or abs(y - found[2]) > 16)):
                self.reason = '门标不唯一'
                self.template_score = round(peak_score, 3)
                return None
            if not found or best > found[0]:
                found = best, x, y, index
        if peak_score >= 0:
            self.template_score = round(peak_score, 3)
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
            cand_src = 'frame_portal' if current else ''
            if not current and self.compensate:
                current = _lit_portal(frame, x)
                if current:
                    cand_src = 'lit_portal'
            if not current:
                local = [p for p in _gold_openings(frame, max(0, x-370), max(0, top-100),
                                                   min(1920, x+370), 1020, 170, 510)
                         if abs(p[0]-x) <= 90 and p[1] <= top+20]
                if len(local) > 1:
                    return None
                current = local[0] if local else None
                if current:
                    cand_src = 'gold_opening'
            if not current:
                # 门楣丢失时，仅当原门未处于高可信门框或新门槛同向一致时才允许续走，否则先松键复核。
                return self._continue_threshold(frame)
            cx, cy, size = current
            # 低可信 _lit_portal 出现明显横移或试图覆盖高可信门框时，先松键复核防止漂移撞墙。
            if cand_src == 'lit_portal' and (abs(cx - x) > 55 or self.portal_confidence >= 4):
                self.reason = '门洞识别突变，松键复核'
                self.reject_reason = f'行进中拒绝低可信lit_portal({current})覆盖高可信门框({self.portal})'
                return None
            if (not 360 <= cx <= 1560 or abs(cx-x) > 90 or cy > top+20
                    or not width-25 <= size <= width+120):
                return None
            self.portal = current
            self.portal_source = cand_src or self.portal_source
            self.portal_ref_type = 'lintel'
            self.portal_confidence = 4 if cand_src in ('frame_portal', 'gold_opening') else 1
            if (self.compensate and size >= 235 and not self.crossing
                    and abs(cx-aim_x_for(65)) <= 52):
                self.crossing = True
            self.x, self.y = cx, cy
            self.reason = ''
            self.reject_reason = ''
            return self._portal_direction(walking=True)
        reach = 420 if turning else 80
        self.reason = '门标失配'
        found = self._locate(frame, reach)
        if not found:
            if walking and self.y <= 110 and self.reason == '门标失配':
                return self._continue_threshold(frame)
            return None
        _, x, y, index = found
        shift_dx = getattr(self, 'last_turn_dx', 0)
        expected_x = max(MIN_LABEL_X, min(1780, self.x + shift_dx))
        eff_reach = reach + min(220, abs(shift_dx))
        if abs(x - expected_x) > eff_reach or abs(y - self.y) > 80:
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

    def _portal_direction_for(self, portal, *, walking=False, ref_type='', mutate=True):
        cx, top, width = portal
        aim = portal_aim_x(portal, compensate=self.compensate)
        offset = cx - aim
        if self.compensate:
            margin = portal_tolerance(
                portal,
                compensate=True,
                walking=walking,
                kind=self.kind or '',
                correct_stall=self.correct_stall,
            )
            if self.kind == '光幕' and not self.correct_stall:
                # 短横移存在滑行。入口边缘之外先把镜头转正，穿门时只保持 W。
                if abs(offset) > margin:
                    if walking:
                        if mutate:
                            self.reason = '偏离已确认光幕'
                        return None
                    return '对准近门光幕', 'left_small' if offset < 0 else 'right_small'
            if abs(offset) > margin:
                if mutate:
                    self.portal_until = 0.
                if walking:
                    if mutate:
                        self.reason = '偏离门洞中线，松开前进重新对齐'
                    return None
                if top >= 610 and ref_type != 'upper_frame' and abs(offset) <= min(220, width * .98):
                    return '横移对准门洞', 'a' if offset < 0 else 'd'
                return '对准近门光幕', 'left_small' if offset < 0 else 'right_small'
        elif abs(offset) > 75 and not walking:
            return '对准近门光幕', 'left_small' if offset < 0 else 'right_small'
        if not walking and mutate:
            self.portal_until = monotonic() + 2.5
        return '靠近' + (self.kind or '战斗门'), 'w'

    def _portal_direction(self, *, walking=False):
        return self._portal_direction_for(self.portal, walking=walking, ref_type=self.portal_ref_type, mutate=True)

    @staticmethod
    def _portal_meta_for(portal, *, fallback_source=''):
        meta = last_portal_detail()
        if meta.get('portal') == portal and meta.get('source'):
            return meta
        cy = portal[1]
        default_ref = 'threshold' if cy >= 610 else 'lintel'
        default_src = fallback_source or ('threshold_opening' if cy >= 610 else 'frame_portal')
        default_conf = 1 if default_src == 'lit_portal' else (3 if cy >= 610 else 4)
        return {
            'portal': portal,
            'source': default_src,
            'ref_type': default_ref,
            'confidence': default_conf,
            'frame_box': None,
            'threshold_pos': portal if cy >= 610 else None,
            'evidence': '门洞光幕结构',
            'reject_reason': '',
        }

    def resume_threshold(self, frame, task):
        # 已复核选门提示、当前房号且未发现其他门标。唯一近景光幕或上半门框即可接手，
        # 不猜门型，不进入商店交互。外层仍需两帧同向和执行前新帧复核。
        portal = find_near_portal(frame, threshold=True, allow_upper_frame=True)
        meta = self._portal_meta_for(portal) if portal else last_portal_detail()
        is_upper = meta.get('ref_type') == 'upper_frame'
        if not portal or (portal[1] < 610 and not is_upper) or not 200 <= portal[0] <= 1720:
            return None
        self.kind = '光幕'
        self.x, self.y = portal[:2]
        self.portal = portal
        self.last_portal = portal
        self.portal_source = meta.get('source', '')
        self.portal_ref_type = meta.get('ref_type', '')
        self.portal_confidence = meta.get('confidence', 3)
        self.frame_box = meta.get('frame_box')
        self.threshold_pos = meta.get('threshold_pos')
        self.evidence_summary = meta.get('evidence', '')
        self.last_turn_px = 0
        self.post_reverse = False
        self.wide_recovery = False
        self.close_approach = True
        self.scale = 1
        self.template_reads = 0
        self.door_stage = '选门页唯一上半门框' if is_upper else '选门页唯一近景光幕'
        return self.follow_portal(frame)

    def follow_portal(self, frame):
        """已贴近门且文字移出顶边时，在确认 HUD 不变的前提下跟踪门洞并防止低可信候选拖漂。"""
        import cv2
        self.reason = '画面无效'
        self.reject_reason = ''
        self.target_change = ''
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
        allow_wide = bool(use_threshold and (self.wide_recovery or self.post_reverse))
        hint = None if allow_wide else (self.predicted_hint() if use_threshold else None)
        if allow_wide:
            portal = find_near_portal(frame, threshold=True, allow_upper_frame=True)
        elif hint is not None:
            portal = find_near_portal(frame, threshold=use_threshold, hint=hint)
        else:
            portal = find_near_portal(frame, threshold=use_threshold)
        fallback_src = ''
        if not portal and use_threshold:
            # 局部搜索失败时，若处于近门状态允许无偏置复核唯一上半门框（下半门槛被角色遮挡场景）。
            portal = find_near_portal(frame, threshold=True, allow_upper_frame=True)
        if not portal and use_threshold:
            ref_x = hint[0] if hint is not None else self.x
            portal = _lit_portal(frame, ref_x)
            if portal:
                fallback_src = 'lit_portal'
        if not portal:
            meta = last_portal_detail()
            self.reason = '近门不再可见'
            self.reject_reason = meta.get('reject_reason', '') or '未检测到有效门洞结构'
            return None
        meta = self._portal_meta_for(portal, fallback_source=fallback_src)
        new_src = meta.get('source', '')
        new_ref = meta.get('ref_type', '')
        new_conf = int(meta.get('confidence', 0))
        cx, cy, width = portal
        old_portal = self.portal
        old_x, old_y = getattr(self, 'x', None), getattr(self, 'y', None)
        old_ref = self.portal_ref_type or (('threshold' if old_portal[1] >= 610 else 'lintel') if old_portal else '')
        old_conf = self.portal_confidence or (3 if old_portal else 0)
        cand_action = self._portal_direction_for(portal, ref_type=new_ref, mutate=False)

        if self.compensate and self.kind:
            ref_x = hint[0] if (hint is not None and self.last_turn_px) else old_x
            dist = abs(cx - ref_x) if ref_x is not None else 0
            if dist > 150:
                can_relocate = bool(
                    self.close_approach and new_conf >= 3
                    and (allow_wide or new_src in ('upper_frame', 'geometric_frame'))
                )
                if not can_relocate:
                    self.reason = '光幕偏离原锁定门'
                    self.reject_reason = f'候选{portal}({new_src})偏离原锁定x={ref_x}达{cx - ref_x:+d}px，未覆盖'
                    return None
                self.target_change = f'{old_portal or (old_x, old_y)}->{portal}(宽域重定位:{new_src})'
        if self.compensate and not self.kind:
            self.reason = '没有原门锁定'
            return None

        # 区分门楣与门槛参照系：低可信候选试图单帧覆盖高可信目标并翻转动作方向时，先停住复核连续新帧。
        if self.compensate and old_portal is not None and not allow_wide:
            old_action = self._portal_direction_for(old_portal, ref_type=old_ref, mutate=False)
            downgrade = new_conf < old_conf
            cross_flip = old_conf >= 4 and old_ref and new_ref and new_ref != old_ref
            if (downgrade or cross_flip) and cand_action != old_action:
                pending = self._pending_portal
                same_pending = (
                    pending is not None
                    and pending[1] == new_ref
                    and pending[2] == cand_action
                    and abs(cx - pending[0][0]) <= 40
                )
                if not same_pending:
                    self._pending_portal = (portal, new_ref, cand_action)
                    self.reason = '门洞候选突变，等待连续帧复核'
                    self.reject_reason = (
                        f'拒绝单帧覆盖({old_ref or "无"}:{old_conf}->{new_ref}:{new_conf}，'
                        f'方向{old_action[1] if old_action else "无"}->{cand_action[1] if cand_action else "无"})'
                    )
                    return None
                self._pending_portal = None

        if not self.target_change and old_portal != portal:
            self.target_change = f'{old_portal or (old_x, old_y)}->{portal}'
        self.kind = self.kind or '战斗门'
        self.portal = portal
        self.last_portal = portal
        self.portal_source = new_src
        self.portal_ref_type = new_ref
        self.portal_confidence = new_conf
        self.frame_box = meta.get('frame_box')
        self.threshold_pos = meta.get('threshold_pos')
        self.evidence_summary = meta.get('evidence', '')
        self.last_turn_px = 0
        self.post_reverse = False
        self.wide_recovery = False
        self._pending_portal = None
        self.close_approach = True
        self.x, self.y = cx, cy
        self.reason = ''
        self.reject_reason = ''
        return self._portal_direction()
