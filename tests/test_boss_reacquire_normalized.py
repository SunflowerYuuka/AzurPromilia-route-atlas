"""Bounded, mask-aware normalized search when the masked SIFT candidate is missing.

The last trusted position is a search anchor only.  A candidate must still pass
the unchanged local verification (16 px) and the unchanged two-frame arrival
gate; no raw/unmasked fallback is allowed while a boss portrait is confirmed.
"""
import math
import unittest
from concurrent.futures import Future
from pathlib import Path
from unittest.mock import Mock, patch

import cv2
import numpy as np

import minimap_symbols
import susu_tracker
from vision import load_gray

ROOT = Path(__file__).resolve().parents[1]
ATLAS = ROOT / 'assets' / 'susu' / '100000-a07a3df7b411.webp'
TRUTH = (1020., 1127.)
GOLD = (200, 152, 72)
FACE = (64, 52, 44)


def terrain(size=180, seed=7):
    rng = np.random.default_rng(seed)
    base = cv2.GaussianBlur(rng.integers(10, 120, (size, size), np.uint8), (5, 5), 1.2)
    r = np.clip(base * .50, 0, 160)
    g = np.clip(base * .80 + 25, 0, 180)
    b = np.clip(base * .55 + 12, 0, 150)
    return np.ascontiguousarray(np.dstack((r, g, b)).astype(np.uint8))


def draw_boss(frame, centre=(120, 60), radius=19):
    out = frame.copy()
    cv2.circle(out, centre, radius - 2, FACE, -1)
    cv2.circle(out, centre, radius, GOLD, 4)
    cv2.circle(out, centre, 2, GOLD, -1)
    return out


def atlas_crop(scale=susu_tracker.MINIMAP_SCALE):
    bgr = cv2.imdecode(np.fromfile(str(ATLAS), np.uint8), cv2.IMREAD_COLOR)
    if bgr is None:
        raise unittest.SkipTest('atlas asset missing: %s' % ATLAS)
    rgb = cv2.cvtColor(bgr, cv2.COLOR_BGR2RGB)
    half = (180 - 1) / 2
    ys, xs = np.mgrid[0:180, 0:180].astype(np.float32)
    mapx = np.float32(TRUTH[0]) + (xs - half) * np.float32(scale)
    mapy = np.float32(TRUTH[1]) + (ys - half) * np.float32(scale)
    return cv2.remap(rgb, mapx, mapy, cv2.INTER_LINEAR, borderMode=cv2.BORDER_REFLECT)


class InlinePool:
    def __init__(self):
        self.jobs = []

    def submit(self, fn, *args):
        future = Future()
        self.jobs.append((future, fn, args))
        return future

    def finish(self):
        future, fn, args = self.jobs[-1]
        if not future.done():
            future.set_result(fn(*args))

    def shutdown(self, *_, **__):
        pass


class NormalizedReacquireTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cv2.setNumThreads(1)
        cls.local = susu_tracker.LocalTerrain(load_gray(ATLAS))

    def tracker(self, search, generation=1):
        tracker = susu_tracker.FastSusuTracker(self.local, search, InlinePool())
        tracker.position = TRUTH
        # A trusted fix of this capture generation is the only search anchor.
        tracker.anchor = (TRUTH, susu_tracker.MINIMAP_SCALE, generation)
        return tracker

    def run_miss_then_frame(self, tracker, first, second, mask, *, generation=1):
        pool = tracker.pool
        self.assertFalse(tracker.update(first, 0., boss_mask=mask, generation=generation)[1])
        self.assertEqual(len(pool.jobs), 1, 'masked frame did not start a search')
        pool.finish()
        self.assertFalse(tracker.update(second, .2, boss_mask=mask, generation=generation)[1])
        return tracker

    def test_masked_miss_uses_the_bounded_normalized_search_and_locks(self):
        framed = draw_boss(atlas_crop(), centre=(120, 60))
        mask = minimap_symbols.boss_avatar_holes(framed)
        self.assertIsNotNone(mask, 'fixture lost the portrait mask')
        search = Mock(return_value=(None, susu_tracker.MINIMAP_SCALE, 0, 'sift_miss'))
        tracker = self.tracker(search)

        with patch.object(tracker.local, 'recovery_match',
                          wraps=tracker.local.recovery_match) as bounded:
            second = framed.copy()
            second[4, 4] = (1, 2, 3)
            self.run_miss_then_frame(tracker, framed, second, mask)
            self.assertTrue(bounded.called, 'no bounded normalized search was attempted')
            args = bounded.call_args.args
            self.assertGreater(args[3], 0.)
            self.assertLessEqual(args[3], 64.)
            self.assertEqual(args[4][60, 120], 0, 'the portrait hole was not passed to the search')

        self.assertIsNotNone(tracker.normalized_pending,
                             'a reliable normalized candidate was dropped')
        anchor = tracker.normalized_pending[0]
        self.assertLess(math.dist(anchor, TRUTH), 3., 'normalized candidate is not the atlas fix')

        third = second.copy()
        third[6, 6] = (3, 4, 5)
        xy, trusted, _ = tracker.update(third, .4, boss_mask=mask, generation=1)
        self.assertTrue(trusted, 'the unchanged two-frame arrival gate did not confirm the candidate')
        self.assertLess(math.dist(xy, TRUTH), 3.)

    def test_no_normalized_search_without_a_confirmed_portrait(self):
        framed = atlas_crop()
        search = Mock(return_value=(None, susu_tracker.MINIMAP_SCALE, 0, 'sift_miss'))
        tracker = self.tracker(search)
        with patch.object(tracker.local, 'recovery_match',
                          wraps=tracker.local.recovery_match) as bounded:
            second = framed.copy()
            second[4, 4] = (1, 2, 3)
            self.assertFalse(tracker.update(framed, 0., generation=1)[1])
            tracker.pool.finish()
            self.assertFalse(tracker.update(second, .2, generation=1)[1])
            self.assertFalse(bounded.called, 'unmasked frames re-entered a normalized fallback')
        self.assertIsNone(tracker.pending)
        self.assertIsNone(tracker.normalized_pending)

    def test_non_atlas_terrain_is_not_locked(self):
        framed = draw_boss(terrain(seed=3), centre=(120, 60))
        mask = minimap_symbols.boss_avatar_holes(framed)
        self.assertIsNotNone(mask)
        search = Mock(return_value=(None, susu_tracker.MINIMAP_SCALE, 0, 'sift_miss'))
        tracker = self.tracker(search)
        second = framed.copy()
        second[4, 4] = (1, 2, 3)
        self.assertFalse(tracker.update(framed, 0., boss_mask=mask, generation=1)[1])
        tracker.pool.finish()
        self.assertFalse(tracker.update(second, .2, boss_mask=mask, generation=1)[1])
        self.assertIsNone(tracker.pending, 'arbitrary terrain produced a trusted candidate')
        self.assertIsNone(tracker.normalized_pending)
        third = second.copy()
        third[6, 6] = (3, 4, 5)
        self.assertFalse(tracker.update(third, .4, boss_mask=mask, generation=1)[1])


class NormalizedAnchorScopeTests(unittest.TestCase):
    """The bounded fallback may only use a same-generation trusted anchor and
    its recorded scale; the two-frame recheck must stay in that generation."""

    @classmethod
    def setUpClass(cls):
        cv2.setNumThreads(1)
        cls.local = susu_tracker.LocalTerrain(load_gray(ATLAS))

    def make(self, scale):
        search = Mock(return_value=(TRUTH, scale, 4, ''))
        return susu_tracker.FastSusuTracker(self.local, search, InlinePool()), search

    def lock(self, tracker, scale):
        frame = draw_boss(atlas_crop(scale), centre=(120, 60))
        mask = minimap_symbols.boss_avatar_holes(frame)
        self.assertIsNotNone(mask, 'fixture lost the portrait mask')
        tracker.update(frame, 0., boss_mask=mask, generation=1)
        tracker.pool.finish()
        second = frame.copy()
        second[4, 4] = (1, 2, 3)
        tracker.update(second, .2, boss_mask=mask, generation=1)
        third = second.copy()
        third[6, 6] = (3, 4, 5)
        xy, trusted, _ = tracker.update(third, .4, boss_mask=mask, generation=1)
        self.assertTrue(trusted, 'fixture did not lock')
        self.assertLess(math.dist(xy, TRUTH), 3.)
        return frame, mask

    def miss_then_process(self, tracker, frame, mask, t, generation):
        tracker.last_good = None
        tracker.next_search = -math.inf
        tracker.update(frame, t, boss_mask=mask, generation=generation)
        tracker.pool.finish()
        second = frame.copy()
        second[8, 8] = (9, 8, 7)
        tracker.update(second, t + .2, boss_mask=mask, generation=generation)
        return second

    def test_fallback_uses_the_last_trusted_scale(self):
        scale = .7
        tracker, search = self.make(scale)
        frame, mask = self.lock(tracker, scale)
        search.return_value = (None, scale, 0, 'sift_miss')
        with patch.object(tracker.local, 'recovery_match',
                          wraps=tracker.local.recovery_match) as bounded:
            second = self.miss_then_process(tracker, frame, mask, 1.0, 1)
            self.assertTrue(bounded.called, 'fallback did not run')
            self.assertAlmostEqual(bounded.call_args.args[2], scale, places=6,
                                   msg='fallback used a hard-coded scale instead of the trusted one')
            self.assertIsNotNone(tracker.normalized_pending,
                                 'a reliable same-generation candidate was dropped')
            third = second.copy()
            third[10, 10] = (4, 5, 6)
            xy, trusted, _ = tracker.update(third, 1.4, boss_mask=mask, generation=1)
            self.assertTrue(trusted, 'same-generation two-frame recheck did not confirm')
            self.assertLess(math.dist(xy, TRUTH), 3.)

    def test_anchor_is_not_used_across_generations_without_recovery(self):
        tracker, search = self.make(susu_tracker.MINIMAP_SCALE)
        frame, mask = self.lock(tracker, susu_tracker.MINIMAP_SCALE)
        self.assertFalse(tracker.recovery_enabled)
        search.return_value = (None, susu_tracker.MINIMAP_SCALE, 0, 'sift_miss')
        with patch.object(tracker.local, 'recovery_match',
                          wraps=tracker.local.recovery_match) as bounded:
            tracker.last_good = None
            tracker.next_search = -math.inf
            tracker.update(frame, 1.0, boss_mask=mask, generation=2)
            tracker.pool.finish()
            second = frame.copy()
            second[8, 8] = (9, 8, 7)
            tracker.update(second, 1.2, boss_mask=mask, generation=2)
            self.assertFalse(bounded.called,
                             'a stale cross-generation position was used as a search anchor')
            self.assertIsNone(getattr(tracker, 'normalized_pending', None))

    def test_anchor_survives_a_long_same_generation_loss(self):
        scale = .7
        tracker, search = self.make(scale)
        frame, mask = self.lock(tracker, scale)
        search.return_value = (None, scale, 0, 'sift_miss')
        with patch.object(tracker.local, 'recovery_match',
                          wraps=tracker.local.recovery_match) as bounded:
            self.miss_then_process(tracker, frame, mask, 3.0, 1)
            self.assertTrue(bounded.called,
                            'a same-generation long loss lost its search anchor')
            self.assertAlmostEqual(bounded.call_args.args[2], scale, places=6)
            self.assertIsNotNone(tracker.normalized_pending)

    def test_normalized_pending_is_not_rechecked_across_generations(self):
        tracker, search = self.make(susu_tracker.MINIMAP_SCALE)
        frame, mask = self.lock(tracker, susu_tracker.MINIMAP_SCALE)
        search.return_value = (None, susu_tracker.MINIMAP_SCALE, 0, 'sift_miss')
        tracker.last_good = None
        tracker.next_search = -math.inf
        tracker.update(frame, 1.0, boss_mask=mask, generation=1)
        tracker.pool.finish()
        second = frame.copy()
        second[8, 8] = (9, 8, 7)
        tracker.update(second, 1.2, boss_mask=mask, generation=1)
        self.assertIsNotNone(getattr(tracker, 'normalized_pending', None),
                             'fixture did not create a normalized pending candidate')
        third = second.copy()
        third[10, 10] = (4, 5, 6)
        xy, trusted, _ = tracker.update(third, 1.4, boss_mask=mask, generation=2)
        self.assertFalse(trusted, 'normalized pending was rechecked across a capture generation')
        self.assertIsNone(tracker.normalized_pending)


if __name__ == '__main__':
    unittest.main()
