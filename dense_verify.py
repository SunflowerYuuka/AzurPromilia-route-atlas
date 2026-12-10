"""Local-only LoFTR validation of north-up minimap candidate centers.

``scale`` is full-map pixels per pixel of the tracker's canonical 180×180
minimap. Results are in full-map pixels; votes count distinct inlier cells,
not raw model matches. No checkpoint means disabled, not a download request.
"""
import math
from pathlib import Path

import cv2
import numpy as np


class DenseModelError(RuntimeError):
    """The optional dense model could not be loaded or run on this machine."""


# Both model input dimensions must be multiples of eight. Extra room in the
# map crop lets the verifier refine an imprecise proposal without searching
# the entire map. The disk is inset to exclude compass ticks and HUD icons.
_QUERY, _CROP = 192, 224
_yy, _xx = np.ogrid[:_QUERY, :_QUERY]
_radius2 = (_xx - _QUERY/2)**2 + (_yy - _QUERY/2)**2
_MASK = (_radius2 >= 17**2) & (_radius2 <= 80**2)


def _fit(query, target, confidence, valid_target):
    good = (np.isfinite(query).all(1) & np.isfinite(target).all(1) & (confidence >= .45)
            & (query >= 0).all(1) & (query < _QUERY).all(1)
            & (target >= 0).all(1) & (target < _CROP).all(1))
    # LoFTR coarse matching is mutual; fine refinement can still merge cells.
    # Admit at most one match per cell on *each* side, strongest first.
    src_cells, dst_cells, chosen = set(), set(), []
    for i in np.flatnonzero(good)[np.argsort(-confidence[good])]:
        sx, sy = query[i].astype(int)
        tx, ty = target[i].astype(int)
        if not _MASK[sy, sx] or not valid_target[ty, tx]:
            continue
        a, b = (sx//8, sy//8), (tx//8, ty//8)
        if a not in src_cells and b not in dst_cells:
            chosen.append(i)
            src_cells.add(a)
            dst_cells.add(b)
    if len(chosen) < 10:
        return None
    p, q = np.float32(query[chosen]), np.float32(target[chosen])
    transform, mask = cv2.estimateAffinePartial2D(p, q, method=cv2.RANSAC,
                                                  ransacReprojThreshold=2.7)
    if transform is None:
        return None
    a, b = transform[:, 0]
    if not (.87 <= math.hypot(a,b) <= 1.14 and abs(math.atan2(b,a)) <= math.radians(10)):
        return None
    inliers = p[mask.ravel().astype(bool)]
    n = len(inliers)
    if n < max(10, .60*len(p)):
        return None
    # A single icon, line, or thin shore cannot establish a 2D position.
    if np.linalg.eigvalsh(np.cov(inliers.T))[0] < 125:
        return None
    if cv2.contourArea(cv2.convexHull(inliers)) < 1350:
        return None
    offset = transform @ (_QUERY/2, _QUERY/2, 1) - _CROP/2
    return (offset, n) if np.linalg.norm(offset) <= 38 else None


class DenseVerifier:
    def __init__(self, weights_path=None, device='cpu'):
        self._model = None
        self._device = device
        self.inferences = 0  # Counts actual model runs; observe-only, never a decision.
        if weights_path is None:
            return
        path = Path(weights_path)
        if not path.is_file():
            raise DenseModelError(f'LoFTR checkpoint not found: {path}')
        try:
            import torch
            from kornia.feature import LoFTR
            model = LoFTR(pretrained=None)  # Never resolve built-in URLs.
            state = torch.load(path, map_location='cpu', weights_only=True)
            model.load_state_dict(state.get('state_dict', state), strict=True)
            self._model = model.eval().to(device)
        except Exception as exc:
            raise DenseModelError(f'Cannot load local LoFTR checkpoint {path} on {device}: {exc}') from exc

    @property
    def ready(self):
        """True only when a local checkpoint was loaded; never triggers a download."""
        return self._model is not None

    def _match(self, mini, crop):
        import torch
        def tensor(gray):
            return torch.as_tensor(gray, device=self._device, dtype=torch.float32)[None,None] / 255
        try:
            with torch.inference_mode():
                self.inferences += 1
                result = self._model({'image0': tensor(mini), 'image1': tensor(crop)})
                return tuple(result[k].cpu().numpy() for k in ('keypoints0','keypoints1','confidence'))
        except Exception as exc:
            raise DenseModelError(f'LoFTR inference on {self._device} failed: {exc}') from exc

    def verify(self, rgb_minimap, gray_or_rgb_map, candidates, scale):
        """Refine supplied hypotheses only. Return (None, 0) for insufficient evidence."""
        if self._model is None or not candidates:
            return None, 0
        mini, terrain = np.asarray(rgb_minimap), np.asarray(gray_or_rgb_map)
        if (mini.ndim != 3 or mini.shape[2] != 3 or min(mini.shape[:2]) < 40
                or terrain.ndim not in (2,3) or terrain.ndim == 3 and terrain.shape[2] != 3
                or min(terrain.shape[:2]) < 2 or terrain.dtype != np.uint8 or mini.dtype != np.uint8
                or not math.isfinite(scale) or scale <= 0):
            return None, 0
        mini = cv2.resize(cv2.cvtColor(mini, cv2.COLOR_RGB2GRAY), (_QUERY, _QUERY))
        if mini[_MASK].std() < 2:
            return None, 0
        mini[~_MASK] = 0
        step = scale * (180/_QUERY)
        # Sample a fixed number of map pixels per candidate, including near
        # map edges. Crop the source first (remap has a 32767px size limit).
        h, w = terrain.shape[:2]
        delta = (np.arange(_CROP, dtype=np.float64) - _CROP/2)*step
        hits = []
        for x, y in candidates:
            if not (0 <= x < w and 0 <= y < h):
                continue
            xs, ys = delta + x, delta + y
            x0, y0 = max(0, math.floor(xs[0])), max(0, math.floor(ys[0]))
            x1, y1 = min(w, math.ceil(xs[-1])+2), min(h, math.ceil(ys[-1])+2)
            roi = terrain[y0:y1, x0:x1]
            if roi.ndim == 3:
                roi = cv2.cvtColor(roi, cv2.COLOR_RGB2GRAY)
            # WARP_INVERSE_MAP maps output sample coords to the original ROI.
            warp = np.array([[step,0,xs[0]-x0],[0,step,ys[0]-y0]])
            crop = cv2.warpAffine(roi, warp, (_CROP,_CROP), flags=cv2.INTER_LINEAR|cv2.WARP_INVERSE_MAP)
            valid = ((ys >= 0) & (ys < h-1))[:,None] & ((xs >= 0) & (xs < w-1))
            fit = _fit(*self._match(mini, crop), valid)
            if fit is not None:
                off, votes = fit
                xy = (float(x+step*off[0]), float(y+step*off[1]))
                if 0 <= xy[0] < w and 0 <= xy[1] < h:
                    hits.append((votes, xy))
        if not hits:
            return None, 0
        votes, xy = max(hits)
        if any(n >= .8*votes and math.dist(pos,xy) > max(3,10*step) for n,pos in hits):
            return None, 0
        return xy, votes
