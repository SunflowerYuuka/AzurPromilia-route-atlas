"""Synthetic calibration contract tests, not evidence of any in-game symbol."""
import json
import math
import queue
import sys
import tempfile
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import Mock, patch

import cv2
import numpy as np
from PIL import Image

import overlay
from susu_data import areas
from susu_tracker import MINIMAP_SCALE, SusuTracker
from tests.test_minimap_evidence import texture, translated
from vision import Tracker, load_gray


class SymbolsTest(unittest.TestCase):
    def setUp(self):
        self.directory = tempfile.TemporaryDirectory()
        self.addCleanup(self.directory.cleanup)
        self.path = Path(self.directory.name) / 'profile.json'
        rng = np.random.default_rng(27)
        self.frame = texture()
        self.icon = rng.integers(0, 256, (9, 9, 3), np.uint8)
        self.north = rng.integers(0, 256, (7, 7, 3), np.uint8)
        self.head = rng.integers(0, 256, (9, 9, 3), np.uint8)
        for name, pixels in [('icon', self.icon), ('north', self.north), ('head', self.head),
                             ('east', np.rot90(self.head, -1))]:
            Image.fromarray(pixels).save(self.path.with_name(name + '.png'))
        self.icon_entry = dict(image='icon.png', evidence='fixture positive/negative clips', max_error=8, padding=2)
        self.heading_entry = dict(evidence='fixture turn, camera, sidestep/backpedal clips',
                                  north_up=True, follows_character=True, max_error=8, min_margin=10,
                                  north=dict(image='north.png', x=86, y=12, max_error=8),
                                  samples=[dict(image='head.png', degrees=0), dict(image='east.png', degrees=90)])

    def load(self, icons=(), heading=None):
        from minimap_symbols import load_calibration
        self.path.write_text(json.dumps(dict(version=1, size=[180, 180], icons=icons, heading=heading)),
                             encoding='utf-8')
        return load_calibration(self.path)

    def test_false_template_preserves_terrain(self):
        from minimap_symbols import terrain_mask
        frame = self.frame.copy()
        frame[40:49, 60:69] = 255 - self.icon
        profile = self.load([self.icon_entry])
        mask = terrain_mask(frame, profile.icons)
        np.testing.assert_array_equal(mask, np.full((180, 180), 255, np.uint8))
        frame[40:49, 60:69] = self.icon
        mask = terrain_mask(frame, profile.icons)
        yy, xx = np.where(mask == 0)
        self.assertEqual((xx.min(), yy.min(), xx.max(), yy.max(), len(xx)), (58, 38, 70, 50, 169))
        np.testing.assert_array_equal(frame[40:49, 60:69], self.icon)

    def test_unreviewed_icon_and_wrong_native_size_do_not_mask(self):
        from minimap_symbols import terrain_mask
        entry = dict(self.icon_entry, evidence='')
        with self.assertRaises(ValueError):
            self.load([entry])
        self.frame[40:49, 60:69] = self.icon
        profile = self.load([self.icon_entry])
        self.assertTrue(terrain_mask(self.frame[:170], profile.icons).all())

    def test_sparse_mask_falls_back(self):
        from minimap_symbols import terrain_mask
        frame = np.tile(self.icon, (20, 20, 1))
        profile = self.load([self.icon_entry])
        self.assertTrue(terrain_mask(frame, profile.icons).all())

    def test_unverified_heading_is_none(self):
        from minimap_symbols import character_heading
        self.assertIsNone(character_heading(self.frame, None))
        for gate in ('north_up', 'follows_character'):
            with self.subTest(gate=gate):
                entry = dict(self.heading_entry, **{gate: False})
                self.assertIsNone(character_heading(self.frame, self.load(heading=entry).heading))

    def test_stationary_character_camera_rotation_not_misreported(self):
        from minimap_symbols import character_heading
        # Fixture: central facing mark independent from the camera; changed terrain is irrelevant.
        profile = self.load(heading=self.heading_entry)
        for frame in (self.frame.copy(), np.rot90(self.frame).copy()):
            frame[12:19, 86:93] = self.north
            frame[86:95, 86:95] = self.head
            self.assertEqual(character_heading(frame, profile.heading), 0.)
        # No north-up witness (e.g. rotating map), then confirmed east.
        frame[12:19, 86:93] = 0
        frame[86:95, 86:95] = np.rot90(self.head, -1)
        self.assertIsNone(character_heading(frame, profile.heading))
        frame[12:19, 86:93] = self.north
        self.assertAlmostEqual(character_heading(frame, profile.heading), math.pi/2)
        frame[86:95, 86:95] = 0  # occluded player mark
        self.assertIsNone(character_heading(frame, profile.heading))

    def test_ambiguous_heading_abstains(self):
        from minimap_symbols import character_heading
        entry = dict(self.heading_entry, samples=[dict(image='head.png', degrees=0), dict(image='head.png', degrees=90)])
        self.frame[12:19, 86:93] = self.north
        self.frame[86:95, 86:95] = self.head
        self.assertIsNone(character_heading(self.frame, self.load(heading=entry).heading))

    def test_worker_uses_local_profile_only_on_current_trusted_capture(self):
        self.load([self.icon_entry], self.heading_entry)
        frame = self.frame
        frame[12:19, 86:93] = self.north
        frame[86:95, 86:95] = self.head
        frame[40:49, 60:69] = self.icon
        changed = frame.copy()
        changed[0, 0] ^= 1
        newer = frame.copy()
        newer[0, 0] ^= 2
        results, published, seen = queue.Queue(maxsize=1), [], []
        source = Mock()
        source.read.side_effect = [(rgb, n/5) for n, rgb in enumerate((frame, changed, changed, newer))]
        stop = Mock()
        stop.is_set.side_effect = [False]*4 + [True]
        stop.wait.side_effect = lambda _: published.append(results.get_nowait())
        def update(rgb, stamp, **options):
            seen.append((rgb, options))
            return (8, 9), stamp > 0, 4
        modules = {'vision': SimpleNamespace(Tracker=lambda: SimpleNamespace(update=update), ROI=(0, 0, 180, 180))}
        with patch.dict(sys.modules, modules), patch.object(overlay, 'ReplaySource', return_value=source), \
             patch.dict(overlay.os.environ, AZUR_MINIMAP_SYMBOLS=str(self.path)):
            overlay._tracking_worker({'video': 'fixture'}, {'excluded': ()}, stop, results, (20, 20))
        self.assertEqual([r.trusted for r in published], [False, True, True, True])
        self.assertEqual([getattr(r, 'heading', None) for r in published], [None, 0., None, 0.])
        self.assertTrue(all(options['allow_raw_fallback'] and options['terrain_mask'][40, 60] == 0
                            for _, options in seen))
        self.assertIs(seen[0][0], frame)
        np.testing.assert_array_equal(frame[40:49, 60:69], self.icon)

    def test_broken_local_profile_does_not_interrupt_localization(self):
        self.path.write_text('not JSON', encoding='utf-8')
        results = queue.Queue(maxsize=1)
        source = Mock()
        source.read.return_value = self.frame, 0
        stop = Mock()
        stop.is_set.side_effect = [False, True]
        modules = {'vision': SimpleNamespace(Tracker=lambda: SimpleNamespace(update=lambda *_: ((8, 9), True, 4)),
                                             ROI=(0, 0, 180, 180))}
        with patch.dict(sys.modules, modules), patch.object(overlay, 'ReplaySource', return_value=source), \
             patch.dict(overlay.os.environ, AZUR_MINIMAP_SYMBOLS=str(self.path)), self.assertLogs('overlay', 'WARNING'):
            overlay._tracking_worker({'video': 'fixture'}, {'excluded': ()}, stop, results, (20, 20))
        result = results.get_nowait()
        self.assertTrue(result.trusted)
        self.assertIsNone(result.heading)

    def test_invalid_persisted_calibration_path_preserves_raw_tracking(self):
        for value in (123, ['profile.json']):
            with self.subTest(value=value):
                results = queue.Queue(maxsize=1)
                source = Mock()
                source.read.return_value = self.frame, 0
                stop = Mock()
                stop.is_set.side_effect = [False, True]
                def update(rgb, _time):
                    self.assertIs(rgb, self.frame)
                    return (8, 9), True, 4
                modules = {'vision': SimpleNamespace(Tracker=lambda: SimpleNamespace(update=update),
                                                     ROI=(0, 0, 180, 180))}
                with patch.dict(sys.modules, modules), patch.object(overlay, 'ReplaySource', return_value=source):
                    overlay._tracking_worker({'video': 'fixture', 'minimap_symbols': value}, {'excluded': ()},
                                             stop, results, (20, 20))
                result = results.get_nowait()
                self.assertEqual((result.position, result.trusted, result.heading), ((8., 9.), True, None))


class LocalizationFallbackTest(unittest.TestCase):
    def test_mask_does_not_create_features(self):
        tracker = Tracker(scale=1.)
        mask = np.full((180, 180), 255, np.uint8)
        mask[35:65, 75:105] = 0
        gray = tracker.map[230:410, 300:480]
        a = cv2.cvtColor(gray, cv2.COLOR_GRAY2RGB)
        b = a.copy()
        b[mask == 0] = texture()[mask == 0]
        # Exercise actual patch voting; the compatible masked path must yield identical votes.
        with patch.object(tracker, '_votes', wraps=tracker._votes) as votes:
            first = tracker.update(a, 0, terrain_mask=mask, allow_raw_fallback=True)
            self.assertTrue(all(call.kwargs.get('usable') is not None for call in votes.call_args_list))
        second = tracker.update(b, .2, terrain_mask=mask, allow_raw_fallback=True)
        self.assertEqual(first[2], second[2])
        self.assertTrue(second[1])
        self.assertLess(math.dist(second[0], (390, 320)), 2)

    def test_icon_does_not_disable_nonrecording_sift(self):
        area = next(a for a in areas() if a['id'] == '100000')
        tracker = SusuTracker(area)
        tracker.recording = None
        gray = load_gray(area['image'])
        frame = cv2.cvtColor(cv2.resize(gray[973:1076, 1135:1238], (180, 180)), cv2.COLOR_GRAY2RGB)
        frame[76:85, 115:124] = (240, 30, 80)
        mask = np.full((180, 180), 255, np.uint8)
        mask[76:85, 115:124] = 0
        self.assertFalse(tracker.update(frame, 0, terrain_mask=mask, allow_raw_fallback=True)[1])
        xy, trusted, _ = tracker.update(frame, .2, terrain_mask=mask, allow_raw_fallback=True)
        self.assertTrue(trusted)
        self.assertEqual(tracker.last_method, 'sift')
        self.assertLess(math.dist(xy, (1186, 1024)), 3)
        self.assertFalse(tracker.motion.previous_mask[76:85, 115:124].any())

    def test_loftr_raw_retry_keeps_motion_gate_and_original_pixels(self):
        frame = texture()
        shape = frame.shape
        mask = np.full(shape[:2], 255, np.uint8)
        mask[76:85, 115:124] = 0
        # Model-independent test: this is the optional learned candidate boundary.
        tracker = SusuTracker({'id': 'test', 'image': Path('unused')})
        seen = []
        def propose(raw, previous):
            seen.append((raw, previous))
            return ((100., 100.) if len(seen) <= 2 else (126., 100.)), 14
        tracker.dense_fallback = propose
        moved = translated(frame, 1, 0)
        with patch.object(tracker, '_terrain', return_value=(None, 0, MINIMAP_SCALE)):
            self.assertFalse(tracker.update(frame, 0, terrain_mask=mask, allow_raw_fallback=True)[1])
            self.assertTrue(tracker.update(frame, .2, terrain_mask=mask, allow_raw_fallback=True)[1])
            self.assertEqual(tracker.last_method, 'loftr')
            self.assertEqual(tracker.update(moved, .4, terrain_mask=mask, allow_raw_fallback=True)[:2], ((100., 100.), False))
        self.assertIs(seen[-1][0], moved)
        self.assertEqual(seen[-1][1], (100., 100.))
        self.assertIsNotNone(tracker.motion.evidence)
        self.assertFalse(tracker.motion.previous_mask[76:85, 115:124].any())

    def test_sparse_absolute_patches_retry_raw_if_opted_in(self):
        tracker = Tracker(scale=1.)
        gray = tracker.map[230:410, 300:480]
        frame = cv2.cvtColor(gray, cv2.COLOR_GRAY2RGB)
        # A thin cross touches the support of all 12 tiles while excluding few pixels.
        mask = np.full((180, 180), 255, np.uint8)
        mask[89:92] = 0
        mask[:, 89:92] = 0
        for t in (0, .2):
            self.assertFalse(tracker.update(frame, t, terrain_mask=mask)[1])
        self.assertFalse(tracker.update(frame, .4, terrain_mask=mask, allow_raw_fallback=True)[1])
        xy, ok, _ = tracker.update(frame, .6, terrain_mask=mask, allow_raw_fallback=True)
        self.assertTrue(ok)
        self.assertLess(math.dist(xy, (390, 320)), 2)

    def test_raw_retry_refuses_majority_excluded_input(self):
        tracker = SusuTracker({'id': 'test', 'image': Path('unused')})
        with patch.object(tracker, '_terrain', side_effect=AssertionError('raw retry on sparse frame')):
            self.assertEqual(tracker.update(texture(), 0, terrain_mask=np.zeros((180, 180), np.uint8),
                                            allow_raw_fallback=True)[:2], (None, False))
