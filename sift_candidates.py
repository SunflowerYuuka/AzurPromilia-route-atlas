"""Recall-only north-up terrain search. A candidate is not a trusted fix."""
import math

import cv2
import numpy as np


# Map pixels per pixel of a normalized 180-pixel game minimap.
_SCALE = 1.75 * .326512


def _enhance(g, grid):
    return cv2.createCLAHE(3, (grid, grid)).apply(g)


def _channels(rgb):
    r, g, b = np.moveaxis(rgb.astype(np.float32), -1, 0)
    # Relative blueness separates water and vegetation despite brightness changes.
    water = np.clip(b - .65*r - .35*g, -40, 40)
    lum = .30*r + .59*g + .11*b
    return water, lum - cv2.GaussianBlur(lum, (0, 0), 2.5)


class CandidateIndex:
    """Index one area lazily. Consume only the game's square RGB minimap crop."""

    def __init__(self, area):
        self.area = area
        self.image = None
        self.mask = np.zeros((180, 180), np.uint8)
        cv2.circle(self.mask, (90, 90), 72, 255, -1)
        cv2.circle(self.mask, (90, 90), 15, 0, -1)
        self.layers = {}
        self.matcher = None

    def _build(self):
        bgr = cv2.imdecode(np.fromfile(self.area['image'], np.uint8), cv2.IMREAD_COLOR)
        if bgr is None:
            raise ValueError('Cannot decode area terrain')
        self.image = cv2.cvtColor(bgr, cv2.COLOR_BGR2GRAY)
        self.channels = _channels(cv2.resize(bgr[:, :, ::-1], None, fx=.5, fy=.5,
                                             interpolation=cv2.INTER_AREA))
        self.sift = cv2.SIFT_create(contrastThreshold=.008)
        k, d = self.sift.detectAndCompute(_enhance(self.image, 32), None)
        if d is not None and len(d) >= 3:
            self.points = np.float32([p.pt for p in k])
            self.matcher = cv2.FlannBasedMatcher(dict(algorithm=1, trees=4), dict(checks=48))
            self.matcher.add([d]); self.matcher.train()

    def _sift(self, gray):
        if self.matcher is None:
            return []
        k, d = self.sift.detectAndCompute(_enhance(gray, 3), self.mask)
        if d is None:
            return []
        pairs = [(m.queryIdx, m.trainIdx) for first, second, third in self.matcher.knnMatch(d, k=3)
                 for m in (first, second) if m.distance < .96 * third.distance]
        if len(pairs) < 2:
            return []
        q, t = np.asarray(pairs).T
        offs = np.float32([p.pt for p in k])[q] - 90
        targets = self.points[t]
        options = []
        for factor in (1., .8, 1.25, .65, 1.6, 2.):
            xy = targets - _SCALE*factor*offs
            # Sort into small cells rather than allocating an unbounded NxN matrix.
            cells = {}
            for i, key in enumerate(np.floor(xy / 4).astype(int)):
                cells.setdefault(tuple(key), []).append(i)
            for (x, y), ids in cells.items():
                near = [i for a in (x-1,x,x+1) for b in (y-1,y,y+1) for i in cells.get((a,b), ())]
                if len(near) < 2:
                    continue
                for i in ids:
                    group = np.asarray(near)[np.sum((xy[near]-xy[i])**2, axis=1) < 12.25]
                    if len(group) < 2:
                        continue
                    n = len(np.unique(np.round(targets[group]/3), axis=0))
                    if n >= 2 and np.linalg.norm(np.ptp(offs[group], axis=0)) > 14:
                        options.append((n, *np.median(xy[group], axis=0)))
        return options

    def _coarse(self, rgb, limit):
        # Evaluate masked ZNCC across the whole map, including BOTH candidate
        # sources' runner-up regions. Normalizers depend on the map, not frame.
        size = round(180*_SCALE*.5) | 1
        if min(self.channels[0].shape) < size:
            return []
        small = cv2.resize(rgb, (size, size), interpolation=cv2.INTER_AREA)
        mask = (cv2.resize(self.mask, (size,size), interpolation=cv2.INTER_AREA) > 245).astype(np.float32)
        count = mask.sum()
        scores = 0.
        total_weight = 0.
        for i, (world, patch) in enumerate(zip(self.channels, _channels(small))):
            kernel = mask*(patch - (patch*mask).sum()/count)
            norm = np.sqrt(np.sum(kernel*kernel))
            if norm < 1.5*np.sqrt(count):
                continue
            if i not in self.layers:
                sums = cv2.matchTemplate(world, mask, cv2.TM_CCORR)
                sums2 = cv2.matchTemplate(world*world, mask, cv2.TM_CCORR)
                self.layers[i] = np.sqrt(np.maximum(sums2 - sums*sums/count, count*2.25))
            weight = 1.5 if i == 0 else 1.
            scores += weight*cv2.matchTemplate(world, kernel, cv2.TM_CCORR)/(norm*self.layers[i])
            total_weight += weight
        if not total_weight:
            return []
        scores /= total_weight
        options = []
        for _ in range(limit):
            _, val, _, (x,y) = cv2.minMaxLoc(scores)
            if val < .22:
                break
            options.append((val, 2*x+size-1, 2*y+size-1))
            cv2.circle(scores, (x,y), 10, -1, -1)
        return options

    def propose(self, rgb, limit=3):
        rgb = np.asarray(rgb)
        if (limit <= 0 or rgb.dtype != np.uint8 or rgb.ndim != 3 or rgb.shape[2] != 3
                or min(rgb.shape[:2]) < 40):
            return []
        rgb = cv2.resize(rgb, (180, 180), interpolation=cv2.INTER_AREA)
        gray = cv2.cvtColor(rgb, cv2.COLOR_RGB2GRAY)
        if gray[self.mask != 0].std() < 1.:
            return []
        if self.image is None:
            self._build()
        # Bright objective badges obscure, rather than describe, the shoreline.
        # Fill small gaps for coarse correlation only; never generate SIFT votes
        # from invented pixels. Orange/white is an icon cue, not a map position.
        hue, sat, val = cv2.split(cv2.cvtColor(rgb, cv2.COLOR_RGB2HSV))
        badges = (((hue < 30) & (sat > 65) & (val > 140)) |
                  ((val > 175) & (sat < 85))).astype(np.uint8)
        badges = cv2.dilate(badges, cv2.getStructuringElement(cv2.MORPH_ELLIPSE, (9,9)))
        terrain = cv2.inpaint(rgb, badges, 5, cv2.INPAINT_TELEA) if np.any(badges) else rgb
        coarse = self._coarse(terrain, 2*limit)
        options = coarse.copy()
        for votes, x, y in self._sift(gray):
            nearby = max((s for s, cx, cy in coarse if math.hypot(cx-x,cy-y)<10), default=0.)
            score = .12*min(votes, 8) + .12*math.log1p(max(0, votes-8)) + .65*nearby
            options.append((score, x, y))
        result = []
        h,w = self.image.shape
        for _, x, y in sorted(options, reverse=True):
            if 0 <= x < w and 0 <= y < h and all(math.hypot(x-a, y-b) >= 18 for a,b in result):
                result.append((float(x),float(y)))
                if len(result) >= limit:
                    break
        return result
