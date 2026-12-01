"""Translation-only terrain matching for the north-up recorded minimap."""
from pathlib import Path
import math

import cv2
import numpy as np

ROOT = Path(__file__).resolve().parent
ROI = (55, 33, 180, 180)  # 1920 x 1080 client pixels, centered on the player
DEFAULT_MAP = ROOT / 'assets' / 'map.png'


def load_gray(path):
    image = cv2.imdecode(np.fromfile(path, np.uint8), cv2.IMREAD_GRAYSCALE)
    if image is None:
        raise ValueError(f'Cannot decode map: {path}')
    return image


def detail(gray):
    gray = gray.astype(np.float32)
    return gray - cv2.GaussianBlur(gray, (0, 0), 4.0)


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

    def _votes(self, query, scale, anchor):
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

    def update(self, rgb_numpy_minimap, t_seconds):
        t = float(t_seconds)
        frame = np.asarray(rgb_numpy_minimap)
        valid = (math.isfinite(t) and frame.ndim==3 and frame.shape[2]==3 and
                 min(frame.shape[:2]) >= 40 and frame.dtype==np.uint8)
        if not valid or (self.last_time is not None and t <= self.last_time):
            self.pending, self.locked = None,False
            return self.position,False,0
        if self.last_time is not None and t-self.last_time > 1:
            self.pending,self.locked = None,False
        self.last_time = t
        gray = cv2.cvtColor(cv2.resize(frame,(180,180)),cv2.COLOR_RGB2GRAY)
        query = detail(gray)
        anchor = self.position if self.last_good is not None and t-self.last_good<3 else None
        scales = [self.scale]
        if anchor is None and self.pending is None:
            scales = list(dict.fromkeys([self.scale,self.base_scale] + [round(self.base_scale*f,3) for f in (0.95,1.05)]))
        options = [(self._votes(query,s,anchor),s) for s in scales]
        (xy,votes,quality),scale = max(options,key=lambda o:o[0][1:])
        enough = votes>=4 and quality>=0.48
        if not enough:
            self.pending,self.locked = None,False
            return self.position,False,votes
        self.scale = scale
        if self.locked and math.dist(xy,self.position) > 55:
            self.locked = False
        if not self.locked and (self.pending is None or math.dist(self.pending,xy)>30):
            self.pending = xy
            return self.position,False,votes
        self.position,self.pending,self.locked,self.last_good = xy,None,True,t
        return xy,True,votes
