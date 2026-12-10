"""Settings contracts for the moved positioning fallbacks and diagnostic artifacts.

Headless only: the dialog is built on a fake widget tree and diagnostics run in a temp dir.
"""
import tempfile
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import Mock, patch

import tkinter as tk

import overlay
import settings_ui
from test_themed_settings import Notebook, ThemeSession, Widget


BASE_DRAFT = dict(theme='a', opacity='0.45', geometry='360x300+1+1', roi='0,0,64,64',
                  roi_auto=False, game_title='', rare_kibo_enabled=False, rare_kibo_wav='',
                  rare_kibo_calibration='', done='F6', skip='F7', undo='F8',
                  interact='F9', view='F10', hide='F11', close='F12')


class MovedFallbackSettingsTests(unittest.TestCase):
    def setUp(self):
        self.interpreter = tk.Tcl()
        self.root = Widget()
        self.settings = {'theme': 'a', 'active': 'original', 'foreign': {'v': 1}}
        self.theme = ThemeSession(self.settings['theme'])
        self.save = Mock()
        widget_types = {kind: Widget for kind in
                        ('Frame', 'Button', 'Label', 'Entry', 'Checkbutton', 'Radiobutton')}
        widget_types['Notebook'] = Notebook
        self.enterContext(patch.object(settings_ui, 'ttk', SimpleNamespace(**widget_types)))
        self.enterContext(patch.object(settings_ui, 'tk', SimpleNamespace(
            Toplevel=Widget,
            TclError=tk.TclError,
            StringVar=lambda **kw: tk.StringVar(self.interpreter, value=kw['value']),
            BooleanVar=lambda **kw: tk.BooleanVar(self.interpreter, value=kw['value']),
        )))
        self.enterContext(patch.object(settings_ui, 'theme_manager', return_value=self.theme, create=True))
        self.errors = self.enterContext(patch.object(settings_ui.messagebox, 'showerror'))

    def open(self):
        return settings_ui.configure(self.root, self.settings, self.save)

    def descendants(self, widget):
        for child in widget.children:
            yield child
            yield from self.descendants(child)

    def by_text(self, parent, needle):
        matches = [widget for widget in self.descendants(parent)
                   if needle in widget.options.get('text', '')]
        self.assertEqual(len(matches), 1, needle)
        return matches[0]

    def by_exact(self, parent, text):
        matches = [widget for widget in self.descendants(parent)
                   if widget.options.get('text') == text]
        self.assertEqual(len(matches), 1, text)
        return matches[0]

    def page(self, win, name):
        return next(widget for widget in win.children if isinstance(widget, Notebook)).pages[name]

    def test_both_fallbacks_live_in_positioning_not_developer_mode(self):
        win = self.open()
        positioning = self.page(win, '取景与定位')
        developer = self.page(win, '开发者模式')
        coarse = self.by_text(positioning, '粗搜候选')
        recovery = self.by_text(positioning, '覆盖干扰复核')
        self.assertFalse(coarse.options['variable'].get())
        self.assertFalse(recovery.options['variable'].get())
        self.assertEqual([widget for widget in self.descendants(developer)
                          if '粗搜候选' in widget.options.get('text', '')], [])
        self.assertEqual([widget for widget in self.descendants(developer)
                          if '覆盖干扰复核' in widget.options.get('text', '')], [])
        if not win.destroyed: win.destroy()

    def test_existing_enabled_fallbacks_are_kept_and_saved(self):
        self.settings.update(experimental_coarse=True)
        win = self.open()
        coarse = self.by_text(self.page(win, '取景与定位'), '粗搜候选')
        self.assertTrue(coarse.options['variable'].get())
        coarse.invoke()  # turns it off; saving must persist the explicit choice
        self.by_exact(win, '保存').invoke()
        self.assertFalse(self.settings['experimental_coarse'])
        self.save.assert_called_once_with()

    def test_enabling_a_fallback_does_not_turn_on_diagnostics(self):
        win = self.open()
        coarse = self.by_text(self.page(win, '取景与定位'), '粗搜候选')
        coarse.invoke()
        self.by_exact(win, '保存').invoke()
        self.assertTrue(self.settings['experimental_coarse'])
        self.assertIsNot(self.settings.get('record_diagnostics'), True)
        if not win.destroyed: win.destroy()


class CaptureLockSettingsTests(unittest.TestCase):
    def setUp(self):
        self.interpreter = tk.Tcl()
        self.root = Widget()
        self.settings = {'theme': 'a'}
        self.theme = ThemeSession(self.settings['theme'])
        self.save = Mock()
        widget_types = {kind: Widget for kind in
                        ('Frame', 'Button', 'Label', 'Entry', 'Checkbutton', 'Radiobutton')}
        widget_types['Notebook'] = Notebook
        self.enterContext(patch.object(settings_ui, 'ttk', SimpleNamespace(**widget_types)))
        self.enterContext(patch.object(settings_ui, 'tk', SimpleNamespace(
            Toplevel=Widget,
            TclError=tk.TclError,
            StringVar=lambda **kw: tk.StringVar(self.interpreter, value=kw['value']),
            BooleanVar=lambda **kw: tk.BooleanVar(self.interpreter, value=kw['value']),
        )))
        self.enterContext(patch.object(settings_ui, 'theme_manager', return_value=self.theme, create=True))
        self.errors = self.enterContext(patch.object(settings_ui.messagebox, 'showerror'))

    def open(self):
        return settings_ui.configure(self.root, self.settings, self.save)

    def descendants(self, widget):
        for child in widget.children:
            yield child
            yield from self.descendants(child)

    def by_text(self, parent, needle):
        matches = [widget for widget in self.descendants(parent)
                   if needle in widget.options.get('text', '')]
        self.assertEqual(len(matches), 1, needle)
        return matches[0]

    def by_exact(self, parent, text):
        matches = [widget for widget in self.descendants(parent)
                   if widget.options.get('text') == text]
        self.assertEqual(len(matches), 1, text)
        return matches[0]

    def page(self, win, name):
        return next(widget for widget in win.children if isinstance(widget, Notebook)).pages[name]

    def test_enabling_the_alert_locks_the_capture_choice(self):
        self.settings['capture_mode'] = 'fixed'
        win = self.open()
        positioning = self.page(win, '取景与定位')
        fixed = self.by_text(positioning, '固定窗口取景（默认）')
        compat = self.by_text(positioning, '前台兼容取景（手动选择）')
        self.assertNotIn('disabled', fixed.states)
        self.by_exact(win, '稀有奇波提示音').invoke()
        self.assertIn('disabled', fixed.states)
        self.assertIn('disabled', compat.states)
        self.assertEqual(len([widget for widget in self.descendants(positioning)
                              if '锁定' in widget.options.get('text', '')]), 1)
        self.by_exact(win, '保存').invoke()
        self.assertIs(self.settings['rare_kibo_enabled'], True)
        self.assertEqual(self.settings['capture_mode'], 'fixed',
                         'the alert lock must not overwrite the stored preference')
        if not win.destroyed: win.destroy()

    def test_disabling_the_alert_unlocks_and_restores_the_preference(self):
        self.settings.update(capture_mode='foreground_compat', rare_kibo_enabled=True)
        win = self.open()
        positioning = self.page(win, '取景与定位')
        compat = self.by_text(positioning, '前台兼容取景（手动选择）')
        self.assertIn('disabled', compat.states)
        self.by_exact(win, '稀有奇波提示音').invoke()
        self.assertIn('!disabled', compat.states)
        self.assertEqual([widget for widget in self.descendants(positioning)
                          if '锁定' in widget.options.get('text', '')], [])
        self.by_exact(win, '保存').invoke()
        self.assertEqual(self.settings['capture_mode'], 'foreground_compat')
        self.assertIs(self.settings['rare_kibo_enabled'], False)
        if not win.destroyed: win.destroy()

    def test_manual_preview_does_not_lock_or_change_the_mode(self):
        win = self.open()
        positioning = self.page(win, '取景与定位')
        fixed = self.by_text(positioning, '固定窗口取景（默认）')
        rare = self.by_exact(win, '稀有奇波提示音')
        with patch.object(settings_ui.alert_sound, 'request') as request:
            self.by_exact(win, '试听').invoke()
        request.assert_called_once_with('')
        self.assertFalse(rare.options['variable'].get())
        self.assertNotIn('disabled', fixed.states)
        self.assertNotIn('rare_kibo_enabled', self.settings)
        self.assertNotIn('capture_mode', self.settings)
        self.save.assert_not_called()
        if not win.destroyed: win.destroy()


class DiagnosticArtifactSettingsTests(unittest.TestCase):
    def test_explicit_recording_defaults_to_saving_crops_and_coordinates(self):
        fields = settings_ui.validate_draft({**BASE_DRAFT, 'record_diagnostics': True})
        self.assertIs(fields['record_diagnostics'], True)
        self.assertIs(fields['diagnostic_screenshots'], True)
        self.assertIs(fields['diagnostic_coordinates'], True)

    def test_explicit_opt_out_is_preserved(self):
        fields = settings_ui.validate_draft({**BASE_DRAFT, 'record_diagnostics': True,
                                             'diagnostic_screenshots': False,
                                             'diagnostic_coordinates': False})
        self.assertIs(fields['diagnostic_screenshots'], False)
        self.assertIs(fields['diagnostic_coordinates'], False)


class DiagnosticSessionPolicyTests(unittest.TestCase):
    def test_enabling_the_two_fallbacks_alone_never_starts_diagnostics(self):
        with tempfile.TemporaryDirectory() as tmp:
            session = overlay._open_tracking_diagnostics({
                '_diagnostics_root': tmp, 'susu_area': {'id': 'valley'},
                'experimental_coarse': True, 'experimental_recovery': True})
            try:
                self.assertFalse(session.enabled)
                self.assertIs(session.flags.get('experimental_coarse'), False)
                self.assertIs(session.flags.get('experimental_recovery'), False)
            finally:
                session.close(timeout=2)
            self.assertEqual(list(Path(tmp).rglob('*')), [])

    def test_recovery_only_recording_keeps_crops_and_coordinates(self):
        with tempfile.TemporaryDirectory() as tmp:
            session = overlay._open_tracking_diagnostics({
                '_diagnostics_root': tmp, 'susu_area': {'id': 'valley'},
                'record_diagnostics': True, 'experimental_recovery': True})
            try:
                self.assertTrue(session.enabled)
                self.assertIs(session.flags['experimental_recovery'], True)
                self.assertTrue(session.screenshots)
                self.assertTrue(session.coordinates)
            finally:
                session.close(timeout=2)

    def test_explicit_artifact_opt_out_disables_only_that_artifact(self):
        with tempfile.TemporaryDirectory() as tmp:
            session = overlay._open_tracking_diagnostics({
                '_diagnostics_root': tmp, 'susu_area': {'id': 'valley'},
                'record_diagnostics': True, 'experimental_recovery': True,
                'diagnostic_screenshots': False})
            try:
                self.assertFalse(session.screenshots)
                self.assertTrue(session.coordinates)
            finally:
                session.close(timeout=2)


if __name__ == '__main__':
    unittest.main()
