"""Optional HWND-only WGC capture: retain only the latest verified minimap crop."""
import ctypes
from ctypes import wintypes as wt
from functools import lru_cache
import threading
import time

import numpy as np

from capture_target import TargetLost


MAX_FRAME_AGE = .65
# WGC presentation timestamps can lead the callback's QPC by a few ms.
# Do not treat a projected time as a future acquisition or accept large skew.
MAX_QPC_LEAD = .020


class NoNewWindowFrame(ValueError):
    """An active, recently healthy generation has no newer sample right now."""


class WindowMinimized(NoNewWindowFrame):
    """Selection is alive but the minimized geometry retires the generation."""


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


def _native_clock():
    return time.perf_counter_ns() // 100  # WGC SystemRelativeTime (QPC in 100 ns units)


class WindowGeneration(threading.Event):
    """Identity and physical mapping of a native session; set means retired."""
    def __init__(self, hwnd, geometry, measure=None, stopped=None):
        super().__init__()
        self.hwnd, self.geometry, self.measure = hwnd, geometry, measure
        self._stopped = stopped

    def validate(self):
        try:
            if ((self._stopped is not None and self._stopped()) or self.is_set()
                    or (self.measure or _physical_geometry)(self.hwnd) != self.geometry):
                raise ValueError('取景已更新 · 正在重新定位')
        except (ValueError, OSError):
            self.set()
            raise
        if self.is_set():
            raise ValueError('取景已更新 · 正在重新定位')


class WindowFrameSource:
    def __init__(self, *, capture_factory=_start_capture, geometry=_physical_geometry,
                 clock=time.monotonic, native_clock=_native_clock, focus=None, stop=None):
        self._factory, self._geometry, self._clock = capture_factory, geometry, clock
        self._native_clock, self._focus, self._stop = native_clock, focus, stop
        self._lock = threading.Lock()
        self._control = self._key = self._token = self._latest = self.closed_hwnd = None
        self._confirm_target = self._target = None
        self._native_time = 0
        self._healthy = None
        self._retry_at = 0.
        self.arrival_epoch = self.generation = None

    def bind_target_check(self, confirm):
        self._confirm_target = confirm

    def bind_target(self, target):
        if self._target is not None and self._target is not target:
            raise ValueError('取景已绑定指定窗口，请重新选择')
        self._target = target

    def _target_geometry(self, hwnd, epoch):
        self._require_start(hwnd)
        geometry = self._geometry(hwnd)
        if self._target.validate() != epoch:
            raise ValueError('取景已更新 · 正在重新定位')
        return geometry

    def _stopped(self):
        return self._stop is not None and self._stop.is_set()

    def _require_start(self, hwnd):
        if self._stopped():
            raise ValueError('窗口取景已停止')
        if self._target is not None:
            if self._target.hwnd != hwnd:
                raise ValueError('窗口取景只能使用已选窗口')
            return self._target.validate()
        if not self._confirm_target or not self._confirm_target(hwnd):
            raise ValueError('窗口取景只能使用已选窗口')
        return None

    def _start(self, key, shape, box):
        hwnd, geometry, _, epoch = key
        left, top, right, bottom = box
        measure = (lambda handle: self._target_geometry(handle, epoch)) if self._target else self._geometry
        token = WindowGeneration(hwnd, geometry, measure, self._stopped)
        approved = threading.Event()
        self._require_start(hwnd)
        capture = self._factory(window_hwnd=hwnd, cursor_capture=False)

        @capture.event
        def on_frame_arrived(frame, control):
            if self._stopped():
                token.set()
                if control is not None:
                    control.stop()
                return
            if not approved.is_set():
                return
            receipt = self._clock()
            received_native = self._native_clock()
            native_stamp = frame.timespan
            if not isinstance(native_stamp, int):
                return
            skew = (received_native - native_stamp) / 10_000_000
            if not -MAX_QPC_LEAD <= skew < MAX_FRAME_AGE:
                return  # An invalid clock sample must not poison this generation's watermark.
            with self._lock:
                if (self._token is not token or token.is_set() or native_stamp < start_native
                        or native_stamp <= self._native_time):
                    return
                self._native_time = native_stamp
                self._latest = None
            sample = None
            try:
                captured = receipt - max(0., skew)
                token.validate()
                if (frame.height, frame.width) != shape or self._stopped():
                    return
                epoch = self._focus(hwnd, min(native_stamp, received_native)) if self._focus is not None else None
                if self._stopped() or token.is_set():
                    return
                bgra = frame.frame_buffer
                if bgra.shape != (*shape, 4) or bgra.dtype != np.uint8 or self._stopped():
                    return
                rgb = bgra[top:bottom, left:right, 2::-1].copy()
                if rgb.any():
                    if self._target is not None:
                        token.validate()  # Events or resizes during the native buffer copy veto publication.
                    sample = rgb, captured, receipt, epoch
            except (ValueError, OSError):
                pass
            finally:
                with self._lock:
                    if (self._token is token and not token.is_set() and not self._stopped()
                            and self._native_time == native_stamp):
                        self._latest = sample
                        self._healthy = sample[1:3] if sample is not None else None

        @capture.event
        def on_closed():
            with self._lock:
                if self._token is token:
                    token.set()
                    self.closed_hwnd = hwnd
                    if self._target is not None:
                        self._target.retire()
                    self._token = self._latest = self._healthy = None

        self._require_start(hwnd)  # Repeat immediately before the native binding call.
        token.validate()
        start_native = self._native_clock()
        with self._lock:
            self._key, self._token = key, token
            self.closed_hwnd = None
            self._native_time = 0
        self._control = capture.start_free_threaded()
        self._require_start(hwnd)  # Startup may block; do not keep an uncertain session.
        token.validate()
        # Drop callbacks acquired during startup even if delivered after approval.
        if self._target is not None:
            start_native = self._native_clock()
        approved.set()

    @staticmethod
    def _fresh(now, captured, receipt):
        return 0 <= now - captured < MAX_FRAME_AGE and 0 <= now - receipt < MAX_FRAME_AGE

    def read(self, hwnd, client_size, client_box):
        """Read a new RGB minimap crop; box is exclusive, relative to the physical client."""
        self.arrival_epoch = self.generation = None
        if self._stopped():
            self.close()
            raise ValueError('窗口取景已停止')
        epoch = self._require_start(hwnd) if self._target is not None else None
        if not hwnd or self._clock() < self._retry_at:
            raise ValueError('窗口取景暂不可用')
        try:
            geometry = self._geometry(hwnd)
            size, (x, y), (left, top, right, bottom) = geometry
            width, height = size
            x1, y1, x2, y2 = client_box
            dx, dy = x-left, y-top
            if (size != client_size or not (0 <= x1 < x2 <= width and 0 <= y1 < y2 <= height)
                    or not (0 <= dx <= right-left-width and 0 <= dy <= bottom-top-height)):
                raise ValueError('窗口取景与客户区不一致')
        except (ValueError, OSError, AttributeError) as exc:
            self.close()
            if self._target is not None:
                self._target.validate()
            raise ValueError('无法确认窗口取景范围') from exc
        key = (hwnd, geometry, client_box, epoch)
        with self._lock:
            if self.closed_hwnd == hwnd:
                raise ValueError('窗口取景已关闭')
            active = self._token is not None and not self._token.is_set() and self._key == key
        if not active:
            self.close()
            self._require_start(hwnd)
            try:
                self._start(key, (bottom-top, right-left), (x1+dx, y1+dy, x2+dx, y2+dy))
            except TargetLost:
                self.close()
                raise
            except Exception as exc:  # optional wheel/import/native startup failure
                self.close()
                self._retry_at = self._clock() + 2.
                if not self._stopped():
                    from error_log import record_error_async
                    record_error_async('navigation.window_start', exc)
                raise ValueError('窗口取景暂不可用') from exc
        with self._lock:
            token, healthy = self._token, self._healthy
            latest, self._latest = self._latest, None
        if self._stopped() or token is None or token.is_set():
            raise ValueError('窗口取景暂不可用')
        if self._target is not None:
            try:
                token.validate()
            except TargetLost:
                self.close()
                raise
        now = self._clock()
        if latest is None:
            if healthy is not None and self._fresh(now, *healthy):
                raise NoNewWindowFrame('窗口取景暂无新画面')
            raise ValueError('窗口取景暂无新画面')
        rgb, captured, receipt, epoch = latest
        if not self._fresh(now, captured, receipt):
            raise ValueError('窗口取景暂无新画面')
        if self._target is not None:
            token.validate()
        self.arrival_epoch, self.generation = epoch, token
        return rgb, captured

    def close(self):
        with self._lock:
            if self._token is not None:
                self._token.set()
            self._key = self._token = self._latest = self._healthy = None
        self.arrival_epoch = self.generation = None
        if self._control is not None:
            control, self._control = self._control, None
            try:
                control.stop()
            except (RuntimeError, OSError):  # already closed by Windows
                pass
