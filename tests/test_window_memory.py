"""Window placement memory tests with mocked Tk windows.

No Tk top-level, game window, screen capture, or user data is touched here.
"""
import unittest
from types import SimpleNamespace
from unittest.mock import Mock, patch

import app as app_module
import overlay
from app import App


BOUNDS = (-1920, 0, 1920, 1080)
HUD_DEFAULT = '360x300+350+70'
STOP_DEFAULT = '155x42-12+12'


class PlacementRestoreTests(unittest.TestCase):
    def test_geometry_on_a_left_secondary_monitor_is_preserved(self):
        self.assertEqual(overlay._remembered_geometry('360x300+-1800+120', HUD_DEFAULT, BOUNDS),
                         '360x300+-1800+120')

    def test_geometry_offscreen_or_malformed_uses_the_default(self):
        for value in ('360x300+9000+120', '360x300+120+9000', '360x300+1920+120',
                      'not a geometry', '', None, ['360x300+1+2']):
            with self.subTest(value=value):
                self.assertEqual(overlay._remembered_geometry(value, HUD_DEFAULT, BOUNDS), HUD_DEFAULT)

    def test_legacy_relative_geometry_is_resolved_before_the_visibility_check(self):
        self.assertEqual(overlay._remembered_geometry('155x42-12+12', STOP_DEFAULT, BOUNDS),
                         '155x42+1753+12')

    def test_relative_geometry_stays_on_the_primary_monitor(self):
        # A monitor to the right must not pull a primary-relative placement
        # onto its own right edge.
        self.assertEqual(
            overlay._remembered_geometry('360x300-20+10', HUD_DEFAULT, (0, 0, 3840, 1080), (1920, 1080)),
            '360x300+1540+10')

    def test_stop_position_restores_independently_from_hud_geometry(self):
        self.assertEqual(overlay._remembered_stop_position([-1800, 120], STOP_DEFAULT, BOUNDS),
                         '155x42+-1800+120')

    def test_stop_position_offscreen_or_malformed_uses_the_stop_default(self):
        for value in ([9000, 120], [-1800, 9000], [True, 20], [1], '1,2', None):
            with self.subTest(value=value):
                self.assertEqual(overlay._remembered_stop_position(value, STOP_DEFAULT, BOUNDS), STOP_DEFAULT)

    def test_placement_checks_do_not_clamp_to_the_primary_monitor(self):
        # A fully visible window on the monitor left of the primary one.
        self.assertEqual(overlay._remembered_geometry('360x300+-1800+0', HUD_DEFAULT, BOUNDS),
                         '360x300+-1800+0')
        self.assertEqual(overlay._remembered_stop_position([-1800, 0], STOP_DEFAULT, BOUNDS),
                         '155x42+-1800+0')

    def test_empty_desktop_bounds_force_the_default(self):
        self.assertEqual(overlay._remembered_geometry('360x300+10+10', HUD_DEFAULT, (0, 0, 0, 0)),
                         HUD_DEFAULT)


class DesktopBoundsTests(unittest.TestCase):
    def test_virtual_root_bounds_include_a_negative_secondary_monitor(self):
        win = Mock()
        win.winfo_vrootx.return_value = -1920
        win.winfo_vrooty.return_value = 0
        win.winfo_vrootwidth.return_value = 3840
        win.winfo_vrootheight.return_value = 1080
        with patch.object(overlay, 'WINDOWS', False):
            self.assertEqual(overlay._desktop_bounds(win), (-1920, 0, 1920, 1080))

    def test_missing_virtual_root_falls_back_to_the_primary_screen(self):
        win = Mock()
        win.winfo_vrootx.return_value = 0
        win.winfo_vrooty.return_value = 0
        win.winfo_vrootwidth.return_value = 0
        win.winfo_vrootheight.return_value = 0
        win.winfo_screenwidth.return_value = 1280
        win.winfo_screenheight.return_value = 720
        with patch.object(overlay, 'WINDOWS', False):
            self.assertEqual(overlay._desktop_bounds(win), (0, 0, 1280, 720))


class NavigatorWindowMemoryTests(unittest.TestCase):
    def nav(self, settings):
        nav = object.__new__(overlay.Navigator)
        nav.settings = settings
        nav._hud_moved = nav._stop_moved = False
        nav.background = Mock()
        nav.hud = Mock()
        nav.hud.winfo_width.return_value = 360
        nav.hud.winfo_height.return_value = 300
        nav.hud.winfo_x.return_value = 100
        nav.hud.winfo_y.return_value = 40
        nav.stop_window = Mock()
        nav.stop_window.winfo_x.return_value = 500
        nav.stop_window.winfo_y.return_value = 60
        nav.stop_button = Mock()
        nav._stop_faces = dict(normal='n', hover='h', pressed='p')
        nav._stop_state, nav._stop_armed, nav._stop_drag = 'normal', False, None
        nav.interactive = True
        nav.drag = None
        nav._bounds = Mock()
        return nav

    def test_hud_drag_authorizes_memory_and_close_captures_the_final_position(self):
        settings = {}
        nav = self.nav(settings)
        nav.drag = 20, 10
        nav._drag(SimpleNamespace(x_root=120, y_root=140))
        self.assertEqual(settings['geometry'], '360x300+100+130')
        self.assertTrue(nav._hud_moved)
        # The release can land between motion events; close must read the window.
        nav.hud.winfo_x.return_value = 108
        nav.hud.winfo_y.return_value = 136
        nav._remember_window_positions()
        self.assertEqual(settings['geometry'], '360x300+108+136')

    def test_stop_drag_authorizes_memory_without_touching_hud_geometry(self):
        settings = {'geometry': '360x300+10+20'}
        nav = self.nav(settings)

        def mouse(x, y):
            return SimpleNamespace(x_root=x, y_root=y, x=20, y=15, state=0x100)

        nav._stop_pointer(mouse(520, 75), 'press')
        nav._stop_pointer(mouse(540, 95), 'motion')
        self.assertEqual(settings['stop_position'], [520, 80])
        self.assertTrue(nav._stop_moved)
        nav.stop_window.winfo_x.return_value = 521
        nav.stop_window.winfo_y.return_value = 96
        nav._remember_window_positions()
        self.assertEqual(settings['geometry'], '360x300+10+20')
        self.assertEqual(settings['stop_position'], [521, 96])

    def test_only_a_user_drag_authorizes_memory(self):
        settings = {'geometry': '360x300+10+20', 'stop_position': [1, 2]}
        nav = self.nav(settings)
        nav._remember_window_positions()
        self.assertEqual(settings, {'geometry': '360x300+10+20', 'stop_position': [1, 2]})

    def test_close_remembers_positions_before_destroying_windows(self):
        nav = self.nav({})
        nav.closed = False
        nav.stop = Mock()
        nav.shared = {}
        nav.diagnostic_session = nav.target = nav.rare_monitor_stop = None
        nav.after_id = None
        nav.root_state = 'withdrawn'
        nav.threads = []
        nav._close_view = Mock()
        nav.background = Mock()
        nav.on_close = Mock()
        nav._remember_window_positions = Mock()
        nav.close()
        nav._remember_window_positions.assert_called_once_with()
        nav.on_close.assert_called_once_with()

    def test_normal_close_persists_actual_dragged_positions(self):
        settings = {}
        nav = self.nav(settings)
        nav._hud_moved = nav._stop_moved = True
        nav.closed = False
        nav.stop = Mock()
        nav.shared = {}
        nav.diagnostic_session = nav.target = nav.rare_monitor_stop = None
        nav.after_id = None
        nav.root_state = 'withdrawn'
        nav.threads = []
        nav._close_view = Mock()
        nav.on_close = Mock()
        nav.close()
        self.assertEqual(settings['geometry'], '360x300+100+40')
        self.assertEqual(settings['stop_position'], [500, 60])
        nav.on_close.assert_called_once_with()


class AppNavigationPersistenceTests(unittest.TestCase):
    def app(self, settings):
        planner = App.__new__(App)
        planner.settings = settings
        planner.save_settings = Mock()
        return planner

    def test_navigate_back_callback_saves_dragged_positions(self):
        settings = {}
        planner = self.app(settings)
        planner.nav = None
        planner.route = {'points': [{'x': 1, 'y': 2}], 'map': {'id': 'map-1'}}
        planner.map_info = {'id': 'map-1'}
        planner.area_by_id = {}
        planner.route_symbols = None
        planner.img = None
        planner.lib = SimpleNamespace(image_path=None)
        planner.archive_button = Mock()
        planner.root = Mock()
        planner.refresh = Mock()
        planner._progress_error = lambda: None

        class FakeNavigator:
            def __init__(self, root, route, map_image, image_path, on_progress, on_close, cfg, **_kwargs):
                self.on_close = on_close
                cfg['geometry'] = '360x300+70+80'
                cfg['stop_position'] = [90, 100]

        with patch.object(overlay, 'Navigator', FakeNavigator), \
             patch.object(app_module.messagebox, 'askokcancel', return_value=True):
            planner.navigate(target=Mock())
        planner.root.withdraw.assert_called_once_with()
        planner.nav.on_close()
        self.assertEqual(settings, {'geometry': '360x300+70+80', 'stop_position': [90, 100]})
        planner.save_settings.assert_called_once_with()

    def test_changed_navigation_positions_are_saved_on_back(self):
        settings = {'theme': 'a', 'geometry': '360x300+1+1'}
        planner = self.app(settings)
        cfg = dict(settings, geometry='360x300+8+9', stop_position=[4, 5])
        self.assertTrue(planner._persist_navigation_positions(cfg))
        self.assertEqual(settings, {'theme': 'a', 'geometry': '360x300+8+9', 'stop_position': [4, 5]})
        planner.save_settings.assert_called_once_with()

    def test_one_changed_position_does_not_overwrite_the_other(self):
        settings = {'geometry': '360x300+1+1', 'stop_position': [4, 5]}
        planner = self.app(settings)
        cfg = dict(settings, stop_position=[7, 8])
        self.assertTrue(planner._persist_navigation_positions(cfg))
        self.assertEqual(settings, {'geometry': '360x300+1+1', 'stop_position': [7, 8]})

    def test_unchanged_missing_or_private_positions_are_not_saved(self):
        settings = {'geometry': '360x300+1+1'}
        planner = self.app(settings)
        self.assertFalse(planner._persist_navigation_positions(dict(settings)))
        self.assertFalse(planner._persist_navigation_positions({'geometry': '360x300+1+1'}))
        self.assertFalse(planner._persist_navigation_positions({'_geometry': 'other'}))
        planner.save_settings.assert_not_called()

    def test_external_live_change_is_not_overwritten_by_an_unmoved_navigation(self):
        settings = {'geometry': '360x300+1+1', 'stop_position': [4, 5]}
        planner = self.app(settings)
        baseline = dict(settings)
        settings.update(geometry='360x300+9+9')  # settings dialog changed it meanwhile
        self.assertFalse(planner._persist_navigation_positions(dict(baseline), baseline))
        planner.save_settings.assert_not_called()
        self.assertEqual(settings['geometry'], '360x300+9+9')

    def test_save_failure_is_recorded_without_escaping_back(self):
        settings = {'geometry': '360x300+1+1'}
        planner = self.app(settings)
        planner.save_settings.side_effect = OSError('read only')
        with patch.object(app_module.error_log, 'record_error_async') as record:
            self.assertFalse(planner._persist_navigation_positions(
                dict(settings, geometry='360x300+2+3')))
        record.assert_called_once()
        self.assertEqual(settings['geometry'], '360x300+2+3')
