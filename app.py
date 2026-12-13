"""Windows exploration route planner. All map coordinates are native map pixels."""
import error_log

DATA = error_log.data_root()
if __name__ == '__main__':
    # Before tkinter, Pillow and application dependencies can fail.
    error_log.initialize(DATA)
    error_log.install_hooks()

try:
    import json
    import math
    import os
    import sys
    from functools import partial
    from tracking_diagnostics import diagnostics_root, import_legacy_sessions
    from collections import ChainMap
    from pathlib import Path
    import tkinter as tk
    from tkinter import ttk, messagebox, filedialog
    from uuid import uuid4
    from PIL import Image, ImageTk
    from capture_target import (FIXED, FOREGROUND_COMPAT, ObserverFailed, TargetLost,
                                capture_button_text, capture_state)
    from layout_metrics import (breakpoint_for, dpi_scale, metrics_for_screen,
                                resolve_saved_geometry)
    from routes import Library, MODE_LABELS, ROUTE_FOLLOWING
    from susu_ui import RouteModeControl, planner_surface
    from point_editor import edit_point, preview
    from theme import HomeGlass, theme_manager
except Exception as exc:
    if __name__ != '__main__':
        raise
    error_log.record_error('startup.import', exc)
    raise SystemExit(1) from None

BASE = Path(__file__).resolve().parent
ASSETS = BASE / 'assets'
DIAGNOSTICS_DIR = diagnostics_root(__file__, frozen=getattr(sys, 'frozen', False), executable=sys.executable)
KEYS = dict(done='F6', skip='F7', undo='F8', interact='F9', view='F10', hide='F11', close='Ctrl+Shift+Q')

#: The one ``header_actions_frame`` placement per breakpoint. Every level writes
#: the container's own row/column/columnspan/sticky, so widening the window
#: restores the action row to the first line instead of leaving it below the title.
HEADER_ACTIONS_GRID = {
    'compact': dict(row=1, column=0, columnspan=2, sticky='ew'),
    'regular': dict(row=0, column=1, columnspan=1, sticky='w'),
    'wide': dict(row=0, column=1, columnspan=1, sticky='w'),
}
#: Logical toolbar cells per row: compact folds the five controls into two rows.
TOOLBAR_COLUMNS = {'compact': 3, 'regular': 5, 'wide': 5}
#: Header actions per row: compact folds the six header controls into a 3x2
#: block; regular and wide keep them on the single first line.
HEADER_ACTION_COLUMNS = {'compact': 3, 'regular': 6, 'wide': 6}
#: The status label is the only widget that may wrap; it keeps its own budget.
STATUS_WRAPLENGTH = {'compact': 620, 'regular': 790, 'wide': 900}
MAP_CANVAS = {'compact': (480, 360), 'regular': (540, 420), 'wide': (720, 520)}
#: Wide screens may not steal more than this much from the map.
SIDEBAR_MAX = 420
REFLOW_DEBOUNCE_MS = 120


def point(name, kind, xy, note='', images=()):
    return dict(id=uuid4().hex, name=name, type=kind, x=round(xy[0]), y=round(xy[1]), note=note, images=list(images))


def nearest(points, start):
    remaining = points.copy()
    ordered = []
    while remaining:
        item = min(remaining, key=lambda p: math.dist(start, (p['x'], p['y'])))
        ordered.append(item)
        remaining.remove(item)
        start = item['x'], item['y']
    return ordered


class App:
    def __init__(self, root):
        self.root = root
        root.title('蓝色星原 · 探索导航')
        screen_width, screen_height = root.winfo_screenwidth(), root.winfo_screenheight()
        self.metrics = metrics_for_screen(screen_width, screen_height,
                                          scale=dpi_scale(root.winfo_fpixels('1i')))
        width, height, x, y = resolve_saved_geometry(
            None, metrics=self.metrics,
            work_areas=[(0, 0, screen_width, screen_height)])
        root.geometry(f'{width}x{height}+{x}+{y}')
        root.minsize(*self.metrics.minimum)
        self.default_map = Image.open(ASSETS / 'map.png').convert('RGB')
        metadata = json.loads((ASSETS / 'map-source.json').read_text('utf-8'))
        self.map_info = dict(id=metadata['map_id'],version=metadata['version'],width=self.default_map.width,height=self.default_map.height)
        from susu_data import areas
        self.catalog = areas()
        self.area_by_id = {area['id']: area for area in self.catalog}
        self.lib = Library(DATA,self.map_info)
        from exploration import Exploration
        self.config_path = DATA / 'settings.json'
        exploration_path = DATA / 'exploration.sqlite'
        initialized = any(os.path.lexists(p) for p in (self.config_path, exploration_path, self.lib.archived_routes))
        self.exploration = Exploration(exploration_path)
        self.lib.installed_maps.extend({key: area[key] for key in ('id','version','width','height')} for area in self.catalog)
        self.items = self.lib.all()
        if not self.items and not initialized:
            self.items = [dict(id=uuid4().hex,name='沿岸试走 · 示例路线',map=self.map_info.copy(),mode=ROUTE_FOLLOWING,progress=[],points=[
                point('示例采集点 · 出发','resource',(560,380),'示例起点附近。确认采集后手动标记。'),
                point('示例途经点 · 沿岸','waypoint',(704,345),'沿示例路线向岸边移动。'),
                point('示例采集点 · 岸边','resource',(883,308),'此处是示例终点。示例标记仅用于验证导航。')])]
            self.lib.save(self.items[0])
        try:
            self.settings=json.loads(self.config_path.read_text('utf-8'))
        except FileNotFoundError:
            self.settings={}
        except (OSError, ValueError) as exc:
            error_log.record_error('app.settings', exc)
            self.settings={}
        if not isinstance(self.settings, dict):
            self.settings={}
        else:
            self.settings = {key: value for key, value in self.settings.items()
                             if not key.startswith('_diagnostics_') and key != 'show_character_heading'}
        theme_manager(root).set_theme(self.settings.get('theme'))
        self.nav=None
        self._hub_unavailable = False   # set once launch_hub really fails to import
        self.progress_errors = {}
        self.planner_undo = {}
        self.ambiguous_progress = set()
        self.route=None
        self.mode='browse'
        self.zoom=1.0
        self.pan=[0,0]
        self.drag=None
        self.start_xy=None
        self.img=self.default_map
        self.filter=tk.StringVar(value='全部点位')
        self.status=tk.StringVar()
        self.subtitle=tk.StringVar()
        self.build()
        idx=next((i for i,r in enumerate(self.items) if r['id']==self.settings.get('active')),0)
        self.select(idx if self.items else None, persist=False)
        root.protocol('WM_DELETE_WINDOW',self.close_planner)
        # 规格 §12.2：自定义地图规划器的关闭与 Esc 都回启动面板，同一处理器。
        root.bind('<Escape>',self.close_planner)

    def build(self):
        manager = theme_manager(self.root)
        # The original planner stretches its artwork to the full client so a
        # horizontal or vertical resize never leaves a bare strip; Hub and SuSu
        # keep the default contain framing.
        glass = HomeGlass(self.root, ASSETS, stretch=True)
        surface = partial(planner_surface, glass)   # 等价于 lambda parent: planner_surface(glass, parent)
        self.route_buttons = []

        def button(parent, *, kind='button', needs_route=False, **options):
            control = ttk.Button(parent, **options)
            glass.add(control, kind)
            if needs_route:
                self.route_buttons.append(control)
            return control

        def label(parent, **options):
            control = ttk.Label(parent, **options)
            glass.add(control, 'label')
            return control

        backdrop = planner_surface(glass, self.root, 'backdrop', padding=10)
        backdrop.pack(fill='both', expand=True)
        header = planner_surface(glass, backdrop, padding=10)
        header.pack(fill='x', pady=(0, 8))
        # 标题区列 0、动作区列 1：compact 时整块下移一行，六个按钮在容器内
        # 由 `_apply_header_action_layout` 重排成 3x2（不重建、不换父控件）。
        header.columnconfigure(0, weight=1)
        label(header, text='星原  /  探索导航', font=('Microsoft YaHei UI', 16, 'bold')).grid(
            row=0, column=0, sticky='w', padx=5)
        # 单一 ttk.Frame 容器：compact 时整块下移一行并在容器内折行。
        # 容器本身登记到 glass，按钮的父控件仍是已上色的 match 表面。
        self.header_actions_frame = ttk.Frame(header)
        glass.add(self.header_actions_frame, 'match')
        self.header_actions_frame.grid(**HEADER_ACTIONS_GRID['regular'])
        self._header_actions = []
        # 视觉顺序（列号 = len(actions) - 1 - index 反写）：
        #   查找资源 → 导入 ZIP → 导出 ZIP → 导入探索进度 → 导出探索进度 → 设置
        # 探索两项与 Picker 工具栏同序；「设置」仍是最高列，位置不变。
        # 顶栏回调显式带 parent=self.root，不依赖 _dialog_parent() 的回落；
        # 侧栏的 export_exploration_button / import_exploration_button 保持原样，
        # 顶栏用独立引用，两个表面共享同一 App handler，不产生状态分叉。
        actions = [('设置', self.configure, None),
                   ('导出探索进度',
                    partial(self.export_exploration, parent=self.root),
                    'export_exploration_header_button'),
                   ('导入探索进度',
                    partial(self.import_exploration, parent=self.root),
                    'import_exploration_header_button'),
                   ('导出 ZIP', self.export, None), ('导入 ZIP', self.import_route, None),
                   ('素素地图 · 查找资源', self.search_catalog, None)]
        for index, (title, action, header_ref) in enumerate(actions):
            control = button(self.header_actions_frame, kind='toolbar_button',
                             needs_route=action == self.export, text=title, command=action)
            # 原顶栏是 `pack(side='right')`：设置在最右、查找资源在最左。容器内
            # 用递增列号，所以列号要反过来写，创建顺序（_header_actions）不变。
            control.grid(row=0, column=len(actions) - 1 - index, padx=3, sticky='e')
            if header_ref is not None:
                setattr(self, header_ref, control)
            self._header_actions.append(control)

        status = planner_surface(glass, backdrop, padding=(10, 5))
        status.pack(side='bottom', fill='x', pady=(6, 0))
        self.status_label = label(status, textvariable=self.status,
                                  wraplength=STATUS_WRAPLENGTH['regular'])
        self.status_label.pack(anchor='w')
        main = ttk.Panedwindow(backdrop, orient='horizontal')
        self.main = main
        # Paint the full-height native sash track with window-aligned artwork.
        # Clam already draws only a short centered grip on top; its native drag
        # target still spans the whole height, independent of those grip pixels.
        glass.add(main, 'backdrop')
        sash_style = f"{main.cget('style')}.Vertical.Sash"
        manager.bind(main, lambda t: glass.style.configure(
            sash_style, lightcolor=t.surface, bordercolor=t.ink))
        main.pack(fill='both', expand=True)
        left = planner_surface(glass, main, 'backdrop')
        side = planner_surface(glass, main, 'backdrop', padding=10, width=315)
        main.add(left, weight=3)
        main.add(side, weight=1)
        tools = planner_surface(glass, left, padding=8)
        tools.pack(fill='x', pady=(0, 6))
        # 五个控件在 compact 折成两行：先实例化并保留引用，重排只改 grid 行列，
        # 因此 invoke() 语义不变（折行不是隐藏、不是换父容器、不是菜单）。
        self.toolbar_frame = tools
        self._toolbar_controls = []
        for title, mode in [('浏览 / 拖动', 'browse'), ('添加资源', 'resource'), ('段上插点', 'waypoint'), ('设起点', 'start')]:
            self._toolbar_controls.append(
                button(tools, kind='toolbar_button', needs_route=mode != 'browse', text=title,
                       command=lambda m=mode: self.set_mode(m)))
        self.fit_button = button(tools, kind='toolbar_button', text='全图', width=5, command=self.fit)
        self._toolbar_controls.append(self.fit_button)
        self._apply_toolbar_layout(self._breakpoint_for_window())

        foot = planner_surface(glass, left, padding=8)
        foot.pack(side='bottom', fill='x', pady=(6, 0))
        self.source_label = label(foot)
        self.source_label.pack(side='left')
        filter_field = planner_surface(glass, foot, 'field', padding=4)
        filter_field.pack(side='right')
        filt = ttk.Combobox(filter_field, textvariable=self.filter, values=['全部点位', '仅资源点', '仅路径点'],
                            style='Home.TCombobox', state='readonly', width=9)
        filt.pack(fill='x')
        filt.bind('<<ComboboxSelected>>', lambda _: self.draw())

        map_frame = planner_surface(glass, left, padding=8)
        map_frame.pack(fill='both', expand=True)
        self.canvas = tk.Canvas(map_frame, highlightthickness=0, width=540, height=420)
        self.canvas.pack(fill='both', expand=True)
        manager.bind(self.canvas, self._paint_map_surround)
        for event,fn in [('<Configure>',lambda _:self.draw()),('<ButtonPress-1>',self.press),('<B1-Motion>',self.move),('<ButtonRelease-1>',self.release),('<MouseWheel>',self.wheel)]:
            self.canvas.bind(event,fn)

        label(side, text='采集路线', font=('Microsoft YaHei UI', 14, 'bold')).pack(anchor='w')
        row = planner_surface(glass, side)
        row.pack(fill='x', pady=(4, 2))
        row.columnconfigure(0, weight=1)
        route_field = planner_surface(glass, row, 'field', padding=4)
        route_field.grid(row=0, column=0, sticky='ew')
        self.combo = ttk.Combobox(route_field, style='Home.TCombobox', state='readonly', width=14)
        self.combo.pack(fill='x')
        self.combo.bind('<<ComboboxSelected>>', lambda _: self.select(self.combo.current()))
        self.archive_button = button(row, needs_route=True, text='删除路线', command=self.delete_route)
        self.archive_button.grid(row=0, column=1, padx=(4, 0))
        button(row, text='新建', width=0, command=self.new).grid(row=0, column=2, padx=(4, 0))
        self.route_mode = RouteModeControl(side, self.change_route_mode, glass=glass)
        self.route_mode.pack(anchor='w')
        label(side, textvariable=self.subtitle).pack(anchor='w', pady=4)
        route_list = planner_surface(glass, side, 'field', padding=4)
        self.list = tk.Listbox(route_list, exportselection=False, activestyle='none', width=31, height=8,
                               bd=0, highlightthickness=1, font=('Microsoft YaHei UI', 10))
        self.list.pack(fill='both', expand=True)
        manager.bind(self.list, lambda t: self.list.configure(**t.planner_list_options))
        self.list.bind('<<ListboxSelect>>',lambda _:self.draw())
        self.list.bind('<Double-Button-1>',lambda _:self.edit())
        self.list.bind('<ButtonPress-1>',lambda e:setattr(self,'list_drag',self.list.nearest(e.y)))
        self.list.bind('<ButtonRelease-1>',self.list_drop)

        actions = planner_surface(glass, side)
        actions.pack(side='bottom', fill='x', pady=(4, 0))
        route_list.pack(fill='both', expand=True)
        for buttons in [[('编辑点位',self.edit),('查看附图',self.view),('移除点位',self.remove)], [('上移',lambda:self.reorder(-1)),('下移',lambda:self.reorder(1)),('最近邻排序',self.sort)], [('完成',lambda:self.progress('done')),('跳过',lambda:self.progress('skip')),('撤销',lambda:self.progress('undo')),('重置路线进度',self.reset)]]:
            row = planner_surface(glass, actions)
            row.pack(fill='x', pady=1)
            for title, action in buttons:
                # Explicitly override clam's inherited minimum button width here.
                button(row, needs_route=True, text=title, width=0, command=action).pack(
                    side='left', fill='x', expand=True, padx=1)
        self.mark_route_button = button(actions, needs_route=True, text='整条路线标记已探索', command=self.mark_saved_route)
        self.mark_route_button.pack(fill='x', pady=1)
        self.unmark_route_button = button(actions, needs_route=True, text='整条路线标记未探索', command=self.mark_saved_route_unexplored)
        self.unmark_route_button.pack(fill='x', pady=1)
        nav_row = planner_surface(glass, actions)
        nav_row.pack(fill='x', pady=(5, 1))
        button(nav_row, needs_route=True, text='开始游戏导航', style='Accent.TButton',
               command=self.navigate).pack(side='left', fill='x', expand=True, padx=(0, 4))
        self.capture_button = button(nav_row, text=self._capture_button_text(),
                                     command=self.toggle_capture_mode)
        self.capture_button.pack(side='left', fill='x', expand=True)
        self._refresh_capture_button()
        self._exploration_action_row(actions, surface, button, before=nav_row)
        self._home_action_row(actions, surface, button, after=nav_row)
        # 窗口按当前宽度先排好一次，再绑定后续跨档位拖动：否则窗口打开到第一次
        # 跨档位事件之前都停在 `HEADER_ACTIONS_GRID['regular']` 的单行排布上。
        self._relayout(self._breakpoint_for_window())
        # `add='+'` 追加而不是替换：theme.py:575 把 HomeGlass 重绘调度挂在同一个
        # 根 `<Configure>` 上，tkinter 的 `bind` 在 `add` 为假时会整条替换序列。
        self.root.bind('<Configure>', self._on_configure, add='+')

    def _breakpoint_for_window(self, width=None):
        """Classify the planner's own client width; fall back to ``metrics``.

        The live width is read from the shell (``winfo_width``); before the
        window is mapped that reports 1, so a non-positive reading keeps the
        metrics verdict that ``App.__init__`` already computed.
        """
        metrics = getattr(self, 'metrics', None)
        if width is None:
            root = getattr(self, 'root', None)
            width = root.winfo_width() if root is not None else 0
        try:
            width = int(width)
        except (TypeError, ValueError):
            width = 0
        if width > 1:
            return breakpoint_for(width, getattr(metrics, 'scale', 1.0))
        return getattr(metrics, 'breakpoint', 'regular')

    def _apply_toolbar_layout(self, level=None):
        """Fold the five map-tool controls into two rows when space is tight.

        The controls are never hidden, re-parented or rebuilt: compact moves
        ``全图`` from the right end of the first row to the second row, and the
        other four stay adjacent in reading order. ``invoke()`` is unaffected.
        Column weights are written for every column a wider level could have
        used, so shrinking to compact clears the weights the regular row left
        behind instead of stretching the folded rows to the old width.
        """
        controls = getattr(self, '_toolbar_controls', None)
        frame = getattr(self, 'toolbar_frame', None)
        if not controls or frame is None:
            return
        level = level or self._breakpoint_for_window()
        columns = TOOLBAR_COLUMNS.get(level, 3)
        for index, control in enumerate(controls):
            row, column = divmod(index, columns)
            control.grid_configure(row=row, column=column, padx=1,
                                   pady=(0, 2) if row else 0,
                                   sticky='w' if row else 'ew')
        for column in range(max(TOOLBAR_COLUMNS.values())):
            frame.columnconfigure(column, weight=1 if column < columns else 0)

    def _relayout(self, breakpoint):
        """Re-grid the planner for one breakpoint without touching its state.

        Only geometry is written: the header action container moves as a unit,
        the ``Panedwindow`` keeps its horizontal orientation and gets its sash
        clamped, the toolbar folds or unfolds, and the status label (the one
        widget that may wrap) gets its own budget. Route selection, mode,
        zoom/pan, ``route['progress']`` and the map bitmap are never re-read,
        so no ``Image.open`` happens here.
        """
        level = breakpoint if breakpoint in HEADER_ACTIONS_GRID else 'regular'
        self._breakpoint = level
        frame = getattr(self, 'header_actions_frame', None)
        if frame is not None:
            # 三档都写死容器自己的行列：拉宽窗口后按钮区回到首行首列。
            frame.grid_configure(**HEADER_ACTIONS_GRID[level])
            self._apply_header_action_layout(level)
        self._apply_toolbar_layout(level)
        main = getattr(self, 'main', None)
        if main is not None:
            # 分栏方向固定：任何档位都不调用 configure(orient=...)。
            metrics = getattr(self, 'metrics', None)
            side = min(int(getattr(metrics, 'sidebar', 315)), SIDEBAR_MAX)
            try:
                main.sash_place(0, side, 0)
            except tk.TclError:
                # ``ttk::panedwindow`` 的 Tk 子命令只有 ``sashpos``/``identify``，
                # 没有 ``sash place``（`sash_place` 是从经典 `PanedWindow` 继承来的）。
                # 真实窗口上抛 TclError，此时用 ``sashpos`` 落地同一个夹紧值。
                main.sashpos(0, side)
        label_ = getattr(self, 'status_label', None)
        if label_ is not None:
            label_.configure(wraplength=STATUS_WRAPLENGTH[level])
        canvas = getattr(self, 'canvas', None)
        if canvas is not None:
            width, height = MAP_CANVAS[level]
            canvas.configure(width=width, height=height)

    def _on_configure(self, event):
        """Debounced ``<Configure>``: reflow once, for the latest breakpoint.

        Tk's bindtags put the root's path on every descendant, so the root
        binding also receives child ``<Configure>`` events whose ``width`` is a
        child widget's width. Only events from the root itself classify a
        breakpoint. Several events crossing into the same new level coalesce
        into one pending job; a later event that classifies a different level
        replaces that job, so the destination is always the latest width.

        An event that classifies back to the *current* level (A→B→A) cancels
        the pending job: the window never left A, so the queued move to B would
        otherwise fire 120 ms later and lay the window out for a level it is no
        longer at.
        """
        if getattr(event, 'widget', self.root) is not self.root:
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
            self.root.after_cancel(job)
        self._reflow_level = level
        self._reflow_job = self.root.after(
            REFLOW_DEBOUNCE_MS, partial(self._reflow_now, level))

    def _drop_pending_reflow(self):
        """Cancel a queued reflow whose target is no longer the live level."""
        job = getattr(self, '_reflow_job', None)
        if job is not None:
            self.root.after_cancel(job)
        self._reflow_job = None
        self._reflow_level = None

    def _reflow_now(self, level):
        """Fire the debounced reflow for ``level`` once."""
        self._reflow_job = None
        self._reflow_level = None
        self._relayout(level)

    def _apply_header_action_layout(self, level=None):
        """Fold the six header actions into a 3x2 block when space is tight.

        The controls are never hidden, re-created or re-parented: compact only
        re-grids the buttons that already exist, three per row, while regular
        and wide put the same buttons back on the single first line with the
        columns they were built with. Every button therefore keeps its text,
        its command and its container at every breakpoint.
        """
        level = level if level in HEADER_ACTION_COLUMNS else 'regular'
        columns = HEADER_ACTION_COLUMNS[level]
        actions = getattr(self, '_header_actions', None)
        if not actions:
            return
        for index, control in enumerate(actions):
            control.grid_configure(row=index // columns,
                                   column=len(actions) - 1 - index,
                                   padx=3, sticky='e')

    def _home_action_row(self, parent, surface, button, *, after):
        row = surface(parent)
        row.pack(fill='x', pady=(5, 1), after=after)     # after= 明确锚在导航行之后
        self.home_button = button(row, text='返回启动面板', command=self.show_hub)
        self.home_button.pack(fill='x')
        return row

    def _exploration_action_row(self, parent, surface, button, *, before):
        """One packed row of exploration transfer buttons before navigation."""
        row = surface(parent)
        row.pack(fill='x', pady=1, before=before)        # before= 明确锚在导航行之前
        self.export_exploration_button = button(
            row, text='导出探索进度', command=self.export_exploration)
        self.export_exploration_button.pack(side='left', fill='x', expand=True)
        self.import_exploration_button = button(
            row, text='导入探索进度', command=self.import_exploration)
        self.import_exploration_button.pack(side='left', fill='x', expand=True)
        return row

    def _capture_state(self):
        """Effective capture state shared with the Susu picker (read-only)."""
        return capture_state(getattr(self, 'settings', None))

    def _capture_button_text(self):
        return capture_button_text(self._capture_state())

    def _refresh_capture_button(self, state=None):
        control = getattr(self, 'capture_button', None)
        if control is None:
            return
        state = self._capture_state() if state is None else state
        control.configure(text=capture_button_text(state))
        control.state(['disabled'] if state.locked else ['!disabled'])

    def _refresh_capture_controls(self):
        """Refresh both planners' capture controls; absent surfaces are skipped.

        `settings` is the only state read besides the two guards, so a headless
        `App.__new__` stand-in (no `capture_button`) and a destroyed picker
        (`home = None`) must not raise `AttributeError`.
        """
        self._refresh_capture_button()
        home = getattr(self, 'home', None)
        refresh = getattr(home, 'refresh_capture', None) if home is not None else None
        if refresh is not None:
            refresh()

    def toggle_capture_mode(self):
        """Switch the stored capture preference; the rare-kibo alert locks it.

        Returns the fresh effective state so the picker can reuse this method
        as its ``on_capture_toggle``; a locked session never writes the
        preference, it only reports the lock.
        """
        state = self._capture_state()
        if state.locked or not isinstance(getattr(self, 'settings', None), dict):
            return state
        self.settings['capture_mode'] = (FOREGROUND_COMPAT if state.mode == FIXED
                                         else FIXED)
        self._refresh_capture_controls()
        self.status.set('取景模式：' + ('前台兼容（屏幕取景）' if self.settings['capture_mode'] == FOREGROUND_COMPAT
                                     else '固定窗口'))
        try:
            self.save_settings()
        except OSError as exc:
            error_log.record_error_async('app.settings', exc)
        return self._capture_state()

    def save_settings(self):
        persisted = {key: value for key, value in self.settings.items()
                     if not key.startswith('_') and key != 'show_character_heading'}
        temp=self.config_path.with_suffix('.tmp');temp.write_text(json.dumps(persisted,ensure_ascii=False,indent=2),'utf-8');temp.replace(self.config_path)

    def select(self,i, *, persist=True):
        if i is not None and not 0 <= i < len(self.items):
            return
        route = self.items[i] if i is not None else None
        view = self._prepare_route_view(route)
        save_active = self._apply_route_selection(i, view)
        if persist and save_active:
            self.save_settings()

    def _prepare_route_view(self, route):
        if route is None:
            return self.default_map, {}, '未选择路线'
        m = route['map']
        area = self.area_by_id.get(m['id'])
        from route_symbols import symbols_for
        symbols = symbols_for(route, area)
        if m.get('image'):
            path, label = self.lib.image_path(m['image']), '随包自定义地图'
        elif area:
            path, label = area['image'], f"{area['name']} · 素素地图 · CC BY-NC 4.0"
        else:
            return self.default_map, symbols, '随附地图 · 示例点位'
        with Image.open(path) as image:
            return image.convert('RGB'), symbols, label

    def _apply_route_selection(self, i, view):
        self.route = self.items[i] if i is not None else None
        self.img, self.route_symbols, label = view
        self.source_label.configure(text=label)
        self.combo.configure(values=[r['name'] for r in self.items])
        has_route = self.route is not None
        self.combo.configure(state='readonly' if has_route else 'disabled')
        for button in self.route_buttons:
            button.state(['!disabled'] if has_route else ['disabled'])
        for widget in self.route_mode.winfo_children():
            if widget.winfo_class() == 'TCheckbutton':
                widget.state(['!disabled'] if has_route else ['disabled'])
        self.list.configure(state='normal')
        self.drag = None
        self.list_drag = None
        if not has_route:
            self.combo.set('')
            self.route_mode.mode.set(ROUTE_FOLLOWING)
            save_active = 'active' in self.settings
            self.settings.pop('active', None)
        else:
            self.route_mode.mode.set(self.route['mode'])
            self.combo.current(i)
            self.settings['active'] = self.route['id']
            save_active = True
        self.start_xy=None;self.mode='browse';self.fit();self.refresh();self.set_mode('browse')
        if not has_route:
            self.list.configure(state='disabled')
        return save_active

    def delete_route(self):
        route = self.route
        if route is None or self.nav is not None:
            return
        if getattr(self, '_confirming_archive', False):
            return
        self._confirming_archive = True
        try:
            confirmed = messagebox.askyesno(
                '删除路线',
                f'从活动列表移除「{route["name"]}」？\n\n'
                '仅将此路线的清单（含已保存的本趟采集进度）移至资料库的 archived_routes。'
                '附图、探索记录和已导出的 ZIP 保持不变。',
                default=messagebox.NO, parent=self.root)
        finally:
            self._confirming_archive = False
        if not confirmed or self.route is not route or self.nav is not None:
            return
        route_id = route['id']
        index = self.items.index(route)
        adjacent = index + 1 if index + 1 < len(self.items) else index - 1
        successor = self.items[adjacent] if adjacent >= 0 else None
        try:
            view = self._prepare_route_view(successor)
        except (OSError, ValueError, RuntimeError, SyntaxError, Image.DecompressionBombError) as exc:
            error_log.show_error(self.root, 'app.archive.preview', exc, title='路线归档失败',
                                 message='无法打开相邻路线；当前路线未归档。')
            return
        try:
            backup = self.lib.archive_route(route_id)
        except (OSError, ValueError, RuntimeError) as exc:
            error_log.show_error(self.root, 'app.archive.write', exc, title='路线归档失败')
            return

        self.items.pop(index)
        self.progress_errors.pop(route_id, None)
        self.planner_undo.pop(route_id, None)
        self.ambiguous_progress.discard(route_id)
        save_active = self._apply_route_selection(min(index, len(self.items)-1) if self.items else None, view)
        if self.route is not None:
            self.status.set(f'已归档「{route["name"]}」 · {backup.parent.name}')
        if save_active:
            try:
                self.save_settings()
            except OSError as exc:
                error_log.show_error(self.root, 'app.settings', exc, title='无法保存路线选择',
                                     message='路线已归档，但无法保存当前路线选择到设置。', warning=True)

    def refresh(self,idx=None):
        if self.route is None:
            self.list.delete(0, 'end')
            self.subtitle.set('暂无路线')
            self.draw()
            return
        if idx is None:idx=self.index()
        pts=self.route['points'];prog=self.route['progress'];self.list.delete(0,'end')
        for i,p in enumerate(pts):
            action = prog[i] if i < len(prog) else None
            mark = '✓' if action == 'done' else '↷' if action == 'skip' else '◆' if p['type']=='waypoint' else '●'
            hint = getattr(self, 'route_symbols', {}).get(p['id'], {}).get('level_hint', '')
            title = ' '.join(part for part in (hint, p['name']) if part)
            self.list.insert('end',f" {mark}   {i+1:02}   {title}" + (f"  [{len(p['images'])}图]" if p['images'] else ''))
        if pts and idx is not None:self.list.selection_set(min(idx,len(pts)-1))
        resources=sum(p['type']=='resource' for p in pts)
        done=sum(p['type']=='resource' and a=='done' for p,a in zip(pts,prog))
        self.subtitle.set(f'已采 {done} / {resources}   ·   路径点 {len(pts)-resources}')
        self.draw()

    def index(self):
        selected=self.list.curselection();return selected[0] if selected else None

    def _progress_error(self):
        if self.route is None:
            return '暂无路线，请新建或导入 ZIP。'
        feedback = self.progress_errors.get(self.route['id'])
        if feedback:
            self.status.set(feedback)
        return feedback

    def save(self,idx=None):
        if not self._progress_error():
            # This path saves point edits and resets, not indexed progress.
            route_id = self.route['id']
            if self.planner_undo.pop(route_id, None) and self.route['progress']:
                self.ambiguous_progress.add(route_id)
            self.lib.save(self.route);self.refresh(idx)
            if not self.route['progress']:
                self.ambiguous_progress.discard(route_id)

    def change_route_mode(self, mode):
        if self.route is None:
            return
        if self._progress_error():
            self.route_mode.mode.set(self.route['mode'])
            return
        try:
            self.lib.save(dict(self.route, mode=mode))
        except (OSError, ValueError) as exc:
            self.route_mode.mode.set(self.route['mode'])
            error_log.show_error(self.root, 'app.route_mode', exc, title='路线模式保存失败')
            return
        self.route['mode'] = mode
        self.draw()

    def permit_structure(self):
        if self._progress_error():
            return False
        if self.route['progress']:
            messagebox.showinfo('路线进行中','请先重置本趟进度，再调整路线结构。',parent=self.root);return False
        return True

    def set_mode(self,mode):
        if self.route is None:
            self.status.set('暂无路线，请新建、导入 ZIP 或返回素素地图首页。')
            return
        if mode in ('waypoint','resource') and not self.permit_structure():return
        previous_mode=self.mode
        self.mode=mode
        hint=dict(browse='滚轮缩放，拖动空白处平移；拖动标记可微调位置。',resource='在地图上点击资源位置，再填写名称和说明。',waypoint=('点击两点之间的路线段插入路径点，保存后可拖动到实际位置。' if self.route['mode']==ROUTE_FOLLOWING else '此路线隐藏折线；在地图点段上插入，或先切换到「显示路线」。'),start='点击地图指定最近邻排序的出发位置。')[mode]
        self.status.set(hint)
        if self.route['mode']!=ROUTE_FOLLOWING and (mode=='waypoint' or previous_mode=='waypoint'):
            self.draw()

    def fit(self):
        self.zoom=1.0;self.pan=[0,0];self.draw()

    def transform(self):
        w=max(2,self.canvas.winfo_width());h=max(2,self.canvas.winfo_height());s=min(w/self.img.width,h/self.img.height)*self.zoom
        return s,(w-s*self.img.width)/2+self.pan[0],(h-s*self.img.height)/2+self.pan[1]

    def world(self,x,y):
        s,l,t=self.transform();return (x-l)/s,(y-t)/s

    def _paint_map_surround(self, palette):
        self.canvas.configure(background=palette.map_blank)
        if self.canvas.find_withtag('planner_basemap'):
            self._paint_basemap(self.transform())

    def _paint_basemap(self, transform):
        c = self.canvas
        s, l, t = transform
        tile = self.img.transform((c.winfo_width(), c.winfo_height()), Image.Transform.AFFINE,
                                  (1/s, 0, -l/s, 0, 1/s, -t/s), Image.Resampling.BILINEAR,
                                  fillcolor=c.cget('background'))
        self.photo = ImageTk.PhotoImage(tile, master=c)
        if c.find_withtag('planner_basemap'):
            c.itemconfigure('planner_basemap', image=self.photo)
        else:
            c.create_image(0, 0, image=self.photo, anchor='nw', tags='planner_basemap')

    def draw(self):
        c=self.canvas;c.delete('all');w=c.winfo_width();h=c.winfo_height()
        if w<2 or h<2:return
        s,l,t=self.transform()
        self._paint_basemap((s,l,t))
        if self.route is None:
            return
        pts=self.route['points'];coords=[(l+p['x']*s,t+p['y']*s) for p in pts]
        if len(coords)>1 and (self.route['mode']==ROUTE_FOLLOWING or self.mode=='waypoint'):
            c.create_line(*[v for xy in coords for v in xy],fill='#ffd471',width=2,dash=(6,3),tags='route_line')
        for i,(p,(x,y)) in enumerate(zip(pts,coords)):
            is_way=p['type']=='waypoint'
            if (is_way and self.filter.get()=='仅资源点') or (not is_way and self.filter.get()=='仅路径点'):continue
            symbol=getattr(self,'route_symbols',{}).get(p['id'])
            if symbol:
                from marker_style import MarkerRenderer
                if not hasattr(self,'symbol_renderer'):
                    self.symbol_renderer=MarkerRenderer(c)
                self.symbol_renderer.draw(x,y,symbol,number=i+1,explored=self.is_explored(self.route['map'],symbol))
                if i==self.index():c.create_oval(x-17,y-17,x+17,y+17,outline='white',width=2)
                continue
            hist = self.route['progress']
            color='#a5b6c9' if i<len(hist) and hist[i] is not None else ('#ffd482' if is_way else '#95dfff')
            if i==self.index():c.create_oval(x-14,y-14,x+14,y+14,outline='white',width=2)
            if is_way:c.create_polygon(x,y-12,x+12,y,x,y+12,x-12,y,fill=color,outline='#19344f')
            else:c.create_oval(x-10,y-10,x+10,y+10,fill=color,outline='#19344f')
            c.create_text(x,y,text=str(i+1),fill='#162d4a',font=('Arial',9,'bold'))
        if self.start_xy:
            x,y=self.start_xy;c.create_text(l+x*s,t+y*s-15,text='起点',fill='white')

    def wheel(self,e):
        wx,wy=self.world(e.x,e.y);self.zoom=max(.5,min(8,self.zoom*(1.2 if e.delta>0 else 1/1.2)));s,l,t=self.transform();self.pan[0]+=e.x-l-wx*s;self.pan[1]+=e.y-t-wy*s;self.draw()

    def press(self,e):
        if self.route is None:
            self.drag = (None, e.x, e.y, None)
            return
        x,y=self.world(e.x,e.y);pts=self.route['points'];s=self.transform()[0]
        if self.mode=='browse':
            near=next((i for i in reversed(range(len(pts))) if math.dist((x,y),(pts[i]['x'],pts[i]['y']))*s<13 and self.filter.get() in ('全部点位','仅路径点' if pts[i]['type']=='waypoint' else '仅资源点')),None)
            origin = (pts[near]['x'], pts[near]['y']) if near is not None else None
            self.drag=(near,e.x,e.y,origin)
            if near is not None:self.list.selection_clear(0,'end');self.list.selection_set(near);self.draw()
            return
        if not (0<=x<self.img.width and 0<=y<self.img.height):return
        if self.mode=='start':self.start_xy=(x,y);self.set_mode('browse');self.draw();return
        if not self.permit_structure():return
        i=len(pts)
        if self.mode=='waypoint':
            segments=[]
            for j,(a,b) in enumerate(zip(pts,pts[1:])):
                dx=b['x']-a['x'];dy=b['y']-a['y'];k=max(0,min(1,((x-a['x'])*dx+(y-a['y'])*dy)/max(1,dx*dx+dy*dy)));segments.append((math.dist((x,y),(a['x']+k*dx,a['y']+k*dy))*s,j+1))
            if not segments or min(segments)[0]>20:self.status.set('请点击已有两点之间的虚线附近。');return
            i=min(segments)[1]
        p=point('自定义资源' if self.mode=='resource' else '途经点',self.mode,(x,y));self.set_mode('browse')
        def insert(updated):pts.insert(i,updated);self.save(i)
        edit_point(self.root,p,self.lib,insert)

    def move(self,e):
        if not self.drag:return
        i,oldx,oldy,origin=self.drag
        if i is None:self.pan[0]+=e.x-oldx;self.pan[1]+=e.y-oldy
        elif (e.x,e.y)!=(oldx,oldy) and not self.route['progress'] and not self._progress_error():
            x,y=self.world(e.x,e.y);self.route['points'][i].update(x=max(0,min(self.img.width-1,round(x))),y=max(0,min(self.img.height-1,round(y))))
        self.drag=(i,e.x,e.y,origin);self.draw()

    def release(self,_):
        if self.drag:
            i,_,_,origin=self.drag
            if i is not None:
                p=self.route['points'][i]
                if (p['x'],p['y'])!=origin:self.save(i)
        self.drag=None

    def export_exploration(self, parent=None):
        import exploration_transfer

        parent = parent or self._dialog_parent()
        path = filedialog.asksaveasfilename(
            parent=parent, title='导出探索进度', defaultextension='.json',
            filetypes=[('探索进度 JSON', '*.json')])
        if not path:
            return False
        try:
            document = exploration_transfer.build_document(self.exploration.marked)
            Path(path).write_text(exploration_transfer.dumps(document), encoding='utf-8')
        except (OSError, ValueError, TypeError) as exc:
            error_log.show_error(parent, 'app.exploration.export', exc,
                                 title='探索进度导出失败')
            return False
        self.status.set('探索进度已导出。')
        messagebox.showinfo('导出探索进度', '探索进度已导出。', parent=parent)
        self._refresh_data_surfaces()
        return True

    def import_exploration(self, parent=None):
        import exploration_transfer

        parent = parent or self._dialog_parent()
        path = filedialog.askopenfilename(
            parent=parent, title='导入探索进度',
            filetypes=[('探索进度 JSON', '*.json')])
        if not path:
            return False
        try:
            document = exploration_transfer.parse_document(
                Path(path).read_text(encoding='utf-8'))
            known_points = {
                str(area['id']): {str(point['id']) for point in area.get('points', ())}
                for area in self.catalog
            }
            preview = exploration_transfer.preview_import(
                self.exploration.marked, known_points, document)
        except (OSError, ValueError, TypeError, KeyError) as exc:
            error_log.show_error(parent, 'app.exploration.import', exc,
                                 title='探索进度导入失败')
            return False
        report = exploration_transfer.format_report(preview)
        if not preview.new or not messagebox.askokcancel(
                '导入探索进度', report, parent=parent):
            return False
        try:
            result = exploration_transfer.commit_import(self.exploration, preview)
        except (OSError, ValueError, TypeError) as exc:
            error_log.show_error(parent, 'app.exploration.import', exc,
                                 title='探索进度导入失败')
            return False
        if result.added:
            self._refresh_data_surfaces()
        self.status.set(f'探索进度已合并，新增 {result.added} 项。')
        messagebox.showinfo(
            '导入探索进度', f'探索进度已合并，新增 {result.added} 项。', parent=parent)
        return bool(result.added)

    def _refresh_data_surfaces(self):
        """Re-read exploration marks on every surface a transfer may touch."""
        home = getattr(self, 'home', None)
        if home is not None and home.winfo_exists():
            home.refresh_explored()     # 勾选图标与计数就地更新，不重建窗口
        draw = getattr(self, 'draw', None)
        if draw is not None:
            draw()
        refresh = getattr(self, 'refresh', None)
        if refresh is not None:
            refresh()
        hub = getattr(self, 'hub', None)
        if hub is not None and hub.winfo_exists():
            footer = getattr(hub, 'refresh_footer', None)
            if footer is not None:
                footer()

    def search_catalog(self):
        from susu_ui import choose_points
        home=getattr(self,'home',None)
        if home is None or not home.winfo_exists():
            hub_unavailable = getattr(self, '_hub_unavailable', False)
            self.home = choose_points(
                self.root, self.catalog, self.save_home_route, on_navigate=self.navigate_home,
                on_free_navigate=self.free_navigate_home,
                on_legacy=self.show_legacy, on_exit=self.close,
                # 面板不可用时没有「首页」可回：关闭/Esc 直接退出，保留退路。
                on_home=self.close if hub_unavailable else self.show_hub,
                is_explored=self.is_explored,
                on_explored=self.mark_explored, on_mark_route=self.mark_route,
                on_unmark_route=self.unmark_route,
                on_import=self.import_home_route, on_export=self.export_home_route,
                # Picker 自己的两个回调显式锚定 Picker，不依赖 _dialog_parent() 去猜。
                on_export_exploration=lambda: self.export_exploration(parent=self.home),
                on_import_exploration=lambda: self.import_exploration(parent=self.home),
                on_settings=lambda: self.configure(self.home), include_mode=True,
                # 取景 UI 与规划器共用同一状态源：捕获的是本 App 的读/切换方法，
                # 不在 Picker 里另存一份偏好，避免两处取景标签不同步。
                capture=self._capture_state, on_capture_toggle=self.toggle_capture_mode)
            if self.home is None:
                # 空目录：choose_points 已提示且不建窗口。不能留下没有任何可见窗口的
                # 死锁态，交给调用方按现有表面（hub 或 root）恢复。
                return None
        self.root.withdraw();self.home.deiconify();self.home.lift()
        return self.home

    def show_catalog(self):
        """Hide the launch panel, then show (or reuse) the SuSu picker."""
        hub = getattr(self, 'hub', None)
        if hub is not None and hub.winfo_exists():
            hub.withdraw()
        if self.search_catalog() is not None:
            return
        # 空目录无法建 Picker：恢复原面板；面板也不在才退回原型规划器。
        # 这里绝不重新走 show_hub 的延迟导入，避免 ImportError 路径递归重试。
        if hub is not None and hub.winfo_exists():
            hub.deiconify()
            hub.lift()
            refresh = getattr(hub, 'refresh', None)
            if refresh is not None:
                refresh()
            return
        self.show_legacy()

    def show_hub(self):
        """Show the launch panel, lazily importing it so a missing module degrades.

        The panel imports are deliberately inside this method: ``app`` is
        imported by every test and by the module-level startup guard, so
        ``launch_hub`` must never be a module-level dependency. A real
        ``ImportError`` falls back to the picker and is recorded once; the
        ``_hub_unavailable`` flag then keeps every later close on the exit path.
        """
        if self.nav is not None:
            self.nav.close()
        # nav.close() 的回调会同步恢复 root（back() 走 deiconify / search_catalog），
        # 因此必须在它之后再隐藏 root，否则面板与原型规划器会同时可见。
        self.root.withdraw()
        home = getattr(self, 'home', None)
        if home is not None and home.winfo_exists():
            home.withdraw()
        hub = getattr(self, 'hub', None)
        if hub is not None and hub.winfo_exists():
            hub.deiconify()
            hub.lift()
            hub.refresh()
            buttons = getattr(hub, 'buttons', None)
            if isinstance(buttons, dict) and 'susu_planner' in buttons:
                buttons['susu_planner'].focus_set()
            return
        if getattr(self, '_hub_unavailable', False):
            # 已知导入失败：不再重试，直接留在可关闭的表面上。
            if self.search_catalog() is None:
                self.show_legacy()
            return
        try:
            from launch_hub import LaunchHub, hub_actions
            from tracking_diagnostics import DIAGNOSTIC_VERSION
        except ImportError as exc:
            self._hub_unavailable = True
            error_log.record_error('app.hub', exc)
            if self.search_catalog() is None:
                # 面板与 Picker 都不可用：恢复原型规划器，root 仍可关闭退出。
                self.show_legacy()
            return

        def state():
            route = getattr(self, 'route', None)
            name = route['name'] if route else ''
            return hub_actions(has_route=route is not None), name

        def import_route():
            if self.import_route(parent=self.hub):
                self.show_legacy()

        def settings():
            # configure() returns the dialog before the user dismisses it; the
            # hub and capture state are refreshed by that window's own Destroy
            # observer, never at open time.
            self.configure(parent=self.hub)

        callbacks = {
            'susu_planner': self.show_catalog,
            'legacy_planner': self.show_legacy,
            'settings': settings,
            'exit': self.close,
            'import_route': import_route,
            'export_route': lambda: self.export_route(self.route, self.hub),
            'import_exploration': lambda: self.import_exploration(parent=self.hub),
            'export_exploration': lambda: self.export_exploration(parent=self.hub),
        }
        self.hub = LaunchHub(self.root, callbacks, state, metrics=self.metrics,
                             version=DIAGNOSTIC_VERSION)
        self.hub.deiconify()
        self.hub.lift()

    def is_explored(self, area, point):
        return self.exploration.contains(area['id'], point['id'])

    def mark_explored(self, area, point, value):
        self.exploration.change(area['id'], point['id'], value)

    def mark_saved_route(self):
        if self.route is None:
            return
        from route_symbols import symbols_for
        area = self.area_by_id.get(self.route['map']['id'])
        symbols = symbols_for(self.route, area)
        entries = [symbols.get(p['id']) for p in self.route['points']]
        self.mark_route(area, self.route['name'], entries, self.root)

    def mark_saved_route_unexplored(self):
        if self.route is None:
            return
        from route_symbols import symbols_for
        area = self.area_by_id.get(self.route['map']['id'])
        symbols = getattr(self, 'route_symbols', None) or symbols_for(self.route, area)
        entries = [symbols.get(p['id']) for p in self.route['points']]
        self.unmark_route(self.route['map']['id'], self.route['name'], entries, self.root)

    def unmark_route(self, area_id, name, entries, parent):
        import sqlite3
        ids = [str(p['id']) for p in entries if p and p.get('type') != 'waypoint' and p.get('id') is not None]
        unique = set(ids)
        existing = sum(self.exploration.contains(area_id, key) for key in unique)
        summary = (f'将 {existing} 个资源点重置为未探索（清除所有来源的已探索标记），'
                   f'跳过 {len(entries)-len(ids)} 个自由或未匹配点，重复 {len(ids)-len(unique)} 个。')
        if not existing:
            messagebox.showinfo('整条路线标记未探索', summary, parent=parent)
            return 0
        if not messagebox.askyesno('整条路线标记未探索',
                                   f'将「{name}」中的资源标记为未探索？\n{summary}\n'
                                   '这是同一区域共享的探索状态，含同一点的其他路线也会更新；路线进度不变。',
                                   parent=parent):
            return 0
        try:
            removed = self.exploration.clear_many(area_id, unique)
        except (OSError, sqlite3.Error) as exc:
            error_log.show_error(parent, 'app.exploration', exc, title='探索标记保存失败')
            return 0
        if getattr(self, 'home', None) and self.home.winfo_exists():
            self.home.refresh_explored()
        self.draw()
        msg = f'已将 {removed} 个资源点重置为未探索'
        self.status.set(msg)
        return removed

    def mark_route(self, area, name, entries, parent):
        import sqlite3
        ids = [str(p['id']) for p in entries if p and p.get('type') != 'waypoint' and p.get('id') is not None]
        unique = set(ids)
        existing = sum(self.exploration.contains(area['id'], key) for key in unique)
        new = len(unique) - existing
        summary = f'新增 {new}，已有 {existing}，重复 {len(ids)-len(unique)}，跳过 {len(entries)-len(ids)} 个自由或未匹配点。'
        if not new:
            messagebox.showinfo('整条路线标记已探索', summary, parent=parent)
            return
        if not messagebox.askyesno('整条路线标记已探索', f'将「{name}」中的资源标为已探索？\n{summary}\n保留当前路线进度。', parent=parent):
            return
        try:
            added = self.exploration.mark_many(area['id'], unique)
        except (OSError, sqlite3.Error) as exc:
            error_log.show_error(parent, 'app.exploration', exc, title='探索标记保存失败')
            return
        if getattr(self, 'home', None) and self.home.winfo_exists():
            self.home.refresh_explored()
        self.draw()
        msg = f'已新增 {added} 个探索标记'
        self.status.set(msg)
        return msg

    def show_legacy(self):
        """Show the original planner; this wrapper is the hub's only hider."""
        hub = getattr(self, 'hub', None)
        if hub is not None and hub.winfo_exists():
            hub.withdraw()
        home = getattr(self, 'home', None)
        if home is not None and home.winfo_exists():self.home.withdraw()
        self.root.deiconify();self.root.lift()

    def close_planner(self, _event=None):
        """Window-close / Esc handler for the original planner: return to the panel.

        It delegates entirely to :meth:`show_hub`, which already hides ``root``
        after ``nav.close()``; withdrawing here too would hide it twice. The
        optional argument lets ``<Escape>`` bind this same handler, since Tk
        passes the event to every key binding. When the panel itself could not
        be imported there is no home to return to, so closing exits instead of
        leaving a planner window the user cannot dismiss.
        """
        if getattr(self, '_hub_unavailable', False):
            self.close()
            return
        self.show_hub()

    def _dialog_parent(self):
        """Return the visible surface dialogs should anchor to; never ``None``."""
        for name in ('hub', 'home'):
            window = getattr(self, name, None)
            if window is not None and window.winfo_exists() and window.winfo_viewable():
                return window
        if self.root.winfo_exists() and self.root.winfo_viewable():
            return self.root
        nav = getattr(self, 'nav', None)
        hud = getattr(nav, 'hud', None) if nav is not None else None
        if hud is not None and hud.winfo_exists() and hud.winfo_viewable():
            return hud
        return self.root

    def save_home_route(self,area,name,selected,mode=ROUTE_FOLLOWING):
        self.create_catalog_route(area,name,selected,mode)
        self.show_legacy()

    def _choose_live_target(self, parent):
        from window_picker import choose_target
        try:
            return choose_target(parent, self.settings.get('game_title'))
        except (OSError, ValueError) as exc:
            error_log.show_error(parent, 'app.select_target', exc, title='无法选择游戏窗口')
            return None

    def navigate_home(self,area,name,selected,mode=ROUTE_FOLLOWING):
        if self.nav is not None:
            return
        target = self._choose_live_target(self.home)
        if target is None:
            return
        initial_route = self.route
        initial_items = list(self.items)
        initial_settings = dict(self.settings)
        try:
            self.create_catalog_route(area,name,selected,mode)
            self.save_settings()
            self.navigate(return_home=True, target=target)
            if self.nav is not None:
                self.home.withdraw()
            if self.nav is None:
                self.search_catalog()
        finally:
            if self.nav is None:
                target.close()
                if self.route is not initial_route:
                    if self.route in self.items:
                        self.items.remove(self.route)
                    self.route = initial_route
                    self.items[:] = initial_items
                    self.settings.clear()
                    self.settings.update(initial_settings)
                    self.save_settings()

    def free_navigate_home(self, area):
        """Show only the area map and live position, without creating or changing routes."""
        if self.nav is not None:
            return
        parent = self.home if getattr(self, 'home', None) and self.home.winfo_exists() else self.root
        target = self._choose_live_target(parent)
        if target is None:
            return
        try:
            with Image.open(area['image']) as image:
                map_image = image.convert('RGB')
        except (OSError, ValueError, Image.DecompressionBombError) as exc:
            target.close()
            error_log.show_error(parent, 'app.free_navigation.map', exc, title='无法打开区域底图')
            return
        from overlay import Navigator, effective_capture_mode
        cfg = dict(self.settings)
        # A path saved by an older replay build is ignored, not forwarded.
        cfg.pop('video', None)
        initial_positions = {key: cfg.get(key) for key in ('geometry', 'stop_position')}
        cfg['_diagnostics_root'] = str(DIAGNOSTICS_DIR)
        cfg['susu_area'] = area
        cfg['route_symbols'] = {}
        cfg['capture_mode'] = effective_capture_mode(self.settings)
        # The transient route is never saved or selected; the picker keeps its draft.
        route = dict(id='free-navigation', name='自由导航',
                     map={key: area[key] for key in ('id', 'version', 'width', 'height')},
                     mode=ROUTE_FOLLOWING, points=[], progress=[])

        def back():
            self.nav = None
            self._persist_navigation_positions(cfg, initial_positions)
            if getattr(self, 'home', None) and self.home.winfo_exists():
                self.search_catalog()
            else:
                self.root.deiconify()

        try:
            self.nav = Navigator(self.root, route, map_image, self.lib.image_path, None, back, cfg,
                                 target=target, free=True)
        except TargetLost as exc:
            if isinstance(exc, ObserverFailed):
                error_log.show_details(parent, exc.details, title='无法开始自由导航',
                                       message='无法验证所选窗口；请重新选择游戏窗口。')
            else:
                messagebox.showinfo('无法开始自由导航', '所选游戏窗口已失效；请重新选择。', parent=parent)
            return
        except Exception as exc:
            error_log.show_error(parent, 'app.free_navigation.start', exc, title='无法开始自由导航')
            return
        finally:
            if self.nav is None:
                target.close()
        self.root.withdraw()
        if getattr(self, 'home', None) and self.home.winfo_exists():
            self.home.withdraw()

    @staticmethod
    def catalog_route(area,name,selected,mode=ROUTE_FOLLOWING):
        m={k:area[k] for k in ('id','version','width','height')}
        points=[]
        for entry in selected:
            p=point(entry['name'],'resource',(entry['x'],entry['y']),f"{entry['category']} · 素素地图 #{entry['id']}\n来源：https://lsxy.susudesu.com/ · CC BY-NC 4.0；游戏素材归原权利人。")
            if entry.get('type')=='waypoint':p.update(type='waypoint',note='自定义路径点')
            else:p['resource_id']=str(entry['id'])
            p.update(x=entry['x'], y=entry['y']);points.append(p)
        return dict(id=uuid4().hex,name=name,map=m,mode=mode,points=points,progress=[])

    def create_catalog_route(self,area,name,selected,mode=ROUTE_FOLLOWING):
        route = self.catalog_route(area, name, selected, mode)
        self.lib.save(route);self.items.append(route);self.select(len(self.items)-1)

    def new(self):
        from point_editor import ask_route_name

        name=ask_route_name(self.root)
        if name and name.strip():
            route=dict(id=uuid4().hex,name=name.strip(),map=self.map_info.copy(),mode=ROUTE_FOLLOWING,points=[],progress=[]);self.lib.save(route);self.items.append(route);self.select(len(self.items)-1);self.set_mode('resource')

    def edit(self):
        i=self.index()
        if i is None or self._progress_error():return
        def commit(p):self.route['points'][i]=p;self.save(i)
        edit_point(self.root,self.route['points'][i],self.lib,commit)

    def view(self):
        i=self.index()
        if i is None:return
        paths=[self.lib.image_path(v) for v in self.route['points'][i]['images']]
        if paths:preview(self.root,paths)
        else:self.status.set('此点尚未添加参考图。')

    def remove(self):
        i=self.index()
        if i is not None and self.permit_structure() and messagebox.askyesno('移除点位','从本路线移除所选点位？',parent=self.root):self.route['points'].pop(i);self.save(i)

    def list_drop(self,e):
        start=getattr(self,'list_drag',None);end=self.list.nearest(e.y)
        if start is not None and start!=end:self.shift(start,end)

    def shift(self,start,end):
        if self.route is None:
            return
        pts=self.route['points']
        if 0<=end<len(pts) and self.permit_structure():pts.insert(end,pts.pop(start));self.save(end)

    def reorder(self,delta):
        i=self.index()
        if i is not None:self.shift(i,i+delta)

    def sort(self):
        if not self.permit_structure() or not self.route['points']:return
        if self.start_xy is None:self.set_mode('start');self.status.set('先在地图上点出发位置，再点击最近邻排序。');return
        if messagebox.askyesno('重排路线','按距出发位置最近的点依次访问，替换当前顺序？',parent=self.root):self.route['points']=nearest(self.route['points'],self.start_xy);self.save(0)

    def progress(self, action):
        """Manual progress from the planner, outside a navigation session."""
        if feedback := self._progress_error():
            return feedback
        hist = self.route['progress']
        route_id = self.route['id']
        steps = self.planner_undo.get(route_id)
        if action == 'undo' and hist:
            if steps:
                index, change = steps[-1]
            elif route_id in self.ambiguous_progress or None in hist:
                feedback = '无法确定上次操作的点位；未撤销路线进度。'
                self.status.set(feedback)
                return feedback
            else:
                # With no in-memory provenance (e.g. after a restart), a dense
                # saved history has no indication of an earlier gap or action order.
                index, change = len(hist)-1, (None, False)
            success, feedback, _ = self.navigation_progress(action, index, change, planner=True)
            if success and steps:
                steps.pop()
                if not steps:
                    self.planner_undo.pop(route_id)
        elif action in ('done', 'skip'):
            index = next((i for i, value in enumerate(hist) if value is None), len(hist))
            if index >= len(self.route['points']):
                return
            success, feedback, change = self.navigation_progress(action, index, None, planner=True)
            if success:
                # Planner actions fill an empty slot, so at most one token per point.
                self.planner_undo.setdefault(route_id, []).append((index, change))
        else:
            return
        return feedback

    def navigation_progress(self, action, index, change, *, planner=False):
        """Apply an indexed manual change and return its undo token on success."""
        from contextlib import nullcontext
        import sqlite3
        from route_symbols import symbols_for

        if feedback := self._progress_error():
            return False, feedback, None
        history = self.route['progress']
        previous = history[index] if index < len(history) else None
        # An already confirmed point can be revisited after an automatic gap.
        # Skipping it again must not erase prior confirmation or its source.
        current = change[0] if action == 'undo' else 'done' if previous == 'done' else action
        p = self.route['points'][index]
        area = self.area_by_id.get(self.route['map']['id'])
        symbol = symbols_for(self.route, area).get(p['id']) if 'done' in (previous, current) else None
        source = self.route['id']+'/'+p['id']
        feedback = {'done': '已完成', 'skip': '已跳过', 'undo': '已撤销'}[action]
        if symbol and action == 'done':
            feedback += ' · 已探索'
        feedback += ' · ' + p['name']

        # Gaps represent the absence of manual action, not saved arrivals.
        updated = history.copy()
        updated.extend([None] * (index+1-len(updated)))
        updated[index] = current
        while updated and updated[-1] is None:
            updated.pop()
        saved = False
        had_mark = False
        source_changed = False
        try:
            transaction = nullcontext()
            if symbol and action == 'done':
                had_mark = self.exploration.contains_source(area['id'], symbol['id'], source)
                source_changed = not had_mark
                transaction = self.exploration.changing(area['id'], symbol['id'], True, source)
            elif symbol and action == 'undo' and previous == 'done' and change is not None and change[1] is not None:
                source_changed = True
                transaction = self.exploration.changing(area['id'], symbol['id'], change[1], source)
            with transaction:
                if updated != history:
                    self.lib.save(dict(self.route, progress=updated))
                    saved = True
        except (OSError, ValueError, sqlite3.Error) as exc:
            entry = error_log.record_error('app.progress', exc)
            feedback = '保存失败；可在本机错误日志中查看安全详情。'
            if saved:  # SQLite commit failed after the route file was replaced.
                try:
                    self.lib.save(self.route)
                except (OSError, ValueError, sqlite3.Error) as rollback_exc:
                    entry = error_log.record_error('app.progress.rollback', rollback_exc)
                    feedback = '路线进度与探索记录可能不一致；已暂停手动推进，请先备份并核对路线与探索库。'
                    self.progress_errors[self.route['id']] = feedback
            if planner:
                error_log.show_details(self.root, entry, message=feedback)
            elif self.nav is not None:
                self.nav.pending_error_details = entry
            self.status.set(feedback)
            return False, feedback, None
        route_id = self.route['id']
        if not planner and (saved or source_changed):
            if self.planner_undo.pop(route_id, None):
                self.ambiguous_progress.add(route_id)
        if not updated:
            self.ambiguous_progress.discard(route_id)
        elif None in history or None in updated:
            self.ambiguous_progress.add(route_id)
        if saved:
            self.route['progress'] = updated
            self.refresh(index if action == 'undo' else index+1)
        if symbol and getattr(self, 'home', None) and self.home.winfo_exists():
            self.home.refresh_explored()
        self.status.set(feedback)
        return True, feedback, (previous, had_mark if action == 'done' else None)

    def reset(self):
        if self._progress_error():
            return
        if messagebox.askyesno('重置路线进度', '清除这条路线的完成和跳过记录，下次导航从第 1 点开始。\n地图上的探索标记不会清除。确定重置？', parent=self.root):
            self.route['progress'] = []
            self.save(0)

    def export(self):
        if self.route is not None:
            self.export_route(self.route, self.root)

    def export_home_route(self, area, name, selected, mode=ROUTE_FOLLOWING):
        self.export_route(self.catalog_route(area, name, selected, mode), self.home)

    def export_route(self, route, parent):
        pts = route['points']
        n = sum(len(p['images']) for p in pts)
        summary = (f"{route['name']}\n{MODE_LABELS[route['mode']]}\n{len(pts)} 个有序点位，{n} 张关联参考图\n地图包 "
                   f"{route['map']['id']} @ {route['map']['version']}\n\n请检查附图内的个人信息，并确认具有分享权限。")
        if not messagebox.askokcancel('分享预览', summary, parent=parent):
            return
        path = filedialog.asksaveasfilename(parent=parent, defaultextension='.zip', filetypes=[('路线 ZIP','*.zip')])
        if not path:
            return
        try:
            self.lib.export_zip(route, path)
        except (OSError, ValueError) as exc:
            error_log.show_error(parent, 'app.export', exc, title='导出失败')
            return
        self.status.set('已导出路线 ZIP。')

    def import_home_route(self):
        if self.import_route(self.home):
            self.show_legacy()

    def import_route(self, parent=None):
        parent = self.root if parent is None else parent
        path = filedialog.askopenfilename(parent=parent, filetypes=[('路线 ZIP','*.zip')])
        if not path:
            return False
        try:
            summary = self.lib.preview_zip(path)
            if parent is not self.root:
                summary += '\n\n导入后将在原规划器显示新路线，当前首页草稿会保留。'
            if not messagebox.askokcancel('导入预览', summary, parent=parent):
                return False
            route = self.lib.import_zip(path)
        except (ValueError, OSError) as exc:
            error_log.show_error(parent, 'app.import', exc, title='导入失败',
                                 message='请检查 ZIP 是否完整，且与当前地图版本兼容。')
            return False
        self.items.append(route)
        self.select(len(self.items)-1)
        self.status.set('已导入独立路线，采集进度从零开始。')
        return True

    def _selection_key(self):
        """The active selection as the app actually stores it.

        Production has no ``self.active`` attribute: the in-memory choice is
        ``self.route`` and the persisted one is ``settings['active']``. Use the
        real pair so a settings dismissal can tell whether anything changed.
        """
        route = getattr(self, 'route', None)
        route_id = route.get('id') if isinstance(route, dict) else None
        settings = getattr(self, 'settings', None)
        active = settings.get('active') if isinstance(settings, dict) else None
        return route_id, active

    def configure(self, parent=None):
        """Open (or lift) the settings window and refresh only on its dismissal.

        ``settings_ui.configure`` returns the Toplevel while it is still open,
        so nothing here may refresh at open time. The refresh is driven by the
        returned window's real ``Destroy``: Tk delivers that event through every
        descendant's bindtags, hence the ``event.widget is win`` identity guard,
        and a repeated Settings click only lifts this window instead of binding
        a second observer.
        """
        from settings_ui import configure
        win = getattr(self, '_settings_window', None)
        if win is not None and win.winfo_exists():
            win.lift()
            return win
        nav = getattr(self, 'nav', None)
        diagnostic_session = getattr(nav, 'diagnostic_session', None)
        # The dialog stages and rolls back its fields in the first map;
        # runtime diagnostics are read from the separate fallback map.
        settings_for_ui = ChainMap(self.settings, {
            '_diagnostics_directory': str(DIAGNOSTICS_DIR),
            '_diagnostics_errors': diagnostic_session.errors if diagnostic_session else None,
            '_diagnostics_migration_failed': bool(getattr(self, 'diagnostics_migration', None)
                                                  and self.diagnostics_migration.failed),
            # Guided calibration reuses the same explicit window chooser;
            # private runtime hooks never reach settings.json.
            '_choose_target': getattr(self, '_choose_live_target', None),
        })
        before = self._selection_key()
        win = self._settings_window = configure(
            self.root if parent is None else parent, settings_for_ui, self.save_settings)
        dismissed = []

        def after_dismissal(event):
            # <Destroy> bubbles through the dialog's children too; only the
            # Toplevel's own destruction counts. The list also collapses a
            # duplicate delivery into a single refresh.
            if event.widget is not win or dismissed:
                return
            dismissed.append(True)
            if getattr(self, '_settings_window', None) is win:
                self._settings_window = None
            # The rare-kibo lock or a saved capture choice may have changed, and
            # the Susu picker reads the same state through its own callback.
            refresh_capture = getattr(self, '_refresh_capture_controls', None)
            if refresh_capture is not None:
                refresh_capture()
            hub = getattr(self, 'hub', None)
            if hub is not None and hub.winfo_exists():
                hub.refresh()
            if self._selection_key() != before:
                self.refresh()
        win.bind('<Destroy>', after_dismissal, add='+')
        return win

    def _persist_navigation_positions(self, settings, baseline=None):
        baseline = self.settings if baseline is None else baseline
        positions = {key: settings[key] for key in ('geometry', 'stop_position')
                     if key in settings and settings[key] != baseline.get(key)}
        if not positions:
            return False
        self.settings.update(positions)
        try:
            self.save_settings()
        except OSError as exc:
            error_log.record_error_async('app.settings', exc)
            return False
        return True

    def navigate(self, return_home=False, *, target=None, capture_mode=None):
        if self.nav is not None or self._progress_error():
            return
        from overlay import Navigator, effective_capture_mode
        if not self.route['points']:self.status.set('先添加至少一个点位。');return
        self._refresh_capture_button()
        area=self.area_by_id.get(self.route['map']['id'])
        if self.route['map'].get('image') or (area is None and self.route['map']['id']!=self.map_info['id']):
            messagebox.showinfo('导航区域','此自定义地图尚未校准。',parent=self.root);return
        cfg=dict(self.settings)
        # A path saved by an older replay build is ignored, not forwarded.
        cfg.pop('video', None)
        initial_positions = {key: cfg.get(key) for key in ('geometry', 'stop_position')}
        cfg['_diagnostics_root'] = str(DIAGNOSTICS_DIR)
        if area:
            cfg['susu_area']=area
            cfg['route_symbols']=self.route_symbols
        cfg['capture_mode'] = effective_capture_mode(
            {**self.settings, 'capture_mode': capture_mode or self.settings.get('capture_mode', FIXED)})
        if not area and not messagebox.askokcancel('确认游戏区域','请确认角色位于随附地图的沿岸试用区，游戏为 1920×1080 无边框。',parent=self.root):return
        if target is None:
            target = self._choose_live_target(self.root)
            if target is None:
                return
        def back():
            self.nav = None
            self._persist_navigation_positions(cfg, initial_positions)
            self.refresh()
            if self.route is not None:
                self.archive_button.state(['!disabled'])
            if return_home:self.search_catalog()
            else:self.root.deiconify()
        try:
            self.nav=Navigator(self.root,self.route,self.img,self.lib.image_path,None,back,cfg,
                               on_indexed_progress=self.navigation_progress, progress_error=self._progress_error,
                               target=target)
        except TargetLost as exc:
            if target is not None and not return_home:
                target.close()
            parent = self.home if return_home else self.root
            if isinstance(exc, ObserverFailed):
                error_log.show_details(parent, exc.details, title='无法开始导航',
                                       message='无法验证所选窗口；请重新选择游戏窗口。')
            else:
                messagebox.showinfo('无法开始导航', '所选游戏窗口已失效；请重新选择。', parent=parent)
            return
        except Exception as exc:
            if target is not None and not return_home:
                try:
                    target.close()
                except Exception as cleanup_exc:
                    error_log.record_error_async('navigation.cleanup', cleanup_exc)
            error_log.show_error(self.home if return_home else self.root, 'navigation.start', exc,
                                 title='无法开始导航')
            return
        self.archive_button.state(['disabled'])
        self.root.withdraw()

    def close(self):
        if self.nav:self.nav.close()
        self.root.destroy()


def main():
    import ctypes
    error_log.initialize(DATA)
    error_log.install_hooks()
    try: ctypes.windll.user32.SetProcessDpiAwarenessContext(ctypes.c_void_p(-4))
    except (AttributeError,OSError):pass  # optional compatibility step
    try:
        root = tk.Tk()
    except Exception as exc:
        error_log.record_error('startup.tk', exc)
        return 1

    def error_parent():
        planner_parent = getattr(planner, '_dialog_parent', None)
        if planner_parent is not None:
            return planner_parent()
        nav = getattr(planner, 'nav', None)
        for win in (getattr(nav, 'hud', None), getattr(planner, 'home', None), root):
            if win is not None and win.winfo_exists() and win.winfo_viewable():
                return win
        return root

    planner = None
    try:
        error_log.install_tk_hook(root, error_parent)
        root.withdraw()
        planner = App(root)
        planner.show_hub()
        # Import only the current mode's historical diagnostics. Never call
        # this during module import or redirect a failed write to AppData.
        # Migration is best-effort; failures remain visible through the local
        # diagnostics status and must not interrupt normal startup with a modal.
        if getattr(sys, 'frozen', False) or BASE.name.casefold() == 'loftr-runtime':
            planner.diagnostics_migration = import_legacy_sessions(DATA/'diagnostics', DIAGNOSTICS_DIR)
        root.mainloop()
    except Exception as exc:
        error_log.show_error(root, 'startup.app', exc, title='导航应用启动失败')
        try:
            root.destroy()
        except tk.TclError:
            pass
        return 1
    return 0

if __name__=='__main__':raise SystemExit(main())
