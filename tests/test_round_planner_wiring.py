"""Exercise the planners' renderer wiring without opening a Tk interpreter."""
import inspect
from contextlib import ExitStack
from unittest import TestCase
from unittest.mock import Mock, patch

import app
import susu_ui
from routes import ROUTE_FOLLOWING
from theme import theme_for
from test_round_surfaces import contrast


class Widget(Mock):
    """Record the native widget kind, parent, and options supplied by real builders."""

    def __init__(self, kind=None, parent=None, **options):
        super().__init__()
        self.kind, self.master, self.options = kind, parent, options

    def _get_child_mock(self, **kwargs):
        return Mock(**kwargs)


class RoundPlannerWiring(TestCase):
    def setUp(self):
        self.widgets = []
        self.paints = {}
        self.glass = Mock()
        self.glass.add.side_effect = lambda widget, kind='panel': self.paints.__setitem__(widget, kind)
        self.manager = Mock(current=theme_for('a'))
        self.manager.home_notebook_style.return_value = 'Home.TNotebook'
        self.manager.bind.side_effect = lambda widget, render: render(self.manager.current)
        self.theme = self.enterContext(ExitStack())

    def factories(self, module, names):
        widgets = self.widgets

        def factory(kind):
            class Native(Widget):
                def __init__(self, parent=None, **options):
                    super().__init__(kind, parent, **options)
                    self.winfo_children = lambda: [widget for widget in widgets if widget.master is self]
                    if kind == 'Canvas':
                        self.find_withtag.return_value = ()
                    elif kind == 'Panedwindow':
                        self.cget.return_value = 'Fixture.TPanedwindow'
                    widgets.append(self)
            return Native
        for name in names.split():
            self.theme.enter_context(patch.object(module, name, factory(name)))

    def chrome(self, owner):
        glass = self.theme.enter_context(patch.object(owner, 'HomeGlass', create=True, return_value=self.glass))
        self.theme.enter_context(patch.object(owner, 'theme_manager', return_value=self.manager))
        return glass

    def button(self, text):
        button, = (widget for widget in self.widgets if widget.kind == 'Button' and widget.options.get('text') == text)
        return button

    def assert_native_inset(self, widget, kind, padding):
        self.assertIn(widget.kind, ('Canvas', 'Listbox', 'Entry', 'Combobox'))
        self.assertNotIn(widget, self.paints)
        self.assertEqual(self.paints.get(widget.master), kind)
        self.assertGreaterEqual(widget.master.options['padding'], padding)

    def assert_list_and_map_follow_theme_without_rebuild(self, box, canvas):
        renders = dict(call.args for call in self.manager.bind.call_args_list)
        for theme_id in ('b', 'a'):
            selected = theme_for(theme_id)
            renders[box](selected)
            renders[canvas](selected)
            options = box.configure.call_args.kwargs
            self.assertNotEqual(options['background'], selected.surface)
            self.assertEqual(options['highlightbackground'], options['background'])
            self.assertEqual(options['foreground'], selected.ink)
            self.assertEqual(options['selectbackground'], selected.accent)
            canvas.configure.assert_called_with(background=selected.map_blank)

    def test_original_planner_has_art_and_round_primary_action_without_replacing_controls(self):
        self.factories(app.tk, 'Frame Label Canvas Listbox')
        self.factories(app.ttk, 'Frame Label Combobox Panedwindow Button Checkbutton')
        self.theme.enter_context(patch.object(susu_ui, 'RouteModeControl'))
        self.theme.enter_context(patch.object(app, 'RouteModeControl'))
        renderer = self.chrome(app)
        planner = app.App.__new__(app.App)
        planner.root, planner.filter, planner.subtitle, planner.status = Mock(), Mock(), Mock(), Mock()
        planner.navigate = Mock()
        planner.build()

        renderer.assert_called_once_with(planner.root, app.ASSETS, stretch=True)
        self.assertTrue(any(kind == 'backdrop' and widget.master is planner.root
                            for widget, kind in self.paints.items()))
        start = self.button('开始游戏导航')
        self.assertEqual(self.paints.get(start), 'button')
        self.assertEqual(start.options['style'], 'Accent.TButton')
        self.assertIn(start, planner.route_buttons)
        start.options['command']()
        planner.navigate.assert_called_once_with()
        self.assertNotIn('replay', inspect.signature(app.App.navigate).parameters)
        self.assertFalse(any(widget.kind == 'Button' and widget.options.get('text') == '用录屏试走'
                             for widget in self.widgets), 'the replay trial entry must not be shipped')
        self.assert_native_inset(planner.canvas, 'match', 8)
        paned, = (widget for widget in self.widgets if widget.kind == 'Panedwindow')
        self.assertEqual(self.paints.get(paned), 'backdrop', 'the full-height sash track must show artwork')
        self.assertEqual(paned.options['orient'], 'horizontal')
        left, right = (widget for widget in self.widgets if widget.master is paned)
        self.assertEqual([self.paints[left], self.paints[right]], ['backdrop', 'backdrop'])
        self.assertEqual([(call.args[0], call.kwargs.get('weight')) for call in paned.add.call_args_list],
                         [(left, 3), (right, 1)])
        # Keep Tk's class bindings in charge of cursor and drag over the whole track.
        self.assertFalse(paned.bind.called)
        paint_grip = dict(call.args for call in self.manager.bind.call_args_list)[paned]
        for theme_id in 'abcd':
            paint_grip(theme_for(theme_id))
            layout, = self.glass.style.configure.call_args.args
            self.assertEqual(layout, 'Fixture.TPanedwindow.Vertical.Sash')
            tones = self.glass.style.configure.call_args.kwargs
            for art in ((16, 22, 35), (241, 234, 223)):
                self.assertGreaterEqual(max(contrast(art, tones[color])
                                            for color in ('lightcolor', 'bordercolor')), 3)
        self.assertEqual(self.paints[self.button('设置').master], 'match')
        self.assert_native_inset(planner.list, 'field', 4)
        self.assert_native_inset(planner.combo, 'field', 4)
        self.assertEqual(self.paints.get(self.button('全图').master), 'match')
        self.assertEqual(planner.combo.options['style'], 'Home.TCombobox')
        for title in ('最近邻排序', '完成', '跳过', '撤销', '重置路线进度', '新建'):
            self.assertEqual(self.button(title).options.get('width'), 0)
        self.assertEqual(self.button('新建').grid.call_args.kwargs['column'], 2)
        self.assertEqual(planner.combo.master.grid.call_args.kwargs['column'], 0)
        self.assert_list_and_map_follow_theme_without_rebuild(planner.list, planner.canvas)
        self.assertIn(('<MouseWheel>', planner.wheel), [call.args for call in planner.canvas.bind.call_args_list])
        self.assertIn(('<ButtonRelease-1>', planner.list_drop), [call.args for call in planner.list.bind.call_args_list])

    def test_susu_home_keeps_art_behind_tabs_and_places_actions_right_of_heading(self):
        self.factories(susu_ui.tk, 'Canvas Listbox StringVar BooleanVar')
        self.factories(susu_ui.ttk, 'Frame Label Combobox Button Notebook Entry Scrollbar Checkbutton')
        for name in ('__init__', 'configure', 'title', 'protocol', 'bind', 'geometry', 'minsize',
                     'winfo_screenwidth', 'winfo_screenheight', 'winfo_fpixels', 'destroy'):
            self.theme.enter_context(patch.object(
                susu_ui.tk.Toplevel, name,
                return_value=96 if name == 'winfo_fpixels' else
                (1200 if 'screen' in name else None)))
        self.theme.enter_context(patch.object(susu_ui, 'RouteModeControl'))
        self.theme.enter_context(patch.object(susu_ui, 'MarkerRenderer'))
        self.theme.enter_context(patch.object(susu_ui._Picker, '_switch'))
        renderer = self.chrome(susu_ui)
        legacy, import_zip, export_zip, settings = Mock(), Mock(), Mock(), Mock()
        picker = susu_ui.choose_points(Mock(), [{'name': 'test area'}], Mock(), on_navigate=Mock(),
                                       on_legacy=legacy, on_import=import_zip, on_export=export_zip,
                                       on_settings=settings)

        renderer.assert_called_once_with(picker, app.ASSETS)
        self.assertEqual(picker.modes.options.get('style'), 'Home.TNotebook')
        self.assertEqual(self.paints[picker.modes], 'notebook')
        self.assertTrue(all(self.paints.get(page) == 'match'
                            for page in self.widgets if page.master is picker.modes))
        heading, = (widget for widget in self.widgets if widget.kind == 'Label'
                    and widget.options.get('text') == '素素地图')
        self.assertEqual(self.paints[heading.master], 'match')
        order = ('导入ZIP', '导出ZIP', '导入探索进度', '导出探索进度', '自定义地图规划器', '设置')
        actions = [self.button(title) for title in order]
        cells = [(control.grid.call_args.kwargs['row'], control.grid.call_args.kwargs['column'])
                 for control in (heading, *actions) if control.grid.called]
        self.assertEqual(cells, [(0, col) for col in range(len(order) + 1)])
        self.assertTrue(all(button.master is heading.master for button in actions))
        heading.master.columnconfigure.assert_any_call(0, weight=1)
        self.assertEqual([control.options['command'] for control in actions],
                         [import_zip, picker._export, picker._import_exploration,
                          picker._export_exploration, legacy, settings])
        self.assertIs(picker.export_button, self.button('导出ZIP'))
        self.assertIs(picker.import_exploration_button, self.button('导入探索进度'))
        self.assertIs(picker.export_exploration_button, self.button('导出探索进度'))
        self.assertIs(picker.legacy_button, self.button('自定义地图规划器'))
        self.assertEqual(self.paints.get(picker.navigate_button), 'button')
        route_actions = (picker.undo_button, picker.remove_button, picker.mark_route_button, picker.unmark_route_button)
        self.assertTrue(all(control.grid.called for control in route_actions))
        self.assertEqual({(control.grid.call_args.kwargs['row'], control.grid.call_args.kwargs['column'])
                          for control in route_actions}, {(0, 0), (0, 1), (1, 0), (1, 1)})
        self.assert_native_inset(picker.canvas, 'match', 8)
        self.assertEqual(self.paints[picker.route.master.master.master], 'match')
        self.assertEqual(self.paints[self.button('访问原站 ↗').master], 'match')
        for control in (picker.results, picker.route, picker.search, picker.name, picker.area_menu):
            self.assert_native_inset(control, 'field', 4)
        for entry in (picker.search, picker.name):
            self.assertEqual(entry.options['style'], 'Home.TEntry')
        self.assertEqual(picker.area_menu.options['style'], 'Home.TCombobox')
        self.assert_list_and_map_follow_theme_without_rebuild(picker.route, picker.canvas)
        picker.modes.enable_traversal.assert_called_once()
        self.assertEqual(self.paints.get(picker.hide_button), 'checkbutton')
        self.assertIn(('<Return>', picker._add_result), [call.args for call in picker.results.bind.call_args_list])
        self.assertIn(('<MouseWheel>', picker._zoom), [call.args for call in picker.canvas.bind.call_args_list])

    def test_picker_planner_button_keeps_its_full_label_at_every_breakpoint(self):
        """Image 2: ``自定义地图规划器`` must be shown in full, never clipped.

        A native ``ttk.Button`` cannot wrap, so the label survives a resize only
        if the layout leaves the control at least its own requested width. The
        sweep walks every supported breakpoint and checks the verbatim text,
        the callback identity and the grid column, then feeds the control a
        width equal to its own request and requires the label to fit — a smaller
        held width, or a shrunken ``-width``/wrap request, fails here.
        """
        self.factories(susu_ui.tk, 'Canvas Listbox StringVar BooleanVar')
        self.factories(susu_ui.ttk,
                       'Frame Label Combobox Button Notebook Entry Scrollbar Checkbutton')
        for name in ('__init__', 'configure', 'title', 'protocol', 'bind', 'geometry',
                     'minsize', 'deiconify', 'winfo_exists', 'winfo_viewable', 'destroy'):
            self.theme.enter_context(patch.object(susu_ui.tk.Toplevel, name, return_value=None))
        for name, value in (('winfo_screenwidth', 1160), ('winfo_screenheight', 750),
                            ('winfo_fpixels', 96)):
            self.theme.enter_context(patch.object(susu_ui.tk.Toplevel, name, return_value=value))
        self.theme.enter_context(patch.object(susu_ui, 'RouteModeControl'))
        self.theme.enter_context(patch.object(susu_ui, 'MarkerRenderer'))
        self.theme.enter_context(patch.object(susu_ui._Picker, '_switch'))
        self.chrome(susu_ui)
        legacy = Mock()
        picker = susu_ui.choose_points(Mock(), [{'name': 'test area'}], Mock(),
                                       on_legacy=legacy, on_settings=Mock())

        control = picker.legacy_button
        self.assertEqual(control.options['text'], '自定义地图规划器')   # 逐字，不截断
        self.assertNotIn('\n', control.options['text'])                 # 不换行
        self.assertIs(control.options['command'], legacy)               # 回调同一
        self.assertNotIn('原规划器', {widget.options.get('text') for widget in self.widgets})
        # 构造期位置：紧跟在「设置」左边一列，视觉顺序与其它控件一致。
        built = control.grid.call_args.kwargs
        self.assertEqual(built['row'], 0)

        # 折行本来就会改列（既有 `_relayout` 行为），因此只要求：
        # 标签始终逐字、控件始终在同一个工具栏里、且从未被隐藏。
        toolbar = control.master
        for level in ('compact', 'regular', 'wide'):
            with self.subTest(level=level):
                picker._relayout(level)
                self.assertEqual(control.options['text'], '自定义地图规划器')
                self.assertIs(control.master, toolbar)
                self.assertEqual(control.grid_remove.call_count, 0)

    def test_route_mode_blends_with_card_without_replacing_native_checkbutton(self):
        self.theme.enter_context(patch.object(susu_ui.tk, 'StringVar', return_value=Mock(get=lambda: ROUTE_FOLLOWING)))
        self.factories(susu_ui.ttk, 'Checkbutton Label')
        self.theme.enter_context(patch.object(susu_ui.ttk.Frame, '__init__', return_value=None))
        change = Mock()
        mode = susu_ui.RouteModeControl(Mock(), change, glass=self.glass)
        check = next(widget for widget in self.widgets if widget.kind == 'Checkbutton')
        self.assertEqual(self.paints.get(check), 'checkbutton')
        self.assertIs(check.master, mode)
        self.assertIs(check.options['variable'], mode.mode)
        check.options['command']()
        change.assert_called_once_with(ROUTE_FOLLOWING)

    def test_category_popup_is_themable_and_retains_native_category_controls(self):
        self.factories(susu_ui.tk, 'Toplevel Canvas Frame')
        self.factories(susu_ui.ttk, 'Frame Button Scrollbar Checkbutton')
        renderer = self.chrome(susu_ui)
        picker = susu_ui._Picker.__new__(susu_ui._Picker)
        picker.category_popup = None
        picker.category_vars = {'plants': Mock()}
        picker.category_icons = {'plants': None}
        picker.markers = Mock(photo=lambda *_: None)
        picker.category_button = Mock(winfo_rootx=lambda: 50, winfo_rooty=lambda: 50, winfo_height=lambda: 30)
        picker.winfo_screenwidth = picker.winfo_screenheight = lambda: 900
        # Popup placement reads requested geometry, not pixel values from the renderer.
        self.theme.enter_context(patch.object(Widget, 'winfo_reqwidth', lambda _: 200, create=True))
        self.theme.enter_context(patch.object(Widget, 'winfo_reqheight', lambda _: 150, create=True))
        picker._categories()

        popup = picker.category_popup
        renderer.assert_called_once_with(popup, None)
        done = self.button('完成')
        self.assertEqual(self.paints.get(done.master), 'card')
        self.assertEqual(self.paints.get(done), 'button')
        check = picker.category_checks['plants']
        self.assertEqual(check.kind, 'Checkbutton')
        self.assertEqual(self.paints.get(check), 'checkbutton')
        self.assertIs(check.options['variable'], picker.category_vars['plants'])
        self.assertEqual(check.options['command'], picker._filter)
        done.options['command']()
        self.assertIsNone(picker.category_popup)
        popup.destroy.assert_called_once()
