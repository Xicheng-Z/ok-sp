"""按所选历练定位目标。地图只接受直达入口。"""
from src.daily_flow.modules.training_catalog import GROUPS, category, list_target
from src.daily_flow.modules.training_vision import Scene, _balance, _read

TARGET = '历练目标'
OFF = '不刷'
EXERCISE = '实战锻炼'

# 不按某个账号的传送状态筛选。周本的 60 精力编队页不套用普通副本结算。
TARGETS = tuple(name for group, names in GROUPS.items() if group != '重案回顾' for name in names)
_MAP_TEMPLATES = {EXERCISE:'map', '燃烧实验':'flame_map', '重力实验':'gravity_map',
                  '狼王的狩猎':'wolf_map', '乱党的骚动':'riot_map'}


def indirect(hit):
    return bool((hit('training_notice', 878, 360, 1046, 476, .86)
                 and hit('training_indirect', 655, 463, 1265, 591, .86))
                or (hit('training_track', 1664, 940, 1842, 1032, .85)
                    and hit('training_nearby', 1396, 940, 1595, 1032, .85)))


def direct(frame, hit):
    # 「前往 / 追踪」与「快速移动」在同一底栏。只接受完整的一枚长按钮。
    if indirect(hit):
        return None
    button = hit('training_travel', 1490, 932, 1793, 1035, .84)
    if (button and hit('training_direct_left', 1385, 943, 1496, 1040, .78)
            and hit('training_direct_right', 1755, 942, 1888, 1040, .78)
            and (frame[975:1000, 1460:1540, :3].min(axis=2) > 153).mean() > .80):
        return button


def _near_clock(frame):
    """滚石入口近景。只提供门体证据，不能据此选副本或交互。"""
    import cv2
    import numpy as np
    if frame is None:
        return False
    area = frame[:770, 400:1100, :3]
    bright = ((area.min(axis=2) > 177) & (area[:, :, 0] >= area[:, :, 2])).astype(np.uint8)
    mask = cv2.dilate(bright, np.ones((5, 5), np.uint8))
    parts = cv2.connectedComponentsWithStats(mask)[2][1:]
    large = [box for box in parts if box[4] > 35000]
    if len(large) != 1:
        return False
    x, y, w, h, _ = large[0]
    if not (250 <= w <= 390 and 555 <= h <= 755 and y <= 90 and 675 <= 400+x+w/2 <= 865):
        return False
    # 上檐与底座横贯门体，中间是两条细长立柱，钟摆两侧应大部分透空。
    door = mask[:, x:x+w]
    columns = door[310:480].mean(axis=0)
    return bool(door[60:170].mean(axis=1).max() > .68
                and door[510:660].mean(axis=1).max() > .60
                and columns[:w//3].max() > .70 and columns[2*w//3:].max() > .85
                and columns[w//3:2*w//3].mean() < .55)


def recognize(frame, task, hit, target, *, bright_key=None):
    if target not in TARGETS or indirect(hit):
        return Scene()

    def words(box):
        if not callable(getattr(task, 'ocr', None)):
            return ()
        return tuple(w.text.strip().replace(' ', '') for w in _read(task,frame,box))

    if hit('training_heading', 560,182,784,290,.90):
        step = list_target(frame, hit, target, read=lambda box: [
            (w.text.strip().replace(' ', ''), round(w.x*1920), round(w.y*1080)) for w in _read(task, frame, box)]
            if callable(getattr(task, 'ocr', None)) else [])
        if step:
            return Scene(*step, _balance(task,frame,1571))
        return Scene()

    if hit('training_travel_cost', 1482,851,1779,962,.86):
        point = direct(frame, hit)
        if point:
            marker = _MAP_TEMPLATES.get(target)
            title = marker and hit('training_'+marker,1362,14,1646,114,.90)
            if title or words((1412,33,1614,92)) == (target,):
                return Scene('travel',point)
        return Scene()

    # H 键底板半透明，亮色天空下整块模板会不过线，改比键帽内部。
    if hit('hud_h',310,25,365,88,.84) or bright_key and bright_key():
        # 传送后只允许朝正前方的同名、同分类标记短距离接近。
        if target == EXERCISE and any(
                hit('training_'+key,641,221,1055,473,.76)
                for key in ('gate','gate_med','gate_mid','gate_walk','gate_near','portal1','portal2')):
            return Scene('gate_walk')
        group = category(target)
        if target == '滚石的炮火' and callable(getattr(task, 'ocr', None)):
            # 接近时两行一起向屏顶移动。用同一帧的完整纵向范围，避免裁掉其中一行。
            rows = _read(task, frame, (641,0,1056,464))
            if tuple(w.text.strip().replace(' ', '') for w in rows) == (target, group):
                name, kind = rows
                if 15 <= (kind.y-name.y)*1080 <= 42 and abs(kind.x-name.x)*1920 <= 24:
                    return Scene('gate_walk', gate_at_top=name.y*1080 <= 100)
            elif not rows and _near_clock(frame):
                return Scene('gate_clock')
        elif words((641,214,1056,464)) == (target, group):
            return Scene('gate_walk')
    return Scene()
