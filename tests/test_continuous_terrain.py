"""Geometry and atlas evidence for the local-first positioning path."""
from concurrent.futures import Future
import unittest
from unittest.mock import Mock, patch

import cv2
import numpy as np

import minimap_evidence as evidence
from minimap_evidence import MotionEvidence
from susu_tracker import FastSusuTracker, LocalTerrain


class LocalAtlasEvidence(unittest.TestCase):
    def setUp(self):
        rng = np.random.default_rng(51)
        gray = cv2.GaussianBlur(rng.normal(120, 45, (420, 420)).astype(np.float32), (0, 0), 1.25)
        self.atlas = np.uint8(np.clip(120 + 2.7*(gray-120), 10, 245))
        self.local = LocalTerrain(self.atlas)

    def frame(self, x, y=210):
        return np.repeat(self.atlas[y-90:y+90, x-90:x+90, None], 3, axis=2)

    def test_new_edge_confirms_real_position_and_can_veto_inconsistent_atlas(self):
        image = self.frame(226)
        motion = MotionEvidence(-16., 0., 45, 0.)
        current = self.local.continuous_anchor(image, (226,210), 1., motion, None)
        self.assertEqual(current, ((226.,210.), 'new_terrain'))
        altered = image.copy()
        altered[:, 153:] = 240 - altered[:, 153:]
        # The majority of the shared patch is real, but meaningful new texture disagrees.
        self.assertEqual(self.local.match(altered, (226,210), 1., 12, None), (226.,210.))
        self.assertIsNone(self.local.continuous_anchor(altered, (226,210), 1., motion, None))

    def test_slow_move_uses_clean_distributed_terrain_instead_of_a_sliver(self):
        current = self.local.continuous_anchor(self.frame(211), (211,210), 1.,
                                               MotionEvidence(-1., 0., 45, .2), None)
        self.assertEqual(current, ((211.,210.), 'overlap'))

    def obscured(self, x, y=210):
        yy, xx = np.ogrid[:180, :180]
        light = 65*np.exp(-((xx-96)**2+(yy-74)**2)/850)
        img = np.uint8(np.clip(self.frame(x, y)*.55+15+light[:,:,None], 0, 255))
        cv2.circle(img, (123,129), 16, (175,39,35), -1)
        return img

    def tracker(self):
        pool = Mock()
        job = Future()
        pool.submit.side_effect = [job, Future()]
        tracker = FastSusuTracker(self.local, Mock(), pool)
        tracker.continuous_enabled = True
        tracker.update(self.frame(197), 1., generation=1)
        job.set_result(((198.,210.), 1., 8))
        self.assertFalse(tracker.update(self.frame(198), 1.15, generation=1)[1])
        self.assertEqual(tracker.update(self.frame(200), 1.3, generation=1)[:2], ((200.,210.), True))
        return tracker, pool

    def test_repeated_local_anchors_do_not_schedule_new_searches(self):
        tracker, pool = self.tracker()
        for i in range(1, 19):
            x = 200 + i*2
            with self.subTest(x=x):
                self.assertEqual(tracker.update(self.obscured(x), 1.3+i*.15, generation=1)[:2], ((x,210.), True))
                self.assertIn(tracker.last_method, ('continuous_overlap', 'continuous_new_terrain'))
        self.assertEqual(pool.submit.call_count, 1)

    def test_motion_can_follow_texture_when_lighting_changes_abruptly(self):
        old, new = self.frame(200), self.frame(204)
        yy, xx = np.ogrid[:180,:180]
        light = 45*(np.sin(xx/14 + yy/16) + np.cos(yy/14))
        new = np.uint8(np.clip(new*.55 + 46 + light[:,:,None], 0, 255))
        before = self.local.clean_mask(old,None)&self.local.support
        after = self.local.clean_mask(new,None)&self.local.support
        self.assertIsNone(evidence.estimate_translation(old, new, before, after))
        motion = self.local.continuous_motion(old,new,before,after)
        self.assertIsNotNone(motion)
        self.assertAlmostEqual(motion.dx, -4, delta=1.)
        self.assertAlmostEqual(motion.dy, 0, delta=1.)

    def test_accumulated_slow_movement_uses_newly_visible_terrain(self):
        tracker, pool = self.tracker()
        methods = []
        for i in range(1, 13):
            x = 200+i*2
            xy, trusted, _ = tracker.update(self.frame(x), 1.3+i*.125, generation=1)
            self.assertTrue(trusted)
            self.assertEqual(xy, (x,210.))
            methods.append(tracker.last_method)
        self.assertIn('continuous_new_terrain', methods)
        self.assertEqual(pool.submit.call_count, 1)

    def test_large_occlusion_does_not_replace_reference_and_clean_return_can_reanchor(self):
        tracker, pool = self.tracker()
        cover = np.full((180,180,3), (215,32,22), np.uint8)
        self.assertFalse(tracker.update(cover, 1.45, generation=1)[1])
        self.assertEqual(tracker.position, (200.,210.))
        self.assertEqual(tracker.update(self.obscured(204), 1.6, generation=1)[:2], ((204.,210.), True))
        self.assertEqual(pool.submit.call_count, 1)

    def test_next_anchor_rejects_wrong_scene_even_when_motion_is_known(self):
        tracker, pool = self.tracker()
        self.local.continuous_motion = lambda *args: MotionEvidence(-2.,0.,45,.0)
        self.assertFalse(tracker.update(self.obscured(247), 1.45, generation=1)[1])
        self.assertEqual(tracker.position, (200.,210.))
        self.assertEqual(pool.submit.call_count, 1)

    def test_clean_low_contrast_atlas_can_use_strict_raw_texture(self):
        from pathlib import Path
        from vision import load_gray
        atlas = load_gray(Path(__file__).resolve().parents[1] / 'assets/susu/701001-df499d0dbbcb.webp')
        local = LocalTerrain(atlas)
        scale, x, y = .571396, 1488, 1177
        frame = cv2.warpAffine(atlas, np.float32([[scale,0,x-90*scale],[0,scale,y-90*scale]]),
                               (180,180), flags=cv2.INTER_LINEAR | cv2.WARP_INVERSE_MAP)
        image = np.repeat(frame[:,:,None], 3, axis=2)
        motion = MotionEvidence(0.,0.,40,0.)
        self.assertEqual(local.match(image, (x,y), scale, 12, None), (x,y))
        self.assertEqual(local.continuous_anchor(image, (x,y), scale, motion, None), ((x,y), 'overlap'))

    def test_weak_but_unique_atlas_peak_is_only_usable_in_relaxed_continuation(self):
        rng = np.random.default_rng(813)
        noise = cv2.GaussianBlur(rng.normal(0, 70, (180,180)).astype(np.float32), (0,0), 1.25)
        img = np.uint8(np.clip(self.frame(213).astype(np.float32)*.7 + 25 + noise[:,:,None]*1.4, 0,255))
        motion = MotionEvidence(-2.,0.,45,.1)
        self.assertIsNone(self.local.continuous_anchor(img, (213,210), 1., motion, None))
        self.assertEqual(self.local.continuous_anchor(img, (213,210), 1., motion, None, relaxed=True),
                         ((213.,210.), 'relaxed'))

    def test_relaxed_floor_only_after_two_strict_coherent_movements(self):
        tracker, _ = self.tracker()
        with patch.object(self.local, 'continuous_anchor', wraps=self.local.continuous_anchor) as anchor:
            for x, t in ((202,1.45), (204,1.60), (206,1.75)):
                self.assertTrue(tracker.update(self.frame(x), t, generation=1)[1])
        self.assertEqual([call.kwargs.get('relaxed', False) for call in anchor.call_args_list], [False, False, True])

    def test_large_measured_jump_searches_now_and_requires_fresh_relock(self):
        tracker, pool = self.tracker()
        self.local.continuous_motion = lambda *args: MotionEvidence(-48., 0., 45, .1)
        self.assertFalse(tracker.update(self.frame(248), 1.46, generation=1)[1])
        self.assertEqual(pool.submit.call_count, 2)
        self.assertIsNone(tracker.position)
        tracker.job[0].set_result(((248.,210.), 1., 12))
        self.assertFalse(tracker.update(self.frame(249), 1.62, generation=1)[1])
        self.assertEqual(tracker.update(self.frame(250), 1.78, generation=1)[:2], ((250.,210.), True))

    def test_teleport_with_no_overlap_reacquires_only_from_fresh_candidate(self):
        tracker, pool = self.tracker()
        for i, t in enumerate((1.45, 1.61, 1.77, 1.93, 2.09)):
            self.assertFalse(tracker.update(self.frame(302+i, 302), t, generation=1)[1])
            self.assertEqual(pool.submit.call_count, 1)
        self.assertFalse(tracker.update(self.frame(307,302), 2.25, generation=1)[1])
        self.assertEqual(pool.submit.call_count, 2)
        tracker.job[0].set_result(((307.,302.),1.,12))
        self.assertFalse(tracker.update(self.frame(308,302), 2.41, generation=1)[1])
        self.assertEqual(tracker.update(self.frame(309,302), 2.57, generation=1)[:2], ((309.,302.), True))

    def test_current_capture_validation_still_vetoes_an_anchored_update(self):
        tracker, pool = self.tracker()
        validate = Mock(side_effect=ValueError('stale capture'))
        with self.assertRaisesRegex(ValueError, 'stale capture'):
            tracker.update(self.obscured(202), 1.45, generation=1, validate=validate)
        self.assertEqual(tracker.position, (200.,210.))
        self.assertEqual(pool.submit.call_count, 1)

    def test_duplicate_and_generation_change_do_not_reuse_old_fix(self):
        tracker, pool = self.tracker()
        self.assertFalse(tracker.update(self.frame(200), 1.4, generation=1)[1])
        self.assertEqual(pool.submit.call_count, 1)
        self.assertFalse(tracker.update(self.frame(202), 1.55, generation=2)[1])
        self.assertEqual(pool.submit.call_count, 2)

    def test_relative_only_estimate_never_advances_the_trusted_anchor(self):
        tracker, pool = self.tracker()
        tracker.mosaic_enabled = True
        self.assertTrue(tracker.update(self.frame(202), 1.45, generation=1)[1])
        self.assertTrue(tracker.update(self.frame(204), 1.60, generation=1)[1])
        self.local.continuous_anchor = lambda *args, **kwargs: None
        validate = Mock()
        lost = self.frame(206)
        self.assertEqual(tracker.update(lost, 1.75, generation=1, validate=validate), ((204.,210.), False, 0))
        self.assertEqual(tracker.estimated_position, (206.,210.))
        validate.assert_called_once()
        self.assertEqual(tracker.last_good, 1.60)
        self.assertEqual(pool.submit.call_count, 1)
        self.assertFalse(tracker.update(lost, 1.76, generation=1)[1])
        self.assertIsNone(tracker.estimated_position)
        self.assertFalse(tracker.update(self.frame(208), 2.10, generation=1)[1])
        self.assertIsNone(tracker.estimated_position)

    def test_tracker_uses_mosaic_when_last_frame_cannot_supply_motion(self):
        tracker, pool = self.tracker()
        tracker.mosaic_enabled = True
        for i,x in enumerate((202,204,206)):
            self.assertTrue(tracker.update(self.frame(x), 1.45+i*.15, generation=1)[1])
        old_reference = tracker.continuous_reference[0]
        real = self.local.continuous_motion
        self.local.continuous_motion = lambda previous, *args: (
            None if previous is old_reference else real(previous, *args))
        # The actual atlas verifier still validates the current image, not the mosaic.
        result = tracker.update(self.frame(208), 1.9, generation=1)
        self.assertEqual(result[:2], ((208.,210.), True))
        self.assertEqual(pool.submit.call_count, 1)

    def test_mosaic_keeps_repeated_terrain_across_separate_occlusions_and_map_offsets(self):
        samples = []
        for i, x in enumerate((198, 200, 202)):
            frame = self.frame(x).copy()
            mask = self.local.support.copy()
            left = 36 + 29*i
            mask[70:113,left:left+18] = 0
            frame[70:113,left:left+18] = 243
            samples.append(((x,210.),frame,mask))
        rgb, mask = self.local.build_mosaic(samples, (200,210), 1.)
        # A point hidden in one frame is still backed by the other two.
        self.assertTrue(mask[89, 42])
        np.testing.assert_array_equal(rgb[89,42], self.frame(200)[89,42])
        self.assertFalse(mask[90,90])  # Never fill in the centre arrow.
        missing = [(xy, img, np.zeros_like(keep)) for xy,img,keep in samples]
        self.assertIsNone(self.local.build_mosaic(missing, (200,210), 1.))

    def test_independent_atlas_can_confirm_changed_stationary_capture_without_motion(self):
        tracker, pool = self.tracker()
        tracker.mosaic_enabled = True
        self.local.continuous_motion = lambda *args: None
        first = self.frame(200).copy()
        first[0,0] ^= 13
        self.assertFalse(tracker.update(first, 1.45, generation=1)[1])
        self.assertFalse(tracker.update(first, 1.47, generation=1)[1])
        peripheral = first.copy()
        peripheral[0,0] ^= 7
        self.assertFalse(tracker.update(peripheral, 1.52, generation=1)[1])
        second = first.copy()
        second[30:34, 87:92] ^= 2
        self.assertEqual(tracker.update(second, 1.6, generation=1)[:2], ((200.,210.), True))
        self.assertEqual(tracker.last_method, 'mosaic_atlas')
        third = second.copy()
        third[32:36, 90:95] ^= 4
        self.assertEqual(tracker.update(third, 1.75, generation=1)[:2], ((200.,210.), True))
        self.assertFalse(tracker.update(third, 1.78, generation=1)[1])
        fourth = third.copy()
        fourth[0,0] ^= 9
        self.assertFalse(tracker.update(fourth, 1.82, generation=1)[1])
        fifth = fourth.copy()
        fifth[35:38, 90:95] ^= 3
        self.assertEqual(tracker.update(fifth, 1.95, generation=1)[:2], ((200.,210.), True))
        # A nearby but distinct absolute candidate must still form a new pair.
        self.assertFalse(tracker.update(self.frame(204), 2.10, generation=1)[1])
        self.assertEqual(tracker.position, (200.,210.))
        self.assertEqual(pool.submit.call_count, 1)
        self.assertFalse(tracker.update(self.frame(205), 2.25, generation=2)[1])
        self.assertEqual(pool.submit.call_count, 2)

    def test_missing_motion_does_not_promote_an_atlas_hit_or_search_immediately(self):
        tracker, pool = self.tracker()
        # Accurate atlas texture near the old position is not sufficient when
        # local source-to-source displacement has no supporting tracks.
        self.local.continuous_motion = lambda *args: None
        self.assertFalse(tracker.update(self.frame(201), 1.45, generation=1)[1])
        self.assertEqual(pool.submit.call_count, 1)
        self.assertFalse(tracker.update(self.frame(202), 2.15, generation=1)[1])
        self.assertEqual(pool.submit.call_count, 2)

    def continuous_reasons(self, tracker):
        return [note.reason for note in tracker.pop_diagnostics()
                if note.phase == 'continuous_verify']

    def test_continuous_rejection_without_motion_is_generic_and_never_commits(self):
        tracker, _ = self.tracker()
        before = tracker.position, tracker.last_good
        self.local.continuous_motion = lambda *args: None
        self.assertFalse(tracker.update(self.frame(202), 1.45, generation=1)[1])
        self.assertEqual(self.continuous_reasons(tracker), ['motion_missing'])
        self.assertEqual((tracker.position, tracker.last_good), before)

    def test_continuous_rejection_reports_no_comparable_terrain_change(self):
        tracker, _ = self.tracker()
        before = tracker.position, tracker.last_good
        self.local.continuous_motion = lambda *args: None
        self.assertFalse(tracker.update(self.frame(204), 1.45, generation=1)[1])
        # The rejected frame did not replace the reference; returning to it is
        # a comparable frame with no changed clean overlap.
        self.assertFalse(tracker.update(self.frame(200), 1.60, generation=1)[1])
        self.assertEqual(self.continuous_reasons(tracker), ['no_comparable_change'])
        self.assertEqual((tracker.position, tracker.last_good), before)

    def test_continuous_rejection_marks_only_the_skipped_normalization_retry(self):
        tracker, _ = self.tracker()
        before = tracker.position, tracker.last_good
        self.local.continuous_motion = lambda *args: None
        # The photometric retry is gated by clean coverage. This is a bounded
        # observation about the path, not proof that coverage caused a miss.
        self.local.clean_mask = lambda canonical, mask: np.zeros((180, 180), np.uint8)
        self.assertFalse(tracker.update(self.frame(202), 1.45, generation=1)[1])
        self.assertEqual(self.continuous_reasons(tracker), ['normalization_skipped'])
        self.assertEqual((tracker.position, tracker.last_good), before)

    def test_continuous_atlas_correlation_failure_stays_distinct(self):
        tracker, _ = self.tracker()
        before = tracker.position, tracker.last_good
        self.local.continuous_motion = lambda *args: MotionEvidence(-2., 0., 45, .1)
        self.local.continuous_anchor = lambda *args, **kwargs: None
        self.assertFalse(tracker.update(self.frame(202), 1.45, generation=1)[1])
        self.assertEqual(self.continuous_reasons(tracker), ['correlation_failed'])
        self.assertEqual((tracker.position, tracker.last_good), before)

    def test_new_continuous_reasons_are_bounded_diagnostic_vocabulary(self):
        from tracking_diagnostics import REASONS
        self.assertTrue({'no_comparable_change', 'motion_missing', 'normalization_skipped',
                         'correlation_failed', 'insufficient_evidence'} <= REASONS)


class NewlyVisibleTerrain(unittest.TestCase):
    def setUp(self):
        self.disk = np.zeros((180, 180), np.uint8)
        cv2.circle(self.disk, (90, 90), 76, 1, -1)
        self.clean = self.disk.copy()
        cv2.circle(self.clean, (90, 90), 13, 0, -1)
        self.clean[89:92, 158:161] = 0

    def test_leftward_scene_motion_reveals_only_the_clean_right_edge(self):
        fresh = evidence.newly_visible_terrain(self.disk, self.clean, -12, 0, uncertainty=1)
        self.assertTrue(fresh[90, 164])
        self.assertFalse(fresh[90, 159])  # blocked by a current overlay
        self.assertFalse(fresh[90, 16])   # opposite side
        self.assertFalse(fresh[90, 105])  # old centre hole isn't newly visible terrain
        self.assertFalse(fresh[90, 155])  # retain a safety band at the shifted edge

    def test_rightward_scene_motion_reveals_left_edge(self):
        fresh = evidence.newly_visible_terrain(self.disk, self.clean, 12, 0, uncertainty=1)
        self.assertTrue(fresh[90, 16])
        self.assertFalse(fresh[90, 164])

    def test_stationary_or_uncertain_scene_does_not_invent_new_terrain(self):
        for delta in ((0, 0), (-1, 0), (float('nan'), 0)):
            with self.subTest(delta=delta):
                self.assertFalse(evidence.newly_visible_terrain(self.disk, self.clean, *delta, uncertainty=1).any())
