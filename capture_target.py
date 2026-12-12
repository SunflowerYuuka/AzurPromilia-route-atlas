"""Read-only observation of window lifetimes, crop changes and foreground episodes."""
import ctypes
from ctypes import wintypes as wt
from dataclasses import dataclass, field
import ntpath
import os
from queue import Empty, Queue
import threading
import time

import error_log

FIXED = 'fixed'
FOREGROUND_COMPAT = 'foreground_compat'
CAPTURE_MODES = (FIXED, FOREGROUND_COMPAT)
FOREGROUND = 3
MINIMIZE_START, MINIMIZE_END = 0x16, 0x17
CREATE, DESTROY, LOCATION = 0x8000, 0x8001, 0x800B
DISCOVERY_SECONDS = 3.0


@dataclass(frozen=True)
class CaptureState:
    """Effective capture mode plus whether the user can still change it."""
    mode: str
    locked: bool
    reason: str


def capture_state(settings):
    """Effective capture state of ``settings`` without mutating it.

    Rare-kibo monitoring reads the screen, so it locks the live session to
    foreground compatibility while the stored preference keeps the user's
    choice for when the alert is switched off again.
    """
    if not isinstance(settings, dict):
        return CaptureState(FIXED, False, '')
    if settings.get('rare_kibo_enabled') is True:
        return CaptureState(FOREGROUND_COMPAT, True, '稀有奇波提醒开启时使用前台兼容')
    mode = settings.get('capture_mode', FIXED)
    if mode not in CAPTURE_MODES:
        mode = FIXED
    return CaptureState(mode, False, '')


def capture_button_text(state):
    """Exact toggle label for ``state``."""
    if state.locked:
        return '取景：前台兼容 · 已锁定'
    if state.mode == FOREGROUND_COMPAT:
        return '取景：前台兼容（点击切换）'
    return '取景：固定窗口（点击切换）'


class TargetLost(ValueError):
    """This selection cannot be proven; only a new explicit selection can recover."""


class ObserverFailed(TargetLost):
    """Lifetime is unproven due to an observation failure, not a stale row."""

    def __init__(self, message, details):
        super().__init__(message)
        self.details = details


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
        self._api = api
        self._clock = native_clock or (lambda: time.perf_counter_ns() // 100)
        self._requests = Queue()
        self._ready, self._stop = threading.Event(), threading.Event()
        self._submission = threading.Lock()
        self._failure_details = None
        self._lifetime = self._focus = False
        self._instances, self._geometry = {}, {}
        self._epoch = 0
        self._front = None
        self._from_native = 0
        self._thread = threading.Thread(target=self._run, daemon=True, name='capture-window-observer')
        self._thread.start()

    def _run(self):
        stage = 'window_observer.setup'
        started = time.monotonic()
        try:
            if self._stop.is_set():
                return
            if self._api is None:
                self._api = _Win32()
            self._lifetime, self._focus = self._api.install(self._event)
            if not self._lifetime:
                raise TargetLost('已暂停 · 无法监测指定窗口寿命，请重新选择')
            if self._focus:
                try:
                    self._front = self._api.foreground()
                    self._from_native = self._clock()
                except Exception as exc:
                    self._disable_foreground(exc)
            self._checkpoint()
            self._ready.set()
            stage = 'window_observer.pump'
            while self._lifetime and not self._stop.is_set():
                try:
                    fn, result = self._requests.get(timeout=.01)
                except Empty:
                    self._checkpoint()
                    continue
                try:
                    self._checkpoint()
                    result.put((fn(), None))
                except Exception as exc:
                    # A pump fault carries its already-sanitized diagnostic;
                    # an operation fault still goes to the actual request owner.
                    result.put((None, exc))
                    if not self._lifetime:
                        break
        except ObserverFailed:
            pass  # _checkpoint recorded the original cause once.
        except Exception as exc:
            if not self._stop.is_set():
                self._failure_details = error_log.record_error_async(stage, exc, elapsed_ms=(time.monotonic() - started) * 1000
                                                                      if stage == 'window_observer.setup' else None)
        finally:
            with self._submission:
                self._lifetime = self._focus = False
                self._ready.set()
                self._requests_close()
            try:
                if self._api is not None:
                    self._api.uninstall()
            except Exception as exc:
                error_log.record_error_async('window_observer.cleanup', exc)

    def _requests_close(self):
        while True:
            try:
                _, result = self._requests.get_nowait()
            except Empty:
                return
            result.put((None, self._unavailable_error()))

    def _unavailable_error(self):
        return ObserverFailed('已暂停 · 无法监测指定窗口寿命，请重新选择', self._failure_details)

    def _event(self, event, hwnd):
        if event == FOREGROUND:
            if self._focus:
                self._epoch += 1
                self._front = hwnd
                # Stamp delivery, not the event's lower precision Win32 time.
                # Earlier frames do not prove the new episode.
                try:
                    self._from_native = self._clock()
                except Exception as exc:
                    self._disable_foreground(exc)
        elif event in (CREATE, DESTROY):
            self._instances[hwnd] = self._instances.get(hwnd, 0) + 1
        elif event in (LOCATION, MINIMIZE_START, MINIMIZE_END):
            self._geometry[hwnd] = self._geometry.get(hwnd, 0) + 1

    def _disable_foreground(self, exc):
        self._focus = False
        error_log.record_error_async('window_observer.foreground', exc)

    def _checkpoint(self):
        if self._stop.is_set():
            raise self._unavailable_error()
        try:
            if not self._api.drain():
                raise TargetLost('窗口事件监测中断')
        except Exception as exc:
            self._failure_details = error_log.record_error_async('window_observer.pump', exc)
            self._lifetime = self._focus = False
            raise self._unavailable_error() from exc
        if self._stop.is_set():
            raise self._unavailable_error()
        if self._focus:
            try:
                current = self._api.foreground()
                if current != self._front:
                    # A native read may see a transition before its event is delivered.
                    # Do not synthesize a trustworthy episode from that poll.
                    self._epoch += 1
                    self._from_native = self._clock()
            except Exception as exc:
                self._disable_foreground(exc)

    @property
    def unavailable(self):
        return self._stop.is_set() or (self._ready.is_set() and not self._lifetime)

    @property
    def running(self):
        return self._thread.is_alive()

    def _discovery_wait(self, deadline):
        if self._stop.is_set():
            raise TargetLost('窗口发现已取消')
        remaining = deadline - time.monotonic()
        if remaining <= 0:
            self.close()
            raise TimeoutError('窗口发现超时')
        return min(remaining, .05)

    def _call(self, fn, *, discovery=False):
        # Discovery runs before handoff, and can legitimately take longer than
        # checking a pinned HWND. It is always off the Tk thread in the chooser.
        if discovery:
            deadline = time.monotonic() + DISCOVERY_SECONDS
            while not self._ready.wait(self._discovery_wait(deadline)):
                pass
        elif not self._ready.wait(.5):
            raise self._unavailable_error()
        result = Queue(1)
        with self._submission:
            if self.unavailable:
                raise self._unavailable_error()
            self._requests.put((fn, result))
        if discovery:
            while True:
                try:
                    value, error = result.get(timeout=self._discovery_wait(deadline))
                    self._discovery_wait(deadline)
                    break
                except Empty:
                    continue
        else:
            started = time.monotonic()
            try:
                value, error = result.get(timeout=.25)
            except Empty as exc:
                self._stop.set()
                self._failure_details = error_log.record_error_async('window_observer.live_timeout', exc,
                                                                     elapsed_ms=(time.monotonic() - started) * 1000)
                raise ObserverFailed('已暂停 · 窗口寿命监测无响应，请重新选择', self._failure_details) from exc
        if error is not None:
            raise error
        if self.unavailable:
            raise self._unavailable_error()
        return value

    def _discover(self, hints, process_names):
        def enumerate_targets():
            before = self._instances.copy()
            rows, names = [], {}
            for hwnd, title in self._api.windows():
                if self._stop.is_set():
                    raise TargetLost('窗口发现已取消')
                if hints is not None and not any(hint in title.casefold() for hint in hints):
                    continue
                identity = self._api.identity(hwnd)
                if identity is None:
                    continue
                pid, _, start = identity
                target = WindowTarget(hwnd, *identity, self, before.get(hwnd, 0))
                if process_names:
                    key = (pid, start)
                    if key not in names:
                        exe = self._api.process_executable(pid, start)
                        names[key] = ntpath.basename(exe) if exe else None
                    if not names[key]:
                        continue
                    rows.append((target, title, names[key]))
                else:
                    rows.append((target, title))
            self._checkpoint()
            return [row for row in rows if row[0].instance == self._instances.get(row[0].hwnd, 0)]
        return self._call(enumerate_targets, discovery=True)

    def candidates(self, hints):
        return self._discover(hints, False)

    def process_candidates(self):
        return self._discover(None, True)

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
        except TargetLost:
            raise
        except Exception as exc:
            details = error_log.record_error_async('window_observer.live_identity', exc)
            raise ObserverFailed('已暂停 · 无法验证指定窗口，请重新选择', details) from exc

    def foreground_epoch(self, hwnd=None, native_time=None):
        def episode():
            if not self._focus:
                return None
            if hwnd is None:
                return self._epoch
            try:
                if (hwnd == self._front == self._api.foreground()
                        and (native_time is None or native_time > self._from_native)):
                    return self._epoch
            except Exception as exc:
                self._disable_foreground(exc)
            return None
        try:
            return self._call(episode)
        except TargetLost:
            return None  # No arrival vote; lifetime evidence may also be lost.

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
        self._process_image = bind(kernel, 'QueryFullProcessImageNameW', wt.BOOL, wt.HANDLE, wt.DWORD,
                                   wt.LPWSTR, ref(wt.DWORD))

    def windows(self):
        rows = []
        callback_error = None
        own_pid = os.getpid()

        @self._enumerator
        def collect(hwnd, _):
            nonlocal callback_error
            try:
                # GetWindowTextW can send a synchronous message for a window
                # owned by this process; the chooser must not read its own Tk titles.
                pid = wt.DWORD()
                if (self._visible(hwnd) and self._owner(hwnd, ctypes.byref(pid))
                        and pid.value not in (0, own_pid)):
                    buf = ctypes.create_unicode_buffer(512)
                    self._title(hwnd, buf, len(buf))
                    rows.append((hwnd, buf.value))
                return True
            except Exception as exc:
                # Exceptions must not cross the ctypes callback boundary.
                callback_error = exc
                return False

        ok = self._enum(collect, 0)
        if callback_error is not None:
            raise callback_error
        if not ok:
            raise OSError('无法列出可选窗口')
        return rows

    def process_executable(self, pid, process_start):
        handle = self._open(0x101000, False, pid)
        if not handle:
            return None
        try:
            times = [wt.FILETIME() for _ in range(4)]
            if not self._times(handle, *map(ctypes.byref, times)):
                return None
            if ((times[0].dwHighDateTime << 32) | times[0].dwLowDateTime) != process_start:
                return None
            buf = ctypes.create_unicode_buffer(32768)
            size = wt.DWORD(len(buf))
            if self._process_image(handle, 0, buf, ctypes.byref(size)) and self._wait(handle, 0) == 258:
                return ntpath.basename(buf.value)
            return None
        finally:
            self._close(handle)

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

        self._callback_error = None

        @self._win_event
        def received(_hook, event, hwnd, object_id, child_id, _thread, _ms):
            if self._callback_error is None and (event == FOREGROUND or (hwnd and object_id == 0 and child_id == 0)):
                try:
                    callback(event, hwnd)
                except Exception as exc:
                    # ctypes cannot propagate Python exceptions through Win32.
                    # A missing event breaks evidence; the next drain must fail.
                    self._callback_error = exc

        self._callback = received  # retain until all hooks are unregistered
        for start, end in ((CREATE, DESTROY), (LOCATION, LOCATION), (MINIMIZE_START, MINIMIZE_END),
                           (FOREGROUND, FOREGROUND)):
            self._hooks.append(self._hook(start, end, None, received, 0, 0, 0))
        return all(self._hooks[:3]), bool(self._hooks[3])

    def drain(self):
        msg = wt.MSG()
        for _ in range(256):
            pending = self._peek(ctypes.byref(msg), None, 0, 0, 1)
            if self._callback_error is not None:
                raise self._callback_error
            if not pending:
                return True
            if msg.message == 0x12:  # WM_QUIT
                return False
            self._dispatch(ctypes.byref(msg))
            if self._callback_error is not None:
                raise self._callback_error
        return False  # backlog: continuity cannot be assumed

    def uninstall(self):
        for hook in self._hooks:
            if hook:
                self._unhook(hook)
