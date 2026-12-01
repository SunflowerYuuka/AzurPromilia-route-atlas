"""Shared Tk map pins for the local 素素 catalog and route views."""
from pathlib import Path
from PIL import Image, ImageTk

LEVEL_ARROW = Path(__file__).resolve().parent / 'assets/susu/assets/icon/MapNode/mapnode_location.webp'


class MarkerRenderer:
    """Keep one renderer per canvas so Tk images live as long as their items."""

    def __init__(self, canvas):
        self.canvas = canvas
        self._photos = {}

    def photo(self, path, size):
        if not path:
            return None
        key = (str(path), size)
        if key not in self._photos:
            try:
                with Image.open(path) as source:
                    image = source.convert('RGBA')
                    image.thumbnail((size, size), Image.Resampling.LANCZOS)
                self._photos[key] = ImageTk.PhotoImage(image, master=self.canvas)
            except (OSError, ValueError):
                self._photos[key] = None
        return self._photos[key]

    def draw(self, x, y, point, *, number=None, explored=False, size=24, tags=()):
        """Draw at screen coordinates, with separate height, visit and sequence badges."""
        c = self.canvas
        tags = (tags,) if isinstance(tags, str) else tuple(tags)
        radius = size / 2
        photo = self.photo(point.get('icon'), size)
        if photo is not None:
            c.create_image(x, y, image=photo, tags=tags + ('marker_icon',))
        else:
            r = max(4, radius / 2)
            c.create_oval(x-r, y-r, x+r, y+r, fill='#227bd0', outline='white', tags=tags)
        hint = point.get('level_hint') or ''
        if hint:
            down = any(word in hint for word in ('下', '低', '底'))
            count = 2 if '双' in hint else 1
            key = ('level_arrow', down, count)
            if key not in self._photos:
                try:
                    with Image.open(LEVEL_ARROW) as source:
                        arrow = source.convert('RGBA')
                    arrow = arrow.crop(arrow.getchannel('A').getbbox())
                    arrow.thumbnail((14, 12), Image.Resampling.LANCZOS)
                    if down:
                        arrow = arrow.transpose(Image.Transpose.ROTATE_180)
                    stack = Image.new('RGBA', (arrow.width, arrow.height + (count-1)*6))
                    for i in range(count):
                        stack.alpha_composite(arrow, (0, i*6))
                    self._photos[key] = ImageTk.PhotoImage(stack, master=c)
                except (ValueError, OSError):
                    self._photos[key] = None
            if self._photos[key]:
                c.create_image(x-radius, y-radius, image=self._photos[key], tags=tags + ('level_pin',))
            else:
                self._badge(x-radius, y-radius, ('↓' if down else '↑') * count,
                            '#47417b', 'white', tags + ('level_pin',))
        if explored:
            self._badge(x+radius, y-radius, '✓', '#176747', 'white', tags + ('explored_pin',))
        if number is not None:
            self._badge(x+radius, y+radius, str(number), '#ffe198', '#38260a', tags + ('number_pin',))

    def _badge(self, x, y, text, background, foreground, tags):
        width = max(8, 3 + 4 * len(text))
        self.canvas.create_oval(x-width, y-8, x+width, y+8, fill=background, outline='white', tags=tags)
        self.canvas.create_text(x, y, text=text, fill=foreground, font=('Segoe UI', -13, 'bold'), tags=tags)
