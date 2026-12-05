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
