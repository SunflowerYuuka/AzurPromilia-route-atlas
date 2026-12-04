"""Explicit, per-session HWND selection; titles are only discovery filters."""
from dataclasses import dataclass
import tkinter as tk
from tkinter import ttk

from capture_target import WindowObserver, WindowTarget, TargetLost
from theme import theme_manager


DEFAULT_HINTS = ('蓝色星原', 'azur promilia', 'azurpromilia')


@dataclass(frozen=True)
class Candidate:
    target: WindowTarget
    title: str

    @property
    def label(self):
        title = ' '.join(self.title.split())
        return f'{title}  ·  PID {self.target.pid}  ·  HWND {self.target.hwnd:#x}'


def matching_windows(observer, title_hint):
    hint = str(title_hint or '').strip().casefold()
    return [Candidate(target, title) for target, title in observer.candidates((hint,) if hint else DEFAULT_HINTS)]


def selected_target(candidates, selection):
    if len(selection) != 1 or not 0 <= selection[0] < len(candidates):
        return None
    target = candidates[selection[0]].target
    target.validate()
    return target


def choose_target(parent, title_hint) -> WindowTarget | None:
    """Start the witness before showing any row. Transfer it only on confirmation."""
    observer = WindowObserver()
    chosen = None
    win = None
    try:
        candidates = matching_windows(observer, title_hint)
        win = tk.Toplevel(parent)
        win.title('选择本次导航的游戏窗口')
        win.transient(parent)
        panel = ttk.Frame(win, padding=16)
        panel.pack(fill='both', expand=True)
        ttk.Label(panel, text='选择一项再确认。不会切换、恢复或移动游戏窗口。').pack(anchor='w')
        rows = tk.Listbox(panel, selectmode='browse', exportselection=False, width=68, height=8)
        rows.pack(fill='both', expand=True, pady=8)
        theme_manager(parent).bind(rows, lambda theme: rows.configure(**theme.list_options))
        status = ttk.Label(panel, wraplength=480)
        status.pack(anchor='w')
        footer = ttk.Frame(panel)
        footer.pack(fill='x', pady=(8, 0))

        def fill():
            rows.delete(0, 'end')
            for candidate in candidates:
                rows.insert('end', candidate.label)
            status.configure(text='' if candidates else '没有匹配窗口。打开游戏后刷新，或在设置中修改标题筛选。')

        def refresh():
            nonlocal candidates
            try:
                candidates = matching_windows(observer, title_hint)
            except (OSError, ValueError) as exc:
                candidates = []
                fill()
                status.configure(text=str(exc))
            else:
                fill()

        def confirm():
            nonlocal chosen
            try:
                target = selected_target(candidates, rows.curselection())
            except TargetLost as exc:
                rows.selection_clear(0, 'end')
                status.configure(text=str(exc) + '；请刷新列表。')
                return
            if target is None:
                status.configure(text='请先明确选择一项窗口。')
                return
            chosen = target
            win.destroy()

        ttk.Button(footer, text='确认所选窗口', command=confirm, style='Accent.TButton').pack(side='right')
        ttk.Button(footer, text='取消', command=win.destroy).pack(side='right', padx=6)
        ttk.Button(footer, text='刷新', command=refresh).pack(side='left')
        win.protocol('WM_DELETE_WINDOW', win.destroy)
        win.bind('<Escape>', lambda _: win.destroy())
        fill()
        win.grab_set()
        parent.wait_window(win)
        return chosen
    finally:
        if chosen is None:
            observer.close()
            if win is not None and win.winfo_exists():
                win.destroy()
