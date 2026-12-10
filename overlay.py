"""Read-only game minimap navigation. All Tk calls stay on the main thread."""
import ctypes
from ctypes import wintypes as wt
import error_log
import logging
import math
import os
import queue
import threading
import time
import tkinter as tk
from tkinter import ttk
from typing import NamedTuple

import numpy as np
from PIL import Image, ImageDraw, ImageOps, ImageTk

from capture_target import CAPTURE_MODES, FIXED, FOREGROUND_COMPAT, ObserverFailed, TargetLost, WindowTarget
from navigation_session import NavigationSession, visible_route
from routes import ROUTE_FOLLOWING
from theme import theme_manager
from tracking_report import Observation, TrackingReport
from window_capture import MAX_FRAME_AGE, NoNewWindowFrame, WindowFrameSource, WindowGeneration, WindowMinimized


DEFAULT_KEYS = dict(done='F6', skip='F7', undo='F8', interact='F9', view='F10', hide='F11', close='F12')
PROGRESS_ACTIONS = ('done', 'skip', 'undo')
EXIT_KEYS = ('F12', 'Ctrl+Shift+Q')
MODS = {'ALT': 1, 'CTRL': 2, 'SHIFT': 4, 'WIN': 8}
# Mouse side buttons are virtual keys Win32 exposes through GetAsyncKeyState
# but RegisterHotKey does not handle, so the worker polls them instead.
MOUSE_VKS = {'MOUSEBUTTON4': 0x05, 'XBUTTON1': 0x05,
             'MOUSEBUTTON5': 0x06, 'XBUTTON2': 0x06}
MOUSE_POLL_VKS = frozenset(MOUSE_VKS.values())
WINDOWS = os.name == 'nt'


def effective_capture_mode(settings):
    """Capture mode a live session must use.

    Rare-kibo monitoring reads the screen, so it locks route and free
    navigation to foreground compatibility. The stored ``capture_mode`` stays
    the user's preference, so turning the alert off restores that choice.
    """
    if not isinstance(settings, dict):
        return FIXED
    if settings.get('rare_kibo_enabled') is True:
        return FOREGROUND_COMPAT
    mode = settings.get('capture_mode', FIXED)
    return mode if mode in CAPTURE_MODES else FIXED


def parse_key(text):
    parts = str(text).strip().upper().split('+')
    mods = 0
    for part in parts[:-1]:
        if part not in MODS or mods & MODS[part]:
            raise ValueError(f'无效组合键 {text}')
        mods |= MODS[part]
    key = parts[-1]
    if key in MOUSE_VKS:
        return mods, MOUSE_VKS[key]
    if key.startswith('F') and key[1:].isdigit() and 1 <= int(key[1:]) <= 24:
        return mods, 111 + int(key[1:])
    if len(key) == 1 and key in 'ABCDEFGHIJKLMNOPQRSTUVWXYZ0123456789':
        return mods, ord(key)
    raise ValueError(f'无效按键 {text}')


if WINDOWS:
    USER = ctypes.WinDLL('user32', use_last_error=True)
    def native(name, result, *args):
        fn = getattr(USER, name)
        fn.argtypes, fn.restype = list(args), result
        return fn

    hwnd_t, uint, ptr = wt.HWND, wt.UINT, ctypes.POINTER
    foreground = native('GetForegroundWindow', hwnd_t)
    is_iconic = native('IsIconic', wt.BOOL, hwnd_t)
    title_of = native('GetWindowTextW', ctypes.c_int, hwnd_t, wt.LPWSTR, ctypes.c_int)
    client_rect = native('GetClientRect', wt.BOOL, hwnd_t, ptr(wt.RECT))
    screen_point = native('ClientToScreen', wt.BOOL, hwnd_t, ptr(wt.POINT))
    ancestor = native('GetAncestor', hwnd_t, hwnd_t, uint)
    get_style = native('GetWindowLongW', wt.LONG, hwnd_t, ctypes.c_int)
    set_style = native('SetWindowLongW', wt.LONG, hwnd_t, ctypes.c_int, wt.LONG)
    place = native('SetWindowPos', wt.BOOL, hwnd_t, hwnd_t, ctypes.c_int, ctypes.c_int, ctypes.c_int, ctypes.c_int, uint)
    register = native('RegisterHotKey', wt.BOOL, hwnd_t, ctypes.c_int, uint, uint)
    unregister = native('UnregisterHotKey', wt.BOOL, hwnd_t, ctypes.c_int)
    async_key_state = native('GetAsyncKeyState', wt.SHORT, ctypes.c_int)
    peek = native('PeekMessageW', wt.BOOL, ptr(wt.MSG), hwnd_t, uint, uint, uint)
    window_at = native('WindowFromPoint', hwnd_t, wt.POINT)
    prior_window = native('GetWindow', hwnd_t, hwnd_t, uint)
    window_rect = native('GetWindowRect', wt.BOOL, hwnd_t, ptr(wt.RECT))
    window_visible = native('IsWindowVisible', wt.BOOL, hwnd_t)
    window_pid = native('GetWindowThreadProcessId', wt.DWORD, hwnd_t, ptr(wt.DWORD))
    KERNEL = ctypes.WinDLL('kernel32', use_last_error=True)
    open_process = KERNEL.OpenProcess
    open_process.argtypes, open_process.restype = (wt.DWORD, wt.BOOL, wt.DWORD), wt.HANDLE
    query_process_path = KERNEL.QueryFullProcessImageNameW
    query_process_path.argtypes = (wt.HANDLE, wt.DWORD, wt.LPWSTR, ptr(wt.DWORD))
    query_process_path.restype = wt.BOOL
    close_handle = KERNEL.CloseHandle
    close_handle.argtypes, close_handle.restype = (wt.HANDLE,), wt.BOOL
    process_times = KERNEL.GetProcessTimes
    process_times.argtypes = (wt.HANDLE, *([ptr(wt.FILETIME)]*4))
    process_times.restype = wt.BOOL
    process_exit_code = KERNEL.GetExitCodeProcess
    process_exit_code.argtypes, process_exit_code.restype = (wt.HANDLE, ptr(wt.DWORD)), wt.BOOL
    win_event_proc = ctypes.WINFUNCTYPE(None, wt.HANDLE, wt.DWORD, hwnd_t, wt.LONG, wt.LONG, wt.DWORD, wt.DWORD)
    hook_event = native('SetWinEventHook', wt.HANDLE, wt.DWORD, wt.DWORD, wt.HMODULE,
                        win_event_proc, wt.DWORD, wt.DWORD, wt.DWORD)
    unhook_event = native('UnhookWinEvent', wt.BOOL, wt.HANDLE)
    dispatch_message = native('DispatchMessageW', ctypes.c_ssize_t, ptr(wt.MSG))
    set_capture_dpi = (native('SetThreadDpiAwarenessContext', hwnd_t, hwnd_t)
                       if hasattr(USER, 'SetThreadDpiAwarenessContext') else None)
    get_dc = native('GetDC', wt.HDC, hwnd_t)
    release_dc = native('ReleaseDC', ctypes.c_int, hwnd_t, wt.HDC)
    GDI = ctypes.WinDLL('gdi32', use_last_error=True)
    def gdi(name, result, *args):
        fn = getattr(GDI, name)
        fn.argtypes, fn.restype = list(args), result
        return fn

    class BitmapInfo(ctypes.Structure):
        _fields_ = [('size', wt.DWORD), ('width', wt.LONG), ('height', wt.LONG),
                    ('planes', wt.WORD), ('bits', wt.WORD), ('compression', wt.DWORD),
                    ('length', wt.DWORD), ('xppm', wt.LONG), ('yppm', wt.LONG),
                    ('used', wt.DWORD), ('important', wt.DWORD)]

    make_dc = gdi('CreateCompatibleDC', wt.HDC, wt.HDC)
    free_dc = gdi('DeleteDC', wt.BOOL, wt.HDC)
    make_dib = gdi('CreateDIBSection', wt.HANDLE, wt.HDC, ptr(BitmapInfo), uint,
                   ptr(ctypes.c_void_p), wt.HANDLE, wt.DWORD)
    select_object = gdi('SelectObject', wt.HANDLE, wt.HDC, wt.HANDLE)
    free_object = gdi('DeleteObject', wt.BOOL, wt.HANDLE)
    blit = gdi('BitBlt', wt.BOOL, wt.HDC, ctypes.c_int, ctypes.c_int, ctypes.c_int,
               ctypes.c_int, wt.HDC, ctypes.c_int, ctypes.c_int, wt.DWORD)
    flush_gdi = gdi('GdiFlush', wt.BOOL)
    make_region = gdi('CreateRectRgn', wt.HANDLE, *([ctypes.c_int]*4))
    dc_region = gdi('GetRandomRgn', ctypes.c_int, wt.HDC, wt.HANDLE, ctypes.c_int)
    diff_region = gdi('CombineRgn', ctypes.c_int, wt.HANDLE, wt.HANDLE, wt.HANDLE, ctypes.c_int)


def _grab_roi(x, y, w, h):
    return _grab_pixels(None, x, y, w, h)


def _whole_client_region_visible(dc, box):
    # BitBlt clips the destination, not the source. Check the entire source
    # rectangle against Windows' system-visible region, not just sample points.
    visible = make_region(0, 0, 0, 0)
    requested = make_region(*box)
    try:
        return bool(visible and requested and dc_region(dc, visible, 4) == 1  # SYSRGN, screen coordinates
                    and diff_region(requested, requested, visible, 4) == 1)   # RGN_DIFF == NULLREGION
    finally:
        if requested:
            free_object(requested)
        if visible:
            free_object(visible)


def _client_crop_visible(dc, handle, box):
    # DWM can keep a redirected HWND's GDI surface intact even when another
    # top-level window covers it. Conservatively reject any visible window
    # above the game's root whose bounds overlap. No pixels from it are read.
    above = ancestor(handle, 2)
    if not above or not _whole_client_region_visible(dc, box):
        return False
    for _ in range(512):
        above = prior_window(above, 3)  # GW_HWNDPREV, higher in Z order
        if not above:
            return True
        if window_visible(above):
            bounds = wt.RECT()
            if not window_rect(above, ctypes.byref(bounds)) or _intersection(
                    box, (bounds.left, bounds.top, bounds.right, bounds.bottom)):
                return False
    return False


def _grab_client_roi(handle, x, y, w, h):
    if not handle:
        raise ValueError('Missing game window')
    _, (left, top) = _client_geometry(handle)
    box = (left+x, top+y, left+x+w, top+y+h)
    return _grab_pixels(handle, x, y, w, h, box)


def _grab_pixels(handle, x, y, w, h, client_box=None):
    screen = get_dc(handle)
    mem = bitmap = original = None
    try:
        if not screen:
            raise OSError('无法访问取景区域')
        if client_box is not None and not _client_crop_visible(screen, handle, client_box):
            raise ValueError('游戏取景区域未完全可见')
        mem = make_dc(screen)
        info = BitmapInfo(ctypes.sizeof(BitmapInfo), w, -h, 1, 32)
        bits = ctypes.c_void_p()
        bitmap = make_dib(screen, ctypes.byref(info), 0, ctypes.byref(bits), None, 0)
        if not mem or not bitmap or not bits.value:
            raise OSError('无法创建小地图缓冲区')
        original = select_object(mem, bitmap)
        # Keep the existing tracker capture unchanged. Alerts use the game's
        # client DC and do not ask GDI to include layered windows.
        rop = 0x00CC0020 if client_box is not None else 0x40CC0020
        if not original or not blit(mem, 0, 0, w, h, screen, x, y, rop):
            raise OSError('无法读取小地图画面')
        flush_gdi()
        if client_box is not None and not _client_crop_visible(screen, handle, client_box):
            raise ValueError('游戏取景区域未完全可见')
        data = (ctypes.c_ubyte * (w*h*4)).from_address(bits.value)
        return np.ctypeslib.as_array(data).reshape(h, w, 4)[:, :, 2::-1].copy()
    finally:
        if original:
            select_object(mem, original)
        if bitmap:
            free_object(bitmap)
        if mem:
            free_dc(mem)
        if screen:
            release_dc(handle, screen)


def _keys_worker(keys, stop, actions, enqueue=None):
    if enqueue is None:
        def enqueue(action):
            actions.put(('action', action))
    bindings, polled, previous, seen = {}, {}, {}, {}
    exits = {parse_key(key) for key in EXIT_KEYS}
    configured = [(a, k) for a, k in keys.items() if a in DEFAULT_KEYS]
    configured.extend(('close', key) for key in EXIT_KEYS)
    try:
        for number, (action, key) in enumerate(configured, 1):
            try:
                mods, vk = chord = parse_key(key)
                if action != 'close' and chord in exits:
                    raise ValueError(f'{key} 已保留用于停止导航')
                if chord in seen:
                    if seen[chord] != action:
                        raise ValueError(f'{key} 与其他导航快捷键重复')
                    continue
                seen[chord] = action
                # Windows reserves F12 for debuggers even without a debugger
                # attached. RegisterHotKey ignores mouse buttons, so poll them.
                if vk not in MOUSE_POLL_VKS and vk != 0x7B:
                    if register(None, number, mods | 0x4000, vk):  # MOD_NOREPEAT
                        bindings[number] = action
                        continue
                    error = ctypes.get_last_error()
                    if not 0x70 <= vk <= 0x87:
                        raise ValueError(f'{key} 注册失败（Win32 {error}），请更换快捷键')
                    actions.put(('error', f'{key} 注册失败（Win32 {error}），已切换为按下检测'))
                polled.setdefault(vk, {})[mods] = action
                previous[vk] = bool(async_key_state(vk) & 0x8000)
            except ValueError as exc:
                error_log.record_error_async('navigation.hotkeys', exc)
                actions.put(('error', str(exc)))
        msg = wt.MSG()
        while not stop.wait(.012):
            while peek(ctypes.byref(msg), None, 0x312, 0x312, 1):
                if msg.wParam in bindings:
                    enqueue(bindings[msg.wParam])
            for vk, chords in polled.items():
                pressed = bool(async_key_state(vk) & 0x8000)
                if pressed and not previous[vk]:
                    mods = sum(mask for mask, keys_ in ((1,(0x12,)), (2,(0x11,)), (4,(0x10,)), (8,(0x5B,0x5C)))
                               if any(async_key_state(k) & 0x8000 for k in keys_))
                    if mods in chords:
                        enqueue(chords[mods])
                previous[vk] = pressed
    finally:
        for number in bindings:
            unregister(None, number)


def _intersection(a, b):
    return max(a[0], b[0]) < min(a[2], b[2]) and max(a[1], b[1]) < min(a[3], b[3])


def client_roi(roi, size, auto_scale=True):
    """Top-left HUD anchors, in physical client pixels (not window borders)."""
    factor = min(size[0]/1920, size[1]/1080) if auto_scale else 1.
    x,y,w,h = (round(v*factor) for v in roi)
    if min(w,h)<40 or min(x,y)<0 or x+w>size[0] or y+h>size[1]:
        raise ValueError('已暂停 · 窗口过小或取景越界，请调整窗口或导航设置')
    return x,y,w,h


class CaptureContext(NamedTuple):
    handle: int
    size: tuple[int, int]
    box: tuple[int, int, int, int]
    origin: tuple[int, int]
    backend: str = 'screen'
    generation: WindowGeneration | None = None  # set when the capture generation is retired
    target: WindowTarget | None = None  # runtime-only pin; never serialized
    foreground_epoch: int | None = None  # screen acquisition's observed episode


class CaptureFocus:
    """An epoch shared by native callbacks, the capture worker and the HUD."""
    def __init__(self):
        self._lock = threading.Lock()
        self._foreground = None
        self._epoch = 0
        self._from_native = 0

    def observe(self, handle=None, native_time=None):
        with self._lock:
            current = foreground()
            if current != self._foreground:
                self._foreground = current
                self._epoch += 1
                # WGC SystemRelativeTime is QPC expressed in 100 ns units. A
                # queued frame from before this observation cannot vote yet.
                self._from_native = time.perf_counter_ns() // 100
            if handle is None:
                return self._epoch
            if handle == current and (native_time is None or native_time >= self._from_native):
                return self._epoch
            return None


def _client_geometry(handle):
    rect, origin = wt.RECT(), wt.POINT()
    if not client_rect(handle, ctypes.byref(rect)) or not screen_point(handle, ctypes.byref(origin)):
        raise ValueError('已暂停 · 获取客户区失败')
    return (rect.right, rect.bottom), (origin.x, origin.y)


def _check_crop_visibility(context, excluded):
    left, top, right, bottom = context.box
    if any(_intersection(context.box, region) for region in excluded):
        raise ValueError('已暂停 · 悬浮窗遮挡小地图，请调整窗口位置')
    for x, y in ((left, top), (right-1, top), (left, bottom-1), (right-1, bottom-1),
                 ((left+right)//2, (top+bottom)//2)):
        if ancestor(window_at(wt.POINT(x, y)), 2) != context.handle:
            raise ValueError('已暂停 · 小地图被遮挡')


def _validate_capture(context, excluded):
    # Context is immutable and transferable; only the capture thread owns
    # LiveSource. Use the same physical-pixel DPI context on either thread.
    previous_dpi = set_capture_dpi(-4) if set_capture_dpi else None
    try:
        if context.target is not None and context.generation is None:
            raise ValueError('无法确认窗口取景代际')
        if context.backend == 'screen' and foreground() != context.handle:
            raise ValueError('已暂停 · 请切回指定游戏窗口')
        if context.generation is not None:
            context.generation.validate()
            size, origin = context.generation.geometry[:2]
        else:
            size, origin = _client_geometry(context.handle)
        if size != context.size or origin != context.origin:
            if context.generation is not None:
                context.generation.set()
            raise ValueError('取景已更新 · 正在重新定位')
        if context.backend == 'screen':
            _check_crop_visibility(context, excluded)
            if context.target is not None and not _client_box_fully_visible(context):
                raise ValueError('已暂停 · 小地图未完全可见或被遮挡')
            if foreground() != context.handle:
                raise ValueError('已暂停 · 请切回指定游戏窗口')
            if context.target is not None:
                context.generation.validate()  # geometry and the pin must survive the visibility checks
                if (context.foreground_epoch is not None and
                        context.target.witness.foreground_epoch(context.handle) != context.foreground_epoch):
                    raise ValueError('已暂停 · 前台窗口已切换，请重新取景')
    finally:
        if previous_dpi:
            set_capture_dpi(previous_dpi)


class LiveSource:
    def __init__(self, roi, title=None, auto_scale=True, *, target=None, capture_mode=FIXED,
                 window_source=None, stop=None):
        if target is None:
            raise ValueError('请先明确选择本次导航的游戏窗口')
        if not WINDOWS:
            raise ValueError('实机捕获需要 Windows')
        if capture_mode not in CAPTURE_MODES:
            raise ValueError('未知取景模式，请检查导航设置')
        self.roi, self.auto_scale, self.target = roi, auto_scale, target
        self.capture_mode, self.stop = capture_mode, stop
        self.handle = target.hwnd
        self.capture_context = self.arrival_epoch = None
        self._last_stamp = -math.inf
        self._screen_generation = None
        self.window_source = None
        if capture_mode == FIXED:
            self.window_source = window_source if window_source is not None else WindowFrameSource(
                focus=target.witness.foreground_epoch, stop=stop)
            self.window_source.bind_target(target)
        if set_capture_dpi:
            set_capture_dpi(-4)

    def _stopped(self):
        return self.stop is not None and self.stop.is_set()

    def _check_running(self):
        if self._stopped():
            raise ValueError('取景已停止')

    def _retire_generation(self):
        if self.window_source is not None:
            self.window_source.close()
        if self._screen_generation is not None:
            self._screen_generation.set()
            self._screen_generation = None

    def read(self, excluded):
        self.capture_context = self.arrival_epoch = None
        self._check_running()
        try:
            result = self._read(excluded)
            if result[0] is None and result[1] is None:
                raise WindowMinimized('已暂停 · 指定窗口已最小化，等待新画面')
            return result
        except TargetLost:
            self.close()
            raise

    def _read(self, excluded):
        generation_epoch = self.target.validate()
        handle = self.handle
        if is_iconic(handle):
            self._retire_generation()
            self.target.validate()
            return None, None  # caller maps this sentinel to a typed no-fresh-frame pause
        try:
            size, origin = _client_geometry(handle)
            x, y, w, h = client_roi(self.roi, size, self.auto_scale)
        except (OSError, ValueError):
            self._retire_generation()
            self.target.validate()
            raise
        left, top = origin[0]+x, origin[1]+y
        context = CaptureContext(handle, size, (left, top, left+w, top+h), origin, target=self.target)
        if self.capture_mode == FIXED:
            rgb, stamp = self.window_source.read(handle, size, (x, y, x+w, y+h))
            if stamp <= self._last_stamp:
                raise ValueError('窗口取景暂无新画面')
            context = context._replace(backend='window', generation=self.window_source.generation)
            epoch = self.window_source.arrival_epoch
        else:
            def measure(hwnd):
                if self.target.validate() != generation_epoch or is_iconic(hwnd):
                    raise ValueError('取景已更新 · 正在重新定位')
                return _client_geometry(hwnd)

            geometry = size, origin
            previous = self._screen_generation
            if previous is not None:
                try:
                    previous.validate()
                except ValueError:
                    self._retire_generation()
                    raise
            generation = previous or WindowGeneration(handle, geometry, measure, self._stopped)
            self._screen_generation = generation
            context = context._replace(generation=generation)
            _validate_capture(context, excluded)
            observe = self.target.witness.foreground_epoch
            epoch = observe(handle)
            if epoch is None:
                raise ValueError('无法确认前台连续性，已停用自动到达确认')
            context = context._replace(foreground_epoch=epoch)
            generation.validate()
            self._check_running()
            if foreground() != handle:
                raise ValueError('已暂停 · 请切回指定游戏窗口')
            rgb = np.asarray(_grab_roi(left, top, w, h))
            stamp = time.monotonic()
        _validate_capture(context, excluded)
        self._check_running()
        self.capture_context, self.arrival_epoch, self._last_stamp = context, epoch, stamp
        return rgb, stamp

    def close(self):
        self._retire_generation()
        self.target.close()


def _window_title(handle):
    title = ctypes.create_unicode_buffer(512)
    return title.value if handle and title_of(handle, title, len(title)) else ''


def _window_identity(handle):
    from rare_kibo import _disk_path
    pid = wt.DWORD()
    if not handle or not window_pid(handle, ctypes.byref(pid)):
        return None
    process = open_process(0x1000, False, pid.value)  # PROCESS_QUERY_LIMITED_INFORMATION, no process memory
    if not process:
        return None
    try:
        path = ctypes.create_unicode_buffer(32768)
        n = wt.DWORD(len(path))
        born, exited, kernel, user = (wt.FILETIME() for _ in range(4))
        current, status = wt.DWORD(), wt.DWORD()
        if (not query_process_path(process, 0, path, ctypes.byref(n))
                or not process_times(process, *map(ctypes.byref, (born, exited, kernel, user)))
                or not process_exit_code(process, ctypes.byref(status)) or status.value != 259
                or not window_pid(handle, ctypes.byref(current)) or current.value != pid.value):
            return None
        resolved = os.path.normcase(str(_disk_path(path.value, '.exe')))
        return resolved, pid.value, (born.dwHighDateTime << 32) | born.dwLowDateTime
    finally:
        close_handle(process)


class _ForegroundEpoch:
    """Observe EVENT_SYSTEM_FOREGROUND on its own Windows message pump."""

    def __init__(self):
        self.ready, self.stop = threading.Event(), threading.Event()
        self.value = None
        self.thread = threading.Thread(target=self._run, daemon=True, name='rare-kibo-foreground')

    def _run(self):
        @win_event_proc
        def changed(*_):
            if self.value is not None:
                self.value += 1

        hook = None
        try:
            # Out-of-context; no injection or reading process memory.
            hook = hook_event(3, 3, None, changed, 0, 0, 0)
            if not hook:
                return
            self.value = 0
            self.ready.set()
            msg = wt.MSG()
            while not self.stop.is_set():
                # PeekMessage services the delivered WinEvent callbacks.
                for _ in range(64):
                    if not peek(ctypes.byref(msg), None, 0, 0, 1):
                        break
                    dispatch_message(ctypes.byref(msg))
                self.stop.wait(.01)
        finally:
            self.value = None
            if hook:
                unhook_event(hook)
            self.ready.set()

    def read(self):
        return self.value


def _client_box_fully_visible(context):
    dc = get_dc(context.handle)
    try:
        return bool(dc and _client_crop_visible(dc, context.handle, context.box))
    finally:
        if dc:
            release_dc(context.handle, dc)


def _alert_crop_still_visible(context, excluded):
    previous_dpi = set_capture_dpi(-4) if set_capture_dpi else None
    try:
        _check_crop_visibility(context, excluded)
        return _client_box_fully_visible(context)
    finally:
        if previous_dpi:
            set_capture_dpi(previous_dpi)


class RareGameSource:
    """Foreground-only client crops; no tracking state or access to the desktop DC."""

    def __init__(self, profile, roi, title, auto_scale, shared, *, epoch, target=None):
        self.profile, self.roi, self.auto_scale, self.shared = profile, roi, auto_scale, shared
        self.epoch, self.target = epoch, target
        self.titles = tuple(t.casefold() for t in ([str(title)] if title else
                                                  ['蓝色星原', 'Azur Promilia', 'AzurPromilia']))
        self.previous = None

    def sample(self):
        try:
            return self._sample()
        except (OSError, ValueError):
            return None

    def _sample(self):
        hwnd = foreground()
        if self.target is not None:
            if hwnd != self.target.hwnd:
                return None
            geometry_epoch = self.target.validate()
        title = _window_title(hwnd)
        epoch = self.epoch()
        if (epoch is None or title.casefold() != self.profile.window_title.casefold()
                or not any(t in title.casefold() for t in self.titles)):
            return None
        process = _window_identity(hwnd)
        if process is None or process[0] != self.profile.window_executable:
            return None
        size, origin = _client_geometry(hwnd)
        if size != self.profile.client_size:
            return None
        identity = (hwnd, title, size, origin, process, epoch)
        changed = self.previous is not None and identity != self.previous
        self.previous = identity
        if changed:
            return None  # break pending hit/absence evidence when the capture context changes

        def eligible():
            return ((self.target is None or self.target.validate() == geometry_epoch)
                    and self.epoch() == epoch and foreground() == hwnd and _window_title(hwnd) == title
                    and _window_identity(hwnd) == process and _client_geometry(hwnd) == (size, origin)
                    and foreground() == hwnd and self.epoch() == epoch
                    and (self.target is None or self.target.validate() == geometry_epoch))

        def capture(channel, box):
            if channel is None:
                return False, None  # unconfigured channel does not participate
            if box is None:
                return None, None
            x, y, w, h = box
            if not eligible() or (w, h) != channel.size:
                return None, None
            left, top = origin[0]+x, origin[1]+y
            context = CaptureContext(hwnd, size, (left, top, left+w, top+h), origin)
            try:
                _check_crop_visibility(context, self.shared['excluded'])
                if not eligible():
                    return None, None
                frame = _grab_client_roi(hwnd, x, y, w, h)
                if not eligible():
                    return None, None
                _check_crop_visibility(context, self.shared['excluded'])
                return channel.match(frame), context
            except (ValueError, OSError):
                return None, None

        at = time.monotonic()
        minimap = self.profile.minimap
        try:
            map_box = client_roi(self.roi, size, self.auto_scale) if minimap else None
        except ValueError:
            map_box = None  # do not suppress a separately calibrated viewport
        mini_hit, mini_context = capture(minimap, map_box)
        view_hit, view_context = capture(self.profile.viewport, self.profile.viewport_box)
        if not eligible() or (mini_context is None and view_context is None):
            return None

        def validate():
            try:
                if time.monotonic() - at > 1. or not eligible():
                    return False
                for context in (mini_context, view_context):
                    if context is not None and not _alert_crop_still_visible(context, self.shared['excluded']):
                        return False
                return eligible() and time.monotonic() - at <= 1.
            except (OSError, ValueError):
                return False

        return at, mini_hit, view_hit, validate


def _rare_text(value, limit=64):
    text = ' '.join(str(value).split())
    return text if len(text) <= limit else text[:limit - 1] + '…'


def _rare_window_status(profile, target):
    """Describe a calibration/window mismatch without changing any capture gate."""
    try:
        title = _window_title(target.hwnd)
        if title.casefold() != profile.window_title.casefold():
            return (f'稀有奇波提示当前未匹配：校准窗口标题「{_rare_text(profile.window_title)}」'
                    f'与当前窗口「{_rare_text(title) or "（空）"}」不一致；条件恢复后会自动继续。')
        process = _window_identity(target.hwnd)
        if process is None:
            return '稀有奇波提示当前未匹配：无法确认所选游戏程序；条件恢复后会自动继续。'
        if process[0] != profile.window_executable:
            return '稀有奇波提示当前未匹配：所选游戏程序与校准不一致；条件恢复后会自动继续。'
        size, _ = _client_geometry(target.hwnd)
        if size != profile.client_size:
            return (f'稀有奇波提示当前未匹配：校准客户区 {profile.client_size[0]}×'
                    f'{profile.client_size[1]} 与当前窗口 {size[0]}×{size[1]} 不一致；'
                    '条件恢复后会自动继续。')
    except (OSError, ValueError):
        return '稀有奇波提示当前未匹配：暂时无法读取所选窗口；条件恢复后会自动继续。'
    return ''


def _rare_worker(settings, shared, stop, *, target=None, notify=None):
    # The optional GDI alert path must never introduce a second source in fixed mode.
    if (not WINDOWS or settings.get('rare_kibo_enabled') is not True
            or settings.get('capture_mode') != FOREGROUND_COMPAT or target is None):
        return
    from rare_kibo import alert_sound, calibration_source, calibration_status, monitor
    from vision import ROI
    try:
        # Only the main game image participates in live alerts. Ignore even
        # malformed legacy minimap entries without loading their images.
        path, calibration_origin = calibration_source(settings.get('rare_kibo_calibration'))
        status = calibration_status(path, source=calibration_origin)
        if stop.is_set():
            return
        if status.state != 'ready':
            if notify is not None:
                message = ('稀有奇波提示未启动：未选择校准文件。请在 设置 → 提示音 选择现成校准 JSON，'
                           '或用环境变量 AZUR_RARE_KIBO_CALIBRATION 提供。'
                           if status.state == 'unset' else '稀有奇波提示未启动：' + status.detail)
                notify(message)
            return
        profile = status.profile
        roi = tuple(map(int, settings.get('roi') or ROI))
        if set_capture_dpi:
            set_capture_dpi(-4)
        mismatch = [_rare_window_status(profile, target)]
        if mismatch[0] and notify is not None:
            # Status only: the per-frame gates still decide whether a sound is eligible.
            notify(mismatch[0])

        source = RareGameSource(profile, roi, settings.get('game_title'),
                                settings.get('roi_auto', roi == tuple(ROI)), shared,
                                epoch=lambda: target.witness.foreground_epoch(target.hwnd), target=target)

        def sample():
            shot = source.sample()
            if shot is not None and mismatch[0]:
                mismatch[0] = None
                if notify is not None:
                    notify(None)  # recovered; clear only the alert status
            return shot

        monitor(stop, sample, lambda eligible: alert_sound.request(
            settings.get('rare_kibo_wav'), eligible, automatic=True))
    except Exception as exc:
        # Optional alert errors cannot suspend the tracking worker or publish results.
        if not stop.is_set() and not isinstance(exc, TargetLost):
            error_log.record_error_async('navigation.alert', exc)


def _fast_tracking(area, env):
    return bool(area and env.get('AZUR_FAST_TRACKING', '1') == '1')


def tracking_profile(area, env):
    """Describe the selected tracker without loading its optional runtime."""
    if _fast_tracking(area, env):
        device = 'CUDA' if env.get('AZUR_LOFTR_DEVICE') == 'cuda' else 'CPU'
        engine = f'LoFTR {device}' if env.get('AZUR_LOFTR_WEIGHTS') else 'SIFT'
        return f'局部跟随 · {engine} 后台重定位', .16
    if not area or not env.get('AZUR_LOFTR_WEIGHTS'):
        return '', .16
    return ('LoFTR CUDA', .16) if env.get('AZUR_LOFTR_DEVICE') == 'cuda' else ('LoFTR CPU 慢速', .8)


class TrackingDiagnostic(NamedTuple):
    """Local HUD telemetry only; never supplies position or arrival evidence."""
    stage: str
    capture_ms: float | None
    update_ms: float | None


_TRACKING_LABELS = {
    'indexing': '建索引', 'searching': '搜索中', 'waiting': '等待搜索',
    'no_candidate': '无候选', 'search_failed': '搜索失败', 'expired': '候选过期',
    'rejected': '复核失败', 'duplicate': '重复画面', 'no_frame': '无新帧',
}


class TrackingResult(NamedTuple):
    position: tuple | None
    status: str
    votes: int
    sample_start: float | None  # local monotonic clock, for latency and in-flight samples
    trusted: bool
    captured_at: float | None   # native capture time
    sequence: int               # each published result, including suspensions
    independent: bool = True
    context: CaptureContext | None = None
    heading: float | None = None  # clockwise from map north; only for this capture
    arrival_epoch: int | None = None  # None for background or uncertain focus
    diagnostic: TrackingDiagnostic | None = None
    diagnostic_crop: object | None = None
    capture_sample_id: str = ''
    diagnostic_generation: int | None = None
    diagnostic_source: str = ''


def _open_tracking_diagnostics(settings):
    from experimental_minimap import runtime_experiment_flags
    from tracking_diagnostics import DiagnosticSession
    flags = runtime_experiment_flags(settings, fast=_fast_tracking(settings.get('susu_area'), os.environ))
    recording = settings.get('record_diagnostics') is True
    # Positioning fallbacks are ordinary navigation strategy now. They may be
    # enabled automatically, so they must never start diagnostic recording on
    # their own; only an explicit record_diagnostics request does that.
    effective = {**settings,
                 'experimental_coarse': flags.coarse if recording else False,
                 'experimental_recovery': flags.recovery if recording else False}
    effective.pop('experimental_continuous', None)
    metadata = {}
    area = settings.get('susu_area')
    if isinstance(area, dict):
        area_id = area.get('id')
        if isinstance(area_id, (str, int)) and not isinstance(area_id, bool):
            metadata['area_id'] = str(area_id)
        width, height = area.get('width'), area.get('height')
        if isinstance(width, int) and isinstance(height, int) and width > 0 and height > 0:
            metadata['map_size'] = [width, height]
    return DiagnosticSession(settings.get('_diagnostics_root', 'diagnostics'), flags=effective,
                             capture_mode=settings.get('capture_mode', FIXED),
                             session_metadata=metadata or None)


_NOTE_EVENTS = {
    'search_started': 'proposal',
    'coarse_candidate': 'coarse_candidate', 'verify_current': 'verification',
    'verify_second': 'verification', 'duplicate': 'verification', 'rejected': 'rejected',
    'search_failed': 'search_failed', 'no_candidate': 'no_candidate', 'timeout': 'timeout',
    'motion_veto': 'motion_veto',
}


ORIGIN_TTL = 2.0   # equals the fast tracker's asynchronous proposal validity
ORIGIN_LIMIT = 3   # only search-origin frames are retained; never the consumer


def _prune_origins(origins, now):
    """Keep at most a few recent search-origin crops inside the search TTL."""
    return [crop for crop in origins if now - crop.captured_at <= ORIGIN_TTL][-ORIGIN_LIMIT:]


def _origin_crop(origins, note, backend):
    """The retained frame the search actually saw, or None; never the consumer frame."""
    for crop in reversed(origins):
        if (crop.sample_id == note.sample and crop.captured_at == note.captured_at
                and crop.generation == note.generation and crop.backend == backend):
            return crop
    return None


def _record_experiment_notes(session, notes, sample_id, captured_at, backend, generation, capture_ms, crop,
                             origins=()):
    from tracking_diagnostics import DiagnosticEvent
    for note in notes:
        event = _NOTE_EVENTS.get(note.phase)
        if event is None:
            continue
        paired = (note.sample, note.captured_at, note.generation) == (sample_id, captured_at, generation)
        if note.phase == 'no_candidate':
            # Only the retained origin frame may back an asynchronous search
            # verdict. A same-id consumer frame is never attached.
            crop_for_note = _origin_crop(origins, note, backend)
        else:
            crop_for_note = crop if paired else None
        session.emit(DiagnosticEvent(event=event, elapsed_ms=0., sample_id=note.sample,
            stage=note.phase, reason=note.reason, backend=backend, generation=note.generation,
            source=note.source, candidate_count=note.candidate_count, candidate_xy=note.candidate,
            captured_at=note.captured_at, capture_ms=capture_ms if paired else None,
            scores=note.scores, candidate_scale=note.scale, proposal_backend=note.backend),
            crop=crop_for_note)


def _record_tracking_summary(session, result, *, trusted, fresh):
    from tracking_diagnostics import DiagnosticEvent
    if session is None or not session.enabled or result.diagnostic is None:
        return
    stage = result.diagnostic.stage
    if stage != 'locked':
        return  # Tracker phase failures are emitted by the worker, not replayed here.
    accepted = trusted and fresh
    event = 'locked' if accepted else 'rejected'
    context = result.context
    session.emit(DiagnosticEvent(event=event, elapsed_ms=0., sample_id=result.capture_sample_id or '0',
        stage=event, reason=('stale' if trusted else 'invalid') if event == 'rejected' else '',
        backend=context.backend if context else '',
        generation=result.diagnostic_generation, capture_ms=result.diagnostic.capture_ms,
        source=result.diagnostic_source,
        timings_ms=(result.diagnostic.update_ms,) if result.diagnostic.update_ms is not None else None,
        captured_at=result.captured_at, candidate_count=result.votes,
        trusted_xy=result.position if accepted else None), crop=result.diagnostic_crop if accepted else None)


_SEARCH_LAYERS = {'standard': 'standard', 'coarse': 'coarse'}
_STANDARD_MISS_REASONS = frozenset({'sift_miss', 'loftr_not_configured',
                                    'no_index_candidate', 'inference_rejected', 'precheck_skipped'})


def _search_reason(notes):
    """Bounded token for a failed or timed-out search attempt; never free text."""
    for note in notes:
        layer = _SEARCH_LAYERS.get(note.source)
        if layer is None:
            continue
        if note.phase == 'search_failed':
            return layer + '_execution_error'
        if note.phase == 'timeout':
            return layer + '_timeout'
    return ''


def _worker_observation(valid, notes):
    """Classify one independent update and its bounded reason evidence."""
    if valid:
        return Observation.WORKER_LOCK, ''
    # These are consumable tracker notes, not HUD states. In particular, a
    # bounds or motion veto by itself does not establish a failed verification.
    for note in notes:
        if note.phase in ('rejected', 'verify_second') and note.reason == 'correlation_failed':
            return Observation.VERIFICATION_REJECTED, ''
    for note in notes:
        if note.phase == 'no_candidate':
            layer = _SEARCH_LAYERS.get(note.source)
            if layer == 'coarse':
                # Only a completed coarse attempt may claim a miss; a throttled
                # coarse poll reports the generic reason instead.
                return Observation.NO_CANDIDATE, ('coarse_no_match' if note.reason == 'no_match' else '')
            if layer == 'standard' and note.reason in _STANDARD_MISS_REASONS:
                return Observation.NO_CANDIDATE, 'standard_' + note.reason
            return Observation.NO_CANDIDATE, ''
    return Observation.UNCLASSIFIED, _search_reason(notes)


def _tracking_worker(settings, shared, stop, results, map_size, *, target=None, terrain_mask_for=None):
    """Optionally accept a per-capture mask producer (rgb, timestamp) -> native mask."""
    source = tracker = None
    worker_start = time.monotonic()
    error_stage = 'navigation.setup'
    fast = False
    sample_start = captured_at = None
    capture_ms = update_ms = None
    sequence = 0
    diagnostic_pixels = None
    experiment_notes = ()
    capture_sample_id = ''
    sample_generation = None
    diagnostic_session = shared.get('diagnostic_session')
    tracking_report = shared.get('tracking_report')
    retained_origins = []  # bounded raw search-origin crops; cleared on continuity breaks

    def publish(pos, status, votes, trusted=False, *, independent=True, context=None,
                heading=None, arrival_epoch=None, stage='unavailable', diagnostic_context=None, diagnostic_source=''):
        nonlocal sequence
        if stop.is_set():
            return
        sequence += 1
        diagnostic_crop = None
        sample_context = diagnostic_context or context
        backend = sample_context.backend if sample_context is not None else ''
        if diagnostic_pixels is not None and capture_sample_id and captured_at is not None:
            from tracking_diagnostics import DiagnosticCrop
            diagnostic_crop = DiagnosticCrop(capture_sample_id, float(captured_at), backend, sample_generation, True,
                                             *diagnostic_pixels)
        if diagnostic_session is not None and diagnostic_session.enabled:
            _record_experiment_notes(diagnostic_session, experiment_notes, capture_sample_id, captured_at,
                                     backend, sample_generation, capture_ms, diagnostic_crop,
                                     origins=tuple(retained_origins))
        result = TrackingResult(pos, status, votes, sample_start, trusted, captured_at, sequence,
                                independent, context, heading, arrival_epoch,
                                TrackingDiagnostic(stage, capture_ms, update_ms), diagnostic_crop, capture_sample_id,
                                sample_generation, diagnostic_source)
        shared['capture_idle'] = None
        try:
            results.get_nowait()
        except queue.Empty:
            pass
        results.put_nowait(result)
    try:
        from vision import Tracker, ROI
        from minimap_evidence import canonical_mask, enough_terrain
        from minimap_symbols import boss_avatar_holes, color_terrain_mask
        from experimental_minimap import ExperimentDiagnostic, runtime_experiment_flags
        experiment_flags = runtime_experiment_flags(settings, fast=_fast_tracking(settings.get('susu_area'), os.environ))
        diagnostic_sample = 0
        session_described = False

        roi = tuple(map(int, settings.get('roi') or ROI))
        if len(roi) != 4 or min(roi[:2]) < 0 or min(roi[2:]) <= 0:
            raise ValueError('无效的小地图取景范围')
        # Only apply the color mask to the native HUD, not a manual crop.
        native_roi = (55, 33, 180, 180)
        native_mask = roi == native_roi
        error_stage = 'navigation.source'
        source = LiveSource(roi, auto_scale=settings.get('roi_auto', roi == tuple(ROI)), target=target,
                            capture_mode=settings.get('capture_mode', FIXED), stop=stop)
        error_stage = 'navigation.tracker'
        area = settings.get('susu_area')
        _, sample_interval = tracking_profile(area, os.environ)
        profile = 'reference_tracker'
        if area:
            from susu_tracker import tracker_for
            weights = os.environ.get('AZUR_LOFTR_WEIGHTS')
            fast = _fast_tracking(area, os.environ)
            options = {'fast': True} if fast else {}
            if weights:
                options.update(loftr_weights=weights, device=os.environ.get('AZUR_LOFTR_DEVICE', 'cpu'))
            tracker = tracker_for(area, **options)
            profile = 'fast_sift' if fast else 'legacy_sift'
            if weights:
                profile += '_loftr_fallback'
            if fast and hasattr(tracker, 'configure_experiments'):
                tracker.configure_experiments(coarse_enabled=experiment_flags.coarse)
                if experiment_flags.recovery:
                    from susu_tracker import FastSusuTracker
                    if isinstance(tracker, FastSusuTracker):
                        tracker.recovery_enabled = experiment_flags.recovery
        else:
            tracker = Tracker()
        if tracking_report is not None:
            tracking_report.tracker_ready(profile)
        lost = None
        previous_pixels = previous_context = None
        # Worker-local numbering preserves token identity without exporting native handles
        # or retaining retired generations. The original token still governs validation.
        active_token, generation_number = None, 0
        next_report = worker_start
        while not stop.is_set():
            sample_start = start = time.monotonic()
            captured_at = capture_ms = update_ms = None
            capture_sample_id, diagnostic_pixels, experiment_notes = '', None, ()
            sample_generation = None
            error_stage = 'navigation.capture'
            independent = capture_veto = False
            try:
                try:
                    rgb, captured_at = source.read(shared['excluded'])
                finally:
                    capture_ms = (time.monotonic() - start) * 1000
                error_stage = 'navigation.update'
                diagnostic_sample += 1
                capture_sample_id = str(diagnostic_sample)
                context = source.capture_context
                token = context.generation if context is not None else None
                if token is not None:
                    if token is not active_token:
                        generation_number += 1
                    sample_generation = generation_number
                active_token = token
                if previous_context is not None and context != previous_context:
                    tracker.reset_tracking()
                    previous_pixels = None
                    retained_origins.clear()
                previous_context = context
                # Live capture requires independent raw image content.
                # Capture clock differences alone cannot confirm arrival.
                pixels = (rgb.shape, rgb.tobytes())
                independent = pixels != previous_pixels
                previous_pixels = pixels
                if diagnostic_session is not None and diagnostic_session.enabled and diagnostic_session.screenshots:
                    diagnostic_pixels = (rgb.shape[1], rgb.shape[0], pixels[1])
                mask_kwargs = {}
                boss = None
                if terrain_mask_for is not None:
                    mask = terrain_mask_for(rgb, captured_at)
                    if mask is not None:
                        mask_kwargs['terrain_mask'] = mask
                else:
                    if native_mask and context is not None and context.size == (1920, 1080):
                        x, y, w, h = native_roi
                        ox, oy = context.origin
                        if context.box == (ox+x, oy+y, ox+x+w, oy+y+h):
                            mask = color_terrain_mask(rgb)
                            if mask is not None and enough_terrain(canonical_mask(mask, rgb.shape)):
                                mask_kwargs.update(terrain_mask=mask, allow_raw_fallback=True)
                    # The boss portrait detector works in the canonical frame, so
                    # a scaled ROI (e.g. a 150 px crop) gets the same exclusion as
                    # the native 180 px layout. Square crops only.
                    if (rgb.ndim == 3 and rgb.shape[0] == rgb.shape[1]
                            and min(rgb.shape[:2]) >= 40):
                        boss = boss_avatar_holes(rgb)
                if boss is not None:
                    # A confirmed boss portrait is a hard occluder: never search
                    # raw regional pixels again, and keep the portrait out of every
                    # local recheck regardless of capture scale.
                    mask_kwargs.pop('allow_raw_fallback', None)
                    mask = boss if 'terrain_mask' not in mask_kwargs else np.minimum(
                        mask_kwargs['terrain_mask'], boss)
                    mask_kwargs['terrain_mask'] = mask
                    if area is not None:
                        mask_kwargs['boss_mask'] = boss
                if diagnostic_session is not None and not session_described:
                    # First sample the tracker consumes. roi_effective is client-
                    # relative (box minus client origin); the screen origin is never
                    # recorded, and a scalar canonical scale is kept only for a
                    # square crop, where it is meaningful.
                    describe = getattr(diagnostic_session, 'describe_capture', None)
                    if describe is not None:
                        crop_h, crop_w = rgb.shape[:2]
                        effective = None
                        if context is not None:
                            left, top, right, bottom = context.box
                            ox, oy = context.origin
                            effective = (left - ox, top - oy, right - left, bottom - top)
                        describe(
                            roi_requested=roi,
                            roi_effective=effective,
                            client_size=context.size if context is not None else None,
                            crop_size=(int(crop_w), int(crop_h)),
                            canonical_scale=(180.0 / crop_w) if crop_w == crop_h and crop_w else None,
                            terrain_mask='terrain_mask' in mask_kwargs or 'boss_mask' in mask_kwargs)
                    session_described = True
                if context is not None:
                    def validate():
                        nonlocal capture_veto
                        try:
                            _validate_capture(context, shared['excluded'])
                            if context.backend == 'window' and not _window_frame_current(captured_at):
                                raise ValueError('窗口取景暂无新画面')
                        except (OSError, ValueError):
                            capture_veto = True
                            raise
                    mask_kwargs['validate'] = validate
                update_start = time.monotonic()
                try:
                    if fast:
                        mask_kwargs.update(diagnostic_sample=capture_sample_id, generation=sample_generation)
                    pos, trusted, votes = tracker.update(rgb, captured_at, **mask_kwargs)
                    if fast and hasattr(tracker, 'pop_diagnostics'):
                        experiment_notes += tracker.pop_diagnostics()
                finally:
                    update_ms = (time.monotonic() - update_start) * 1000
                # Retain only the frame a search actually consumed. The note
                # carries the origin sample/time identity; a later no_candidate
                # may attach it only when all identities still match.
                if context is not None and diagnostic_pixels is not None:
                    for note in experiment_notes:
                        if (note.phase == 'search_started' and note.sample == capture_sample_id
                                and note.captured_at == captured_at):
                            from tracking_diagnostics import DiagnosticCrop
                            retained_origins[:] = _prune_origins(
                                [*retained_origins, DiagnosticCrop(
                                    capture_sample_id, float(captured_at), context.backend,
                                    sample_generation, True, *diagnostic_pixels)],
                                float(captured_at))
                            break
                if context is not None and not trusted:
                    validate()
                report_capture_veto = False
                if context is not None and context.backend == 'window':
                    try:
                        _validate_capture(context, shared['excluded'])
                    except (OSError, ValueError):
                        diagnostic_pixels = None
                        report_capture_veto = True
                if report_capture_veto:
                    retained_origins.clear()  # A broken capture cannot vouch for an old frame.
                valid = trusted and pos is not None and 0 <= pos[0] < map_size[0] and 0 <= pos[1] < map_size[1]
                if valid:
                    # Tracker verifies two consistent samples before restoring confidence.
                    lost = None
                    method = getattr(tracker, 'last_method', '')
                    source_name = tracker.last_proposal_source if fast and method == 'relock' else method
                    publish((float(pos[0]), float(pos[1])), '已定位', votes, trusted=True,
                            independent=independent, context=context,
                            arrival_epoch=source.arrival_epoch if context is not None else None,
                            stage='locked' if independent else 'duplicate',
                            diagnostic_source=source_name)
                else:
                    lost = start if lost is None else lost
                    stage = getattr(tracker, 'last_stage', 'searching') if fast else 'searching'
                    if not independent:
                        stage = 'duplicate'
                    elif stage == 'locked' or trusted:  # Tracker lock was rejected by the output bounds check.
                        stage = 'rejected'
                        experiment_notes += (ExperimentDiagnostic('rejected', 'invalid', 'candidate',
                            capture_sample_id, sample_generation, float(captured_at), candidate_count=votes),)
                    publish(None, '定位中 · 请重新校准' if start-lost >= 3 else '定位中', votes,
                            independent=independent, context=context,
                            diagnostic_context=context, stage=stage)
                if tracking_report is not None and not stop.is_set():
                    if (report_capture_veto or context is not None and context.backend == 'window'
                            and not _window_frame_current(captured_at)):
                        tracking_report.observe(Observation.NO_FRAME, breaks_lock=True)
                    else:
                        tracking_report.frame_received()
                        if independent:
                            observation, reason = _worker_observation(valid, experiment_notes)
                            tracking_report.observe(observation, breaks_lock=not valid, reason=reason)
            except NoNewWindowFrame as exc:
                # A short, healthy poll miss is telemetry. Minimize retires the
                # generation and must clear all evidence, even before restoration.
                retained_origins.clear()  # A capture gap breaks the search-frame continuity.
                if not stop.is_set():
                    minimized = isinstance(exc, WindowMinimized)
                    if tracking_report is not None:
                        tracking_report.observe(Observation.NO_FRAME, breaks_lock=minimized)
                    if diagnostic_session is not None and diagnostic_session.enabled:
                        from tracking_diagnostics import DiagnosticEvent
                        diagnostic_session.emit(DiagnosticEvent(event='no_frame', elapsed_ms=0., sample_id='0',
                            stage='no_frame', backend=previous_context.backend if previous_context else 'window',
                            generation=generation_number if active_token is not None and not minimized else None,
                            capture_ms=capture_ms), crop=None)
                    if minimized:
                        active_token = None
                        if previous_context is not None:
                            tracker.reset_tracking()
                            previous_context = previous_pixels = None
                        publish(None, str(exc), 0, stage='no_frame')
                    else:
                        shared['capture_idle'] = TrackingDiagnostic('no_frame', capture_ms, None)
            except TargetLost as exc:
                retained_origins.clear()
                if not stop.is_set():
                    if tracking_report is not None:
                        tracking_report.observe(Observation.NO_FRAME, breaks_lock=True)
                    if isinstance(exc, ObserverFailed):
                        shared['tracking_error_details'] = exc.details
                if previous_context is not None:
                    tracker.reset_tracking()
                publish(None, str(exc), 0)
                break
            except (OSError, ValueError) as exc:
                retained_origins.clear()
                if stop.is_set():
                    break
                if tracking_report is not None:
                    if capture_veto or error_stage == 'navigation.capture':
                        tracking_report.observe(Observation.NO_FRAME, breaks_lock=True)
                    elif independent:
                        tracking_report.observe(Observation.UNCLASSIFIED, breaks_lock=True)
                # Capture ValueError is also the expected visibility/geometry veto.
                # Broken I/O and tracker failures are actual errors.
                if not capture_veto and (error_stage == 'navigation.update' or isinstance(exc, OSError)):
                    # Throttle recurrent backend errors before doing any file I/O.
                    if start >= next_report:
                        error_log.record_error_async(error_stage, exc, elapsed_ms=(time.monotonic() - start)*1000)
                        next_report = start + 5.0
                # Invalid samples drop the lock and any pending asynchronous proposal.
                if previous_context is not None and previous_context.backend == 'window':
                    tracker.reset_tracking()
                else:
                    # Keep the historical invalid-sample path for screen capture.
                    tracker.update(np.empty((0, 0, 3), dtype=np.uint8), start)
                previous_context = previous_pixels = None
                lost = None
                diagnostic_pixels, experiment_notes = None, ()
                publish(None, str(exc), 0)
            stop.wait(max(.005, sample_interval - (time.monotonic()-start)))
    except TargetLost as exc:
        if isinstance(exc, ObserverFailed) and not stop.is_set():
            shared['tracking_error_details'] = exc.details
        publish(None, str(exc), 0)
    except Exception as exc:
        retained_origins.clear()
        if not stop.is_set():
            diagnostic_pixels, experiment_notes = None, ()
            entry = error_log.record_error(error_stage, exc, elapsed_ms=(time.monotonic() - worker_start)*1000)
            shared['tracking_error_details'] = entry
            publish(None, '导航已暂停 · 请查看本机错误详情', 0)
    finally:
        for resource in (tracker if fast else None, source):
            if resource is not None:
                try:
                    resource.close()
                except Exception as exc:
                    error_log.record_error_async('navigation.cleanup', exc)


def _window_frame_current(captured_at):
    return captured_at is not None and 0 <= time.monotonic()-captured_at < MAX_FRAME_AGE


HUD_BAR = '#122641'
HUD_ICE = '#91e4ff'
HUD_GOLD = '#ffcf77'
HUD_FONT = ('Microsoft YaHei UI', -13)
HUD_TITLE = ('Microsoft YaHei UI', -15, 'bold')
HUD_LAMPS = {'locked': '#69d99e', 'searching': '#ffd07c', 'paused': '#ff9c91'}


def hud_tracking_display(status: str) -> tuple[str, str]:
    if status == '已定位':
        return 'locked', status
    searching = status.startswith('定位中') or status == '取景已更新 · 正在重新定位'
    return ('searching' if searching else 'paused'), status


def _hud_shortcut(key):
    """Normalize equivalent function-key spellings for display, not binding."""
    key = str(key)
    prefix, separator, button = key.strip().rpartition('+')
    if button.upper().startswith('F') and button[1:].isdigit():
        try:
            _, virtual_key = parse_key(key)
        except ValueError:
            return key
        return f'{prefix}{separator}F{virtual_key - 111}'
    return key


def _session_keys(keys, free):
    """Drop route-only shortcuts so a free session never grabs them globally."""
    if not free:
        return dict(keys)
    return {action: key for action, key in keys.items()
            if action not in (*PROGRESS_ACTIONS, 'view')}


def _hud_action(canvas, box, theme, action, *, primary=False):
    x1, y1, x2, y2 = box
    r = min(6, (x2-x1)/2, (y2-y1)/2)
    # Doubled points keep the sides straight in Tk's smoothed polygon.
    points = (x1+r, y1, x1+r, y1, x2-r, y1, x2-r, y1, x2, y1,
              x2, y1+r, x2, y1+r, x2, y2-r, x2, y2-r, x2, y2,
              x2-r, y2, x2-r, y2, x1+r, y2, x1+r, y2, x1, y2,
              x1, y2-r, x1, y2-r, x1, y1+r, x1, y1+r, x1, y1)
    canvas.create_polygon(*points, smooth=True, outline=theme.line,
                          fill=theme.accent if primary else theme.surface,
                          activefill=theme.primary_hover if primary else theme.hover,
                          tags=(f'act:{action}',))


_STOP_SIZE = (155, 42)
_STOP_KEY = '#fa01fa'
_STOP_DRAG_SLOP = 5
_STOP_DEFAULT_GEOMETRY = f'{_STOP_SIZE[0]}x{_STOP_SIZE[1]}-12+12'
_HUD_DEFAULT_GEOMETRY = '360x300+350+70'
_TK_ERRORS = (AttributeError, TypeError, ValueError, tk.TclError)


def _desktop_bounds(win):
    """Return the virtual desktop as (left, top, right, bottom).

    Tk's virtual root covers secondary monitors on the platforms where it is
    populated. Windows exposes the complete virtual screen through metrics,
    including monitors left of or above the primary one.
    """
    if WINDOWS:
        try:
            metrics = ctypes.windll.user32.GetSystemMetrics
            left, top = int(metrics(76)), int(metrics(77))
            width, height = int(metrics(78)), int(metrics(79))
            if width > 0 and height > 0:
                return left, top, left + width, top + height
        except (AttributeError, OSError, ValueError):
            pass
    try:
        left, top = int(win.winfo_vrootx()), int(win.winfo_vrooty())
        width, height = int(win.winfo_vrootwidth()), int(win.winfo_vrootheight())
        if width > 0 and height > 0:
            return left, top, left + width, top + height
    except _TK_ERRORS:
        pass
    try:
        return 0, 0, int(win.winfo_screenwidth()), int(win.winfo_screenheight())
    except _TK_ERRORS:
        return 0, 0, 0, 0


def _primary_screen(win):
    """Return the primary screen size Tk uses for right/bottom offsets."""
    try:
        return int(win.winfo_screenwidth()), int(win.winfo_screenheight())
    except _TK_ERRORS:
        return 0, 0


def _parse_geometry(geometry, bounds, screen=None):
    """Resolve a saved Tk geometry to an absolute (w, h, x, y) or None."""
    if not isinstance(geometry, str):
        return None
    text = geometry.strip()
    position = 0

    def digits():
        nonlocal position
        start = position
        while position < len(text) and text[position].isascii() and text[position].isdigit():
            position += 1
        return text[start:position]

    width_text = digits()
    if position >= len(text) or text[position] != 'x':
        return None
    position += 1
    height_text = digits()
    if not width_text or not height_text:
        return None
    coords = []
    while position < len(text):
        sign = text[position]
        if sign not in '+-':
            return None
        position += 1
        negative = position < len(text) and text[position] == '-'
        if negative:
            position += 1
        value_text = digits()
        if not value_text:
            return None
        coords.append((sign, -int(value_text) if negative else int(value_text)))
    if len(coords) != 2:
        return None
    width, height = int(width_text), int(height_text)
    if not (0 < width <= 32768 and 0 < height <= 32768):
        return None
    _, _, right, bottom = bounds
    screen_width, screen_height = screen if screen is not None else (right, bottom)
    def axis(sign, value, extent, high):
        # A leading '+' stores an absolute coordinate; a lone '-' means the
        # distance from the primary screen's right/bottom edge, as Tk itself
        # interprets it. A secondary monitor right of the primary monitor must
        # not move a primary-relative placement onto its own right edge.
        if sign == '+':
            return value
        if value < 0:
            return None
        return high - value - extent

    x = axis(coords[0][0], coords[0][1], width, screen_width)
    y = axis(coords[1][0], coords[1][1], height, screen_height)
    if x is None or y is None:
        return None
    return width, height, x, y


def _visible_position(x, y, width, height, bounds):
    left, top, right, bottom = bounds
    return x < right and y < bottom and x + width > left and y + height > top


def _remembered_geometry(geometry, default, bounds, screen=None):
    """Restore a saved HUD placement, or its default when it is not visible."""
    parsed = _parse_geometry(geometry, bounds, screen)
    if parsed is None:
        return default
    width, height, x, y = parsed
    if not _visible_position(x, y, width, height, bounds):
        return default
    return f'{width}x{height}+{x}+{y}'


def _remembered_stop_position(value, default, bounds):
    """Restore the stop button independently; offscreen values use default."""
    if (isinstance(value, (list, tuple)) and len(value) == 2
            and all(type(n) is int and abs(n) <= 32768 for n in value)):
        x, y = value
        if _visible_position(x, y, *_STOP_SIZE, bounds):
            return f'{_STOP_SIZE[0]}x{_STOP_SIZE[1]}+{x}+{y}'
    return default


def _stop_face(palette, fill):
    """Draw rounded artwork with no opaque paper-colored backing."""
    width, height = _STOP_SIZE
    face = Image.new('RGBA', (width, height))
    # Windows removes the exact key color; a binary edge avoids magenta fringes.
    ImageDraw.Draw(face).rounded_rectangle((0, 0, width-1, height-1), radius=9,
                                          fill=fill, outline=palette.line, width=1)
    return face


def _hud_text(canvas, x, y, text, width, *, backing=None, **style):
    """Fit a single line to its lane using the rendered font's pixel bounds."""
    text = ' '.join(str(text).splitlines())
    item = canvas.create_text(x, y, text=text, **{'font': HUD_FONT, 'anchor': 'w', **style})
    bounds = canvas.bbox(item)
    if width is not None and isinstance(bounds, tuple) and bounds[2] - bounds[0] > width:
        low, high = 0, len(text)
        while low < high:
            mid = (low + high + 1) // 2
            canvas.itemconfigure(item, text=text[:mid] + '…')
            bounds = canvas.bbox(item)
            if bounds[2] - bounds[0] <= width:
                low = mid
            else:
                high = mid - 1
        canvas.itemconfigure(item, text=text[:low] + '…')
        bounds = canvas.bbox(item)
        if bounds[2] - bounds[0] > width:
            canvas.itemconfigure(item, text='')
            return
    if backing and isinstance(bounds, tuple):
        x1, y1, x2, y2 = bounds
        plate = canvas.create_rectangle(x1-3, y1-1, x2+3, y2+1, fill=backing, outline='')
        canvas.tag_lower(plate, item)
    return bounds


def _clip_ray(cx, cy, tx, ty, w, h):
    dx, dy = tx-cx, ty-cy
    t = min(1., (w-cx if dx > 0 else -cx)/dx if dx else 1.,
            (h-cy if dy > 0 else -cy)/dy if dy else 1.)
    return cx + dx*t, cy + dy*t


class Navigator:
    """Owns two aligned top-level windows, a viewer and two stoppable workers."""

    free = False  # Bare instances (tests) behave as normal route navigation.

    def __init__(self, root, route, map_image, image_path, on_progress, on_close, settings, *,
                 target=None, on_indexed_progress=None, progress_error=None, free=False):
        self.target = target
        if target is None:
            raise ValueError('请先选择本次导航的游戏窗口')
        target.validate()
        self.free = bool(free)
        if self.free:
            # A free session owns no route: route points, progress, arrival
            # votes and route persistence callbacks cannot reach the HUD.
            route = dict(route, points=[], progress=[])
            on_progress = on_indexed_progress = progress_error = None
        self.root, self.route, self.map = root, route, map_image
        self.image_path, self.on_progress, self.on_close = image_path, on_progress, on_close
        self.on_indexed_progress = on_indexed_progress
        self.progress_error = progress_error
        # Saved manual actions can be sparse when a prior target was reached
        # automatically. Only a contiguous manual prefix can be resumed.
        history = route.get('progress', [])
        start = next((i for i, action in enumerate(history) if action is None), len(history))
        self.session = NavigationSession(route['points'], route.get('mode', ROUTE_FOLLOWING),
                                         settings.get('arrival_radius', 18), start)
        self.steps = [(None, False)] * self.session.index
        self.last_sequence = self.last_context = None
        self.last_focus_epoch = self.last_window_stamp = None
        self.target_changed_at = None
        self.displayed_target = None  # Tk publishes one immutable (generation, index) snapshot
        self.settings = settings
        self.capture_mode = effective_capture_mode(settings)
        area = settings.get('susu_area')
        area_name = area.get('name') if isinstance(area, dict) else None
        self.free_title = '自由导航' + (f' · {area_name}' if area_name else '')
        self.keys = {**DEFAULT_KEYS, **settings.get('keys', {})}
        # Free navigation must not reserve route-only global shortcuts.
        self.session_keys = _session_keys(self.keys, self.free)
        self.actions, self.results = queue.Queue(), queue.Queue(maxsize=1)
        self.stop = threading.Event()
        self.closed = self.interactive = self.hidden = False
        self.status, self.warning, self.rare_warning, self.position, self.votes = '定位中', '', '', None, 0
        self.diagnostic = self.capture_idle = None
        self.feedback, self.feedback_until = '', 0
        self.viewer = self.after_id = self.cached_map = None
        self.drag = None
        self.metrics = {'frames': 0, 'hz': 0., 'p95_ms': 0.}
        self.timings = []
        self.root_state = root.state()
        self._hud_moved = self._stop_moved = False
        self.screen_bounds = _desktop_bounds(root)
        self.screen_size = _primary_screen(root)
        geometry = _remembered_geometry(settings.get('geometry'), _HUD_DEFAULT_GEOMETRY,
                                        self.screen_bounds, self.screen_size)
        self.geometry = geometry
        self._startup_windows = []
        self.diagnostic_session = self.rare_monitor_stop = None
        self.threads = []
        try:
            root.withdraw()
            self._initialize_windows_and_workers(geometry, target)
        except Exception:
            self._abort_start()
            raise
        finally:
            self._startup_windows = None

    def _initialize_windows_and_workers(self, geometry, target):
        root, map_image = self.root, self.map
        # Every worker observes the effective mode: the rare-kibo alert locks
        # the session to screen capture without losing the stored preference.
        settings = {**self.settings, 'capture_mode': self.capture_mode}
        self.background = self._window(geometry)
        self.background.attributes('-alpha', min(1, max(.08, float(settings.get('opacity', .45)))))
        self.base = tk.Canvas(self.background, bg=HUD_BAR, highlightthickness=0)
        self.base.pack(fill='both', expand=True)
        self.hud = self._window(geometry)
        keycolor = '#fa01fa'
        if WINDOWS:
            self.hud.attributes('-transparentcolor', keycolor)
        self.canvas = tk.Canvas(self.hud, bg=keycolor if WINDOWS else HUD_BAR, highlightthickness=0)
        self.canvas.pack(fill='both', expand=True)
        self.canvas.bind('<ButtonPress-1>', self._press)
        self.canvas.bind('<B1-Motion>', self._drag)
        self.canvas.bind('<ButtonRelease-1>', lambda _: setattr(self, 'drag', None))
        self.hud.bind('<Escape>', lambda _: self.close())
        manager = theme_manager(root)
        stop_geometry = _remembered_stop_position(
            settings.get('stop_position'), _STOP_DEFAULT_GEOMETRY, self.screen_bounds)
        self.stop_window = self._window(stop_geometry)
        if WINDOWS:
            self.stop_window.attributes('-transparentcolor', _STOP_KEY)
        self.stop_button = tk.Label(self.stop_window, text='■   停止导航   F12',
                                    relief='flat', bd=0, padx=0, pady=0, font=HUD_TITLE, compound='center',
                                    highlightthickness=0, cursor='hand2', takefocus=False)
        self.stop_button.pack(fill='both', expand=True)
        self._stop_state, self._stop_armed, self._stop_drag = 'normal', False, None
        for sequence, event in (('<Enter>', 'enter'), ('<Leave>', 'leave'), ('<ButtonPress-1>', 'press'),
                                ('<B1-Motion>', 'motion'), ('<ButtonRelease-1>', 'release')):
            self.stop_button.bind(sequence, lambda e, k=event: self._stop_pointer(e, k))
        manager.bind(self.stop_button, self._apply_stop_theme)
        self.stop_window.deiconify()
        self.stop_window.update_idletasks()
        self.shared = {'excluded': (), 'capture_target': target,
                       'capture_focus': target.witness if target is not None else None}
        self.diagnostic_session = _open_tracking_diagnostics(settings)
        self.shared['diagnostic_session'] = self.diagnostic_session
        self.shared['tracking_report'] = TrackingReport(capture_mode=settings.get('capture_mode', FIXED))
        self.shared['tracking_report'].attach_diagnostics(self.diagnostic_session)
        self._show()
        self._bounds()
        self.threads = [threading.Thread(target=_tracking_worker, args=(dict(settings), self.shared, self.stop, self.results, map_image.size),
                                         kwargs={'target': target}, daemon=True)]
        self.rare_monitor_stop = None
        if WINDOWS:
            if settings.get('rare_kibo_enabled') is True:
                if settings.get('capture_mode') == FOREGROUND_COMPAT:
                    from rare_kibo import alert_monitor
                    frozen_settings = dict(settings)
                    actions = self.actions
                    self.rare_monitor_stop = alert_monitor.start(
                        lambda stop: _rare_worker(frozen_settings, self.shared, stop, target=target,
                                                  notify=lambda message: actions.put(('alert', message))))
                else:
                    self.warning = '稀有奇波提示仅用于前台兼容导航'
                    self.actions.put(('error', self.warning))
            self.threads.append(threading.Thread(target=_keys_worker, args=(self.session_keys, self.stop, self.actions, self._queue_action), daemon=True))
        else:
            self.interactive = True
            for action in DEFAULT_KEYS:
                # Unknown configured actions must not add a binding.
                if action not in self.session_keys:
                    continue
                key = self.keys[action]
                # Mouse side buttons have no Tk keysym sequence here.
                if parse_key(key)[1] in MOUSE_POLL_VKS:
                    continue
                seq = key.replace('Ctrl+', 'Control-').replace('+', '-')
                self.hud.bind(f'<{seq}>', lambda _, a=action: self._act(a))
        for thread in self.threads:
            thread.start()
        manager.bind(self.hud, self._apply_hud_theme)
        self._tick()

    def _abort_start(self):
        """Roll back only resources acquired by this incomplete Navigator."""
        self.closed = True
        self.stop.set()
        def cleanup(fn, *args, **kwargs):
            try:
                fn(*args, **kwargs)
            except Exception as exc:
                error_log.record_error_async('navigation.cleanup', exc)

        if self.diagnostic_session is not None:
            cleanup(self.diagnostic_session.close, timeout=.25)
        if self.rare_monitor_stop is not None:
            from rare_kibo import alert_monitor
            cleanup(alert_monitor.cancel, self.rare_monitor_stop)
        if self.after_id:
            cleanup(self.root.after_cancel, self.after_id)
        for window in reversed(self._startup_windows):
            cleanup(window.destroy)
        for thread in self.threads:
            if thread.ident is not None:
                cleanup(thread.join, timeout=.6)
        if self.root_state != 'withdrawn':
            cleanup(self.root.deiconify)
            if self.root_state in ('zoomed', 'iconic'):
                cleanup(self.root.state, self.root_state)

    def _apply_stop_theme(self, palette):
        backing = _STOP_KEY if WINDOWS else palette.paper
        self.stop_window.configure(bg=backing)
        self.stop_button.configure(bg=backing, fg=palette.accent_text)
        fills = dict(normal=palette.accent, hover=palette.primary_hover, pressed=palette.primary_pressed)
        self._stop_faces = {state: ImageTk.PhotoImage(_stop_face(palette, fill), master=self.stop_window)
                            for state, fill in fills.items()}
        self.stop_button.configure(image=self._stop_faces[self._stop_state])

    def _stop_pointer(self, event, kind):
        if kind == 'enter':
            if not (event.state & 0x100):
                self._stop_drag, self._stop_armed = None, False
            self._stop_state = 'pressed' if self._stop_armed else 'hover'
        elif kind == 'leave':
            self._stop_state = 'normal'
        elif kind == 'press':
            self._stop_armed, self._stop_state = True, 'pressed'
            self._stop_drag = (event.x_root, event.y_root, self.stop_window.winfo_x(), self.stop_window.winfo_y())
        elif kind in ('motion', 'release'):
            if self._stop_drag is None:
                return 'break'
            sx, sy, wx, wy = self._stop_drag
            dx, dy = event.x_root-sx, event.y_root-sy
            if max(abs(dx), abs(dy)) >= _STOP_DRAG_SLOP:
                self._stop_armed = False
            if kind == 'motion':
                if not self._stop_armed:
                    session = getattr(self, 'session', None)
                    if session is not None:
                        session.reset_arrival()
                    self.stop_window.geometry(f'+{wx+dx}+{wy+dy}')
                    self.settings['stop_position'] = [wx+dx, wy+dy]
                    self._stop_moved = True
                    self.stop_window.update_idletasks()
                    self._bounds()
            else:
                click = self._stop_armed and 0 <= event.x < _STOP_SIZE[0] and 0 <= event.y < _STOP_SIZE[1]
                if not self._stop_armed and not click:
                    self.target_changed_at = time.monotonic()  # Do not count a frame already in flight.
                self._stop_drag, self._stop_armed = None, False
                if click:
                    self.close()
                    return 'break'
                self._stop_state = 'normal'
        self.stop_button.configure(image=self._stop_faces[self._stop_state])
        if kind in ('press', 'motion', 'release'):
            return 'break'

    def _apply_hud_theme(self, _palette):
        self._draw()

    def _window(self, geometry):
        win = tk.Toplevel(self.root, takefocus=False)
        if getattr(self, '_startup_windows', None) is not None:
            self._startup_windows.append(win)
        win.withdraw()
        win.overrideredirect(True)
        win.geometry(geometry)
        win.attributes('-topmost', True)
        win.protocol('WM_DELETE_WINDOW', self.close)
        return win

    def _style(self, win, passthrough):
        if WINDOWS:
            handle = ancestor(win.winfo_id(), 2)
            style = get_style(handle, -20) | 0x08000000 | 0x80 | 0x80000  # NOACTIVATE | TOOLWINDOW | LAYERED
            set_style(handle, -20, style | 0x20 if passthrough else style & ~0x20)
            place(handle, -1, 0, 0, 0, 0, 0x33)  # frame changed, no activate / move / size

    def _show(self):
        for win, passthrough in ((self.background, True), (self.hud, not self.interactive)):
            win.update_idletasks()
            self._style(win, passthrough)
            win.deiconify()
            win.update_idletasks()
            self._style(win, passthrough)

        self._raise_stop()

    def _raise_stop(self):
        self.stop_window.lift()
        self._style(self.stop_window, False)

    def _bounds(self):
        boxes = []
        for win in (self.background, self.hud, self.viewer, self.stop_window):
            if win is not None and win.winfo_viewable():
                x, y = win.winfo_rootx(), win.winfo_rooty()
                boxes.append((x, y, x+win.winfo_width(), y+win.winfo_height()))
        self.shared['excluded'] = tuple(boxes)

    def _press(self, event):
        if not self.interactive:
            return
        # The 'current' tag can disappear when a tracking tick redraws the HUD
        # under a stationary pointer. Hit-test the button-press coordinates.
        x, y = self.canvas.canvasx(event.x), self.canvas.canvasy(event.y)
        items = self.canvas.find_overlapping(x, y, x, y)
        tags = self.canvas.gettags(items[-1]) if items else ()
        action = next((t[4:] for t in tags if t.startswith('act:')), None)
        if action:
            self._act(action)
        elif event.y < 54:
            self.drag = event.x_root-self.hud.winfo_x(), event.y_root-self.hud.winfo_y()

    def _drag(self, event):
        if self.drag and self.interactive:
            x, y = event.x_root-self.drag[0], event.y_root-self.drag[1]
            # Tk's '+-N' syntax specifies an absolute negative desktop coordinate.
            geo = f'{self.hud.winfo_width()}x{self.hud.winfo_height()}+{x}+{y}'
            for win in (self.background, self.hud):
                win.geometry(geo)
            self.settings['geometry'] = self.geometry = geo
            self._hud_moved = True

    def _remember_window_positions(self):
        """Capture user-moved positions before the windows are destroyed."""
        if getattr(self, '_hud_moved', False):
            try:
                x, y = self.hud.winfo_x(), self.hud.winfo_y()
                width, height = self.hud.winfo_width(), self.hud.winfo_height()
            except (AttributeError, tk.TclError):
                pass
            else:
                if width > 0 and height > 0:
                    self.settings['geometry'] = self.geometry = f'{width}x{height}+{x}+{y}'
        if getattr(self, '_stop_moved', False):
            try:
                x, y = self.stop_window.winfo_x(), self.stop_window.winfo_y()
            except (AttributeError, tk.TclError):
                pass
            else:
                self.settings['stop_position'] = [int(x), int(y)]

    def _queue_action(self, action):
        if action in ('done', 'skip'):
            self.actions.put(('progress', (action, self.displayed_target)))
        else:
            self.actions.put(('action', action))

    def _tick(self):
        if self.closed:
            return
        dirty = False
        sample_start = None
        self._bounds()
        focus = self.shared.get('capture_focus')
        observe_focus = (getattr(focus, 'foreground_epoch', None) or focus.observe) if focus is not None else None
        if observe_focus is not None:
            try:
                epoch = observe_focus()
            except (OSError, ValueError):
                epoch = None
            if epoch != self.last_focus_epoch:
                self.session.reset_arrival()
                self.last_focus_epoch = epoch
        # Confirm/skip refer to the displayed target. Undo instead operates
        # in FIFO order on the latest valid session step, even while hidden.
        while not self.actions.empty():
            kind, value = self.actions.get_nowait()
            if kind == 'error':
                self.warning = value
                dirty = True
            elif kind == 'alert':
                self.rare_warning = value or ''
                dirty = True
            elif kind == 'progress':
                action, target_stamp = value
                if target_stamp == (self.session.generation, self.session.index):
                    self._act(action)
            elif value not in ('done', 'skip'):
                self._act(value)
                if self.closed:
                    return
        try:
            result = self.results.get_nowait()
        except queue.Empty:
            result = None
        else:
            sample_start = result.sample_start
            self.diagnostic = result.diagnostic
            if self.last_sequence is not None and result.sequence != self.last_sequence+1:
                # The overwritten sample could have lost lock or left the radius.
                self.session.reset_arrival()
            self.last_sequence = result.sequence
            if self.last_context != result.context:
                self.session.reset_arrival()
                self.last_context = result.context
            fresh = self.session.is_fresh(result.captured_at)
            trusted = result.trusted and result.position is not None
            status, votes = result.status, result.votes
            stop_drag = getattr(self, '_stop_drag', None) is not None
            if stop_drag and status == '无法确认前台连续性，已停用自动到达确认':
                # The stop control may briefly take foreground during a drag.
                # Report a neutral pause; trust and arrival checks remain disabled.
                status = '已暂停 · 正在移动停止导航按钮'
            window = result.context is not None and result.context.backend == 'window'
            expected_target = self.shared.get('capture_target')
            if result.context is not None and result.context.target is not None:
                try:
                    if result.context.generation is None:
                        raise ValueError('无法确认窗口取景代际')
                    result.context.generation.validate()
                    if (result.context.foreground_epoch is not None and
                            result.context.target.witness.foreground_epoch() != result.context.foreground_epoch):
                        raise ValueError('已暂停 · 前台窗口已切换，请重新取景')
                except (OSError, ValueError) as exc:
                    trusted, status, votes = False, str(exc), 0
            if (trusted and expected_target is not None and
                    (result.context is None or result.context.target is not expected_target)):
                trusted, status, votes = False, '无法确认结果属于指定窗口', 0
            if trusted and result.context is not None:
                try:
                    _validate_capture(result.context, self.shared['excluded'])
                    if window and not _window_frame_current(result.captured_at):
                        raise ValueError('窗口取景暂无新画面')
                except (OSError, ValueError) as exc:
                    trusted, status, votes = False, str(exc), 0
                    self.diagnostic = None  # the HUD's existing veto takes precedence
            if trusted and fresh:
                self.position = result.position
                self.last_window_stamp = result.captured_at if window else None
            elif not trusted:
                self.last_window_stamp = None
            if fresh or not trusted:
                self.status, self.votes = status, votes
            sample_boundary = result.captured_at if window else sample_start
            in_flight = (sample_boundary is not None and self.target_changed_at is not None and
                         sample_boundary <= self.target_changed_at)
            arrival_allowed = not window and (result.context is None or result.context.target is None)
            if stop_drag:
                arrival_allowed = False
            if observe_focus is not None and result.context is not None:
                # Position trust and permission to vote for arrival are separate.
                try:
                    current = observe_focus(result.context.handle if result.context.target is not None else None)
                except (OSError, ValueError):
                    current = None
                arrival_allowed = (not stop_drag and current is not None
                                   and current == result.arrival_epoch)
                if current != self.last_focus_epoch:
                    self.session.reset_arrival()
                    if current is not None:
                        self.last_focus_epoch = current
            if not self.free and self.session.observe(
                    result.position, trusted and arrival_allowed and not (self.viewer or in_flight),
                    result.captured_at, independent=result.independent):
                self.steps.append(None)
                self.feedback = '已到达 · 未标记探索'
                self.feedback_until = time.monotonic() + 3
            _record_tracking_summary(getattr(self, 'diagnostic_session', None), result, trusted=trusted, fresh=fresh)
            dirty = True
        if self.last_window_stamp is not None:
            try:
                if not _window_frame_current(self.last_window_stamp):
                    raise ValueError('窗口取景暂无新画面')
                if result is None and self.last_context is not None:
                    _validate_capture(self.last_context, self.shared['excluded'])
            except (OSError, ValueError) as exc:
                self.last_window_stamp = None
                self.status, self.votes = str(exc), 0
                self.session.observe(None, False, None)
                dirty = True
        capture_idle = self.shared.get('capture_idle')
        if capture_idle != self.capture_idle:
            # Repeated short poll misses don't force full map redraws.
            dirty |= (capture_idle is None) != (self.capture_idle is None)
            self.capture_idle = capture_idle
        if dirty and not self.hidden:
            self._draw()
        entry = self.shared.pop('tracking_error_details', None) or getattr(self, 'pending_error_details', None)
        if entry is not None:
            self.pending_error_details = None
            parent = getattr(self, 'stop_window', None)
            error_log.show_details(parent, entry, message='导航遇到错误。可查看本机安全详情。', modal=False)
        if dirty and not self.hidden:
            if sample_start is not None and self.status.startswith(('定位中', '已定位')):
                self.hud.update_idletasks()
                now = time.monotonic()
                self.timings.append((now, (now-sample_start)*1000))
                self.metrics['frames'] = len(self.timings)
                if len(self.timings) > 1 and len(self.timings) % 12 == 0:
                    self.metrics.update(hz=(len(self.timings)-1)/(now-self.timings[0][0]),
                                        p95_ms=float(np.percentile([v for _, v in self.timings], 95)))
        self.after_id = self.root.after(40, self._tick)

    def _target(self):
        if self.free:
            return 0, None
        i = self.session.index
        points = self.route['points']
        return i, points[i] if i < len(points) else None

    def _act(self, action):
        if self.closed:
            return
        if action == 'close':
            self.close()
            return
        if self.free and action in (*PROGRESS_ACTIONS, 'view'):
            # A free session exposes localization only; route actions are inert.
            return
        if action == 'view':
            self._view()
        elif action == 'hide':
            if self.viewer:
                self._close_view()
            self.hidden = not self.hidden
            if self.hidden:
                self.background.withdraw()
                self.hud.withdraw()
            else:
                self._show()
        elif action == 'interact' and not self.viewer:
            self.interactive = not self.interactive
            self._style(self.hud, not self.interactive)
        elif action in PROGRESS_ACTIONS and not self.viewer:
            self._advance_manually(action)
        self._draw()

    def _advance_manually(self, action):
        if self.free:
            return
        if self.progress_error and (feedback := self.progress_error()):
            self.feedback = feedback
            self.feedback_until = time.monotonic() + 3
            return
        index, target = self._target()
        if action == 'undo':
            if not index:
                return
            index -= 1
        elif target is None:
            return

        change = None
        feedback = {'done': '已完成', 'skip': '已跳过', 'undo': '已撤销'}[action]
        if action != 'undo' or self.steps[-1] is not None:
            if self.on_indexed_progress:
                # Save before moving the cursor; a failed transaction must not
                # move the HUD. Storing the exact change enables mixed undo.
                success, feedback, change = self.on_indexed_progress(
                    action, index, self.steps[-1] if action == 'undo' else None)
            else:
                # Legacy one-argument callbacks still work for a consecutive
                # manual run; their indices cannot represent automatic gaps.
                success = True
                if self.on_progress and (index == len(self.route.get('progress', [])) - (action == 'undo')):
                    feedback = self.on_progress(action) or feedback
                    change = action
        else:
            success = True
        self.feedback = feedback
        self.feedback_until = time.monotonic() + 3
        if success:
            self.target_changed_at = time.monotonic()
            if action == 'undo':
                self.session.undo()
                self.steps.pop()
            else:
                self.session.skip()
                self.steps.append(change)

    def _draw(self):
        if self.hidden or self.closed:
            return
        c = self.canvas
        w, h = max(1,c.winfo_width()), max(1,c.winfo_height())
        i, target = self._target()
        center = self.position or ((target['x'], target['y']) if target else (self.map.width/2, self.map.height/2))
        cx, cy = w/2, h/2
        left, top = round(center[0]-cx), round(center[1]-cy)
        cache = left, top, w, h
        if self.cached_map != cache:
            self.photo = ImageTk.PhotoImage(self.map.crop((left, top, left+w, top+h)), master=self.base)
            self.base.delete('all')
            self.base.create_image(0, 0, anchor='nw', image=self.photo)
            self.cached_map = cache
        c.delete('all')
        if not WINDOWS:
            c.create_image(0, 0, anchor='nw', image=self.photo)
        # Canvas clips the polyline, including segments crossing the crop with both ends outside.
        points = self.route['points']
        pins, vertices = ([], []) if self.free else visible_route(points, i, self.session.mode)
        if vertices:
            path = [coord for point in vertices for coord in (point['x']-left, point['y']-top)]
            c.create_line(*path, fill='#533e30', width=4)
            c.create_line(*path, fill=HUD_GOLD, width=2)
        now = time.monotonic()
        lamp, status = hud_tracking_display(self.status)
        trusted = self.status == '已定位'
        symbols = self.settings.get('route_symbols', {})
        if target and trusted and self.position:
            tx, ty = target['x']-left, target['y']-top
            c.create_line(cx, cy, *_clip_ray(cx, cy, tx, ty, w, h), fill='#fff1c2', width=2, dash=(6,4))
        for p in reversed(pins):  # keep the current target on top of coincident future pins
            x, y = p['x']-left, p['y']-top
            if not (0 <= x <= w and 0 <= y <= h):
                continue
            if p is not target:
                c.create_oval(x-3, y-3, x+3, y+3, fill=HUD_GOLD, outline='#593f29')
                continue
            symbol = symbols.get(p.get('id'))
            if symbol:
                from marker_style import MarkerRenderer
                if not hasattr(self, 'symbol_renderer'):
                    self.symbol_renderer = MarkerRenderer(c)
                self.symbol_renderer.draw(x, y, symbol)
            else:
                c.create_polygon(x, y-10, x+10, y, x, y+10, x-10, y, fill='#593f29', outline=HUD_GOLD)
                c.create_oval(x-4, y-4, x+4, y+4, fill=HUD_GOLD, outline='')
            _hud_text(c, x+15, y, p['name'], w-x-21, fill='#fff2c7', backing='#342e23')
        if self.position:
            c.create_oval(cx-6, cy-6, cx+6, cy+6, fill=HUD_ICE if trusted else '#a8b1c4', outline='#16324c', width=2)
        palette = theme_manager(self.root).current
        close_width = 62 if self.interactive else 0
        status_width = w-31-close_width
        status_style = dict(fill=palette.heading_text, tags=('hud:status',))
        header = c.create_rectangle(0, 0, w, 54, fill=palette.heading, outline='')
        c.create_rectangle(8, 6, 17, 15, fill=HUD_LAMPS[lamp], outline=palette.heading_text,
                           tags=('hud:status-light',))
        primary, separator, reason = status.partition(' · ')
        if not separator:
            primary, _, reason = status.partition('，')
        status_item = c.create_text(23, 11, text=' '.join(status.splitlines()),
                                    font=HUD_FONT, anchor='w', **status_style)
        bounds = c.bbox(status_item)
        reason_rows = 0
        if isinstance(bounds, tuple) and bounds[2] - bounds[0] > status_width:
            c.delete(status_item)
            _hud_text(c, 23, 11, primary, status_width, **status_style)
            if reason:
                # Keep short actionable clauses on their own rows before any telemetry.
                problem, separator, instruction = reason.partition('，')
                _hud_text(c, 8, 27, problem, w-16, **status_style)
                reason_rows = 1
                if separator:
                    _hud_text(c, 8, 43, instruction, w-16, **status_style)
                    reason_rows += 1
        title_y = 43 + max(0, reason_rows - 1) * 16
        c.coords(header, 0, 0, w, title_y+11)
        c.create_rectangle(0, title_y+10, w, title_y+11, fill=palette.line, outline='')

        engine, _ = tracking_profile(self.settings.get('susu_area'), os.environ)
        source = '实机'
        if self.last_context is not None:
            source = '窗口取景' if self.last_context.backend == 'window' else '屏幕取景'
        diagnostic = self.capture_idle or self.diagnostic
        details = []
        if diagnostic is not None:
            label = _TRACKING_LABELS.get(diagnostic.stage)
            if label:
                details.append(label)
        details.append(source)
        if diagnostic is not None:
            details.extend(f'{name} {ms:.0f}ms' for name, ms in
                           (('取景', diagnostic.capture_ms), ('定位', diagnostic.update_ms)) if ms is not None)
        if engine:
            details.append(engine)
        if self.votes:
            details.append(f'{self.votes} 票')
        if trusted and self.metrics['hz']:
            details.append(f'{self.metrics["hz"]:.1f} Hz · 端到端P95 {self.metrics["p95_ms"]:.0f} ms')
        if not reason_rows:
            _hud_text(c, 8, 27, ' · '.join(details), w-16, fill=palette.heading_text, tags=('hud:diagnostic',))
        if self.free:
            label = self.free_title
        elif target:
            hint = symbols.get(target.get('id'), {}).get('level_hint', '')
            title = ' '.join(part for part in (hint, target['name']) if part)
            label = f'{i+1}/{len(points)}   {title}'
        else:
            label = '路线已完成'
        _hud_text(c, 8, title_y, label, w-16, fill=palette.heading_text, font=HUD_TITLE)
        if self.interactive:
            _hud_action(c, (w-close_width, 2, w-2, 21), palette, 'close')
            _hud_text(c, w-8, 11, '退出 ×', close_width-10, anchor='e', fill=palette.ink, tags=('act:close',))
        arrived = target and target.get('images') and trusted and self.position and math.dist(self.position,(target['x'],target['y'])) <= self.settings.get('arrival_radius', 18)
        if arrived:
            view_tag = ('act:view',)
            _hud_action(c, (3, h-54, w-3, h-24), palette, 'view', primary=True)
            shortcut = _hud_text(c, w-10, h-39, _hud_shortcut(self.keys['view']), w//2-16,
                                 anchor='e', fill=palette.accent_text, tags=view_tag)
            label_right = shortcut[0] - 5 if isinstance(shortcut, tuple) else w-15
            caption = '已到达 · 查看参考图'
            if label_right - 12 < 128:
                caption = '查看参考图'
            _hud_text(c, 12, h-39, f'{caption}（{len(target["images"])}）',
                      label_right-12, fill=palette.accent_text, tags=view_tag)
        c.create_rectangle(0, h-24, w, h, fill=palette.heading, outline=palette.line)
        _hud_action(c, (3, h-22, w-3, h-2), palette, 'interact')
        feedback = self.feedback if now < self.feedback_until else ''
        progress_error = self.progress_error() if self.progress_error else None
        interaction = '恢复穿透' if self.interactive else '交互'
        if self.free:
            # Localization-only footer: no confirmation, skip, undo or image actions.
            footer = progress_error or feedback or self.warning or self.rare_warning or (
                f'{self.keys["interact"]} {interaction}  {self.keys["hide"]} 隐藏  '
                f'{self.keys["close"]} 停止导航')
        else:
            footer = progress_error or feedback or self.warning or self.rare_warning or (f'{self.keys["interact"]} {interaction}  '
                      f'{self.keys["done"]} 确认探索  {self.keys["skip"]} 跳过  '
                      f'{self.keys["undo"]} 撤回  {self.keys["view"]} 看图  {self.keys["hide"]} 隐藏')
        _hud_text(c, 10, h-12, footer, w-20, fill=palette.ink, tags=('act:interact',))
        stamp = (self.session.generation, i)
        if stamp != self.displayed_target:
            self.hud.update_idletasks()
            self.displayed_target = stamp

    def _view(self):
        if self.viewer:
            self.viewer.lift()
            self._raise_stop()
            return
        _, target = self._target()
        if not target or not target.get('images'):
            self.stop_button.configure(text='无参考图 · 停止导航')
            return
        self.stop_button.configure(text='■   停止导航   F12')
        self.session.reset_arrival()
        win = self.viewer = tk.Toplevel(self.root)
        theme_manager(self.root).bind(win, lambda theme: win.configure(background=theme.paper))
        win.title(target['name'] + ' · 参考图')
        win.attributes('-topmost', True)
        win.protocol('WM_DELETE_WINDOW', self._close_view)
        self.view_index = 0
        image = ttk.Label(win, anchor='center')
        image.pack(fill='both', expand=True, padx=12, pady=12)
        ttk.Label(win, text=target.get('note', ''), wraplength=540).pack(padx=12)
        controls = ttk.Frame(win)
        controls.pack(padx=12, pady=10)
        counter = ttk.Label(controls)
        def show(step):
            files = target['images']
            self.view_index = (self.view_index+step) % len(files)
            try:
                with Image.open(self.image_path(files[self.view_index])) as source:
                    thumb = ImageOps.exif_transpose(source)
                    thumb.thumbnail((min(800, win.winfo_screenwidth()*3//4), min(560, win.winfo_screenheight()*2//3)), Image.Resampling.LANCZOS)
                    self.view_photo = ImageTk.PhotoImage(thumb, master=win)
                image.configure(image=self.view_photo, text='')
            except (OSError, ValueError) as exc:
                image.configure(image='', text='参考图无法打开。请检查路线附图文件。')
                # This path is user-driven (open/next/previous), and the inline
                # status already names the failed action. Avoid a modal per retry.
                error_log.record_error('navigation.reference_image', exc)
            counter.configure(text=f'{self.view_index+1} / {len(files)}')
        ttk.Button(controls, text='上一张', command=lambda: show(-1)).pack(side='left')
        counter.pack(side='left', padx=12)
        ttk.Button(controls, text='下一张', command=lambda: show(1)).pack(side='left')
        ttk.Button(controls, text='关闭', command=self._close_view).pack(side='left', padx=(12,0))
        win.bind('<Left>', lambda _: show(-1))
        win.bind('<Right>', lambda _: show(1))
        win.bind('<Escape>', lambda _: self._close_view())
        show(0)
        win.focus_set()
        win.update_idletasks()
        self._raise_stop()

    def _close_view(self):
        if self.viewer:
            self.viewer.destroy()
            self.viewer = self.view_photo = None
            self.interactive = not WINDOWS
        if not self.closed and not self.hidden:
            self._style(self.hud, not self.interactive)

    def close(self):
        if self.closed:
            return
        self.closed = True
        self._remember_window_positions()
        self.stop.set()
        tracking_report = getattr(self, 'shared', {}).get('tracking_report')
        if tracking_report is not None:
            tracking_report.finish()
        diagnostic_session = getattr(self, 'diagnostic_session', None)
        if diagnostic_session is not None:
            diagnostic_session.close(timeout=.25)
        if self.target is not None:
            self.target.close()
        if self.rare_monitor_stop is not None:
            from rare_kibo import alert_monitor
            alert_monitor.cancel(self.rare_monitor_stop)
        if self.after_id:
            self.root.after_cancel(self.after_id)
        self._close_view()
        self.stop_window.destroy()
        self.hud.destroy()
        self.background.destroy()
        for thread in self.threads:
            thread.join(timeout=.6)
        if self.root_state != 'withdrawn':
            self.root.deiconify()
            if self.root_state in ('zoomed', 'iconic'):
                self.root.state(self.root_state)
        self.on_close()
