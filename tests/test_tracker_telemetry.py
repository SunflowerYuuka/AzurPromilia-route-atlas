"""Candidate-stage telemetry: scores/scale/backend are observation-only.

Synthetic ground and a mocked single-job pool only; no GUI, no Tk, no atlas frames.
"""
import unittest
from concurrent.futures import Future
from unittest.mock import Mock

import cv2
import numpy as np

import susu_tracker as st


def _ground(seed=14, shape=(360, 400)):
    return np.random.default_rng(seed).integers(20, 235, shape, np.uint8)


class MatchScoreTests(unittest.TestCase):
    def test_scores_do_not_change_the_fix_or_the_gate(self):
        ground = _ground()
        local = st.LocalTerrain(ground)
        crop = cv2.cvtColor(ground[88:268, 116:296], cv2.COLOR_GRAY2RGB)
        mask = np.ones((180, 180), np.uint8)
        mask[40:60, 55:75] = 0
        crop[40:60, 55:75] = 255
        plain = local.match(crop, (200, 180), 1., 16, mask)
        stats = {}
        scored = local.match(crop, (200, 180), 1., 16, mask, stats=stats)
        self.assertEqual(plain, scored)
        self.assertEqual(stats['reason'], 'ok')
        self.assertGreaterEqual(stats['peak'], .68)
        self.assertGreaterEqual(stats['margin'], .09)
        self.assertGreaterEqual(stats['support_ratio'], 1.)
        scores = st._match_scores(stats)
        self.assertEqual(len(scores), 4)
        self.assertTrue(all(np.isfinite(scores)))

    def test_scores_explain_rejections_without_changing_them(self):
        ground = _ground(seed=27)
        local = st.LocalTerrain(ground)
        crop = cv2.cvtColor(ground[88:268, 116:296], cv2.COLOR_GRAY2RGB)
        mask = np.ones((180, 180), np.uint8)
        plain = local.match(crop, (145, 180), 1., 16, mask)
        stats = {}
        scored = local.match(crop, (145, 180), 1., 16, mask, stats=stats)
        self.assertIsNone(plain)
        self.assertIsNone(scored)
        self.assertIn(stats['reason'], {'peak', 'ambiguous', 'support', 'flat', 'window'})
        flat = np.full((180, 180, 3), (70, 106, 93), np.uint8)
        stats = {}
        self.assertIsNone(local.match(flat, (200, 180), 1., 16, mask, stats=stats))
        self.assertEqual(stats['reason'], 'flat')
        stats = {}
        self.assertIsNone(local.match(crop, (200, 180), 1., 16,
                                      np.zeros((180, 180), np.uint8), stats=stats))
        self.assertEqual(stats['reason'], 'support')
        self.assertIsNone(st._match_scores(stats))


class ProposalTelemetryTests(unittest.TestCase):
    @staticmethod
    def _tracker(candidate, backend='loftr', scale=1.0):
        ground = _ground(seed=24, shape=(420, 420))
        pool = Mock()
        future = Future()
        pool.submit.return_value = future

        def search(_):
            return candidate, scale, 9

        search.backend = backend
        tracker = st.FastSusuTracker(st.LocalTerrain(ground), search, pool)

        def frame(x):
            return cv2.cvtColor(ground[120:300, x-90:x+90], cv2.COLOR_GRAY2RGB)

        return tracker, future, frame

    def test_candidate_note_records_scale_backend_and_scores(self):
        tracker, future, frame = self._tracker(((202., 210.), 1.0, 9), 'loftr', 1.0)
        self.assertFalse(tracker.update(frame(200), 0)[1])
        future.set_result(((202., 210.), 1.0, 9))
        self.assertFalse(tracker.update(frame(201), .2)[1])
        notes = [note for note in tracker.pop_diagnostics() if note.phase == 'verify_current']
        self.assertTrue(notes)
        note = notes[-1]
        self.assertEqual(note.backend, 'loftr')
        self.assertEqual(note.scale, 1.0)
        self.assertEqual(note.candidate_count, 9)
        self.assertIsNotNone(note.scores)
        self.assertEqual(len(note.scores), 4)
        self.assertGreaterEqual(note.scores[0], .68)

    def test_rejected_note_records_the_same_bounded_fields(self):
        tracker, future, frame = self._tracker(((40., 40.), 1.0, 8), 'sift', 1.0)
        self.assertFalse(tracker.update(frame(200), 0)[1])
        future.set_result(((40., 40.), 1.0, 8))
        self.assertFalse(tracker.update(frame(201), .2)[1])
        notes = [note for note in tracker.pop_diagnostics() if note.phase == 'rejected']
        self.assertTrue(notes)
        note = notes[-1]
        self.assertEqual(note.reason, 'correlation_failed')
        self.assertEqual(note.backend, 'sift')
        self.assertEqual(note.scale, 1.0)
        self.assertEqual(note.candidate_count, 8)
        self.assertTrue(note.scores is None or len(note.scores) == 4)

    def test_coarse_proposer_declares_its_backend(self):
        self.assertEqual(st.CoarseTerrain(st.LocalTerrain(_ground())).backend, 'coarse')


if __name__ == '__main__':
    unittest.main()
