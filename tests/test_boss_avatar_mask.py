"""Boss circular-avatar occlusion: the portrait body and its outer rim are
removed from terrain evidence, while the frame itself is never dropped,
inpainted, or re-admitted through a raw regional fallback.

Synthetic fixtures only (no screenshots).  The real local3 frames image-100-412
(bright-gold cover) and image-116-489 (circular portrait) stay out of the
repository; shape evidence, not a colour prior, decides what becomes a hole.
"""
import sys
import math
import unittest
from concurrent.futures import Future
from pathlib import Path
from queue import Queue
from types import SimpleNamespace
from unittest.mock import Mock, patch

import cv2
import numpy as np

import dense_verify
import minimap_evidence
import minimap_symbols
import overlay
import sift_candidates
import susu_tracker
from vision import load_gray

ROOT = Path(__file__).resolve().parents[1]
ATLAS = ROOT / 'assets' / 'susu' / '100000-a07a3df7b411.webp'
TRUTH = (1020., 1127.)

GOLD = (200, 152, 72)
FACE = (64, 52, 44)
PALE_GOLD = (246, 228, 168)  # overexposed "bright gold cover" core, like image-100-412


def terrain(size=180, seed=7):
    """Deterministic green terrain with no bright or gold HUD palette."""
    rng = np.random.default_rng(seed)
    base = cv2.GaussianBlur(rng.integers(10, 120, (size, size), np.uint8), (5, 5), 1.2)
    r = np.clip(base * .50, 0, 160)
    g = np.clip(base * .80 + 25, 0, 180)
    b = np.clip(base * .55 + 12, 0, 150)
    return np.ascontiguousarray(np.dstack((r, g, b)).astype(np.uint8))


def draw_boss(frame, centre=(120, 60), radius=19, face=FACE):
    """Compact gold ring with a dark portrait body, as on the real marker."""
    out = frame.copy()
    cv2.circle(out, centre, radius - 2, face, -1)
    cv2.circle(out, centre, radius, GOLD, 4)
    cv2.circle(out, centre, 2, GOLD, -1)
    return out


def atlas_crop():
    bgr = cv2.imdecode(np.fromfile(str(ATLAS), np.uint8), cv2.IMREAD_COLOR)
    if bgr is None:
        raise unittest.SkipTest('atlas asset missing: %s' % ATLAS)
    rgb = cv2.cvtColor(bgr, cv2.COLOR_BGR2RGB)
    half, scale = (180 - 1) / 2, susu_tracker.MINIMAP_SCALE
    ys, xs = np.mgrid[0:180, 0:180].astype(np.float32)
    mapx = np.float32(TRUTH[0]) + (xs - half) * np.float32(scale)
    mapy = np.float32(TRUTH[1]) + (ys - half) * np.float32(scale)
    return cv2.remap(rgb, mapx, mapy, cv2.INTER_LINEAR, borderMode=cv2.BORDER_REFLECT)


def draw_icons(frame, count):
    """Opaque HUD markers: a mask of one portrait must not re-admit these."""
    out = frame.copy()
    for index in range(count):
        angle = index * 2.399963
        radius = 14. + 46. * ((index * 37) % 100) / 99.
        x, y = int(round(90 + radius * np.cos(angle))), int(round(90 + radius * np.sin(angle)))
        if not (10 <= x < 170 and 10 <= y < 170):
            continue
        cv2.circle(out, (x, y), 9, (26, 22, 20), -1)
        cv2.circle(out, (x, y), 8, (255, 196, 64), -1)
        cv2.circle(out, (x, y), 4, (238, 238, 238), -1)
    return out


class BossDetectorTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cv2.setNumThreads(1)

    def test_portrait_and_outer_rim_become_a_canonical_hole(self):
        frame = draw_boss(terrain())
        mask = minimap_symbols.boss_avatar_holes(frame)
        self.assertIsNotNone(mask, 'circular avatar was not excluded at all')
        self.assertEqual(mask.shape, (180, 180))
        self.assertEqual(mask[60, 120], 0, 'portrait centre stayed terrain')
        self.assertEqual(mask[60, 120 + 24], 0, 'outer rim beyond the gold ring stayed terrain')
        self.assertEqual(mask[60, 120 + 40], 255, 'terrain away from the marker must stay terrain')
        self.assertGreater(np.count_nonzero(mask), .85 * 180 * 180,
                           'one portrait must not paint over the whole crop')

    def test_bright_gold_cover_with_pale_core_is_not_a_circular_avatar(self):
        """A bright-gold cover is not shape evidence; keep the conservative status quo."""
        frame = terrain()
        cv2.circle(frame, (120, 60), 17, PALE_GOLD, -1)
        cv2.circle(frame, (120, 60), 21, GOLD, 4)
        self.assertIsNone(minimap_symbols.boss_avatar_holes(frame),
                          'bright gold cover was claimed as a boss portrait')

    def test_frame_at_the_player_centre_is_left_alone(self):
        frame = draw_boss(terrain(), centre=(90, 90))
        self.assertIsNone(minimap_symbols.boss_avatar_holes(frame),
                          'centre frame was masked without offset evidence')

    def test_avatar_truncated_by_the_crop_edge_is_not_masked(self):
        frame = terrain(150)
        cv2.circle(frame, (6, 75), 15, FACE, -1)
        cv2.circle(frame, (6, 75), 18, GOLD, 4)
        self.assertIsNone(minimap_symbols.boss_avatar_holes(frame),
                          'truncated frame was masked as a whole portrait')

    def test_scaled_roi_keeps_the_canonical_portrait_hole(self):
        """A 150 px capture crop (scaled ROI) yields the same canonical exclusion."""
        full = draw_boss(terrain(), centre=(120, 60))
        scaled = cv2.resize(full, (150, 150), interpolation=cv2.INTER_AREA)
        mask = minimap_symbols.boss_avatar_holes(scaled)
        self.assertIsNotNone(mask, 'scaled ROI lost the portrait detection')
        self.assertEqual(mask.shape, (180, 180))
        canonical = minimap_evidence.canonical_mask(mask, (150, 150, 3))
        self.assertEqual(canonical[60, 120], 0, 'portrait hole was projected away')
        self.assertEqual(canonical[10, 10], 1, 'clean terrain was excluded')


class BossMaskConsistencyTests(unittest.TestCase):
    def test_portrait_mask_keeps_the_established_icon_holes(self):
        """A confirmed portrait must not re-admit other HUD icons into the recheck."""
        iconed = draw_icons(atlas_crop(), 16)
        framed = draw_boss(iconed, centre=(30, 150))
        boss = minimap_symbols.boss_avatar_holes(framed)
        self.assertIsNotNone(boss, 'fixture did not contain a detectable portrait')
        ys, xs = np.nonzero(np.all(iconed == (238, 238, 238), axis=2))
        far = int(np.argmax((xs - 30) ** 2 + (ys - 150) ** 2))
        icon_y, icon_x = int(ys[far]), int(xs[far])
        local = Mock()
        local.match.return_value = TRUTH
        tracker = susu_tracker.FastSusuTracker(local, Mock(), Mock())
        tracker.position, tracker.scale, tracker.last_good = TRUTH, susu_tracker.MINIMAP_SCALE, 0.
        tracker.update(framed, .2, boss_mask=boss)
        keep = local.match.call_args.args[4]
        self.assertEqual(keep[icon_y, icon_x], 0,
                         'ordinary HUD icon returned to the local recheck')
        self.assertEqual(keep[150, 30], 0, 'portrait returned to the local recheck')


class InlinePool:
    """Deterministic stand-in for the tracker's search pool."""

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


class BossMaskedSearchTests(unittest.TestCase):
    """The remaining terrain must produce candidates; the avatar never votes."""

    @classmethod
    def setUpClass(cls):
        cv2.setNumThreads(1)
        from susu_data import areas
        cls.area = next(a for a in areas() if a['id'] == '100000')
        cls.tracker = susu_tracker.SusuTracker(cls.area)
        cls.tracker.recording = None
        cls.clean = atlas_crop()
        ys, xs = np.mgrid[0:180, 0:180]
        cls.hole = (xs >= 38) & (xs < 82) & (ys >= 38) & (ys < 82)
        cls.mask = np.uint8(~cls.hole) * 255

    def test_query_features_keep_descriptor_support_out_of_the_hole(self):
        keys, descriptors = self.tracker._query_features(self.clean, self.mask)
        self.assertIsNotNone(descriptors, 'masked SIFT produced no query features at all')
        self.assertGreaterEqual(len(keys), 6)
        for key in keys:
            radius = int(math.ceil(1.8 * float(key.size))) + 2
            x, y = int(key.pt[0]), int(key.pt[1])
            self.assertGreaterEqual(x - radius, 0)
            self.assertGreaterEqual(y - radius, 0)
            self.assertLess(x + radius, 180)
            self.assertLess(y + radius, 180)
            support = self.mask[y-radius:y+radius+1, x-radius:x+radius+1]
            self.assertTrue((support > 0).all(),
                            'SIFT descriptor support touched the excluded region')

    def test_masked_sift_ignores_the_hole_pixels_entirely(self):
        rng = np.random.default_rng(7)
        a, b = self.clean.copy(), self.clean.copy()
        a[self.hole] = rng.integers(0, 256, (int(self.hole.sum()), 3), np.uint8)
        b[self.hole] = rng.integers(0, 256, (int(self.hole.sum()), 3), np.uint8)
        before = a.copy()
        masked_a = self.tracker._terrain(a, self.mask)
        masked_b = self.tracker._terrain(b, self.mask)
        self.assertIsNotNone(masked_a[0], 'masked SIFT found no terrain candidate')
        self.assertLess(math.dist(masked_a[0], TRUTH), 3)
        self.assertEqual(masked_a, masked_b,
                         'masked SIFT still used pixels from the excluded region')
        np.testing.assert_array_equal(a, before, 'the captured crop must never be repainted')
        self.assertNotEqual(self.tracker._terrain(a), self.tracker._terrain(b),
                            'control: without the mask, hole pixels must affect the search')

    def test_fast_tracker_generates_a_candidate_from_masked_terrain(self):
        """Real atlas terrain plus a synthetic avatar: the rest still yields a fix."""
        framed = draw_boss(atlas_crop(), centre=(120, 60))
        boss = minimap_symbols.boss_avatar_holes(framed)
        self.assertIsNotNone(boss)
        pool = InlinePool()

        def search(frame, mask=None):
            canonical = cv2.resize(frame, (180, 180))
            xy, votes, scale = self.tracker._terrain(canonical, mask)
            return xy, scale, votes, ''

        local = susu_tracker.LocalTerrain(load_gray(ATLAS))
        tracker = susu_tracker.FastSusuTracker(local, search, pool)
        self.assertFalse(tracker.update(framed, 0., boss_mask=boss)[1])
        self.assertEqual(len(pool.jobs), 1, 'masked avatar frame was not searched')
        self.assertEqual(len(pool.jobs[0][2]), 2, 'the search did not receive the frame and mask')
        pool.finish()
        second = framed.copy()
        second[100:104, 100:104] = (9, 8, 7)
        self.assertFalse(tracker.update(second, .2,
                                        boss_mask=minimap_symbols.boss_avatar_holes(second))[1])
        third = second.copy()
        third[130:134, 130:134] = (3, 4, 5)
        xy, trusted, _ = tracker.update(third, .4,
                                        boss_mask=minimap_symbols.boss_avatar_holes(third))
        self.assertTrue(trusted, 'a masked candidate never completed the two-frame recheck')
        self.assertLess(math.dist(xy, TRUTH), 3)

    def test_real_fast_search_uses_masked_sift_and_skips_unmaskable_engines(self):
        frame = draw_boss(terrain(), centre=(120, 60))
        mask = minimap_symbols.boss_avatar_holes(frame)
        pool = InlinePool()
        with patch.object(dense_verify, 'DenseVerifier') as verifier_cls, \
                patch.object(sift_candidates, 'CandidateIndex') as index_cls, \
                patch.object(susu_tracker.SusuTracker, '_terrain',
                             return_value=(None, 0, susu_tracker.MINIMAP_SCALE)) as masked_terrain:
            verifier_cls.return_value.ready = True
            tracker = susu_tracker.tracker_for(self.area, fast=True, loftr_weights='fake', device='cpu')
            tracker.pool.shutdown(wait=True)
            tracker.warming = None
            tracker.pool = pool
            try:
                self.assertFalse(tracker.update(frame, 0., boss_mask=mask)[1])
                self.assertEqual(len(pool.jobs), 1, 'unlocked avatar frame submitted no search')
                pool.finish()
                changed = frame.copy()
                changed[4, 4] = (1, 2, 3)
                tracker.update(changed, .2, boss_mask=minimap_symbols.boss_avatar_holes(changed))
            finally:
                tracker.close()
        self.assertTrue(masked_terrain.called, 'the masked SIFT query never ran')
        self.assertEqual(masked_terrain.call_args.args[1].shape, (180, 180))
        self.assertEqual(masked_terrain.call_args.args[1][60, 120], 0,
                         'the avatar hole never reached the SIFT query')
        self.assertFalse(index_cls.return_value.propose.called,
                         'unmaskable coarse/SIFT index search ran on a masked frame')
        self.assertFalse(verifier_cls.return_value.verify.called,
                         'unmaskable LoFTR ran on a masked frame')


class BossTrackerGateTests(unittest.TestCase):
    def locked_tracker(self):
        local = Mock()
        local.match.return_value = (100., 100.)
        pool = Mock()
        search = Mock()
        tracker = susu_tracker.FastSusuTracker(local, search, pool)
        tracker.position, tracker.scale, tracker.last_good = (100., 100.), 1., 0.
        return tracker, local, pool, search

    def test_confirmed_avatar_still_submits_a_masked_candidate_search(self):
        """Avatar frames keep searching the remaining terrain, never the raw frame."""
        frame = draw_boss(terrain(), centre=(120, 60))
        mask = minimap_symbols.boss_avatar_holes(frame)
        local, pool, search = Mock(), Mock(), Mock()
        tracker = susu_tracker.FastSusuTracker(local, search, pool)
        self.assertFalse(tracker.update(frame, 0., boss_mask=mask, allow_raw_fallback=True)[1])
        pool.submit.assert_called_once()
        args = pool.submit.call_args.args
        self.assertIs(args[0], search)
        self.assertEqual(len(args), 3, 'a masked search must carry the mask, not the raw frame')
        keep = args[2]
        self.assertEqual(keep[60, 120], 0, 'avatar pixels reached the candidate search')
        self.assertEqual(keep[10, 10], 1, 'clean terrain was withheld from the candidate search')

    def test_avatar_frame_without_enough_terrain_does_not_submit(self):
        frame = draw_boss(terrain(), centre=(120, 60))
        local, pool, search = Mock(), Mock(), Mock()
        tracker = susu_tracker.FastSusuTracker(local, search, pool)
        self.assertFalse(tracker.update(frame, 0., boss_mask=np.zeros((180, 180), np.uint8))[1])
        pool.submit.assert_not_called()

    def test_old_non_boss_partial_mask_gate_is_unchanged(self):
        mask = np.full((180, 180), 255, np.uint8)
        mask[40:50, 40:50] = 0
        local, pool, search = Mock(), Mock(), Mock()
        tracker = susu_tracker.FastSusuTracker(local, search, pool)
        self.assertFalse(tracker.update(terrain(), 0., terrain_mask=mask)[1])
        pool.submit.assert_not_called()

    def test_confirmed_avatar_mask_reaches_local_recheck(self):
        """The partial mask must still reach the local recheck and the motion mask."""
        frame = draw_boss(terrain(), centre=(120, 60))
        mask = minimap_symbols.boss_avatar_holes(frame)
        tracker, local, pool, _ = self.locked_tracker()
        xy, trusted, _ = tracker.update(frame, .2, boss_mask=mask, allow_raw_fallback=True)
        self.assertTrue(trusted)
        self.assertEqual(xy, (100., 100.))
        keep = local.match.call_args.args[4]
        self.assertEqual(keep[60, 120], 0, 'avatar portrait reached the local recheck')
        self.assertEqual(keep[10, 10], 1, 'clean terrain was withheld from the recheck')
        self.assertEqual(tracker.motion.previous_mask[60, 120], 0,
                         'avatar pixels reached the motion mask')

    def test_masked_candidate_still_needs_an_independent_second_frame(self):
        pool = InlinePool()
        local = Mock()
        local.match.return_value = (700., 430.)
        search = Mock(return_value=((700., 430.), 1., 12, ''))
        tracker = susu_tracker.FastSusuTracker(local, search, pool)
        first = draw_boss(terrain(seed=11), centre=(120, 60))
        self.assertFalse(tracker.update(first, 0., boss_mask=minimap_symbols.boss_avatar_holes(first))[1])
        self.assertEqual(len(pool.jobs), 1)
        pool.finish()
        second = first.copy()
        second[100:104, 100:104] = (9, 8, 7)
        second_mask = minimap_symbols.boss_avatar_holes(second)
        self.assertFalse(tracker.update(second, .2, boss_mask=second_mask)[1])
        self.assertIsNotNone(tracker.pending, 'masked candidate became trusted without a recheck')
        # Identical pixels cannot confirm the pending candidate.
        self.assertFalse(tracker.update(second.copy(), .3, boss_mask=second_mask)[1])
        self.assertEqual(tracker.last_stage, 'duplicate')
        self.assertIsNotNone(tracker.pending)
        third = second.copy()
        third[130:134, 130:134] = (3, 4, 5)
        xy, trusted, _ = tracker.update(third, .4,
                                        boss_mask=minimap_symbols.boss_avatar_holes(third))
        self.assertTrue(trusted, 'a masked candidate never completed its two-frame check')
        self.assertEqual(xy, (700., 430.))
        self.assertEqual(local.match.call_args.args[4][60, 120], 0,
                         'the second frame recheck did not carry the avatar hole')

    def test_legacy_tracker_still_searches_the_remaining_terrain_masked(self):
        frame = draw_boss(terrain(), centre=(120, 60))
        mask = minimap_symbols.boss_avatar_holes(frame)
        tracker = susu_tracker.SusuTracker({'id': 'test', 'image': Path('unused')})
        with patch.object(tracker, '_terrain', return_value=((700., 430.), 9, 1.)) as masked_terrain, \
                patch.object(tracker, 'dense_fallback', side_effect=AssertionError('unmaskable LoFTR')):
            self.assertFalse(tracker.update(frame, 0, boss_mask=mask, allow_raw_fallback=True)[1])
        self.assertTrue(masked_terrain.called, 'legacy SIFT never ran on the masked frame')
        self.assertEqual(masked_terrain.call_args.args[1].shape, (180, 180))
        self.assertEqual(masked_terrain.call_args.args[1][60, 120], 0,
                         'the avatar hole never reached legacy SIFT')

    def test_legacy_tracker_keeps_old_gate_for_non_boss_partial_masks(self):
        mask = np.full((180, 180), 255, np.uint8)
        mask[35:45, 40:50] = 0
        tracker = susu_tracker.SusuTracker({'id': 'test', 'image': Path('unused')})
        with patch.object(tracker, '_terrain', side_effect=AssertionError('old gate bypassed')), \
                patch.object(tracker, 'dense_fallback', side_effect=AssertionError('old gate bypassed')):
            self.assertEqual(tracker.update(terrain(), 0, terrain_mask=mask)[:2], (None, False))

    def test_clean_frame_still_submits_the_original_search_without_a_mask(self):
        frame = terrain()
        local, pool, search = Mock(), Mock(), Mock()
        tracker = susu_tracker.FastSusuTracker(local, search, pool)
        self.assertFalse(tracker.update(frame, 0.)[1])
        pool.submit.assert_called_once()
        self.assertIs(pool.submit.call_args.args[0], search)
        self.assertEqual(len(pool.submit.call_args.args), 2,
                         'a clean frame must be searched exactly as before')


class BossWorkerMaskTests(unittest.TestCase):
    def run_worker(self, frame, *, context=None, settings=None, roi=(55, 33, 180, 180)):
        results = Queue(1)
        source = Mock()
        source.capture_context = context
        source.arrival_epoch = None
        source.read.return_value = (frame, 0.)
        stop = Mock()
        stop.is_set.side_effect = lambda: stop.wait.call_count >= 1
        tracker = Mock()
        tracker.update.return_value = (90., 90.), True, 4
        tracker.pop_diagnostics.return_value = ()
        tracker.last_method = 'local'
        tracker.last_proposal_source = ''
        modules = {'vision': SimpleNamespace(Tracker=lambda: tracker, ROI=roi)}
        with patch.dict(sys.modules, modules), patch.object(overlay, 'LiveSource', return_value=source), \
                patch.object(overlay, '_fast_tracking', return_value=True), \
                patch.object(susu_tracker, 'tracker_for', return_value=tracker), \
                patch.object(overlay, '_validate_capture'):
            overlay._tracking_worker(dict(settings or {}), {'excluded': ()}, stop, results, (400, 400),
                                     target=Mock())
        return tracker.update.call_args

    def test_scaled_roi_passes_the_avatar_mask_without_raw_fallback(self):
        full = draw_boss(terrain(), centre=(120, 60))
        scaled = cv2.resize(full, (150, 150), interpolation=cv2.INTER_AREA)
        call = self.run_worker(scaled, settings={'susu_area': {'id': '100000'}})
        mask = call.kwargs.get('boss_mask')
        self.assertIsNotNone(mask, 'scaled ROI lost the boss mask before the tracker')
        self.assertEqual(mask.shape, (180, 180))
        self.assertEqual(mask[60, 120], 0, 'portrait was not excluded for the tracker')
        keep = call.kwargs.get('terrain_mask')
        self.assertIsNotNone(keep, 'scaled ROI lost the partial terrain mask')
        self.assertEqual(keep[60, 120], 0)
        self.assertNotIn('allow_raw_fallback', call.kwargs,
                         'confirmed avatar must not be re-admitted through a raw fallback')

    def test_clean_scaled_roi_passes_no_mask_and_keeps_the_frame(self):
        frame = cv2.resize(terrain(), (150, 150), interpolation=cv2.INTER_AREA)
        call = self.run_worker(frame, settings={'susu_area': {'id': '100000'}})
        self.assertNotIn('terrain_mask', call.kwargs)
        self.assertNotIn('boss_mask', call.kwargs)
        self.assertNotIn('allow_raw_fallback', call.kwargs)
        self.assertEqual(call.args[0].shape, (150, 150, 3), 'capture pixels were replaced')

    def test_native_gold_frame_combines_with_the_color_mask_and_drops_raw_fallback(self):
        frame = draw_boss(terrain(), centre=(120, 60))
        frame[44:49, 40:45] = (255, 255, 255)
        context = overlay.CaptureContext(1, (1920, 1080), (55, 33, 235, 213), (0, 0))
        call = self.run_worker(frame, context=context)
        mask = call.kwargs.get('terrain_mask')
        self.assertIsNotNone(mask, 'native portrait lost the boss mask')
        self.assertEqual((mask[46, 42], mask[60, 120]), (0, 0),
                         'portrait or HUD glyph stayed terrain')
        self.assertNotIn('allow_raw_fallback', call.kwargs,
                         'confirmed avatar must disable the colour-mask raw fallback')

    def test_native_color_mask_keeps_raw_fallback_without_a_portrait(self):
        frame = terrain()
        frame[44:49, 40:45] = (255, 255, 255)
        context = overlay.CaptureContext(1, (1920, 1080), (55, 33, 235, 213), (0, 0))
        call = self.run_worker(frame, context=context)
        self.assertIn('terrain_mask', call.kwargs)
        self.assertTrue(call.kwargs.get('allow_raw_fallback'),
                        'no-portrait control must keep the original colour-mask behaviour')


if __name__ == '__main__':
    unittest.main()
