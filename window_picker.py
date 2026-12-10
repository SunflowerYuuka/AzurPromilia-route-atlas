"""Explicit, per-session HWND selection; titles and processes are discovery filters."""
from dataclasses import dataclass
from queue import Empty, Queue
import threading
import time
import tkinter as tk
from tkinter import ttk

from capture_target import ObserverFailed, TargetLost, WindowObserver, WindowTarget
import error_log
from theme import theme_manager


DEFAULT_HINTS = ('蓝色星原', 'azur promilia', 'azurpromilia')


@dataclass(frozen=True)
class Candidate:
    target: WindowTarget
    title: str

    @property
    def label(self):
        title = ' '.join(self.title.split()) or '（无标题）'
        return f'{title}  ·  PID {self.target.pid}  ·  HWND {self.target.hwnd:#x}'


@dataclass(frozen=True)
class ProcessCandidate:
    executable: str
    pid: int
    windows: tuple[Candidate, ...]

    @property
    def label(self):
        return f'{self.executable}  ·  PID {self.pid}'


def matching_windows(observer, title_hint):
    hint = str(title_hint or '').strip().casefold()
    return [Candidate(target, title) for target, title in observer.candidates((hint,) if hint else DEFAULT_HINTS)]


def matching_processes(observer):
    groups = {}
    for target, title, executable in observer.process_candidates():
        key = (executable, target.pid, target.process_start)
        groups.setdefault(key, []).append(Candidate(target, title))
    return [ProcessCandidate(executable, pid, tuple(windows))
            for (executable, pid, _), windows in sorted(groups.items(), key=lambda item: (
                item[0][0].casefold(), item[0][1], item[0][2]))]


def _selected(rows, selection):
    if len(selection) == 1 and 0 <= selection[0] < len(rows):
        return rows[selection[0]]
    return None


def selected_target(candidates, selection):
    candidate = _selected(candidates, selection)
    if candidate is not None:
        candidate.target.validate()
        return candidate.target
    return None


_witness_slot = threading.Lock()
_chooser_witness = None


class DiscoveryBusy(RuntimeError):
    """A previous chooser's observer has not finished shutting down."""


class _ChooserWorker:
    """One outstanding request; only the Tk poller consumes replies.

    The lock guards witness ownership, never native calls. Closing the chooser
    neither awaits setup/enumeration nor allows a late witness to escape it.
    """
    def __init__(self):
        self.replies = Queue()
        self._lock = threading.Lock()
        self._closed = False
        self._observer = None

    def start(self, serial, stage, operation):
        started = time.monotonic()

        def report(exc):
            with self._lock:
                if self._closed:
                    return
            if isinstance(exc, DiscoveryBusy):
                kind = 'busy'
            elif stage == 'selector.discovery' and isinstance(exc, TimeoutError):
                kind = 'timeout'
            else:
                kind = 'failed'
            # Deliberate cancellation/ordinary window disappearance are not faults.
            # ObserverFailed carries already-recorded infrastructure details.
            details = exc.details if isinstance(exc, ObserverFailed) else None
            if kind != 'busy' and not isinstance(exc, TargetLost):
                details = error_log.record_error_async(stage, exc, elapsed_ms=(time.monotonic() - started) * 1000)
            self.replies.put((serial, stage, None, details, kind))

        def run():
            try:
                reply = operation()
            except Exception as exc:
                report(exc)
            else:
                self.replies.put((serial, stage, reply, None, None))

        try:
            threading.Thread(target=run, daemon=True, name='window-selector').start()
        except RuntimeError as exc:
            report(exc)

    def discover(self, mode, hint):
        global _chooser_witness
        with self._lock:
            if self._closed:
                return None
            observer = self._observer
            if observer is None or observer.unavailable:
                if observer is not None:
                    observer.close()
                # If an abandoned observer is still in native code, don't spawn
                # another. The slot is reusable once it actually exits, or is
                # explicitly handed off as a healthy navigation witness.
                with _witness_slot:
                    if _chooser_witness is not None and _chooser_witness.running:
                        raise DiscoveryBusy()
                    observer = self._observer = _chooser_witness = WindowObserver()
        if mode == 'process':
            return matching_processes(observer)
        return matching_windows(observer, hint)

    def close(self, *, keep=None):
        global _chooser_witness
        with self._lock:
            self._closed = True
            observer, self._observer = self._observer, None
            if observer is keep and keep is not None:
                with _witness_slot:
                    if _chooser_witness is keep:
                        _chooser_witness = None
            elif observer is not None:
                observer.close()


def choose_target(parent, title_hint) -> WindowTarget | None:
    """Run a modal chooser without doing native discovery or validation on Tk."""
    chosen = None
    worker = _ChooserWorker()
    win = tk.Toplevel(parent)
    timer = None
    try:
        win.title('选择本次导航的游戏窗口')
        win.transient(parent)
        panel = ttk.Frame(win, padding=16)
        panel.pack(fill='both', expand=True)
        ttk.Label(panel, text='选择一项具体窗口再确认。不会切换、恢复或移动游戏窗口。').pack(anchor='w')
        toolbar = ttk.Frame(panel)
        toolbar.pack(fill='x', pady=(8, 0))
        filter_bar = ttk.Frame(panel)
        ttk.Label(filter_bar, text='标题筛选').pack(side='left')
        title_filter = ttk.Entry(filter_bar, width=36)
        title_filter.insert(0, str(title_hint or ''))
        title_filter.pack(side='left', padx=6)
        ttk.Label(filter_bar, text='留空使用默认游戏标题；进程列表不按标题筛选。').pack(side='left')
        filter_bar.pack(fill='x', pady=(8, 0))
        process_panel = ttk.Frame(panel)
        ttk.Label(process_panel, text='进程（可执行文件名和 PID）').pack(anchor='w')
        processes = tk.Listbox(process_panel, selectmode='browse', exportselection=False, width=68, height=5)
        processes.pack(fill='both', expand=True)
        rows = tk.Listbox(panel, selectmode='browse', exportselection=False, width=68, height=8)
        rows.pack(fill='both', expand=True, pady=8)
        for listing in (processes, rows):
            theme_manager(parent).bind(listing, lambda theme, listing=listing: listing.configure(**theme.list_options))
        status = ttk.Label(panel, text='正在读取可选窗口…', wraplength=480)
        status.pack(anchor='w')
        footer = ttk.Frame(panel)
        footer.pack(fill='x', pady=(8, 0))
        error_actions = ttk.Frame(panel)
        details = None
        mode = 'window'
        pending = None
        running = False
        serial = 0
        groups = []
        candidates = []
        confirming = False

        def freeze_selection(frozen):
            nonlocal confirming
            confirming = frozen
            for listing in (processes, rows):
                listing.configure(state='disabled' if frozen else 'normal')

        def clear_error():
            nonlocal details
            details = None
            error_actions.pack_forget()

        def fill_windows(found):
            nonlocal candidates
            candidates = found
            rows.delete(0, 'end')
            for candidate in candidates:
                rows.insert('end', candidate.label)
            confirm_button.configure(state='disabled')

        def window_selection(_=None):
            confirm_button.configure(state='normal' if _selected(candidates, rows.curselection()) is not None
                                     and pending is None and not running else 'disabled')

        def process_selection(_=None):
            if confirming:
                return
            process = _selected(groups, processes.curselection())
            fill_windows(process.windows if process is not None else [])
            if process is not None:
                status.configure(text='请在下方明确选择此进程的一个窗口。')
            elif groups:
                status.configure(text='请先选择进程，再选择具体窗口。')

        def refresh():
            nonlocal serial, pending, groups
            serial += 1
            hint, requested_mode = title_filter.get(), mode
            pending = (serial, 'selector.discovery', lambda: worker.discover(requested_mode, hint))
            freeze_selection(False)
            clear_error()
            groups = []
            processes.delete(0, 'end')
            fill_windows([])
            status.configure(text='正在读取可选窗口…' if mode == 'window' else '正在读取拥有可选窗口的进程…')

        def change_mode(requested_mode):
            nonlocal mode
            if mode == requested_mode:
                return
            mode = requested_mode
            if mode == 'process':
                filter_bar.pack_forget()
                process_panel.pack(fill='x', pady=(8, 0), before=rows)
            else:
                process_panel.pack_forget()
                filter_bar.pack(fill='x', pady=(8, 0), before=rows)
            refresh()

        def confirm():
            nonlocal serial, pending
            if pending is not None or running:
                return
            selection = rows.curselection()
            if _selected(candidates, selection) is None:
                status.configure(text='请先明确选择一项窗口。')
                return
            serial += 1
            chosen_rows = candidates
            pending = (serial, 'selector.confirmation', lambda: selected_target(chosen_rows, selection))
            freeze_selection(True)
            clear_error()
            status.configure(text='正在确认所选窗口的身份…')
            confirm_button.configure(state='disabled')

        def poll():
            nonlocal pending, running, groups, details, chosen, timer
            timer = None
            if running:
                try:
                    request, stage, value, report, failed = worker.replies.get_nowait()
                except Empty:
                    pass
                else:
                    running = False
                    if request == serial:
                        if failed:
                            details = report
                            if stage == 'selector.confirmation':
                                # Leave no selectable rows from a failed confirmation.
                                freeze_selection(False)
                                groups = []
                                processes.delete(0, 'end')
                                fill_windows([])
                                status.configure(text='无法确认所选窗口仍有效，请刷新后重新选择。')
                            elif failed == 'timeout':
                                status.configure(text='读取超时。可刷新重试，或取消。')
                            elif failed == 'busy':
                                status.configure(text='上一次读取仍在结束。请稍后刷新，或取消。')
                            else:
                                status.configure(text='读取失败。请刷新重试，或取消。')
                            if details is not None:
                                error_actions.pack(fill='x', pady=(8, 0))
                        elif stage == 'selector.confirmation':
                            chosen = value
                            win.destroy()
                            return
                        elif mode == 'process':
                            groups = value
                            for group in groups:
                                processes.insert('end', group.label)
                            status.configure(text='请先选择进程，再选择具体窗口。' if groups else '没有拥有可选窗口的进程。')
                        else:
                            fill_windows(value)
                            status.configure(text='请选择具体窗口。' if candidates else '没有匹配窗口。请修改标题筛选或切换到进程列表。')
            if not running and pending is not None:
                worker.start(*pending)
                pending = None
                running = True
            timer = parent.after(20, poll)

        ttk.Button(toolbar, text='窗口列表', command=lambda: change_mode('window')).pack(side='left')
        ttk.Button(toolbar, text='进程列表', command=lambda: change_mode('process')).pack(side='left', padx=6)
        confirm_button = ttk.Button(footer, text='确认所选窗口', command=confirm, style='Accent.TButton', state='disabled')
        confirm_button.pack(side='right')
        ttk.Button(footer, text='取消', command=win.destroy).pack(side='right', padx=6)
        ttk.Button(footer, text='刷新', command=refresh).pack(side='left')
        def open_logs():
            if not error_log.open_log_directory(details):
                status.configure(text='日志目录尚不可用。可稍后重试，或复制错误详情。')

        ttk.Button(error_actions, text='复制错误详情', command=lambda: error_log.copy_details(win, details)).pack(side='left')
        ttk.Button(error_actions, text='打开日志目录', command=open_logs).pack(side='left', padx=6)
        title_filter.bind('<Return>', lambda _: refresh())
        processes.bind('<<ListboxSelect>>', process_selection)
        rows.bind('<<ListboxSelect>>', window_selection)
        win.protocol('WM_DELETE_WINDOW', win.destroy)
        win.bind('<Escape>', lambda _: win.destroy())
        refresh()
        win.grab_set()
        timer = parent.after(20, poll)
        parent.wait_window(win)
        return chosen
    finally:
        worker.close(keep=chosen.witness if chosen is not None else None)
        try:
            if timer is not None:
                # The child may already be destroyed; the callback belongs
                # to the parent, not to the destroyed child Tcl command.
                parent.after_cancel(timer)
            if win.winfo_exists():
                win.destroy()
        except tk.TclError:
            pass  # Parent/interpreter was destroyed while waiting.
