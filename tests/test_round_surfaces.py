"""Pillow and ttk boundary tests for round surfaces; no Tk interpreter."""
import unittest
from io import BytesIO
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import Mock, patch

from PIL import Image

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


def root_manager(root):
    palette = theme.theme_for('a')
    return SimpleNamespace(current=palette, bind=lambda w, f: f(palette),
                           native_button_layout=[('Button.border', {'children': [('Button.label', {})]})])


def pixels(glass, slot, state=('normal',)):
    registry = glass.root._root()._azur_glass_images
    photo = registry[f'{glass.prefix}_{slot}'][state]
    with Image.open(BytesIO(photo.configure.call_args.kwargs['data'])) as im:
        return im.copy()


class RoundSurfaceTests(unittest.TestCase):
    def setUp(self):
        self.enterContext(patch.object(theme, 'theme_manager', side_effect=root_manager))
        self.enterContext(patch.object(theme.ttk, 'Style', return_value=Mock()))
        self.enterContext(patch.object(theme, 'PhotoImage', side_effect=lambda **_: Mock()))

    def owner(self, asset_root):
        root = widget(None, 'Tk', 100, 200, 150, 100)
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


    def test_nested_panel_button_and_label_transfer_exact_parent_pixels(self):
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
        assert label_image.tobytes() == panel_image.crop((0, 0, 20, 20)).tobytes()
        assert field_image.getpixel((0, 0)) == panel_image.getpixel((12, 20))
        assert field_image.getpixel((1, 6)) != panel_image.getpixel((13, 26))
        assert field_image.getpixel((30, 12)) == (255, 255, 255), 'native inner face matches the surround'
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


    def test_glass_card_corners_over_native_pane_show_paper(self):
        glass, root = self.owner(Path('missing-art-directory'))
        backdrop = widget(root, 'TFrame', 100, 200, 150, 100)
        paned = widget(backdrop, 'TPanedwindow', 110, 210, 110, 60)
        card = widget(paned, 'TFrame', 110, 210, 95, 60)
        glass.add(backdrop, 'backdrop')
        glass.add(card, 'card')
        glass.paint()
        assert pixels(glass, 1).getpixel((0, 0)) == (237, 244, 253)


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
        for name in ('Home.TEntry', 'Home.TCombobox'):
            for option in ('bordercolor', 'lightcolor', 'darkcolor'):
                assert configs[name][option] == palette.surface
                assert maps[name][option] == [('focus', palette.focus), ('!focus', palette.surface)]
        for color in ('background', 'bordercolor', 'lightcolor', 'darkcolor'):
            # Clam's Notebook.client draws a hard-coded two-pixel bevel.
            assert configs['Home.TNotebook'][color] == palette.surface
            assert maps['Home.TNotebook'][color] == [('disabled', palette.surface), ('!disabled', palette.surface)]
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

    def test_checkbutton_preserves_native_indicator_focus_and_exact_parent_pixels(self):
        glass, root = self.owner(Path('missing-art-directory'))
        card = widget(root, 'TFrame', 110, 211, 95, 60)
        check = widget(card, 'TCheckbutton', 118, 219, 45, 24, style='Card.TCheckbutton')
        names = [('Checkbutton.indicator', {}), ('Checkbutton.focus', {'children': [('Checkbutton.label', {})]})]
        glass.style.layout.return_value = [('Checkbutton.padding', {'children': names})]
        glass.add(card, 'card')
        glass.add(check, 'checkbutton')
        glass.paint()
        assert pixels(glass, 1).tobytes() == pixels(glass, 0).crop((8, 8, 53, 32)).tobytes()
        _, layout = glass.style.layout.call_args.args
        assert theme._layout_elements(layout)[1:] == ['Checkbutton.padding', 'Checkbutton.indicator',
                                                      'Checkbutton.focus', 'Checkbutton.label']
        names[0] = ('Azur.b.checkmark', {})
        glass._theme(theme.theme_for('b'))
        glass.paint()
        assert pixels(glass, 1).tobytes() == pixels(glass, 0).crop((8, 8, 53, 32)).tobytes()
        _, layout = glass.style.layout.call_args.args
        assert 'Azur.b.checkmark' in theme._layout_elements(layout)
