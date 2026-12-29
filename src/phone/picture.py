"""游戏画面。发出去以前先遮住左下角的 UID，没遮成就不发。只看，不能点。"""
import base64
import time

WIDTH, QUALITY = 1280, 70


class NoPicture(ValueError):
    pass


def jpeg(frame):
    import cv2
    from ok import og
    from ok.util.blur import apply_blur_areas, get_blur_algorithm
    frame = frame[:, :, :3]
    high, wide = frame.shape[:2]
    if wide > WIDTH:  # 先缩到发出去的大小，再按同一比例遮 UID；inpaint 只处理缩过的画面
        frame = cv2.resize(frame, (WIDTH, round(high * WIDTH / wide)), interpolation=cv2.INTER_AREA)
    high, wide = frame.shape[:2]
    view = apply_blur_areas(frame, og.config.get('blur_area'), get_blur_algorithm(getattr(og, 'global_config', None)))
    if view is frame:  # 遮挡设置缺失或出错时，框架原样交回同一张
        raise NoPicture('没能遮住 UID，这张画面不发。')
    done, data = cv2.imencode('.jpg', view, [cv2.IMWRITE_JPEG_QUALITY, QUALITY])
    if not done:
        raise NoPicture('画面没有做成图片。')
    return data.tobytes()


def grab(running):
    """(截到的时刻, 画面)。任务在跑时用它自己取到的那一张，不去抢截图。OK 每次睡眠都会清掉当前帧，另留的这一张本来给出错截图用。

    任务暂停后这一张不会再换，时刻也还是当时的。不知道时刻就给 None，不拿现在的时间顶替。"""
    from ok import og
    at = getattr(og.executor, '_last_frame_time', None)  # 先取时刻：正好换了一张时，只会说得早一点
    frame = getattr(og.executor, '_last_frame', None) if running else None
    if frame is not None:
        return at or None, frame
    method = og.device_manager.capture_method
    if method is None or not method.connected():
        raise NoPicture('游戏没有打开。')
    frame = method.get_frame(busy_wait=2)
    if frame is None:
        raise NoPicture('现在没有收到游戏画面。')
    return time.time(), frame


def current(running):
    at, frame = grab(running)
    return at, 'data:image/jpeg;base64,' + base64.b64encode(jpeg(frame)).decode()
