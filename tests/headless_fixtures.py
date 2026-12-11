"""Headless fixture base and widget factories. Never creates a Tk interpreter."""
import _tkinter
from contextlib import ExitStack
from unittest.mock import Mock, patch

import susu_ui

_ORIGINAL_CREATE = None


def _forbidden_create(*args, **kwargs):
    raise AssertionError('these tests must never start a Tk interpreter')


def setUpModule():
    global _ORIGINAL_CREATE
    _ORIGINAL_CREATE = _tkinter.create
    _tkinter.create = _forbidden_create


def tearDownModule():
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

    def factories(self, module, names):
        widgets = self.widgets

        def factory(kind):
            class Native(Widget):
                def __init__(self, parent=None, **options):
                    super().__init__(kind, parent, **options)
                    self.winfo_children = lambda: [w for w in widgets if w.master is self]
                    if kind == 'Canvas':
                        self.find_withtag.return_value = ()
                    widgets.append(self)
            return Native

        for name in names.split():
            self.stack.enter_context(patch.object(module, name, factory(name)))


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
        self.stack.enter_context(patch.object(susu_ui, 'HomeGlass', return_value=self.glass))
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
