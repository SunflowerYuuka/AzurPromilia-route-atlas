"""Offline north-up minimap localization in the selected Susu image's pixels."""
import math

import cv2
import numpy as np

from vision import Tracker, load_gray

# RANSAC similarity fit from the 1120x760 recording map to this image revision.
# 153 inliers. The small off-diagonal terms account for subpixel fit noise.
VALLEY_IMAGE = '100000-a07a3df7b411.webp'
RECORDING_TO_VALLEY = np.array([[.326512, .00013335, 554.3774],
                                [-.00013335, .326512, 1046.5686]])
MINIMAP_SCALE = 1.75 * .326512


class SusuTracker:
    def __init__(self, area):
        self.area = area
        self.recording = Tracker() if (area['id'] == '100000' and
                                       area['image'].name == VALLEY_IMAGE) else None
        self.sift = cv2.SIFT_create(contrastThreshold=.008)
        self.index = None
        self.position = self.pending = self.last_time = None
        self.locked = False
        self.mask = np.zeros((180, 180), np.uint8)
        cv2.circle(self.mask, (90, 90), 76, 255, -1)
        cv2.circle(self.mask, (90, 90), 13, 0, -1)

    def _terrain(self, frame):
        gray = cv2.cvtColor(cv2.resize(frame, (180, 180)), cv2.COLOR_RGB2GRAY)
        enhanced = cv2.createCLAHE(3, (3, 3)).apply(gray)
        keys, descriptors = self.sift.detectAndCompute(enhanced, self.mask)
        if descriptors is None or len(keys) < 6:
            return None, 0
        if self.index is None:
            terrain = load_gray(self.area['image'])
            enhanced_map = cv2.createCLAHE(3, (32, 32)).apply(terrain)
            points, features = self.sift.detectAndCompute(enhanced_map, None)
            if features is None or len(points) < 2:
                return None, 0
            self.points = np.float32([k.pt for k in points])
            self.index = cv2.FlannBasedMatcher(dict(algorithm=1, trees=4), dict(checks=80))
            self.index.add([features])
            self.index.train()
        matches = [m for m, n in self.index.knnMatch(descriptors, k=2)
                   if m.distance < .88 * n.distance]
        if len(matches) < 6:
            return None, 0
        offsets = np.float32([keys[m.queryIdx].pt for m in matches]) - 90
        target = self.points[[m.trainIdx for m in matches]]
        # With a north-up camera, independent terrain features vote for a
        # common center. Try nearby scales for region or HUD zoom differences.
        best_xy, best_votes = None, 0
        for scale in (MINIMAP_SCALE, MINIMAP_SCALE*.8, MINIMAP_SCALE*1.25,
                      MINIMAP_SCALE*.65, MINIMAP_SCALE*1.6, MINIMAP_SCALE*2):
            centers = target - scale*offsets
            distances = np.linalg.norm(centers[:, None] - centers, axis=2)
            groups = distances < 2.8
            group = groups[groups.sum(axis=1).argmax()]
            # Multiple SIFT orientations on one landmark are a single vote.
            locations = np.unique(np.round(target[group]/3), axis=0)
            votes = len(locations)
            if votes < 6 or votes <= best_votes:
                continue
            if min(np.linalg.eigvalsh(np.cov(offsets[group].T))) < 55:
                continue
            xy = np.median(centers[group], axis=0)
            if 0 <= xy[0] < self.area['width'] and 0 <= xy[1] < self.area['height']:
                best_xy, best_votes = tuple(map(float, xy)), votes
        return best_xy, best_votes

    def update(self, rgb_numpy_minimap, t_seconds):
        frame = np.asarray(rgb_numpy_minimap)
        t = float(t_seconds)
        if (not math.isfinite(t) or frame.ndim != 3 or frame.shape[2] != 3 or
                frame.dtype != np.uint8 or min(frame.shape[:2]) < 40 or
                (self.last_time is not None and t <= self.last_time)):
            if self.recording is not None:
                self.recording.update(frame, t)
            self.pending, self.locked = None, False
            return self.position, False, 0
        if self.last_time is not None and t-self.last_time > 1:
            self.pending, self.locked = None, False
        self.last_time = t
        if self.recording is not None:
            local, ok, votes = self.recording.update(frame, t)
            if ok:
                self.position = tuple((RECORDING_TO_VALLEY @ (*local, 1.)).tolist())
                self.pending, self.locked = None, True
                return self.position, True, votes
            # Give the recorded terrain's first observation one confirmation
            # frame before building the larger full-region feature index.
            if self.recording.pending is not None:
                self.pending, self.locked = None, False
                return self.position, False, votes
        xy, votes = self._terrain(frame)
        if xy is None:
            self.pending, self.locked = None, False
            return self.position, False, votes
        if not (self.locked and math.dist(self.position, xy) <= 25 or
                self.pending is not None and math.dist(self.pending, xy) <= 15):
            self.pending, self.locked = xy, False
            return self.position, False, votes
        self.position, self.pending, self.locked = xy, None, True
        return xy, True, votes


def tracker_for(area):
    """Construct an independent tracker for a susu_data.areas() record."""
    return SusuTracker(area)
