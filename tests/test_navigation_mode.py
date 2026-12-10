"""Capture-mode lock: rare-kibo monitoring forces foreground capture for every live session.

Headless only: mocked widgets/planner state, no Tk interpreter and no game window.
"""
import unittest
from contextlib import ExitStack
from types import SimpleNamespace
from unittest.mock import MagicMock, Mock, patch

import app
import overlay
from capture_target import FIXED, FOREGROUND_COMPAT
from routes import ROUTE_FOLLOWING


class FakeNavigator:
    instance = None

    def __init__(self, root, route, map_image, image_path, on_progress, on_close, settings, **options):
        self.settings, self.options = settings, options
        self.on_close = on_close
        FakeNavigator.instance = self


class EffectiveCaptureModeTests(unittest.TestCase):
    def test_rare_kibo_alert_always_forces_foreground_compat(self):
        for stored in (FIXED, FOREGROUND_COMPAT, 'unknown', None):
            with self.subTest(stored=stored):
                settings = {'capture_mode': stored, 'rare_kibo_enabled': True}
                self.assertEqual(overlay.effective_capture_mode(settings), FOREGROUND_COMPAT)
                self.assertEqual(settings['capture_mode'], stored,
                                 'the stored preference must survive so it can be restored')

    def test_without_the_alert_the_stored_choice_is_used(self):
        cases = ((FIXED, FIXED), (FOREGROUND_COMPAT, FOREGROUND_COMPAT),
                 ('unknown', FIXED), (None, FIXED), ('', FIXED))
        for stored, expected in cases:
            with self.subTest(stored=stored):
                self.assertEqual(overlay.effective_capture_mode({'capture_mode': stored}), expected)

    def test_only_an_explicit_true_enables_the_lock(self):
        for value in (1, 'true', 'yes', False, None):
            with self.subTest(value=value):
                self.assertEqual(overlay.effective_capture_mode(
                    {'capture_mode': FIXED, 'rare_kibo_enabled': value}), FIXED)

    def test_missing_or_non_mapping_settings_fall_back_to_fixed(self):
        self.assertEqual(overlay.effective_capture_mode({}), FIXED)
        self.assertEqual(overlay.effective_capture_mode(None), FIXED)


class PlannerCaptureToggle(unittest.TestCase):
    """Build the planner with mock widgets to inspect the navigation controls."""

    def build(self, settings):
        buttons = {}

        def make_button(_parent, *, text, command, **_kwargs):
            widget = Mock(options={'text': text, 'command': command})
            buttons[text] = widget
            return widget

        with ExitStack() as stack:
            stack.enter_context(patch.object(app, 'HomeGlass', return_value=Mock()))
            stack.enter_context(patch.object(app, 'theme_manager', return_value=Mock()))
            stack.enter_context(patch.object(app, 'RouteModeControl', return_value=Mock()))
            for name in ('Frame', 'Label', 'Combobox', 'Panedwindow'):
                stack.enter_context(patch.object(app.ttk, name, return_value=Mock()))
            stack.enter_context(patch.object(app.ttk, 'Button', side_effect=make_button))
            for name in ('Canvas', 'Listbox', 'StringVar'):
                stack.enter_context(patch.object(app.tk, name, return_value=Mock()))
            planner = app.App.__new__(app.App)
            planner.root, planner.filter = Mock(), Mock()
            planner.subtitle, planner.status = Mock(), Mock()
            planner.settings = dict(settings)
            planner.save_settings = Mock()
            planner.build()
        return planner, buttons

    def toggle_button(self, buttons):
        text, button = next((text, button) for text, button in buttons.items()
                            if text.startswith('取景：'))
        return text, button

    def test_standalone_screen_capture_entry_is_replaced_by_a_toggle(self):
        planner, buttons = self.build({'capture_mode': FIXED})
        self.assertNotIn('前台兼容导航（屏幕取景）', buttons)
        text, toggle = self.toggle_button(buttons)
        self.assertIn('固定窗口', text)
        self.assertNotIn(toggle, planner.route_buttons)
        toggle.options['command']()
        self.assertEqual(planner.settings['capture_mode'], FOREGROUND_COMPAT)
        self.assertIn('前台兼容', planner._capture_button_text())
        planner.save_settings.assert_called_once_with()

    def test_second_click_returns_to_the_fixed_window_choice(self):
        planner, buttons = self.build({'capture_mode': FOREGROUND_COMPAT})
        _text, toggle = self.toggle_button(buttons)
        toggle.options['command']()
        self.assertEqual(planner.settings['capture_mode'], FIXED)
        self.assertIn('固定窗口', planner._capture_button_text())

    def test_rare_kibo_shows_a_locked_toggle_and_blocks_manual_switching(self):
        planner, buttons = self.build({'capture_mode': FIXED, 'rare_kibo_enabled': True})
        text, toggle = self.toggle_button(buttons)
        self.assertIn('锁定', text)
        toggle.state.assert_called_with(['disabled'])
        toggle.options['command']()
        self.assertEqual(planner.settings['capture_mode'], FIXED)
        planner.save_settings.assert_not_called()

    def test_unlocked_toggle_is_explicitly_enabled(self):
        _planner, buttons = self.build({'capture_mode': FIXED})
        _text, toggle = self.toggle_button(buttons)
        toggle.state.assert_called_with(['!disabled'])


AREA = dict(id='area-1', name='区域一', version='1', width=100, height=50,
            image='map.png', points=[])


class LiveNavigationCaptureModes(unittest.TestCase):
    def planner(self, settings):
        planner = app.App.__new__(app.App)
        planner.nav = None
        planner.settings = dict(settings)
        planner.route = dict(id='route-1', name='当前路线', mode=ROUTE_FOLLOWING,
                             map={key: AREA[key] for key in ('id', 'version', 'width', 'height')},
                             points=[dict(x=1, y=2, name='点')], progress=[])
        planner.items = [planner.route]
        planner.area_by_id = {AREA['id']: AREA}
        planner.map_info = {'id': 'bundled'}
        planner.map = {}
        planner.img = 'IMG'
        planner.route_symbols = {}
        planner.root = Mock()
        planner.home = Mock()
        planner.home.winfo_exists.return_value = True
        planner.archive_button = Mock()
        planner.status = Mock()
        planner.lib = SimpleNamespace(image_path=Mock())
        planner.refresh = Mock()
        planner.search_catalog = Mock()
        planner._choose_live_target = Mock(return_value=Mock())
        planner.save_settings = Mock()
        planner._progress_error = Mock(return_value=False)
        planner.navigation_progress = Mock()
        return planner

    def route_settings(self, planner):
        with patch.object(overlay, 'Navigator', FakeNavigator):
            planner.navigate(target=Mock())
        return FakeNavigator.instance.settings

    def free_settings(self, planner):
        image = MagicMock()
        image.__enter__.return_value.convert.return_value = 'MAP'
        with patch.object(app.Image, 'open', return_value=image), \
             patch.object(overlay, 'Navigator', FakeNavigator):
            planner.free_navigate_home(AREA)
        return FakeNavigator.instance.settings

    def test_route_navigation_forces_foreground_when_the_alert_is_on(self):
        planner = self.planner({'capture_mode': FIXED, 'rare_kibo_enabled': True})
        self.assertEqual(self.route_settings(planner)['capture_mode'], FOREGROUND_COMPAT)
        self.assertEqual(planner.settings['capture_mode'], FIXED)

    def test_route_navigation_keeps_the_stored_choice_when_the_alert_is_off(self):
        for stored in (FIXED, FOREGROUND_COMPAT):
            with self.subTest(stored=stored):
                planner = self.planner({'capture_mode': stored})
                self.assertEqual(self.route_settings(planner)['capture_mode'], stored)

    def test_free_navigation_obeys_the_same_capture_lock(self):
        planner = self.planner({'capture_mode': FIXED, 'rare_kibo_enabled': True})
        self.assertEqual(self.free_settings(planner)['capture_mode'], FOREGROUND_COMPAT)
        self.assertEqual(planner.settings['capture_mode'], FIXED)

    def test_free_navigation_restores_the_stored_choice_when_the_alert_is_off(self):
        planner = self.planner({'capture_mode': FOREGROUND_COMPAT})
        self.assertEqual(self.free_settings(planner)['capture_mode'], FOREGROUND_COMPAT)


class NavigatorCaptureMode(unittest.TestCase):
    def test_navigator_resolves_the_same_effective_mode_for_its_workers(self):
        with patch.object(overlay.Navigator, '_initialize_windows_and_workers'):
            nav = overlay.Navigator(Mock(), {'points': []}, 'IMG', None, None, Mock(),
                                    {'capture_mode': FIXED, 'rare_kibo_enabled': True},
                                    target=Mock())
        self.assertEqual(nav.capture_mode, FOREGROUND_COMPAT)
        self.assertEqual(nav.settings['capture_mode'], FIXED)


if __name__ == '__main__':
    unittest.main()
