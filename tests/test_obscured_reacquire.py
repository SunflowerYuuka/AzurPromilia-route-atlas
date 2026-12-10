"""Headless tests for corroborated recovery without changing ordinary locks."""
from concurrent.futures import Future
import unittest
from unittest.mock import Mock

import cv2
import numpy as np

from minimap_evidence import MotionEvidence
from susu_tracker import FastSusuTracker, LocalTerrain, MINIMAP_SCALE


class ObscuredRecovery(unittest.TestCase):
    def fixture(self, generation=1):
        local = Mock(spec=LocalTerrain)
        local.match.return_value = None
        local.recovery_match = Mock(return_value=((100., 100.), np.ones((180, 180), np.uint8)))
        future = Future()
        pool = Mock()
        pool.submit.return_value = future
        pool.submit.side_effect = [future, Future(), Future()]
        tracker = FastSusuTracker(local, Mock(), pool)
        tracker.recovery_enabled = True
        frame = np.full((150, 150, 3), 25, np.uint8)
        tracker.update(frame, 1., generation=generation)
        future.set_result(((100., 100.), MINIMAP_SCALE, 8))
        return tracker, local, frame

    def test_candidate_and_duplicate_cannot_lock_then_motion_corroborates(self):
        t, m, frame = self.fixture()
        validate = Mock()
        t.recovery_motion = Mock(return_value=MotionEvidence(-3., 0., 20, .2))
        second = frame.copy(); second[0,0] = 30
        third = frame.copy(); third[0,0] = 40
        self.assertFalse(t.update(second, 1.2, validate=validate, generation=1)[1])
        self.assertFalse(t.update(second, 1.3, validate=validate, generation=1)[1])
        validate.assert_not_called()
        m.recovery_match.return_value = ((102., 100.), np.ones((180,180), np.uint8))
        self.assertEqual(t.update(third, 1.4, validate=validate, generation=1)[:2], ((102., 100.), True))
        validate.assert_called_once()
        m.recovery_match.assert_called()

    def test_inconsistent_motion_vetoes_even_two_matches(self):
        t, m, frame = self.fixture()
        t.recovery_motion = Mock(return_value=MotionEvidence(25., 0., 30, .2))
        self.assertFalse(t.update(frame+1, 1.2, generation=1)[1])
        self.assertFalse(t.update(frame+2, 1.4, generation=1)[1])
        t.recovery_motion.assert_called_once()

    def test_missing_motion_cannot_recover_and_generation_change_cannot_reuse_pending(self):
        for change_generation in (False, True):
            with self.subTest(change_generation=change_generation):
                t, m, frame = self.fixture()
                t.recovery_motion = Mock(return_value=None)
                validate = Mock()
                self.assertFalse(t.update(frame+1, 1.2, generation=1)[1])
                self.assertFalse(t.update(frame+2, 1.4, generation=2 if change_generation else 1,
                                          validate=validate)[1])
                self.assertEqual(t.recovery_motion.call_count, 0 if change_generation else 1)
                validate.assert_not_called()

    def test_pending_cannot_survive_existing_capture_reset(self):
        t, m, frame = self.fixture()
        t.recovery_motion = Mock(return_value=MotionEvidence(0., 0., 25, .1))
        self.assertFalse(t.update(frame+1, 1.2, generation=1)[1])
        t.reset_tracking()
        self.assertFalse(t.update(frame+2, 1.3, generation=1)[1])
        t.recovery_motion.assert_not_called()

    def test_recovery_does_not_start_without_capture_generation(self):
        t, local, frame = self.fixture(generation=None)
        self.assertFalse(t.update(frame+1, 1.2, generation=None)[1])
        self.assertFalse(any(note.reason == 'pending_recheck' for note in t.pop_diagnostics()))
        local.recovery_match.assert_not_called()

    def test_second_frame_diagnostic_distinguishes_correlation_and_motion_failures(self):
        for match, motion, reason in (
                (False, None, 'correlation_failed'),
                (True, None, 'insufficient_evidence'),
                (True, MotionEvidence(25., 0., 30, .2), 'motion_conflict')):
            with self.subTest(reason=reason):
                t, local, frame = self.fixture()
                self.assertFalse(t.update(frame+1, 1.2, generation=1)[1])
                t.recovery_motion = Mock(return_value=motion)
                if not match:
                    local.recovery_match.return_value = None
                self.assertFalse(t.update(frame+2, 1.4, generation=1)[1])
                reasons = [note.reason for note in t.pop_diagnostics()
                           if note.source == 'recovery' and note.phase == 'verify_second']
                self.assertEqual(reasons, [reason])

    def test_disabled_keeps_previous_behavior(self):
        t, m, frame = self.fixture()
        t.recovery_enabled = False
        self.assertFalse(t.update(frame+1, 1.2, generation=1)[1])
        m.recovery_match.assert_not_called()

    def test_real_matcher_and_motion_recover_known_synthetic_displacement(self):
        rng = np.random.default_rng(93)
        terrain = cv2.GaussianBlur(rng.normal(125,45,(320,320)).astype(np.float32),(0,0),1.3)
        terrain = np.uint8(np.clip(125 + 2.8*(terrain-125), 20, 225))
        local = LocalTerrain(terrain)
        scale = MINIMAP_SCALE
        def frame(x):
            query = cv2.warpAffine(terrain, np.float32([[scale,0,x-90*scale],[0,scale,160-90*scale]]),
                                   (180,180), flags=cv2.INTER_LINEAR | cv2.WARP_INVERSE_MAP)
            yy, xx = np.ogrid[:180, :180]
            gray = np.uint8(np.clip(query*.55+15+65*np.exp(-((xx-95)**2+(yy-75)**2)/850),0,255))
            rgb = np.repeat(gray[:,:,None],3,axis=2)
            cv2.circle(rgb,(123,129),16,(175,39,35),-1)
            cv2.circle(rgb,(90,90),81,(185,50,35),10)
            return rgb
        p, q = frame(160), frame(162)
        self.assertIsNone(local.match(p, (160,160), scale, 16, None))
        self.assertIsNone(local.match(q, (160,160), scale, 16, None))
        job = Future()
        pool = Mock()
        pool.submit.return_value = job
        t = FastSusuTracker(local, Mock(), pool)
        t.recovery_enabled = True
        t.update(frame(159), 1., generation=1)
        job.set_result(((160.,160.), scale, 8))
        self.assertFalse(t.update(p, 1.2, generation=1)[1])
        self.assertEqual(t.update(q, 1.4, generation=1)[:2], ((162.,160.), True))
        r = frame(164)
        self.assertIsNone(local.match(r, (162,160), scale, 16, None))
        self.assertEqual(t.update(r, 1.6, generation=1)[:2], ((164.,160.), True))
        self.assertEqual(t.update(frame(166), 1.8, generation=1)[:2], ((166.,160.), True))
        self.assertFalse(t.update(frame(168), 2.21, generation=1)[1], 'assisted frames must not renew the window')

    def test_interrupted_followup_cannot_resume_using_older_evidence(self):
        for interrupt in ('motion_missing', 'motion_conflict', 'reset', 'generation'):
            with self.subTest(interrupt=interrupt):
                t, m, frame = self.fixture()
                t.recovery_motion = Mock(return_value=MotionEvidence(0., 0., 20, .1))
                self.assertFalse(t.update(frame+1, 1.2, generation=1)[1])
                self.assertTrue(t.update(frame+2, 1.4, generation=1)[1])
                self.assertFalse(t.update(frame+2, 1.45, generation=1)[1])
                if interrupt == 'reset':
                    t.reset_tracking()
                elif interrupt == 'motion_missing':
                    t.recovery_motion.return_value = None
                elif interrupt == 'motion_conflict':
                    t.recovery_motion.return_value = MotionEvidence(24., 0., 20, .1)
                generation = 2 if interrupt == 'generation' else 1
                self.assertFalse(t.update(frame+3, 1.6, generation=generation)[1])
                t.recovery_motion.return_value = MotionEvidence(0., 0., 20, .1)
                self.assertFalse(t.update(frame+4, 1.8, generation=generation)[1])

    def test_raw_result_preempts_and_retires_assisted_followup(self):
        for raw_position, trusted in (((100., 100.), True), ((300., 300.), False)):
            with self.subTest(raw_position=raw_position):
                t, local, frame = self.fixture()
                t.recovery_motion = Mock(return_value=MotionEvidence(0., 0., 20, .1))
                self.assertFalse(t.update(frame+1, 1.2, generation=1)[1])
                self.assertTrue(t.update(frame+2, 1.4, generation=1)[1])
                # Seed an existing gate comparison so the large raw jump is vetoed.
                t.motion.advance = Mock()
                t.motion.evidence = MotionEvidence(0., 0., 20, .1)
                local.match.return_value = raw_position
                self.assertEqual(t.update(frame+3, 1.6, generation=1)[1], trusted)
                local.match.return_value = None
                self.assertFalse(t.update(frame+4, 1.8, generation=1)[1])

    def test_recovery_rejects_noisy_wrong_region_and_flat_cover(self):
        rng = np.random.default_rng(73)
        terrain = rng.integers(40, 205, (260,260), np.uint8)
        local = LocalTerrain(terrain)
        method = getattr(local, 'recovery_match', None)
        self.assertTrue(callable(method), 'missing bounded recovery matcher')
        cover = np.zeros((180,180,3), np.uint8); cover[:] = (180,30,25)
        self.assertIsNone(method(cover,(100,100),MINIMAP_SCALE,16,None))
        unrelated = np.repeat(rng.integers(65,140,(180,180,1),np.uint8),3,axis=2)
        cv2.circle(unrelated, (128,119), 12, (220,50,28), -1)
        self.assertIsNone(method(unrelated,(100,100),MINIMAP_SCALE,16,None))


if __name__=='__main__':
    unittest.main()
