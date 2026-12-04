"""Shared desktop palettes and in-place Tk/ttk theming."""
from collections.abc import Callable
from dataclasses import dataclass
from tkinter import ttk

from PIL import Image, ImageDraw, ImageTk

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
    """Replace only the old border, retaining the platform's content hierarchy."""
    def wrap(nodes):
        return [(border_element if name == 'Button.border' else name,
                 {**options, **({'children': wrap(options['children'])} if options.get('children') else {})})
                for name, options in nodes]
    return wrap(default_layout)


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
        self._button_layout = self._style.layout('TButton')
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
        style.configure('Cover.TFrame', background=t.cover)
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
            style.layout(style_name, button_layout(self._button_layout, border))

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


def cover_palette_fallback(canvas, t, size):
    """Paint a simple flat fallback without touching map imagery."""
    width, height = size
    canvas.configure(background=t.cover)
    canvas.delete('theme_cover')
    canvas.create_rectangle(0, 0, width, height, fill=t.cover, outline='', tags='theme_cover')


def build_home_cover_layout():
    """Rows dedicated to cover artwork and the separately wrapping toolbar."""
    return {'cover_row': 0, 'toolbar_row': 1, 'content_row': 2}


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
