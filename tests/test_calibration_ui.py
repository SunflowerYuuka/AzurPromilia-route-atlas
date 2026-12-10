"""Headless tests for the in-settings guided rare Kibo calibration wizard.

Every Tk widget and dialog is faked: no Tk root, window, canvas or modal loop
is ever created, no file picker opens, and no real screenshot or game window is
touched.  The tests only pin the wiring the settings dialog relies on:

* the sounds page exposes a guided button instead of a JSON file picker,
* capture reuses the injected window API and only the client area,
* canvas frames are mapped back to physical client pixels,
* cancel (and error) leave the previous calibration path untouched,
* success hands the exact physical boxes to the core writer and local folder.
"""
import _tkinter
import tkinter as tk
from pathlib import Path
from tempfile import TemporaryDirectory
from types import SimpleNamespace
import unittest
from unittest.mock import Mock, patch

import numpy as np

import calibration_ui
import error_log
import settings_ui
from theme import theme_for


class Widget:
    """Stand-in for a Tk widget; records layout, bindings and destruction."""

    def __init__(self, parent=None, **options):
        self.parent, self.options = parent, options
        self.children, self.pack_order = [], []
        self.protocols, self.states, self.bindings = {}, set(), {}
        self.destroyed = False
        self.after_calls = []
        if parent is not None:
            parent.children.append(self)

    def pack(self, **options):
        self.options['packing'] = options
        if self.parent is not None:
            self.parent.pack_order.append(self)

    def grid(self, **_):
        pass

    def columnconfigure(self, *_args, **_kwargs):
        pass

    def title(self, _):
        pass

    def transient(self, _):
        pass

    def grab_set(self):
        pass

    def lift(self):
        pass

    def bind(self, event, callback, add=None):
        self.bindings.setdefault(event, []).append(callback)

    def after(self, delay, callback):
        self.after_calls.append((delay, callback))
        return len(self.after_calls)

    def after_cancel(self, _):
        pass

    def enable_traversal(self):
        pass

    def configure(self, **options):
        self.options.update(options)

    def cget(self, key):
        return self.options.get(key)

    def protocol(self, event, command):
        self.protocols[event] = command

    def winfo_exists(self):
        return not self.destroyed

    def destroy(self):
        self.destroyed = True
        if self.parent is not None and self in self.parent.children:
            self.parent.children.remove(self)

    def state(self, states):
        self.states.update(states)

    def invoke(self):
        if 'disabled' in self.states:
            return
        if 'value' in self.options:
            self.options['variable'].set(self.options['value'])
        elif 'variable' in self.options:
            variable = self.options['variable']
            variable.set(not variable.get())
        command = self.options.get('command')
        if command is not None:
            command()


class Canvas(Widget):
    """Canvas double: keeps the screenshot image and every drawn frame."""

    def __init__(self, parent=None, **options):
        super().__init__(parent, **options)
        self.images, self.rectangles, self.items = [], {}, {}
        self._next = 0

    def create_image(self, x, y, **options):
        self.images.append((x, y, options))
        return 'image'

    def create_rectangle(self, x0, y0, x1, y1, **options):
        self._next += 1
        self.rectangles[self._next] = [x0, y0, x1, y1]
        self.items[self._next] = dict(options)
        return self._next

    def coords(self, item, *values):
        self.rectangles[item] = list(values)

    def itemconfigure(self, item, **options):
        self.items[item].update(options)

    def delete(self, *items):
        for item in items:
            self.rectangles.pop(item, None)
            self.items.pop(item, None)


class Notebook(Widget):
    def __init__(self, parent, **options):
        super().__init__(parent, **options)
        self.pages, self.selected = {}, None

    def add(self, page, *, text):
        self.pages[text] = page
        if self.selected is None:
            self.selected = page

    def select(self, page=None):
        if page is not None:
            self.selected = page
        return self.selected


class ThemeSession:
    def __init__(self, saved):
        self.set_theme(saved)

    def set_theme(self, theme_id):
        self.current = theme_for(theme_id)

    def bind(self, widget, render):
        render(self.current)


class HeadlessTest(unittest.TestCase):
    """Force Tcl-only interpreters so no test can open a real Tk window."""

    def setUp(self):
        create = _tkinter.create

        def tcl_only(*args, **kwargs):
            # ``_tkinter.create(..., useTk, ...)``: the 6th argument is useTk.
            if len(args) >= 6:
                args = args[:5] + (False,) + args[6:]
            else:
                kwargs['useTk'] = False
            return create(*args, **kwargs)

        self.enterContext(patch.object(_tkinter, 'create', side_effect=tcl_only))


class CoordinateTests(HeadlessTest):
    def test_scaled_canvas_frames_map_back_to_physical_client_pixels(self):
        self.assertEqual(calibration_ui.display_scale((1920, 1080), limit=(960, 540)), .5)
        self.assertEqual(calibration_ui.canvas_box_to_client((100, 60, 500, 360), .5, (1920, 1080)),
                         (200, 120, 800, 600))
        # A client that already fits is shown at 1:1 with no surprise rescale.
        self.assertEqual(calibration_ui.display_scale((640, 480)), 1.0)
        self.assertEqual(calibration_ui.canvas_box_to_client((20, 30, 300, 200), 1.0, (640, 480)),
                         (20, 30, 280, 170))

    def test_frames_are_clamped_to_the_client_and_empty_frames_are_rejected(self):
        self.assertEqual(calibration_ui.canvas_box_to_client((-40, -10, 100, 80), 1.0, (640, 480)),
                         (0, 0, 100, 80))
        self.assertEqual(calibration_ui.canvas_box_to_client((100, 80, 20, 40), 1.0, (640, 480)),
                         (20, 40, 80, 40))
        for box in ((10, 10, 10, 80), (10, 10, 80, 10)):
            with self.subTest(box=box), self.assertRaises(ValueError):
                calibration_ui.canvas_box_to_client(box, 1.0, (640, 480))
        for client in ((0, 480), (640, 0)):
            with self.subTest(client=client), self.assertRaises(ValueError):
                calibration_ui.display_scale(client)


class WindowCaptureTests(HeadlessTest):
    def api(self, foreground=77):
        return SimpleNamespace(
            client_geometry=Mock(return_value=((640, 480), (10, 20))),
            window_title=Mock(return_value='QA Game'),
            window_identity=Mock(return_value=(r'c:\game\qa.exe', 7, 9)),
            grab_client_roi=Mock(return_value=np.full((480, 640, 3), 7, np.uint8)),
            foreground=Mock(return_value=foreground))

    def test_capture_uses_the_injected_window_api_and_only_the_client_area(self):
        api, target = self.api(), SimpleNamespace(hwnd=77)
        capture = calibration_ui.capture_client(target, api)
        api.client_geometry.assert_called_once_with(77)
        api.window_title.assert_called_once_with(77)
        api.window_identity.assert_called_once_with(77)
        api.grab_client_roi.assert_called_once_with(77, 0, 0, 640, 480)
        self.assertEqual(capture.client_size, (640, 480))
        self.assertEqual(capture.window_title, 'QA Game')
        self.assertEqual(capture.window_executable, r'c:\game\qa.exe')
        self.assertEqual(capture.screenshot.shape, (480, 640, 3))

    def test_capture_refuses_a_background_window_before_reading_any_pixels(self):
        api, target = self.api(foreground=78), SimpleNamespace(hwnd=77)
        with self.assertRaises(ValueError) as raised:
            calibration_ui.capture_client(target, api)
        self.assertIn('前台', str(raised.exception))
        api.grab_client_roi.assert_not_called()
        api.client_geometry.assert_not_called()

    def test_capture_refuses_a_window_without_a_readable_identity(self):
        api, target = self.api(), SimpleNamespace(hwnd=77)
        api.window_identity.return_value = None
        with self.assertRaises(ValueError):
            calibration_ui.capture_client(target, api)
        api.grab_client_roi.assert_not_called()


class GuidedDialogTests(HeadlessTest):
    def setUp(self):
        super().setUp()
        self.root = Widget()
        self.enterContext(patch.object(calibration_ui, 'tk', SimpleNamespace(
            Toplevel=Widget, Canvas=Canvas, TclError=tk.TclError)))
        self.enterContext(patch.object(calibration_ui, 'ttk', SimpleNamespace(
            Frame=Widget, Label=Widget, Button=Widget)))
        self.photo = Mock(name='photo')
        self.enterContext(patch.object(calibration_ui, '_photo', return_value=self.photo))
        self.show_error = self.enterContext(patch.object(calibration_ui.error_log, 'show_error'))

    def open_dialog(self, destination, client=(1920, 1080)):
        screenshot = np.zeros((client[1], client[0], 3), np.uint8)
        capture = calibration_ui.Capture(screenshot, client, 'QA Game', r'c:\game\qa.exe')
        self.create = Mock(return_value=destination)
        dialog = calibration_ui.GuidedCalibration(
            self.root, capture, destination=destination, create=self.create)
        dialog.open()
        return dialog

    def canvas(self, dialog, physical, scale=None):
        scale = dialog.scale if scale is None else scale
        return tuple(value*scale for value in physical)

    def test_confirm_maps_scaled_frames_and_hands_exact_parameters_to_core(self):
        with TemporaryDirectory() as tmp:
            destination = Path(tmp)/'rare-kibo-calibration'/'rare.json'
            dialog = self.open_dialog(destination)
            self.assertLess(dialog.scale, 1.0)
            self.assertEqual(dialog.display_size, (900, 506))
            self.assertEqual(len(dialog.canvas.images), 1)
            self.assertIn('1024', dialog.status.options['text'])
            self.assertTrue(dialog.select_viewport(
                self.canvas(dialog, (200, 100, 1000, 600))))
            self.assertEqual(dialog.viewport_box, (200, 100, 800, 500))
            self.assertTrue(dialog.select_icon(self.canvas(dialog, (300, 200, 324, 224))))
            self.assertEqual(dialog.icon_box, (300, 200, 24, 24))
            with patch('rare_kibo.calibration_status',
                       return_value=SimpleNamespace(state='ready', detail='ok')):
                self.assertTrue(dialog.confirm())
            self.create.assert_called_once()
            args, kwargs = self.create.call_args
            self.assertEqual(args, (destination,))
            self.assertIs(kwargs['screenshot'], dialog.capture.screenshot)
            self.assertEqual(kwargs['client_size'], (1920, 1080))
            self.assertEqual(kwargs['window_title'], 'QA Game')
            self.assertEqual(kwargs['window_executable'], r'c:\game\qa.exe')
            self.assertEqual(kwargs['viewport_box'], (200, 100, 800, 500))
            self.assertEqual(kwargs['icon_box'], (300, 200, 24, 24))
            self.assertIn('24×24', kwargs['positive_evidence'])
            self.assertTrue(kwargs['negative_evidence'].strip())
            self.assertEqual(dialog.result, destination)
            self.assertTrue(dialog.win.destroyed)
            self.assertTrue(destination.parent.is_dir())

    def test_icon_must_stay_inside_the_viewport_and_viewport_within_scan_limits(self):
        with TemporaryDirectory() as tmp:
            destination = Path(tmp)/'rare.json'
            dialog = self.open_dialog(destination)
            self.assertFalse(dialog.select_viewport(self.canvas(dialog, (0, 0, 1920, 1080))))
            self.assertIsNone(dialog.viewport_box)
            self.assertTrue(dialog.select_viewport(self.canvas(dialog, (200, 100, 1000, 600))))
            self.assertFalse(dialog.select_icon(self.canvas(dialog, (1200, 100, 1224, 124))))
            self.assertIsNone(dialog.icon_box)
            self.assertFalse(dialog.confirm())
            self.create.assert_not_called()
            self.assertIsNone(dialog.result)

    def test_cancel_destroys_the_frame_but_keeps_the_previous_state_and_writes_nothing(self):
        with TemporaryDirectory() as tmp:
            destination = Path(tmp)/'rare-kibo-calibration'/'rare.json'
            dialog = self.open_dialog(destination)
            self.assertTrue(dialog.select_viewport(self.canvas(dialog, (200, 100, 1000, 600))))
            self.assertTrue(dialog.select_icon(self.canvas(dialog, (300, 200, 324, 224))))
            dialog.cancel()
            self.assertTrue(dialog.win.destroyed)
            self.assertIsNone(dialog.result)
            self.create.assert_not_called()
            self.assertFalse(destination.parent.exists())


class RunTests(HeadlessTest):
    def setUp(self):
        super().setUp()
        self.root = Widget()

    def capture(self):
        return calibration_ui.Capture(
            np.zeros((480, 640, 3), np.uint8), (640, 480), 'QA Game', r'c:\game\qa.exe')

    def test_run_captures_the_client_closes_the_target_and_returns_the_saved_path(self):
        with TemporaryDirectory() as tmp:
            target = SimpleNamespace(hwnd=77, close=Mock())
            choose = Mock(return_value=target)
            capture = self.capture()
            with (patch.object(calibration_ui, 'capture_foreground_client', return_value=capture),
                  patch.object(calibration_ui, 'GuidedCalibration') as dialog_class,
                  patch.object(calibration_ui.error_log, 'data_root', return_value=tmp)):
                dialog = dialog_class.return_value
                saved = Path(tmp)/'rare-kibo-calibration'/'rare.json'
                dialog.block.return_value = saved
                result = calibration_ui.run_guided_calibration(self.root, choose_target=choose)
        choose.assert_called_once_with(self.root)
        target.close.assert_called_once_with()
        dialog_class.assert_called_once_with(
            self.root, capture, destination=Path(tmp)/'rare-kibo-calibration'/'rare.json')
        dialog.open.assert_called_once_with()
        dialog.block.assert_called_once_with()
        self.assertEqual(result, saved)

    def test_cancelled_foreground_wait_returns_none_without_opening_the_wizard(self):
        target = SimpleNamespace(hwnd=77, close=Mock())
        with (patch.object(calibration_ui, 'capture_foreground_client', return_value=None),
              patch.object(calibration_ui, 'GuidedCalibration') as dialog_class):
            result = calibration_ui.run_guided_calibration(
                self.root, choose_target=Mock(return_value=target))
        self.assertIsNone(result)
        target.close.assert_called_once_with()
        dialog_class.assert_not_called()

    def test_capture_error_is_reported_after_cleanup(self):
        target = SimpleNamespace(hwnd=77, close=Mock())
        with (patch.object(calibration_ui, 'capture_foreground_client',
                           side_effect=ValueError('游戏窗口不在前台')),
              patch.object(calibration_ui.error_log, 'show_error') as show):
            result = calibration_ui.run_guided_calibration(
                self.root, choose_target=Mock(return_value=target))
        self.assertIsNone(result)
        target.close.assert_called_once_with()
        show.assert_called_once()


class SettingsTests(HeadlessTest):
    def setUp(self):
        super().setUp()
        self.interpreter = tk.Tcl()  # useTk=False: no window, display or focus
        self.assertFalse(self.interpreter.call('info', 'commands', 'wm'))
        self.root = Widget()
        self.settings = {'theme': 'a'}
        self.theme = ThemeSession('a')
        self.save = Mock()
        self.choose = Mock(name='choose_target')
        widget_types = {kind: Widget for kind in
                        ('Frame', 'Button', 'Label', 'Entry', 'Checkbutton', 'Radiobutton')}
        widget_types['Notebook'] = Notebook
        self.enterContext(patch.object(settings_ui, 'ttk', SimpleNamespace(**widget_types)))
        self.enterContext(patch.object(settings_ui, 'tk', SimpleNamespace(
            Toplevel=Widget, TclError=tk.TclError,
            StringVar=lambda **kw: tk.StringVar(self.interpreter, value=kw['value']),
            BooleanVar=lambda **kw: tk.BooleanVar(self.interpreter, value=kw['value']))))
        self.enterContext(patch.object(settings_ui, 'theme_manager',
                                       return_value=self.theme, create=True))
        self.enterContext(patch.object(settings_ui.messagebox, 'showerror'))
        self.calibration_status = self.enterContext(patch.object(
            settings_ui, 'calibration_status',
            return_value=SimpleNamespace(state='ready', detail='校准已加载。')))
        self.enterContext(patch.object(
            settings_ui, 'calibration_source',
            side_effect=lambda value: (value, '设置 → 提示音' if value else '')))
        self.run_guided = self.enterContext(patch.object(
            settings_ui.calibration_ui, 'run_guided_calibration'))

    def open(self):
        return settings_ui.configure(
            self.root, self.settings, self.save, choose_target=self.choose)

    def descendants(self, widget):
        for child in widget.children:
            yield child
            yield from self.descendants(child)

    def control(self, parent, text):
        matches = [w for w in self.descendants(parent) if w.options.get('text') == text]
        self.assertEqual(len(matches), 1, text)
        return matches[0]

    def notebook(self, win):
        return next(w for w in win.children if isinstance(w, Notebook))

    def page(self, win, name):
        return self.notebook(win).pages[name]

    def test_sounds_page_uses_a_guided_button_and_never_asks_for_a_json_file(self):
        win = self.open()
        sounds = self.page(win, '提示音')
        texts = [w.options.get('text', '') for w in self.descendants(sounds)]
        self.assertIn('引导校准', texts)
        self.assertIn('检查状态', texts)
        self.assertNotIn('选择校准文件', texts)
        # The calibration path is app-managed: only the WAV entry is editable.
        textvariables = [w.options['textvariable'] for w in self.descendants(sounds)
                         if 'textvariable' in w.options]
        self.assertEqual(len(textvariables), 1)
        with patch.object(settings_ui.filedialog, 'askopenfilename') as chooser:
            self.run_guided.return_value = None
            self.control(win, '引导校准').invoke()
            chooser.assert_not_called()
        self.run_guided.assert_called_once_with(win, choose_target=self.choose)

    def test_guided_calibration_is_disabled_without_windows(self):
        with patch.object(settings_ui, 'WINDOWS', False):
            win = self.open()
            button = self.control(win, '引导校准')
            self.assertIn('disabled', button.states)
            button.invoke()
            self.run_guided.assert_not_called()

    def test_hint_separates_precalibration_from_the_locked_foreground_mode(self):
        win = self.open()
        sounds = self.page(win, '提示音')
        hint = next(w for w in self.descendants(sounds)
                    if '预校准' in w.options.get('text', ''))
        self.assertNotIn('disabled', self.control(win, '引导校准').states)
        self.control(win, '稀有奇波提示音').invoke()
        self.assertIn('下一次导航会锁定前台兼容取景', hint.options['text'])
        self.assertNotIn('预校准', hint.options['text'])

    def test_success_replaces_the_internal_path_while_cancel_and_error_keep_it(self):
        self.settings['rare_kibo_calibration'] = r'C:\old\rare.json'
        saved = Path(r'C:\new\rare.json')
        win = self.open()
        self.run_guided.return_value = saved
        self.control(win, '引导校准').invoke()
        self.calibration_status.assert_called_with(str(saved), source='设置 → 提示音')
        self.control(win, '保存').invoke()
        self.assertEqual(self.settings['rare_kibo_calibration'], str(saved))

        cancelled = self.open()
        self.run_guided.return_value = None
        self.control(cancelled, '引导校准').invoke()
        self.control(cancelled, '保存').invoke()
        self.assertEqual(self.settings['rare_kibo_calibration'], str(saved))

        failed = self.open()
        self.run_guided.side_effect = ValueError('capture failed')
        with patch('error_log.show_error') as show:
            self.control(failed, '引导校准').invoke()
        show.assert_called_once()
        self.control(failed, '保存').invoke()
        self.assertEqual(self.settings['rare_kibo_calibration'], str(saved))


if __name__ == '__main__':
    unittest.main()
