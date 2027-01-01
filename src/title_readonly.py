"""本机与子会话共用的标题页和任务起始页识别。只读传入帧，点击和等待由各入口处理。"""

TITLE_OCR_THRESHOLD = 0.8
TITLE_ENTRY_CENTER = (960, 660)
TITLE_LOAD_TIMEOUT = 300.0
YOUNG_PROCESS = 120  # 进程启动不到这么多秒时，认不出的画面按加载处理
TITLE_BUTTON_TEXT = ('公告', '设置', '登出', '退出', '修复', '注销')

# 「提示 / 更新已完成，请重新启动游戏 / 确认」单按钮弹窗（1920×1080 像素坐标）。
# 依据 1280×720 实机截图归一化后的文字框：标题 (934,375,60×36)、正文 (816,522,288×26)、确认 (940,697,46×32)。
UPDATE_RESTART_TITLE = '提示'
UPDATE_RESTART_BODY = '更新已完成,请重新启动游戏'
UPDATE_RESTART_BUTTON = '确认'
UPDATE_DIALOG_AREA = (420, 320, 1500, 820)


def _valid_frame(frame):
    if frame is None or getattr(frame, 'shape', (0, 0))[:2] != (1080, 1920):
        return None
    if getattr(frame, 'ndim', 0) != 3 or frame.shape[2] < 3:
        return None
    return frame[..., :3]


def _read_ocr_boxes(pixels, task):
    """先排除已知游戏内画面，再执行整帧 OCR。返回 ('game'|'failed'|'ok', boxes)。"""
    from src.daily_flow.template_match import Feature, unique_hit
    features = getattr(getattr(task, 'executor', None), 'feature_set', None)
    if features is not None:
        # Any already-known gameplay page (HUD/menu/dialog) wins; never click there.
        for key, box in (('hud_h', (310, 25, 365, 88)), ('hud_esc', (1780, 77, 1895, 135)),
                         ('menu_anchor', (250, 255, 475, 355)),
                         ('menu_label', (490, 568, 632, 644)),
                         ('hud_tab', (1780, 1008, 1895, 1069)),
                         ('hud_tab', (1780, 966, 1895, 1027)),
                         ('obtained', (874, 182, 1046, 284)),
                         ('close_text', (814, 932, 1106, 1030))):
            spec = Feature('sp_auto_' + key, tuple(value / size for value, size in
                                                     zip(box, (1920, 1080, 1920, 1080))))
            try:
                if unique_hit(pixels, features, spec, 0.82):
                    return 'game', ()
            except Exception:
                # A broken/ambiguous gameplay guard must not fall through to a click.
                return 'failed', ()
    from ok.task.exceptions import FinishedException, TaskDisabledException
    try:
        boxes = task.ocr(frame=pixels, threshold=TITLE_OCR_THRESHOLD, log=False, screenshot=False)
    except (FinishedException, TaskDisabledException):
        raise
    except Exception:
        return 'failed', ()
    return 'ok', tuple(boxes or ())


def title_screen(frame, task):
    """Read the title/announcement screen from pixels only: (state, OCR boxes).

    state 为 title、game（已知的游戏画面）、other（其他画面）、unreadable（黑屏、尺寸不对）或 failed（模板或 OCR 出错）。
    """
    pixels = _valid_frame(frame)
    if pixels is None:
        return 'unreadable', ()
    import numpy as np
    # A black/loading/cutscene frame has no title UI; never click it.
    if int(pixels.max()) < 8 or float(np.std(pixels)) < 8.0 or float(np.mean(pixels)) < 8.0:
        return 'unreadable', ()
    status, boxes = _read_ocr_boxes(pixels, task)
    if status != 'ok':
        return status, ()
    texts = []
    for item in boxes:
        name = getattr(item, 'name', None)
        if isinstance(name, str) and name.strip():
            texts.append(name.strip())
    if not texts:
        return 'other', boxes
    diagnostics = sum(1 for text in texts if any(token in text for token in ('批准文号', '出版物号', '著作权人', '适龄提示')))
    title = sum(1 for text in texts if '白银之城' in text)
    right_edge = 0
    for item in boxes:
        name = getattr(item, 'name', '').strip() if isinstance(getattr(item, 'name', None), str) else ''
        left = int(getattr(item, 'x', 0) or 0)
        width = int(getattr(item, 'width', 0) or 0)
        if any(name.startswith(label) for label in TITLE_BUTTON_TEXT):
            if left >= 1700 or left + width >= 1750:
                right_edge += 1
    # Real title OCR: 5 right-edge menu labels plus 2 legal lines and the title.
    # Requiring the right-edge menu makes a loading/splash logo insufficient.
    if right_edge >= 2 and diagnostics >= 1 and (title >= 1 or right_edge >= 3):
        return 'title', boxes
    return 'other', boxes


def global_title_target(boxes):
    """按简中标题和侧栏识别。区服栏只核对布局，不匹配区服名称。"""
    labels = set()
    logo = None
    server_labels = 0
    prompts = []
    for b in boxes:
        raw_name = getattr(b, 'name', None)
        if not isinstance(raw_name, str):
            continue
        name = ''.join(raw_name.split())
        if not name:
            continue
        x, y = b.x + b.width / 2, b.y + b.height / 2
        if name.upper() == 'CLICKTOSTART':
            prompts.append(b)
        elif 1800 < x < 1910 and 210 < y < 620 and name in ('公告', '设置', '登出', '修复'):
            labels.add(name)
        elif (860 < x < 1060 and 850 < y < 920 and 0 < b.width <= 360 and 0 < b.height <= 50):
            server_labels += 1
        elif 820 < x < 1100 and 400 < y < 560 and name in ('白银之城', '日银之城'):
            if logo is not None:
                return None, None
            logo = b
        elif b.x < 1650 and b.x + b.width > 270 and b.y < 975 and b.y + b.height > 140:
            return None, None
    if server_labels > 1 or len(labels) != 4 or logo is None:
        return None, None
    # 标题特效下大字「白」会被读成「日」。仅在区服栏和开始提示同时可见时接受，不能据此唤醒。
    if ''.join(logo.name.split()) == '日银之城' and not (
        360 <= logo.width <= 500 and 90 <= logo.height <= 170 and server_labels == 1 and prompts
    ):
        return None, None
    if prompts:
        # 区服条在提示下方；国内标题判定会把它当弹窗，独立检查提示范围。
        if len(prompts) != 1:
            return None, None
        b = prompts[0]
        if (float(getattr(b, 'confidence', None) or 0) >= .9 and b.x >= 640 and b.x + b.width <= 1280
                and 580 < b.y and b.y + b.height < 840 and b.width >= 100 and b.height >= 12):
            return 'confirm', (round(b.x + b.width / 2), round(b.y + b.height / 2))
        return None, None
    # 提示未出现时，仍需看到唯一的区服栏，避免把加载过程当作可唤醒的标题。
    return ('wake', TITLE_ENTRY_CENTER) if server_labels else (None, None)


def update_restart_target(boxes) -> tuple[int, int] | None:
    """只认「提示 / 更新已完成，请重新启动游戏 / 确认」单按钮弹窗。

    三处文字须各自落在 1920×1080 对应位置上，且弹窗区域内不能出现其他文字（排除双按钮或附加说明）。
    命中时返回「确认」按钮文字的中心坐标，否则返回 None。
    """
    from unicodedata import normalize

    left, top, right, bottom = UPDATE_DIALOG_AREA
    title = None
    button = None
    body_parts = []
    for box in boxes or ():
        raw_name = getattr(box, 'name', None)
        if not isinstance(raw_name, str):
            continue
        name = ''.join(normalize('NFKC', raw_name).split())
        if not name:
            continue
        x = getattr(box, 'x', None)
        y = getattr(box, 'y', None)
        w = getattr(box, 'width', None)
        h = getattr(box, 'height', None)
        if None in (x, y, w, h) or w <= 0 or h <= 0:
            return None
        if not (x < right and x + w > left and y < bottom and y + h > top):
            continue
        confidence = getattr(box, 'confidence', None)
        if confidence is not None and float(confidence) < TITLE_OCR_THRESHOLD:
            return None
        cx, cy = x + w / 2, y + h / 2
        if (
            name == UPDATE_RESTART_TITLE
            and 860 <= cx <= 1060 and 350 <= cy <= 440
            and x >= 800 and x + w <= 1120 and y >= 335 and y + h <= 455
            and 16 <= w <= 160 and 12 <= h <= 65
        ):
            if title is not None:
                return None
            title = box
        elif (
            name == UPDATE_RESTART_BUTTON
            and 880 <= cx <= 1040 and 675 <= cy <= 765
            and x >= 820 and x + w <= 1100 and y >= 665 and y + h <= 775
            and 16 <= w <= 160 and 12 <= h <= 65
        ):
            if button is not None:
                return None
            button = box
        elif (
            600 <= cx <= 1320 and 475 <= cy <= 595
            and x >= 520 and x + w <= 1400 and y >= 460 and y + h <= 610
            and w <= 700 and 10 <= h <= 65
        ):
            body_parts.append((x, cy, name))
        else:
            return None
    if title is None or button is None or not body_parts:
        return None
    ys = [cy for _, cy, _ in body_parts]
    if max(ys) - min(ys) > 16:
        return None
    body_text = ''.join(text for _, _, text in sorted(body_parts, key=lambda item: item[0]))
    if body_text != UPDATE_RESTART_BODY:
        return None
    return round(button.x + button.width / 2), round(button.y + button.height / 2)


def update_restart_prompt(frame, task, *, screen=None) -> tuple[int, int] | None:
    """只读判断当前帧是否为更新完成重启弹窗。

    screen 为已有 title_screen(frame, task) 结果时直接复用，避免重复 OCR。
    整帧偏暗但弹窗区域自身明亮时（如纯黑加载背景上弹出提示），仍单独读取一次弹窗。
    """
    state, boxes = title_screen(frame, task) if screen is None else screen
    if state in ('other', 'title'):
        return update_restart_target(boxes)
    if state == 'unreadable':
        pixels = _valid_frame(frame)
        if pixels is None:
            return None
        import numpy as np
        left, top, right, bottom = UPDATE_DIALOG_AREA
        region = pixels[top:bottom, left:right]
        if int(region.max()) < 8 or float(np.std(region)) < 8.0 or float(np.mean(region)) < 8.0:
            return None
        status, boxes = _read_ocr_boxes(pixels, task)
        if status == 'ok':
            return update_restart_target(boxes)
    return None


def title_entry_snapshot(frame, task):
    """本机 -t 启动使用：当前画面是否为可点击进入的标题画面。"""
    return title_screen(frame, task)[0] == 'title'


def task_start_page(frame, task):
    """Return the page the project tasks accept as a starting point, else None."""
    features = getattr(getattr(task, 'executor', None), 'feature_set', None)
    if features is None:
        return None
    from ok.task.exceptions import FinishedException, TaskDisabledException
    try:
        return task.main_page(frame)
    except (FinishedException, TaskDisabledException):
        raise
    except Exception:
        return None
