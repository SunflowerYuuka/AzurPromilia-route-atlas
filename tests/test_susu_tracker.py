import math
import unittest
from unittest.mock import Mock, patch

import cv2
import numpy as np

from susu_data import areas
from tools.replay_check import MOVING, ROI, frame_at, open_video


class InlinePool:
    """Complete each submitted job immediately so its bounded detail is visible."""
    def __init__(self):
        from concurrent.futures import Future
        self.Future = Future
        self.jobs = []

    def submit(self, fn, *args):
        future = self.Future()
        self.jobs.append((future, fn, args))
        future.set_result(fn(*args))
        return future


class SearchReasonTests(unittest.TestCase):
    def test_standard_search_miss_reason_is_bounded(self):
        from susu_tracker import FastSusuTracker

        def search(_):
            return None, 1., 0, 'sift_miss'

        tracker = FastSusuTracker(Mock(), search, InlinePool())
        tracker.update(np.zeros((180, 180, 3), np.uint8), 0.)
        tracker.update(np.ones((180, 180, 3), np.uint8), .1)
        notes = [note for note in tracker.pop_diagnostics() if note.phase == 'no_candidate']
        self.assertEqual([note.reason for note in notes], ['sift_miss'])

    def test_original_three_tuple_callable_stays_compatible(self):
        from susu_tracker import FastSusuTracker

        tracker = FastSusuTracker(Mock(), lambda _: (None, 1., 0), InlinePool())
        tracker.update(np.zeros((180, 180, 3), np.uint8), 0.)
        tracker.update(np.ones((180, 180, 3), np.uint8), .1)
        notes = [note for note in tracker.pop_diagnostics() if note.phase == 'no_candidate']
        self.assertEqual([note.reason for note in notes], ['no_candidate'])

    def test_unbounded_search_detail_is_replaced_by_the_generic_reason(self):
        from susu_tracker import FastSusuTracker

        tracker = FastSusuTracker(Mock(), lambda _: (None, 1., 0, 'C:/private/title.png'), InlinePool())
        tracker.update(np.zeros((180, 180, 3), np.uint8), 0.)
        tracker.update(np.ones((180, 180, 3), np.uint8), .1)
        notes = [note for note in tracker.pop_diagnostics() if note.phase == 'no_candidate']
        self.assertEqual([note.reason for note in notes], ['no_candidate'])

    def test_coarse_miss_reason_is_separate_from_standard(self):
        from susu_tracker import FastSusuTracker

        def standard(_):
            return None, 1., 0, 'sift_miss'

        def coarse(_):
            return None, 1., 0, 'no_match'

        tracker = FastSusuTracker(Mock(), standard, InlinePool(), coarse_search=coarse)
        tracker.configure_experiments(coarse_enabled=True)
        reasons = []
        for step, when in enumerate((0., .2, .4, .6)):
            tracker.update(np.full((180, 180, 3), step, np.uint8), when)
            reasons += [note.reason for note in tracker.pop_diagnostics() if note.phase == 'no_candidate']
        self.assertEqual(reasons, ['sift_miss', 'no_match'])

    def test_reason_is_bound_to_each_future_result(self):
        from concurrent.futures import Future
        from susu_tracker import FastSusuTracker

        class Pool:
            def __init__(self):
                self.futures = []

            def submit(self, fn, *args):
                future = Future()
                self.futures.append(future)
                return future

        pool = Pool()
        tracker = FastSusuTracker(Mock(), lambda _: (None, 1., 0), pool)
        tracker.update(np.zeros((180, 180, 3), np.uint8), 0.)
        pool.futures[-1].set_result((None, 1., 0, 'no_index_candidate'))
        tracker.update(np.ones((180, 180, 3), np.uint8), .1)
        first = [note.reason for note in tracker.pop_diagnostics() if note.phase == 'no_candidate']
        self.assertEqual(first, ['no_index_candidate'])

        # Each job carries its own reason; a later job never inherits the last.
        tracker.reset_tracking()
        tracker.update(np.full((180, 180, 3), 2, np.uint8), .3)
        pool.futures[-1].set_result((None, 1., 0, 'sift_miss'))
        tracker.update(np.full((180, 180, 3), 3, np.uint8), .4)
        later = [note.reason for note in tracker.pop_diagnostics() if note.phase == 'no_candidate']
        self.assertEqual(later, ['sift_miss'])

    def test_dense_fallback_reasons_never_claim_inference_that_did_not_run(self):
        from susu_tracker import SusuTracker, tracker_for

        class Index:
            proposed = []
            def __init__(self, area): pass
            def propose(self, frame, limit=3): return list(Index.proposed)

        class Verifier:
            ready = False
            ran = False
            def __init__(self, weights, device='cpu'):
                self.inferences = 0
            def verify(self, *args):
                if Verifier.ran:
                    self.inferences += 1
                return None, 0

        area = next(a for a in areas() if a['id'] == '100000')
        frame = np.zeros((180, 180, 3), np.uint8)
        with patch.object(SusuTracker, '_terrain', return_value=(None, 0, 1.)), \
                patch('dense_verify.DenseVerifier', Verifier), \
                patch('sift_candidates.CandidateIndex', Index):
            Index.proposed = []
            tracker = tracker_for(area, loftr_weights='local.ckpt', fast=True)
            self.assertEqual(tracker.search(frame)[3], 'no_index_candidate')

            Index.proposed = [(120., 130.)]
            Verifier.ready, Verifier.ran = False, False
            self.assertEqual(tracker.search(frame)[3], 'loftr_not_configured')

            # A ready verifier may still reject its inputs before any inference.
            Verifier.ready = True
            self.assertEqual(tracker.search(frame)[3], 'precheck_skipped')

            Verifier.ran = True
            self.assertEqual(tracker.search(frame)[3], 'inference_rejected')

    def test_fast_search_without_loftr_reports_sift_miss(self):
        from susu_tracker import SusuTracker, tracker_for

        area = next(a for a in areas() if a['id'] == '100000')
        with patch.object(SusuTracker, '_terrain', return_value=(None, 0, 1.)):
            tracker = tracker_for(area, fast=True)
            self.assertEqual(tracker.search(np.zeros((180, 180, 3), np.uint8))[3], 'sift_miss')
            tracker.close()


class SusuTrackerTests(unittest.TestCase):
    def test_region_terrain_acquires_then_freezes(self):
        from susu_tracker import tracker_for
        # All patches lie outside the recorded route. Test the returned units,
        # two-frame acquisition, and last-trusted coordinates after occlusion.
        for area in areas():
            with self.subTest(area=area['id']):
                img = cv2.imdecode(np.fromfile(area['image'], np.uint8), cv2.IMREAD_COLOR)
                patch = cv2.resize(img[973:1076, 1135:1238], (180, 180))[:, :, ::-1].copy()
                tracker = tracker_for(area)
                self.assertFalse(tracker.update(patch, 0)[1])
                xy, ok, _ = tracker.update(patch, .2)
                self.assertTrue(ok)
                self.assertLess(math.dist(xy, (1186, 1024)), 3)
                self.assertEqual(tracker.update(np.zeros_like(patch), .4)[:2], (xy, False))

    @unittest.skipUnless(MOVING and MOVING.is_file(), 'original recording not present')
    def test_recorded_minimap_in_susu_pixels_and_wrong_map_rejected(self):
        from susu_tracker import tracker_for
        cap = open_video(MOVING)
        x, y, w, h = ROI
        try:
            patches = [frame_at(cap, t)[y:y+h, x:x+w, ::-1].copy() for t in (14, 14.2)]
        finally:
            cap.release()
        for area in areas():
            tracker = tracker_for(area)
            tracker.update(patches[0], 14)
            xy, ok, _ = tracker.update(patches[1], 14.2)
            with self.subTest(area=area['id']):
                if area['id'] == '100000':
                    self.assertTrue(ok)
                    self.assertLess(math.dist(xy, (784, 1159)), 3)
                else:
                    self.assertFalse(ok)
                    self.assertIsNone(xy)
