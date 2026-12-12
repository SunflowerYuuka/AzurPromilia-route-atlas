"""Pure layout metrics shared by the launch hub and both planners.

The module deliberately imports neither tkinter nor screen information: callers
pass the screen size and DPI scale, so every rule below is a pure calculation
that can be exercised headless.
"""
from dataclasses import dataclass
import math


#: Logical (96-DPI) window height below which a surface drops its secondary row.
#: Every window family shares this one threshold; only the input height differs.
HEIGHT_GUARD_HEIGHT = 620


@dataclass(frozen=True)
class LayoutMetrics:
    scale: float
    breakpoint: str
    window: tuple[int, int]
    minimum: tuple[int, int]
    sidebar: int
    hub_columns: int
    content_max: int
    height_guard: bool


def round_half_up(value: float) -> int:
    """Round half away from zero without Python's banker's rounding."""
    return int(value + 0.5)


def dpi_scale(fpixels_per_inch: float) -> float:
    """Convert Tk's pixels-per-inch to a clamped DPI multiplier."""
    try:
        fpixels = float(fpixels_per_inch)
    except (TypeError, ValueError):
        return 1.0
    if not math.isfinite(fpixels) or fpixels <= 0:
        return 1.0
    return _clamp(fpixels / 96.0, 1.0, 2.5)


def height_guard_for(window_height: float, scale: float = 1.0) -> bool:
    """Return whether ``window_height`` in device pixels is below the guard.

    This is the single definition of the ``logical height < 620`` rule. The
    planners feed it their size from ``metrics_for_screen``; the launch hub
    feeds it its own placed height because it uses a different window preset.
    Neither caller repeats the comparison or the threshold.
    """
    return (float(window_height) / _normalized_scale(scale)) < HEIGHT_GUARD_HEIGHT


def breakpoint_for(window_width: int, scale: float) -> str:
    """Classify a window's own logical client width into its layout breakpoint."""
    logical_width = window_width / _normalized_scale(scale)
    if logical_width < 1000:
        return 'compact'
    if logical_width < 1500:
        return 'regular'
    return 'wide'


def geometry_for(screen_w: int, screen_h: int, scale: float, *,
                 base: tuple[int, int], minsize: tuple[int, int],
                 maxsize: tuple[int, int] = (1680, 1050)) -> tuple[int, int, int, int]:
    """Return ``(window_w, window_h, min_w, min_h)`` for one window family."""
    scale = _normalized_scale(scale)
    avail_w = max(640, screen_w - 64)
    avail_h = max(480, screen_h - 120)
    min_w = min(round_half_up(minsize[0] * scale), avail_w)
    min_h = min(round_half_up(minsize[1] * scale), avail_h)
    want_w = max(round_half_up(base[0] * scale), round_half_up(screen_w * 0.55))
    want_h = max(round_half_up(base[1] * scale), round_half_up(screen_h * 0.55))
    max_w = min(round_half_up(maxsize[0] * scale), avail_w)
    max_h = min(round_half_up(maxsize[1] * scale), avail_h)
    window_w = _clamp(want_w, min_w, max(min_w, max_w))
    window_h = _clamp(want_h, min_h, max(min_h, max_h))
    return int(window_w), int(window_h), int(min_w), int(min_h)


def metrics_for_screen(screen_w: int, screen_h: int, *,
                       scale: float = 1.0) -> LayoutMetrics:
    """Build the planner metrics for a screen at one DPI scale."""
    scale = _normalized_scale(scale)
    window_w, window_h, min_w, min_h = geometry_for(
        screen_w, screen_h, scale, base=(1160, 750), minsize=(860, 580))
    sidebar = _clamp(
        max(round_half_up(315 * scale), round_half_up(280 * scale)),
        round_half_up(240 * scale),
        min(round_half_up(420 * scale), window_w // 3),
    )
    return LayoutMetrics(
        scale=scale,
        breakpoint=breakpoint_for(window_w, scale),
        window=(window_w, window_h),
        minimum=(min_w, min_h),
        sidebar=sidebar,
        hub_columns=4,
        content_max=round_half_up(1120 * scale),
        height_guard=height_guard_for(window_h, scale),
    )


def apply_window_metrics(window, metrics: LayoutMetrics) -> None:
    """Apply the computed size and minimum to a Tk-like window object."""
    window.geometry(f'{metrics.window[0]}x{metrics.window[1]}')
    window.minsize(*metrics.minimum)


def resolve_saved_geometry(saved, *, metrics: LayoutMetrics,
                           work_areas) -> tuple[int, int, int, int]:
    """Resolve a remembered ``WxH±X±Y`` placement into a safe ``(w, h, x, y)``.

    Invalid input, a size below ``metrics.minimum``, or a rectangle with no
    overlap with any work area falls back to the default window size centred on
    the first work area. A partially visible rectangle keeps its size (clamped
    into ``[minimum, work area]``) and has its origin clamped into the work area
    whose intersection is largest.
    """
    areas = [tuple(area) for area in work_areas]
    if not areas:
        width, height = metrics.window
        return int(width), int(height), 0, 0

    parsed = _parse_saved_geometry(saved)
    if parsed is not None:
        width, height, coords = parsed
        if width >= metrics.minimum[0] and height >= metrics.minimum[1]:
            best_area = _largest_intersection(areas, width, height, coords)
            if best_area is not None:
                width = _clamp(width, metrics.minimum[0],
                               max(metrics.minimum[0], best_area[2]))
                height = _clamp(height, metrics.minimum[1],
                                max(metrics.minimum[1], best_area[3]))
                x, y = _placement(best_area, width, height, coords)
                max_x = best_area[0] + max(0, best_area[2] - width)
                max_y = best_area[1] + max(0, best_area[3] - height)
                x = _clamp(x, best_area[0], max_x)
                y = _clamp(y, best_area[1], max_y)
                return int(width), int(height), int(x), int(y)

    width, height = metrics.window
    area_x, area_y, area_w, area_h = areas[0]
    x = area_x + max(0, (area_w - width) // 2)
    y = area_y + max(0, (area_h - height) // 2)
    return int(width), int(height), int(x), int(y)


def _normalized_scale(scale: float) -> float:
    """Clamp a DPI scale into ``[1.0, 2.5]``; invalid values mean 1.0."""
    try:
        value = float(scale)
    except (TypeError, ValueError):
        return 1.0
    if not math.isfinite(value) or value <= 0:
        return 1.0
    return _clamp(value, 1.0, 2.5)


def _clamp(value, low, high):
    """Clamp ``value``; when the bounds are inverted the upper bound wins."""
    if low > high:
        return high
    return max(low, min(high, value))


def _parse_saved_geometry(saved):
    """Parse ``WxH±X±Y`` like ``overlay._parse_geometry``.

    Returns ``(width, height, [(sign, value), (sign, value)])`` or ``None``.
    A leading ``+`` (optionally followed by ``-``) stores an absolute
    coordinate; a leading ``-`` stores a distance from the right/bottom edge.
    """
    if not isinstance(saved, str):
        return None
    text = saved.strip()
    position = 0

    def digits():
        nonlocal position
        start = position
        while position < len(text) and text[position].isascii() and text[position].isdigit():
            position += 1
        return text[start:position]

    width_text = digits()
    if position >= len(text) or text[position] != 'x':
        return None
    position += 1
    height_text = digits()
    if not width_text or not height_text:
        return None
    coords = []
    while position < len(text):
        sign = text[position]
        if sign not in '+-':
            return None
        position += 1
        negative = position < len(text) and text[position] == '-'
        if negative:
            if sign == '-':
                return None
            position += 1
        value_text = digits()
        if not value_text:
            return None
        value = int(value_text)
        coords.append((sign, -value if negative else value))
    if len(coords) != 2:
        return None
    width, height = int(width_text), int(height_text)
    if not (0 < width <= 32768 and 0 < height <= 32768):
        return None
    return width, height, coords


def _placement(area, width: int, height: int, coords):
    """Return the rectangle origin described by ``coords`` inside ``area``."""
    area_x, area_y, area_w, area_h = area
    if coords[0][0] == '+':
        x = coords[0][1]
    else:
        x = area_x + area_w - coords[0][1] - width
    if coords[1][0] == '+':
        y = coords[1][1]
    else:
        y = area_y + area_h - coords[1][1] - height
    return x, y


def _largest_intersection(areas, width: int, height: int, coords):
    """Pick the work area most overlapped by the saved rectangle, if any."""
    best_area = None
    best_overlap = 0
    for area in areas:
        x, y = _placement(area, width, height, coords)
        overlap = _intersection((x, y, width, height), area)
        if overlap > best_overlap:
            best_area, best_overlap = area, overlap
    return best_area


def _intersection(rect, area) -> int:
    """Area of the overlap between ``(x, y, w, h)`` rectangles (0 when none)."""
    rect_x, rect_y, rect_w, rect_h = rect
    area_x, area_y, area_w, area_h = area
    left = max(rect_x, area_x)
    top = max(rect_y, area_y)
    right = min(rect_x + rect_w, area_x + area_w)
    bottom = min(rect_y + rect_h, area_y + area_h)
    if right <= left or bottom <= top:
        return 0
    return (right - left) * (bottom - top)
