"""Pillow and ttk boundary tests for round surfaces; no Tk interpreter."""
import unittest
from io import BytesIO
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import Mock, patch

from PIL import Image, ImageColor

import theme


def widget(parent, cls, x, y, w, h, *, style='', background=None):
    def cget(name):
        if name == 'style':
            return style
        if name == 'background' and background is not None:
            return background
        raise theme.TclError(f'unknown option {name}')

    return Mock(master=parent, cget=cget, winfo_class=lambda: cls,
                winfo_width=lambda: w, winfo_height=lambda: h, winfo_rootx=lambda: x,
                winfo_rooty=lambda: y, winfo_exists=lambda: True, winfo_ismapped=lambda: True)


def contrast(pixel, text):
    def luminance(rgb):
        srgb = [v / 255 for v in rgb]
        linear = [v / 12.92 if v <= .04045 else ((v + .055) / 1.055) ** 2.4 for v in srgb]
        return sum(a * b for a, b in zip(linear, (.2126, .7152, .0722)))

    low, high = sorted((luminance(pixel), luminance(ImageColor.getrgb(text))))
    return (high + .05) / (low + .05)


def root_manager(root):
    palette = theme.theme_for('a')
    return SimpleNamespace(current=palette, bind=lambda w, f: f(palette),
                           native_button_layout=[('Button.border', {'children': [('Button.label', {})]})])


def pixels(glass, slot, state=('normal',)):
    """PPM pixels of one surface slot; `slot` is absolute for this glass.

    Several glasses in one test share the stubbed Tk root, so their
    `AzurHome0` prefixes collide. A registry entry is therefore only accepted
    when it belongs to this glass' own slot order.
    """
    registry = glass.root._root()._azur_glass_images
    key = f'{glass.prefix}_{slot}'
    if key not in registry:
        raise AssertionError(f'glass {glass.prefix!r} has no surface slot {slot}')
    photo = registry[key][state]
    with Image.open(BytesIO(photo.configure.call_args.kwargs['data'])) as im:
        return im.copy()


class RoundSurfaceTests(unittest.TestCase):
    def setUp(self):
        self.enterContext(patch.object(theme, 'theme_manager', side_effect=root_manager))
        self.enterContext(patch.object(theme.ttk, 'Style', return_value=Mock()))
        self.enterContext(patch.object(theme, 'PhotoImage', side_effect=lambda **_: Mock()))

    def owner(self, asset_root):
        root = widget(None, 'Tk', 100, 200, 150, 100)
        # Several glasses in one test must not share one stubbed Tcl root's
        # `AzurHome0` slot registry, or `pixels()` would read a sibling's images.
        root._root.return_value = SimpleNamespace()
        return theme.HomeGlass(root, asset_root), root

    def test_glass_button_uses_round_arc_not_chamfer_in_every_state(self):
        source = Image.new('RGB', (60, 24), '#152531')
        p = theme.theme_for('a')
        for primary in (False, True):
            for state in ('normal', 'active', 'pressed', 'disabled'):
                face, _ = theme.glass_button_face(source, p, primary, state)
                assert face.getpixel((0, 0)) == source.getpixel((0, 0))
                # Radius 6 circle includes this arc pixel; a 5-pixel chamfer excludes it.
                assert face.getpixel((2, 2)) != source.getpixel((2, 2))


    def test_nested_panel_button_and_label_preserve_parent_pixels_at_corners(self):
        glass, root = self.owner(Path('missing-art-directory'))
        card = widget(root, 'TFrame', 110, 211, 95, 70)
        row = widget(card, 'TFrame', 110, 211, 92, 67)
        panel = widget(row, 'TFrame', 110, 211, 72, 50)
        label = widget(panel, 'TLabel', 110, 211, 20, 20)
        field = widget(panel, 'TFrame', 122, 231, 54, 24)
        button = widget(field, 'TButton', 126, 233, 40, 20, style='Accent.TButton')
        for w, kind in ((button, 'button'), (field, 'field'), (label, 'label'),
                        (panel, 'panel'), (card, 'card'), (row, 'match')):
            glass.add(w, kind)
        glass.paint()
        button_image, field_image, label_image, panel_image, card_image, row_image = [pixels(glass, i) for i in range(6)]
        assert row_image.tobytes() == card_image.crop((0, 0, 92, 67)).tobytes()
        assert card_image.getpixel((0, 0)) == (223, 239, 249)
        assert card_image.getpixel((0, 5)) == (223, 239, 249)
        assert card_image.getpixel((45, 30)) != (223, 239, 249)
        assert panel_image.getpixel((0, 5)) == card_image.getpixel((0, 5))
        assert panel_image.getpixel((32, 20)) != card_image.getpixel((32, 20))
        assert label_image.getpixel((0, 0)) == panel_image.getpixel((0, 0))
        assert label_image.getpixel((10, 10)) != panel_image.getpixel((10, 10))
        assert field_image.getpixel((0, 0)) == panel_image.getpixel((12, 20))
        assert field_image.getpixel((1, 6)) != panel_image.getpixel((13, 26))
        assert field_image.getpixel((30, 12)) == ImageColor.getrgb(glass.palette.control_fabric)
        assert button_image.getpixel((0, 0)) == field_image.getpixel((4, 2))


    def test_opaque_faces_use_classic_parent_pixels_without_showing_art(self):
        glass, root = self.owner(None)
        header = widget(root, 'Frame', 100, 200, 110, 60, background='#473627')
        button = widget(header, 'TButton', 105, 208, 40, 22, style='Accent.TButton')
        glass.add(button, 'toolbar_button')
        glass.paint()
        face = pixels(glass, 0)
        assert face.getpixel((0, 0)) == (71, 54, 39)
        assert face.getpixel((20, 10)) == (36, 93, 160)
        header.cget = lambda _: '#abcd01'
        glass.paint()
        assert pixels(glass, 0).getpixel((0, 0)) == (171, 205, 1)


    def test_art_pixels_at_all_four_card_corners_are_copied_at_window_coordinates(self):
        glass, root = self.owner(Path('missing-art-directory'))
        art = Image.new('RGB', (150, 100), '#000000')
        locations = ((11, 9), (80, 9), (11, 48), (80, 48))
        colors = ((31, 92, 171), (21, 45, 66), (228, 65, 43), (238, 123, 22))
        for point, color in zip(locations, colors):
            art.putpixel(point, color)
        glass.art, glass.art_id = art, 'a'
        backdrop = widget(root, 'TFrame', 100, 200, 150, 100)
        card = widget(backdrop, 'TFrame', 111, 209, 70, 40)
        glass.add(backdrop, 'backdrop')
        glass.add(card, 'card')
        glass.paint()
        face = pixels(glass, 1)
        corners = ((0, 0), (69, 0), (0, 39), (69, 39))
        assert tuple(face.getpixel(p) for p in corners) == colors


    def test_resizing_parent_repaints_fixed_position_descendant_corners(self):
        glass, root = self.owner(Path('missing-art-directory'))
        card = widget(root, 'TFrame', 110, 211, 60, 60)
        button = widget(card, 'TButton', 139, 211, 30, 22)
        glass.add(card, 'card')
        glass.add(button, 'button')
        glass.paint()
        corner = (29, 0)
        assert pixels(glass, 1).getpixel(corner) == (223, 239, 249)
        card.winfo_width = lambda: 80
        glass.paint()
        assert pixels(glass, 1).getpixel(corner) == (174, 199, 223)


    def test_reopening_slot_as_button_keeps_button_state_photos(self):
        first, root = self.owner(None)
        first.add(widget(root, 'TFrame', 102, 202, 95, 60), 'card')
        pool = root._root()._azur_open_homes
        first._close(SimpleNamespace(widget=root), pool, 0)
        second = theme.HomeGlass(root, None)
        second.add(widget(root, 'TButton', 102, 202, 50, 24), 'button')
        second.paint()
        slot = root._root()._azur_glass_images[f'{second.prefix}_0_button']
        assert slot[('disabled',)].configure.call_args.kwargs['data'] != slot[('normal',)].configure.call_args.kwargs['data']


    def test_native_sash_track_shows_the_same_art_as_both_panes_after_drag(self):
        glass, root = self.owner(Path('missing-art-directory'))
        art = Image.new('RGB', (150, 100))
        art.putdata([(x, y, (7*x + 11*y) % 256) for y in range(100) for x in range(150)])
        glass.art, glass.art_id = art, 'a'
        whole = widget(root, 'TPanedwindow', 110, 210, 130, 80)
        left = widget(whole, 'TFrame', 110, 210, 90, 80)
        right = widget(whole, 'TFrame', 206, 210, 34, 80)
        for w in (whole, left, right):
            glass.add(w, 'backdrop')

        for left_width in (90, 62):
            left.winfo_width = lambda: left_width
            right.winfo_rootx = lambda: 110 + left_width + 6
            right.winfo_width = lambda: 130 - left_width - 6
            glass.paint()
            track = pixels(glass, 0).crop((left_width, 0, left_width + 6, 80))
            actual = Image.new('RGB', (130, 80))
            actual.paste(pixels(glass, 1), (0, 0))
            actual.paste(track, (left_width, 0))
            actual.paste(pixels(glass, 2), (left_width + 6, 0))
            self.assertEqual(actual.tobytes(), art.crop((10, 10, 140, 90)).tobytes())


    def test_window_aligned_art_reaches_native_pane_and_notebook_interstices(self):
        glass, root = self.owner(Path('missing-art-directory'))
        art = Image.new('RGB', (150, 100), '#435a8c')
        art.paste('#b37b11', (60, 35, 150, 100))
        glass.art, glass.art_id = art, 'a'
        backdrop = widget(root, 'TFrame', 100, 200, 150, 100)
        paned = widget(backdrop, 'TPanedwindow', 110, 210, 140, 90)
        pane = widget(paned, 'TFrame', 110, 210, 110, 70)
        notebook = widget(pane, 'TNotebook', 120, 220, 95, 55, style='Home.TNotebook')
        tab = widget(notebook, 'TFrame', 123, 244, 90, 29)
        for w, kind in ((backdrop, 'backdrop'), (pane, 'backdrop'), (notebook, 'notebook'), (tab, 'match')):
            glass.add(w, kind)
        glass.paint()
        for slot, bounds in enumerate(((0, 0, 150, 100), (10, 10, 120, 80),
                                       (20, 20, 115, 75), (23, 44, 113, 73))):
            assert pixels(glass, slot).tobytes() == art.crop(bounds).tobytes()
        notebook_layout, = (call.args[1] for call in glass.style.layout.call_args_list
                            if len(call.args) > 1 and call.args[0].endswith('.TNotebook'))
        # Tk places the client below the tabs. Its geometry placeholder must
        # not be the artwork element, which covers the entire notebook.
        background, client = theme._layout_elements(notebook_layout)
        assert background.rpartition('.')[-1] != 'client'
        assert client.endswith('.client') and client != 'Notebook.client'

    def test_art_chrome_uses_small_rounded_text_badges_with_local_contrast(self):
        glass, root = self.owner(Path('missing-art-directory'))
        art = Image.new('RGB', (150, 100), '#000000')
        art.paste('#ffffff', (75, 0, 150, 100))
        glass.style.layout.return_value = [('Checkbutton.padding', {})]
        chrome = widget(root, 'TFrame', 100, 200, 150, 100)
        label = widget(chrome, 'TLabel', 149, 220, 60, 24, style='Muted.TLabel')
        check = widget(chrome, 'TCheckbutton', 149, 250, 60, 24)
        for w, kind in ((chrome, 'match'), (label, 'label'), (check, 'checkbutton')):
            glass.add(w, kind)
        for key in 'abcd':
            palette = theme.theme_for(key)
            glass.art, glass.art_id = art, key
            glass._theme(palette)
            glass.paint()
            assert pixels(glass, 0).tobytes() == art.tobytes()
            label_style = glass.surfaces[1].style
            label_ink = next(call.kwargs['foreground'] for call in reversed(glass.style.configure.call_args_list)
                             if call.args == (label_style,))
            for slot, text in ((1, label_ink), (2, palette.ink), (2, palette.muted)):
                badge = pixels(glass, slot)
                assert badge.getpixel((0, 0)) == (0, 0, 0)
                assert badge.getpixel((59, 23)) == (255, 255, 255)
                assert badge.getpixel((15, 12)) != badge.getpixel((44, 12))
                for pixel in (badge.getpixel((15, 12)), badge.getpixel((44, 12))):
                    assert contrast(pixel, text) >= 4.5

    def test_window_art_under_a_native_frame_keeps_panel_corners_on_the_native_fill(self):
        """Only ``map_chrome`` samples the art; every other kind keeps its fill.

        The map column is an unregistered native ``Frame``. The dedicated
        ``map_chrome`` kind looks through it to the window artwork, while a
        panel keeps its rounded corner on the native ancestor's fill and its
        centre on the panel tint, and an ordinary ``match`` frame still answers
        that native fill. A blanket "translucent means raw art" branch would
        stamp artwork over the corner too, so the corner is the discriminator.
        """
        glass, root = self.owner(Path('missing-art-directory'))
        art = Image.new('RGB', (150, 100))
        art.putdata([(x, y, (7*x + 11*y) % 256) for y in range(100) for x in range(150)])
        glass.art, glass.art_id = art, 'a'
        native = widget(root, 'Frame', 100, 200, 150, 100, background='#fbfbfb')
        panel = widget(native, 'TFrame', 110, 210, 60, 50)
        chrome = widget(native, 'TFrame', 110, 210, 30, 16)
        plain = widget(native, 'TFrame', 110, 230, 30, 16)
        glass.add(panel, 'panel')
        glass.add(chrome, 'map_chrome')
        glass.add(plain, 'match')
        glass.paint()
        face = pixels(glass, 0)
        self.assertEqual(face.getpixel((0, 0)), ImageColor.getrgb('#fbfbfb'),
                         'panel corner keeps the native fill, not the art')
        self.assertNotEqual(face.getpixel((0, 0)), art.getpixel((10, 10)))
        self.assertNotEqual(face.getpixel((30, 25)), face.getpixel((0, 0)),
                            'panel centre keeps its own tint')
        self.assertEqual(pixels(glass, 1).getpixel((0, 0)), art.getpixel((10, 10)),
                         'map_chrome shows the artwork through the native column')
        self.assertEqual(pixels(glass, 2).getpixel((0, 0)), ImageColor.getrgb('#fbfbfb'),
                         'plain match keeps the native fill and never shows the art')

    def test_map_chrome_label_paints_raw_art_and_takes_ink_measured_on_that_tile(self):
        """A ``map_chrome`` ``TLabel`` keeps the background and gets readable ink.

        The dedicated kind must (a) paint the raw artwork under the text with no
        badge and no inset — the background pixels are the art, unchanged — and
        (b) update its ``foreground`` from the tile actually rendered, not from
        the 85%-tinted badge estimate.
        """
        glass, root = self.owner(Path('missing-art-directory'))
        art = Image.new('RGB', (150, 100))
        art.putdata([(x, y, (7*x + 11*y) % 256) for y in range(100) for x in range(150)])
        glass.art, glass.art_id = art, 'a'
        label = widget(root, 'TLabel', 110, 210, 60, 24, style='Muted.TLabel')
        glass.add(label, 'map_chrome')
        glass.paint()
        face = pixels(glass, 0)
        self.assertEqual(face.getpixel((0, 0)), art.getpixel((10, 10)))
        self.assertEqual(face.getpixel((59, 23)), art.getpixel((69, 33)))
        self.assertEqual(face.tobytes(), art.crop((10, 10, 70, 34)).tobytes(),
                         'background pixels are the raw art, not a tint')
        surface = glass.surfaces[0]
        self.assertIsNotNone(surface.ink, 'the exact tile must publish its ink')
        updates = [call.kwargs['foreground'] for call in glass.style.configure.call_args_list
                   if call.args and call.args[0] == surface.style]
        self.assertEqual(updates[-1], surface.ink)
        self.assertEqual(glass.style.configure.call_args_list[-1].kwargs.get('padding'), 0)
        for pixel in (face.getpixel((15, 12)), face.getpixel((44, 12))):
            self.assertGreaterEqual(contrast(pixel, surface.ink), 4.5)

    def test_map_chrome_ink_matches_the_tile_it_is_measured_on(self):
        """Each tile gets readable ink, and opposite tiles do not share one.

        A fresh glass per subTest: the backdrop cache is keyed by
        ``(theme, size)``, so reusing one glass while swapping ``art`` under an
        unchanged key would repaint the first tile only. No palette value is
        hardcoded: the assertion is that the ink the renderer published clears
        4.5:1 on the face it actually painted, and that a black and a white
        tile cannot both land on the same ink.
        """
        chosen = {}
        for ground in ('black', 'white', '#435a8c'):
            with self.subTest(ground=ground):
                glass, root = self.owner(Path('missing-art-directory'))
                art = Image.new('RGB', (150, 100), ImageColor.getrgb(ground))
                glass.art, glass.art_id = art, 'a'
                label = widget(root, 'TLabel', 110, 210, 60, 24)
                glass.add(label, 'map_chrome')
                glass.paint()
                surface = glass.surfaces[0]
                face = pixels(glass, 0)
                # Background pixels are the untouched art of this very tile.
                self.assertEqual(face.tobytes(), art.crop((10, 10, 70, 34)).tobytes())
                self.assertIsNotNone(surface.ink, 'the exact tile must publish its ink')
                for point in ((0, 0), (30, 12), (59, 23)):
                    self.assertGreaterEqual(contrast(face.getpixel(point), surface.ink), 4.5, point)
                published = [call.kwargs['foreground'] for call in glass.style.configure.call_args_list
                             if call.args and call.args[0] == surface.style]
                self.assertEqual(published[-1], surface.ink)
                chosen[ground] = surface.ink
        self.assertNotEqual(chosen['black'], chosen['white'],
                            'opposite tiles must not share one ink')

    def test_map_chrome_falls_back_to_paper_without_art(self):
        """``asset_root=None`` windows paint paper under chrome, never stray art."""
        glass, root = self.owner(None)
        label = widget(root, 'TLabel', 110, 210, 60, 24, style='Muted.TLabel')
        glass.add(label, 'map_chrome')
        glass.paint()
        face = pixels(glass, 0)
        self.assertEqual(face.getpixel((0, 0)), ImageColor.getrgb(theme.theme_for('a').paper))
        self.assertEqual(face.getpixel((59, 23)), ImageColor.getrgb(theme.theme_for('a').paper))

    def test_glass_card_corners_over_native_pane_show_paper(self):
        glass, root = self.owner(Path('missing-art-directory'))
        backdrop = widget(root, 'TFrame', 100, 200, 150, 100)
        paned = widget(backdrop, 'TPanedwindow', 110, 210, 110, 60)
        card = widget(paned, 'TFrame', 110, 210, 95, 60)
        glass.add(backdrop, 'backdrop')
        glass.add(card, 'card')
        glass.paint()
        assert pixels(glass, 1).getpixel((0, 0)) == ImageColor.getrgb(theme.theme_for('a').paper)


    def test_native_button_faces_use_transparent_round_arcs_and_inset_focus(self):
        # The global ttk style passes these Pillow images to the Tk photo factory.
        with patch.object(theme.ImageTk, 'PhotoImage', side_effect=lambda image, **kwargs: image):
            for key in 'abcd':
                palette = theme.theme_for(key)
                for primary in (False, True):
                    text = palette.accent_text if primary else palette.ink
                    fill = palette.accent if primary else palette.surface
                    normal = theme._round_photo(None, fill, palette.line, None)
                    focus = theme._round_photo(None, fill, palette.line, text)
                    assert normal.getpixel((0, 0))[3] == 0
                    assert normal.getpixel((2, 2))[3] >= 235
                    assert normal.getpixel((0, 0)) == focus.getpixel((0, 0))
                    assert normal.getpixel((12, 12)) == focus.getpixel((12, 12))
                    assert normal.getpixel((12, 2)) != focus.getpixel((12, 2))


    def test_native_planner_fabric_is_tinted_and_text_and_selection_remain_legible(self):
        for theme_id in 'abcd':
            palette = theme.theme_for(theme_id)
            with self.subTest(theme=theme_id):
                options = palette.planner_list_options
                assert options['background'] not in ('#ffffff', palette.surface)
                assert options['background'] == palette.control_fabric
                assert contrast(ImageColor.getrgb(options['background']), options['foreground']) >= 4.5
                assert contrast(ImageColor.getrgb(options['selectbackground']), options['selectforeground']) >= 4.5

    def test_opt_in_native_styles_neutralize_idle_borders_without_discarding_focus(self):
        style = Mock()
        palette = theme.theme_for('c')
        manager = object.__new__(theme.ThemeManager)
        manager._style = style
        manager._current = palette
        manager._control_images = {}
        manager._root = object()
        manager._home_tabs_enabled = False
        with patch.object(theme.ImageTk, 'PhotoImage', side_effect=lambda im, *, master: im):
            manager._style_home_controls()
            style.element_create.assert_not_called()
            assert manager.home_notebook_style() == 'Home.TNotebook'
            manager.home_notebook_style()
            style.element_create.assert_called_once()
        configs = {call.args[0]: call.kwargs for call in style.configure.call_args_list}
        maps = {call.args[0]: call.kwargs for call in style.map.call_args_list}
        fabric = configs['Home.TEntry']['fieldbackground']
        assert fabric != palette.surface
        assert fabric != '#ffffff'
        for name in ('Home.TEntry', 'Home.TCombobox'):
            for option in ('bordercolor', 'lightcolor', 'darkcolor'):
                assert configs[name][option] == fabric
                assert maps[name][option] == [('focus', palette.focus), ('!focus', fabric)]
            assert maps[name]['fieldbackground'][0] == ('!disabled', fabric)
        element, kind, normal, *variants = style.element_create.call_args.args
        assert kind == 'image'
        images = {spec[0]: spec[-1] for spec in variants if len(spec) == 2}
        focused, = (spec[-1] for spec in variants if spec[:2] == ('selected', 'focus'))
        center = (12, 12)
        # Pixel contracts, not just mapped native bevel colors.
        for photo in (normal, focused, *images.values()):
            assert photo.getpixel((0, 0))[3] == 0
            assert photo.getpixel((2, 2))[3] > 200
        assert normal.getpixel(center) == (252, 224, 228, 255)
        assert images['selected'].getpixel(center) == focused.getpixel(center) == (155, 53, 101, 255)
        assert focused.getpixel((12, 1)) != images['selected'].getpixel((12, 1))
        assert images['disabled'].getpixel(center) == (240, 226, 223, 255)
        assert images['active'].getpixel(center) != normal.getpixel(center)
        style_name, layout = style.layout.call_args.args
        assert style_name == 'Home.TNotebook.Tab'
        assert theme._layout_elements(layout) == [element, 'Notebook.padding', 'Notebook.label']

    def test_checkbutton_preserves_native_indicator_focus_and_corner_art(self):
        glass, root = self.owner(Path('missing-art-directory'))
        card = widget(root, 'TFrame', 110, 211, 95, 60)
        check = widget(card, 'TCheckbutton', 118, 219, 45, 24, style='Card.TCheckbutton')
        names = [('Checkbutton.indicator', {}), ('Checkbutton.focus', {'children': [('Checkbutton.label', {})]})]
        glass.style.layout.return_value = [('Checkbutton.padding', {'children': names})]
        glass.add(card, 'card')
        glass.add(check, 'checkbutton')
        glass.paint()
        assert pixels(glass, 1).getpixel((0, 0)) == pixels(glass, 0).getpixel((8, 8))
        _, layout = glass.style.layout.call_args.args
        assert theme._layout_elements(layout)[1:] == ['Checkbutton.padding', 'Checkbutton.indicator',
                                                      'Checkbutton.focus', 'Checkbutton.label']
        names[0] = ('Azur.b.checkmark', {})
        glass._theme(theme.theme_for('b'))
        glass.paint()
        assert pixels(glass, 1).getpixel((0, 0)) == pixels(glass, 0).getpixel((8, 8))
        _, layout = glass.style.layout.call_args.args
        assert 'Azur.b.checkmark' in theme._layout_elements(layout)
