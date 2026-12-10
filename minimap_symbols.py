"""Native minimap symbols: opt-in heading and optional HUD color mask."""
from dataclasses import dataclass
import json
import math
from pathlib import Path

import cv2
import numpy as np
from PIL import Image

from minimap_evidence import enough_terrain


@dataclass(frozen=True)
class HeadingCalibration:
    size: tuple
    north: np.ndarray
    north_xy: tuple
    north_error: float
    samples: tuple  # (radians clockwise from north, RGB)
    max_error: float
    min_margin: float


@dataclass(frozen=True)
class MinimapCalibration:
    heading: HeadingCalibration | None = None
    heading_configured: bool = False


def _number(value, low, high, *, integer=False):
    if (type(value) not in ((int,) if integer else (int, float)) or
            not low <= value <= high):
        raise ValueError('Calibration value out of range')
    return value


def _list(value, low, high):
    if not isinstance(value, list) or not low <= len(value) <= high:
        raise ValueError('Invalid calibration list length')
    return value


def _entry(entry):
    if not isinstance(entry, dict):
        raise ValueError('Invalid calibration entry')
    return entry


def _attested(entry):
    note = entry.get('evidence')
    return isinstance(note, str) and bool(note.strip())


def _image(root, entry):
    name = entry.get('image')
    if not isinstance(name, str) or Path(name).name != name or not name.lower().endswith('.png'):
        raise ValueError('Calibration image must be a sibling PNG')
    path = (root / name).resolve()
    if path.parent != root:
        raise ValueError('Calibration image must be local to the profile directory')
    with Image.open(path, formats=('PNG',)) as image:
        if min(image.size) < 5 or max(image.size) > 96 or getattr(image, 'is_animated', False):
            raise ValueError('Invalid calibration PNG dimensions')
        rgba = np.asarray(image.convert('RGBA'))
    rgb = np.ascontiguousarray(rgba[:, :, :3])
    if not (rgba[:, :, 3] >= 250).all() or rgb.reshape(-1, 3).std(axis=0).max() < 6:
        raise ValueError('Calibration image lacks usable RGB support')
    rgb.setflags(write=False)
    return rgb


def _load_heading(root, size, entry):
    if entry is None:
        return None
    entry = _entry(entry)
    if not (_attested(entry) and entry.get('north_up') is True and entry.get('follows_character') is True):
        return None
    north = _entry(entry.get('north'))
    marker = _image(root, north)
    h, w = marker.shape[:2]
    x = _number(north.get('x'), 0, size[0]-w, integer=True)
    y = _number(north.get('y'), 0, size[1]-h, integer=True)
    # A north-up witness cannot be the player/camera indicator itself.
    cx, cy = size[0]//2, size[1]//2
    if x < cx+16 and x+w > cx-16 and y < cy+16 and y+h > cy-16:
        raise ValueError('North-up witness overlaps the player center')
    samples = []
    shape = None
    for sample in _list(entry.get('samples'), 2, 72):
        sample = _entry(sample)
        rgb = _image(root, sample)
        if max(rgb.shape[:2]) > 31 or any(n % 2 != 1 for n in rgb.shape[:2]):
            raise ValueError('Heading samples must be odd-sized centered patches up to 31×31')
        if shape is not None and rgb.shape != shape:
            raise ValueError('Heading samples must share the same shape')
        shape = rgb.shape
        degrees = _number(sample.get('degrees'), 0, 360)
        if degrees == 360:
            raise ValueError('Heading degrees must be below 360')
        samples.append((math.radians(degrees), rgb))
    if len({angle for angle, _ in samples}) < 2:
        raise ValueError('Heading requires distinct manually measured angles')
    return HeadingCalibration(size, marker, (x, y), _number(north.get('max_error'), 1, 24),
                              tuple(samples), _number(entry.get('max_error'), 1, 24),
                              _number(entry.get('min_margin'), 1, 32))


def load_calibration(path):
    """Load explicitly attested local samples; never look for or execute plugins/assets."""
    if path is None or path == '':
        return MinimapCalibration()
    if not isinstance(path, (str, Path)):
        raise ValueError('Minimap calibration path must be a string or Path')
    path = Path(path).resolve()
    with path.open('r', encoding='utf-8-sig') as handle:
        text = handle.read(65537)
    if len(text) > 65536:
        raise ValueError('Calibration profile too large')
    data = _entry(json.loads(text))
    if type(data.get('version')) is not int or data['version'] != 1:
        raise ValueError('Unsupported minimap calibration version')
    size = tuple(_number(v, 40, 1024, integer=True) for v in _list(data.get('size'), 2, 2))
    # Legacy icon entries are not read or validated.
    heading_entry = data.get('heading')
    return MinimapCalibration(heading=_load_heading(path.parent, size, heading_entry),
                              heading_configured=heading_entry is not None)


def _matches_size(rgb, size):
    return rgb.dtype == np.uint8 and rgb.shape == (size[1], size[0], 3)


def _glyph_pixels(rgb):
    """Near-white or gold HUD glyph pixels; no size or sufficiency judgement."""
    r, g, b = cv2.split(rgb)
    return ((r > 210) & (g > 210) & (b > 210)) | ((r > 215) & (g > 160) & (b < 140))


def _faded_icon_bodies(rgb):
    """Faded marker ink with a dark rim, as a compact icon-body mask.

    The observed world POI markers are line-art painted over terrain: after
    capture and upsampling much of their near-white ink sits at 185-210, below
    the high-confidence glyph threshold, so the bright rule sees only a few tiny
    fragments and the 540-1036 px marker bodies still enter the correlation.
    Lowering the threshold alone would eat pale and brown terrain, so a component
    only counts when it is compact (same area/extent bounds), is not a long thin
    strip (pale roads, shore glints), and is enclosed by a dark rim (the marker
    outline). Returns an undilated uint8 mask of accepted components, or None.

    Excluding these pixels can only remove icon evidence; the caller keeps the
    support floor and every acceptance threshold unchanged.
    """
    r, g, b = cv2.split(rgb)
    ink = np.minimum(np.minimum(r, g), b)
    glyphs = (ink > 185).astype(np.uint8)
    if not glyphs.any():
        return None
    count, labels, stats, _ = cv2.connectedComponentsWithStats(glyphs, connectivity=8)
    # A terrain crop holds a bounded number of faint blobs (observed 14-44 on a
    # 180 px crop); high-frequency terrain or an unknown overlay produces orders
    # of magnitude more. Do not explain such a frame as world markers.
    if count - 1 > 96:
        return None
    dark = ink < 105
    outer = cv2.getStructuringElement(cv2.MORPH_ELLIPSE, (9, 9))
    inner = cv2.getStructuringElement(cv2.MORPH_ELLIPSE, (3, 3))
    accepted = np.zeros(count, np.uint8)
    for index in range(1, count):
        x, y, w, h, area = stats[index]
        if not (6 <= area <= 900 and max(w, h) <= 48):
            continue
        if min(w, h) <= 0 or max(w, h) > 4 * min(w, h):
            continue
        component = (labels == index).astype(np.uint8)
        rim = cv2.dilate(component, outer) & ~cv2.dilate(component, inner)
        values = dark[rim > 0]
        if values.size and values.mean() >= .2:
            accepted[index] = 1
    if not accepted.any():
        return None
    return accepted[labels]


def _boss_avatar_holes(rgb):
    """Whole-body holes for the world-boss gold-frame portrait marker.

    The in-game marker is a compact dull-gold frame (observed ~200,152,72)
    around a dark portrait. Neither the near-white/gold glyph rule nor the
    faded-ink rule sees that palette, so the portrait body used to enter the
    correlation as terrain. A body is excluded only when shape evidence is
    sufficient: icon-sized compact frame, gold pixels on a ring rather than a
    solid patch, a dark non-gold interior, an uncut box, and no overlap with
    the player centre marker. Insufficient evidence keeps the status quo.
    """
    r, g, b = cv2.split(rgb.astype(np.int16))
    gold = (r >= 170) & (g >= 115) & (r - g >= 25) & (g - b >= 35)
    if np.count_nonzero(gold) < 120:
        return None
    ink = np.minimum(np.minimum(r, g), b)
    # Merge fragments of one ornate frame for grouping; shape uses raw pixels.
    grouped = cv2.dilate(gold.astype(np.uint8),
                         cv2.getStructuringElement(cv2.MORPH_ELLIPSE, (5, 5)))
    count, labels, stats, _ = cv2.connectedComponentsWithStats(grouped, connectivity=8)
    holes = np.zeros((180, 180), np.uint8)
    for index in range(1, count):
        body = (labels == index) & gold
        area = int(np.count_nonzero(body))
        if not 120 <= area <= 900:
            continue
        ys, xs = np.nonzero(body)
        x0, x1, y0, y1 = int(xs.min()), int(xs.max()), int(ys.min()), int(ys.max())
        w, h = x1 - x0 + 1, y1 - y0 + 1
        if max(w, h) > 60 or min(w, h) < 10 or max(w, h) > 4 * min(w, h):
            continue
        if x0 < 2 or y0 < 2 or x1 > 177 or y1 > 177:
            continue
        # The frame centre is the smallest enclosing circle centre; the gold
        # centroid is pulled by the denser arc and would let a half arc look
        # like a ring.
        (cx, cy), _ = cv2.minEnclosingCircle(np.float32(np.column_stack((xs, ys))))
        cx, cy = float(cx), float(cy)
        radial = np.hypot(xs - cx, ys - cy)
        mean_r = float(radial.mean())
        if not 9. <= mean_r <= 30. or float(radial.std()) > .40 * mean_r:
            continue
        # A half arc or a straight streak puts gold far outside its own ring;
        # a real frame keeps every gold pixel near the centre distance.
        if float(radial.max()) > 2. * mean_r:
            continue
        # The observed ornate frame covers roughly 225-360 degrees (the beast
        # head breaks the ring); require 30 of 48 directions so an open arc is
        # not a body.  Truncation is rejected separately by the box edge test.
        covered = np.unique((((np.arctan2(ys - cy, xs - cx) + math.pi) / math.tau) * 48)
                            .astype(int) % 48)
        if len(covered) < 30:
            continue
        xa, xb = max(0, int(cx - .45 * mean_r)), min(180, int(cx + .45 * mean_r) + 1)
        ya, yb = max(0, int(cy - .45 * mean_r)), min(180, int(cy + .45 * mean_r) + 1)
        iy, ix = np.mgrid[ya:yb, xa:xb]
        interior = (ix - cx) ** 2 + (iy - cy) ** 2 <= (.45 * mean_r) ** 2
        count_in = int(np.count_nonzero(interior))
        if count_in < 40:
            continue
        if np.count_nonzero(gold[ya:yb, xa:xb][interior]) > .40 * count_in:
            continue
        values = ink[ya:yb, xa:xb][interior]
        if values.mean() > 140. or float((values > 185).mean()) > .30:
            continue
        if math.hypot(cx - 90., cy - 90.) <= 16.:
            continue
        cv2.circle(holes, (int(round(cx)), int(round(cy))),
                   int(math.ceil(radial.max())) + 4, 1, -1)
    return holes if holes.any() else None


def boss_avatar_holes(rgb):
    """Canonical 180 terrain mask that excludes a confirmed circular boss avatar.

    The in-game world-boss marker is a compact round portrait with an ornate
    dull-gold outer rim. Only explicit shape evidence (compact gold ring, dark
    non-gold interior, uncut box, offset from the player centre) turns the whole
    body plus its rim into a hole; a bright-gold cover is not a portrait prior.
    The result is always in the tracker's canonical 180 frame, so the same
    exclusion applies to a scaled ROI. Callers keep their own support and
    acceptance gates; source pixels are never repainted or inpainted.
    Returns None when the crop holds no confirmed portrait.
    """
    frame = np.asarray(rgb)
    if frame.ndim != 3 or frame.shape[2] != 3 or min(frame.shape[:2]) < 40:
        return None
    if not _matches_size(frame, (180, 180)):
        frame = cv2.resize(frame, (180, 180))
    holes = _boss_avatar_holes(frame)
    if holes is None:
        return None
    return np.uint8((holes == 0) * 255)


def glyph_holes(rgb, *, min_area=20, max_area=900, max_extent=48):
    """Icon-sized bright/gold and faded marker holes that never wait for the
    terrain-sufficiency gate.

    A minimap icon is a compact glyph (or a tight cluster). Only blobs bounded in
    both area and extent become holes, so a bright snowfield keeps its pixels and
    a lone bright speck is not an icon: this function can only remove icon
    evidence, never invent or admit terrain. Faded multi-part markers whose ink
    fell below the bright threshold are covered by a stricter dark-rim rule.
    A compact gold frame around a dark portrait excludes that whole boss body
    (only under explicit ring/dark-interior/uncut shape evidence).
    Returns None when the crop holds no icon-sized glyph.
    """
    if not _matches_size(rgb, (180, 180)):
        rgb = cv2.resize(np.asarray(rgb), (180, 180))
    rgb = np.asarray(rgb)
    glyphs = _glyph_pixels(rgb).astype(np.uint8)
    holes = np.zeros((180, 180), np.uint8)
    if glyphs.any():
        count, labels, stats, _ = cv2.connectedComponentsWithStats(glyphs, connectivity=8)
        accepted = np.zeros(count, np.uint8)
        for index in range(1, count):
            if (min_area <= stats[index, cv2.CC_STAT_AREA] <= max_area
                    and max(stats[index, cv2.CC_STAT_WIDTH], stats[index, cv2.CC_STAT_HEIGHT]) <= max_extent):
                accepted[index] = 1
        holes |= cv2.dilate(accepted[labels], np.ones((7, 7), np.uint8))
    faded = _faded_icon_bodies(rgb)
    if faded is not None:
        faded = cv2.dilate(faded, cv2.getStructuringElement(cv2.MORPH_ELLIPSE, (19, 19)))
        # A few world markers cover a small part of the crop (<10% observed).
        # If the faint rule claims a large share, the pixels are high-frequency
        # terrain or an unknown overlay rather than markers: keep the
        # conservative status quo instead of painting terrain away.
        if faded.mean() <= .20:
            holes |= faded
    boss = _boss_avatar_holes(rgb)
    if boss is not None:
        holes |= boss
    if not holes.any():
        return None
    return np.uint8((holes == 0) * 255)


def color_terrain_mask(rgb):
    """Cheap optional HUD holes; do not paint over the source pixels."""
    if not _matches_size(rgb, (180, 180)):
        return None
    glyphs = _glyph_pixels(rgb)
    if not glyphs.any():
        return None
    mask = 1 - cv2.dilate(glyphs.astype(np.uint8), np.ones((7, 7), np.uint8))
    return mask * 255 if enough_terrain(mask) else None


def _rms(query, reference):
    return float(np.sqrt(np.mean(np.square(query.astype(np.float32) - reference))))


def _gold_tip(patch, min_red_green, min_green_blue):
    r, g, b = patch.astype(np.int16).transpose(2, 0, 1)
    gold = (r >= 170) & (g >= 115) & (r-g >= min_red_green) & (g-b >= min_green_blue)
    _, labels, stats, centers = cv2.connectedComponentsWithStats(gold.astype(np.uint8))
    middle = len(patch)//2
    nearby = np.unique(labels[middle-2:middle+3, middle-2:middle+3])
    candidates = [i for i in nearby if i and stats[i, cv2.CC_STAT_AREA] >= 12]
    if len(candidates) != 1:
        return None
    i = candidates[0]
    x, y, w, h, area = stats[i]
    center = centers[i]
    if (not 40 <= area <= 145 or math.dist(center, (middle, middle)) > 2.5
            or min(x, y) == 0 or x+w == len(patch) or y+h == len(patch)):
        return None

    ys, xs = np.where(labels == i)
    points = np.column_stack((xs, ys)) - center
    _, stretch, axes = np.linalg.svd(points, full_matrices=False)
    # A near-round silhouette cannot define a stable axis; a thin streak isn't an arrow.
    if not 1.13*stretch[1] <= stretch[0] <= 2.4*stretch[1]:
        return None
    along, across = (points @ axes.T).T
    reach = [p.max() for p in (along, -along)]
    widths = [np.ptp(across[p >= end-3]) for p, end in zip((along, -along), reach)]
    tip = int(widths[1] < widths[0])
    # The same end must be substantially narrower AND extend farther from the core.
    if (not 10 <= sum(reach) <= 18 or reach[tip]-reach[1-tip] < .65
            or widths[1-tip]-widths[tip] < 1.5 or widths[tip] > .8*widths[1-tip]):
        return None
    dx, dy = axes[0] * (-1 if tip else 1)
    return math.atan2(dx, -dy)


def _builtin_heading(rgb):
    # Accept only observed square layouts. Normalize the scaled 150 px HUD
    # to the existing geometry; unknown/custom shapes still abstain.
    if _matches_size(rgb, (150, 150)):
        rgb = cv2.resize(rgb, (180, 180), interpolation=cv2.INTER_LINEAR)
    elif not _matches_size(rgb, (180, 180)):
        return None
    patch = rgb[78:103, 78:103]
    # If adding the fainter gold fringe changes the tip, the saturated core
    # alone may be picking an edge or even the opposite end of the marker.
    core = _gold_tip(patch, 12, 25)
    if core is None:
        return None
    fringe = _gold_tip(patch, 8, 20)
    if fringe is None or abs(math.remainder(core-fringe, math.tau)) > math.radians(12):
        return None
    return fringe % math.tau


def character_heading(rgb, calibration, *, locked_direction=False):
    """Clockwise from map north, under the user's explicit locked-direction assertion.

    Only call on a trusted current crop in live navigation. This does not detect
    the game's map mode; neither terrain motion nor the guide hotkey is evidence.
    A configured local heading calibration is exclusive: its witness or template
    mismatch must not be overridden by the weaker built-in estimate.
    """
    if locked_direction is not True:
        return None
    if calibration is None:
        return _builtin_heading(rgb)
    if not _matches_size(rgb, calibration.size):
        return None
    x, y = calibration.north_xy
    h, w = calibration.north.shape[:2]
    if _rms(rgb[y:y+h, x:x+w], calibration.north) > calibration.north_error:
        return None
    h, w = calibration.samples[0][1].shape[:2]
    x, y = rgb.shape[1]//2-w//2, rgb.shape[0]//2-h//2
    center = rgb[y:y+h, x:x+w]
    by_angle = {}
    for angle, reference in calibration.samples:
        by_angle[angle] = min(by_angle.get(angle, math.inf), _rms(center, reference))
    (error, angle), (other, _) = sorted((error, angle) for angle, error in by_angle.items())[:2]
    return angle if error <= calibration.max_error and other-error >= calibration.min_margin else None
