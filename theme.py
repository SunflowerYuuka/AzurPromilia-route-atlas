"""Shared desktop palettes and in-place Tk/ttk theming."""
from collections.abc import Callable
from dataclasses import dataclass
from tkinter import PhotoImage, TclError, ttk

from PIL import Image, ImageColor, ImageDraw, ImageFilter, ImageTk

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
        self._style_checkbutton()
        style.configure('Card.TCheckbutton', background=t.surface, padding=(4, 2))
        for widget_class in ('Listbox', 'Text'):
            for option, color in (('background', t.surface), ('foreground', t.ink),
                                  ('selectBackground', t.accent), ('selectForeground', t.accent_text),
                                  ('highlightColor', t.focus), ('highlightBackground', t.line)):
                self._root.option_add(f'*{widget_class}.{option}', color)
        for primary, style_name in ((False, 'TButton'), (True, 'Accent.TButton')):
            foreground = t.accent_text if primary else t.ink
            style.configure(style_name, background=t.accent if primary else t.surface, foreground=foreground,
                            borderwidth=0, padding=(10, 5) if primary else (8, 4),
                            font=('Microsoft YaHei UI', 10, 'bold' if primary else 'normal'))
            style.map(style_name, foreground=[('disabled', t.muted), ('!disabled', foreground)])
            border = self._button_border(primary)
            style.layout(style_name, button_layout(self.native_button_layout, border))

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
        shape = 'cut' if primary else 'round'
        element = f'Azur.{t.id}.{shape}.border'
        if element not in self._control_images:
            normal, hover, pressed = ((t.accent, t.primary_hover, t.primary_pressed) if primary
                                      else (t.surface, t.hover, t.pressed))
            states = [(('disabled',), t.disabled, False), (('focus', 'pressed'), pressed, True),
                      (('focus', 'active'), hover, True), (('focus',), normal, True),
                      (('pressed',), pressed, False), (('active',), hover, False)]
            default = _button_image(self._root, primary, normal, t.line, None)
            ring = t.accent_text if primary else t.focus
            variants = [(*state, _button_image(self._root, primary, fill, t.line, ring if focused else None))
                        for state, fill, focused in states]
            self._style.element_create(element, 'image', default, *variants, border=9,
                                        padding=(0, 0, 0, 0), sticky='nswe')
            # Keeping border and padding independent prevents a stretched 9-slice
            # from consuming the label's entire content area.
            self._control_images[element] = default, variants
        return element


def _button_image(root, cut, fill, line, focus):
    # Keep the fixed corners and stretch only the center of the 9-slice image.
    scale = 3
    edge = 23 * scale - 1
    image = Image.new('RGBA', (24 * scale, 24 * scale))
    draw = ImageDraw.Draw(image)

    def outline(inset, color):
        lo, hi = inset * scale, edge - inset * scale
        corner = (6 - inset) * scale
        if cut:
            draw.polygon([(lo + corner, lo), (hi - corner, lo), (hi, lo + corner), (hi, hi - corner),
                          (hi - corner, hi), (lo + corner, hi), (lo, hi - corner), (lo, lo + corner)], fill=color)
        else:
            draw.rounded_rectangle((lo, lo, hi, hi), radius=corner, fill=color)

    outline(0, line)
    if focus:
        # The inner ring contrasts with both the outer border and the button face.
        outline(1, focus)
        outline(3, fill)
    else:
        outline(1, fill)
    return ImageTk.PhotoImage(image.resize((24, 24), Image.Resampling.LANCZOS), master=root)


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


def home_backdrop(source, size):
    """Keep all artwork; fill side gaps with matching edge colors."""
    x, y, w, h = cover_fit(source.size, size)
    art = source.convert('RGB').resize((w, h), Image.Resampling.LANCZOS)
    width, height = size
    result = Image.new('RGB', size)
    result.paste(art, (x, y))
    for left, top, right, bottom, edge in (
        (0, y, x, y+h, (0, 0, 1, h)), (x+w, y, width, y+h, (w-1, 0, w, h)),
        (x, 0, x+w, y, (0, 0, w, 1)), (x, y+h, x+w, height, (0, h-1, w, h)),
    ):
        if right > left and bottom > top:
            result.paste(art.crop(edge).resize((right-left, bottom-top)), (left, top))
    return result


def _luminance(rgb):
    def linear(v):
        v /= 255
        return v / 12.92 if v <= .04045 else ((v + .055) / 1.055) ** 2.4
    return sum(weight * linear(v) for weight, v in zip((.2126, .7152, .0722), rgb))


def _glass_colors(t, primary, state):
    if state == 'disabled':
        text, fill = t.muted, t.disabled
    elif primary:
        text = t.accent_text
        fill = {'active': t.primary_hover, 'pressed': t.primary_pressed}.get(state, t.accent)
    else:
        text = t.ink
        fill = {'active': t.hover, 'pressed': t.pressed}.get(state, t.surface)
    # Black and white bound all possible art pixels, not just their average.
    fg = _luminance(ImageColor.getrgb(text))
    rgb = ImageColor.getrgb(fill)
    alpha = .70 if state != 'disabled' else .85
    while alpha <= .951:
        ends = [_luminance(tuple(int(alpha * v + (1-alpha) * edge) for v in rgb)) for edge in (0, 255)]
        ratios = [(max(bg, fg)+.05)/(min(bg, fg)+.05) for bg in ends]
        if min(ratios) >= 4.5 and not ends[0] <= fg <= ends[1]:
            return text, rgb, alpha
        alpha += .05
    # Retain slight translucence even if the palette fill cannot contrast with its ink.
    return ('#101820', (253, 253, 253), .90) if fg < .18 else ('#ffffff', (16, 16, 16), .90)


def glass_button_face(source, t, primary, state, *, focused=False):
    text, rgb, alpha = _glass_colors(t, primary, state)
    outline = text if focused else t.line
    line_width = 2 if focused else 1
    w, h = source.size
    face = Image.blend(source, Image.new('RGB', source.size, rgb), alpha)
    if min(w, h) < 10:
        return face, text
    mask = Image.new('L', source.size)
    pattern = ImageDraw.Draw(mask)
    points = ((5, 0), (w-6, 0), (w-1, 5), (w-1, h-6), (w-6, h-1),
              (5, h-1), (0, h-6), (0, 5))
    painted = ImageDraw.Draw(face)
    if primary:
        pattern.polygon(points, fill=255)
        painted.polygon(points, outline=outline, width=line_width)
    else:
        pattern.rounded_rectangle((0, 0, w-1, h-1), radius=6, fill=255)
        painted.rounded_rectangle((0, 0, w-1, h-1), radius=6, outline=outline, width=line_width)
    return Image.composite(face, source, mask), text


class HomeGlass:
    """Paint pixels matching each widget's position, while Tk draws its text."""
    def __init__(self, root, asset_root):
        self.root, self.asset_root, self.style = root, asset_root, ttk.Style(root)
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
            for _, _, _, images, _ in self.surfaces:
                for photo in images.values():
                    try:
                        photo.configure(data='', width=1, height=1)
                        photo.blank()
                    except TclError:
                        pass  # Interpreter may already be tearing down.
            self.surfaces.clear()
            self.art = self.backdrop = self.frost = None

    def _theme(self, palette):
        self.palette = palette
        for widget, kind, primary, _, _ in self.surfaces:
            if widget.winfo_exists():
                self._apply_ink(widget.cget('style'), kind, primary)
        self.schedule()

    def _apply_ink(self, style, kind, primary):
        if kind.endswith('button'):
            text = {state: _glass_colors(self.palette, primary, state)[0]
                    for state in ('normal', 'disabled', 'pressed', 'active')}
            self.style.configure(style, foreground=text['normal'])
            self.style.map(style, foreground=[(state, text[state]) for state in ('disabled', 'pressed', 'active')],
                           focuscolor=[('focus', text['normal'])])
        elif kind == 'label':
            self.style.configure(style, foreground=self.palette.ink)

    def schedule(self, *_):
        if not self.closed and self.pending is None:
            self.pending = self.root.after_idle(self.paint)

    def add(self, widget, kind='panel'):
        slot = f'{self.prefix}_{len(self.surfaces)}'
        style = self.style
        primary = str(widget.cget('style')) == 'Accent.TButton'
        base = widget.winfo_class()
        target = f'{slot}.{base}'
        states = (('normal',), ('disabled',), ('focus', 'pressed'), ('focus', 'active'),
                  ('focus',), ('pressed',), ('active',)) if kind.endswith('button') else (('normal',),)
        # Tcl ttk elements are immutable; use stable image names across home reopenings.
        registry = self.root._root().__dict__.setdefault('_azur_glass_images', {})
        if slot not in registry:
            images = {state: PhotoImage(master=self.root._root(), width=1, height=1) for state in states}
            style.element_create(slot, 'image', images[('normal',)],
                                 *((*state, images[state]) for state in states[1:]), width=1, height=1)
            registry[slot] = images
        images = registry[slot]
        if kind.endswith('button'):
            layout = button_layout(theme_manager(self.root).native_button_layout, slot)
            style.configure(target, font=('Microsoft YaHei UI', 10, 'bold' if primary else 'normal'),
                            padding=(10, 5) if primary else (8, 4), borderwidth=0)
        elif base == 'TLabel':
            # Paint the photo first, then let ttk lay out and draw the label.
            layout = [(slot, {'sticky': 'nswe'}), ('Label.label', {'sticky': 'nswe'})]
        else:
            layout = [(slot, {'sticky': 'nswe'})]
        style.layout(target, layout)
        self._apply_ink(target, kind, primary)
        widget.configure(style=target)
        self.surfaces.append((widget, kind, primary, images, None))
        widget.bind('<Configure>', self.schedule, add='+')
        widget.bind('<Map>', self.schedule, add='+')

    @staticmethod
    def _replace(photo, pixels):
        # PPM transfers opaque RGB pixels; put/paste at complete widget size.
        from io import BytesIO
        data = BytesIO()
        pixels.save(data, 'PPM')
        photo.configure(data=data.getvalue(), format='PPM', width=pixels.width, height=pixels.height)

    def paint(self):
        self.pending = None
        root, t = self.root, self.palette
        size = root.winfo_width(), root.winfo_height()
        if min(size) < 2 or not root.winfo_ismapped():
            return
        key = (t.id, size)
        if key != self.key:
            if self.art_id != t.id:
                try:
                    with Image.open(cover_path(t.id, self.asset_root)) as source:
                        self.art = source.convert('RGB')
                except (OSError, ValueError):
                    self.art = None
                self.art_id = t.id
            self.backdrop = home_backdrop(self.art, size) if self.art else Image.new('RGB', size, t.cover)
            blurred = self.backdrop.filter(ImageFilter.GaussianBlur(3))
            self.frost = Image.blend(blurred, Image.new('RGB', size, t.surface), .83)
            self.key = key
        rx, ry = root.winfo_rootx(), root.winfo_rooty()
        for i, (widget, kind, primary, images, old) in enumerate(self.surfaces):
            if not widget.winfo_exists() or not widget.winfo_ismapped():
                continue
            x, y = widget.winfo_rootx() - rx, widget.winfo_rooty() - ry
            w, h = widget.winfo_width(), widget.winfo_height()
            identity = (key, x, y, w, h)
            if identity == old or min(w, h) < 2:
                continue
            box = x, y, x+w, y+h
            base = self.backdrop if kind in ('backdrop', 'toolbar_button') else self.frost
            tile = base.crop(box)
            if kind.endswith('button'):
                for spec, photo in images.items():
                    state = next((flag for flag in spec if flag != 'focus'), 'normal')
                    face, _ = glass_button_face(tile, t, primary, state, focused='focus' in spec)
                    self._replace(photo, face)
            else:
                self._replace(images[('normal',)], tile)
            # Image-element photo updates do not invalidate ttk's own draw cache.
            # Reconfigure this widget only; don't broadcast a theme change on resize.
            widget.configure(style=widget.cget('style'))
            self.surfaces[i] = (widget, kind, primary, images, identity)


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
