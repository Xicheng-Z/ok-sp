"""历练战后奖励标记判断：仅消费帧和匹配回调，不发输入。"""
from functools import lru_cache
from pathlib import Path

from src.daily_flow.modules.training_vision import Scene
from src.resolution import BASE, source_size


def _right_chevron(mask):
    """确认朝右的白色尖括号，排除贴边亮块和反向箭头。"""
    import cv2
    count, _, stats, _ = cv2.connectedComponentsWithStats(mask.astype('uint8'), connectivity=8)
    if count != 2:
        return False
    x, y, w, h, area = stats[1]
    if not (5 <= x <= 12 and 8 <= y <= 17 and 6 <= w <= 14 and 9 <= h <= 19
            and 24 <= area <= 70):
        return False
    rows, cols = mask[y:y+h, x:x+w].nonzero()
    # 尖端在中段右侧，上下两臂都要回到左侧；横线、竖线和左箭头不成立。
    upper = cols[rows < max(2, h//4)]
    lower = cols[rows >= h-max(2, h//4)]
    middle = cols[(rows >= h//3) & (rows < h-h//3)]
    return bool(upper.size and lower.size and middle.size
                and upper.mean() <= middle.mean()-2.5
                and lower.mean() <= middle.mean()-2.5)


GLOW_SHAPES = ('training_mark_close', 'training_reward_side')
GLOW_BOX = (360, 140, 1560, 435)


def _outline(image):
    """去掉大片光晕，只留图标轮廓这样的细节。"""
    import cv2
    gray = cv2.cvtColor(image[:, :, :3], cv2.COLOR_BGR2GRAY).astype('float32')
    return gray - cv2.GaussianBlur(gray, (0, 0), 4)


def glow_marker(frame, templates):
    """奖励自身强光把图标冲白时，按轮廓找它。两种形态须落在同一处，且明显高于画面其他位置。

    实机 6 帧：图标处 0.77～0.89，其余位置最高 0.32，而原匹配只有 0.49～0.72。"""
    import cv2
    x, y, r, b = GLOW_BOX
    area = _outline(frame[y:b, x:r])
    points = []
    for template in templates:
        best = None
        for scale in (1., .97, 1.03):
            shape = template if scale == 1. else cv2.resize(template, None, fx=scale, fy=scale,
                                                            interpolation=cv2.INTER_AREA)
            score = cv2.matchTemplate(area, _outline(shape), cv2.TM_CCOEFF_NORMED)
            _, top, _, at = cv2.minMaxLoc(score)
            if best is None or top > best[0]:
                best = top, at, score, shape.shape
        top, at, score, (h, w) = best[0], best[1], best[2], best[3][:2]
        if top < .70:
            return None
        score = score.copy()
        cv2.rectangle(score, (at[0]-30, at[1]-30), (at[0]+30, at[1]+30), 0, -1)
        if score.max() > top - .25:
            return None
        points.append((x+at[0]+w//2, y+at[1]+h//2))
    one, two = points
    return one if max(abs(p-q) for p, q in zip(one, two)) <= 6 else None


def mark_shape(frame, template, box):
    """宝箱图标只比自身，不比背后的画面：路人的白衣服正好在后面时，整块模板只有 0.5～0.8。

    实机录像 15 帧图标处都在 0.94 以上（4K，另缩到 2K、1K）；没有图标的街景和战斗 519 帧最高 0.40。"""
    import cv2
    import numpy as np
    gray = cv2.cvtColor(template[:, :, :3], cv2.COLOR_BGR2GRAY)
    outline, _ = cv2.findContours(cv2.dilate((gray > 165).astype('uint8'), np.ones((3, 3), 'uint8')),
                                  cv2.RETR_EXTERNAL, cv2.CHAIN_APPROX_NONE)
    inside = cv2.drawContours(np.zeros_like(gray), outline, -1, 1, -1)

    def best(image, icon, mask):
        score = cv2.matchTemplate(image, icon, cv2.TM_CCOEFF_NORMED, mask=mask)
        score[~(np.abs(score) <= 1.001)] = -1  # 纯色处算出来的不是有效分数
        _, top, _, at = cv2.minMaxLoc(score)
        return top, at

    def enlarged(image, how=cv2.INTER_CUBIC):
        return cv2.resize(image, None, fx=4, fy=4, interpolation=how)

    x, y, r, b = box
    area = cv2.cvtColor(frame[y-4:b+4, x-4:r+4, :3], cv2.COLOR_BGR2GRAY)
    _, (u, v) = best(area[4:-4, 4:-4], gray, inside)
    h, w = gray.shape
    # 图标只有四十来像素，差半个像素就掉分：找到最像的一处后，两边都放大 4 倍再比。
    top, _ = best(enlarged(area[v:v+h+8, u:u+w+8]), enlarged(gray), enlarged(inside, cv2.INTER_NEAREST))
    return (x+u+w//2, y+v+h//2) if top >= MARK_SHAPE else None


MARK_SHAPE = .90


def key_inside(frame, template, area=(310, 25, 365, 88), rows=slice(3, -3), cols=slice(3, -3), size=1.):
    """键帽模板外圈带着原来的背景色，换了背景就对不上。只比不透明的键帽内部，门槛反而提高。默认找左上角 H 键。
    size：画面上的键帽是模板的几倍大。"""
    import cv2
    if source_size()[0] < BASE[0]:
        # 小窗口的画面是放大来的，字边发虚：模板也柔化一下再比，门槛不变。真实 720p 窗口里 F 键的得分升 0.02 以上。
        template = cv2.GaussianBlur(template, (0, 0), .65)
    # 键帽只有二十多像素，差半个像素就掉分：两边都放大 4 倍再对齐。实机 18 帧在强光内外都是 0.97。
    x, y, r, b = area
    crop = cv2.resize(frame[y:b, x:r, :3], None, fx=4, fy=4, interpolation=cv2.INTER_CUBIC)
    inner = template[rows, cols, :3]
    return any(cv2.matchTemplate(crop, cv2.resize(inner, None, fx=4*size*s, fy=4*size*s, interpolation=cv2.INTER_CUBIC),
                                 cv2.TM_CCOEFF_NORMED).max() >= KEY_INSIDE for s in (1., 1.02, .98))


KEY_INSIDE = .93


def hud_key(frame, features, name='hud_h'):
    """整块 H 或 Tab 模板没过线时的补充判断：键帽底板半透明，多云天空或强光会拉低整块得分。"""
    feature = getattr(features, 'feature_dict', {}).get('sp_auto_'+name)
    if name == 'hud_tab' and feature is not None:
        # Tab 外框更宽，只比中间的字。720p 整块 0.737，去掉四边后 0.957。
        return key_inside(frame, feature.mat, (1812, 1018, 1873, 1058), slice(4, -4), slice(4, -4))
    return feature is not None and key_inside(frame, feature.mat)


def prompt_key(frame, template):
    """画面中间的交互 F 键：退出历练后白色沙漏底座正好在键帽后面，整块模板只有 0.74。
    只比中间 22 像素，外沿会透进后面的颜色。旅馆录像里停稳的 F：4K、2K 0.98，1080p 0.94 以上，720p 0.96 以上；
    照样子改成 E 的最高 0.91，没有提示的最高 0.75。"""
    return key_inside(frame, template, (896, 504, 986, 628), slice(5, 27), slice(6, 28))


@lru_cache(maxsize=1)
def _f_key():
    import cv2
    import numpy as np
    path = Path(__file__).resolve().parents[3]/'assets/templates/sp_auto_training_reward_f_1920x1080_928_548.png'
    image = cv2.imdecode(np.fromfile(path, np.uint8), cv2.IMREAD_COLOR)
    if image is None:
        raise RuntimeError('缺少按键模板 training_reward_f')
    return image


def f_prompt(frame):
    """交互提示的按键是不是 F，给靠文字认提示的地方用：孤立的一个 F，文字识别常常漏掉（旅馆红毯上只有 0.68 分）。"""
    return getattr(frame, 'shape', ())[:2] == (1080, 1920) and prompt_key(frame, _f_key())


def button_key(frame):
    """旅馆选牌、重塑页右下角「F 确认」的按键是不是 F：和交互提示是同一个图案，小一成。
    录像里 4K、2K 0.98，1080p、720p 0.97；照样子改成 E 的最高 0.90，没有键的最高 0.71。"""
    return key_inside(frame, _f_key(), (1670, 969, 1712, 1009), slice(5, 27), slice(6, 28), .9)


def observe_reward_marker(frame, hit, edge_hit=None, evidence=None, *, near_hint=None, glow=None, bright_key=None,
                          shape=None):
    def observed(source, point):
        if evidence is not None and point:
            evidence[source] = tuple(map(int, point))
        return point
    edge_hit = edge_hit or hit
    def world(find):
        return (find('hud_h',310,25,365,88,.84)
                and (find('hud_alt',1780,77,1895,135,.81) or find('hud_esc',1780,77,1895,135,.81)))

    # 靠近奖励时光晕会罩到左上角的 H：改比键帽内部，并要求右上角 Alt 很清楚。
    original_world = world(hit) or bool(
        bright_key is not None and hit('hud_alt',1780,77,1895,135,.90) and bright_key())
    gray_world = original_world or world(edge_hit)
    # The fallback may only propose a bounded edge turn. It never supplies
    # the movement or claim UI state, and still needs both world HUD anchors.
    weak_edge_world = (edge_hit('hud_h',310,25,365,88,.75)
                       and edge_hit('hud_alt',1780,77,1895,135,.76))
    # A front-facing reward icon is distinct from the directional HUD.
    # Keep the fallback local to the center and require both shapes and HUD anchors.
    center = None
    if (gray_world or weak_edge_world
            or (edge_hit('hud_h',310,25,365,88,.70) and edge_hit('hud_alt',1780,77,1895,135,.75))):
        front = edge_hit('training_mark', 780,140,1140,330,.79)
        close = edge_hit('training_mark_close', 780,140,1140,330,.75) if front else None
        if front and close and max(abs(a-b) for a,b in zip(front,close)) <= 4:
            center = observed('in_frame_confirmed', front)
    if not gray_world and not weak_edge_world:
        return Scene('reward_walk') if center else Scene()
    def edge(box):
        # Require both reward shapes on the very same icon. A quest diamond
        # can have a direction arrow as well; the arrow alone is not evidence.
        side = edge_hit('training_reward_side', *box, .82)
        marker = edge_hit('training_mark', *box, .88) if side else None
        return marker if marker and max(abs(a-b) for a,b in zip(side,marker)) <= 6 else None

    # Mirror the extra padding at the inward boundary so neither side clips the icon.
    left_box, right_box = (155,300,372,585), (1548,300,1765,585)

    def weak_edge(box):
        points = (edge_hit('training_reward_side', *box, .69),
                  edge_hit('training_mark', *box, .72),
                  edge_hit('training_mark_close', *box, .67))
        return points[1] if all(points) and all(
            max(abs(a-b) for a,b in zip(points[0], point)) <= 6 for point in points[1:]) else None

    left = observed('edge_left_strong', gray_world and edge(left_box))
    right = observed('edge_right_strong', gray_world and edge(right_box))
    if weak_edge_world:
        left = left or observed('edge_left_weak', weak_edge(left_box))
        right = right or observed('edge_right_weak', weak_edge(right_box))
    side = observed('side_candidate', hit('training_reward_side', 1510,305,1700,495,.82))
    if shape is not None and not (left or right):
        # 图标后面是白衣服、亮墙时，上面几种整块比对时有时无。
        left = observed('edge_left_shape', shape(left_box))
        right = None if left else observed('edge_right_shape', shape(right_box))

    def inner():
        point = (observed('in_frame_mark', hit('training_mark', 360,140,1560,435,.88))
                 or observed('in_frame_close', hit('training_mark_close', 360,140,1560,435,.90)))
        # 左右各放宽一点，和两侧屏边的范围接上。
        return point or shape is not None and observed('in_frame_shape', shape((328,140,1592,435)))

    # Evidence only: a screen-edge vote can otherwise hide an in-frame match.
    # Do not use this extra observation to alter control decisions.
    marker = inner() if evidence is not None else None
    if left and (right or side):
        return Scene()
    if center:
        return Scene('reward_walk', reward_marker=center if original_world else None)
    if left:
        return Scene('reward_left_edge', reward_edge=left)
    if not original_world:
        return Scene('reward_right_edge', reward_edge=right) if right else Scene()
    if side:
        x, y = side
        box = x+18, y-24, x+48, y+15
        arrow = (hit('training_reward_right', *box, .70)
                 or hit('training_reward_arrow', *box, .70))
        white = frame[y-23:y+12,x+20:x+47,:3].min(axis=2) > 220
        if arrow and 18 <= white.sum() <= 86:
            return Scene('reward_right_edge', reward_edge=side)
        # 低对比背景仅放行高置信奖励图标旁的右箭头。沿用逐帧复核，
        # 只确认屏边右转，不据此前进、交互或领取。
        if (hit('training_reward_side', 1510,305,1700,495,.88) == side
                and _right_chevron(white)
                and hit('training_reward_right', *box, .63)):
            return Scene('reward_right_edge', reward_edge=side)
        if right:
            return Scene('reward_right_edge', reward_edge=right)
        # The original world HUD is confirmed, but the candidate is not.
        return Scene('reward_search_world')
    if right:
        return Scene('reward_right_edge', reward_edge=right)
    # 图标进视野后跟随其横向位置。只在正前方短按 W，绝不以等待时长推算移动。
    if evidence is None:
        marker = inner()
    if not marker and near_hint is not None and original_world:
        # 只复查同轮最近确认的近点。强光下两个不同形态模板必须落到同一局部位置。
        x, y = near_hint
        box = (max(665,x-180), max(135,y-140), min(1255,x+180), min(435,y+125))
        try:
            close = edge_hit('training_mark_close', *box, .64)
            side_mark = edge_hit('training_reward_side', *box, .72) if close else None
        except RuntimeError:
            close = side_mark = None  # 多个候选，不借机走动。
        if close and side_mark and max(abs(a-b) for a,b in zip(close,side_mark)) <= 6:
            observed('near_same_two_shapes', close)
            return Scene('reward_adjacent', reward_marker=close, reward_recovered=True)
    if not marker and glow is not None:
        marker = observed('in_frame_glow', glow())
    if not marker:
        return Scene('reward_world')
    dx = marker[0]-960
    if abs(dx) <= 180:
        return Scene('reward_walk', reward_marker=marker)
    if near_hint is not None and original_world and abs(dx) <= 295 and (
            abs(marker[0]-near_hint[0]) <= 180 and abs(marker[1]-near_hint[1]) <= 140):
        return Scene('reward_adjacent', reward_marker=marker)
    turn = 'right' if dx > 0 else 'left'
    return Scene('reward_'+turn+('_small' if abs(dx) < 340 else '_far'), reward_marker=marker)
