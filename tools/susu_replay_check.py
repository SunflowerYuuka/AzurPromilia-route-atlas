"""Score the original Susu minimap recordings or run a seeded motion-gate replay."""
import argparse
import json
import math
import sys
from pathlib import Path
from time import perf_counter

import cv2
import numpy as np

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from minimap_evidence import MotionHistory
from susu_data import areas
from susu_tracker import tracker_for
from tools.replay_check import STATIC, MOVING, ROI, frame_at, open_video
from vision import Tracker, load_gray


class NoMotionHistory(MotionHistory):
    """Replay-only control: same matcher/reset policy, without motion evidence."""
    def advance(self, canonical_rgb, shape, terrain_mask=None):
        self.shape = shape

    def commit(self, xy, t, scale):
        return self.gate.check(xy, t, None, scale)


def disable_motion(tracker):
    tracker.motion = NoMotionHistory()
    if getattr(tracker, 'recording', None) is not None:
        disable_motion(tracker.recording)
    return tracker


def samples(path, area, start, end, *, gated=True):
    tracker = tracker_for(area)
    if not gated:
        disable_motion(tracker)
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
            begin = perf_counter()
            xy, trusted, _ = tracker.update(frame[y:y+h, x:x+w, ::-1], t)
            rows.append((t, xy, trusted, (perf_counter()-begin)*1000))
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


def latency(values):
    p50, p95 = np.percentile(values, [50, 95])
    return {'p50': round(float(p50), 3), 'p95': round(float(p95), 3)}


def synthetic_replay():
    # Identical pixels and injected layer-2 candidates for both trackers. This
    # isolates layer 3 and includes a confident alias that a clean map may not produce.
    rng = np.random.default_rng(812)
    scenes = [cv2.GaussianBlur(rng.integers(0, 256, (240, 320), np.uint8), (5, 5), 1)
              for _ in range(2)]
    cases = []
    for step in range(50):
        dx = min(max(step-7, 0), 6)*8
        teleported = step >= 24
        x, y = ((700., 410.) if teleported else (300.+1.75*dx, 230.))
        left = 35 if teleported else 35+dx
        gray = scenes[teleported][25:205, left:left+180].copy()
        if 16 <= step < 19:
            gray[20:95, 80:168] = 180  # local opaque icon/overlay
        if step in (20, 21):
            gray.fill(0)
        truth = (x, y)
        alias = (x+26, y) if 3 <= step <= 5 else truth
        cases.append((cv2.cvtColor(gray, cv2.COLOR_GRAY2RGB), truth, alias))

    def run(gated):
        tracker = Tracker()
        if not gated:
            disable_motion(tracker)
        rows = []
        for step, (frame, truth, alias) in enumerate(cases):
            def votes(_query, _scale, anchor):
                if step in (20, 21) or (step >= 24 and anchor is not None and math.dist(anchor, truth) > 160):
                    return None, 0, 0.
                return alias, 8, .9
            tracker._votes = votes
            begin = perf_counter()
            pos, trusted, _ = tracker.update(frame, step/5)
            elapsed = (perf_counter()-begin)*1000
            rows.append((trusted, trusted and math.dist(pos, truth) <= 6, elapsed))
        recovery = {}
        for event, start, end in (('initial', 0, 3), ('occlusion', 22, 24), ('teleport', 24, len(rows))):
            recovery[event] = next((round((i-start)/5, 2) for i in range(start, end) if rows[i][1]), None)
        false_frames = [trusted and not correct for trusted, correct, _ in rows]
        return dict(false_jumps=sum(wrong and (i == 0 or not false_frames[i-1])
                                    for i, wrong in enumerate(false_frames)),
                    false_trusted_frames=sum(false_frames), failed_acquisitions=list(recovery.values()).count(None),
                    trusted_frames=sum(row[0] for row in rows), recovery_s=recovery,
                    per_frame_ms=latency([row[2] for row in rows]))

    return dict(fixture='seed-812 synthetic north-up terrain, injected layer-2 candidates', frames=len(cases),
                without_motion=run(False), with_motion=run(True))


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--static', type=Path, default=STATIC)
    parser.add_argument('--moving', type=Path, default=MOVING)
    parser.add_argument('--synthetic', action='store_true', help='compare on seeded terrain with known ground truth')
    args = parser.parse_args()
    if args.synthetic:
        print(json.dumps(synthetic_replay(), indent=2))
        return True
    if not args.static or not args.static.is_file():
        parser.error('provide a recording with --static or AZUR_STATIC_VIDEO')
    if not args.moving or not args.moving.is_file():
        parser.error('provide a recording with --moving or AZUR_MOVING_VIDEO')
    area = next(a for a in areas() if a['id'] == '100000')
    heldout, inliers = heldout_center(area, args.moving)
    def score(gated):
        still = [r for r in samples(args.static, area, 7, 12, gated=gated) if r[0] >= 8]
        moving = [r for r in samples(args.moving, area, 4.6, 27.8, gated=gated) if r[0] >= 5]
        first = next((r for r in still if r[2]), None)
        last = next((r for r in reversed(moving) if r[2]), None)
        drift = max((math.dist(r[1], first[1]) for r in still if r[2]), default=None)
        recoveries = []
        for rows in (still, moving):
            missing_since = None
            for t, _, ok, _ in rows:
                if not ok and missing_since is None:
                    missing_since = t
                if ok and missing_since is not None:
                    recoveries.append(round(t-missing_since, 2))
                    missing_since = None
        return dict(static_samples=len(still), static_trusted=sum(r[2] for r in still),
                    static_drift_susu_px=drift, moving_samples=len(moving),
                    moving_trusted=sum(r[2] for r in moving), last_trusted_s=last[0] if last else None,
                    last_xy=last[1] if last else None, endpoint_error_susu_px=math.dist(last[1], heldout) if last else None,
                    static_jump_frames=sum(r[2] and math.dist(r[1], first[1]) > 6 for r in still),
                    failed_acquisitions=sum(not any(r[2] for r in rows) for rows in (still, moving)),
                    recovery_s=recoveries, per_frame_ms=latency([r[3] for r in still+moving]))
    control, candidate = score(False), score(True)
    print(json.dumps(dict(independent_endpoint=heldout, endpoint_inliers=inliers,
                          without_motion=control, with_motion=candidate), indent=2))
    return (candidate['failed_acquisitions'] == 0 and candidate['static_trusted'] == candidate['static_samples']
            and candidate['static_drift_susu_px'] <= 2 and candidate['moving_trusted'] >= .95*candidate['moving_samples']
            and candidate['last_trusted_s'] >= 27.6 and candidate['endpoint_error_susu_px'] < 3)


if __name__ == '__main__':
    sys.exit(0 if main() else 1)
