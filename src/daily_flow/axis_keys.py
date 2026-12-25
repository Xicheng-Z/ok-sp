"""打轴用：看玩家按了哪些键。只读按键状态，不拦截、不发送。"""
import threading
import time

KEYS = {'1': 0x31, '2': 0x32, '3': 0x33, '4': 0x34, 'e': 0x45, 'q': 0x51, 'shift': 0x10, 'lmb': 0x01}
STEP = .008


class Watch:
    """后台线程里轮询，按下和松开各回调一次：pressed(key, now)、released(key, now)。"""

    def __init__(self, pressed, released, read=None):
        self.pressed, self.released = pressed, released
        self.read = read or self._read
        self.held = {key for key in KEYS if self.read(key)}  # 开始时就按着的不算新按下
        self._stop = threading.Event()
        self.thread = threading.Thread(target=self._loop, name='AxisKeys', daemon=True)
        self.thread.start()

    @staticmethod
    def _read(key):
        import win32api
        import win32con
        code = KEYS[key]
        if key == 'lmb' and win32api.GetSystemMetrics(win32con.SM_SWAPBUTTON):
            code = 2  # 系统里左右键对调过：读到的是物理按键
        return bool(win32api.GetAsyncKeyState(code) & 0x8000)

    def _loop(self):
        while not self._stop.wait(STEP):
            now = time.monotonic()
            for key in KEYS:
                down = self.read(key)
                if down and key not in self.held:
                    self.held.add(key)
                    self.pressed(key, now)
                elif not down and key in self.held:
                    self.held.discard(key)
                    self.released(key, now)

    def stop(self):
        self._stop.set()
