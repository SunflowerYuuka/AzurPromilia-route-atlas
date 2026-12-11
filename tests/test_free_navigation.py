"""Headless checks for route-free live navigation: no Tk, no game, no routes."""
import _tkinter
import queue
import unittest
from contextlib import ExitStack
from types import SimpleNamespace
from unittest.mock import MagicMock, Mock, patch

from PIL import Image

import app
import overlay
import susu_ui
from capture_target import ObserverFailed, TargetLost
from navigation_session import NavigationSession
from routes import ROUTE_FOLLOWING
from theme import theme_for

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
    """Record the native widget kind, parent and options of real builders."""

    def __init__(self, kind=None, parent=None, **options):
        super().__init__()
        self.kind, self.master, self.options = kind, parent, options

    def _get_child_mock(self, **kwargs):
        return Mock(**kwargs)


class PickerFreeNavigation(unittest.TestCase):
    """Exercise the Susu picker wiring without building native widgets."""

    def setUp(self):
        self.stack = ExitStack()
        self.addCleanup(self.stack.close)
        self.widgets = []
        self.paints = {}
        self.glass = Mock()
        self.glass.add.side_effect = lambda widget, kind='panel': self.paints.__setitem__(widget, kind)
        self.manager = Mock()
        self.manager.home_notebook_style.return_value = 'Home.TNotebook'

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

    def build(self, on_free_navigate):
        self.factories(susu_ui.tk, 'Canvas Listbox StringVar BooleanVar')
        self.factories(susu_ui.ttk, 'Frame Label Combobox Button Notebook Entry Scrollbar Checkbutton')
        for name in ('__init__', 'configure', 'title', 'protocol', 'bind', 'geometry', 'minsize',
                     'winfo_screenwidth', 'winfo_screenheight', 'winfo_fpixels', 'destroy'):
            self.stack.enter_context(patch.object(
                susu_ui.tk.Toplevel, name,
                return_value=96 if name == 'winfo_fpixels' else
                (1200 if 'screen' in name else None)))
        self.stack.enter_context(patch.object(susu_ui, 'RouteModeControl'))
        self.stack.enter_context(patch.object(susu_ui, 'MarkerRenderer'))
        self.stack.enter_context(patch.object(susu_ui._Picker, '_switch'))
        self.stack.enter_context(patch.object(susu_ui, 'HomeGlass', return_value=self.glass))
        self.stack.enter_context(patch.object(susu_ui, 'theme_manager', return_value=self.manager))
        area = {'id': 'area-1', 'name': '区域一', 'version': '1', 'width': 100, 'height': 50,
                'image': 'map.png', 'points': []}
        picker = susu_ui.choose_points(Mock(), [area], Mock(), on_navigate=Mock(),
                                        on_free_navigate=on_free_navigate)
        return picker, area

    def test_picker_offers_a_free_navigation_button_without_a_draft(self):
        free = Mock()
        picker, area = self.build(free)
        buttons = [widget for widget in self.widgets
                   if widget.kind == 'Button' and widget.options.get('text') == '自由导航 · 仅定位']
        self.assertEqual(len(buttons), 1)
        control = buttons[0]
        self.assertEqual(self.paints.get(control), 'button')
        self.assertIs(control.options['command'].__self__, picker)
        self.assertIs(control.options['command'].__func__, susu_ui._Picker._free_navigate)
        self.assertEqual(picker.chosen, [])
        picker.area = area
        control.options['command']()
        free.assert_called_once_with(area)
        self.assertEqual(picker.chosen, [])
        picker.route.delete.assert_not_called()

    def stub_picker(self, on_free_navigate):
        picker = object.__new__(susu_ui._Picker)
        picker.chosen = []
        picker.on_navigate = None
        picker.on_mark_route = None
        picker.on_unmark_route = None
        picker.on_export = None
        picker.on_free_navigate = on_free_navigate
        picker.route_name = Mock()
        picker.route_name.get.return_value = ''
        for name in ('create_button', 'navigate_button', 'mark_route_button',
                     'unmark_route_button', 'export_button', 'free_button'):
            setattr(picker, name, Mock())
        return picker

    def test_free_navigation_stays_enabled_without_points_or_name(self):
        picker = self.stub_picker(Mock())
        picker._enable_create()
        picker.free_button.state.assert_called_once_with(['!disabled'])
        picker.create_button.state.assert_called_once_with(['disabled'])
        picker.navigate_button.state.assert_called_once_with(['disabled'])

    def test_free_navigation_is_disabled_without_a_callback(self):
        picker = self.stub_picker(None)
        picker._enable_create()
        picker.free_button.state.assert_called_once_with(['disabled'])

    def test_free_navigation_failure_keeps_the_draft(self):
        picker = self.stub_picker(Mock(side_effect=OSError('底图不可用')))
        picker.area = '区域一'
        with patch.object(susu_ui.messagebox, 'showerror') as error:
            picker._free_navigate()
        error.assert_called_once()
        self.assertIs(error.call_args.kwargs['parent'], picker)
        self.assertEqual(picker.chosen, [])

    def test_free_navigation_keeps_the_unsaved_draft_and_selection(self):
        picker = object.__new__(susu_ui._Picker)
        area = {'id': 'area-1', 'name': '区域一'}
        draft = [{'id': 'pin-1', 'name': '草稿点'}]
        picker.area = area
        picker.chosen = list(draft)
        picker.zoom, picker.pan_x, picker.pan_y = 2.5, 13, -7
        picker.route_name = Mock()
        picker.route_name.get.return_value = '未保存草稿'
        picker.route = Mock()
        picker.route.curselection.return_value = (0,)
        picker.on_free_navigate = Mock()
        picker._free_navigate()
        picker.on_free_navigate.assert_called_once_with(area)
        self.assertEqual(picker.chosen, draft)
        self.assertEqual((picker.zoom, picker.pan_x, picker.pan_y), (2.5, 13, -7))
        picker.route_name.set.assert_not_called()
        picker.route.delete.assert_not_called()
        picker.route.insert.assert_not_called()
        picker.route.curselection.assert_not_called()


class AppFreeNavigation(unittest.TestCase):
    AREA = dict(id='area-1', name='区域一', version='1', width=100, height=50,
                image='map.png', points=[])

    def planner(self, *, target):
        planner = app.App.__new__(app.App)
        planner.nav = None
        planner.settings = {'theme': 'a', 'capture_mode': 'foreground_compat',
                            'geometry': '360x300+1+1', 'stop_position': [4, 5],
                            'active': 'route-1', 'video': 'old-replay'}
        planner.route = {'id': 'route-1', 'name': '当前路线', 'mode': ROUTE_FOLLOWING,
                         'points': [dict(x=1, y=2, name='点')], 'progress': ['done']}
        planner.items = [planner.route]
        planner.root = Mock()
        planner.home = Mock()
        planner.home.winfo_exists.return_value = True
        planner.lib = SimpleNamespace(image_path=Mock())
        planner.archive_button = Mock()
        planner._choose_live_target = Mock(return_value=target)
        planner.save_settings = Mock()
        planner.search_catalog = Mock()
        planner.refresh = Mock()
        planner.select = Mock()
        planner.create_catalog_route = Mock()
        planner.catalog_route = Mock()
        return planner

    def open_map(self):
        image = MagicMock()
        image.__enter__.return_value.convert.return_value = 'MAP'
        return patch.object(app.Image, 'open', return_value=image)

    def test_free_navigation_owns_no_route_and_returns_to_the_map(self):
        target = Mock()
        planner = self.planner(target=target)
        before_settings = dict(planner.settings)
        before_route = planner.route
        before_items = planner.items
        with self.open_map() as open_map, patch.object(overlay, 'Navigator', FakeNavigator):
            planner.free_navigate_home(self.AREA)

        open_map.assert_called_once_with(self.AREA['image'])
        nav = FakeNavigator.instance
        self.assertTrue(nav.options['free'])
        self.assertIs(nav.options['target'], target)
        self.assertEqual(nav.route['points'], [])
        self.assertEqual(nav.route['progress'], [])
        self.assertEqual(nav.route['mode'], ROUTE_FOLLOWING)
        self.assertEqual(nav.route['name'], '自由导航')
        self.assertIsNone(nav.on_progress)
        self.assertIs(nav.image_path, planner.lib.image_path)
        self.assertEqual(nav.map, 'MAP')
        self.assertIs(nav.settings['susu_area'], self.AREA)
        self.assertEqual(nav.settings['capture_mode'], 'foreground_compat')
        self.assertEqual(nav.settings['_diagnostics_root'], str(app.DIAGNOSTICS_DIR))
        self.assertNotIn('video', nav.settings)

        self.assertIs(planner.nav, nav)
        planner.root.withdraw.assert_called_once_with()
        planner.home.withdraw.assert_called_once_with()
        self.assertIs(planner.route, before_route)
        self.assertIs(planner.items, before_items)
        self.assertEqual(planner.settings, before_settings)
        planner.save_settings.assert_not_called()
        planner.refresh.assert_not_called()
        planner.select.assert_not_called()
        planner.create_catalog_route.assert_not_called()
        planner.catalog_route.assert_not_called()
        planner.archive_button.state.assert_not_called()
        target.close.assert_not_called()

        nav.on_close()
        self.assertIsNone(planner.nav)
        planner.search_catalog.assert_called_once_with()
        self.assertIs(planner.route, before_route)
        self.assertIs(planner.items, before_items)
        self.assertEqual(planner.settings, before_settings)
        planner.refresh.assert_not_called()

    def test_moved_hud_only_persists_its_window_positions_on_exit(self):
        target = Mock()
        planner = self.planner(target=target)
        before_route = planner.route
        before_items = planner.items
        with self.open_map(), patch.object(overlay, 'Navigator', FakeNavigator):
            planner.free_navigate_home(self.AREA)
        nav = FakeNavigator.instance
        nav.settings['geometry'] = '360x300+70+80'
        nav.settings['stop_position'] = [90, 100]
        nav.on_close()
        self.assertEqual(planner.settings['geometry'], '360x300+70+80')
        self.assertEqual(planner.settings['stop_position'], [90, 100])
        self.assertEqual(planner.settings['active'], 'route-1')
        planner.save_settings.assert_called_once_with()
        self.assertIs(planner.route, before_route)
        self.assertIs(planner.items, before_items)

    def test_free_navigation_requires_an_explicit_window_selection(self):
        planner = self.planner(target=None)
        with patch.object(overlay, 'Navigator') as navigator:
            planner.free_navigate_home(self.AREA)
        planner._choose_live_target.assert_called_once_with(planner.home)
        navigator.assert_not_called()
        planner.root.withdraw.assert_not_called()
        planner.home.withdraw.assert_not_called()
        planner.search_catalog.assert_not_called()
        planner.save_settings.assert_not_called()

    def test_unsafe_window_failure_closes_target_and_keeps_the_map(self):
        target = Mock()
        planner = self.planner(target=target)
        with self.open_map(), \
             patch.object(overlay, 'Navigator', BrokenNavigator), \
             patch.object(app.messagebox, 'showinfo') as info:
            planner.free_navigate_home(self.AREA)
        target.close.assert_called_once_with()
        info.assert_called_once()
        planner.root.withdraw.assert_not_called()
        planner.home.withdraw.assert_not_called()
        self.assertIsNone(planner.nav)
        planner.save_settings.assert_not_called()

    def test_observer_failure_reports_details_and_stays_on_the_map(self):
        target = Mock()
        planner = self.planner(target=target)
        details = {'stage': 'capture'}
        with self.open_map(), \
             patch.object(overlay, 'Navigator', ObserverBrokenNavigator(details)), \
             patch.object(app.error_log, 'show_details') as show:
            planner.free_navigate_home(self.AREA)
        show.assert_called_once()
        self.assertIs(show.call_args.args[1], details)
        target.close.assert_called_once_with()
        self.assertIsNone(planner.nav)

    def test_map_failure_closes_the_target_without_starting_navigation(self):
        target = Mock()
        planner = self.planner(target=target)
        with patch.object(app.Image, 'open', side_effect=OSError('底图缺失')), \
             patch.object(overlay, 'Navigator') as navigator, \
             patch.object(app.error_log, 'show_error') as error:
            planner.free_navigate_home(self.AREA)
        navigator.assert_not_called()
        error.assert_called_once()
        target.close.assert_called_once_with()
        self.assertIsNone(planner.nav)
        planner.root.withdraw.assert_not_called()

    def test_free_navigation_is_ignored_while_another_session_runs(self):
        planner = self.planner(target=Mock())
        planner.nav = Mock()
        with patch.object(overlay, 'Navigator') as navigator:
            planner.free_navigate_home(self.AREA)
        navigator.assert_not_called()
        planner._choose_live_target.assert_not_called()
        planner.root.withdraw.assert_not_called()

    def test_returning_reuses_the_existing_picker_without_resetting_it(self):
        planner = app.App.__new__(app.App)
        planner.root = Mock()
        planner.home = Mock()
        planner.home.winfo_exists.return_value = True
        with patch.object(susu_ui, 'choose_points') as choose:
            planner.search_catalog()
        choose.assert_not_called()
        planner.root.withdraw.assert_called_once_with()
        planner.home.deiconify.assert_called_once_with()
        planner.home.lift.assert_called_once_with()

    def test_search_catalog_wires_the_free_navigation_action(self):
        planner = app.App.__new__(app.App)
        planner.root = Mock()
        planner.catalog = []
        home = Mock()
        with patch.object(susu_ui, 'choose_points', return_value=home) as choose:
            planner.search_catalog()
        self.assertIs(choose.call_args.kwargs['on_free_navigate'].__self__, planner)
        self.assertIs(choose.call_args.kwargs['on_free_navigate'].__func__,
                      app.App.free_navigate_home)


class FakeNavigator:
    instance = None

    def __init__(self, root, route, map_image, image_path, on_progress, on_close, settings, **options):
        self.root, self.route, self.map = root, route, map_image
        self.image_path, self.on_progress, self.on_close = image_path, on_progress, on_close
        self.settings, self.options = settings, options
        FakeNavigator.instance = self


class BrokenNavigator:
    def __init__(self, *args, **kwargs):
        raise TargetLost('已暂停 · 指定窗口已关闭或身份失效，请重新选择')


class ObserverBrokenNavigator:
    def __init__(self, details):
        self.details = details

    def __call__(self, *args, **kwargs):
        raise ObserverFailed('无法验证所选窗口', self.details)


class FreeNavigatorConstruction(unittest.TestCase):
    def build(self, *, free, route, progress, indexed, error):
        target = Mock()
        target.validate.return_value = None
        with patch.object(overlay.Navigator, '_initialize_windows_and_workers'):
            nav = overlay.Navigator(Mock(), route, 'IMAGE', 'image_path', progress, Mock(),
                                    {'arrival_radius': 18}, target=target,
                                    on_indexed_progress=indexed, progress_error=error, free=free)
        return nav, target

    def test_free_mode_drops_route_points_progress_and_callbacks(self):
        progress, indexed, error = Mock(), Mock(), Mock()
        route = {'id': 'r', 'name': '正常路线', 'map': {'id': 'm'}, 'mode': ROUTE_FOLLOWING,
                 'points': [dict(x=1, y=2, name='点')], 'progress': ['done']}
        nav, target = self.build(free=True, route=route, progress=progress, indexed=indexed, error=error)
        target.validate.assert_called_once_with()
        self.assertTrue(nav.free)
        self.assertEqual(nav.route['points'], [])
        self.assertEqual(nav.route['progress'], [])
        self.assertEqual(nav.session.points, [])
        self.assertEqual(nav.session.index, 0)
        self.assertIsNone(nav.on_progress)
        self.assertIsNone(nav.on_indexed_progress)
        self.assertIsNone(nav.progress_error)
        self.assertEqual(nav.keys['close'], 'F12')
        self.assertEqual(nav.session_keys,
                         {'interact': overlay.DEFAULT_KEYS['interact'],
                          'hide': overlay.DEFAULT_KEYS['hide'],
                          'close': 'F12'})
        self.assertEqual(nav.free_title, '自由导航')

    def test_normal_mode_keeps_the_route_and_callbacks(self):
        progress, indexed, error = Mock(), Mock(), Mock()
        points = [dict(x=1, y=2, name='点')]
        route = {'id': 'r', 'name': '正常路线', 'map': {'id': 'm'}, 'mode': ROUTE_FOLLOWING,
                 'points': points, 'progress': []}
        nav, _ = self.build(free=False, route=route, progress=progress, indexed=indexed, error=error)
        self.assertFalse(nav.free)
        self.assertIs(nav.route, route)
        self.assertIs(nav.route['points'], points)
        self.assertIs(nav.on_progress, progress)
        self.assertIs(nav.on_indexed_progress, indexed)
        self.assertIs(nav.progress_error, error)
        self.assertEqual(nav.session_keys, nav.keys)


class FreeShortcutIsolation(unittest.TestCase):
    def test_free_session_keeps_only_stop_hide_and_interact_hotkeys(self):
        keys = dict(overlay.DEFAULT_KEYS, extension='F22')
        free = overlay._session_keys(keys, True)
        self.assertEqual(set(free), {'interact', 'hide', 'close', 'extension'})
        self.assertEqual(free['close'], 'F12')
        self.assertEqual(free['hide'], overlay.DEFAULT_KEYS['hide'])
        self.assertEqual(free['interact'], overlay.DEFAULT_KEYS['interact'])
        for action in ('done', 'skip', 'undo', 'view'):
            self.assertNotIn(action, free)
        self.assertEqual(overlay._session_keys(keys, False), keys)

    def test_free_session_never_keeps_custom_route_bindings(self):
        custom = {'done': 'F1', 'skip': 'F2', 'undo': 'F3', 'view': 'F4',
                  'interact': 'F9', 'hide': 'F11', 'close': 'F12'}
        self.assertEqual(set(overlay._session_keys(custom, True)), {'interact', 'hide', 'close'})


class FreeNavigatorHud(unittest.TestCase):
    def setUp(self):
        photo = patch.object(overlay.ImageTk, 'PhotoImage', side_effect=lambda image, master: image)
        photo.start()
        self.addCleanup(photo.stop)
        nav = self.nav = object.__new__(overlay.Navigator)
        nav.free = True
        nav.hidden = nav.closed = nav.interactive = False
        nav.canvas, nav.base, nav.hud = Mock(), Mock(), Mock()
        nav.displayed_target = nav.progress_error = nav.last_context = None
        nav.root = Mock()
        nav.root._root.return_value = nav.root
        nav.root._azur_theme_manager = SimpleNamespace(current=theme_for('a'))
        nav.canvas.winfo_width.return_value = 100
        nav.canvas.winfo_height.return_value = 80
        nav.position, nav.status = (200, 200), '已定位'
        nav.route = {'points': [], 'progress': [], 'mode': ROUTE_FOLLOWING}
        nav.map = Image.new('RGB', (400, 400))
        nav.cached_map = None
        nav.settings, nav.keys = {}, overlay.DEFAULT_KEYS
        nav.metrics = {'hz': 0., 'p95_ms': 0.}
        nav.warning, nav.rare_warning, nav.votes = '', '', 0
        nav.diagnostic = nav.capture_idle = None
        nav.feedback, nav.feedback_until = '', 0
        nav.viewer = None
        nav.free_title = '自由导航 · 区域一'
        nav.session = NavigationSession([], ROUTE_FOLLOWING, 18)
        nav.on_indexed_progress = nav.on_progress = Mock()
        nav.steps = []

    def test_hud_shows_map_position_and_status_without_route_layers(self):
        nav = self.nav
        nav._draw()
        nav.canvas.create_line.assert_not_called()
        self.assertEqual([call for call in nav.canvas.create_polygon.call_args_list
                          if not call.kwargs.get('tags')], [])
        self.assertEqual(nav.canvas.create_oval.call_args.args, (44, 34, 56, 46))
        texts = [call.kwargs.get('text', '') for call in nav.canvas.create_text.call_args_list]
        self.assertIn('自由导航 · 区域一', texts)
        self.assertIn('已定位', texts)
        self.assertNotIn('路线已完成', texts)
        footer = next(text for text in texts if '隐藏' in text)
        self.assertIn('停止导航', footer)
        for hidden in ('确认探索', '跳过', '撤回', '看图'):
            self.assertNotIn(hidden, footer)

    def test_route_actions_and_reference_view_are_ignored(self):
        nav = self.nav
        for action in ('done', 'skip', 'undo', 'view'):
            nav._act(action)
        nav.on_indexed_progress.assert_not_called()
        nav.on_progress.assert_not_called()
        self.assertIsNone(getattr(nav, 'viewer', None))
        self.assertEqual(nav.steps, [])

    def test_free_mode_never_votes_for_arrival(self):
        nav = self.nav
        nav.actions, nav.results = queue.Queue(), queue.Queue()
        nav._bounds = lambda: None
        nav.shared = {'excluded': (), 'capture_target': None}
        nav.last_sequence = nav.last_context = nav.target_changed_at = None
        nav.last_focus_epoch = nav.last_window_stamp = None
        nav.viewer = None
        nav.timings = []
        nav.hud = Mock()
        nav.steps = []
        nav.session = NavigationSession([{'x': 5, 'y': 5}], ROUTE_FOLLOWING, 100)
        with patch.object(overlay, '_record_tracking_summary'), \
             patch.object(overlay.time, 'monotonic', return_value=10.):
            for captured in (0, .25, .5, .75):
                nav.results.put(overlay.TrackingResult((5, 5), '已定位', 4, None, True,
                                                       captured, int(captured * 4) + 1))
                nav._tick()
        self.assertEqual(nav.session.index, 0)
        self.assertEqual(nav.steps, [])
        self.assertNotIn('已到达', nav.feedback)


if __name__ == '__main__':
    unittest.main()
