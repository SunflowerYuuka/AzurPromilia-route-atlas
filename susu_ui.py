"""Pick a local 素素地图 resource itinerary in the planner's Tk window."""
import tkinter as tk
from dataclasses import replace
from pathlib import Path
from tkinter import messagebox, ttk
import webbrowser
from uuid import uuid4

from PIL import Image, ImageTk

from capture_target import (FIXED, FOREGROUND_COMPAT, CaptureState,
                            capture_button_text)
from layout_metrics import (breakpoint_for, dpi_scale, geometry_for, metrics_for_screen,
                            resolve_saved_geometry)
from marker_style import MarkerRenderer
from routes import MODE_LABELS, ROUTE_FOLLOWING, TARGET_NAVIGATION
from theme import HomeGlass, theme_manager


SITE = 'https://lsxy.susudesu.com/'
ASSETS = Path(__file__).resolve().parent / 'assets'

#: Action buttons per toolbar row: compact folds the six controls into two rows
#: of three, regular/wide keep the single agreed row. Column 0 is the heading, so
#: a folded row still starts at column 1.
TOOLBAR_COLUMNS = {'compact': 3, 'regular': 6, 'wide': 6}
#: Logical sidebar width per breakpoint. The lower bound is 240, the cap 420.
SIDEBAR = {'compact': 315, 'regular': 315, 'wide': 420}
SIDEBAR_MIN = 240
SIDEBAR_MAX = 420
#: The footer label is the only picker widget allowed to wrap.
FOOTER_WRAPLENGTH = {'compact': 420, 'regular': 0, 'wide': 0}
MAP_CANVAS = {'compact': (240, 180), 'regular': (240, 180), 'wide': (320, 240)}
REFLOW_DEBOUNCE_MS = 120
#: Dedicated surface kind for the map column's non-interactive chrome: the
#: heading, the two instruction/legend rows and the frames that group them.
#: It shows the raw window artwork under bare text with no badge and no
#: inset; every other surface (including ``match``) keeps its existing fill.
MAP_CHROME_KIND = 'map_chrome'


def clamp_sidebar(width) -> int:
    """Clamp a logical sidebar width into ``[SIDEBAR_MIN, SIDEBAR_MAX]``."""
    try:
        width = int(width)
    except (TypeError, ValueError):
        return SIDEBAR['regular']
    return max(SIDEBAR_MIN, min(SIDEBAR_MAX, width))


def planner_surface(glass, parent, kind='match', **options):
    """Make a themed surround without changing the child widgets' layouts."""
    frame = ttk.Frame(parent, **options)
    glass.add(frame, kind)
    return frame


def choose_points(parent, areas, on_create, *, on_navigate=None, on_legacy=None, on_exit=None,
                  is_explored=None, on_explored=None, on_mark_route=None, on_unmark_route=None,
                  on_import=None, on_export=None, on_settings=None, include_mode=False,
                  on_free_navigate=None, on_export_exploration=None, on_import_exploration=None,
                  on_home=None, capture=None, on_capture_toggle=None):
    """Pass area, name and ordered points to route actions, plus mode if requested.

    ``on_export_exploration``/``on_import_exploration`` are separate from the
    route ZIP callbacks: the picker only invokes them, so the transfer document
    and file handling stay outside this module.

    ``on_home`` is the close/Esc destination; ``None`` falls back to ``on_exit``
    so existing callers keep their previous close semantics.

    ``capture`` reads the effective :class:`CaptureState`; ``on_capture_toggle``
    returns the next one.  Without either callback the picker shows no capture
    button, so the stored preference stays the app's business.
    """
    if not areas:
        messagebox.showinfo('素素地图', '暂无可用区域。', parent=parent)
        return None
    return _Picker(parent, areas, on_create, on_navigate, on_legacy, on_exit, is_explored, on_explored, on_mark_route,
                   on_unmark_route, on_import, on_export, on_settings, include_mode, on_free_navigate,
                   on_export_exploration, on_import_exploration, on_home=on_home,
                   capture=capture, on_capture_toggle=on_capture_toggle)


class RouteModeControl(ttk.Frame):
    """A route mode switch shared by the home draft and saved-route planner."""

    def __init__(self, parent, on_change, *, glass=None):
        super().__init__(parent)
        if glass is not None:
            glass.add(self, 'match')
        self.mode = tk.StringVar(self, value=ROUTE_FOLLOWING)
        check = ttk.Checkbutton(self, text='显示路线', variable=self.mode,
                                onvalue=ROUTE_FOLLOWING, offvalue=TARGET_NAVIGATION,
                                style='Card.TCheckbutton' if glass is not None else 'TCheckbutton',
                                command=lambda: on_change(self.mode.get()))
        if glass is not None:
            glass.add(check, 'checkbutton')
        check.pack(side='left')
        self.label = ttk.Label(self)
        if glass is not None:
            glass.add(self.label, 'label')
        self.label.pack(side='left', padx=8)
        self.mode.trace_add('write', self._update_label)
        self._update_label()

    def _update_label(self, *_):
        self.label.configure(text=MODE_LABELS[self.mode.get()])


def _listbox(glass, parent, height):
    frame = planner_surface(glass, parent, 'field', padding=4)
    frame.pack(fill='both', expand=True, pady=3)
    box = tk.Listbox(frame, height=height, width=32, exportselection=False,
                     relief='flat', highlightthickness=1, activestyle='dotbox', borderwidth=0)
    theme_manager(box).bind(box, lambda t: box.configure(**t.planner_list_options))
    scroll = ttk.Scrollbar(frame, orient='vertical', command=box.yview)
    box.configure(yscrollcommand=scroll.set)
    scroll.pack(side='right', fill='y')
    box.pack(side='left', fill='both', expand=True)
    return box


class _Picker(tk.Toplevel):
    def __init__(self, parent, areas, on_create, on_navigate, on_legacy, on_exit, is_explored, on_explored, on_mark_route,
                 on_unmark_route, on_import, on_export, on_settings, include_mode, on_free_navigate,
                 on_export_exploration=None, on_import_exploration=None, *, on_home=None,
                 capture=None, on_capture_toggle=None):
        super().__init__(parent)
        # The capture callbacks are stored before the theme binding paints for
        # the first time: ``refresh_capture`` reads them through these
        # attributes, and the initial bind renders immediately.
        self.capture = capture
        self.on_capture_toggle = on_capture_toggle
        self.capture_button = None
        self.capture_reason_text = ''
        manager = theme_manager(self)
        manager.bind(self, lambda t: self._paint_and_refresh_capture(t))
        self.include_mode = include_mode
        self.title('素素地图 · 路线首页')
        self.on_navigate = on_navigate
        self.on_free_navigate = on_free_navigate
        self.on_export_exploration = on_export_exploration
        self.on_import_exploration = on_import_exploration
        self.on_mark_route = on_mark_route
        self.on_unmark_route = on_unmark_route
        self.is_explored, self.on_explored = is_explored, on_explored
        self.explored_ids = set()
        self.hide_explored = tk.BooleanVar(self)
        self.category_popup = None
        self.left_origin = None
        # ``on_home`` is the close/Esc destination; it defaults to the legacy
        # ``on_exit`` so an old caller keeps its previous close semantics.
        self.on_exit = on_exit
        self.on_home = on_exit if on_home is None else on_home
        close = self.on_home or self.destroy
        self.protocol('WM_DELETE_WINDOW', close)
        self.bind('<Escape>', lambda _: close())
        screen_width, screen_height = self.winfo_screenwidth(), self.winfo_screenheight()
        self.metrics = metrics_for_screen(screen_width, screen_height,
                                          scale=dpi_scale(self.winfo_fpixels('1i')))
        window_width, window_height, min_width, min_height = geometry_for(
            screen_width, screen_height, self.metrics.scale,
            base=(1060, 700), minsize=(760, 570), maxsize=(1680, 1050))
        # Picker 的默认尺寸来自自己的 base，而 self.metrics 带着原规划器预设；
        # 居中解析必须按 Picker 的尺寸与最小尺寸计算，否则默认窗口会变成 1160x750。
        placement = replace(self.metrics, window=(window_width, window_height),
                            minimum=(min_width, min_height))
        width, height, x, y = resolve_saved_geometry(
            None, metrics=placement,
            work_areas=[(0, 0, screen_width, screen_height)])
        self.geometry(f'{width}x{height}+{x}+{y}')
        self.minsize(min_width, min_height)
        self.height_guard = self.metrics.height_guard
        self.areas, self.on_create = areas, on_create
        self.area = None
        self.drafts = {}
        self.chosen = []
        self.visible = []
        self.source = self.photo = None
        self.search_text = tk.StringVar(self)
        self.route_name = tk.StringVar(self)
        self.count = tk.StringVar(self)
        self.route_count = tk.StringVar(self)

        glass = HomeGlass(self, ASSETS)

        def button(parent, *, kind='button', **options):
            control = ttk.Button(parent, **options)
            glass.add(control, kind)
            return control

        def label(parent, **options):
            control = ttk.Label(parent, **options)
            glass.add(control, 'label')
            return control

        def chrome_label(parent, **options):
            """Non-interactive text that sits on the artwork, not on a badge.

            Only the map column's heading, instructions and legend use this;
            every other label keeps the planner glass recipe (``label``).
            """
            control = ttk.Label(parent, **options)
            glass.add(control, MAP_CHROME_KIND)
            return control

        panel = planner_surface(glass, self, 'backdrop', padding=(14, 10))
        panel.pack(fill='both', expand=True)
        panel.columnconfigure(0, weight=1)
        panel.rowconfigure(1, weight=1)
        self._panel = panel
        toolbar = planner_surface(glass, panel, padding=8)
        toolbar.grid(row=0, column=0, columnspan=2, sticky='ew', pady=(0, 10))
        toolbar.columnconfigure(0, weight=1)
        self.toolbar_frame = toolbar
        label(toolbar, text='素素地图', font=('Microsoft YaHei UI', 16, 'bold')).grid(row=0, column=0, sticky='w')
        self.on_export = on_export
        # Exploration progress is shared separately from route ZIPs: both
        # controls only forward to the injected callbacks.
        # Left-to-right order is part of the agreed surface: the four
        # transfer actions stay adjacent and in this exact sequence, every
        # other control follows them.  ZIP routes and exploration JSON are
        # separate payloads, so each control only forwards to its callback.
        actions = [('导入ZIP', on_import, None, on_import is not None),
                   ('导出ZIP', self._export, 'export_button', True),
                   ('导入探索进度', self._import_exploration, 'import_exploration_button',
                    on_import_exploration is not None),
                   ('导出探索进度', self._export_exploration, 'export_exploration_button',
                    on_export_exploration is not None),
                   ('自定义地图规划器', on_legacy or self.destroy, 'legacy_button', True),
                   ('设置', on_settings, None, on_settings is not None)]
        # ``_toolbar_controls`` 记录每列的位置：compact 折行只改 grid 行列，
        # 控件本身、其父容器与 ``invoke()`` 语义都不变（折行不是隐藏或菜单）。
        self._toolbar_controls = [None] * (len(actions) + 1)
        for column, (title, callback, attr, available) in enumerate(actions, 1):
            options = {} if available else {'state': 'disabled'}
            control = button(toolbar, kind='toolbar_button', text=title, command=callback, **options)
            control.grid(row=0, column=column, sticky='e', padx=3, pady=1)
            self._toolbar_controls[column] = control
            if attr:
                setattr(self, attr, control)
        self._breakpoint = self.metrics.breakpoint
        # `add='+'` 追加而不是替换：theme.py:679 给每个受管控件用 `add='+'` 挂了
        # 重绘调度，tkinter 的 `bind` 在 `add` 为假时会整条替换该序列。
        self.bind('<Configure>', self._on_configure, add='+')

        # The map column is chrome over the window artwork: it must not stack
        # another panel fill on top of it. Its own frame is a pass-through
        # surface with no inset padding, so the art reaches the canvas edge and
        # only the widgets the user operates (combobox, route controls, map)
        # carry a surface. The heading below keeps the words, not a badge.
        map_panel = planner_surface(glass, panel, MAP_CHROME_KIND, padding=0)
        map_panel.grid(row=1, column=0, sticky='nsew', padx=(0, 10))
        self._map_panel = map_panel
        top = planner_surface(glass, map_panel, MAP_CHROME_KIND)
        top.pack(fill='x', pady=(0, 8))
        self._map_heading = chrome_label(top, text='区域地图', font=('Microsoft YaHei UI', 13, 'bold'))
        self._map_heading.pack(side='left')
        area_field = planner_surface(glass, top, 'field', padding=4)
        area_field.pack(side='right')
        self.area_menu = ttk.Combobox(area_field, style='Home.TCombobox', state='readonly', width=20,
                                      values=[area['name'] for area in areas])
        self.area_menu.pack(fill='x')
        self.area_menu.bind('<<ComboboxSelected>>', self._switch)
        # 图例容器只用 pack（与 map_panel 的布局管理器一致），两行图例在容器内
        # 用 grid：这样 height_guard 可以用 grid_remove() 隐藏它们。
        self.legend_frame = planner_surface(glass, map_panel, MAP_CHROME_KIND, padding=0)
        self.legend_frame.pack(fill='x', pady=(0, 4))
        self.legend_hint = chrome_label(self.legend_frame, style='Muted.TLabel',
                                        text='单击添加点　·　左 / 右键拖动　·　滚轮缩放')
        self.legend_hint.grid(row=0, column=0, sticky='w')
        self.legend_high = chrome_label(self.legend_frame, text='↑ 高处　 ↓ 低处　 ✓ 已探索　 ① 路线顺序')
        self.legend_high.grid(row=1, column=0, sticky='w', pady=(4, 0))
        if self.height_guard:
            self.legend_hint.grid_remove()
            self.legend_high.grid_remove()
        map_frame = planner_surface(glass, map_panel, padding=8)
        map_frame.pack(fill='both', expand=True)
        self.canvas = tk.Canvas(map_frame, width=240, height=180, highlightthickness=0)
        self.canvas.pack(fill='both', expand=True)

        def paint_map_surround(t):
            self.canvas.configure(background=t.map_blank)
            self.canvas.itemconfigure('map_error', fill=t.heading_text)

        manager.bind(self.canvas, paint_map_surround)
        self.markers = MarkerRenderer(self.canvas)
        self.pan_redraw = None

        side = planner_surface(glass, panel, padding=(10, 8))
        side.grid(row=1, column=1, sticky='nsew')
        side.columnconfigure(0, weight=1)
        side.rowconfigure(0, weight=1)
        side.rowconfigure(2, weight=1)
        # 右侧栏与底部栏两个位置在构造期就建好；重排只把它们
        # ``grid_configure`` 到不同行列，控件、Notebook 与数据都不重建。
        self._side_panel = side
        self.modes = ttk.Notebook(side, style=manager.home_notebook_style())
        glass.add(self.modes, 'notebook')
        self.modes.grid(row=0, column=0, sticky='nsew')
        resources = planner_surface(glass, self.modes, padding=6)
        free = planner_surface(glass, self.modes, padding=8)
        self.modes.add(resources, text='资源点连线')
        self.modes.add(free, text='自由点连线')
        label(free, text='依次点击地图，添加自由点。').pack(anchor='w')
        self.category_text = tk.StringVar(self)
        self.category_button = button(resources, textvariable=self.category_text, command=self._categories)
        self.category_button.pack(fill='x')
        search_bar = planner_surface(glass, resources)
        search_bar.pack(fill='x', pady=(5, 2))
        label(search_bar, text='搜索').pack(side='left', padx=(0, 6))
        search_field = planner_surface(glass, search_bar, 'field', padding=4)
        search_field.pack(side='left', fill='x', expand=True)
        self.search = ttk.Entry(search_field, style='Home.TEntry', textvariable=self.search_text, width=18)
        self.search.pack(fill='x')
        result_bar = planner_surface(glass, resources)
        result_bar.pack(side='bottom', fill='x')
        label(result_bar, textvariable=self.count, style='Muted.TLabel').pack(side='left')
        self.add_button = button(result_bar, text='加入路线', command=self._add_result)
        self.add_button.pack(side='right')
        explored_bar = planner_surface(glass, resources)
        explored_bar.pack(side='bottom', fill='x', pady=2)
        self.hide_button = ttk.Checkbutton(explored_bar, text='隐藏已探索', variable=self.hide_explored,
                                           style='Card.TCheckbutton', command=self._filter)
        glass.add(self.hide_button, 'checkbutton')
        self.hide_button.pack(side='left')
        self.explored_button = button(explored_bar, text='标记已探索', command=self._toggle_result)
        self.explored_button.pack(side='right')
        self.results = _listbox(glass, resources, 4)
        self.results.bind('<Double-Button-1>', self._add_result)
        self.results.bind('<Return>', self._add_result)
        self.results.bind('<<ListboxSelect>>', self._highlight)

        label(side, textvariable=self.route_count, font=('Microsoft YaHei UI', 12, 'bold')).grid(
            row=1, column=0, sticky='w', pady=(8, 1))
        list_panel = planner_surface(glass, side)
        list_panel.grid(row=2, column=0, sticky='nsew')
        self.route = _listbox(glass, list_panel, 3)
        bar = planner_surface(glass, side)
        bar.grid(row=3, column=0, sticky='ew')
        for column in range(2):
            bar.columnconfigure(column, weight=1)
        self.undo_button = button(bar, text='撤销末点', command=lambda: self._remove(-1))
        self.remove_button = button(bar, text='移除选中点', command=self._remove_selected)
        self.mark_route_button = button(bar, text='整条标已探索', command=self._mark_route)
        self.unmark_route_button = button(bar, text='整条路线标记未探索', command=self._unmark_route)
        route_buttons = (self.undo_button, self.remove_button, self.mark_route_button, self.unmark_route_button)
        for index, control in enumerate(route_buttons):
            row, column = divmod(index, 2)
            control.grid(row=row, column=column, sticky='ew', padx=(0, 4) if column == 0 else 0, pady=1)
        label_bar = planner_surface(glass, side)
        label_bar.grid(row=4, column=0, sticky='ew', pady=(6, 4))
        label(label_bar, text='路线名称').pack(side='left', padx=(0, 6))
        name_field = planner_surface(glass, label_bar, 'field', padding=4)
        name_field.pack(side='left', fill='x', expand=True)
        self.name = ttk.Entry(name_field, style='Home.TEntry', textvariable=self.route_name, width=16)
        self.name.pack(fill='x')
        self.route_mode = RouteModeControl(side, lambda _: self._draw(), glass=glass)
        if self.include_mode:
            self.route_mode.grid(row=5, column=0, sticky='w', pady=(0, 4))
        else:
            self.route_mode.grid_remove()
        # Route-free live view for the selected area: no draft points or name needed.
        # 取景区放在自由导航/创建路线/开始导航这一组按钮上方；整块只在有取景回调时
        # 出现，容器内一律用 grid，理由标签才能 grid_remove()。按钮在只给 ``capture``
        # 时也建出来：状态文案本来就来自它，点击则因没有 toggle 回调而按锁定处理。
        if capture is not None or on_capture_toggle is not None:
            capture_bar = planner_surface(glass, side)
            capture_bar.grid(row=6, column=0, sticky='ew', pady=(4, 2))
            capture_bar.columnconfigure(0, weight=1)
            self.capture_button = button(capture_bar, text=capture_button_text(self._capture_state_now()),
                                         command=self._toggle_capture)
            self.capture_button.grid(row=0, column=0, sticky='ew')
            self.capture_mode_label = label(capture_bar, text='取景模式：固定窗口')
            self.capture_mode_label.grid(row=1, column=0, sticky='w', pady=(2, 0))
            self.capture_reason_label = label(capture_bar, text='', style='Muted.TLabel')
            self.capture_reason_label.grid(row=2, column=0, sticky='w')
            self.capture_reason_label.grid_remove()
        free_bar = planner_surface(glass, side)
        free_bar.grid(row=7, column=0, sticky='ew', pady=(4, 2))
        self.free_button = button(free_bar, text='自由导航 · 仅定位', command=self._free_navigate)
        self.free_button.pack(fill='x')
        actions = planner_surface(glass, side)
        actions.grid(row=8, column=0, sticky='ew')
        self.create_button = button(actions, text='创建路线', command=self._create)
        self.create_button.pack(side='left', expand=True, fill='x', padx=(0, 4))
        self.navigate_button = button(actions, text='开始导航', style='Accent.TButton', command=self._navigate)
        self.navigate_button.pack(side='left', expand=True, fill='x')

        footer = planner_surface(glass, panel, padding=8)
        footer.grid(row=2, column=0, columnspan=2, sticky='ew', pady=(6, 0))
        self.footer_frame = footer
        footer.columnconfigure(0, weight=1)
        self.footer_label = label(footer, text='素素地图 · 站点原创内容 CC BY-NC 4.0 · 游戏素材归原权利人',
                                  style='Muted.TLabel', wraplength=FOOTER_WRAPLENGTH['regular'])
        self.footer_label.grid(row=0, column=0, sticky='w')
        self.notice_button = button(footer, text='访问原站 ↗',
                                    command=lambda: webbrowser.open(SITE))
        self.notice_button.grid(row=0, column=1, sticky='e')
        self.canvas.bind('<Configure>', self._draw)
        self.canvas.bind('<ButtonPress-1>', self._left_start)
        self.canvas.bind('<B1-Motion>', self._left_move)
        self.canvas.bind('<ButtonRelease-1>', self._left_release)
        self.search_text.trace_add('write', self._filter)
        self.route_name.trace_add('write', self._enable_create)
        self.modes.bind('<<NotebookTabChanged>>', self._filter)
        self.modes.enable_traversal()
        self.canvas.bind('<MouseWheel>', self._zoom)
        self.canvas.bind('<ButtonPress-3>', self._pan_start)
        self.canvas.bind('<B3-Motion>', self._pan)
        self.area_menu.current(0)
        self._switch()
        # 控件树建好后按初始档位排一次：否则 1024×768（compact）的侧栏仍停在
        # 地图右侧，而第一次真实 `<Configure>` 判定 compact 与 `_breakpoint`
        # 相同会直接 return，整个会话都不会重排。wide 同理，构造期就该拿到
        # 320×240 的地图画布。
        self._relayout(self._breakpoint)
        # A locked picker must be disabled from construction, not only after the
        # first external refresh.
        self.refresh_capture()

    def _apply_toolbar_layout(self, level=None):
        """Re-grid the six toolbar controls; compact folds them into two rows.

        The buttons keep their identity, their parent and their ``invoke()``
        semantics: only ``row``/``column``/``padx``/``pady``/``sticky`` change,
        and nothing is hidden, re-parented, re-ordered or rebuilt. The heading
        stays in column 0 of the first row. Every column a wider level could
        have used is written on each pass, so shrinking to compact clears the
        weights the single row left behind instead of stretching the folded
        rows to the old six-column width.
        """
        controls = getattr(self, '_toolbar_controls', None) or []
        frame = getattr(self, 'toolbar_frame', None)
        if frame is None:
            return
        level = level or self._breakpoint_for_window()
        per_row = TOOLBAR_COLUMNS[level]
        for column, control in enumerate(controls[1:], 1):
            index = column - 1
            row, slot = divmod(index, per_row)
            control.grid_configure(row=row, column=slot + 1, sticky='e',
                                   padx=3, pady=(0, 4) if row == 0 else 1)
        for slot in range(1, max(TOOLBAR_COLUMNS.values()) + 1):
            frame.columnconfigure(slot, weight=1 if slot <= per_row else 0)

    def _breakpoint_for_window(self, width=None):
        """Classify the picker's own logical client width.

        ``winfo_width()`` reports 1 before the window is mapped, so a
        non-positive reading keeps the metrics verdict from construction.
        """
        metrics = getattr(self, 'metrics', None)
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
            return breakpoint_for(width, getattr(metrics, 'scale', 1.0))
        return getattr(metrics, 'breakpoint', 'regular')

    def _relayout(self, breakpoint):
        """Re-grid the picker for one breakpoint without touching its state.

        Only geometry is written: the toolbar folds or unfolds, the map column
        and the side panel swap places in compact, the sidebar is clamped into
        ``[240, 420]`` and the two wrap-capable labels get their own budget.
        ``chosen``, ``route_name``, ``search_text``, ``explored_ids``, the
        zoom/pan values and the ``Notebook`` itself are never rebuilt, so the
        current tab is neither re-selected nor destroyed.
        """
        level = breakpoint if breakpoint in TOOLBAR_COLUMNS else 'regular'
        self._breakpoint = level
        self._apply_toolbar_layout(level)
        panel = getattr(self, '_panel', None)
        map_panel = getattr(self, '_map_panel', None)
        side = getattr(self, '_side_panel', None)
        footer = getattr(self, 'footer_frame', None)
        narrow = level == 'compact'
        if map_panel is not None:
            map_panel.grid_configure(row=1, column=0, columnspan=2 if narrow else 1,
                                     sticky='nsew', padx=0 if narrow else (0, 10),
                                     pady=(0, 8) if narrow else 0)
        if side is not None:
            # compact 把侧栏放到地图下方（地图优先）；regular/wide 回到右侧栏。
            side.grid_configure(row=2 if narrow else 1, column=0 if narrow else 1,
                                columnspan=2 if narrow else 1,
                                sticky='ew' if narrow else 'nsew')
        if footer is not None:
            footer.grid_configure(row=3 if narrow else 2)
        if panel is not None:
            # 侧栏宽度是列 minsize，不是 padding：三档都必须写到同一列上，
            # compact 归零让地图独占整行，regular 315、wide 420（夹紧上限）。
            panel.rowconfigure(1, weight=1)
            panel.columnconfigure(1, minsize=0 if narrow else clamp_sidebar(SIDEBAR[level]))
        label_ = getattr(self, 'footer_label', None)
        if label_ is not None:
            label_.configure(wraplength=FOOTER_WRAPLENGTH[level])
        # 画布尺寸与页脚 wraplength 一样，是同档位内也要更新的专属几何项：
        # compact/regular 共用 240×180，wide 才扩到 320×240，不能只在 compact 写。
        canvas = getattr(self, 'canvas', None)
        if canvas is not None:
            width, height = MAP_CANVAS[level]
            canvas.configure(width=width, height=height)

    def _on_configure(self, event):
        """Debounced ``<Configure>``: reflow once, for the latest breakpoint.

        Tk's bindtags put the toplevel's path on every descendant, so the
        toplevel binding also receives child ``<Configure>`` events whose width
        belongs to a child widget. Only events from this window itself classify
        a breakpoint. Several events crossing into the same new level coalesce
        into one pending job; a later event that classifies a different level
        replaces that job, so the destination is always the latest width.

        An event that classifies back to the *current* level (A→B→A) cancels
        the pending job: the window never left A, so the queued move to B would
        otherwise fire 120 ms later and lay the window out for a level it is no
        longer at.
        """
        if getattr(event, 'widget', self) is not self:
            return
        level = self._breakpoint_for_window(getattr(event, 'width', 0))
        if level == getattr(self, '_breakpoint', None):
            self._drop_pending_reflow()
            return
        if level == getattr(self, '_reflow_level', None):
            return                      # 已在为同一目标档位排队，保持一次
        job = getattr(self, '_reflow_job', None)
        if job is not None:
            # 目标档位变了：取消旧任务，改为排最新宽度对应的档位。
            self.after_cancel(job)
        self._reflow_level = level
        self._reflow_job = self.after(
            REFLOW_DEBOUNCE_MS, lambda: self._reflow_now(level))

    def _drop_pending_reflow(self):
        """Cancel a queued reflow whose target is no longer the live level."""
        job = getattr(self, '_reflow_job', None)
        if job is not None:
            self.after_cancel(job)
        self._reflow_job = None
        self._reflow_level = None

    def _reflow_now(self, level):
        """Run the pending debounced reflow exactly once."""
        self._reflow_job = None
        self._reflow_level = None
        self._relayout(level)

    def _capture_state_now(self):
        """Read the injected capture callback, falling back to the fixed mode.

        The callback is read on every call instead of being cached so the picker
        never holds a settings copy of its own.
        """
        read = getattr(self, 'capture', None)
        state = read() if read is not None else None
        return state if isinstance(state, CaptureState) else CaptureState(FIXED, False, '')

    def _paint_and_refresh_capture(self, theme):
        """Theme repaint; it must not change the capture mode or the rare-kibo switch."""
        self.configure(background=theme.paper)
        self.refresh_capture()

    def refresh_capture(self, state=None):
        """Repaint the capture controls from ``state``, or from the current state.

        Every control is guarded: a ``_Picker.__new__`` stand-in and a picker
        built without a capture callback have no capture widgets at all.
        """
        state = self._capture_state_now() if state is None else state
        mode_control = getattr(self, 'capture_mode_label', None)
        if mode_control is not None:
            mode_control.configure(text='取景模式：前台兼容' if state.mode == FOREGROUND_COMPAT
                                        else '取景模式：固定窗口')
        control = getattr(self, 'capture_button', None)
        if control is not None:
            control.configure(text=capture_button_text(state))
            control.state(['disabled'] if state.locked else ['!disabled'])
        self.capture_reason_text = state.reason
        reason = getattr(self, 'capture_reason_label', None)
        if reason is not None:
            reason.configure(text=state.reason)
            reason.grid() if state.reason else reason.grid_remove()

    def _toggle_capture(self):
        """Forward one click to the injected toggle and repaint from its result.

        A locked picker (rare-kibo alert) or a picker without a toggle callback
        only repaints: the click never reaches the callback and never writes the
        stored preference.
        """
        state = self._capture_state_now()
        toggle = getattr(self, 'on_capture_toggle', None)
        if state.locked or toggle is None:
            self.refresh_capture(state)
            return
        self.refresh_capture(toggle())

    def deiconify(self):
        """Show the picker and pick up a capture change made while it was hidden."""
        super().deiconify()
        self.refresh_capture()

    def _switch(self, *_):
        if self.area is not None:
            self.drafts[self.area['id']] = self.route_name.get(), self.chosen, self.route_mode.mode.get()
        self.area = self.areas[self.area_menu.current()]
        name, self.chosen, mode = self.drafts.get(self.area['id'], ('', [], ROUTE_FOLLOWING))
        self.route_name.set(name)
        self.route_mode.mode.set(mode)
        self.photo = self.source = None
        self.image_error = ''
        try:
            with Image.open(self.area['image']) as image:
                self.source = image.convert('RGB')
        except (OSError, ValueError) as exc:
            self.image_error = f'底图读取失败：{exc}'
        self.category_icons = {}
        for point in self.area['points']:
            category = point['category']
            if category not in self.category_icons or not self.category_icons[category]:
                self.category_icons[category] = point.get('icon')
        categories = sorted(self.category_icons)
        self.zoom = 1.0
        self.pan_x = self.pan_y = 0
        self._close_categories()
        self.category_vars = {category: tk.BooleanVar(self) for category in categories}
        self.left_origin = None
        self.results.selection_clear(0, 'end')
        self.refresh_explored()
        self.search_text.set('')
        self._refresh_route()

    def _close_categories(self):
        if self.category_popup is not None:
            self.category_popup.destroy()
            self.category_popup = None

    def _categories(self):
        if self.category_popup is not None:
            self._close_categories()
            return
        popup = self.category_popup = tk.Toplevel(self)
        popup.title('资源类别 · 可多选')
        popup.transient(self)
        popup.resizable(False, False)
        popup.protocol('WM_DELETE_WINDOW', self._close_categories)
        popup.bind('<Escape>', lambda _: self._close_categories())
        manager = theme_manager(popup)
        manager.bind(popup, lambda t: popup.configure(background=t.paper))
        glass = HomeGlass(popup, None)
        frame = planner_surface(glass, popup, 'card', padding=8)
        frame.pack(fill='both', expand=True, padx=6, pady=6)
        done = ttk.Button(frame, text='完成', command=self._close_categories)
        glass.add(done, 'button')
        done.pack(side='bottom', fill='x', pady=(6, 0))
        category_list = planner_surface(glass, frame, 'field', padding=4)
        category_list.pack(fill='both', expand=True)
        canvas = tk.Canvas(category_list, width=215, height=min(260, max(64, 32 * len(self.category_vars))),
                           highlightthickness=0)
        manager.bind(canvas, lambda t: canvas.configure(background=t.surface))
        scroll = ttk.Scrollbar(category_list, orient='vertical', command=canvas.yview)
        scroll.pack(side='right', fill='y')
        canvas.configure(yscrollcommand=scroll.set)
        canvas.pack(side='left', fill='both', expand=True)
        rows = tk.Frame(canvas)
        manager.bind(rows, lambda t: rows.configure(background=t.surface))
        window = canvas.create_window(0, 0, anchor='nw', window=rows)
        canvas.bind('<Configure>', lambda e: canvas.itemconfigure(window, width=e.width))
        rows.bind('<Configure>', lambda _: canvas.configure(scrollregion=canvas.bbox('all')))
        popup.bind('<MouseWheel>', lambda e: canvas.yview_scroll(-1 if e.delta > 0 else 1, 'units'))
        self.category_checks = {}
        for name, var in self.category_vars.items():
            check = ttk.Checkbutton(rows, text=name, variable=var, command=self._filter, style='Card.TCheckbutton')
            icon = self.markers.photo(self.category_icons[name], 20)
            if icon is not None:
                check.configure(image=icon, compound='left')
            glass.add(check, 'checkbutton')
            check.pack(fill='x')
            self.category_checks[name] = check
        popup.update_idletasks()
        anchor = self.category_button
        x = min(anchor.winfo_rootx(), self.winfo_screenwidth() - popup.winfo_reqwidth() - 10)
        y = min(anchor.winfo_rooty() + anchor.winfo_height(), self.winfo_screenheight() - popup.winfo_reqheight() - 64)
        popup.geometry(f'+{max(0, x)}+{max(0, y)}')
        popup.focus_set()

    def refresh_explored(self):
        """Reload catalog flags (e.g. after navigation), keeping the current filters."""
        self.explored_ids = {p['id'] for p in self.area['points'] if self.is_explored
                             and p.get('id') is not None and self.is_explored(self.area, p)}
        self._filter()

    def _toggle_result(self):
        selection = self.results.curselection()
        if not selection or not self.on_explored:
            return
        point = self.visible[selection[0]]
        try:
            self.on_explored(self.area, point, point['id'] not in self.explored_ids)
        except (ValueError, OSError) as exc:
            messagebox.showerror('探索标记保存失败', str(exc), parent=self)
        self.refresh_explored()

    def _filter(self, *_):
        selection = self.results.curselection()
        keep = self.visible[selection[0]] if selection else None
        query = self.search_text.get().strip().casefold()
        selected = {category for category, enabled in self.category_vars.items() if enabled.get()}
        self.category_text.set(f'资源类别 · 已选 {len(selected)} 项' if selected else '选择资源类别（可多选）')
        self.visible = [p for p in self.area['points'] if p['category'] in selected
                        and query in p['name'].casefold()
                        and not (self.hide_explored.get() and p.get('id') in self.explored_ids)] if self.modes.index('current') == 0 else []
        self.results.delete(0, 'end')
        if self.visible:
            self.results.insert('end', *(('✓ ' if p.get('id') in self.explored_ids else '○ ') + p['name']
                                         + (f" · {p['level_hint']}" if p.get('level_hint') else '')
                                         for p in self.visible))
            if keep in self.visible:
                index = self.visible.index(keep)
                self.results.selection_set(index)
                self.results.see(index)
        self.count.set(f'匹配 {len(self.visible)} 个标点')
        self._draw()

    def _xy(self, point):
        left, top, sx, sy = self.transform
        return left + point['x'] * sx, top + point['y'] * sy

    def _zoom(self, event):
        if self.source is None or not event.delta:
            return
        old = self.zoom
        self.zoom = max(0.5, min(12, old * (1.25 if event.delta > 0 else 0.8)))
        ratio = self.zoom / old
        dx = event.x - self.canvas.winfo_width()/2
        dy = event.y - self.canvas.winfo_height()/2
        self.pan_x = dx - (dx-self.pan_x)*ratio
        self.pan_y = dy - (dy-self.pan_y)*ratio
        self._draw()

    def _left_start(self, event):
        self.left_origin = event.x, event.y
        self.left_dragging = False
        self._pan_start(event)

    def _left_move(self, event):
        if self.left_origin is None:
            return
        x, y = self.left_origin
        if (event.x-x)**2 + (event.y-y)**2 >= 25:
            self.left_dragging = True
        if self.left_dragging:
            self._pan(event)

    def _left_release(self, event):
        if self.left_origin is None:
            return
        self._left_move(event)
        self.left_origin = None
        if not self.left_dragging:
            self._pick(event)

    def _pan_start(self, event):
        self.drag_at = event.x, event.y

    def _pan(self, event):
        x, y = self.drag_at
        self.pan_x += event.x-x
        self.pan_y += event.y-y
        self.drag_at = event.x, event.y
        if self.pan_redraw is None:
            self.pan_redraw = self.after(16, lambda: self._draw(panning=True))

    def _draw(self, *_, panning=False):
        if self.pan_redraw is not None:
            self.after_cancel(self.pan_redraw)
            self.pan_redraw = None
        c = self.canvas
        if not panning or self.source is None:
            c.delete('all')
        else:
            c.delete('basemap')
        if self.source is None:
            c.create_text(12, 12, anchor='nw', fill=theme_manager(self).current.heading_text,
                          width=max(160, c.winfo_width()-24), text=self.image_error, tags='map_error')
            self._highlight()
            return
        w, h = c.winfo_width(), c.winfo_height()
        aw, ah = self.area['width'], self.area['height']
        scale = min(w/aw, h/ah) * self.zoom
        iw, ih = max(1, round(aw*scale)), max(1, round(ah*scale))
        self.pan_x = min(iw/2, max(-iw/2, self.pan_x))
        self.pan_y = min(ih/2, max(-ih/2, self.pan_y))
        left, top = round((w-iw)/2+self.pan_x), round((h-ih)/2+self.pan_y)
        if panning:
            old_left, old_top, _, _ = self.transform
            c.move('all', left-old_left, top-old_top)
        else:
            self.drawn_pins = set()
        self.transform = left, top, iw/aw, ih/ah
        # Render the visible rectangle only, even at maximum magnification.
        x0, y0 = max(0, left), max(0, top)
        x1, y1 = min(w, left+iw), min(h, top+ih)
        if x1 > x0 and y1 > y0:
            sw, sh = self.source.size
            box = ((x0-left)*sw/iw, (y0-top)*sh/ih, (x1-left)*sw/iw, (y1-top)*sh/ih)
            size = (x1-x0, y1-y0)
            if self.photo is None or self.photo_key != (box, size):
                tile = self.source.resize(size, Image.Resampling.BILINEAR, box=box)
                self.photo = ImageTk.PhotoImage(tile, master=self)
                self.photo_key = box, size
            c.create_image(x0, y0, anchor='nw', image=self.photo, tags='basemap')
        coords = [self._xy(p) for p in self.chosen]
        if panning:
            c.tag_lower('basemap')
        if len(coords) > 1 and not panning and self.route_mode.mode.get() == ROUTE_FOLLOWING:
            c.create_line(*coords, fill='#f2c45d', width=3, tags='route_line')
        # Cull before touching Tk or decoding icons. Route pins are painted last.
        chosen_ids = {p.get('id') for p in self.chosen}
        in_view = set()

        def paint(p, x, y, tag, number=None):
            if -28 <= x <= w+28 and -28 <= y <= h+28:
                in_view.add(tag)
                if tag not in self.drawn_pins:
                    layer = 'route_pin' if number is not None else 'resource_pin'
                    self.markers.draw(x, y, p, number=number, explored=p.get('id') in self.explored_ids,
                                      tags=(tag, layer))

        for i, p in enumerate(self.visible):
            if p.get('id') not in chosen_ids:
                paint(p, *self._xy(p), f'resource_{i}')
        for i, (p, (x, y)) in enumerate(zip(self.chosen, coords), 1):
            paint(p, x, y, f'chosen_{i}', i)
        for tag in self.drawn_pins - in_view:
            c.delete(tag)
        if panning and in_view - self.drawn_pins:
            c.tag_raise('route_pin')
        self.drawn_pins = in_view
        self._highlight()

    def _highlight(self, *_):
        self.canvas.delete('highlight_pin')
        selection = self.results.curselection()
        point = self.visible[selection[0]] if selection else None
        editable = point is not None and point.get('id') is not None and self.is_explored and self.on_explored
        self.explored_button.state(['!disabled' if editable else 'disabled'])
        self.explored_button.configure(text='取消已探索' if point and point.get('id') in self.explored_ids else '标记已探索')
        if selection and self.source is not None:
            x, y = self._xy(self.visible[selection[0]])
            self.canvas.create_oval(x-12, y-12, x+12, y+12, outline='white', width=2, tags='highlight_pin')

    def _pick(self, event):
        if self.pan_redraw is not None:
            self._draw()
        if self.source is None:
            return
        if self.modes.index('current') == 1:
            left, top, sx, sy = self.transform
            x, y = (event.x-left)/sx, (event.y-top)/sy
            if 0 <= x < self.area['width'] and 0 <= y < self.area['height']:
                self._append(dict(id=uuid4().hex, type='waypoint', category='自由点',
                                  name=f'自由点 {len(self.chosen)+1}', x=x, y=y))
            return
        best, distance = None, 14**2
        for p in self.visible:
            x, y = self._xy(p)
            squared = (x-event.x)**2 + (y-event.y)**2
            if squared <= distance:
                best, distance = p, squared
        if best is not None:
            self._append(best)

    def _add_result(self, *_):
        if self.results.curselection():
            self._append(self.visible[self.results.curselection()[0]])

    def _append(self, point):
        self.chosen.append(point)
        self._refresh_route()
        self.route.see('end')

    def _remove_selected(self):
        if self.route.curselection():
            self._remove(self.route.curselection()[0])

    def _remove(self, index):
        if self.chosen:
            self.chosen.pop(index)
            self._refresh_route()

    def _refresh_route(self):
        self.route.delete(0, 'end')
        for i, p in enumerate(self.chosen, 1):
            self.route.insert('end', f"{i:02}   {p['name']}")
        self.route_count.set(f'访问顺序 · {len(self.chosen)} 点')
        self._enable_create()
        self._draw()

    def _enable_create(self, *_):
        ready = self.chosen and self.route_name.get().strip()
        self.create_button.state(['!disabled' if ready else 'disabled'])
        self.navigate_button.state(['!disabled' if self.chosen and self.on_navigate else 'disabled'])
        self.free_button.state(['!disabled' if self.on_free_navigate else 'disabled'])

        self.mark_route_button.state(['!disabled' if self.chosen and self.on_mark_route else 'disabled'])
        self.unmark_route_button.state(['!disabled' if self.chosen and self.on_unmark_route else 'disabled'])

        self.export_button.state(['!disabled' if self.chosen and self.on_export else 'disabled'])

        export_exploration = getattr(self, 'export_exploration_button', None)
        if export_exploration is not None:
            export_exploration.state(['!disabled' if self.on_export_exploration else 'disabled'])
        import_exploration = getattr(self, 'import_exploration_button', None)
        if import_exploration is not None:
            import_exploration.state(['!disabled' if self.on_import_exploration else 'disabled'])

    def _route_action(self, callback, default_name=''):
        args = (self.area, self.route_name.get().strip() or default_name, list(self.chosen))
        if self.include_mode:
            args += (self.route_mode.mode.get(),)
        callback(*args)

    def _export(self):
        if self.chosen and self.on_export:
            self._route_action(self.on_export, '临时路线')

    def _export_exploration(self):
        callback = getattr(self, 'on_export_exploration', None)
        if callback is None:
            return
        try:
            callback()
        except Exception as exc:
            messagebox.showerror('导出探索进度失败', f'无法导出探索进度：{exc}', parent=self)

    def _import_exploration(self):
        callback = getattr(self, 'on_import_exploration', None)
        if callback is None:
            return
        try:
            callback()
        except Exception as exc:
            messagebox.showerror('导入探索进度失败', f'无法导入探索进度：{exc}', parent=self)

    def _mark_route(self):
        msg = self.on_mark_route(self.area, self.route_name.get().strip() or '当前路线', self.chosen, self)
        if msg:
            self.route_count.set(f'访问顺序 · {len(self.chosen)} 点　{msg}')

    def _unmark_route(self):
        if self.chosen and self.on_unmark_route:
            self.on_unmark_route(self.area, self.route_name.get().strip() or '当前路线', list(self.chosen), self)
            self.refresh_explored()

    def _navigate(self):
        try:
            self._route_action(self.on_navigate, '临时路线')
        except (ValueError, OSError) as exc:
            messagebox.showerror('无法开始导航', str(exc), parent=self)

    def _free_navigate(self):
        """Open the localization-only live view without a route, keeping this draft."""
        if not self.on_free_navigate:
            return
        try:
            self.on_free_navigate(self.area)
        except (ValueError, OSError) as exc:
            messagebox.showerror('无法开始自由导航', str(exc), parent=self)

    def _create(self):
        try:
            self._route_action(self.on_create)
        except (ValueError, OSError) as exc:
            messagebox.showerror('路线创建失败', str(exc), parent=self)
