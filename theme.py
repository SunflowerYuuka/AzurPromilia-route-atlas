"""Shared desktop palettes and in-place Tk/ttk theming."""
from collections.abc import Callable
from dataclasses import dataclass
from functools import lru_cache
from tkinter import PhotoImage, TclError, ttk

from PIL import Image, ImageChops, ImageColor, ImageDraw, ImageFilter, ImageTk

# Keep the original default colors available to existing callers.
PAPER = '#edf4fd'
INK = '#19344f'
MUTED = '#526c88'
LINE = '#aec7df'
BLUE = '#245da0'
NAVY = '#163961'
ICE = '#95dfff'
GOLD = '#ffd482'


@dataclass(frozen=True)
class Theme:
    id: str
    name: str
    decoration: str
    paper: str
    surface: str
    ink: str
    muted: str
    line: str
    accent: str
    accent_text: str
    heading: str
    heading_text: str
    detail: str
    focus: str
    map_blank: str
    cover: str
    hover: str
    pressed: str
    disabled: str
    primary_hover: str
    primary_pressed: str

    @property
    def list_options(self):
        return dict(background=self.surface, foreground=self.ink,
                    selectbackground=self.accent, selectforeground=self.accent_text,
                    highlightcolor=self.focus, highlightbackground=self.line)

    @property
    def control_fabric(self):
        """An opaque tint for native planner fields that cannot show artwork."""
        rgb = _blend_colors(self.surface, self.line, .36)
        return '#%02x%02x%02x' % rgb

    @property
    def planner_list_options(self):
        fabric = self.control_fabric
        return self.list_options | dict(background=fabric, highlightbackground=fabric)


_THEMES = {t.id: t for t in (
    Theme('a', '星海冒险手册', 'atlas', paper=PAPER, surface='#ffffff', ink=INK, muted=MUTED,
          line=LINE, accent=BLUE, accent_text='#ffffff', heading=NAVY, heading_text='#ffffff',
          detail=GOLD, focus='#815500', map_blank='#172e47', cover='#dfeff9',
          hover='#dbeaff', pressed='#bfd7ef', disabled='#e7edf5',
          primary_hover='#2969ad', primary_pressed=NAVY),
    Theme('b', '星空观测终端', 'terminal', paper='#17213a', surface='#222f4e', ink='#e6f0ff', muted='#b6c8e0',
          line='#60769b', accent='#78e1ed', accent_text='#12263b', heading='#10192e', heading_text='#d9f4ff',
          detail='#78e1ed', focus='#a6f9ff', map_blank='#0e1629', cover='#1c2b4a',
          hover='#304467', pressed='#3f5579', disabled='#19243c',
          primary_hover='#a7f3f7', primary_pressed='#57bdce'),
    Theme('c', '奇波贴纸旅记', 'stickers', paper='#fff2de', surface='#fffaf1', ink='#56304a', muted='#795065',
          line='#cd98ad', accent='#9b3565', accent_text='#ffffff', heading='#7c2953', heading_text='#fff7ed',
          detail='#ffb49c', focus='#972450', map_blank='#5b394b', cover='#ffe4d4',
          hover='#fce0e4', pressed='#f6cad7', disabled='#f0e2df',
          primary_hover='#ad3b70', primary_pressed='#812750'),
    Theme('d', '森林任务公会', 'guild', paper='#f2e9d0', surface='#fffae9', ink='#293b2a', muted='#566650',
          line='#a6aa82', accent='#356147', accent_text='#ffffff', heading='#264a36', heading_text='#fffae9',
          detail='#edbc68', focus='#865408', map_blank='#263a2d', cover='#e7dec0',
          hover='#e5ecd4', pressed='#cfdcba', disabled='#e9e4d2',
          primary_hover='#3e6d50', primary_pressed='#264a36'),
)}


def theme_for(value: object) -> Theme:
    """Resolve a persisted theme ID; missing and malformed settings use A."""
    return _THEMES.get(value, _THEMES['a']) if isinstance(value, str) else _THEMES['a']


def cover_fit(source_size, box_size):
    """Return a centered contain rectangle, rounded to the nearest pixel."""
    sw, sh = source_size
    bw, bh = box_size
    if min(sw, sh, bw, bh) <= 0:
        return (0, 0, 0, 0)
    source_aspect, box_aspect = sw / sh, bw / bh
    if source_aspect <= box_aspect:
        height = bh
        width = max(1, min(bw, round(sw * (bh / sh))))
    else:
        width = bw
        height = max(1, min(bh, round(sh * (bw / sw))))
    return ((bw - width) // 2, (bh - height) // 2, width, height)


def button_layout(default_layout, border_element):
    """Keep native content, but paint the filled image before its children."""
    result = []
    for name, options in default_layout:
        options = options.copy()
        if options.get('children'):
            options['children'] = button_layout(options['children'], border_element)
        if name == 'Button.focus':
            # The face supplies the focus ring; avoid a second rectangular outline.
            result.extend(options.get('children', ()))
            continue
        if name == 'Button.border':
            # TTK_BORDER draws the element *after* its children (ttkLayout.c).
            # That is fine for an outline, but a filled image hides the text.
            options.pop('border', None)
            name = border_element
        result.append((name, options))
    return result


def _layout_elements(layout):
    result = []
    for name, options in layout:
        result.append(name)
        result.extend(_layout_elements(options.get('children', ())))
    return result


class ThemeManager:
    def __init__(self, root):
        self._style = ttk.Style(root)
        self._style.theme_use('clam')
        self._root = root
        self.native_button_layout = self._style.layout('TButton')
        self._check_padding, self._check_options = self._style.layout('TCheckbutton')[0]
        self._control_images = {}
        self._home_tabs_enabled = False
        self._renders = {}
        self._current = theme_for(None)
        self._apply_styles()

    @property
    def current(self) -> Theme:
        return self._current

    def set_theme(self, theme_id: object) -> None:
        selected = theme_for(theme_id)
        if selected is self._current:
            return
        self._current = selected
        self._apply_styles()
        for key, render in tuple(self._renders.items()):
            if key in self._renders:
                render(selected)

    def bind(self, widget, render: Callable[[Theme], None]) -> None:
        """Paint now and again on changes, until this exact widget is destroyed."""
        key = object()
        self._renders[key] = render

        def release(event):
            if event.widget is widget:
                self._renders.pop(key, None)

        widget.bind('<Destroy>', release, add='+')
        render(self.current)

    def _apply_styles(self):
        t, style = self.current, self._style
        self._root.configure(background=t.paper)
        style.configure('.', background=t.paper, foreground=t.ink, font=('Microsoft YaHei UI', 10),
                        bordercolor=t.line, focuscolor=t.focus, selectbackground=t.accent,
                        selectforeground=t.accent_text, lightcolor=t.paper, darkcolor=t.paper,
                        troughcolor=t.paper, arrowcolor=t.ink)
        style.configure('Title.TLabel', foreground=t.ink,
                        font=('Microsoft YaHei UI', 14, 'bold'))
        style.configure('Muted.TLabel', foreground=t.muted)
        style.configure('Card.TFrame', background=t.surface)
        style.configure('Card.TLabel', background=t.surface)
        style.configure('Muted.Card.TLabel', foreground=t.muted)
        style.configure('TEntry', fieldbackground=t.surface, insertcolor=t.ink, padding=4)
        style.configure('TCombobox', fieldbackground=t.surface, insertcolor=t.ink, padding=3, arrowsize=13)
        style.map('TCombobox', fieldbackground=[('readonly', t.surface)],
                  foreground=[('disabled', t.muted), ('readonly', t.ink)])
        self._style_combobox_popdowns()
        style.configure('TNotebook.Tab', padding=(10, 5), background=t.hover)
        style.map('TNotebook.Tab', background=[('selected', t.accent)], foreground=[('selected', t.accent_text)])
        self._style_home_controls()
        self._style_checkbutton()
        style.configure('Card.TCheckbutton', background=t.surface, padding=(4, 2))
        for widget_class in ('Listbox', 'Text'):
            for option, color in (('background', t.surface), ('foreground', t.ink),
                                  ('selectBackground', t.accent), ('selectForeground', t.accent_text),
                                  ('highlightColor', t.focus), ('highlightBackground', t.line)):
                self._root.option_add(f'*{widget_class}.{option}', color)
        for primary, style_name in ((False, 'TButton'), (True, 'Accent.TButton')):
            _style_button(style, style_name, t, primary, glass=False)
            border = self._button_border(primary)
            style.layout(style_name, button_layout(self.native_button_layout, border))

    def _style_home_controls(self):
        t, style = self.current, self._style
        # Keep the native client geometry but neutralize clam's fixed bevel.
        edges = ('bordercolor', 'lightcolor', 'darkcolor')
        bevel = ('background', *edges)
        style.configure('Home.TNotebook', **dict.fromkeys(bevel, t.surface), tabmargins=(0, 0, 0, 3))
        style.map('Home.TNotebook', **dict.fromkeys(bevel, [('disabled', t.surface), ('!disabled', t.surface)]))
        if self._home_tabs_enabled:
            self._style_home_tabs(t, style)
        fabric = t.control_fabric
        for name in ('Home.TEntry', 'Home.TCombobox'):
            style.configure(name, background=fabric, fieldbackground=fabric, **dict.fromkeys(edges, fabric))
            style.map(name, **dict.fromkeys(edges, [('focus', t.focus), ('!focus', fabric)]),
                      foreground=[('disabled', t.muted), ('!disabled', t.ink)],
                      background=[('!disabled', fabric), ('disabled', t.disabled)],
                      fieldbackground=[('!disabled', fabric), ('disabled', t.disabled)])

    def home_notebook_style(self):
        """Opt in to rounded planner tabs and return the notebook style name."""
        if not self._home_tabs_enabled:
            self._home_tabs_enabled = True
            self._style_home_tabs(self.current, self._style)
        return 'Home.TNotebook'

    def _style_home_tabs(self, t, style):
        name = 'Home.TNotebook.Tab'
        element = f'Azur.{t.id}.round.tab'
        if element not in self._control_images:
            def photo(fill, focus=None):
                return _round_photo(self._root, fill, t.line, focus, gutter=2)

            normal = photo(t.hover)
            variants = [('disabled', photo(t.disabled)),
                        ('selected', 'focus', photo(t.accent, t.accent_text)),
                        ('selected', photo(t.accent)), ('active', photo(t.pressed))]
            style.element_create(element, 'image', normal, *variants, border=9,
                                 padding=(0, 0, 2, 0), sticky='nswe')
            self._control_images[element] = normal, variants
        # The notebook still lays out and hit-tests the native tab, and ttk
        # still paints its label/mnemonic. Only its face and focus ring change.
        style.layout(name, [(element, {'sticky': 'nswe', 'children': [
            ('Notebook.padding', {'sticky': 'nswe', 'children': [('Notebook.label', {'sticky': 'nswe'})]})
        ]})])
        style.configure(name, padding=(10, 5))
        style.map(name, padding=[('disabled', (10, 5)), ('!disabled', (10, 5))],
                  foreground=[('disabled', t.muted), ('selected', t.accent_text), ('!selected', t.ink)])

    def _style_combobox_popdowns(self):
        t, tk = self.current, self._root.tk
        colors = (('background', t.surface), ('foreground', t.ink),
                  ('selectBackground', t.accent), ('selectForeground', t.accent_text))
        for option, color in colors:
            self._root.option_add(f'*TCombobox*Listbox.{option}', color)
        args = tuple(value for option, color in colors for value in ('-' + option.lower(), color))

        # Tk 8.6 creates this Tcl-only path in ttk::combobox::PopdownWindow.
        # Probe it without calling the constructor or changing its selection.
        pending = list(tk.splitlist(tk.call('winfo', 'children', str(self._root))))
        while pending:
            widget = pending.pop()
            if tk.call('winfo', 'class', widget) == 'TCombobox':
                popdown = f'{widget}.popdown.f.l'
                if tk.getboolean(tk.call('winfo', 'exists', popdown)):
                    tk.call(popdown, 'configure', *args)
            else:
                pending.extend(tk.splitlist(tk.call('winfo', 'children', widget)))

    def _style_checkbutton(self):
        t = self.current
        element = f'Azur.{t.id}.checkmark'
        if element not in self._control_images:
            default = _check_image(self._root, t, t.surface)
            variants = [
                ('disabled', 'selected', _check_image(self._root, t, t.disabled, t.muted)),
                ('disabled', _check_image(self._root, t, t.disabled)),
                ('selected', _check_image(self._root, t, t.accent, t.accent_text)),
                ('active', _check_image(self._root, t, t.hover)),
            ]
            self._style.element_create(element, 'image', default, *variants, padding=(0, 0, 4, 0))
            self._control_images[element] = default, variants
        _, indicator_options = self._check_options['children'][0]
        layout = {**self._check_options, 'children': [(element, indicator_options), *self._check_options['children'][1:]]}
        self._style.layout('TCheckbutton', [(self._check_padding, layout)])
        self._style.map('TCheckbutton', foreground=[('disabled', t.muted)])

    def _button_border(self, primary):
        t = self.current
        role = 'primary' if primary else 'secondary'
        element = f'Azur.{t.id}.{role}.round.border'
        if element not in self._control_images:
            def photo(spec):
                text, fill, _ = _button_colors(t, primary, _button_state(spec), glass=False)
                return _round_photo(self._root, fill, t.line, text if 'focus' in spec else None)

            default = photo(('normal',))
            variants = [(*spec, photo(spec)) for spec in _BUTTON_STATES[1:]]
            self._style.element_create(element, 'image', default, *variants, border=9,
                                        padding=(0, 0, 0, 0), sticky='nswe')
            # Keeping border and padding independent prevents a stretched 9-slice
            # from consuming the label's entire content area.
            self._control_images[element] = default, variants
        return element


_BUTTON_RADIUS = 6
_BUTTON_STATES = (('normal',), ('disabled',), ('focus', 'pressed'), ('focus', 'active'),
                  ('focus',), ('pressed',), ('active',))
# Real focus still belongs to ttk. Only the painted ring respects input modality.
_POINTER_FOCUS = 'user1'
_HOME_BUTTON_STATES = tuple((*spec, '!' + _POINTER_FOCUS) if 'focus' in spec else spec
                            for spec in _BUTTON_STATES)


def _button_state(spec):
    return next((flag for flag in spec if flag in ('pressed', 'active', 'disabled')), 'normal')


def _bind_button_focus_ring(widget):
    # Tk's TButton <Button-1> calls ttk::clickToFocus before setting pressed;
    # release clears pressed, not focus. Suppress just the painted ring, before
    # the native class binding, without taking keyboard focus away from ttk.
    def pointer(_):
        if widget.instate(['!disabled']):
            widget.state([_POINTER_FOCUS])

    def keyboard(_):
        widget.state(['!' + _POINTER_FOCUS])

    widget.bind('<Button-1>', pointer, add='+')
    # A dialog or task switch may restore the same native focus. Keep the
    # pointer marker until actual traversal or keyboard input changes it.
    for sequence in ('<<TraverseIn>>', '<KeyPress>'):
        widget.bind(sequence, keyboard, add='+')


def _style_button(style, name, t, primary, *, glass):
    text = {state: _button_colors(t, primary, state, glass=glass)[0]
            for state in ('normal', 'disabled', 'pressed', 'active')}
    # ttk inserts a background element before the custom layout. Under the
    # transparent nine-slice its rectangular fill must be the parent paper,
    # not clam's disabled/pressed/active gray nor the primary accent.
    # Native Button.padding can shift its children with relief. The planner's
    # custom image supplies all feedback, so explicitly disable that offset.
    geometry = dict(relief='flat', shiftrelief=0) if glass else {}
    style.configure(name, foreground=text['normal'], background=t.paper, borderwidth=0,
                    padding=(10, 5) if primary else (8, 4),
                    font=('Microsoft YaHei UI', 10, 'bold' if primary else 'normal'), **geometry)
    style.map(name, foreground=[(state, text[state]) for state in ('disabled', 'pressed', 'active')]
                               + [('!disabled', text['normal'])],
              background=[('disabled', t.paper), ('!disabled', t.paper)])


@lru_cache(maxsize=32)
def _round_mask(size, radius, inset=0):
    # Supersample curves only. BOX keeps fully outside pixels exactly zero.
    scale = 3
    w, h = size
    mask = Image.new('L', (w * scale, h * scale))
    if min(w, h) > 2 * inset:
        lo = inset * scale
        radius = max(0, min(radius, min(w, h) / 2) - inset)
        ImageDraw.Draw(mask).rounded_rectangle((lo, lo, w * scale - lo - 1, h * scale - lo - 1),
                                               radius=radius * scale, fill=255)
    return mask.resize(size, Image.Resampling.BOX)


def _round_photo(root, fill, line, focus, *, gutter=0):
    # Keep the fixed corners and stretch only the center of the 9-slice image.
    image = Image.new('RGB', (24 - gutter, 24), line)
    box = 0, 0, *image.size
    if focus:
        image.paste(focus, box, _round_mask(image.size, _BUTTON_RADIUS, 1))
    image.paste(fill, box, _round_mask(image.size, _BUTTON_RADIUS, 3 if focus else 1))
    image.putalpha(_round_mask(image.size, _BUTTON_RADIUS))
    if gutter:
        with_gutter = Image.new('RGBA', (24, 24))
        with_gutter.paste(image)
        image = with_gutter
    return ImageTk.PhotoImage(image, master=root)


def _check_image(root, t, fill, mark=None):
    image = Image.new('RGBA', (48, 48))
    draw = ImageDraw.Draw(image)
    draw.rounded_rectangle((1, 1, 46, 46), radius=8, fill=fill, outline=t.line, width=3)
    if mark is not None:
        draw.line([(11, 24), (20, 33), (37, 14)], fill=mark, width=6, joint='curve')
    return ImageTk.PhotoImage(image.resize((16, 16), Image.Resampling.LANCZOS), master=root)


def draw_emblem(canvas, x, y, t: Theme):
    """Paint the palette's small chrome ornament, never on a map canvas."""
    tag = 'theme_emblem'
    canvas.delete(tag)
    if t.decoration == 'atlas':
        canvas.create_polygon(x, y-11, x+3, y-3, x+11, y, x+3, y+3, x, y+11,
                              x-3, y+3, x-11, y, x-3, y-3, fill=t.detail, tags=tag)
    elif t.decoration == 'terminal':
        canvas.create_line(x-11, y+7, x+11, y+7, fill=t.detail, tags=tag)
        for i in range(-2, 3):
            xx = x + i*5
            canvas.create_line(xx, y+7, xx, y-7+3*abs(i), fill=t.detail, width=2, tags=tag)
    elif t.decoration == 'stickers':
        canvas.create_oval(x-10, y-10, x+10, y+10, fill=t.detail, outline=t.accent, tags=tag)
        canvas.create_polygon(x+2, y+9, x+4, y+3, x+10, y+1, fill=t.surface, outline=t.accent, tags=tag)
    else:
        canvas.create_polygon(x-9, y-9, x+9, y-9, x+8, y+3, x, y+11, x-8, y+3,
                              fill=t.detail, tags=tag)
        canvas.create_line(x-4, y, x-1, y+3, x+4, y-4, fill=t.heading, width=2, tags=tag)


def cover_path(theme_id, asset_root):
    """Resolve only a valid generated cover filename; unknown IDs use theme A."""
    from pathlib import Path
    filename = {'a': 'a.webp', 'b': 'b.webp', 'c': 'c.webp', 'd': 'd.webp'}.get(theme_id, 'a.webp')
    return Path(asset_root) / 'themes' / filename


def home_backdrop(source, size, *, stretch=False):
    """Fit the artwork to ``size``.

    The default keeps the whole image (contain) and fills the side gaps with
    matching edge colors. ``stretch`` resizes the artwork itself to the full
    client instead, so a non-matching source keeps real two-dimensional detail
    at every edge; the planner window opts in, Hub and SuSu keep the default.
    """
    width, height = size
    if stretch and min(width, height) > 0:
        return source.convert('RGB').resize((width, height), Image.Resampling.LANCZOS)
    x, y, w, h = cover_fit(source.size, size)
    art = source.convert('RGB').resize((w, h), Image.Resampling.LANCZOS)
    result = Image.new('RGB', size)
    result.paste(art, (x, y))
    for left, top, right, bottom, edge in (
        (0, y, x, y+h, (0, 0, 1, h)), (x+w, y, width, y+h, (w-1, 0, w, h)),
        (x, 0, x+w, y, (0, 0, w, 1)), (x, y+h, x+w, height, (0, h-1, w, h)),
    ):
        if right > left and bottom > top:
            result.paste(art.crop(edge).resize((right-left, bottom-top)), (left, top))
    return result


def _blend_colors(base, tint, amount):
    if isinstance(base, str):
        base = ImageColor.getrgb(base)
    return tuple(int(a + (b - a) * amount) for a, b in zip(base, ImageColor.getrgb(tint)))


def _luminance(rgb):
    def linear(v):
        v /= 255
        return v / 12.92 if v <= .04045 else ((v + .055) / 1.055) ** 2.4
    return sum(weight * linear(v) for weight, v in zip((.2126, .7152, .0722), rgb))


_PLANNER_GLASS_ALPHA = .85


def _glass_tint(t):
    return _blend_colors(t.surface, t.line, .16)


def _contrast_ink(text, fallback, fill, alpha):
    # Black and white bound every artwork pixel for this fixed tint. Use the
    # same blend as the renderer, including its integer channel rounding.
    tint = Image.new('RGB', (1, 1), fill)
    lo, hi = (_luminance(Image.blend(Image.new('RGB', (1, 1), edge), tint, alpha).getpixel((0, 0)))
              for edge in ('black', 'white'))

    def readable(color):
        ink = _luminance(ImageColor.getrgb(color))
        return (ink < lo and (lo + .05) / (ink + .05) >= 4.5
                or ink > hi and (ink + .05) / (hi + .05) >= 4.5)

    for amount in (0, .25, .5, .75, 1):
        color = '#%02x%02x%02x' % _blend_colors(text, fallback, amount)
        if readable(color):
            return color
    # Prefer whichever extreme has better contrast at its worst endpoint.
    return '#000000' if (lo + .05) / .05 >= 1.05 / (hi + .05) else '#ffffff'


@lru_cache(maxsize=32)
def _glass_label_ink(t, muted):
    return _contrast_ink(t.muted if muted else t.ink, t.ink, _glass_tint(t), _PLANNER_GLASS_ALPHA)


def _artwork_ink(tile, t, muted):
    """Pick text ink for bare artwork, measured on the tile actually shown.

    Unlike ``_glass_label_ink`` this does not assume an 85%-tinted badge: the
    pixels are the raw art. Each candidate is scored by the number of sampled
    pixels that clear 4.5:1, then by the worst sampled contrast, so a mostly
    flat or one-sided artwork gets its palette ink and a high-contrast mosaic
    still gets the best available single color. No single solid color can
    clear 4.5:1 over arbitrarily mixed art; this maximizes it per tile.
    """
    small = tile.convert('RGB').resize((8, 4), Image.Resampling.BOX)
    samples = list(small.getdata()) or [(0, 0, 0)]
    candidates = (t.ink, t.muted if muted else t.ink, t.accent_text,
                  '#000000', '#ffffff')
    best, best_score = None, None
    for color in dict.fromkeys(candidates):
        ratios = [_contrast_ratio(pixel, color) for pixel in samples]
        score = (sum(ratio >= 4.5 for ratio in ratios), min(ratios))
        if best_score is None or score > best_score:
            best, best_score = color, score
    return best


def _contrast_ratio(rgb, color):
    a = _luminance(rgb)
    b = _luminance(ImageColor.getrgb(color))
    lo, hi = min(a, b), max(a, b)
    return (hi + .05) / (lo + .05)


@lru_cache(maxsize=128)
def _button_colors(t, primary, state, *, glass):
    if state == 'disabled':
        text, fill = t.muted, t.disabled
    elif primary:
        text = t.accent_text
        fill = {'active': t.primary_hover, 'pressed': t.primary_pressed}.get(state, t.accent)
    else:
        text = t.ink
        fill = {'active': t.hover, 'pressed': t.pressed}.get(state, t.surface)
    if glass:
        if state != 'disabled':
            base = ImageColor.getrgb(t.accent) if primary else _glass_tint(t)
            # Subtle color-only feedback. The blend opacity, radius, border,
            # and native content geometry stay fixed throughout a click.
            fill = base if state == 'normal' else _blend_colors(base, fill, .35)
        else:
            fill = ImageColor.getrgb(fill)
        fallback = t.accent_text if primary and state != 'disabled' else t.ink
        return _contrast_ink(text, fallback, fill, _PLANNER_GLASS_ALPHA), fill, _PLANNER_GLASS_ALPHA
    # Preserve the opaque dialog palette and its existing contrast fallback.
    rgb = ImageColor.getrgb(fill)
    fg, bg = _luminance(ImageColor.getrgb(text)), _luminance(rgb)
    if (max(bg, fg) + .05) / (min(bg, fg) + .05) >= 4.5:
        return text, rgb, 1.0
    return ('#101820', (253, 253, 253), 1.0) if fg < .18 else ('#ffffff', (16, 16, 16), 1.0)


def _round_surface(source, fill, radius, line, line_width=1, *, clip=None):
    mask = _round_mask(source.size, radius)
    if clip is not None:
        # Parent edge pixels are already composited. Paint only inside the
        # fully covered area, not on the parent's antialiased fringe.
        mask = ImageChops.multiply(mask, clip.point(_FULL_COVERAGE))
    edge = Image.new('RGB', source.size, line)
    edge.paste(fill, mask=_round_mask(source.size, radius, line_width))
    return Image.composite(edge, source, mask), mask


_FULL_COVERAGE = [0] * 255 + [255]


def glass_button_face(source, t, primary, state, *, focused=False, glass=True, clip=None):
    text, rgb, alpha = _button_colors(t, primary, state, glass=glass)
    # In the planners, recolor the existing rim rather than inset the fill.
    fill = Image.blend(source, Image.new('RGB', source.size, rgb), alpha)
    face, _ = _round_surface(source, fill, _BUTTON_RADIUS, text if focused else t.line,
                             2 if focused and not glass else 1, clip=clip)
    return face, text


@dataclass
class _HomeSurface:
    widget: object
    kind: str
    primary: bool
    images: dict
    style: str
    muted: bool
    identity: tuple | None = None
    pixels: Image.Image | None = None
    clip: Image.Image | None = None
    ink: str | None = None


class HomeGlass:
    """Paint widget-relative surfaces while Tk draws native text and controls.

    Pass ``asset_root=None`` for solid palette surfaces. Use ``match`` for
    layout-only frames and ``checkbutton`` for native checks. Inset rectangular
    native children inside round cards, panels and fields; Tk itself does not
    clip child windows to a curve. Use ``map_chrome`` for non-interactive
    chrome that must leave the theme art uncovered — a map heading,
    instructions or legend on the artwork: it paints the raw art with no badge
    and no inset, and its bare label text takes ink measured on that very tile.
    """
    def __init__(self, root, asset_root, *, stretch=False):
        self.root, self.asset_root, self.style = root, asset_root, ttk.Style(root)
        self.translucent = asset_root is not None
        self.stretch = stretch
        self.surfaces = []
        self.pending = None
        self.closed = False
        self.key = self.art_id = None
        self.art = self.backdrop = self.frost = None
        self.palette = theme_manager(root).current
        # Slots are stable across resizes and reused when reopening the home.
        # Use a small reusable pool even if home windows are destroyed out of order.
        pool = getattr(root._root(), '_azur_open_homes', None)
        if pool is None:
            pool = root._root()._azur_open_homes = set()
        index = next(i for i in range(len(pool) + 1) if i not in pool)
        pool.add(index)
        self.prefix = f'AzurHome{index}'
        root.bind('<Configure>', self.schedule, add='+')
        root.bind('<Map>', self.schedule, add='+')
        root.bind('<Destroy>', lambda e: self._close(e, pool, index), add='+')
        theme_manager(root).bind(root, self._theme)

    def _close(self, event, pool, index):
        if event.widget is self.root:
            self.closed = True
            pool.discard(index)
            if self.pending is not None:
                self.root.after_cancel(self.pending)
                self.pending = None
            # The immutable Tcl elements retain these image names for reuse.
            # Release the full-size buffers (and their encoded PPM data) now.
            for surface in self.surfaces:
                for photo in surface.images.values():
                    try:
                        photo.configure(data='', width=1, height=1)
                        photo.blank()
                    except TclError:
                        pass  # Interpreter may already be tearing down.
            self.surfaces.clear()
            self.art = self.backdrop = self.frost = None

    def _theme(self, palette):
        self.palette = palette
        for surface in self.surfaces:
            if surface.widget.winfo_exists():
                if surface.kind == 'checkbutton':
                    self.style.layout(surface.style, self._checkbutton_layout(surface.style.partition('.')[0]))
                self._apply_ink(surface)
        self.schedule()

    def _notebook_layout(self, slot):
        # Tk moves its `client` element below the tab strip. Keep its geometry
        # but make it transparent; the separate artwork element spans both areas.
        registry = self.root._root().__dict__
        if '_azur_notebook_client' not in registry:
            empty = PhotoImage(master=self.root._root(), width=1, height=1)
            self.style.element_create('AzurNotebookGeometry.client', 'image', empty, sticky='')
            registry['_azur_notebook_client'] = empty
        client = 'AzurNotebookGeometry.client'
        return [(slot, {'sticky': 'nswe', 'children': [(client, {'sticky': 'nswe'})]})]

    def _apply_ink(self, surface):
        if surface.kind in ('button', 'toolbar_button'):
            _style_button(self.style, surface.style, self.palette, surface.primary, glass=self.translucent)
        elif surface.kind == 'checkbutton':
            t = self.palette
            self.style.configure(surface.style, padding=(4, 2), foreground=t.ink, focuscolor=t.focus)
            self.style.map(surface.style, foreground=[('disabled', t.muted), ('!disabled', t.ink)])
        elif surface.kind == 'label':
            t = self.palette
            ink = (_glass_label_ink(t, surface.muted) if self.translucent
                   else t.muted if surface.muted else t.ink)
            self.style.configure(surface.style, foreground=ink, padding=(7, 3) if self.translucent else 0)
        elif surface.kind == 'map_chrome':
            # Bare text on raw artwork: no badge, no extra inset. The ink is
            # chosen from the tile actually rendered under this label.
            self.style.configure(surface.style, padding=0,
                                 foreground=surface.ink or self.palette.ink)

    def schedule(self, *_):
        if not self.closed and self.pending is None:
            self.pending = self.root.after_idle(self.paint)

    def add(self, widget, kind='panel'):
        original = str(widget.cget('style'))
        base = widget.winfo_class()
        is_button = kind in ('button', 'toolbar_button')
        # Keep a stable slot within each state signature. A reopened planner
        # may use a slot for a frame previously occupied by a button, or vice versa.
        index = len(self.surfaces)
        slot = f'{self.prefix}_{index}'
        registry = self.root._root().__dict__.setdefault('_azur_glass_images', {})
        if is_button:
            states = _HOME_BUTTON_STATES if self.translucent else _BUTTON_STATES
            suffix = '_glass_button' if self.translucent else '_button'
        else:
            states, suffix = (('normal',),), '_surface'
        if slot in registry and tuple(registry[slot]) != states:
            slot += suffix
        if slot not in registry:
            images = {state: PhotoImage(master=self.root._root(), width=1, height=1) for state in states}
            self.style.element_create(slot, 'image', images[('normal',)],
                                      *((*state, images[state]) for state in states[1:]),
                                      width=1, height=1, sticky='nswe', padding=0)
            registry[slot] = images
        target = f'{slot}.{original or base}' if kind == 'notebook' else f'{slot}.{base}'
        if is_button:
            layout = button_layout(theme_manager(self.root).native_button_layout, slot)
        elif kind == 'checkbutton':
            layout = self._checkbutton_layout(slot)
        elif kind == 'notebook':
            layout = self._notebook_layout(slot)
        elif base == 'TLabel':
            # Paint the photo first, then inset native text from the local badge's edges.
            layout = [(slot, {'sticky': 'nswe', 'children': [
                ('Label.padding', {'sticky': 'nswe', 'children': [('Label.label', {'sticky': 'nswe'})]})]})]
        else:
            layout = [(slot, {'sticky': 'nswe'})]
        self.style.layout(target, layout)
        surface = _HomeSurface(widget, kind, original == 'Accent.TButton', registry[slot], target,
                               original.startswith('Muted.'))
        self._apply_ink(surface)
        widget.configure(style=target)
        if is_button and self.translucent:
            _bind_button_focus_ring(widget)
        self.surfaces.append(surface)
        widget.bind('<Configure>', self.schedule, add='+')
        widget.bind('<Map>', self.schedule, add='+')
        self.schedule()

    def _checkbutton_layout(self, slot):
        # Draw the parent tile first; retain all native checkbutton content.
        # Read TCheckbutton again after each palette swaps its indicator image.
        return [(slot, {'sticky': 'nswe'}), *self.style.layout('TCheckbutton')]

    @staticmethod
    def _replace(photo, pixels):
        # PPM transfers opaque RGB pixels; put/paste at complete widget size.
        from io import BytesIO
        data = BytesIO()
        pixels.save(data, 'PPM')
        photo.configure(data=data.getvalue(), format='PPM', width=pixels.width, height=pixels.height)

    def _parent_surface(self, widget, rendered):
        """Find pixels drawn by the nearest painted or intentionally solid ancestor."""
        parent = widget.master
        while parent is not None and parent is not self.root:
            if parent in rendered:
                return rendered[parent], None
            cls = parent.winfo_class()
            if cls in ('TPanedwindow', 'TNotebook', 'TFrame'):
                style = str(parent.cget('style'))
                return None, (self.palette.surface if style in ('Card.TFrame', 'Home.TNotebook')
                              else self.palette.paper)
            if cls in ('Frame', 'Labelframe', 'Panedwindow'):
                color = parent.cget('background')
                try:
                    return None, ImageColor.getrgb(color)
                except ValueError:
                    return None, tuple(v // 257 for v in parent.winfo_rgb(color))
            parent = parent.master
        return None, None

    #: Chrome that sits directly on the window artwork: it keeps the art even
    #: when an unregistered native frame sits between it and the backdrop.
    #: Every other kind keeps its own fill (panel, card, field, label, button).
    CHROME_KINDS = ('map_chrome',)

    def paint(self):
        self.pending = None
        root, t = self.root, self.palette
        size = root.winfo_width(), root.winfo_height()
        if min(size) < 2 or not root.winfo_ismapped():
            return
        key = (t.id, size)
        if key != self.key:
            if self.translucent and self.art_id != t.id:
                try:
                    with Image.open(cover_path(t.id, self.asset_root)) as source:
                        self.art = source.convert('RGB')
                except (OSError, ValueError):
                    self.art = None
                self.art_id = t.id
            self.backdrop = (home_backdrop(self.art, size, stretch=self.stretch) if self.art else
                             Image.new('RGB', size, t.cover if self.translucent else t.paper))
            blurred = self.backdrop.filter(ImageFilter.GaussianBlur(3)) if self.translucent else self.backdrop
            self.frost = Image.blend(blurred, Image.new('RGB', size, t.surface), .83 if self.translucent else 1)
            self.key = key
        rx, ry = root.winfo_rootx(), root.winfo_rooty()

        def depth(surface):
            count, parent = 0, surface.widget.master
            while parent is not None and parent is not root:
                count, parent = count + 1, parent.master
            return count

        rendered = {}
        live = (s for s in self.surfaces if s.widget.winfo_exists() and s.widget.winfo_ismapped())
        for surface in sorted(live, key=depth):
            widget, kind = surface.widget, surface.kind
            x, y = widget.winfo_rootx() - rx, widget.winfo_rooty() - ry
            w, h = widget.winfo_width(), widget.winfo_height()
            if min(w, h) < 2:
                continue
            box = x, y, x+w, y+h
            parent, color = (None, None) if kind == 'backdrop' else self._parent_surface(widget, rendered)
            chrome = kind in self.CHROME_KINDS and self.translucent
            if chrome and color is not None:
                # Artwork chrome keeps the window art even though an
                # unregistered native ancestor answered a solid fill. Panels,
                # cards and fields keep that fill (and their rounded corner).
                parent, color = None, None
            identity = key, box, color, parent.identity if parent else None
            if identity != surface.identity:
                clip = None
                if parent:
                    px, py = parent.identity[1][:2]
                    region = x-px, y-py, x-px+w, y-py+h
                    tile = parent.pixels.crop(region)
                    if parent.clip is not None:
                        clip = parent.clip.crop(region)
                elif color is None:
                    tile = self.backdrop.crop(box)
                else:
                    tile = Image.new('RGB', (w, h), color)

                if kind in ('button', 'toolbar_button'):
                    for spec, photo in surface.images.items():
                        face, _ = glass_button_face(tile, t, surface.primary, _button_state(spec),
                                                    focused='focus' in spec, glass=self.translucent, clip=clip)
                        self._replace(photo, face)
                else:
                    badge = self.translucent and kind in ('label', 'checkbutton')
                    radius = _BUTTON_RADIUS if badge else {'card': 16, 'panel': 9, 'field': 7}.get(kind)
                    if radius:
                        if badge:
                            tint = Image.new('RGB', tile.size, _glass_tint(t))
                            # Native checks retain their existing plaque; planner
                            # labels/status use exactly the normal button recipe.
                            fill = Image.blend(tile, tint, _PLANNER_GLASS_ALPHA if kind == 'label' else .97)
                        elif kind == 'card':
                            fill = self.frost.crop(box)
                        elif kind == 'field':
                            # Native inset controls share this exact surface color.
                            fill = t.control_fabric if self.translucent else t.surface
                        else:
                            fill = (Image.blend(tile, Image.new('RGB', (w, h), t.surface), .65)
                                    if self.translucent else t.paper)
                        tile, clip = _round_surface(tile, fill, radius, t.line, clip=clip)
                    self._replace(surface.images[('normal',)], tile)
                # Photo updates do not invalidate ttk's own draw cache. Refresh
                # only this widget, without resetting its command or state.
                widget.configure(style=surface.style)
                surface.identity, surface.pixels, surface.clip = identity, tile, clip
                if kind == 'map_chrome' and surface.widget.winfo_class() == 'TLabel':
                    # Bare text over the art: ink measured on this exact tile.
                    ink = _artwork_ink(tile, t, surface.muted)
                    if ink != surface.ink:
                        surface.ink = ink
                        self._apply_ink(surface)
            rendered[widget] = surface


def theme_manager(widget) -> ThemeManager:
    """Return the manager owned by the widget's Tk root, not its Toplevel."""
    root = widget._root()
    manager = getattr(root, '_azur_theme_manager', None)
    if manager is None:
        manager = root._azur_theme_manager = ThemeManager(root)
    return manager


def apply_theme(root):
    """Compatibility entry point: initialize theming without changing the selection."""
    theme_manager(root)
