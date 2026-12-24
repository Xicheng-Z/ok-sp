"""简中 PC 咖啡工坊地图与到店导航。仅返回当前画面的动作，交互由原 Player 接管。"""

from src.daily_flow.modules.training_reward_vision import f_prompt, key_inside

NEEDS = tuple('coffee_nav_' + key for key in (
    'map', 'location', 'pin', 'travel', 'cup', 'counter', 'cup_near', 'counter_near',
))
AREAS = {'travel': (1370, 930, 1850, 1050)}
# 基准画面中正对柜台时杯子的横坐标范围。
CENTER = (807, 855)
# 以下为 AI 默认值，实际步长与镜头偏移待维护者实机补测：宽范围找柜台的区域（以正前方为中心左右各约 400 像素）、
# 横移后至少靠近的像素数、连续无进展次数、纠偏总次数与总秒数。
WIDE = (431, 200, 1231, 488)
STALL_PX, STALL_CAP, ALIGN_CAP, ALIGN_SECONDS = 6, 2, 6, 30
# 静止画面中同一柜台的识别抖动（像素）：连续两帧在此范围内且方向相同即视为稳定。AI 默认值。
STEADY_PX = 4
KEY_BOX, HINT_BOX = (903, 529, 982, 600), (986, 526, 1170, 602)


def enter_prompt(frame, task, hit):
    """柜台前的「F 咖啡工坊」，返回 (F 键, 文字) 的位置。导航停步和进店按 F 共用，免得一边认得、一边认不得。

    整块模板带着透出来的背景，图标和字的间距随分辨率也差一点：4K、2K 只有 0.91～0.92，缩到 720p 时 F 键 0.89。
    差一点到 0.90 的，再单看键帽内部和「工坊」两个字，门槛 0.93：各种尺寸都在 0.94 以上，别的提示最高 0.51。"""
    def lettering(frame):
        features = getattr(getattr(task, 'executor', None), 'feature_set', None)
        feature = getattr(features, 'feature_dict', {}).get('sp_auto_coffee_enter_hint')
        return feature is not None and key_inside(frame, feature.mat, HINT_BOX, slice(8, 36), slice(90, 134))

    def find(name, box, near, inside):
        point = hit(name, *box, threshold=.90)
        if not point and (point := hit(name, *box, threshold=near)) and not inside(frame):
            return None
        return point

    key = find('coffee_enter_key', KEY_BOX, .78, f_prompt)
    hint = key and find('coffee_enter_hint', HINT_BOX, .85, lettering)
    if (hint and abs(key[1]-hint[1]) <= 5 and 128 <= hint[0]-key[0] <= 141
            and (frame[544:587, 1012:1147, :3].min(axis=2) > 175).sum() >= 175):
        return key, hint
    return None


def step(frame, task, hit):
    if frame is None or frame.shape[:2] != (1080, 1920):
        return None

    title = hit('coffee_nav_map', 1314, 10, 1625, 106)
    pin = hit('coffee_nav_pin', 43, 213, 264, 305)
    hud = hit('hud_h', 310, 25, 365, 88, threshold=.84)
    if title or pin:
        # 左侧活动和右侧详情须同时指向临河区咖啡工坊。按钮按下或地图切换时文字变暗。
        if hud or not (title and pin and hit('coffee_nav_location', 1341, 106, 1630, 160)):
            return None
        travel = hit('coffee_nav_travel', *AREAS['travel'])
        if travel and (frame[962:1018, 1520:1710, :3].min(axis=2) > 177).sum() >= 300:
            return 'travel', travel
        return None

    if not hud:
        return None
    if (hit('coffee_enter_key', *KEY_BOX, threshold=.78)
            or hit('coffee_enter_hint', *HINT_BOX, threshold=.85)):
        # 提示出现即停止移动。实际按 F 仍由 Player 连续两帧复核，导航层不按键。
        return ('ready', None) if enter_prompt(frame, task, hit) else None

    # 角色和镜头高度会让整块标记上下移动，店名跟随杯子找。远近两套标记都在同一宽范围里找，
    # 先核对全部可见候选，再决定前进或纠偏：只有一个可靠柜台时才移动。
    reliable, loose = [], []
    for suffix in ('', '_near'):
        cup = hit('coffee_nav_cup'+suffix, *WIDE, threshold=.85)
        if cup:
            (reliable if _counter(hit, suffix, cup) else loose).append(cup[0])
    # 另一套模板指向别处（无论店名是否对得上）都视为第二个目标，停止。
    # 同列但店名对不上的杯子是同一柜台换了比例，沿用原来的容忍。
    if not reliable or any(abs(x-reliable[0]) > 8 for x in reliable+loose):
        return None
    x = reliable[0]
    if CENTER[0] <= x <= CENTER[1]:
        return 'approach', 'w'
    # 柜台在正前方左侧时向左横移，右侧时向右横移，画面中的柜台随之移回正前方。
    return 'align', ('a' if x < CENTER[0] else 'd', x)


def _counter(hit, suffix, cup):
    x, y = cup
    text = hit('coffee_nav_counter'+suffix, x-58, y+30, x+58, y+92, threshold=.82)
    return bool(text and abs(x-text[0]) <= 8 and 53 <= text[1]-y <= 69)


def steady(previous, current):
    """纠偏时连续两帧是否指向同一柜台：方向相同、横坐标相差不超过 STEADY_PX。其余情况仍要求完全一致。"""
    if current == previous:
        return True
    if not (previous and current and previous[0] == current[0] == 'align'):
        return False
    (side0, x0), (side1, x1) = previous[1], current[1]
    return side0 == side1 and abs(x0-x1) <= STEADY_PX


def offset(x):
    """杯子横坐标距正前方范围的像素数；左负右正，范围内为 0。"""
    return x-CENTER[0] if x < CENTER[0] else x-CENTER[1] if x > CENTER[1] else 0


class Aligner:
    """记录咖啡柜台的横向纠偏。每次横移后，用下一次稳定的新画面核对效果。

    跨到另一侧、偏差增大或连续无进展即停止，不来回横移；次数和总耗时都有上限。"""

    def __init__(self):
        self.pending = None
        self.count = self.stalls = 0
        self.began = None

    def check(self, key, target, now):
        if self.pending and key in ('align', 'approach'):
            side, before = self.pending
            self.pending = None
            if key == 'approach':
                self.stalls = 0
            else:
                was, now_off = abs(offset(before)), abs(offset(target[1]))
                if target[0] != side:
                    return f'纠偏后咖啡柜台越过正前方（{before}→{target[1]}），已停止以免来回横移'
                if now_off > was+STALL_PX:
                    return f'纠偏后咖啡柜台偏差增大（{before}→{target[1]}），已停止'
                self.stalls = self.stalls+1 if was-now_off < STALL_PX else 0
                if self.stalls >= STALL_CAP:
                    return f'纠偏连续 {self.stalls} 次无进展（{before}→{target[1]}），已停止'
        if key == 'align':
            if self.count >= ALIGN_CAP:
                return f'咖啡柜台纠偏已达 {ALIGN_CAP} 次，仍未对正，已停止'
            if self.began is not None and now-self.began >= ALIGN_SECONDS:
                return f'咖啡柜台纠偏超过 {ALIGN_SECONDS} 秒，仍未对正，已停止'
        return None

    def moved(self, target, now):
        self.pending = target
        self.count += 1
        if self.began is None:
            self.began = now
