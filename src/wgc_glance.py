"""搭在 OK 现有的截图会话上，另取一张战斗区缩图。只留最新一张，没人要时什么都不做。"""
import ctypes as C
import logging
import math
import threading
from time import perf_counter

import cv2
import numpy as np


class _Box(C.Structure):
    _fields_ = [(k, C.c_uint) for k in ('left', 'top', 'front', 'right', 'bottom', 'back')]


class _Mip:
    def __init__(self, cap, desc, width, height):
        from ok.rotypes import IUnknown
        p, u = C.c_void_p, C.c_uint
        # ID3D11Device::CreateShaderResourceView, ID3D11DeviceContext methods.
        create = C.WINFUNCTYPE(C.HRESULT, p, p, C.POINTER(p))(7, 'CreateShaderResourceView')
        self.copy = C.WINFUNCTYPE(None, p, u, u, u, u, p, u, p)(46, 'CopySubresourceRegion')
        self.flush = C.WINFUNCTYPE(None)(111, 'Flush')
        self.generate = C.WINFUNCTYPE(None, p)(54, 'GenerateMips')
        self.level = max(0, round(math.log2(width / 480)))
        self.w, self.h = width >> self.level, height >> self.level
        desc.Width, desc.Height = width, height
        desc.MipLevels = self.level + 1
        desc.Usage, desc.BindFlags, desc.MiscFlags, desc.CPUAccessFlags = 0, 0x28, 1, 0
        texture = cap.dxdevice.CreateTexture2D
        self.target = texture(C.byref(desc), None)
        self.view = IUnknown()
        create(cap.dxdevice, self.target, None, C.byref(self.view))
        desc.Width, desc.Height, desc.MipLevels = self.w, self.h, 1
        desc.Usage, desc.BindFlags, desc.MiscFlags, desc.CPUAccessFlags = 3, 0, 0, 0x20000
        self.stages = [texture(C.byref(desc), None) for _ in range(2)]
        self.index = 0
        self.pending = None

    def submit(self, dc, tex, box, stamp):
        self.copy(dc, self.target, 0, 0, 0, 0, tex, 0, C.byref(box))
        self.generate(dc, self.view)
        self.copy(dc, self.stages[self.index], 0, 0, 0, 0, self.target, self.level, None)
        self.flush(dc)
        self.pending = self.index, stamp
        self.index ^= 1

    def read(self, dc):
        i, stamp = self.pending
        self.pending = None
        stage = self.stages[i]
        mapped = dc.Map(stage, 0, 1, 0)
        try:
            raw = (C.c_ubyte * (mapped.RowPitch * self.h)).from_address(mapped.pData)
            pixels = np.ndarray((self.h, self.w, 4), np.uint8, raw, strides=(mapped.RowPitch, 4, 1))
            bgr = cv2.cvtColor(pixels, cv2.COLOR_BGRA2BGR)
        finally:
            dc.Unmap(stage, 0)
        if (self.w, self.h) != (480, 170):
            bgr = cv2.resize(bgr, (480, 170), interpolation=cv2.INTER_AREA)
        return stamp, bgr

    def close(self):
        for item in (*self.stages, self.view, self.target):
            item.Release()


class Glance:
    def __init__(self, cap):
        self.cap = cap
        self.pool = cap.frame_pool
        self.size = cap.hwnd_window.width, cap.hwnd_window.height
        self.ready = threading.Event()
        self.latest = self.mip = None
        self.previous = self.last = self.number = 0
        self.closed = False

    def close(self):
        with self.cap.lock:
            if self.closed:
                return
            self.closed = True
            self.cap._glance = self.latest = None
            self.ready.set()
            if self.mip:
                self.mip.close()
                self.mip = None

    def arrive(self, frame):
        cap = self.cap
        now = perf_counter()
        stamp = frame.SystemRelativeTime * 1e-7
        # 画面的呈现时刻可能比回调略早或略晚，按收到的时刻封顶，不让旧画面显得更新。
        if not -.016 <= now - stamp <= .09 or stamp <= self.previous:
            return
        self.previous = stamp
        stamp = min(stamp, now)
        win, size = cap.hwnd_window, frame.ContentSize
        if (cap.frame_pool is not self.pool or self.size != (win.width, win.height)
                or (size.Width, size.Height) != (cap.last_size.Width, cap.last_size.Height)
                or len(getattr(win, 'hwnds', None) or ()) > 1):
            self.close()
            return
        dc = cap.immediatedc
        if self.mip and self.mip.pending:
            result = self.mip.read(dc)
            if result:
                self.number += 1
                self.latest = self.number, *result
                self.ready.set()
        if now - self.last < .025:
            return
        self.last = now
        tex = frame.Surface.astype(cap.IDirect3DDxgiInterfaceAccess).GetInterface(
            cap.d3d11.ID3D11Texture2D.GUID).astype(cap.d3d11.ID3D11Texture2D)
        try:
            if not self.mip:
                from ok.device.capture_methods.bitblt_utils import get_crop_point
                desc = tex.GetDesc()
                w, h = self.size
                x, y = get_crop_point(size.Width, size.Height, w, h)
                if (desc.Format != 87 or min(x, y) < 0 or x+w > desc.Width or y+h > desc.Height
                        or desc.SampleDesc.Count != 1 or w*9 != h*16):
                    raise ValueError('unsupported WGC surface')
                top, bottom = round(h*80/1080), round(h*760/1080)
                self.box = _Box(x, y+top, 0, x+w, y+bottom, 1)
                self.mip = _Mip(cap, desc, w, bottom-top)
            self.mip.submit(dc, tex, self.box, stamp)
        finally:
            tex.Release()


class _Callback:
    """其余照旧交给 OK，只在它取画面的那一下顺手看一眼。"""
    def __init__(self, cap):
        object.__setattr__(self, 'cap', cap)

    def __getattr__(self, key):
        return getattr(self.cap, key)

    def __setattr__(self, key, value):
        setattr(self.cap, key, value)

    @property
    def frame_pool(self):
        return self if self.cap.frame_pool is not None else None

    def TryGetNextFrame(self):
        cap = self.cap
        frame = cap.frame_pool.TryGetNextFrame()
        sub = cap._glance
        if frame is not None and sub is not None:
            try:
                sub.arrive(frame)
            except Exception:
                cap._failed_pool = id(cap.frame_pool)
                sub.close()
                logging.getLogger(__name__).exception('战斗区缩图失败，沿用原截图')
        return frame


def install(cls):
    original = getattr(cls, 'frame_arrived_callback', None)
    if original is None:     # 框架换了写法就不挂，照原来的频率截图，不能因此打不开
        return
    if getattr(original, '_glance_enabled', False):
        return
    close = cls.close
    reset = cls.reset_framepool

    def callback(cap, *args):
        return original(_Callback(cap) if getattr(cap, '_glance', None) else cap, *args)

    def cleanup(method):
        def wrapped(cap, *args, **kwargs):
            with cap.lock:
                if getattr(cap, '_glance', None):
                    cap._glance.close()
            return method(cap, *args, **kwargs)
        return wrapped

    callback._glance_enabled = True
    cls.frame_arrived_callback = callback
    cls.close = cleanup(close)
    cls.reset_framepool = cleanup(reset)


def subscribe(cap):
    if not getattr(getattr(cap, 'frame_arrived_callback', None), '_glance_enabled', False):
        return None
    with cap.lock:
        if (cap.frame_pool is None or getattr(cap, '_glance', None)
                or getattr(cap, '_failed_pool', None) == id(cap.frame_pool)):
            return None
        cap._glance = Glance(cap)
        return cap._glance
