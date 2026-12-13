"""Headless fixture base and widget factories. Never creates a Tk interpreter."""
import _tkinter
import unicodedata
from contextlib import ExitStack
from dataclasses import replace
from unittest.mock import Mock, patch

import launch_hub
import susu_ui
from layout_metrics import metrics_for_screen

_ORIGINAL_CREATE = None
_UNSET = object()


def _forbidden_create(*args, **kwargs):
    raise AssertionError('these tests must never start a Tk interpreter')


def block_tk():
    """Install the hard ``_tkinter.create`` blocker. Idempotent.

    Called by ``setUpModule`` and also at test-module import time, so a module
    that imports its own Tk-using collaborators afterwards is still guarded
    before those imports run.
    """
    global _ORIGINAL_CREATE
    if _ORIGINAL_CREATE is None:
        _ORIGINAL_CREATE = _tkinter.create
    _tkinter.create = _forbidden_create


def setUpModule():
    block_tk()


def tearDownModule():
    if _ORIGINAL_CREATE is not None:
        _tkinter.create = _ORIGINAL_CREATE


class Widget(Mock):
    """记录真实构造器的控件种类、父控件与选项。

    只用于断言 `options`/`grid`/`grid_configure`/`grid_remove` 等调用；
    **不实现** `winfo_manager()`——假控件没有真实几何管理器，据此断言会恒真/恒假。
    """

    def __init__(self, kind=None, parent=None, **options):
        super().__init__()
        self.kind, self.master, self.options = kind, parent, options
        self.winfo_children = lambda: []          # 工厂会在 Native.__init__ 里覆盖

    @property
    def children(self):
        """Tk 语义 `{控件名: 子控件}`，按 `master` 关系现算。

        不能留成 Mock 的自动属性：`x in frame.children` 会对 Mock 迭代并抛 TypeError。
        """
        return {str(id(w)): w for w in self.winfo_children()}

    def _get_child_mock(self, **kwargs):
        return Mock(**kwargs)


#: Device pixels per character cell. A CJK glyph occupies two cells, so a
#: ten-character CJK label is twenty cells. Tests derive expectations from
#: `requested_cells` and this constant, so the numbers are written once.
CELL_PX = 10


def _glyph_cells(text) -> int:
    """Cells the given text needs when drawn with a CJK-capable UI font."""
    return sum(2 if unicodedata.east_asian_width(char) in ('W', 'F', 'A') else 1
               for char in str(text))


def requested_cells(widget) -> int:
    """Cells a native text widget would ask for, from its current options.

    Mirrors Tk: ``-width`` is expressed in font cells and ``0`` means "ask for
    exactly the natural text width". ``-text`` wins over ``-textvariable``.
    """
    text = widget.options.get('text')
    if text is None:
        text = str(widget.options.get('textvariable') or '')
    declared = widget.options.get('width')
    natural = _glyph_cells(text)
    return int(declared) if declared else natural


def requested_width(widget) -> int:
    """Natural *or* declared label width in real pixels, for clipping checks."""
    return requested_cells(widget) * CELL_PX


class RecordingWidget(Widget):
    """Widget whose `configure` keeps `options` current instead of going stale.

    按钮与标签的文本会随状态/主题变化；用 `options` 快照而不是 Mock 调用记录，
    才能断言「下排第 2 项仍然是逐字标签」「页脚仍然是注入版本」。其余几何方法
    `grid`/`grid_configure`/`state`/`focus_set` 仍是 Mock，可断言调用。

    ``winfo_reqwidth`` 是**确定值**而不是 Mock：它按当前 ``text``/``width`` 算出
    一个可测量的请求宽度，字形宽度来自 `_glyph_cells`，因此数字断言不会与
    被测控件自证。
    """

    def __init__(self, kind=None, parent=None, **options):
        super().__init__(kind, parent, **options)
        self.configure_calls = []

    def configure(self, **options):
        self.options.update(options)
        self.configure_calls.append(options)
        return None

    def cget(self, key):
        return self.options.get(key)

    def winfo_reqwidth(self):
        return requested_width(self)


class FakeVar:
    """有真实存取的 StringVar/BooleanVar 替身；Mock 的 get() 恒返回 Mock，断言会假阳性。

    `trace_add` 必须存在：设置页/主题代码会用它登记变更回调。这里只记录
    `(trace_id, mode, callback)` 并返回 id，不真正回调，避免测试依赖 Tk 的
    事件时序；`get()`/`set()` 仍是真实存取，断言不会同义反复。
    """

    _trace_seq = 0

    def __init__(self, value=None, **_options):
        self._value = value
        self.traces = []          # [(trace_id, mode, callback)]，测试可直接读取

    def get(self):
        return self._value

    def set(self, value):
        self._value = value

    def trace_add(self, mode, callback):
        FakeVar._trace_seq += 1
        trace_id = 'trace%d' % FakeVar._trace_seq
        self.traces.append((trace_id, mode, callback))
        return trace_id

    def trace_remove(self, mode, trace_id):
        self.traces = [item for item in self.traces if item[0] != trace_id]


class HeadlessCase:
    """全部假控件用例的 Base：ExitStack、控件注册表、glass 与 theme manager。"""

    def setUp(self):
        self.stack = ExitStack()
        self.addCleanup(self.stack.close)
        self.widgets = []
        self.paints = {}
        self.theme_callbacks = []
        self.glass = Mock()
        self.glass.add.side_effect = (
            lambda widget, kind='panel': self.paints.__setitem__(widget, kind))
        self.manager = Mock()
        self.manager.home_notebook_style.return_value = 'Home.TNotebook'
        self.manager.bind.side_effect = (
            lambda widget, callback: self.theme_callbacks.append((widget, callback)))

    def theme_callback_for(self, widget):
        """按 widget 匹配主题回调：`bind` 会为多个控件登记，按下标取会串号。"""
        for bound, callback in self.theme_callbacks:
            if bound is widget:
                return callback
        raise AssertionError('no theme callback bound to %r' % (widget,))

    def glass_factory(self, module):
        """Replace ``module.HomeGlass`` and record how it was constructed.

        Returns the constructor mock: production modules must never carry a
        test-only registry, so the recorder lives here. Every call still
        returns ``self.glass``, exactly like ``return_value=self.glass``.
        """
        self.glass_constructor = Mock(return_value=self.glass)
        self.stack.enter_context(
            patch.object(module, 'HomeGlass', self.glass_constructor))
        return self.glass_constructor

    def factories(self, module, names, *, base=Widget):
        widgets = self.widgets

        def factory(kind):
            class Native(base):
                def __init__(self, parent=None, **options):
                    super().__init__(kind, parent, **options)
                    self.winfo_children = lambda: [w for w in widgets if w.master is self]
                    if kind == 'Canvas':
                        self.find_withtag.return_value = ()
                    widgets.append(self)
            return Native

        for name in names.split():
            self.stack.enter_context(patch.object(module, name, factory(name)))


class HubCase(HeadlessCase):
    """`launch_hub.LaunchHub` 的假控件工厂：不建 Tk，Toplevel 只留调用记录。

    真实 `tk.Toplevel` 的方法全部 patch 成 `return_value=None`，因此
    `Toplevel.rowconfigure`/`columnconfigure` 等仍可被断言「从未调用」——
    假控件工厂不补这些方法，面板误调 Toplevel 会立刻留痕。
    """

    def setUp(self):
        super().setUp()
        self.state = {'has_route': True, 'route_name': '山谷采集练习'}
        self.calls = []
        self.failing = set()

    #: Screen heights (logical px) that make the hub's own 980x560 placement land
    #: under / at the shared 620 px height guard. `_place()` derives the flag with
    #: the shared `height_guard_for` for its own window height, so a guard state is
    #: chosen by the screen, not by the planner metrics field.
    GUARDED_SCREEN_HEIGHT = 1073      # 0.55 * 1073 -> 590 logical px, < 620
    UNGUARDED_SCREEN_HEIGHT = 1273    # 0.55 * 1273 -> 700 logical px, >= 620

    def build_hub(self, *, has_route=True, route_name=None, compact=False,
                  height_guard=None, failing=(), version='1.0.0',
                  screen=(1920, 1080), scale=1.0, button_base=None,
                  planner_height_guard=None):
        """构造假控件面板；档位与 DPI 由参数注入，不建 Tk。

        `height_guard=True/False` 只改屏幕高度：面板的 `_place()` 用共享纯函数
        `height_guard_for` 按自己 980x560 放置后的高度重算并替换 metrics 的
        `height_guard`，面板随后只读该字段（不读 planner metrics 的原值——那正是
        被审查指出的串档）。`None` 表示按给定 screen 原样。

        `planner_height_guard` 只写进注入的 metrics 字段，用来证明面板**不**读它；
        `button_base` 换成自定义按钮替身（例如让 `width` 抛 `TclError`）。

        `compact=True` 必须给出**真正**的 compact 面板：LaunchHub 现在按自己的
        放置宽度判定档位，只改注入的 planner `metrics.breakpoint` 不再能造出
        compact（1920x1080 上面板放到 1056 宽 → regular）。因此这里把屏幕宽度
        换成 1280，面板放置宽度 980 < 1000 → 真实 compact；屏幕高度保持不变，
        `height_guard` 仍由各自的用例按屏幕高度控制。
        """
        self.state['has_route'] = has_route
        if route_name is not None:
            self.state['route_name'] = route_name
        self.failing = set(failing)
        if compact:
            # 980 逻辑宽 = compact 的真档位；planner 判定（1920 屏 → regular）
            # 与面板自己的判定不再混为一谈。
            screen = (1280, screen[1])
        if height_guard is not None:
            logical = (self.GUARDED_SCREEN_HEIGHT if height_guard
                       else self.UNGUARDED_SCREEN_HEIGHT)
            screen = (screen[0], round(logical * scale))
        # 面板按钮/标签的文本会随状态变化，用 RecordingWidget 让 options 保持最新，
        # 才能断言「逐字标签」「页脚只有注入版本」；几何方法仍是 Mock。
        self.factories(launch_hub.ttk, 'Frame Label Button',
                       base=button_base or RecordingWidget)
        for name in ('__init__', 'title', 'protocol', 'bind', 'geometry', 'minsize',
                     'configure', 'deiconify', 'lift', 'winfo_exists',
                     'winfo_viewable', 'destroy', 'rowconfigure', 'columnconfigure',
                     'grid_rowconfigure', 'grid_columnconfigure'):
            self.stack.enter_context(
                patch.object(launch_hub.tk.Toplevel, name, return_value=None))
        self.stack.enter_context(
            patch.object(launch_hub.tk.Toplevel, 'winfo_screenwidth', return_value=screen[0]))
        self.stack.enter_context(
            patch.object(launch_hub.tk.Toplevel, 'winfo_screenheight', return_value=screen[1]))
        self.stack.enter_context(
            patch.object(launch_hub.tk.Toplevel, 'winfo_fpixels', return_value=96))
        self.glass_factory(launch_hub)
        self.stack.enter_context(
            patch.object(launch_hub, 'theme_manager', return_value=self.manager))
        metrics = metrics_for_screen(*screen, scale=scale)
        if compact:
            metrics = replace(metrics, breakpoint='compact')
        if planner_height_guard is not None:
            metrics = replace(metrics, height_guard=planner_height_guard)
        callbacks = {action.id: self._callback(action.id)
                     for action in launch_hub.HUB_ACTIONS}
        hub = launch_hub.LaunchHub(Mock(), callbacks, self._state,
                                   metrics=metrics, version=version)
        self.hub = hub
        return hub, self.calls

    def _state(self):
        return (launch_hub.hub_actions(has_route=self.state['has_route']),
                self.state['route_name'])

    def _callback(self, action_id):
        def run():
            if action_id in self.failing:
                raise RuntimeError(f'{action_id} failed')
            self.calls.append(action_id)
        return run


class FakePicker:
    """`susu_ui.choose_points` 的替身：记录构造关键字与关闭回调，不建 Tk 控件。

    `on_home` 的缺省回退与生产 `_Picker.__init__` 一致（`on_home=None` → `on_exit`），
    因此 `search_catalog()` 是否真的传了 `on_home=self.show_hub` 可直接断言。
    """

    def __init__(self, **options):
        self.options = options
        self.on_exit = options.get('on_exit')
        self.on_home = self.on_exit if options.get('on_home') is None else options['on_home']
        self.withdraw = Mock()
        self.deiconify = Mock()
        self.lift = Mock()
        self.destroy = Mock()

    def winfo_exists(self):
        return True


class AppCase(HeadlessCase):
    """`test_launch_hub.py` / `test_planner_reflow.py` 的 App 替身。

    `hub` / `home` 用哨兵 `_UNSET` 区分「调用方没传」与「显式传 None」：

    - 未传 `home` → 便利构造的 `Mock()`（多数表面用例需要一个可见 Picker）；
    - 显式 `home=None` → 真的是 `None`（ImportError 降级后从未建面板、Picker 已销毁）。

    若默认值写成 `home=None` 再 `home if home is not None else Mock()`，
    `make_app(hub=None, home=None)` 会把 home 换成 Mock，于是「缺失表面回退 root」
    的用例实际测的是可见 Mock，分支没被覆盖。
    """

    def make_app(self, *, hub=_UNSET, home=_UNSET, nav=None, root=None):
        import app

        planner = app.App.__new__(app.App)
        planner.root = root if root is not None else Mock()
        planner.root.winfo_exists.return_value = True
        planner.root.winfo_viewable.return_value = True
        planner.hub = None if hub is _UNSET else hub
        planner.home = Mock() if home is _UNSET else home
        planner.nav = nav
        planner.active = None
        planner.settings = {}
        planner.catalog = []          # search_catalog() 真实方法读它；空目录足够
        planner.metrics = Mock(window=(1160, 750), minimum=(860, 580), sidebar=315,
                               breakpoint='regular', scale=1.0, hub_columns=4,
                               content_max=1120, height_guard=False)
        return planner

    def screen_root(self, *, screen=(1920, 1080), fpixels=96):
        """带数值屏幕尺寸/DPI 的 root 替身。

        `App.__init__` 会做 `screen_width, screen_height = root.winfo_screenwidth(), ...`
        并把它们送进 `resolve_saved_geometry` 的算术；裸 `Mock()` 在这里返回 Mock，
        于是 `width - 64` 抛 `TypeError: unsupported operand type(s) for -: 'Mock' and 'int'`。
        默认给 1920x1080@96（即 scale=1.0），Task 4 的真实 `App.__init__` 用例可直接用。
        """
        root = Mock()
        root.winfo_screenwidth.return_value = screen[0]
        root.winfo_screenheight.return_value = screen[1]
        root.winfo_fpixels.return_value = fpixels
        root.winfo_exists.return_value = True
        root.winfo_viewable.return_value = True
        return root

    def init_app(self, *, root=None):
        """真实 `App.__init__` 的注册路径；只替换 build/select、磁盘与外部协作者。

        这条工厂让 `app.py:110` 的 `root.protocol(...)` 真正执行，用于验收「窗口关闭
        绑定回面板方法」；不创建 Tk、不读写用户数据。若实现把绑定挪进 `build()`，
        本工厂（patch 了 build）不再覆盖，Task 4 必须改用 `LegacyCase.build_planner`
        的补丁集跑真实 build()。
        """
        import tempfile
        from pathlib import Path

        import app
        import exploration
        import susu_data

        root = root if root is not None else self.screen_root()
        tempdir = tempfile.TemporaryDirectory()
        self.addCleanup(tempdir.cleanup)
        data = Path(tempdir.name)
        lib = Mock(archived_routes=data / 'archived.json')
        lib.all.return_value = [{'id': 'route-1', 'name': '示例', 'progress': [], 'points': []}]
        self.stack.enter_context(patch.object(app.App, 'build'))
        self.stack.enter_context(patch.object(app.App, 'select'))
        self.stack.enter_context(patch.object(app, 'Image'))
        self.stack.enter_context(patch.object(app, 'Library', return_value=lib))
        self.stack.enter_context(patch.object(app, 'theme_manager', return_value=self.manager))
        self.stack.enter_context(patch.object(app, 'DATA', data))
        self.stack.enter_context(patch.object(app.tk, 'StringVar', FakeVar))
        self.stack.enter_context(patch.object(app.tk, 'BooleanVar', FakeVar))
        self.stack.enter_context(patch.object(exploration, 'Exploration'))
        self.stack.enter_context(patch.object(susu_data, 'areas', return_value=[]))
        return app.App(root)

    def fake_picker(self):
        """把 `susu_ui.choose_points` 换成返回 `FakePicker` 的工厂，返回已建列表。"""
        created = []

        def choose_points(*args, **kwargs):
            created.append(FakePicker(**kwargs))
            return created[-1]

        self.stack.enter_context(patch.object(susu_ui, 'choose_points', choose_points))
        return created

    def fake_launch_hub(self):
        """截获 `show_hub()` 的延迟导入：返回构造 `LaunchHub` 的那个假类。"""
        factory = Mock()
        self.stack.enter_context(
            patch.dict('sys.modules', {'launch_hub': Mock(LaunchHub=factory)}))
        return factory


class LegacyCase(HeadlessCase):
    """`test_planner_reflow.py` 的原规划器工厂：属性替身与真实 `App.build()`。

    `legacy()` 只给属性，**不执行** `build()`；`build_planner()` 跑真实
    `App.build()`，只替换控件构造器与外部协作者，因此不会创建 Tk 解释器。
    """

    def legacy(self):
        """纯属性替身：只提供重排读写的属性，不建控件、不读磁盘。

        `metrics` 用可变替身而不是 `LayoutMetrics`：夹紧用例要改 `sidebar`，
        frozen dataclass 会 `FrozenInstanceError`。
        """
        import app

        planner = app.App.__new__(app.App)
        planner.main = Mock()
        planner.header_actions_frame = Mock()
        planner._header_actions = [Mock() for _ in range(4)]
        planner.status_label = Mock()
        planner.route = {'id': 'route-1', 'progress': [], 'points': []}
        planner.mode = 'browse'
        planner.zoom = 1.0
        planner.pan = [0, 0]
        planner.metrics = Mock(window=(1160, 750), minimum=(860, 580), sidebar=315,
                               breakpoint='regular', scale=1.0, hub_columns=4,
                               content_max=1120, height_guard=False)
        return planner

    def build_planner(self, *, metrics=None, width=1160):
        """跑真实 `App.build()`：只替换控件构造器与外部协作者。

        `width` 是 `root.winfo_width()` 的读数：`build()` 必须用它判定初始档位
        并重排一次，窗口第一次跨档位拖动之前就已按当前宽度排好。

        被替换的协作者（与 `build()` 的实现一一对应）：

        - `app.tk`：`Frame Label Canvas Listbox` → `Widget` 型厂；`StringVar`/
          `BooleanVar` → `FakeVar`（真实存取，不是 Mock 自证）。
        - `app.ttk`：`Frame Label Combobox Panedwindow Button Checkbutton` → `Widget` 型厂。
        - `app.RouteModeControl` 与 `susu_ui.RouteModeControl` → `Mock`。
        - `app.HomeGlass` → `self.glass`；`app.theme_manager` → `self.manager`。
        - `app.planner_surface` → `Mock`：`build()` 里的 `surface = partial(planner_surface,
          glass)` 在执行期才读模块级名字，所以补丁生效；`surface(parent)` 返回 `Mock`，
          两个建行 helper 的 `pack`/`grid` 只记录在 Mock 上，不会画真实玻璃面板。
        - `app.Image` → `Mock`：不读磁盘底图（`App.build()` 不得 `Image.open`）。

        `build()` 内新增的控件种类必须补进上面的工厂清单，否则会落到真实 `tkinter`。
        """
        import app

        self.factories(app.tk, 'Frame Label Canvas Listbox')
        self.factories(app.ttk, 'Frame Label Combobox Panedwindow Button Checkbutton')
        self.stack.enter_context(patch.object(app.tk, 'StringVar', FakeVar))
        self.stack.enter_context(patch.object(app.tk, 'BooleanVar', FakeVar))
        self.stack.enter_context(patch.object(app, 'RouteModeControl'))
        self.stack.enter_context(patch.object(susu_ui, 'RouteModeControl'))
        self.glass_factory(app)
        self.stack.enter_context(patch.object(app, 'theme_manager', return_value=self.manager))
        self.stack.enter_context(patch.object(app, 'planner_surface'))
        self.stack.enter_context(patch.object(app, 'Image'))
        planner = app.App.__new__(app.App)
        planner.root = Mock()
        planner.root.winfo_width.return_value = width
        planner.root.after.return_value = 'reflow-job'
        planner.filter = FakeVar('全部点位')
        planner.subtitle = FakeVar('')
        planner.status = FakeVar('')
        planner.navigate = Mock()
        planner.settings = {'capture_mode': 'fixed', 'rare_kibo_enabled': False}
        planner.metrics = (metrics if metrics is not None
                           else metrics_for_screen(1920, 1080))
        planner.build()
        return planner


class PickerCase(HeadlessCase):
    """`test_capture_toggle_ui.py` / `test_launch_hub.py` / `test_planner_reflow.py` 的 Picker 工厂。"""

    def build_picker(self, *, capture=None, on_capture_toggle=None, on_home=None,
                     screen=(1920, 1080), width=None):
        self.factories(susu_ui.tk, 'Canvas Listbox')
        self.factories(susu_ui.ttk,
                       'Frame Label Combobox Button Notebook Entry Scrollbar Checkbutton')
        self.stack.enter_context(patch.object(susu_ui.tk, 'StringVar', FakeVar))
        self.stack.enter_context(patch.object(susu_ui.tk, 'BooleanVar', FakeVar))
        for name in ('__init__', 'configure', 'title', 'protocol', 'bind',
                     'geometry', 'minsize', 'deiconify', 'winfo_exists',
                     'winfo_viewable', 'destroy'):
            self.stack.enter_context(
                patch.object(susu_ui.tk.Toplevel, name, return_value=None))
        self.stack.enter_context(
            patch.object(susu_ui.tk.Toplevel, 'winfo_screenwidth', return_value=screen[0]))
        self.stack.enter_context(
            patch.object(susu_ui.tk.Toplevel, 'winfo_screenheight', return_value=screen[1]))
        self.stack.enter_context(
            patch.object(susu_ui.tk.Toplevel, 'winfo_fpixels', return_value=96))
        self.stack.enter_context(patch.object(susu_ui, 'RouteModeControl'))
        self.stack.enter_context(patch.object(susu_ui, 'MarkerRenderer'))
        self.stack.enter_context(patch.object(susu_ui._Picker, '_switch'))
        self.glass_factory(susu_ui)
        self.stack.enter_context(
            patch.object(susu_ui, 'theme_manager', return_value=self.manager))
        area = {'id': 'area-1', 'name': '区域一', 'version': '1', 'width': 100,
                'height': 50, 'image': 'map.png', 'points': []}
        kwargs = dict(on_navigate=Mock(), on_legacy=Mock(), on_exit=Mock(),
                      is_explored=lambda a, p: False, on_explored=Mock(),
                      on_mark_route=Mock(), on_unmark_route=Mock(),
                      on_import=Mock(), on_export=Mock(), on_settings=Mock(),
                      include_mode=True, on_free_navigate=Mock())
        # Task 2 先于 Task 4/6 落地：只在真正传入时才加这些关键字，
        # 否则 choose_points 在参数引入之前会因未知参数而失败。
        if on_home is not None:
            kwargs['on_home'] = on_home
        if capture is not None:
            kwargs['capture'] = capture
        if on_capture_toggle is not None:
            kwargs['on_capture_toggle'] = on_capture_toggle
        picker = susu_ui.choose_points(Mock(), [area], Mock(), **kwargs)
        if width is not None:
            picker.winfo_width = Mock(return_value=width)
        return picker
