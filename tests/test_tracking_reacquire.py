import unittest
from pathlib import Path
from unittest.mock import patch

import numpy as np

from susu_tracker import MINIMAP_SCALE, SusuTracker
from tests.test_minimap_evidence import texture, translated
from vision import Tracker


class TrackingReacquireTests(unittest.TestCase):
    def setUp(self):
        self.frame = texture()

    def test_fully_masked_texture_cannot_localize_in_any_absolute_path(self):
        from susu_data import areas
        from vision import load_gray
        import cv2
        area = next(a for a in areas() if a['id'] == '100000')
        map_gray = load_gray(area['image'])
        regional = cv2.cvtColor(cv2.resize(map_gray[973:1076, 1135:1238], (180, 180)), cv2.COLOR_GRAY2RGB)
        mask = np.zeros((180, 180), np.uint8)
        for dense in (False, True):
            tracker = SusuTracker(area)
            tracker.recording = None
            if dense:
                tracker.dense_fallback = lambda *_: ((1186., 1024.), 12)
            for t in (0, .2):
                self.assertEqual(tracker.update(regional, t, terrain_mask=mask)[:2], (None, False))
        tracker = Tracker()
        with patch.object(tracker, '_votes', side_effect=AssertionError('fully masked tile must not vote')):
            for t in (0, .2):
                self.assertEqual(tracker.update(self.frame, t, terrain_mask=mask)[:2], (None, False))

    def test_partial_mask_retains_clean_tiles_and_ignores_hidden_values(self):
        import cv2
        tracker = Tracker(scale=1.)
        gray = tracker.map[230:410, 300:480]
        frame = cv2.cvtColor(gray, cv2.COLOR_GRAY2RGB)
        mask = np.ones((180, 180), np.uint8)
        mask[72:108, 125:165] = 0
        altered = frame.copy()
        altered[mask == 0] = texture(121)[mask == 0]
        first = tracker.update(frame, 0, terrain_mask=mask)
        second = tracker.update(altered, .2, terrain_mask=mask)
        self.assertFalse(first[1])
        self.assertTrue(second[1])
        self.assertAlmostEqual(second[0][0], 390, delta=2)
        self.assertAlmostEqual(second[0][1], 320, delta=2)
        self.assertEqual(first[2], second[2])

    def test_partial_mask_abstains_from_sift_and_dense_after_recording_miss(self):
        tracker = SusuTracker({'id': 'test', 'image': Path('unused')})
        tracker.recording = Tracker()
        mask = np.ones((180, 180), np.uint8)
        mask[35:45, 40:50] = 0
        with patch.object(tracker.recording, '_votes', return_value=(None, 0, 0.)) as votes, \
                patch.object(tracker, '_terrain', side_effect=AssertionError('masked SIFT')), \
                patch.object(tracker, 'dense_fallback', side_effect=AssertionError('masked LoFTR')):
            self.assertEqual(tracker.update(self.frame, 0, terrain_mask=mask)[:2], (None, False))
        self.assertTrue(votes.called)
        self.assertFalse(votes.call_args.kwargs['usable'][35:45, 40:50].any())

    def test_native_hole_cannot_disappear_into_dense_fallback(self):
        tracker = SusuTracker({'id': 'test', 'image': Path('unused')})
        frame = np.repeat(np.repeat(self.frame, 3, 0), 3, 1)
        mask = np.ones((540, 540), np.uint8)
        mask[270, 270] = 0  # not a bilinear sampling center in a 3:1 resize
        tracker.dense_fallback = lambda *_: ((1186., 1024.), 12)
        with patch.object(tracker, '_terrain', return_value=(None, 0, MINIMAP_SCALE)):
            tracker.update(frame, 0, terrain_mask=mask)
            self.assertEqual(tracker.update(frame, .2, terrain_mask=mask)[:2], (None, False))

    def test_masked_recording_miss_does_not_delay_clean_tile_reacquisition(self):
        import cv2
        tracker = SusuTracker({'id': 'test', 'image': Path('unused')})
        tracker.recording = Tracker(scale=1.)
        tracker.dense_fallback = lambda *_: self.fail('regional dense is ineligible with a mask hole')
        gray = tracker.recording.map[230:410, 300:480]
        frame = cv2.cvtColor(gray, cv2.COLOR_GRAY2RGB)
        mask = np.ones((180, 180), np.uint8)
        mask[72:108, 125:165] = 0
        self.assertEqual(tracker.update(np.zeros_like(frame), 0, terrain_mask=mask)[:2], (None, False))
        self.assertEqual(tracker.update(frame, .2, terrain_mask=mask)[:2], (None, False))
        self.assertTrue(tracker.update(frame, .4, terrain_mask=mask)[1])
        self.assertEqual(tracker.last_method, 'recording')

    def test_motion_history_uses_both_capture_masks(self):
        from minimap_evidence import MotionHistory
        history = MotionHistory()
        pm, cm = np.ones((180, 180), np.uint8), np.ones((180, 180), np.uint8)
        pm[:70] = 0
        cm[110:] = 0
        history.advance(self.frame, self.frame.shape, pm)
        history.commit((100, 100), 0, 1.)
        with patch('minimap_evidence.estimate_translation') as estimate:
            history.advance(self.frame, self.frame.shape, cm)
        _, _, old, new = estimate.call_args.args
        self.assertFalse(old[:70].any())
        self.assertTrue(old[115:130].any())
        self.assertFalse(new[110:].any())
        self.assertTrue(new[55:65].any())

    def test_default_conflict_does_not_commit_position_scale_or_anchor(self):
        tracker = Tracker()
        with patch.object(tracker, '_votes', side_effect=[((100., 100.), 7, .9)]*4):
            self.assertFalse(tracker.update(self.frame, 0)[1])
            self.assertTrue(tracker.update(self.frame, .2)[1])
        with patch.object(tracker, '_votes', return_value=((126., 100.), 8, .9)):
            for t in (.4, .6, .8):
                self.assertEqual(tracker.update(self.frame, t)[:2], ((100., 100.), False))
        self.assertEqual(tracker.last_good, .2)
        self.assertEqual(tracker.scale, 1.75)

    def test_live_validation_failure_cannot_commit_any_trusted_field(self):
        tracker = Tracker()
        with patch.object(tracker, '_votes', return_value=((100., 100.), 7, .9)):
            tracker.update(self.frame, 0)
            self.assertTrue(tracker.update(self.frame, .2)[1])
        def lost_focus():
            raise ValueError('focus lost while matching')
        with patch.object(tracker, '_votes', return_value=((117.5, 100.), 7, .9)):
            with self.assertRaisesRegex(ValueError, 'focus lost'):
                tracker.update(translated(self.frame, -10, 0), .4, validate=lost_focus)
        self.assertEqual(tracker.position, (100., 100.))
        self.assertEqual(tracker.last_good, .2)
        self.assertEqual(tracker.motion.gate.captured_at, .2)

    def test_default_gate_uses_winning_scale_after_crop_normalization(self):
        # Native crop is 360x360; 46 native pixels are 23 canonical pixels.
        tracker = Tracker(scale=2.)
        frame = np.repeat(np.repeat(self.frame, 2, 0), 2, 1)
        def votes(query, scale, anchor):
            return ((100., 100.), 9 if scale == 2.1 else 8, .9)
        with patch.object(tracker, '_votes', side_effect=votes):
            tracker.update(frame, 0)
            self.assertTrue(tracker.update(frame, .2)[1])
        with patch.object(tracker, '_votes', return_value=((148.3, 100.), 9, .9)):
            self.assertTrue(tracker.update(translated(frame, -46, 0), .4)[1])
        self.assertEqual(tracker.scale, 2.1)

    def test_crop_and_focus_reset(self):
        for interruption in ('shape', 'focus'):
            with self.subTest(interruption=interruption):
                tracker = Tracker()
                with patch.object(tracker, '_votes', return_value=((100., 100.), 8, .9)):
                    tracker.update(self.frame, 0)
                    self.assertTrue(tracker.update(self.frame, .2)[1])
                frame = self.frame
                if interruption == 'focus':
                    self.assertEqual(tracker.update(np.empty((0, 0, 3), np.uint8), .3)[:2], ((100., 100.), False))
                else:
                    frame = frame[:160, :160].copy()
                def search(_query, _scale, anchor):
                    return (((680., 350.), 8, .9) if anchor is None else (None, 0, 0.))
                with patch.object(tracker, '_votes', side_effect=search):
                    self.assertEqual(tracker.update(frame, .4)[:2], ((100., 100.), False))
                    self.assertEqual(tracker.update(frame, .6)[:2], ((680., 350.), True))

    def test_confirmed_global_reacquisition_after_teleport(self):
        tracker = Tracker()
        with patch.object(tracker, '_votes', return_value=((100., 100.), 7, .9)):
            tracker.update(self.frame, 0)
            self.assertTrue(tracker.update(self.frame, .2)[1])
        new = texture(56)
        def search(_query, _scale, anchor):
            return ((700., 450.), 8, .9) if anchor is None else (None, 0, 0.)
        with patch.object(tracker, '_votes', side_effect=search):
            for step in range(2, 17):
                self.assertEqual(tracker.update(new, step/5)[:2], ((100., 100.), False))
            self.assertEqual(tracker.update(new, 3.4)[:2], ((700., 450.), True))

    def test_sift_accepts_fast_continuous_motion_at_its_own_scale(self):
        tracker = SusuTracker({'id': 'test', 'image': Path('unused')})
        scale = MINIMAP_SCALE*2
        with patch.object(tracker, '_terrain', side_effect=[((100., 100.), 9, scale)]*2 + [((134., 100.), 9, scale)]):
            self.assertFalse(tracker.update(self.frame, 0)[1])
            self.assertTrue(tracker.update(self.frame, .2)[1])
            self.assertEqual(tracker.update(translated(self.frame, -30, 0), .4)[:2], ((134., 100.), True))

    def test_loftr_candidate_cannot_commit_on_motion_conflict(self):
        tracker = SusuTracker({'id': 'test', 'image': Path('unused')})
        tracker.dense_fallback = lambda _f, _p: ((126., 100.), 14)
        with patch.object(tracker, '_terrain', side_effect=[((100., 100.), 9, MINIMAP_SCALE)]*2 + [(None, 0, MINIMAP_SCALE)]*2):
            tracker.update(self.frame, 0)
            self.assertTrue(tracker.update(self.frame, .2)[1])
            for t in (.4, .6):
                self.assertEqual(tracker.update(self.frame, t)[:2], ((100., 100.), False))

    def test_loftr_accepts_its_fixed_scale_after_sift_used_another_scale(self):
        tracker = SusuTracker({'id': 'test', 'image': Path('unused')})
        tracker.dense_fallback = lambda _f, _p: ((117., 100.), 12)
        with patch.object(tracker, '_terrain', side_effect=[((100., 100.), 9, MINIMAP_SCALE*2)]*2
                          + [(None, 0, MINIMAP_SCALE*2)]):
            tracker.update(self.frame, 0)
            self.assertTrue(tracker.update(self.frame, .2)[1])
            self.assertEqual(tracker.update(translated(self.frame, -30, 0), .4)[:2], ((117., 100.), True))

    def test_recording_uses_transformed_winning_scale(self):
        tracker = SusuTracker({'id': 'test', 'image': Path('unused')})
        tracker.recording = Tracker(scale=2.5)
        # Same provisional local area; 30 crop pixels correspond to 75
        # recording pixels, but only about 24.5 pixels in the Susu image.
        candidates = [((130., 130.), 9, .9)]*4 + [((205., 130.), 9, .9)]
        with patch.object(tracker.recording, '_votes', side_effect=candidates):
            self.assertFalse(tracker.update(self.frame, 0)[1])
            self.assertTrue(tracker.update(self.frame, .2)[1])
            xy, trusted, _ = tracker.update(translated(self.frame, -30, 0), .4)
        self.assertTrue(trusted)
        self.assertAlmostEqual(xy[0], 621.3, delta=.2)
        self.assertAlmostEqual(xy[1], 1089., delta=.2)

    def test_recording_candidate_cannot_commit_in_either_tracker_on_motion_conflict(self):
        tracker = SusuTracker({'id': 'test', 'image': Path('unused')})
        with patch.object(tracker, '_terrain', return_value=((570., 1060.), 9, MINIMAP_SCALE)):
            tracker.update(self.frame, 0)
            self.assertTrue(tracker.update(self.frame, .2)[1])
        tracker.recording = Tracker()
        with patch.object(tracker, '_terrain', return_value=(None, 0, MINIMAP_SCALE)), \
                patch.object(tracker.recording, '_votes', return_value=((270., 250.), 8, .9)):
            self.assertFalse(tracker.update(self.frame, .4)[1])
            self.assertEqual(tracker.update(self.frame, .6)[:2], ((570., 1060.), False))
        self.assertIsNone(tracker.recording.position)
        self.assertIsNone(tracker.recording.last_good)
