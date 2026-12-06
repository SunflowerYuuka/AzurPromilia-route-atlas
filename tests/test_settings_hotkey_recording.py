"""Drive the real settings dialog through synthetic Tk events; no windows or hooks."""
from copy import deepcopy
import tkinter as tk
from types import SimpleNamespace
import unittest
from unittest.mock import Mock, patch

import settings_ui
from test_themed_settings import Notebook, ThemeSession, Widget


class FocusWidget(Widget):
    def focus_set(self):
        root = self
        while root.parent is not None:
            root = root.parent
        previous = getattr(root, 'focused', None)
        root.focused = self
        if previous is not None and previous is not self:
            for callback in getattr(previous, 'bindings', {}).get('<FocusOut>', []):
                callback(SimpleNamespace(widget=previous))

    def focus_get(self):
        root = self
        while root.parent is not None:
            root = root.parent
        return getattr(root, 'focused', None)


class HotkeyRecordingTests(unittest.TestCase):
    def setUp(self):
        self.interpreter = tk.Tcl()
        self.root = FocusWidget()
        self.settings = {'theme': 'a', 'game_title': 'old title', 'legacy': True,
                         'keys': {'done': 'F6', 'close': 'F24', 'extension': 'F22'}}
        self.original = deepcopy(self.settings)
        self.save = Mock()
        self.theme = ThemeSession('a')
        widgets = dict.fromkeys(('Frame', 'Button', 'Label', 'Entry', 'Checkbutton', 'Radiobutton'), FocusWidget)
        widgets['Notebook'] = Notebook
        self.enterContext(patch.object(settings_ui, 'ttk', SimpleNamespace(**widgets)))
        self.enterContext(patch.object(settings_ui.tk, 'Toplevel', FocusWidget))
        self.enterContext(patch.object(settings_ui.tk, 'StringVar', self.string_var))
        self.enterContext(patch.object(settings_ui.tk, 'BooleanVar', self.bool_var))
        self.enterContext(patch.object(settings_ui, 'theme_manager', return_value=self.theme))
        self.enterContext(patch.object(settings_ui, 'WINDOWS', True))
        self.errors = self.enterContext(patch.object(settings_ui.messagebox, 'showerror'))
        self.win = settings_ui.configure(self.root, self.settings, self.save)
        self.notebook = next(w for w in self.win.children if isinstance(w, Notebook))
        self.select(settings_ui.SHORTCUTS)
        self.page = self.notebook.pages[settings_ui.SHORTCUTS]
        self.entries = dict(zip(settings_ui.ACTIONS, (w.options['textvariable'] for w in self.page.children
                                                      if 'textvariable' in w.options)))

    def string_var(self, *, master, value, factory=tk.StringVar):
        return factory(self.interpreter, value=value)

    def bool_var(self, *, master, value, factory=tk.BooleanVar):
        return factory(self.interpreter, value=value)

    def buttons(self):
        buttons = [w for w in self.page.children if 'command' in w.options]
        self.assertEqual(len(buttons), len(settings_ui.ACTIONS), 'every shortcut row needs a recording button')
        return dict(zip(settings_ui.ACTIONS, buttons))

    def begin(self, action):
        button = self.buttons()[action]
        button.invoke()
        self.assertIs(self.win.focus_get(), button)
        return button

    def press(self, keysym, state=0, keycode=None, *, target=None):
        if keycode is None:
            native = {'F1': 0x70, 'F2': 0x71, 'F8': 0x77, 'F12': 0x7b,
                      'x': 0x58, 'Q': 0x51, 'Escape': 0x1b}
            keycode = native.get(keysym, 0)
        return self.key_event('<KeyPress>', keysym, state, keycode, target)

    def release(self, keysym):
        return self.key_event('<KeyRelease>', keysym, 0, 0, None)

    def mouse(self, num, state=0, *, target=None):
        widget = target if target is not None else self.win.focus_get()
        event = SimpleNamespace(num=num, state=state, widget=widget, keysym='')
        for owner in (widget, self.win):
            bindings = getattr(owner, 'bindings', {})
            for pattern in ('<ButtonPress>', f'<ButtonPress-{num}>'):
                for callback in bindings.get(pattern, []):
                    if callback(event) == 'break':
                        return 'break'
        return None

    def wheel(self, delta=120):
        widget = self.win.focus_get()
        event = SimpleNamespace(delta=delta, state=0, widget=widget, keysym='')
        for callback in getattr(widget, 'bindings', {}).get('<MouseWheel>', []):
            if callback(event) == 'break':
                return 'break'
        return None

    def key_event(self, sequence, keysym, state, keycode, target):
        widget = target if target is not None else self.win.focus_get()
        event = SimpleNamespace(keysym=keysym, state=state, keycode=keycode, widget=widget)
        for owner in (widget, self.win):
            bindings = getattr(owner, 'bindings', {})
            pattern = '<Escape>' if sequence == '<KeyPress>' and keysym == 'Escape' and '<Escape>' in bindings else sequence
            for callback in bindings.get(pattern, []):
                if callback(event) == 'break':
                    return 'break'
        return None

    def select(self, tab):
        self.notebook.select(self.notebook.pages[tab])
        for callback in self.notebook.bindings['<<NotebookTabChanged>>']:
            callback(SimpleNamespace(widget=self.notebook))

    def footer(self, label):
        return next(w for frame in self.win.children for w in frame.children if w.options.get('text') == label)

    def status(self):
        return ' '.join(w.options.get('text', '') for w in self.page.children)

    def test_f1_is_staged_then_saved_without_removing_legacy_values(self):
        self.begin('done')
        self.assertEqual(self.press('F1'), 'break')
        self.assertEqual(self.entries['done'].get(), 'F1')
        self.assertEqual(self.settings, self.original)
        self.save.assert_not_called()
        self.footer('保存').invoke()
        self.assertEqual(self.settings['keys']['done'], 'F1')
        self.assertEqual(self.settings['keys']['close'], 'F24')
        self.assertEqual(self.settings['keys']['extension'], 'F22')
        self.assertTrue(self.settings['legacy'])
        self.save.assert_called_once_with()

    def test_modifier_keys_wait_for_main_key_and_windows_state_is_normalized(self):
        self.begin('done')
        self.assertEqual(self.press('Control_L'), 'break')
        self.assertEqual(self.entries['done'].get(), 'F6')
        self.press('Alt_L', state=0x4)
        self.press('F1', state=0x20004)
        self.assertEqual(self.entries['done'].get(), 'Ctrl+Alt+F1')
        self.begin('skip')
        self.press('exclam', state=0x5, keycode=ord('1'))
        self.assertEqual(self.entries['skip'].get(), 'Ctrl+Shift+1')
        self.begin('undo')
        self.press('Win_L')
        self.press('F8')
        self.assertEqual(self.entries['undo'].get(), 'Win+F8')

    def test_released_win_key_and_num_lock_do_not_change_the_next_binding(self):
        self.begin('done')
        self.press('Win_L')
        self.release('Win_L')
        self.press('F1', state=0x0008)
        self.assertEqual(self.entries['done'].get(), 'F1')

    def test_escape_cancels_recording_without_discarding_other_draft_edits(self):
        self.entries['undo'].set('F2')
        self.begin('done')
        self.assertEqual(self.press('Escape'), 'break')
        self.assertEqual(self.press('Escape'), 'break', 'held Escape must not close the dialog')
        self.release('Escape')
        self.press('F1')
        self.assertFalse(self.win.destroyed)
        self.assertEqual(self.entries['done'].get(), 'F6')
        self.assertEqual(self.entries['undo'].get(), 'F2')
        self.footer('取消').invoke()
        self.assertEqual(self.settings, self.original)
        self.save.assert_not_called()

    def test_conflict_and_reserved_keys_leave_draft_intact_and_allow_retry(self):
        self.entries['skip'].set('sHiFt+cTrL+x')
        self.begin('done')
        self.press('x', state=0x5)
        self.assertIn('跳过', self.status())
        self.assertIn('冲突', self.status())
        self.assertEqual(self.entries['done'].get(), 'F6')
        for key, state in (('F12', 0), ('Q', 0x5)):
            with self.subTest(key=key):
                self.press(key, state=state)
                self.assertIn('保留', self.status())
                self.assertEqual(self.entries['done'].get(), 'F6')
        self.press('F1')
        self.assertEqual(self.entries['done'].get(), 'F1')
        self.assertEqual(self.entries['skip'].get(), 'sHiFt+cTrL+x')

    def test_close_can_record_reserved_exit_when_not_used_by_another_action(self):
        self.begin('close')
        self.press('F12')
        self.assertEqual(self.entries['close'].get(), 'F12')

    def test_windows_rejects_numpad_key_even_when_tk_labels_it_as_a_digit(self):
        self.begin('done')
        self.assertEqual(self.press('1', state=0x8, keycode=0x61), 'break')  # VK_NUMPAD1
        self.assertEqual(self.entries['done'].get(), 'F6')
        self.assertIn('不支持', self.status())
        self.press('1', keycode=0x31)  # Top-row 1
        self.assertEqual(self.entries['done'].get(), '1')

    def test_windows_function_key_uses_native_code_not_localized_label(self):
        self.begin('done')
        self.press('??', keycode=0x70)  # VK_F1
        self.assertEqual(self.entries['done'].get(), 'F1')

    def test_windows_system_reservations_are_explained_without_disabling_manual_edit(self):
        self.assertIn('Windows', self.status())
        self.assertIn('系统保留', self.status())
        self.entries['done'].set('Win+R')
        self.footer('保存').invoke()
        self.assertEqual(self.settings['keys']['done'], 'Win+R')

    def test_unsupported_key_is_not_inserted_or_reported_as_raw_text(self):
        self.begin('done')
        self.assertEqual(self.press('UnsupportedKey'), 'break')
        self.assertNotIn('UnsupportedKey', self.status())
        self.assertEqual(self.entries['done'].get(), 'F6')
        self.press('F2')
        self.assertEqual(self.entries['done'].get(), 'F2')

    def test_focus_loss_disarms_recording_and_ignores_late_events(self):
        button = self.begin('done')
        FocusWidget(self.root).focus_set()
        self.press('F1', target=button)
        button.focus_set()
        self.press('F2')
        self.assertEqual(self.entries['done'].get(), 'F6')

    def test_tab_change_disarms_recording(self):
        self.begin('done')
        self.select(settings_ui.APPEARANCE)
        self.select(settings_ui.SHORTCUTS)
        self.press('F1')
        self.assertEqual(self.entries['done'].get(), 'F6')

    def test_recording_and_other_edits_survive_failed_save_then_cancel(self):
        self.begin('done')
        self.press('F1')
        title = next(w.options['textvariable'] for w in self.notebook.pages[settings_ui.POSITIONING].children
                     if 'textvariable' in w.options)
        title.set('new title')
        self.save.side_effect = OSError('unavailable')
        self.footer('保存').invoke()
        self.assertEqual(self.settings, self.original)
        self.assertEqual(self.entries['done'].get(), 'F1')
        self.assertEqual(title.get(), 'new title')
        self.errors.assert_called_once()
        self.footer('取消').invoke()
        self.assertEqual(self.settings, self.original)

    def test_mouse_side_buttons_record_with_modifier_combinations(self):
        self.begin('done')
        self.assertEqual(self.mouse(4), 'break')
        self.assertEqual(self.entries['done'].get(), 'MouseButton4')
        self.begin('skip')
        self.mouse(5, state=0x5)  # Ctrl + Shift
        self.assertEqual(self.entries['skip'].get(), 'Ctrl+Shift+MouseButton5')
        self.begin('undo')
        self.mouse(4, state=0x20004)  # Ctrl + Alt
        self.assertEqual(self.entries['undo'].get(), 'Ctrl+Alt+MouseButton4')
        self.footer('保存').invoke()
        self.assertEqual(self.settings['keys']['done'], 'MouseButton4')
        self.assertEqual(self.settings['keys']['skip'], 'Ctrl+Shift+MouseButton5')
        self.assertEqual(self.settings['keys']['undo'], 'Ctrl+Alt+MouseButton4')
        self.save.assert_called_once_with()

    def test_left_right_middle_and_wheel_are_not_recorded(self):
        self.begin('done')
        for num in (1, 2, 3):
            with self.subTest(num=num):
                self.assertIsNone(self.mouse(num))
        self.assertIsNone(self.wheel())
        self.assertEqual(self.entries['done'].get(), 'F6')
        self.assertEqual(self.mouse(5), 'break', 'ignored buttons must not disarm recording')
        self.assertEqual(self.entries['done'].get(), 'MouseButton5')

    def test_mouse_side_button_conflict_is_reported_and_retry_works(self):
        self.entries['skip'].set('MouseButton4')
        self.begin('done')
        self.mouse(4)
        self.assertIn('冲突', self.status())
        self.assertEqual(self.entries['done'].get(), 'F6')
        self.mouse(5)
        self.assertEqual(self.entries['done'].get(), 'MouseButton5')

    def test_mouse_side_button_records_when_pointer_is_outside_the_button(self):
        self.begin('done')
        elsewhere = FocusWidget(self.page)
        self.assertIsNone(self.mouse(1, target=elsewhere))
        self.assertEqual(self.mouse(4, target=elsewhere), 'break')
        self.assertEqual(self.entries['done'].get(), 'MouseButton4')

    def test_manual_mouse_xbutton_alias_is_saved(self):
        self.entries['done'].set('XButton1')
        self.footer('保存').invoke()
        self.assertEqual(self.settings['keys']['done'], 'XButton1')
        self.save.assert_called_once_with()
