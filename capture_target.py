"""Read-only observation of window lifetimes, crop changes and foreground episodes."""
import ctypes
from ctypes import wintypes as wt
from dataclasses import dataclass, field
import logging
import os
from queue import Empty, Queue
import threading
import time

FIXED = 'fixed'
FOREGROUND_COMPAT = 'foreground_compat'
CAPTURE_MODES = (FIXED, FOREGROUND_COMPAT)
FOREGROUND = 3
MINIMIZE_START, MINIMIZE_END = 0x16, 0x17
CREATE, DESTROY, LOCATION = 0x8000, 0x8001, 0x800B


class TargetLost(ValueError):
    """This selection cannot be proven; only a new explicit selection can recover."""


@dataclass(frozen=True)
class WindowTarget:
    hwnd: int
    pid: int
    thread_id: int
    process_start: int
    witness: 'WindowObserver' = field(repr=False)
    instance: int = field(repr=False)
    _retired: threading.Event = field(default_factory=threading.Event, compare=False, repr=False)

    def validate(self):
        if self._retired.is_set():
            raise TargetLost('已暂停 · 指定窗口已关闭或身份失效，请重新选择')
        try:
            geometry_epoch = self.witness.validate(self)
        except TargetLost:
            self.retire()
            raise
        if self._retired.is_set():
            raise TargetLost('已暂停 · 指定窗口已关闭或身份失效，请重新选择')
        return geometry_epoch

    def retire(self):
        self._retired.set()

    def close(self):
        self.retire()
        self.witness.close()


class WindowObserver:
    """Serialize enumeration, identity checks and WinEvent pumping on one thread.

    Each consumer checkpoints the pump, not merely GetForegroundWindow. A focus
    change only revokes arrival evidence; loss of lifetime evidence revokes the pin.
    """
    def __init__(self, api=None, *, native_clock=None):
        self._api = api if api is not None else _Win32()
        self._clock = native_clock or (lambda: time.perf_counter_ns() // 100)
        self._requests = Queue()
        self._ready, self._stop = threading.Event(), threading.Event()
        self._lifetime = self._focus = False
        self._instances, self._geometry = {}, {}
        self._epoch = 0
        self._front = None
        self._lost = threading.Event()
        self._from_native = 0
        self._thread = threading.Thread(target=self._run, daemon=True, name='capture-window-observer')
        self._thread.start()

    def _run(self):
        try:
            self._lifetime, self._focus = self._api.install(self._event)
            if not self._lifetime:
                return
            if self._focus:
                try:
                    self._front = self._api.foreground()
                    self._from_native = self._clock()
                except (OSError, ValueError):
                    self._focus = False
            self._checkpoint()
            self._ready.set()
            while self._lifetime and not self._stop.is_set():
                try:
                    fn, result = self._requests.get(timeout=.01)
                except Empty:
                    self._checkpoint()
                    continue
                try:
                    result.put((self._checked(fn), None))
                except (OSError, ValueError) as exc:
                    result.put((None, exc))
        except TargetLost:
            self._lost.set()
            self._ready.set()
            self._requests_close()
        except Exception:
            logging.getLogger(__name__).warning('Window event observer stopped', exc_info=True)
        finally:
            self._lifetime = self._focus = False
            self._ready.set()
            self._api.uninstall()

    def _requests_close(self):
        while True:
            try:
                _, result = self._requests.get_nowait()
            except Empty:
                return
            result.put((None, TargetLost('已暂停 · 窗口事件监测中断，请重新选择')))

    def _event(self, event, hwnd):
        if event == FOREGROUND:
            self._epoch += 1
            self._front = hwnd
            # Stamp delivery, not the event's lower precision Win32 time. Frames
            # from before this checkpoint are not proof of the new episode.
            self._from_native = self._clock()
        elif event in (CREATE, DESTROY):
            self._instances[hwnd] = self._instances.get(hwnd, 0) + 1
        elif event in (LOCATION, MINIMIZE_START, MINIMIZE_END):
            self._geometry[hwnd] = self._geometry.get(hwnd, 0) + 1

    def _checkpoint(self):
        if not self._api.drain():
            self._lifetime = self._focus = False
        if not self._lifetime or self._stop.is_set():
            raise TargetLost('已暂停 · 无法监测指定窗口寿命，请重新选择')
        if self._focus:
            try:
                current = self._api.foreground()
            except (OSError, ValueError):
                self._focus = False
                return
            if current != self._front:
                # A native read may see a transition before its event is delivered.
                # Do not synthesize a trustworthy episode from that poll.
                self._epoch += 1
                self._from_native = self._clock()

    def _checked(self, fn):
        self._checkpoint()
        return fn()

    def _call(self, fn):
        if not self._ready.wait(.5) or not self._lifetime or self._stop.is_set() or self._lost.is_set():
            raise TargetLost('已暂停 · 无法监测指定窗口寿命，请重新选择')
        result = Queue(1)
        self._requests.put((fn, result))
        try:
            value, error = result.get(timeout=.25)
        except Empty as exc:
            self._stop.set()
            raise TargetLost('已暂停 · 窗口寿命监测无响应，请重新选择') from exc
        if error is not None:
            raise error
        return value

    def candidates(self, hints):
        def enumerate_targets():
            before = self._instances.copy()
            rows = []
            for hwnd, title in self._api.windows():
                if any(hint in title.casefold() for hint in hints):
                    identity = self._api.identity(hwnd)
                    if identity is not None:
                        rows.append((WindowTarget(hwnd, *identity, self, before.get(hwnd, 0)), title))
            self._checkpoint()
            return [(target, title) for target, title in rows
                    if target.instance == self._instances.get(target.hwnd, 0)]
        return self._call(enumerate_targets)

    def validate(self, target):
        def current_geometry_epoch():
            self._checkpoint()
            actual = self._api.identity(target.hwnd)
            self._checkpoint()
            if (actual != (target.pid, target.thread_id, target.process_start)
                    or self._instances.get(target.hwnd, 0) != target.instance):
                raise TargetLost('已暂停 · 指定窗口已关闭或身份失效，请重新选择')
            return self._geometry.get(target.hwnd, 0)
        try:
            return self._call(current_geometry_epoch)
        except OSError as exc:
            raise TargetLost('已暂停 · 无法验证指定窗口，请重新选择') from exc

    def foreground_epoch(self, hwnd=None, native_time=None):
        def episode():
            if not self._focus:
                return None
            if hwnd is None:
                return self._epoch
            if (hwnd == self._front == self._api.foreground()
                    and (native_time is None or native_time > self._from_native)):
                return self._epoch
            return None
        try:
            return self._call(episode)
        except (OSError, ValueError):
            self._focus = False
            return None  # No arrival vote; position may still have valid lifetime evidence.

    def close(self):
        self._stop.set()


class _Win32:
    """Observation only: no restore, activation, input, or cross-process mutation."""
    def __init__(self):
        if os.name != 'nt':
            raise TargetLost('窗口取景需要 Windows')
        user = ctypes.WinDLL('user32', use_last_error=True)
        kernel = ctypes.WinDLL('kernel32', use_last_error=True)
        self._hooks = []
        self._enumerator = ctypes.WINFUNCTYPE(wt.BOOL, wt.HWND, wt.LPARAM)
        self._win_event = ctypes.WINFUNCTYPE(None, wt.HANDLE, wt.DWORD, wt.HWND,
                                            wt.LONG, wt.LONG, wt.DWORD, wt.DWORD)

        def bind(dll, name, result, *args):
            fn = getattr(dll, name)
            fn.restype, fn.argtypes = result, args
            return fn

        ref = ctypes.POINTER
        self._enum = bind(user, 'EnumWindows', wt.BOOL, self._enumerator, wt.LPARAM)
        self._visible = bind(user, 'IsWindowVisible', wt.BOOL, wt.HWND)
        self._title = bind(user, 'GetWindowTextW', ctypes.c_int, wt.HWND, wt.LPWSTR, ctypes.c_int)
        self._owner = bind(user, 'GetWindowThreadProcessId', wt.DWORD, wt.HWND, ref(wt.DWORD))
        self.foreground = bind(user, 'GetForegroundWindow', wt.HWND)
        self._hook = bind(user, 'SetWinEventHook', wt.HANDLE, wt.DWORD, wt.DWORD, wt.HMODULE,
                          self._win_event, wt.DWORD, wt.DWORD, wt.DWORD)
        self._unhook = bind(user, 'UnhookWinEvent', wt.BOOL, wt.HANDLE)
        self._peek = bind(user, 'PeekMessageW', wt.BOOL, ref(wt.MSG), wt.HWND, wt.UINT, wt.UINT, wt.UINT)
        self._dispatch = bind(user, 'DispatchMessageW', ctypes.c_ssize_t, ref(wt.MSG))
        self._open = bind(kernel, 'OpenProcess', wt.HANDLE, wt.DWORD, wt.BOOL, wt.DWORD)
        self._close = bind(kernel, 'CloseHandle', wt.BOOL, wt.HANDLE)
        self._times = bind(kernel, 'GetProcessTimes', wt.BOOL, wt.HANDLE, *([ref(wt.FILETIME)]*4))
        self._wait = bind(kernel, 'WaitForSingleObject', wt.DWORD, wt.HANDLE, wt.DWORD)

    def windows(self):
        rows = []

        @self._enumerator
        def collect(hwnd, _):
            buf = ctypes.create_unicode_buffer(512)
            if self._visible(hwnd) and self._title(hwnd, buf, len(buf)):
                rows.append((hwnd, buf.value))
            return True

        if not self._enum(collect, 0):
            raise OSError('无法列出可选窗口')
        return rows

    def identity(self, hwnd):
        pid, final_pid = wt.DWORD(), wt.DWORD()
        thread_id = self._owner(hwnd, ctypes.byref(pid))
        if not thread_id or not pid.value:
            return None
        handle = self._open(0x101000, False, pid.value)  # SYNCHRONIZE | QUERY_LIMITED_INFORMATION
        if not handle:
            return None
        try:
            times = [wt.FILETIME() for _ in range(4)]
            if (not self._times(handle, *map(ctypes.byref, times)) or self._wait(handle, 0) != 258
                    or self._owner(hwnd, ctypes.byref(final_pid)) != thread_id or final_pid.value != pid.value):
                return None
            return pid.value, thread_id, (times[0].dwHighDateTime << 32) | times[0].dwLowDateTime
        finally:
            self._close(handle)

    def install(self, callback):
        # Create the queue on the hook thread before registering out-of-context events.
        msg = wt.MSG()
        self._peek(ctypes.byref(msg), None, 0, 0, 0)

        @self._win_event
        def received(_hook, event, hwnd, object_id, child_id, _thread, _ms):
            if event == FOREGROUND or (hwnd and object_id == 0 and child_id == 0):
                callback(event, hwnd)

        self._callback = received  # retain until all hooks are unregistered
        for start, end in ((CREATE, DESTROY), (LOCATION, LOCATION), (MINIMIZE_START, MINIMIZE_END),
                           (FOREGROUND, FOREGROUND)):
            self._hooks.append(self._hook(start, end, None, received, 0, 0, 0))
        return all(self._hooks[:3]), bool(self._hooks[3])

    def drain(self):
        msg = wt.MSG()
        for _ in range(256):
            if not self._peek(ctypes.byref(msg), None, 0, 0, 1):
                return True
            if msg.message == 0x12:  # WM_QUIT
                return False
            self._dispatch(ctypes.byref(msg))
        return False  # backlog: continuity cannot be assumed

    def uninstall(self):
        for hook in self._hooks:
            if hook:
                self._unhook(hook)
