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
    # Corners too close to HUD/occlusion boundaries include non-terrain in the LK window.
    kernel = np.ones((13, 13), np.uint8)
    pm, cm = (cv2.erode(np.uint8(mask != 0), kernel, borderType=cv2.BORDER_CONSTANT, borderValue=0)
              for mask in (previous_mask, current_mask))
    points = cv2.goodFeaturesToTrack(old, 96, .025, 8, mask=pm)
    if points is None or len(points) < 8:
        return None
    # A coarse masked phase estimate seeds LK for fast motion. It is never
    # evidence on its own; the actual terrain tracks must independently fit.
    if not cm.any():
        return None
    a, b = (np.where(mask, image.astype(np.float32) - image[mask != 0].mean(dtype=np.float32), 0.)
            for image, mask in ((old, pm), (new, cm)))
    shift, response = cv2.phaseCorrelate(a, b)
    if response < .15 or not all(map(math.isfinite, shift)):
        shift = (0., 0.)
    lk = dict(winSize=(15, 15), maxLevel=2, flags=cv2.OPTFLOW_USE_INITIAL_FLOW)
    target, status, error = cv2.calcOpticalFlowPyrLK(old, new, points, points + np.float32(shift), **lk)
    h, w = old.shape
    q = target.reshape(-1, 2)
    finite = np.isfinite(q).all(axis=1)
    inside = finite & (q >= 0).all(axis=1) & (q < (w-1, h-1)).all(axis=1)
    idx = np.flatnonzero(inside & (status.ravel() != 0) & (error.ravel() < 15))
    xy = np.rint(q[idx]).astype(int)
    idx = idx[cm[xy[:, 1], xy[:, 0]] != 0]
    if len(idx) < 8:
        return None
    back, status, _ = cv2.calcOpticalFlowPyrLK(new, old, target[idx], points[idx], **lk)
    idx = idx[(status.ravel() != 0) & (np.linalg.norm((back-points[idx])[:, 0], axis=1) < 1.5)]
    if len(idx) < 8:
        return None
    p, q = points[idx, 0], q[idx]
    delta = q-p
    neighbors = (np.square(delta[:, None]-delta).sum(axis=2) <= 2.25**2)
    inliers = neighbors[neighbors.sum(axis=1).argmax()]
    center = np.median(delta[inliers], axis=0)
    error = np.linalg.norm(delta-center, axis=1)
    inliers = error <= 2.25
    n = int(inliers.sum())
    # Losing most otherwise visible points is not proof that the surviving
    # patch describes the entire scene (e.g. separate moving layers).
    projected = np.rint(points[:, 0] + center).astype(int)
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


class MotionHistory:
    """Join adjacent estimates from the accepted capture, not the last hypothesis."""
    def __init__(self):
        self.gate = MotionGate()
        self.reset()

    def reset(self):
        self.gate.reset()
        self.previous = self.shape = self.evidence = None
        self.linked = False

    def advance(self, canonical_rgb, shape):
        if self.linked:
            mask = _terrain_mask()
            pair = estimate_translation(self.previous, canonical_rgb, mask, mask)
            p = self.evidence
            if pair is None:
                self.evidence = None  # A missing link cannot imply zero motion.
                self.linked = False
            elif p is None:
                self.evidence = pair
            else:
                self.evidence = MotionEvidence(p.dx+pair.dx, p.dy+pair.dy, min(p.support, pair.support),
                                               math.hypot(p.residual, pair.residual))
        self.previous, self.shape = canonical_rgb, shape

    def commit(self, xy, t, scale):
        if not self.gate.check(xy, t, self.evidence, scale):
            return False
        self.evidence = None
        self.linked = True
        return True
