"""国服皇家骑术竞技赛入口。仅给当前已确认页面的下一步，不操作窗口。

只前往设置中选定的奖励赛道（默认白日大道教堂北区）。传送前核对右侧详情的
赛道名和地区，其他赛道或缺少该赛道的授权模板时不输入。
"""
from src.daily_flow.modules import riding_tracks
from src.daily_flow.modules.riding import _menu
from src.daily_flow.modules.riding_tracks import EVIDENCE, LOCK_BOX, NAV_DISTRICT_BOX, REWARD

NEEDS = tuple('ride_nav_' + key for key in (
    'places', 'target', 'first', 'chosen', 'district', 'travel',
    'floating', 'race', 'floating_close', 'race_close', 'key', 'talk', 'join', 'leave',
))
AREAS = {'course': (114, 309, 363, 354), 'travel': (1520, 954, 1721, 1021)}


def _map(frame, hit, track):
    # 活动列表和「快速移动」在各赛道间共用，必须先核对右侧详情。
    ev = EVIDENCE[track.id]
    if ev.nav_row_box is None:
        return None
    search, text, mark = ev.nav_row_box
    target = hit(ev.nav_row, *search)
    # 详情标题须唯一：只显示一条赛道才可继续。
    shown = [t for t in REWARD if hit(EVIDENCE[t.id].nav_title, *EVIDENCE[t.id].nav_title_box)]
    if not target or len(shown) != 1:
        return None
    l, t, r, b = text
    if (frame[t:b, l:r, :3].min(axis=2) > 169).sum() < 285:
        return None
    if shown[0] is not track:
        return 'course', target
    if not hit(ev.nav_district, *NAV_DISTRICT_BOX):
        return None
    # 右侧详情会滑入。等所选行的选中框和底部按钮亮起。
    l, t, r, b = mark
    if (frame[t:b, l:r, :3].min(axis=2) > 151).sum() < 330:
        return None
    travel = hit('ride_nav_travel', 1510, 951, 1730, 1023, .86)
    if travel and (frame[970:1008, 1560:1675, :3].min(axis=2) > 168).sum() > 240:
        return 'travel', travel
    return None


def _near(frame, task, hit, track):
    # 传送点在接待员正前方。两行浮标同时存在才允许短距离向前。
    ev = EVIDENCE[track.id]
    if ev.floating_box is None:
        return False
    for course, event, box in zip(ev.floating, ('ride_nav_race', 'ride_nav_race_close'), ev.floating_box):
        title = hit(course, *box, threshold=.80)
        label = hit(event, *box, threshold=.80)
        if title and label:
            return abs(title[0]-label[0]) < 12 and 29 <= label[1]-title[1] <= 49
    # 接近时字号连续变化，复核两行完整文字，不根据已走时长推测距离。
    if not callable(getattr(task, 'ocr', None)):
        return False
    seen = task.ocr(frame=frame[:, :, :3], x=486/1920, y=110/1080,
                    to_x=958/1920, to_y=330/1080, threshold=.90)
    return [''.join(word.name.split()) for word in seen] == [track.title, '皇家骑术竞技赛']


def step(frame, task, hit):
    if frame is None or frame.shape[:2] != (1080, 1920):
        return None

    def find(name, x, y, r, b, threshold=.90):
        return hit('ride_nav_'+name, x, y, r, b, threshold=threshold)

    track = riding_tracks.of(task)
    if track is None:
        return None
    from src.daily_flow.modules.pc_ui import activity_hud
    hud = activity_hud(frame, task, hit, .84)
    title = hit('ride_title', 73, 25, 341, 112)
    if find('places', 55, 123, 250, 194):
        if hud or title:
            return None
        locked = EVIDENCE[track.id].locked
        if locked and hit(locked, *LOCK_BOX):
            raise RuntimeError(f'赛道 {track.code}（{track.title}）未解锁，未传送')
        gaps = riding_tracks.nav_gaps(track)
        if gaps:
            raise RuntimeError(f'赛道 {track.code}（{track.title}）缺少{"、".join(gaps)}的画面证据，未传送；'
                               '请先前往该赛道接待员附近或赛前页再启动')
        return _map(frame, hit, track)
    if title:
        if hud:
            return None
        # 赛前列表和地图活动地点是两个不同页面。确认页或明确的停止原因都交给比赛流程。
        view = _menu(frame, lambda name, *args: hit('ride_'+name, *args), track)
        return ('ready', None) if view.get('click') or view.get('page') == 'stuck' else None

    key = find('key', 914, 495, 980, 596, .82)
    talk = find('talk', 981, 528, 1280, 604)
    join = find('join', 984, 488, 1283, 559)
    leave = find('leave', 980, 566, 1150, 639)
    if key or talk or join or leave:
        # 第一次 F 在对话气泡旁，第二次 F 只接受「参加皇家骑术竞技赛」的上行。
        if not key or bool(talk) == bool(join) or abs(key[1]-(talk or join)[1]) > 5:
            return None
        if hud and talk and not leave and (frame[546:582, 1006:1216, :3].min(axis=2) > 169).sum() > 270:
            return 'talk', 'f'
        if not hud and join and leave and 65 <= leave[1]-join[1] <= 85:
            if (frame[509:545, 1009:1251, :3].min(axis=2) > 169).sum() > 480:
                return 'join', 'f'
        return None

    # F 淡入的第一帧尚不可交互，先停止移动。
    if hud and not find('key', 914, 495, 980, 596, .72) and _near(frame, task, hit, track):
        return 'near', 'w'
    return None
