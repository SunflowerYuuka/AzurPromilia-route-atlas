"""Auxiliary button appearance, with Pillow pixels and mocked Tk boundaries only."""
import unittest
from tkinter import simpledialog
from types import SimpleNamespace
from unittest.mock import Mock, patch

from PIL import Image, ImageColor

import overlay
import point_editor
from theme import theme_for


class AuxiliaryButtonCornersTest(unittest.TestCase):
    def test_hud_primary_and_secondary_actions_use_same_curved_outline(self):
        canvas = Mock()
        palette = theme_for('b')
        box = (3, 10, 160, 40)
        overlay._hud_action(canvas, box, palette, 'view', primary=True)
        overlay._hud_action(canvas, box, palette, 'interact')
        primary, secondary = canvas.create_polygon.call_args_list
        self.assertTrue(primary.kwargs['smooth'], 'the primary image action must not have cut corners')
        self.assertTrue(secondary.kwargs['smooth'])
        self.assertEqual(primary.args, secondary.args)
        for call, tag, fill, hover in ((primary, 'act:view', palette.accent, palette.primary_hover),
                                       (secondary, 'act:interact', palette.surface, palette.hover)):
            self.assertEqual(call.kwargs['tags'], (tag,))
            self.assertEqual(call.kwargs['fill'], fill)
            self.assertEqual(call.kwargs['activefill'], hover)

    def test_stop_retains_native_button_and_live_parent_colored_faces(self):
        root = Mock()
        stop = Mock()
        button = Mock()
        manager = Mock(current=theme_for('a'))
        renders = {}
        manager.bind.side_effect = lambda widget, paint: (renders.update({widget: paint}), paint(manager.current))
        overlays = [Mock(), Mock(), stop]
        close = Mock()
        with (patch.object(overlay, 'tk', SimpleNamespace(Canvas=Mock(), Button=Mock(),
                                                          Label=Mock(return_value=button))),
              patch.object(overlay, 'WINDOWS', True),  # Exercise the key-color branch on mock windows.
              patch.object(overlay, 'theme_manager', return_value=manager),
              patch.object(overlay, 'threading', SimpleNamespace(Thread=Mock(), Event=Mock())),
              patch.object(overlay, '_open_tracking_diagnostics', return_value=None),
              patch.object(overlay.ImageTk, 'PhotoImage', side_effect=lambda image, **_: image),
              patch.multiple(overlay.Navigator, _window=Mock(side_effect=overlays), _show=Mock(), _bounds=Mock(),
                             _tick=Mock(), _draw=Mock(), close=close)):
            nav = overlay.Navigator(root, {'points': []}, Image.new('RGB', (40, 40)), None, None, None,
                                    {}, target=Mock())

            ctor = overlay.tk.Label.call_args
            self.assertEqual(ctor.args, (stop,))
            self.assertFalse(ctor.kwargs['takefocus'])
            self.assertEqual(overlay.Navigator._window.call_args.args, ('155x42-12+12',))
            button.pack.assert_called_once_with(fill='both', expand=True)
            self.assertEqual(stop.attributes.call_args.args, ('-transparentcolor', '#fa01fa'))
            stop.attributes.reset_mock()  # Painting must not change layered window attributes.
            nav.hud.attributes.assert_called_once_with('-transparentcolor', '#fa01fa')
            self.assertEqual(overlay.tk.Canvas.call_args.kwargs['bg'], '#fa01fa')

            self.assertIn(button, renders, 'the stop button must receive live palette updates')
            bindings = {call.args[0]: call.args[1] for call in button.bind.call_args_list}
            options = dict(ctor.kwargs)
            original_pixels = None
            for palette in (theme_for('a'), theme_for('b'), theme_for('c'), theme_for('d')):
                with self.subTest(theme=palette.id):
                    button.configure.reset_mock()
                    renders[button](palette)
                    for call in button.configure.call_args_list:
                        options.update(call.kwargs)
                    self.assertEqual(options.get('compound'), 'center', 'Tk must paint the original native label over the face')
                    self.assertEqual(options.get('bg'), palette.paper)
                    self.assertEqual(options.get('activebackground'), palette.paper)
                    self.assertEqual(options.get('fg'), palette.accent_text)
                    self.assertEqual(options.get('activeforeground'), palette.accent_text)
                    stop.configure.assert_called_with(bg=palette.paper)
                    self.assertFalse(stop.attributes.called)
                    image = options['image']
                    self.assertEqual(image.size, (155, 42))
                    paper, accent = map(ImageColor.getrgb, (palette.paper, palette.accent))
                    self.assertEqual([image.getpixel((x, y)) for x, y in ((0, 0), (154, 0), (0, 41), (154, 41))],
                                     [paper] * 4)
                    self.assertEqual(image.getpixel((75, 20)), accent)
                    self.assertEqual(image.getpixel((75, 1)), paper, 'allow room for Tk’s native pressed displacement')
                    self.assertEqual(image.getpixel((75, 40)), paper)
                    self.assertNotEqual(image.getpixel((4, 4)), paper, 'render should include antialiased edge pixels')
                    bindings['<Enter>'](SimpleNamespace(state=0))
                    hover = button.configure.call_args.kwargs['image']
                    self.assertEqual(hover.getpixel((0, 0)), paper)
                    self.assertEqual(hover.getpixel((75, 20)), ImageColor.getrgb(palette.primary_hover))

                    bindings['<ButtonPress-1>'](None)
                    pressed = button.configure.call_args.kwargs['image']
                    self.assertEqual(pressed.getpixel((75, 20)), ImageColor.getrgb(palette.primary_pressed))
                    self.assertEqual(pressed.getpixel((75, 40)), paper)
                    renders[button](palette)
                    pressed = button.configure.call_args.kwargs['image']
                    self.assertEqual(pressed.getpixel((75, 20)), ImageColor.getrgb(palette.primary_pressed))
                    bindings['<Leave>'](None)
                    self.assertEqual(button.configure.call_args.kwargs['image'].tobytes(), image.tobytes())
                    bindings['<Enter>'](SimpleNamespace(state=0x100))  # Pointer re-enters with button 1 held.
                    self.assertIs(button.configure.call_args.kwargs['image'], pressed)
                    bindings['<ButtonRelease-1>'](None)
                    self.assertEqual(button.configure.call_args.kwargs['image'].tobytes(), hover.tobytes())
                    bindings['<ButtonPress-1>'](None)
                    bindings['<Leave>'](None)
                    bindings['<ButtonRelease-1>'](None)  # Implicit grab may deliver the outside release.
                    self.assertEqual(button.configure.call_args.kwargs['image'].tobytes(), image.tobytes())
                    bindings['<Enter>'](SimpleNamespace(state=0x100))  # Another press began outside the widget.
                    self.assertEqual(button.configure.call_args.kwargs['image'].tobytes(), hover.tobytes())
                    bindings['<ButtonPress-1>'](None)
                    bindings['<Leave>'](None)
                    bindings['<Enter>'](SimpleNamespace(state=0))  # No release was delivered; clear stale pressed art.
                    self.assertEqual(button.configure.call_args.kwargs['image'].tobytes(), hover.tobytes())
                    bindings['<Leave>'](None)
                    self.assertEqual(button.configure.call_args.kwargs['image'].tobytes(), image.tobytes())
                    close.assert_not_called()  # Tk's class binding, not an art callback, owns invocation.
                    if original_pixels is None:
                        original_pixels = image.tobytes()
                    else:
                        self.assertNotEqual(image.tobytes(), original_pixels)
            nav._view()
            button.configure.assert_called_with(text='无参考图 · 停止导航')

    def test_hud_reference_view_margins_follow_live_paper_color(self):
        win = Mock()
        manager = Mock()
        manager.bind.side_effect = lambda widget, paint: paint(theme_for('b'))
        nav = object.__new__(overlay.Navigator)
        nav.root, nav.viewer = Mock(), None
        nav._target = lambda: (0, {'name': 'image', 'images': ['mock-only']})
        nav.stop_button, nav.session = Mock(), Mock()
        nav.image_path = lambda path: path
        dummy = Mock()
        with (patch.object(overlay, 'tk', SimpleNamespace(Toplevel=Mock(return_value=win))),
              patch.object(overlay, 'ttk', SimpleNamespace(Frame=dummy, Label=dummy, Button=dummy)),
              patch.object(overlay, 'theme_manager', return_value=manager),
              patch.object(overlay.Image, 'open', side_effect=OSError('mock-only')),
              patch.object(overlay.error_log, 'show_error') as show_error,
              patch.object(nav, '_raise_stop')):
            nav._view()
        show_error.assert_not_called()
        win.configure.assert_any_call(background='#17213a')
        manager.bind.call_args.args[1](theme_for('c'))
        win.configure.assert_any_call(background='#fff2de')

    def test_point_editor_dialogs_follow_live_paper_color(self):
        parent, win = Mock(), Mock()
        manager = Mock()
        manager.bind.side_effect = lambda widget, paint: paint(theme_for('b'))
        dummy = Mock()
        win.winfo_screenwidth.return_value = 1920
        win.winfo_screenheight.return_value = 1080
        dialogs = {
            'editor': lambda: point_editor.edit_point(parent, dict(name='point', note='', images=[]), None, None),
            'preview': lambda: point_editor.preview(parent, ['mock-only']),
        }
        for name, build in dialogs.items():
            with self.subTest(dialog=name):
                win.reset_mock()
                with (patch.object(point_editor, 'tk', SimpleNamespace(Toplevel=Mock(return_value=win), StringVar=dummy,
                                                                      Text=dummy, Listbox=dummy)),
                      patch.object(point_editor, 'ttk', SimpleNamespace(Frame=dummy, Label=dummy, Entry=dummy, Button=dummy)),
                      patch.object(point_editor, 'theme_manager', create=True, new=Mock(return_value=manager)),
                      patch.object(point_editor.Image, 'open') as read,
                      patch.object(point_editor.ImageTk, 'PhotoImage', side_effect=lambda image: image)):
                    read.return_value.__enter__.return_value = Image.new('RGB', (10, 10))
                    build()
                win.configure.assert_any_call(background='#17213a')
                manager.bind.call_args.args[1](theme_for('c'))
                win.configure.assert_any_call(background='#fff2de')


class RouteNameDialogTest(unittest.TestCase):
    def test_new_route_uses_themed_modal_and_preserves_input_semantics(self):
        from app import App

        for action, draft, expected in (('confirm', '  新路线  ', '新路线'), ('return', '新路线', '新路线'),
                                        ('confirm', '  ', None), ('confirm', '', None),
                                        ('cancel', 'ignored', None), ('escape', 'ignored', None)):
            with self.subTest(action=action, draft=draft):
                planner = SimpleNamespace(root=Mock(), lib=Mock(), items=[], map_info={'id': 'map'},
                                          select=Mock(), set_mode=Mock())
                manager, entry, button_factory = Mock(), Mock(), Mock(side_effect=lambda *a, **kw: Mock())
                entry.get.return_value = draft

                # Keep the production content and button callbacks; replace only the Tk modal loop.
                def run_modal(dialog, parent, title):
                    self.assertIs(parent, planner.root)
                    self.assertEqual(title, '新建路线')
                    dialog.parent = parent
                    dialog.result = None
                    dialog.bind = Mock()
                    dialog.configure = Mock()
                    body = Mock()
                    self.assertIs(dialog.body(body), entry, 'initial focus belongs to the entry')
                    themed_widget, paint = manager.bind.call_args.args
                    self.assertIs(themed_widget, dialog)
                    paint(theme_for('b'))
                    dialog.configure.assert_called_once_with(background='#17213a')
                    body.configure.assert_called_once_with(background='#17213a')
                    dialog.buttonbox()
                    confirm, cancel = button_factory.call_args_list
                    self.assertEqual(confirm.kwargs.get('style'), 'Accent.TButton')
                    self.assertEqual(cancel.kwargs.get('style', 'TButton'), 'TButton')
                    shortcuts = dict(call.args for call in dialog.bind.call_args_list)
                    {'confirm': confirm.kwargs['command'], 'return': shortcuts['<Return>'],
                     'cancel': cancel.kwargs['command'], 'escape': shortcuts['<Escape>']}[action]()

                def ok(dialog, _event=None):
                    dialog.apply()

                with (patch.object(simpledialog.Dialog, '__init__', run_modal),
                      patch.object(simpledialog.Dialog, 'ok', ok),
                      patch.object(simpledialog.Dialog, 'cancel', lambda *_: None),
                      patch.object(simpledialog, 'askstring', side_effect=lambda *a, **kw: self.fail('stock dialog has square Tk buttons')),
                      patch.object(point_editor, 'theme_manager', return_value=manager),
                      patch.object(point_editor, 'ttk', SimpleNamespace(Frame=Mock(), Label=Mock(),
                                                                        Entry=Mock(return_value=entry), Button=button_factory))):
                    App.new(planner)
                if expected is None:
                    self.assertEqual(planner.items, [])
                    planner.lib.save.assert_not_called()
                    planner.select.assert_not_called()
                else:
                    self.assertEqual(len(planner.items), 1)
                    self.assertEqual(planner.items[0]['name'], expected)
                    planner.lib.save.assert_called_once_with(planner.items[0])
                    planner.select.assert_called_once_with(0)
                    planner.set_mode.assert_called_once_with('resource')


if __name__ == '__main__':
    unittest.main()
