"""Translation-only terrain matching for the north-up recorded minimap."""
from pathlib import Path
import math

import cv2
import numpy as np

from minimap_evidence import MotionHistory, canonical_mask, enough_terrain

ROOT = Path(__file__).resolve().parent
ROI = (55, 33, 180, 180)  # 1920 x 1080 client pixels, centered on the player
DEFAULT_MAP = ROOT / 'assets' / 'map.png'


def load_gray(path):
    image = cv2.imdecode(np.fromfile(path, np.uint8), cv2.IMREAD_GRAYSCALE)
    if image is None:
        raise ValueError(f'Cannot decode map: {path}')
    return image


# For CV_32F, OpenCV's automatic sigma=4 kernel is 33x33. Make
# that same footprint explicit so no admitted pixel samples excluded input.
_DETAIL_WIDTH = 33


def detail(gray):
    gray = gray.astype(np.float32)
    return gray - cv2.GaussianBlur(gray, (_DETAIL_WIDTH, _DETAIL_WIDTH), 4.0)


class Tracker:
    """Return last trusted map coordinate, current confidence and agreeing tile count.

    Inputs are RGB arrays containing only the configured square minimap crop.
    Times are monotonically increasing seconds. A missing or invalid crop freezes.
    """

    def __init__(self, map_path=None, scale=1.75):
        self.map = load_gray(DEFAULT_MAP if map_path is None else map_path)
        if not math.isfinite(scale) or scale < 0.5 or scale > 5:
            raise ValueError('scale must be between 0.5 and 5 map pixels per minimap pixel')
        self.base_scale = self.scale = float(scale)
        self.layers = {}
        self.position = self.pending = None
        self.locked = False
        self.last_time = self.last_good = None
        self.motion = MotionHistory()
        self.pending_scale = None

    def _votes(self, query, scale, anchor, *, usable=None):
        if scale not in self.layers:
            layer = cv2.resize(self.map, None, fx=1/scale, fy=1/scale, interpolation=cv2.INTER_AREA)
            self.layers[scale] = detail(layer)
        image = self.layers[scale]
        h, w = image.shape
        x0, y0, x1, y1 = 0, 0, w, h
        if anchor is not None:
            ax, ay = (round(v/scale) for v in anchor)
            x0, y0 = max(0, ax-115), max(0, ay-115)
            x1, y1 = min(w, ax+116), min(h, ay+116)
        region = image[y0:y1, x0:x1]
        if min(region.shape, default=0) < 31:
            return None, 0, 0.
        matches = []
        for index in range(12):
            angle = index * math.pi / 6
            dx, dy = round(54*math.cos(angle)), round(54*math.sin(angle))
            tx, ty = 90+dx-15, 90+dy-15
            if usable is not None and not usable[ty:ty+31, tx:tx+31].all():
                continue
            tile = query[ty:ty+31, tx:tx+31]
            if tile.std() < 0.8:
                continue
            scores = cv2.matchTemplate(region, tile, cv2.TM_CCOEFF_NORMED)
            # Include alternate local maxima: repeated contour lines can outrank the right patch.
            for _ in range(2):
                _, score, _, (x,y) = cv2.minMaxLoc(scores)
                if score < 0.38:
                    break
                matches.append((x+x0-dx+15,y+y0-dy+15,score,index))
                scores[max(0,y-5):y+6,max(0,x-5):x+6] = -1
        best = (None, 0, 0.)
        for x,y,_,_ in matches:
            group = {}
            for mx,my,score,i in matches:
                if (mx-x)**2 + (my-y)**2 <= 4.5**2 and (i not in group or group[i][2]<score):
                    group[i] = (mx,my,score)
            points = np.array(list(group.values()))
            xy = tuple((np.median(points[:,:2], axis=0)*scale).tolist())
            quality = float(np.mean(points[:,2]))
            if 0 <= xy[0] < self.map.shape[1] and 0 <= xy[1] < self.map.shape[0] and (len(group),quality) > best[1:]:
                best = xy,len(group),quality
        return best

    def reset_tracking(self):
        self.pending, self.locked, self.last_good = None, False, None
        self.motion.reset()

    def update(self, rgb_numpy_minimap, t_seconds, *, validate=None, accept=None, terrain_mask=None,
               allow_raw_fallback=False):
        """Retry raw only for small, optional symbol holes; motion still uses the mask."""
        t = float(t_seconds)
        frame = np.asarray(rgb_numpy_minimap)
        valid = (math.isfinite(t) and frame.ndim==3 and frame.shape[2]==3 and
                 min(frame.shape[:2]) >= 40 and frame.dtype==np.uint8)
        if not valid or (self.last_time is not None and t <= self.last_time):
            self.reset_tracking()
            return self.position,False,0
        if (self.last_time is not None and t-self.last_time > 1
                or self.motion.shape not in (None, frame.shape)
                or self.last_good is not None and t-self.last_good >= 3):
            self.reset_tracking()
        self.last_time = t
        canonical = cv2.resize(frame, (180, 180))
        mask = canonical_mask(terrain_mask, frame.shape)
        self.motion.advance(canonical, frame.shape, mask)
        usable = None
        if mask is not None and not mask.all():
            usable = cv2.erode(mask, np.ones((_DETAIL_WIDTH, _DETAIL_WIDTH), np.uint8),
                               borderType=cv2.BORDER_CONSTANT, borderValue=0)
            if not usable.any() and not (allow_raw_fallback and enough_terrain(mask)):
                self.pending, self.locked = None, False
                return self.position, False, 0
        # Never fill holes. Masked votes require the entire patch and blur
        # support to be clean; the same raw query then serves an optional retry.
        query = detail(cv2.cvtColor(canonical, cv2.COLOR_RGB2GRAY))
        anchor = self.position if self.last_good is not None else None
        scales = [self.pending_scale if self.pending is not None else self.scale]
        if anchor is None and self.pending is None:
            scales = list(dict.fromkeys([self.scale,self.base_scale] + [round(self.base_scale*f,3) for f in (0.95,1.05)]))
        vote_kwargs = {'usable': usable} if usable is not None else {}
        options = [(self._votes(query, s, anchor, **vote_kwargs), s) for s in scales]
        (xy,votes,quality),scale = max(options,key=lambda o:o[0][1:])
        if ((votes < 4 or quality < .48) and usable is not None and allow_raw_fallback
                and enough_terrain(mask)):
            (xy, votes, quality), scale = max(((self._votes(query, s, anchor), s) for s in scales),
                                             key=lambda option: option[0][1:])
        if votes < 4 or quality < .48:
            self.pending,self.locked = None,False
            return self.position,False,votes
        if not self.motion.gate.agrees(xy, t, self.motion.evidence, scale):
            self.pending, self.locked = None, False
            return self.position, False, votes
        continuous = self.motion.evidence is not None and self.motion.gate.position is not None
        if not (self.locked and (continuous or math.dist(xy, self.position) <= 55)
                or self.pending is not None and math.dist(self.pending, xy) <= 30):
            self.pending, self.pending_scale, self.locked = xy, scale, False
            return self.position, False, votes
        if validate is not None:
            validate()
        if accept is not None and not accept(xy, scale):
            self.pending, self.locked = None, False
            return self.position, False, votes
        self.motion.commit(xy, t, scale)
        self.scale = scale
        self.position,self.pending,self.locked,self.last_good = xy,None,True,t
        return xy,True,votes
