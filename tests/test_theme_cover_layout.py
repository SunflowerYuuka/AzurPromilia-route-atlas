"""Headless glass composition and ttk paint-order contracts."""
import unittest
from io import BytesIO
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import Mock, patch, sentinel

from PIL import Image, ImageColor

import theme


class ThemeCoverLayoutTests(unittest.TestCase):
    def test_button_image_must_paint_before_its_label(self):
        def layout(border, overlay=False):
            contents = [('Button.padding', {'sticky': 'nswe', 'children': [
                ('Button.label', {'sticky': 'nswe'})]})]
            if overlay:
                contents = [('Button.focus', {'sticky': 'nswe', 'children': contents})]
            return [(border, {**({'border': '1'} if overlay else {}), 'sticky': 'nswe', 'children': contents})]

        layouts = {'TButton': layout('Button.border', overlay=True),
                   'TCheckbutton': [('Checkbutton.padding', {})]}
        style = Mock(spec=theme.ttk.Style)

        def layout_command(name, *replacement):
            if replacement:
                layouts[name], = replacement
            return layouts[name]

        style.layout.side_effect = layout_command
        root = Mock()
        root.tk.splitlist.return_value = ()
        with (patch.object(theme.ttk, 'Style', return_value=style),
              patch.object(theme.ThemeManager, '_style_checkbutton'),
              patch.object(theme.ImageTk, 'PhotoImage', return_value=sentinel.photo)):
            manager = theme.ThemeManager(root)
            for theme_id in 'abcd':
                manager.set_theme(theme_id)
                self.assertEqual(layouts['TButton'], layout(f'Azur.{theme_id}.secondary.round.border'))
                self.assertEqual(layouts['Accent.TButton'], layout(f'Azur.{theme_id}.primary.round.border'))
                # ttk paints a rectangular background before our transparent
                # nine-slice. Neither the face color nor clam state gray belongs there.
                paper = theme.theme_for(theme_id).paper
                for name in ('TButton', 'Accent.TButton'):
                    mapping = next(call.kwargs for call in reversed(style.map.call_args_list)
                                   if call.args == (name,))
                    self.assertEqual(mapping['background'], [('disabled', paper), ('!disabled', paper)])

    def test_glass_and_opaque_button_text_remains_readable_in_each_state(self):
        source = Image.new('RGB', (80, 30), '#000000')
        source.paste('#ffffff', (40, 0, 80, 30))

        def luminance(rgb):
            channels = [v / 255 for v in rgb]
            return sum(weight * (v / 12.92 if v <= .04045 else ((v + .055) / 1.055) ** 2.4)
                       for weight, v in zip((.2126, .7152, .0722), channels))

        for theme_id in 'abcd':
            for primary in (False, True):
                for state in ('normal', 'active', 'pressed', 'disabled'):
                    with self.subTest(theme=theme_id, primary=primary, state=state):
                        for glass in (False, True):
                            face, text = theme.glass_button_face(source, theme.theme_for(theme_id), primary,
                                                                state, glass=glass)
                            patches = [face.getpixel((x, 15)) for x in (20, 60)]
                            self.assertEqual(patches[0] != patches[1], glass,
                                             'only glass face should show art')
                            for pixel in patches:
                                dark, bright = sorted((luminance(pixel), luminance(ImageColor.getrgb(text))))
                                self.assertGreaterEqual((bright + .05) / (dark + .05), 4.5)

    def test_glass_secondary_controls_keep_a_tinted_face_even_on_white_art(self):
        source = Image.new('RGB', (150, 28), 'white')
        face, _ = theme.glass_button_face(source, theme.theme_for('a'), False, 'normal')
        self.assertEqual(face.getpixel((0, 0)), (255, 255, 255))
        red, green, blue = face.getpixel((75, 14))
        self.assertLess(red, green)
        self.assertLess(green, blue)

    def test_glass_focus_ring_does_not_repaint_the_text_area(self):
        source = Image.new('RGB', (80, 30), '#908070')
        for primary in (False, True):
            args = source, theme.theme_for('a'), primary, 'active'
            normal, text = theme.glass_button_face(*args)
            focused, focused_text = theme.glass_button_face(*args, focused=True)
            self.assertEqual(text, focused_text)
            self.assertEqual(normal.getpixel((40, 15)), focused.getpixel((40, 15)))
            self.assertNotEqual(normal.getpixel((40, 0)), focused.getpixel((40, 0)))

    def test_home_backdrop_fills_window_and_preserves_all_four_corners(self):
        source = Image.new('RGB', (24, 16))
        colors = ((255, 0, 0), (0, 255, 0), (0, 0, 255), (255, 255, 0))
        for color, box in zip(colors, ((0, 0, 12, 8), (12, 0, 24, 8), (0, 8, 12, 16), (12, 8, 24, 16))):
            source.paste(color, box)
        for size in ((96, 32), (36, 96), (48, 32)):
            with self.subTest(size=size):
                w, h = size
                painted = theme.home_backdrop(source, size)
                self.assertEqual(painted.size, size)
                self.assertEqual(tuple(painted.getpixel(p) for p in ((0, 0), (w-1, 0), (0, h-1), (w-1, h-1))), colors)

    def _planner_glass(self, palette, background, *, planner):
        # Only the Tk boundary is replaced; HomeGlass emits real style inputs and PPM pixels.
        root = Mock(winfo_ismapped=lambda: True, winfo_width=lambda: 80, winfo_height=lambda: 32,
                    winfo_rootx=lambda: 100, winfo_rooty=lambda: 150)
        root._root.return_value = SimpleNamespace(_azur_open_homes={0} if planner == 'susu' else set())
        style = Mock(spec=theme.ttk.Style)
        padding = ('Button.padding', {'sticky': 'nswe', 'children': [('Button.label', {'sticky': 'nswe'})]})
        native = [('Button.border', {'border': 1, 'sticky': 'nswe', 'children': [
            ('Button.focus', {'sticky': 'nswe', 'children': [padding]})]})]
        manager = SimpleNamespace(current=palette, native_button_layout=native,
                                  bind=lambda widget, apply: apply(palette))
        with (patch.object(theme, 'theme_manager', return_value=manager),
              patch.object(theme.ttk, 'Style', return_value=style),
              patch.object(theme, 'PhotoImage', side_effect=lambda **_: Mock()),
              patch.object(theme.Image, 'open', return_value=Image.new('RGB', (80, 32), background))):
            glass = theme.HomeGlass(root, Path(__file__).with_name('synthetic-art-only'))
            cases = [('label', 'TLabel', ''), ('label', 'TLabel', 'Muted.TLabel'),
                     ('button', 'TButton', ''), ('toolbar_button', 'TButton', ''),
                     ('button', 'TButton', 'Accent.TButton')]
            for kind, base, original in cases:
                widget = Mock(master=root, winfo_class=lambda base=base: base,
                              cget=lambda *_, original=original: original, winfo_exists=lambda: True,
                              winfo_ismapped=lambda: True, winfo_width=lambda: 50, winfo_height=lambda: 24,
                              winfo_rootx=lambda: 110, winfo_rooty=lambda: 154)
                glass.add(widget, kind)
            glass.paint()
        return glass.surfaces, style, padding

    @staticmethod
    def _pixels(photo):
        with Image.open(BytesIO(photo.configure.call_args.kwargs['data'])) as image:
            return image.copy()

    def test_planner_labels_status_and_normal_buttons_share_tint_and_primary_opacity(self):
        def luminance(rgb):
            channels = [v / 255 for v in rgb]
            return sum(w * (v / 12.92 if v <= .04045 else ((v + .055) / 1.055) ** 2.4)
                       for w, v in zip((.2126, .7152, .0722), channels))

        for theme_id in 'abcd':
            for planner in ('legacy', 'susu'):
                interiors = []
                for ground in ('black', 'white'):
                    with self.subTest(theme=theme_id, planner=planner, art=ground):
                        surfaces, style, _ = self._planner_glass(theme.theme_for(theme_id), ground, planner=planner)
                        tints = []
                        faces = [self._pixels(surface.images[('normal',)]) for surface in surfaces]
                        for surface, face in zip(surfaces, faces):
                            pixel = face.getpixel((25, 12))
                            tints.append(pixel)
                            ink = next(call.kwargs['foreground'] for call in style.configure.call_args_list
                                       if call.args == (surface.style,))
                            self.assertRegex(ink, r'^#[0-9a-fA-F]{6}$')
                            dark, bright = sorted((luminance(pixel), luminance(ImageColor.getrgb(ink))))
                            self.assertGreaterEqual((bright + .05) / (dark + .05), 4.5)
                        interiors.append(tints)
                        self.assertTrue(all(face.tobytes() == faces[0].tobytes() for face in faces[1:4]))
                        self.assertNotEqual(tints[0], tints[4], 'primary emphasis must come from color')
                if len(interiors) == 2:
                    black, white = interiors
                    art_spans = [tuple(hi - lo for lo, hi in zip(a, b)) for a, b in zip(black, white)]
                    span = art_spans[0]
                    self.assertGreater(min(span), 0, 'art must remain visible')
                    self.assertTrue(all(abs(component - span[0]) <= 1
                                        for spans in art_spans for component in spans))

    def test_planner_press_keeps_rim_and_content_geometry_fixed(self):
        for theme_id in 'abcd':
            with self.subTest(theme=theme_id):
                surfaces, style, padding = self._planner_glass(theme.theme_for(theme_id), '#908070', planner='legacy')
                for surface in surfaces[2:]:
                    layout = next(call.args[1] for call in style.layout.call_args_list if call.args[0] == surface.style)
                    self.assertEqual(layout[0][1], {'sticky': 'nswe', 'children': [padding]})
                    options = next(call.kwargs for call in style.configure.call_args_list if call.args == (surface.style,))
                    self.assertEqual({k: options.get(k) for k in ('borderwidth', 'relief', 'shiftrelief')},
                                     {'borderwidth': 0, 'relief': 'flat', 'shiftrelief': 0})
                    element = next(call.kwargs for call in style.element_create.call_args_list
                                   if call.args[0] == layout[0][0])
                    self.assertEqual({k: element.get(k) for k in ('width', 'height', 'sticky', 'padding')},
                                     {'width': 1, 'height': 1, 'sticky': 'nswe', 'padding': 0})
                    faces = [self._pixels(surface.images[(state,)]) for state in ('normal', 'active', 'pressed')]
                    self.assertEqual([face.size for face in faces], [(50, 24)] * 3)
                    for point in ((25, 0), (25, 23), (0, 12), (49, 12), (0, 0), (49, 23)):
                        self.assertEqual([face.getpixel(point) for face in faces], [faces[0].getpixel(point)] * 3)
                    self.assertNotEqual(faces[1].getpixel((25, 12)), faces[2].getpixel((25, 12)))

    def test_planner_mouse_focus_does_not_select_the_keyboard_ring(self):
        surfaces, style, _ = self._planner_glass(theme.theme_for('a'), '#908070', planner='susu')
        surface = surfaces[2]
        bindings = {call.args[0]: call.args[1] for call in surface.widget.bind.call_args_list}
        layout = next(call.args[1] for call in style.layout.call_args_list if call.args[0] == surface.style)
        face_args = next(call.args for call in style.element_create.call_args_list if call.args[0] == layout[0][0])
        states = set()

        # Tk applies the first matching image map entry. Native TButton changes
        # focus/pressed itself; only the new visibility marker comes from our code.
        def select(*native):
            flags = states | set(native)
            for *spec, image in face_args[3:]:
                if all((flag[1:] not in flags) if flag.startswith('!') else (flag in flags) for flag in spec):
                    return self._pixels(image)
            return self._pixels(face_args[2])

        def change(requested):
            for flag in requested:
                states.discard(flag[1:]) if flag.startswith('!') else states.add(flag)

        surface.widget.instate.side_effect = lambda flags: all(flag[1:] not in states for flag in flags)
        surface.widget.state.side_effect = change
        event = SimpleNamespace(widget=surface.widget)
        self.assertIn('<Button-1>', bindings)
        unfocused = select('active')
        self.assertNotEqual(select('active', 'focus').tobytes(), unfocused.tobytes())
        self.assertIsNone(bindings['<Button-1>'](event), 'native class binding must still run')
        self.assertEqual(select('active', 'focus', 'pressed').tobytes(), select('active', 'pressed').tobytes())
        self.assertEqual(select('active', 'focus').tobytes(), unfocused.tobytes())
        self.assertIsNone(bindings['<<TraverseIn>>'](event))
        keyed = select('active', 'focus')
        self.assertNotEqual(keyed.getpixel((25, 0)), unfocused.getpixel((25, 0)))
        self.assertEqual(keyed.getpixel((25, 1)), unfocused.getpixel((25, 1)))
        self.assertEqual(keyed.getpixel((25, 12)), unfocused.getpixel((25, 12)))
        bindings['<Button-1>'](event)
        self.assertIsNone(bindings['<KeyPress>'](event), 'Space still reaches TButton')
        self.assertEqual(select('active', 'focus').tobytes(), keyed.tobytes())
        bindings['<Button-1>'](event)
        # A dialog or window switch can temporarily remove actual focus. Its
        # restoration is not fresh keyboard traversal and must not show a ring.
        for sequence in ('<FocusOut>', '<FocusIn>'):
            if sequence in bindings:
                bindings[sequence](event)
        self.assertEqual(select('active', 'focus').tobytes(), unfocused.tobytes())
        bindings['<<TraverseIn>>'](event)
        self.assertEqual(select('active', 'focus').tobytes(), keyed.tobytes())

    def test_home_glass_recycles_tcl_images_and_does_not_remap_text_on_resize(self):
        root = Mock(winfo_ismapped=lambda: True, winfo_width=lambda: 80, winfo_height=lambda: 32,
                    winfo_rootx=lambda: 100, winfo_rooty=lambda: 150)
        root._root.return_value = SimpleNamespace()
        root.after_idle.return_value = 'paint-idle'
        button = Mock(master=root, winfo_class=lambda: 'TButton', cget=lambda *_: '', winfo_exists=lambda: True,
                      winfo_ismapped=lambda: True, winfo_width=lambda: 30, winfo_height=lambda: 20,
                      winfo_rootx=lambda: 107, winfo_rooty=lambda: 155)
        mock_style = Mock()
        manager = SimpleNamespace(current=theme.theme_for('a'), bind=lambda widget, apply: apply(theme.theme_for('a')),
                                  native_button_layout=[('Button.border', {'border': 1, 'children': [('Button.label', {})]})])
        with (patch.object(theme, 'theme_manager', return_value=manager),
              patch.object(theme.ttk, 'Style', return_value=mock_style),
              patch.object(theme, 'PhotoImage', side_effect=lambda **_: Mock())):
            glass = theme.HomeGlass(root, Path(__file__).with_name('missing-art-directory'))
            glass.add(button, 'toolbar_button')
            self.assertEqual(mock_style.element_create.call_args.args[1], 'image')
            photos = root._root()._azur_glass_images['AzurHome0_0']
            glass.paint()
            first = photos[('normal',)].configure.call_args.kwargs
            with Image.open(BytesIO(first['data'])) as ppm:
                self.assertEqual(ppm.size, (30, 20))
                self.assertEqual(ppm.getpixel((0, 0)), ImageColor.getrgb(manager.current.cover))
            style_maps = mock_style.map.call_count
            button.winfo_width = lambda: 42
            glass.paint()
            self.assertEqual(photos[('normal',)].configure.call_args.kwargs['width'], 42)
            self.assertEqual(mock_style.map.call_count, style_maps)
            glass.schedule()
            glass._close(SimpleNamespace(widget=root), root._root()._azur_open_homes, 0)
            root.after_cancel.assert_called_once_with('paint-idle')
            for photo in photos.values():
                photo.configure.assert_called_with(data='', width=1, height=1)
            reopened = theme.HomeGlass(root, glass.asset_root)
            reopened.add(button, 'toolbar_button')
            mock_style.element_create.assert_called_once()

    def test_four_exports_are_declared_as_builder_assets(self):
        from tools.build_windows import THEME_ASSETS
        self.assertEqual({Path(p).name for p in THEME_ASSETS}, {f'{key}.webp' for key in 'abcd'})
        self.assertEqual(tuple(THEME_ASSETS), tuple(f'assets/themes/{key}.webp' for key in 'abcd'))


if __name__ == '__main__':
    unittest.main()
