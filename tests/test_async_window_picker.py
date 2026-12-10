"""Selector regressions with a simulated Tk event loop and fake window APIs."""
import ctypes
import os
import threading
import time
from collections import deque
from concurrent.futures import ThreadPoolExecutor
from queue import Queue
from unittest.mock import patch

import pytest

import capture_target as capture
import error_log
import window_picker as picker


@pytest.fixture(autouse=True)
def isolate_external_effects(monkeypatch):
    monkeypatch.setattr(error_log, '_save', lambda *args: None)
    yield
    observer = picker._chooser_witness
    if observer is not None:
        observer.close()
        observer._thread.join(1)
        assert not observer.running, 'simulated native observer failed to shut down'
    error_log._ASYNC.join()


class FakeWindows:
    def __init__(self):
        self.callback = None
        self.identities = {10: (8, 2, 31), 20: (8, 3, 31), 30: (9, 2, 32), 40: (10, 2, 33)}
        self.events = deque()
        self.names = {8: 'Example.exe', 9: 'Example.exe'}

    def install(self, callback):
        self.callback = callback
        return True, False

    def uninstall(self):
        pass

    def drain(self):
        while self.events:
            self.callback(*self.events.popleft())
        return True

    def windows(self):
        return [(10, 'Matching'), (20, 'Other window'), (30, ''), (40, 'Unknown name')]

    def identity(self, hwnd):
        return self.identities.get(hwnd)

    def process_executable(self, pid, process_start):
        return self.names.get(pid)


def test_win32_window_list_never_reads_this_process_titles():
    native = object.__new__(capture._Win32)
    native._enumerator = lambda fn: fn
    native._enum = lambda collect, _: collect(10, None) and collect(20, None) and collect(30, None)
    native._visible = lambda _: True

    def owner(hwnd, pid):
        ctypes.cast(pid, ctypes.POINTER(capture.wt.DWORD)).contents.value = os.getpid() if hwnd == 10 else os.getpid() + 1
        return 1

    def read_title(hwnd, output, length):
        assert hwnd != 10, 'own Tk host title can block another thread'
        output.value = 'Other process window' if hwnd == 20 else ''
        return len(output.value)

    native._owner, native._title = owner, read_title
    assert native.windows() == [(20, 'Other process window'), (30, '')]


def test_native_callback_fault_is_latched_and_breaks_lifetime_evidence():
    native = object.__new__(capture._Win32)
    native._hooks = []
    native._win_event = lambda fn: fn
    native._hook = lambda *_: 1
    native._peek = lambda *_: False

    def fail(*_):
        raise RuntimeError('private fixture text')

    assert native.install(fail) == (True, True)
    native._callback(None, capture.DESTROY, 10, 0, 0, None, None)
    with pytest.raises(RuntimeError, match='private fixture text'):
        native.drain()


@pytest.mark.parametrize('failure', ['foreground', 'pump'])
def test_foreground_failure_vetoes_arrival_and_only_failed_pump_retires_pin(failure, monkeypatch):
    api = FakeWindows()
    api.install = lambda callback: (setattr(api, 'callback', callback) is None, True)
    api.foreground = lambda: 10
    observer = capture.WindowObserver(api)
    logged = Queue()
    monkeypatch.setattr(error_log, 'record_error_async', lambda stage, exc, **_: logged.put((stage, exc)))
    try:
        [(target, _)] = observer.candidates(('matching',))
        assert observer.foreground_epoch(10) == 0
        exception = ctypes.ArgumentError('private fixture text')

        def fail():
            raise exception

        setattr(api, 'foreground' if failure == 'foreground' else 'drain', fail)
        assert observer.foreground_epoch(10) is None
        expected_stage = 'window_observer.foreground' if failure == 'foreground' else 'window_observer.pump'
        assert logged.get(timeout=1) == (expected_stage, exception)
        if failure == 'foreground':
            assert target.validate() == 0
        else:
            with pytest.raises(capture.TargetLost):
                target.validate()
        assert observer.foreground_epoch(10) is None
        assert logged.empty()
    finally:
        observer.close()


def test_destroy_create_while_reading_process_name_rejects_stale_candidate():
    api = FakeWindows()
    name = api.process_executable

    def reuse_during_name_read(pid, start):
        if pid == 8:
            api.events.extend(((capture.DESTROY, 10), (capture.CREATE, 10)))
        return name(pid, start)

    api.process_executable = reuse_during_name_read
    observer = capture.WindowObserver(api)
    try:
        assert [[row.target.hwnd for row in group.windows] for group in picker.matching_processes(observer)] == [[20], [30]]
    finally:
        observer.close()


@pytest.fixture
def api():
    return FakeWindows()


def test_slow_discovery_does_not_hit_live_identity_deadline(api):
    entered = threading.Event()
    release = threading.Event()
    windows = api.windows

    def slow_windows():
        entered.set()
        assert release.wait(2)
        return windows()

    api.windows = slow_windows
    observer = capture.WindowObserver(api)
    try:
        with ThreadPoolExecutor(max_workers=1) as pool:
            result = pool.submit(observer.candidates, ('matching',))
            try:
                assert entered.wait(1)
                assert not release.wait(.32)
                assert not result.done(), 'slow discovery was treated as a lifetime failure'
            finally:
                release.set()
            [(target, title)] = result.result(timeout=1)
            assert (target.hwnd, title, target.validate()) == (10, 'Matching', 0)
    finally:
        observer.close()


def test_live_identity_still_fails_closed_on_250ms_timeout(api):
    release = threading.Event()
    entered = threading.Event()
    observer = capture.WindowObserver(api)
    try:
        [(target, _)] = observer.candidates(('matching',))
        identity = api.identity

        def slow_identity(hwnd):
            entered.set()
            assert release.wait(2)
            return identity(hwnd)

        api.identity = slow_identity
        started = time.monotonic()
        with pytest.raises(capture.TargetLost):
            target.validate()
        assert entered.is_set()
        assert .22 <= time.monotonic() - started < .45
        release.set()
        api.identity = identity
        with pytest.raises(capture.TargetLost):
            target.validate()
    finally:
        release.set()
        observer.close()


def test_observer_delivers_unexpected_discovery_exception_without_poisoning_witness(api):
    windows = api.windows

    def fail():
        raise RuntimeError('private fixture text')

    api.windows = fail
    observer = capture.WindowObserver(api)
    try:
        with pytest.raises(RuntimeError, match='private fixture text'):
            observer.candidates(('matching',))
        api.windows = windows
        [(target, _)] = observer.candidates(('matching',))
        assert target.validate() == 0
    finally:
        observer.close()


def test_process_groups_ignore_title_hint_and_preserve_exact_window(api):
    observer = capture.WindowObserver(api)
    try:
        groups = picker.matching_processes(observer)
        assert [(group.label, [row.target.hwnd for row in group.windows]) for group in groups] == [
            ('Example.exe  ·  PID 8', [10, 20]), ('Example.exe  ·  PID 9', [30]),
        ]
        assert groups[1].windows[0].label == '（无标题）  ·  PID 9  ·  HWND 0x1e'
        assert picker.selected_target(groups[0].windows, (1,)).hwnd == 20
        api.events.extend(((capture.DESTROY, 20), (capture.CREATE, 20)))
        with pytest.raises(capture.TargetLost):
            picker.selected_target(groups[0].windows, (1,))
    finally:
        observer.close()


class HeadlessChooser:
    def __init__(self, scenario):
        self.owner = threading.get_ident()
        self.scenario = scenario
        self.widgets = []
        self.pending = deque()
        self.changed = threading.Event()
        self.created = threading.Event()
        self.parent = self.node('parent')

    def main_only(self):
        assert threading.get_ident() == self.owner, 'worker called into Tk'

    def node(self, kind, *args, **options):
        self.main_only()
        widget = Widget(self, kind, options)
        self.widgets.append(widget)
        if kind == 'window':
            self.created.set()
        return widget

    def install(self, monkeypatch):
        for owner, name, kind in ((picker.tk, 'Toplevel', 'window'), (picker.tk, 'Listbox', 'rows'),
                                  (picker.ttk, 'Button', 'button'), (picker.ttk, 'Frame', 'frame'),
                                  (picker.ttk, 'Label', 'label'), (picker.ttk, 'Entry', 'entry')):
            monkeypatch.setattr(owner, name, lambda *a, kind=kind, **kw: self.node(kind, *a, **kw))
        monkeypatch.setattr(picker, 'theme_manager', lambda _: self)

    def bind(self, *args):
        self.main_only()

    def button(self, text):
        return next(widget for widget in self.widgets if widget.options.get('text') == text)

    def pump_until(self, condition):
        deadline = time.monotonic() + 2
        while not condition():
            if self.pending:
                _, callback = self.pending.popleft()
                callback()
            assert time.monotonic() < deadline, 'headless event loop never observed requested state'
            self.changed.wait(.002)


class Widget:
    def __init__(self, harness, kind, options):
        self.harness, self.kind, self.options = harness, kind, options
        self.destroyed = False
        self.rows, self.selection = [], ()
        self.handlers = {}
        self.value = ''

    def configure(self, **options):
        self.harness.main_only()
        self.options.update(options)

    def pack(self, **options):
        self.harness.main_only()

    def pack_forget(self):
        self.harness.main_only()

    def title(self, _):
        self.harness.main_only()

    def transient(self, _):
        self.harness.main_only()

    def grab_set(self):
        self.harness.main_only()

    def bind(self, name, fn):
        self.harness.main_only()
        self.handlers[name] = fn

    protocol = bind

    def invoke(self):
        self.harness.main_only()
        if self.options.get('state') != 'disabled':
            return self.options['command']()

    def select(self, index):
        self.harness.main_only()
        if self.options.get('state') == 'disabled':
            return
        assert 0 <= index < len(self.rows)
        self.selection = (index,)
        if callback := self.handlers.get('<<ListboxSelect>>'):
            callback(None)

    def destroy(self):
        self.harness.main_only()
        self.destroyed = True

    def winfo_exists(self):
        self.harness.main_only()
        return not self.destroyed

    def wait_window(self, window):
        self.harness.main_only()
        self.harness.scenario(self.harness, window)
        assert window.destroyed

    def after(self, _ms, callback):
        self.harness.main_only()
        handle = object()
        self.harness.pending.append((handle, callback))
        return handle

    def after_cancel(self, handle):
        self.harness.main_only()
        self.harness.pending = deque(item for item in self.harness.pending if item[0] is not handle)

    def delete(self, *_):
        self.harness.main_only()
        self.rows.clear()
        self.selection = ()

    def insert(self, _, value):
        self.harness.main_only()
        if self.kind == 'entry':
            self.value = value
        else:
            self.rows.append(value)

    def get(self):
        self.harness.main_only()
        return self.value

    def curselection(self):
        self.harness.main_only()
        return self.selection

    def selection_clear(self, *_):
        self.harness.main_only()
        self.selection = ()


def test_chooser_exists_before_discovery_and_cancel_does_not_wait_for_it(api, monkeypatch):
    started, release = threading.Event(), threading.Event()

    def scenario(ui, win):
        ui.pump_until(started.is_set)
        ui.button('刷新').invoke()  # refresh remains usable while discovery is blocked
        ui.button('取消').invoke()

    ui = HeadlessChooser(scenario)
    ui.install(monkeypatch)

    def slow_windows():
        if not ui.created.is_set():
            raise AssertionError('discovery started before chooser existed')
        started.set()
        assert release.wait(2)
        return []

    api.windows = slow_windows
    monkeypatch.setattr(picker, 'WindowObserver', lambda: capture.WindowObserver(api))
    try:
        assert picker.choose_target(ui.parent, 'Matching') is None
        assert not release.is_set()
        assert not ui.pending
    finally:
        release.set()


def test_active_failure_is_reported_without_private_exception_text(api, monkeypatch):
    def fail():
        raise RuntimeError('secret.exe / private title')

    def scenario(ui, win):
        def failure_visible():
            return any('读取失败' in node.options.get('text', '') for node in ui.widgets)

        ui.pump_until(failure_visible)
        assert all('secret.exe' not in node.options.get('text', '') for node in ui.widgets)
        ui.button('取消').invoke()

    ui = HeadlessChooser(scenario)
    ui.install(monkeypatch)
    api.windows = fail
    monkeypatch.setattr(picker, 'WindowObserver', lambda: capture.WindowObserver(api))
    calls = []
    with patch('error_log.record_error_async', side_effect=lambda stage, exc, **kw: calls.append((stage, type(exc)))):
        assert picker.choose_target(ui.parent, 'Matching') is None
    assert calls == [('selector.discovery', RuntimeError)]


def test_process_mode_ignores_stale_window_reply_and_confirms_only_exact_row(api, monkeypatch):
    release, entered = threading.Event(), threading.Event()
    windows = api.windows
    enumerations = 0

    def slow_first_read():
        nonlocal enumerations
        enumerations += 1
        if enumerations == 1:
            entered.set()
            assert release.wait(2)
        return windows()

    def scenario(ui, win):
        process_rows, window_rows = [widget for widget in ui.widgets if widget.kind == 'rows']
        ui.pump_until(entered.is_set)
        ui.button('刷新').invoke()
        ui.button('进程列表').invoke()
        release.set()
        ui.pump_until(lambda: bool(process_rows.rows))
        assert process_rows.rows == ['Example.exe  ·  PID 8', 'Example.exe  ·  PID 9']
        assert not window_rows.rows
        process_rows.select(0)
        assert window_rows.rows == ['Matching  ·  PID 8  ·  HWND 0xa', 'Other window  ·  PID 8  ·  HWND 0x14']
        ui.button('确认所选窗口').invoke()
        assert not win.destroyed and not window_rows.selection
        window_rows.select(1)
        ui.button('确认所选窗口').invoke()
        ui.pump_until(lambda: win.destroyed)

    ui = HeadlessChooser(scenario)
    ui.install(monkeypatch)
    api.windows = slow_first_read
    monkeypatch.setattr(picker, 'WindowObserver', lambda: capture.WindowObserver(api))
    try:
        chosen = picker.choose_target(ui.parent, 'Matching')
        assert chosen.hwnd == 20
        try:
            assert chosen.validate() == 0
            assert enumerations == 2  # The intermediate refresh was coalesced.
        finally:
            chosen.close()
    finally:
        release.set()


def test_confirmation_freezes_selection_until_reply(api, monkeypatch):
    entered, release = threading.Event(), threading.Event()
    identity = api.identity
    calls = 0

    def slow_confirmation(hwnd):
        nonlocal calls
        calls += 1
        if calls == 5:
            entered.set()
            assert release.wait(2)
        return identity(hwnd)

    def scenario(ui, win):
        process_rows, window_rows = [widget for widget in ui.widgets if widget.kind == 'rows']
        ui.button('进程列表').invoke()
        ui.pump_until(lambda: bool(process_rows.rows))
        process_rows.select(0)
        window_rows.select(0)
        ui.button('确认所选窗口').invoke()
        ui.pump_until(entered.is_set)
        try:
            window_rows.select(1)
            process_rows.select(1)
            assert process_rows.selection == (0,)
            assert window_rows.selection == (0,)
        finally:
            release.set()
        ui.pump_until(lambda: win.destroyed)

    ui = HeadlessChooser(scenario)
    ui.install(monkeypatch)
    api.identity = slow_confirmation
    monkeypatch.setattr(picker, 'WindowObserver', lambda: capture.WindowObserver(api))
    chosen = picker.choose_target(ui.parent, 'Matching')
    try:
        assert chosen.hwnd == 10
    finally:
        chosen.close()


def test_discovery_timeout_is_visible_and_does_not_spawn_new_witness_while_stalled(api, monkeypatch):
    entered, release = threading.Event(), threading.Event()
    created = []
    monkeypatch.setattr(capture, 'DISCOVERY_SECONDS', .08, raising=False)

    def slow_windows():
        entered.set()
        assert release.wait(2)
        return []

    def create_observer():
        observer = capture.WindowObserver(api)
        created.append(observer)
        return observer

    def status_contains(ui, text):
        return any(text in node.options.get('text', '') for node in ui.widgets)

    def scenario(ui, win):
        ui.pump_until(entered.is_set)
        ui.pump_until(lambda: status_contains(ui, '读取超时'))
        ui.button('刷新').invoke()
        ui.pump_until(lambda: status_contains(ui, '仍在结束'))
        assert len(created) == 1
        ui.button('取消').invoke()

    def reopen(ui, win):
        ui.pump_until(lambda: status_contains(ui, '仍在结束'))
        assert len(created) == 1
        ui.button('取消').invoke()

    ui = HeadlessChooser(scenario)
    ui.install(monkeypatch)
    api.windows = slow_windows
    monkeypatch.setattr(picker, 'WindowObserver', create_observer)
    try:
        assert picker.choose_target(ui.parent, 'Matching') is None
        second_ui = HeadlessChooser(reopen)
        second_ui.install(monkeypatch)
        assert picker.choose_target(second_ui.parent, 'Matching') is None
        assert not release.is_set()
    finally:
        release.set()
        for observer in created:
            observer._thread.join(1)


@pytest.mark.parametrize('native_error', [False, True])
def test_confirmation_shares_only_infrastructure_errors(api, monkeypatch, native_error):
    logged, copied, opened = [], [], []
    safe_details = {'stage': 'window_observer.live_identity'}
    def record(stage, exc, **_):
        logged.append((stage, type(exc)))
        return safe_details

    monkeypatch.setattr(error_log, 'record_error_async', record)
    monkeypatch.setattr(error_log, 'copy_details', lambda _, details: copied.append(details))
    monkeypatch.setattr(error_log, 'open_log_directory', lambda details: opened.append(details) or True)

    def scenario(ui, win):
        chosen_rows = [widget for widget in ui.widgets if widget.kind == 'rows'][1]
        ui.pump_until(lambda: bool(chosen_rows.rows))
        if native_error:
            def fail(_):
                raise RuntimeError('private fixture text')
            api.identity = fail
        else:
            api.events.extend(((capture.DESTROY, 10), (capture.CREATE, 10)))
        chosen_rows.select(0)
        ui.button('确认所选窗口').invoke()
        ui.pump_until(lambda: any('无法确认' in node.options.get('text', '') for node in ui.widgets))
        if native_error:
            ui.button('复制错误详情').invoke()
            ui.button('打开日志目录').invoke()
        ui.button('取消').invoke()

    ui = HeadlessChooser(scenario)
    ui.install(monkeypatch)
    monkeypatch.setattr(picker, 'WindowObserver', lambda: capture.WindowObserver(api))
    assert picker.choose_target(ui.parent, 'Matching') is None
    assert logged == ([('window_observer.live_identity', RuntimeError)] if native_error else [])
    assert copied == opened == ([safe_details] if native_error else [])


def test_chooser_poll_is_cancelled_when_parent_tears_it_down(api, monkeypatch):
    def scenario(ui, win):
        win.destroy()  # Tcl can destroy the child outside its own buttons/protocol.

    ui = HeadlessChooser(scenario)
    ui.install(monkeypatch)
    monkeypatch.setattr(picker, 'WindowObserver', lambda: capture.WindowObserver(api))
    assert picker.choose_target(ui.parent, 'Matching') is None
    assert not ui.pending
