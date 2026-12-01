"""Verify both original minimap recordings against the Susu valley image offline."""
import argparse
import json
import math
import sys
from pathlib import Path

import cv2
import numpy as np

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from susu_data import areas
from susu_tracker import tracker_for
from tools.replay_check import STATIC, MOVING, ROI, frame_at, open_video
from vision import load_gray


def samples(path, area, start, end):
    tracker = tracker_for(area)
    cap = open_video(path)
    x, y, w, h = ROI
    rows = []
    try:
        fps = cap.get(cv2.CAP_PROP_FPS)
        index = round(start * fps)
        cap.set(cv2.CAP_PROP_POS_FRAMES, index)
        for step in range(round(start * 5), round(end * 5) + 1):
            t = step / 5
            while index <= round(t * fps):
                if not cap.grab():
                    raise OSError(f'Missing frame at {t}')
                index += 1
            ok, frame = cap.retrieve()
            if not ok:
                raise OSError(f'Cannot decode frame at {t}')
            xy, trusted, _ = tracker.update(frame[y:y+h, x:x+w, ::-1], t)
            rows.append((t, xy, trusted))
    finally:
        cap.release()
    return rows


def heldout_center(area, moving):
    # Fit the end-of-run big map directly to Susu independently of the
    # production registration. The centered arrow is at crop (560,380).
    cap = open_video(moving)
    try:
        end = cv2.cvtColor(frame_at(cap, 30)[160:920, 400:1520], cv2.COLOR_BGR2GRAY)
    finally:
        cap.release()
    sift = cv2.SIFT_create(nfeatures=9000, contrastThreshold=.008)
    clahe = cv2.createCLAHE(3, (8, 8))
    p, d = sift.detectAndCompute(clahe.apply(end), None)
    q, e = sift.detectAndCompute(clahe.apply(load_gray(area['image'])), None)
    matcher = cv2.FlannBasedMatcher(dict(algorithm=1, trees=5), dict(checks=100))
    good = [a for a, b in matcher.knnMatch(d, e, k=2) if a.distance < .85*b.distance]
    source = np.float32([p[m.queryIdx].pt for m in good])
    target = np.float32([q[m.trainIdx].pt for m in good])
    matrix, mask = cv2.estimateAffinePartial2D(source, target, ransacReprojThreshold=3, maxIters=20000)
    if matrix is None or mask.sum() < 40 or not .31 < matrix[0, 0] < .34:
        raise ValueError('Held-out big map could not be independently registered')
    return (matrix @ (560, 380, 1)).tolist(), int(mask.sum())


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--static', type=Path, default=STATIC)
    parser.add_argument('--moving', type=Path, default=MOVING)
    args = parser.parse_args()
    if not args.static or not args.static.is_file():
        parser.error('provide a recording with --static or AZUR_STATIC_VIDEO')
    if not args.moving or not args.moving.is_file():
        parser.error('provide a recording with --moving or AZUR_MOVING_VIDEO')
    area = next(a for a in areas() if a['id'] == '100000')
    still = [r for r in samples(args.static, area, 7, 12) if r[0] >= 8]
    moving = [r for r in samples(args.moving, area, 4.6, 27.8) if r[0] >= 5]
    heldout, inliers = heldout_center(area, args.moving)
    last = next(row for row in reversed(moving) if row[2])
    drift = max(math.dist(r[1], still[0][1]) for r in still if r[2])
    error = math.dist(last[1], heldout)
    print(json.dumps(dict(static_samples=len(still), static_trusted=sum(r[2] for r in still),
                          static_drift_susu_px=drift, moving_samples=len(moving),
                          moving_trusted=sum(r[2] for r in moving), last_trusted_s=last[0],
                          last_xy=last[1], independent_endpoint=heldout,
                          endpoint_inliers=inliers, endpoint_error_susu_px=error), indent=2))
    return (all(r[2] for r in still) and drift <= 2 and sum(r[2] for r in moving) >= .95*len(moving)
            and last[0] >= 27.6 and error < 3)


if __name__ == '__main__':
    sys.exit(0 if main() else 1)
