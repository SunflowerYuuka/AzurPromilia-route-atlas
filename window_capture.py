"""Optional HWND-only WGC capture: retain only the latest verified minimap crop."""
import ctypes
from ctypes import wintypes as wt
from functools import lru_cache
import threading
import time

import numpy as np


MAX_FRAME_AGE = .65


@lru_cache(maxsize=1)
def _window_api():
    user = ctypes.WinDLL('user32', use_last_error=True)
    dwm = ctypes.WinDLL('dwmapi', use_last_error=True)

    def bind(dll, name, result, *args):
        fn = getattr(dll, name)
        fn.restype, fn.argtypes = result, args
        return fn

    return (
        bind(user, 'SetThreadDpiAwarenessContext', ctypes.c_void_p, ctypes.c_void_p),
        bind(user, 'IsIconic', wt.BOOL, wt.HWND),
        bind(user, 'GetClientRect', wt.BOOL, wt.HWND, ctypes.POINTER(wt.RECT)),
        bind(user, 'ClientToScreen', wt.BOOL, wt.HWND, ctypes.POINTER(wt.POINT)),
        bind(dwm, 'DwmGetWindowAttribute', ctypes.c_long, wt.HWND, wt.DWORD, ctypes.c_void_p, wt.DWORD),
    )


def _physical_geometry(hwnd):
    dpi, iconic, client, to_screen, attribute = _window_api()
    previous = dpi(-4)  # PER_MONITOR_AWARE_V2, including on the WGC callback thread
    if not previous:
        raise ValueError('无法确认窗口的物理像素坐标')
    try:
        rect, origin, bounds = wt.RECT(), wt.POINT(), wt.RECT()
        if (iconic(hwnd) or not client(hwnd, ctypes.byref(rect)) or
                not to_screen(hwnd, ctypes.byref(origin)) or
                attribute(hwnd, 9, ctypes.byref(bounds), ctypes.sizeof(bounds)) != 0):
            raise ValueError('无法确认窗口取景范围')
        return ((rect.right, rect.bottom), (origin.x, origin.y),
                (bounds.left, bounds.top, bounds.right, bounds.bottom))
    finally:
        dpi(previous)


def _start_capture(**options):
    # Do not make the legacy screen backend depend on importing this wheel.
    from windows_capture import WindowsCapture
    return WindowsCapture(**options)


class WindowFrameSource:
    def __init__(self, *, capture_factory=_start_capture, geometry=_physical_geometry,
                 clock=time.monotonic, focus=None):
        self._factory, self._geometry, self._clock, self._focus = capture_factory, geometry, clock, focus
        self._lock = threading.Lock()
        self._control = self._key = self._token = self._latest = self.closed_hwnd = None
        self._native_time = 0
        self._retry_at = 0.
        self.arrival_epoch = self.generation = None

    def _start(self, key, shape, box):
        token = threading.Event()
        with self._lock:
            self._key, self._token = key, token
            self.closed_hwnd = None
            self._native_time = 0
        hwnd, geometry, _ = key
        left, top, right, bottom = box
        capture = self._factory(window_hwnd=hwnd, cursor_capture=False)

        @capture.event
        def on_frame_arrived(frame, _control):
            stamp = self._clock()
            with self._lock:
                if self._token is not token or frame.timespan <= self._native_time:
                    return
                self._native_time = frame.timespan
                self._latest = None
            try:
                epoch = self._focus(hwnd, frame.timespan) if self._focus is not None else None
                if (frame.height, frame.width) != shape or self._geometry(hwnd) != geometry:
                    return
                bgra = frame.frame_buffer
                if bgra.shape != (*shape, 4) or bgra.dtype != np.uint8:
                    return
                rgb = bgra[top:bottom, left:right, 2::-1].copy()
                if not rgb.any():
                    return
            except (ValueError, OSError):
                return
            with self._lock:
                if self._token is token and self._native_time == frame.timespan:
                    self._latest = rgb, stamp, epoch

        @capture.event
        def on_closed():
            with self._lock:
                if self._token is token:
                    token.set()
                    self.closed_hwnd = hwnd
                    self._token = self._latest = None

        self._control = capture.start_free_threaded()

    def read(self, hwnd, client_size, client_box):
        """Read a new RGB minimap crop; box is exclusive, relative to the physical client."""
        self.arrival_epoch = self.generation = None
        if not hwnd or self._clock() < self._retry_at:
            raise ValueError('窗口取景暂不可用')
        try:
            geometry = self._geometry(hwnd)
            size, (x, y), (l, t, r, b) = geometry
            w, h = size
            a, c, d, e = client_box
            dx, dy = x-l, y-t
            if (size != client_size or not (0 <= a < d <= w and 0 <= c < e <= h)
                    or not (0 <= dx <= r-l-w and 0 <= dy <= b-t-h)):
                raise ValueError('窗口取景与客户区不一致')
        except (ValueError, OSError, AttributeError) as exc:
            self.close()
            raise ValueError('无法确认窗口取景范围') from exc
        key = (hwnd, geometry, client_box)
        with self._lock:
            if self.closed_hwnd == hwnd:
                raise ValueError('窗口取景已关闭')
            active = self._token is not None and self._key == key
        if not active:
            self.close()
            try:
                self._start(key, (b-t, r-l), (a+dx, c+dy, d+dx, e+dy))
            except Exception as exc:  # optional wheel/import/native startup failure
                self.close()
                self._retry_at = self._clock() + 2.
                raise ValueError('窗口取景暂不可用') from exc
        with self._lock:
            token = self._token
            latest, self._latest = self._latest, None
        if latest is None or token is None or token.is_set() or not 0 <= self._clock() - latest[1] < MAX_FRAME_AGE:
            raise ValueError('窗口取景暂无新画面')
        rgb, stamp, self.arrival_epoch = latest
        self.generation = token
        return rgb, stamp

    def allow_foreground_reopen(self, hwnd):
        with self._lock:
            if self.closed_hwnd == hwnd:
                self.closed_hwnd = None

    def close(self):
        with self._lock:
            if self._token is not None:
                self._token.set()
            self._key = self._token = self._latest = None
        self.arrival_epoch = self.generation = None
        if self._control is not None:
            control, self._control = self._control, None
            try:
                control.stop()
            except (RuntimeError, OSError):  # already closed by Windows
                pass
