"""The launch panel: eight buttons in two fixed rows plus the version footer.

The module owns presentation only. Every action is forwarded through a
zero-argument callback supplied by ``App``; route availability arrives through
the injected ``state`` callable, so the hub never inspects a route and never
receives a dialog parent. The product version is injected as well: this module
neither imports a version constant nor imports ``app``, which keeps the version
single-sourced and the dependency one-way.

All spacing below is written in logical (96-DPI) pixels and multiplied by
``metrics.scale`` with the shared half-up rounding, so the same visual rhythm
survives 125%/150%/200% displays. Compact mode only tightens those same
four-column rows; it never re-groups, re-orders or re-labels a button.

The breakpoint is derived from the panel's *own* placed width and refreshed
from the window's ``<Configure>`` events, exactly like both planners: the hub
opens a 980x560 preset, so the planner ``metrics.breakpoint`` it is handed
describes a window this panel never draws.
"""
from dataclasses import dataclass, replace
import tkinter as tk
from tkinter import ttk
import unicodedata
import webbrowser

import error_log
from layout_metrics import (breakpoint_for, geometry_for, height_guard_for,
                            resolve_saved_geometry, round_half_up)
from susu_ui import ASSETS, planner_surface
from theme import HomeGlass, theme_manager


TITLE = '星原 / 路线手册'
SUBTITLE = '选择规划器，或直接导入导出数据'
NOTICE_URL = ('https://github.com/SunflowerYuuka/AzurPromilia-route-atlas'
              '/blob/main/assets/susu/NOTICE.md')
NOTICE_TEXT = '素材来源与许可说明'
NO_ROUTE_FOOTER = '未选择路线；进入自定义地图规划器选择路线后再导出'
WINDOW_BASE = (980, 560)
WINDOW_MIN = (720, 480)

# Spacing per breakpoint: compact only tightens the same four-column grid.
PADDING = {'compact': 3, 'regular': 8, 'wide': 8}
BUTTON_PADDING = {'compact': (2, 3), 'regular': (8, 6), 'wide': (8, 6)}
# The footer is a real ``ttk.Label``, which does support ``-wraplength``; the
# footer may therefore wrap. Zero means "never wrap".
FOOTER_WRAPLENGTH = {'compact': 420, 'regular': 0, 'wide': 0}
HEADER_PADDING = (14, 10)
FOOTER_PADDING = (14, 8)
BUTTONS_INSET = (18, 12)          # outer padx and top pady of the button block
ROW_GAP = 8                      # between both rows and before the footer
VERSION_PAD = (8, 8)
#: Same debounce the two planners use for their own ``<Configure>`` reflow.
REFLOW_DEBOUNCE_MS = 120


@dataclass(frozen=True)
class HubAction:
    id: str
    label: str
    row: str
    enabled: bool = True


HUB_ROWS = ('primary_row', 'transfer_row')

HUB_ACTIONS = (
    HubAction('susu_planner', '素素地图·地图规划器', 'primary_row'),
    HubAction('legacy_planner', '自定义地图规划器', 'primary_row'),
    HubAction('settings', '设置', 'primary_row'),
    HubAction('exit', '退出', 'primary_row'),
    HubAction('import_route', '导入ZIP', 'transfer_row'),
    HubAction('export_route', '导出ZIP', 'transfer_row'),
    HubAction('import_exploration', '导入探索进度', 'transfer_row'),
    HubAction('export_exploration', '导出探索进度', 'transfer_row'),
)


def hub_actions(*, has_route: bool) -> tuple[HubAction, ...]:
    """Return the fixed eight actions; only ``export_route`` follows the route."""
    return tuple(
        action if action.id != 'export_route' else replace(action, enabled=bool(has_route))
        for action in HUB_ACTIONS)


def hub_rows(actions) -> dict[str, tuple[HubAction, ...]]:
    """Group actions into the two fixed rows without reordering or merging them."""
    rows = {row: [] for row in HUB_ROWS}
    for action in actions:
        try:
            rows[action.row].append(action)
        except KeyError:
            raise ValueError(f'unknown hub row: {action.row!r}') from None
    return {row: tuple(items) for row, items in rows.items()}


def label_cells(text: str) -> int:
    """Return the character cells a verbatim label needs in a ttk button.

    ``ttk.Button`` has no ``-wraplength`` option (only label-like widgets do),
    so compact mode cannot wrap a button label. It instead asks each button for
    a ``-width`` wide enough for the untouched label: East-Asian wide,
    fullwidth and ambiguous glyphs occupy two font cells, everything else one.
    Tk measures ``-width`` with the button's own font, so this budget follows
    the DPI scale on its own and no line break is ever inserted into a label.
    """
    return sum(2 if unicodedata.east_asian_width(char) in ('W', 'F', 'A') else 1
               for char in text)


def _apply_button_spacing(button, *, padding, width):
    """Apply the two spacing options that really exist on a ttk button.

    Padding is configured on its own first, so the compact tightening is kept
    even if a style rejects the width request; the width is a genuine
    ``ttk.Button`` option (``0`` means "natural size"), unlike the
    ``-wraplength`` option only label-like widgets accept.
    """
    button.configure(padding=padding)
    try:
        button.configure(width=width)
    except tk.TclError:
        pass


class LaunchHub(tk.Toplevel):
    """A Toplevel that only draws, reflects state and forwards callbacks."""

    def __init__(self, parent, callbacks, state, *, metrics, version):
        super().__init__(parent)
        self.callbacks = dict(callbacks)
        self.state = state
        self.version = version
        self.buttons = {}
        self.subtitle_text = SUBTITLE
        self.footer_text = ''
        self._rows = hub_rows(HUB_ACTIONS)
        self._route_name = ''
        self.metrics = self._place(metrics)
        # ``_place`` replaces ``height_guard`` with the shared helper's verdict
        # for the hub's own placed height; the panel then only reads the field.
        self.height_guard = self.metrics.height_guard
        self.subtitle_visible = not self.height_guard
        # The initial breakpoint comes from the width this panel really places,
        # not from the planner ``metrics.breakpoint`` it is handed: that verdict
        # describes the planners' 1160x750 window, which the hub never opens.
        self._breakpoint = self._breakpoint_for_window(self.metrics.window[0])
        self._reflow_job = None
        self._reflow_level = None
        self.footer_wraplength = self._footer_wraplength()
        self.title(TITLE)
        self.protocol('WM_DELETE_WINDOW', self._close)
        self.bind('<Escape>', self._escape)
        self.glass = HomeGlass(self, ASSETS)
        # ``_build`` spends ``self._breakpoint`` on every spacing option it
        # writes (inset, row gap, button padding/width, footer wrap), so laying
        # the panel out once for the breakpoint derived above *is* the initial
        # reflow: a compact hub opens tight instead of waiting for the first
        # cross-breakpoint drag (that `<Configure>` classifies the same level
        # and returns without reflowing).
        self._build()
        # `add='+'` appends instead of replacing: theme.py:679 hangs the
        # HomeGlass repaint on the same `<Configure>`, and tkinter's `bind`
        # drops the whole sequence when `add` is false.
        self.bind('<Configure>', self._on_configure, add='+')
        # Repaint on every theme change, immediately and from now on.
        theme_manager(self).bind(self, self.refresh_theme)
        self.refresh()
        self.buttons['susu_planner'].focus_set()

    def _place(self, metrics):
        """Size the panel from its own preset, centre it, and return its metrics.

        The hub uses its own 980x560 preset, so the planner ``height_guard`` in
        the injected metrics describes a window this panel never opens. The
        returned metrics therefore replace only ``window``/``minimum`` and set
        ``height_guard`` from the shared pure ``height_guard_for`` for the hub's
        own placed height. No threshold or comparison is duplicated here; the
        panel later reads ``metrics.height_guard`` like every other surface.
        """
        screen_w, screen_h = self.winfo_screenwidth(), self.winfo_screenheight()
        width, height, min_w, min_h = geometry_for(
            screen_w, screen_h, metrics.scale,
            base=WINDOW_BASE, minsize=WINDOW_MIN)
        placement = replace(metrics, window=(width, height), minimum=(min_w, min_h))
        width, height, x, y = resolve_saved_geometry(
            None, metrics=placement, work_areas=[(0, 0, screen_w, screen_h)])
        self.geometry(f'{width}x{height}+{x}+{y}')
        self.minsize(*placement.minimum)
        return replace(placement, window=(width, height),
                       height_guard=height_guard_for(height, placement.scale))

    def _px(self, value):
        """Scale one logical pixel length (or a two-item pair) for this DPI."""
        if isinstance(value, (tuple, list)):
            return tuple(self._px(item) for item in value)
        return round_half_up(value * self.metrics.scale)

    def _footer_wraplength(self):
        """Return the footer wrap budget in device pixels; 0 means no wrapping."""
        return self._px(FOOTER_WRAPLENGTH[self._breakpoint])

    def _button_width(self, label: str) -> int:
        """Compact asks for the label's own cell width; regular/wide stay natural."""
        return label_cells(label) if self._breakpoint == 'compact' else 0

    def _breakpoint_for_window(self, width=None) -> str:
        """Classify the panel's own logical client width into its breakpoint.

        The live width is read from this Toplevel (``winfo_width``); before the
        window is mapped that reports 1, so a non-positive or non-numeric
        reading keeps the width the panel was actually placed with instead of
        falling back to the planner metrics.
        """
        if width is None:
            try:
                width = self.winfo_width()
            except Exception:          # an unmapped/unavailable window
                width = 0
        try:
            width = int(width)
        except (TypeError, ValueError):
            width = 0
        if width > 1:
            return breakpoint_for(width, self.metrics.scale)
        placed = getattr(self.metrics, 'window', (0, 0))[0]
        return breakpoint_for(placed, self.metrics.scale)

    def _on_configure(self, event) -> None:
        """Debounced ``<Configure>``: reflow once, for the latest breakpoint.

        Tk's bindtags put this Toplevel's path on every descendant, so the
        binding also receives child ``<Configure>`` events whose ``width`` is a
        child widget's width. Only events from this window itself classify a
        breakpoint. Several events crossing into the same new level coalesce
        into one pending job; a later event that classifies a different level
        replaces that job, so the destination is always the latest width.

        An event that classifies back to the *current* level (A→B→A) cancels
        the pending job: the window never left A, so the queued move to B would
        otherwise fire 120 ms later and lay the panel out for a level it is no
        longer at.
        """
        if getattr(event, 'widget', self) is not self:
            return
        level = self._breakpoint_for_window(getattr(event, 'width', 0))
        if level == getattr(self, '_breakpoint', None):
            self._drop_pending_reflow()
            return
        if level == getattr(self, '_reflow_level', None):
            return                      # already queued for the same target level
        job = getattr(self, '_reflow_job', None)
        if job is not None:
            # Target level changed: cancel the old job, queue the latest one.
            self.after_cancel(job)
        self._reflow_level = level
        self._reflow_job = self.after(
            REFLOW_DEBOUNCE_MS, lambda: self._reflow_now(level))

    def _drop_pending_reflow(self) -> None:
        """Cancel a queued reflow whose target is no longer the live level."""
        job = getattr(self, '_reflow_job', None)
        if job is not None:
            self.after_cancel(job)
        self._reflow_job = None
        self._reflow_level = None

    def _reflow_now(self, level: str) -> None:
        """Fire the debounced reflow for ``level`` exactly once."""
        self._reflow_job = None
        self._reflow_level = None
        self._relayout(level)

    def _build(self):
        # The window itself must stay paintable edge to edge: one registered
        # container packs over the whole client area and the three blocks are
        # gridded onto it. Growth in either direction then lands on that
        # container's own pixels instead of exposing bare palette paper, and no
        # individual control is stretched to absorb the spare space.
        self.shell = planner_surface(self.glass, self, 'backdrop')
        self.shell.pack(fill='both', expand=True)
        # Horizontal weight belongs to the single layout column here, not to the
        # Toplevel: the column keeps its own min/max and the blocks below stay
        # left-aligned against it instead of being re-margined per breakpoint.
        self.shell.columnconfigure(0, weight=1)
        for row in range(3):
            self.shell.rowconfigure(row, weight=0)     # spare height stays painted

        header = planner_surface(self.glass, self.shell,
                                 padding=self._px(HEADER_PADDING))
        header.grid(row=0, column=0, sticky='ew')
        header.columnconfigure(0, weight=1)
        title = ttk.Label(header, text=TITLE, font=('Microsoft YaHei UI', 16, 'bold'))
        title.grid(row=0, column=0, sticky='w')
        self.glass.add(title, 'label')
        self.subtitle = ttk.Label(header, text=self.subtitle_text, style='Muted.TLabel')
        if self.subtitle_visible:
            self.subtitle.grid(row=1, column=0, sticky='w')
        self.glass.add(self.subtitle, 'label')

        self.buttons_frame = ttk.Frame(self.shell)
        self.buttons_frame.grid(row=1, column=0, sticky='ew',
                                padx=self._px(BUTTONS_INSET[0]),
                                pady=(self._px(BUTTONS_INSET[1]), 0))
        self.buttons_frame.columnconfigure(0, weight=1)
        self.glass.add(self.buttons_frame, 'match')
        pad = self._px(PADDING[self._breakpoint])
        for row_index, row_name in enumerate(HUB_ROWS):
            container = ttk.Frame(self.buttons_frame)
            setattr(self, row_name, container)
            container.grid(row=row_index, column=0, sticky='ew',
                           pady=(0, 0) if row_index == 0 else (self._px(ROW_GAP), 0))
            for column in range(4):
                container.columnconfigure(column, weight=1, uniform='hub')
            self.glass.add(container, 'match')
            for column, action in enumerate(self._rows[row_name]):
                button = ttk.Button(container, text=action.label,
                                    command=lambda action_id=action.id: self._invoke(action_id))
                _apply_button_spacing(button,
                                      padding=self._px(BUTTON_PADDING[self._breakpoint]),
                                      width=self._button_width(action.label))
                button.grid(row=0, column=column, sticky='ew',
                            padx=(pad, pad), pady=(pad, pad))
                self.buttons[action.id] = button
                self.glass.add(button, 'button')

        footer = planner_surface(self.glass, self.shell,
                                 padding=self._px(FOOTER_PADDING))
        footer.grid(row=2, column=0, sticky='ew', pady=(self._px(ROW_GAP), 0))
        footer.columnconfigure(0, weight=1)
        self.footer_status = ttk.Label(footer, text='', style='Muted.TLabel',
                                       wraplength=self.footer_wraplength)
        self.footer_status.grid(row=0, column=0, sticky='w')
        self.glass.add(self.footer_status, 'label')
        self.version_label = ttk.Label(footer, text=f'v{self.version}', style='Muted.TLabel')
        self.version_label.grid(row=0, column=1, sticky='e', padx=self._px(VERSION_PAD))
        self.glass.add(self.version_label, 'label')
        self.notice_link = ttk.Button(footer, text=NOTICE_TEXT, command=self._open_notice)
        self.notice_link.grid(row=0, column=2, sticky='e')
        self.glass.add(self.notice_link, 'button')

    def _invoke(self, action_id: str) -> None:
        """Run the one zero-argument callback for ``action_id``; keep the panel open."""
        try:
            self.callbacks[action_id]()
        except Exception as exc:
            error_log.show_error(self, 'app.hub', exc, title='启动面板操作失败')

    def _close(self) -> None:
        self._invoke('exit')

    def _escape(self, _event=None) -> None:
        self._invoke('exit')

    def _open_notice(self) -> None:
        webbrowser.open(NOTICE_URL)

    def refresh(self) -> None:
        """Re-read the actions and update every label, state and the footer."""
        actions, route_name = self.state()
        rows = hub_rows(actions)
        for row_name in HUB_ROWS:
            for action in rows[row_name]:
                button = self.buttons[action.id]
                button.configure(text=action.label)
                button.state(['!disabled'] if action.enabled else ['disabled'])
        self._route_name = route_name
        self._render_footer(actions, route_name)

    def refresh_footer(self) -> None:
        """Update only the footer, for data imports that skip a full refresh."""
        actions, route_name = self.state()
        self._route_name = route_name
        self._render_footer(actions, route_name)

    def _render_footer(self, actions, route_name) -> None:
        has_route = any(action.id == 'export_route' and action.enabled for action in actions)
        status = route_name if has_route and route_name else NO_ROUTE_FOOTER
        self.footer_text = f'{status}    v{self.version}'
        self.footer_status.configure(text=status)
        self.version_label.configure(text=f'v{self.version}')

    def refresh_theme(self, theme=None) -> None:
        """Repaint in the current palette; never rebuild, reflow or re-grid.

        Button and row styling lives in ``HomeGlass`` surface slots, which
        repaint from the same manager, so only the window background has to be
        set here; labels, buttons and both rows keep their identity.
        """
        theme = theme if theme is not None else theme_manager(self).current
        self.configure(background=theme.paper)
        self.glass.schedule()

    def _relayout(self, breakpoint: str) -> None:
        """Tighten spacing in compact mode; the 4+4 grouping never moves.

        Only the scaled padding, the button width request and the footer wrap
        budget change. Buttons keep their ``row``/``column``, their labels stay
        verbatim and unwrapped, and the two row containers are never merged,
        split or reordered. Row/column weights are written on ``buttons_frame``
        and on the two row containers only — never on the ``Toplevel`` itself.
        """
        self._breakpoint = breakpoint if breakpoint in PADDING else 'regular'
        pad = self._px(PADDING[self._breakpoint])
        self.footer_wraplength = self._footer_wraplength()
        # 间距只落在容器的 grid 选项上；Toplevel 自身的行列配置永不触碰。
        self.buttons_frame.grid_configure(padx=self._px(BUTTONS_INSET[0]),
                                          pady=(self._px(BUTTONS_INSET[1]), 0))
        self.buttons_frame.columnconfigure(0, weight=1)
        for row_index, row_name in enumerate(HUB_ROWS):
            container = getattr(self, row_name)
            container.grid_configure(row=row_index, column=0, sticky='ew',
                                     pady=(0, 0) if row_index == 0 else (self._px(ROW_GAP), 0))
            container.rowconfigure(0, weight=1)
            for column in range(4):
                container.columnconfigure(column, weight=1, uniform='hub')
            for action in self._rows[row_name]:
                button = self.buttons[action.id]
                # 只改间距与宽度请求：按钮自己的 row/column 一个档位都不动。
                button.grid_configure(padx=(pad, pad), pady=(pad, pad))
                _apply_button_spacing(button,
                                      padding=self._px(BUTTON_PADDING[self._breakpoint]),
                                      width=self._button_width(action.label))
        self.footer_status.configure(wraplength=self.footer_wraplength)