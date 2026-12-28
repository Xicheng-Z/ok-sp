"""游戏画面。发出去以前先遮住左下角的 UID，没遮成就不发。只看，不能点。"""
import base64

SIZES = {'normal': (1280, 70), 'small': (854, 55)}


class NoPicture(ValueError):
    pass


def jpeg(frame, size='normal'):
    import cv2
    from ok import og
    from ok.util.blur import apply_blur_areas, get_blur_algorithm
    frame = frame[:, :, :3]
    view = apply_blur_areas(frame, og.config.get('blur_area'), get_blur_algorithm(getattr(og, 'global_config', None)))
    if view is frame:  # 遮挡设置缺失或出错时，框架原样交回同一张
        raise NoPicture('没能遮住 UID，这张画面不发。')
    width, quality = SIZES.get(size, SIZES['normal'])
    high, wide = view.shape[:2]
    if wide > width:
        view = cv2.resize(view, (width, round(high * width / wide)), interpolation=cv2.INTER_AREA)
    done, data = cv2.imencode('.jpg', view, [cv2.IMWRITE_JPEG_QUALITY, quality])
    if not done:
        raise NoPicture('画面没有做成图片。')
    return data.tobytes()


def data_uri(data, kind='jpeg'):
    return f'data:image/{kind};base64,' + base64.b64encode(data).decode()


def grab():
    """没有任务在运行时，另取一张。"""
    from ok import og
    method = og.device_manager.capture_method
    if method is None or not method.connected():
        raise NoPicture('游戏没有打开。')
    frame = method.get_frame(busy_wait=2)
    if frame is None:
        raise NoPicture('现在没有收到游戏画面。')
    return frame
