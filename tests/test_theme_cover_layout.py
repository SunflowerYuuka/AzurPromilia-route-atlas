"""Headless contracts for theme cover rendering and ttk button layout."""
import unittest
from io import BytesIO
from pathlib import Path
from unittest.mock import Mock, patch, sentinel

from PIL import Image

import susu_ui
import theme


def fake_canvas(width, height):
    canvas = Mock(spec=susu_ui.tk.Canvas)
    canvas.winfo_width.return_value = width
    canvas.winfo_height.return_value = height
    return canvas


class ThemeCoverLayoutTests(unittest.TestCase):
    def test_draw_cover_keeps_all_four_corners_in_portrait_and_landscape(self):
        colors = ((255, 0, 0), (0, 255, 0), (0, 0, 255), (255, 255, 0))
        source = Image.new('RGB', (12, 8))
        for color, box in zip(colors, ((0, 0, 6, 4), (6, 0, 12, 4), (0, 4, 6, 8), (6, 4, 12, 8))):
            source.paste(color, box)
        palette = theme.theme_for('c')
        for canvas_size, origin, image_size in (
            ((24, 36), (0, 10), (24, 16)),
            ((42, 20), (6, 0), (30, 20)),
        ):
            with self.subTest(canvas_size=canvas_size), BytesIO() as artwork:
                source.save(artwork, format='PNG')
                canvas = fake_canvas(*canvas_size)
                with (patch.object(susu_ui, 'cover_path', return_value=artwork) as artwork_path,
                      patch.object(susu_ui.ImageTk, 'PhotoImage', return_value=sentinel.photo) as photo):
                    susu_ui._draw_cover(canvas, palette)

                artwork_path.assert_called_once_with('c', Path(susu_ui.__file__).resolve().parent / 'assets')
                photo.assert_called_once()
                rendered, = photo.call_args.args
                self.assertEqual(photo.call_args.kwargs, {'master': canvas})
                self.assertEqual(rendered.size, image_size)
                right, bottom = rendered.width - 1, rendered.height - 1
                corners = ((0, 0), (right, 0), (0, bottom), (right, bottom))
                self.assertEqual(tuple(rendered.getpixel(point) for point in corners), colors)
                canvas.configure.assert_called_once_with(background=palette.cover)
                canvas.delete.assert_called_once_with('theme_cover')
                canvas.create_image.assert_called_once_with(*origin, anchor='nw', image=sentinel.photo,
                                                            tags='theme_cover')
                canvas.create_rectangle.assert_not_called()
                self.assertIs(canvas._theme_cover_photo, sentinel.photo)

    def test_draw_cover_uses_palette_fallback_for_missing_file(self):
        canvas = fake_canvas(42, 16)
        palette = theme.theme_for('d')
        missing = Path(__file__).with_name('missing-test-cover.png')
        with (patch.object(susu_ui, 'cover_path', return_value=missing),
              patch.object(susu_ui.ImageTk, 'PhotoImage') as photo):
            susu_ui._draw_cover(canvas, palette)

        photo.assert_not_called()
        canvas.create_image.assert_not_called()
        canvas.configure.assert_called_once_with(background=palette.cover)
        canvas.delete.assert_called_once_with('theme_cover')
        canvas.create_rectangle.assert_called_once_with(0, 0, 42, 16, fill=palette.cover, outline='',
                                                        tags='theme_cover')

    def test_cover_fit_contains_source_for_aspect_ratio_and_bounds(self):
        fit = getattr(theme, 'cover_fit', None)
        self.assertTrue(callable(fit), 'theme.cover_fit is the pure contain-layout seam')
        for size in ((900, 360), (380, 600), (512, 341), (3, 2)):
            x, y, w, h = fit((1536, 1024), size)
            self.assertGreater(w, 0)
            self.assertGreater(h, 0)
            self.assertGreaterEqual(x, 0)
            self.assertGreaterEqual(y, 0)
            self.assertLessEqual(x + w, size[0])
            self.assertLessEqual(y + h, size[1])
            source_aspect = 1536 / 1024
            box_aspect = size[0] / size[1]
            expected_aspect = source_aspect
            self.assertAlmostEqual(w / h, expected_aspect, places=2)

    def test_theme_manager_replaces_only_clam_button_border_in_both_styles(self):
        # Tk 8.6 clam has no Button.focus node: border -> padding -> label.
        def clam_button(border):
            return [(border, {'sticky': 'nswe', 'children': [
                ('Button.padding', {'sticky': 'nswe', 'children': [
                    ('Button.label', {'sticky': 'nswe'})]})]})]

        layouts = {'TButton': clam_button('Button.border'), 'TCheckbutton': [('Checkbutton.padding', {})]}
        style = Mock(spec=theme.ttk.Style)

        def layout(name, *new_layout):
            if new_layout:
                layouts[name], = new_layout
            else:
                return layouts[name]

        style.layout.side_effect = layout
        root = Mock()
        root.tk.splitlist.return_value = ()
        with (patch.object(theme.ttk, 'Style', return_value=style),
              patch.object(theme.ThemeManager, '_style_checkbutton'),
              patch.object(theme.ImageTk, 'PhotoImage', return_value=sentinel.photo)):
            manager = theme.ThemeManager(root)
            style.theme_use.assert_called_once_with('clam')
            for theme_id in ('a', 'b'):
                with self.subTest(theme_id=theme_id):
                    manager.set_theme(theme_id)
                    self.assertEqual(layouts['TButton'], clam_button(f'Azur.{theme_id}.round.border'))
                    self.assertEqual(layouts['Accent.TButton'], clam_button(f'Azur.{theme_id}.cut.border'))

    def test_home_cover_and_toolbar_are_distinct_rows(self):
        layout = theme.build_home_cover_layout()
        self.assertEqual(layout['cover_row'], 0)
        self.assertEqual(layout['toolbar_row'], 1)
        self.assertEqual(layout['content_row'], 2)
        self.assertNotEqual(layout['cover_row'], layout['toolbar_row'])
        source = Path('susu_ui.py').read_text(encoding='utf-8')
        self.assertNotIn('toolbar.place(', source)
        self.assertIn("button.grid(row=index // 2, column=index % 2", source)

    def test_four_exports_are_declared_as_builder_assets(self):
        from tools.build_windows import THEME_ASSETS, application_assets
        self.assertEqual(len(THEME_ASSETS), 4)
        self.assertEqual({Path(p).name for p in THEME_ASSETS}, {f'{key}.webp' for key in 'abcd'})
        self.assertEqual(tuple(THEME_ASSETS), tuple(f'assets/themes/{key}.webp' for key in 'abcd'))


if __name__ == '__main__':
    unittest.main()
