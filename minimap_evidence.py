"""Independent relative minimap motion; never a source of absolute positions."""
from dataclasses import dataclass
from functools import lru_cache
import math

import cv2
import numpy as np


@dataclass(frozen=True)
class MotionEvidence:
    dx: float  # scene displacement, opposite to the player's displacement
    dy: float
    support: int
    residual: float  # RMS in crop pixels


def canonical_mask(mask, shape):
    """Project a native positive/zero terrain mask without admitting mixed pixels."""
    if mask is None:
        return None
    mask = np.asarray(mask)
    if mask.shape != tuple(shape[:2]):
        raise ValueError('地形遮罩与小地图取景尺寸不符')
    usable = mask > 0
    if usable.shape == (180, 180):
        return np.uint8(usable)

    # Preserve every native hole in its output pixel area, even when a
    # downsample skips that input pixel. Also cover all bilinear RGB taps
    # (on upscale these can extend beyond the output pixel's native area).
    def bounds(size):
        i = np.arange(180, dtype=np.int64)
        center = (2*i + 1)*size - 180  # native center coordinate / 360
        lo = np.minimum(i*size//180, center//360)
        hi = np.maximum(((i+1)*size+179)//180, (center+359)//360+1)
        return np.maximum(0, lo), np.minimum(size, hi)

    y0, y1 = bounds(usable.shape[0])
    x0, x1 = bounds(usable.shape[1])
    excluded = cv2.integral(np.uint8(~usable))
    count = (excluded[y1[:, None], x1] - excluded[y0[:, None], x1]
             - excluded[y1[:, None], x0] + excluded[y0[:, None], x0])
    return np.uint8(count == 0)


# Integer-aligned windows avoid an unobservable subpixel/pyramid footprint.
_PATCH_RADIUS = 5
_SEARCH_RADIUS = 4


def _safe_windows(mask):
    width = 2*_PATCH_RADIUS+1
    return cv2.erode(mask, np.ones((width, width), np.uint8),
                     borderType=cv2.BORDER_CONSTANT, borderValue=0)


def _track(old, new, point, seed, valid_target):
    x, y = point
    gx, gy = np.rint(seed).astype(int)
    r, s = _PATCH_RADIUS, _SEARCH_RADIUS
    h, w = old.shape
    x0, x1 = max(r, gx-s), min(w-r-1, gx+s)
    y0, y1 = max(r, gy-s), min(h-r-1, gy+s)
    if x0 > x1 or y0 > y1 or not valid_target[y0:y1+1, x0:x1+1].any():
        return None
    tile = old[y-r:y+r+1, x-r:x+r+1]
    region = new[y0-r:y1+r+1, x0-r:x1+r+1]
    scores = cv2.matchTemplate(region, tile, cv2.TM_CCOEFF_NORMED)
    scores[valid_target[y0:y1+1, x0:x1+1] == 0] = -1
    _, score, _, (dx, dy) = cv2.minMaxLoc(scores)
    return (x0+dx, y0+dy) if score >= .84 else None


def estimate_translation(previous_rgb, current_rgb, previous_mask, current_mask):
    """Fit a translation to distributed terrain tracks present in both masks.

    Masks are positive where terrain is usable, zero elsewhere. A poor fit or
    insufficient texture is unknown, not evidence of stationarity.
    """
    shape = previous_rgb.shape
    if (len(shape) != 3 or shape[2] != 3 or shape != current_rgb.shape
            or min(shape[:2]) < 40 or previous_rgb.dtype != np.uint8 or current_rgb.dtype != np.uint8
            or previous_mask.shape != shape[:2] or current_mask.shape != shape[:2]):
        return None
    old = cv2.cvtColor(previous_rgb, cv2.COLOR_RGB2GRAY)
    new = cv2.cvtColor(current_rgb, cv2.COLOR_RGB2GRAY)
    masks = tuple(np.uint8(mask > 0) for mask in (previous_mask, current_mask))
    # Zero excluded pixels before corner/phase calculations and even before
    # scoring invalid template windows. Only fully valid source and target
    # windows may vote in either direction; no interpolation or pyramid.
    old, new = (image * mask for image, mask in zip((old, new), masks))
    pm, cm = map(_safe_windows, masks)
    points = cv2.goodFeaturesToTrack(old, 96, .025, 8, mask=pm)
    if points is None or len(points) < 8 or not cm.any():
        return None
    a, b = (np.where(mask, image.astype(np.float32) - image[mask != 0].mean(dtype=np.float32), 0.)
            for image, mask in zip((old, new), masks))
    shift, response = cv2.phaseCorrelate(a, b)
    if response < .15 or not all(map(math.isfinite, shift)):
        shift = (0., 0.)
    points = np.rint(points[:, 0]).astype(int)
    pairs = []
    for src in points:
        dst = _track(old, new, src, src + shift, cm)
        if dst is not None and _track(new, old, dst, src, pm) == tuple(src):
            pairs.append((src, dst))
    if len(pairs) < 8:
        return None
    p, q = np.float32(pairs).transpose(1, 0, 2)
    h, w = old.shape
    delta = q-p
    neighbors = (np.square(delta[:, None]-delta).sum(axis=2) <= 2.25**2)
    inliers = neighbors[neighbors.sum(axis=1).argmax()]
    center = np.median(delta[inliers], axis=0)
    error = np.linalg.norm(delta-center, axis=1)
    inliers = error <= 2.25
    n = int(inliers.sum())
    # Losing most otherwise visible points is not proof that the surviving
    # patch describes the entire scene (e.g. separate moving layers).
    projected = np.rint(points + center).astype(int)
    inside = ((projected >= 0) & (projected < (w, h))).all(axis=1)
    x, y = projected[inside].T
    visible = np.count_nonzero(cm[y, x])
    if n < max(8, .70 * len(p), .50 * visible):
        return None
    for locations in (p[inliers], q[inliers]):
        normalized = locations / (w, h)
        if len(np.unique((normalized*4).astype(int), axis=0)) < 4:
            return None
        if (np.linalg.eigvalsh(np.cov(normalized.T))[0] < .010
                or cv2.contourArea(cv2.convexHull(locations)) < .085*w*h):
            return None
    return MotionEvidence(*map(float, center), n, float(np.sqrt(np.mean(error[inliers]**2))))


class MotionGate:
    """Compare relative scene motion to a proposed displacement, then commit only on agreement."""
    def __init__(self):
        self.reset()

    def reset(self):
        self.position = self.captured_at = None

    def agrees(self, candidate_xy, captured_at, evidence, map_pixels_per_crop_pixel):
        if self.captured_at is not None and captured_at <= self.captured_at:
            return False
        if self.position is None or evidence is None:
            return True
        scale = map_pixels_per_crop_pixel
        predicted = (self.position[0] - evidence.dx * scale, self.position[1] - evidence.dy * scale)
        tolerance = max(6., scale * (4. + 2. * evidence.residual))
        return math.dist(predicted, candidate_xy) <= tolerance

    def check(self, candidate_xy, captured_at, evidence, map_pixels_per_crop_pixel):
        if not self.agrees(candidate_xy, captured_at, evidence, map_pixels_per_crop_pixel):
            return False
        self.position, self.captured_at = candidate_xy, captured_at
        return True


@lru_cache(maxsize=1)
def _terrain_mask():
    mask = np.zeros((180, 180), np.uint8)
    cv2.circle(mask, (90, 90), 76, 255, -1)
    cv2.circle(mask, (90, 90), 13, 0, -1)
    return mask


def newly_visible_terrain(previous_fov, current_clean, dx, dy, *, uncertainty=1.):
    """Clean current pixels outside the previous field of view shifted by scene motion.

    The previous view is a solid disk, not its terrain mask: uncovered UI
    holes inside an already observed area are not genuinely new terrain.
    Ignore the uncertain band and any mixed interpolation pixels.
    """
    if (not all(map(math.isfinite, (dx, dy, uncertainty))) or uncertainty < 0
            or math.hypot(dx, dy) <= uncertainty or math.hypot(dx, dy) > 40):
        return np.zeros_like(current_clean, dtype=np.uint8)
    extent = math.ceil(uncertainty)
    old = cv2.dilate(np.uint8(previous_fov > 0), np.ones((2*extent+1, 2*extent+1), np.uint8))
    transform = np.float32([[1, 0, dx], [0, 1, dy]])
    seen = cv2.warpAffine(old.astype(np.float32), transform, current_clean.shape[::-1])
    return np.uint8((current_clean > 0) & (seen == 0))


def enough_terrain(mask):
    """Only permit an optional symbol mask/raw fallback for local holes, not broad occlusion."""
    if mask is None:
        return True
    annulus = _terrain_mask() > 0
    return (np.count_nonzero(mask) >= .80 * mask.size and
            np.count_nonzero(mask[annulus]) >= .75 * np.count_nonzero(annulus))


class MotionHistory:
    """Join adjacent estimates from the accepted capture, not the last hypothesis."""
    def __init__(self):
        self.gate = MotionGate()
        self.reset()

    def reset(self):
        self.gate.reset()
        self.previous = self.previous_mask = self.shape = self.evidence = None
        self.linked = False

    def advance(self, canonical_rgb, shape, terrain_mask=None):
        mask = _terrain_mask()
        if terrain_mask is not None:
            mask = np.where(terrain_mask > 0, mask, 0)
        if self.linked:
            pair = estimate_translation(self.previous, canonical_rgb, self.previous_mask, mask)
            p = self.evidence
            if pair is None:
                self.evidence = None  # A missing link cannot imply zero motion.
                self.linked = False
            elif p is None:
                self.evidence = pair
            else:
                self.evidence = MotionEvidence(p.dx+pair.dx, p.dy+pair.dy, min(p.support, pair.support),
                                               math.hypot(p.residual, pair.residual))
        self.previous, self.previous_mask, self.shape = canonical_rgb, mask, shape

    def commit(self, xy, t, scale):
        if not self.gate.check(xy, t, self.evidence, scale):
            return False
        self.evidence = None
        self.linked = True
        return True
