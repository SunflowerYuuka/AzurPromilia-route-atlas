"""Opt-in native-size minimap calibration. No game symbols are enabled by default."""
from dataclasses import dataclass
import json
import math
from pathlib import Path

import cv2
import numpy as np
from PIL import Image

from minimap_evidence import canonical_mask, enough_terrain


@dataclass(frozen=True)
class IconTemplate:
    size: tuple  # native width, height
    rgb: np.ndarray
    support: np.ndarray
    max_error: float  # per-channel RMS on [0, 255]
    padding: int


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
    icons: tuple = ()
    heading: HeadingCalibration | None = None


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


def _image(root, entry, *, alpha=False):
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
    support = np.ascontiguousarray(rgba[:, :, 3] >= 250, dtype=np.uint8)
    rgb = np.ascontiguousarray(rgba[:, :, :3])
    # Untextured or tiny opaque regions cannot establish identity.
    opaque = support > 0
    if (opaque.sum() < max(16, opaque.size * .15) or
            rgb[opaque].std(axis=0).max() < 6 or (not alpha and not support.all())):
        raise ValueError('Calibration image lacks usable RGB support')
    rgb.setflags(write=False)
    support.setflags(write=False)
    return rgb, support


def _load_heading(root, size, entry):
    if entry is None:
        return None
    entry = _entry(entry)
    if not (_attested(entry) and entry.get('north_up') is True and entry.get('follows_character') is True):
        return None
    north = _entry(entry.get('north'))
    marker, _ = _image(root, north)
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
        rgb, _ = _image(root, sample)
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
    icons = []
    for entry in _list(data.get('icons', []), 0, 64):
        entry = _entry(entry)
        if not _attested(entry):
            raise ValueError('Icon calibration requires positive and negative capture evidence')
        rgb, support = _image(path.parent, entry, alpha=True)
        if rgb.shape[0] > size[1] or rgb.shape[1] > size[0]:
            raise ValueError('Icon is larger than native minimap')
        icons.append(IconTemplate(size, rgb, support, _number(entry.get('max_error'), 1, 24),
                                  _number(entry.get('padding'), 0, 12, integer=True)))
    return MinimapCalibration(tuple(icons), _load_heading(path.parent, size, data.get('heading')))


def _matches_size(rgb, size):
    return rgb.dtype == np.uint8 and rgb.shape == (size[1], size[0], 3)


def terrain_mask(rgb, templates):
    """Mask only calibrated image hits, without modifying the raw RGB crop."""
    keep = np.full(rgb.shape[:2], 255, np.uint8)
    hits = 0
    for template in templates:
        if not _matches_size(rgb, template.size):
            continue
        h, w = template.rgb.shape[:2]
        pad = template.padding
        limit = 3 * int(template.support.sum()) * template.max_error**2
        scores = cv2.matchTemplate(rgb, template.rgb, cv2.TM_SQDIFF, mask=template.support)
        scores[~np.isfinite(scores)] = np.inf
        while True:
            score, _, (x, y), _ = cv2.minMaxLoc(scores)
            if score > limit:
                break
            hits += 1
            if hits > 32:  # Repeated/ambiguous detections: decline the combined mask.
                return np.full_like(keep, 255)
            keep[max(0, y-pad):y+h+pad, max(0, x-pad):x+w+pad] = 0
            scores[max(0, y-h//2):y+h//2+1, max(0, x-w//2):x+w//2+1] = np.inf
    return keep if not hits or enough_terrain(canonical_mask(keep, rgb.shape)) else np.full_like(keep, 255)


def _rms(query, reference):
    return float(np.sqrt(np.mean(np.square(query.astype(np.float32) - reference))))


def character_heading(rgb, calibration):
    """Return a currently identifiable, calibrated heading bin or None; never infer it from motion."""
    if calibration is None or not _matches_size(rgb, calibration.size):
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
