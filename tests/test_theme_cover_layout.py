"""Headless contracts for theme cover rendering and ttk button layout."""
import unittest
from pathlib import Path

import theme


class ThemeCoverLayoutTests(unittest.TestCase):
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

    def test_button_layout_wraps_original_content_chain_without_losing_label(self):
        original = ('Button.border', {'sticky': 'nswe', 'children': [
            ('Button.padding', {'sticky': 'nswe', 'children': [
                ('Button.label', {'sticky': 'nswe'})]})]})
        result = theme.button_layout([original], 'Azur.border')
        self.assertEqual(result[0][0], 'Azur.border')
        self.assertEqual(result[0][1]['children'], original[1]['children'])
        self.assertEqual(theme._layout_elements(result), ['Azur.border', 'Button.padding', 'Button.label'])

    def test_disabled_state_keeps_default_geometry_and_label(self):
        disabled = [('Button.border', {'sticky': 'nswe', 'children': [
            ('Button.padding', {'sticky': 'nswe', 'children': [
                ('Button.label', {'sticky': 'nswe', 'side': 'left'})]})]})]
        result = theme.button_layout(disabled, 'Azur.border')
        self.assertEqual(theme._layout_elements(result), ['Azur.border', 'Button.padding', 'Button.label'])
        self.assertEqual(result[0][1]['children'][0][1]['children'][0], disabled[0][1]['children'][0][1]['children'][0])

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
