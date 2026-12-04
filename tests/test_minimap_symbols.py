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


class MinigameSymbolsTest(unittest.TestCase):
    filenames = ('mapnode_wumi.webp', 'mapnode_playable_02.webp', 'mapnode_playable_01.webp')
    assets = Path(__file__).resolve().parents[1] / 'assets/susu/assets/icon/MapNode'

    def setUp(self):
        import minimap_symbols as symbols
        self.assertTrue(hasattr(symbols, 'load_minigame_templates'), 'built-in loader missing')
        self.symbols = symbols
        self.templates = symbols.load_minigame_templates()

    def icon(self, name, height):
        with Image.open(self.assets / name) as image:
            return image.convert('RGBA').resize(
                (round(image.width * height / image.height), height), Image.Resampling.LANCZOS)

    def test_three_official_assets_match_multiple_instances_without_editing_rgb(self):
        for level in (44, 115):
            with self.subTest(level=level):
                frame = Image.new('RGB', (180, 180), (level, level+10, level+5))
                instances = [(name, x, y, h) for name, (x, y, h) in zip(self.filenames,
                             ((47, 47, 20), (115, 51, 24), (56, 115, 28)), strict=True)]
                instances.append((self.filenames[0], 112, 115, 16))
                for name, x, y, h in instances:
                    icon = self.icon(name, h)
                    frame.paste(icon, (x, y), icon)
                rgb = np.array(frame)
                before = rgb.copy()
                keep = self.symbols.minigame_mask(rgb, self.templates)
                for name, x, y, h in instances:
                    w = self.icon(name, h).width
                    self.assertFalse(keep[y:y+h, x:x+w].any(), name)
                self.assertEqual(keep[90, 90], 255)
                self.assertEqual(keep[22, 92], 255)
                np.testing.assert_array_equal(rgb, before)

    def test_plain_clutter_clipped_center_and_other_sizes_are_not_masked(self):
        frame = Image.new('RGB', (180, 180), (72, 105, 99))
        frame.paste('white', (60, 36, 63, 60))
        frame.paste('white', (51, 45, 73, 48))
        logo = self.icon(self.filenames[2], 24)
        frame.paste(logo, (83, 77), logo)  # protect player arrow
        part = logo.crop((0, 0, logo.width, logo.height//2))
        frame.paste(part, (125, 64), part)
        self.assertTrue((self.symbols.minigame_mask(np.array(frame), self.templates) == 255).all())
        self.assertTrue((self.symbols.minigame_mask(np.array(frame)[:150], self.templates) == 255).all())

    def test_shallow_cut_is_not_hidden_by_mean_template_error(self):
        frame = Image.new('RGB', (180, 180), (63, 75, 69))
        logo = self.icon(self.filenames[1], 24)
        clipped = logo.crop((2, 0, logo.width, logo.height))
        frame.paste(clipped, (44, 43), clipped)
        self.assertTrue(self.symbols.minigame_mask(np.array(frame), self.templates).all())

    def test_close_distinct_icons_are_not_suppressed_by_mask_padding(self):
        for name in self.filenames:
            with self.subTest(name=name):
                frame = Image.new('RGB', (180, 180), (63, 75, 69))
                logo = self.icon(name, 24)
                xs = (42, 43+logo.width)
                for x in xs:
                    frame.paste(logo, (x, 43), logo)
                keep = self.symbols.minigame_mask(np.array(frame), self.templates)
                for x in xs:
                    self.assertFalse(keep[43:67, x:x+logo.width].any())

    def test_missing_one_asset_does_not_disable_other_categories(self):
        opener = Image.open
        def open_available(path, *args, **kwargs):
            if Path(path).name == self.filenames[0]:
                raise FileNotFoundError(path)
            return opener(path, *args, **kwargs)
        with patch.object(Image, 'open', side_effect=open_available):
            remaining = self.symbols.load_minigame_templates()
        self.assertEqual(len(self.templates), 15)
        self.assertEqual(len(remaining), 10)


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
            self.assertEqual(character_heading(frame, profile.heading, locked_direction=True), 0.)
        # No north-up witness (e.g. rotating map), then confirmed east.
        frame[12:19, 86:93] = 0
        frame[86:95, 86:95] = np.rot90(self.head, -1)
        self.assertIsNone(character_heading(frame, profile.heading, locked_direction=True))
        frame[12:19, 86:93] = self.north
        self.assertAlmostEqual(character_heading(frame, profile.heading, locked_direction=True), math.pi/2)
        frame[86:95, 86:95] = 0  # occluded player mark
        self.assertIsNone(character_heading(frame, profile.heading, locked_direction=True))

    def test_ambiguous_heading_abstains(self):
        from minimap_symbols import character_heading
        entry = dict(self.heading_entry, samples=[dict(image='head.png', degrees=0), dict(image='head.png', degrees=90)])
        self.frame[12:19, 86:93] = self.north
        self.frame[86:95, 86:95] = self.head
        self.assertIsNone(character_heading(self.frame, self.load(heading=entry).heading, locked_direction=True))

    @staticmethod
    def gold_mark(points, *, offset=(0, 0)):
        frame = np.full((180, 180, 3), (48, 68, 92), np.uint8)
        cv2.fillPoly(frame, [np.array(points) + (90 + offset[0], 90 + offset[1])], (240, 197, 85))
        return frame

    def test_opted_in_gold_tip_follows_mark_not_terrain(self):
        from minimap_symbols import character_heading
        north = self.gold_mark([(0, -8), (5, 4), (0, 6), (-5, 4)])
        east = np.rot90(north, -1)
        for frame, angle in ((north, 0.), (east, math.pi/2)):
            for background in ((48, 68, 92), (130, 100, 80)):
                with self.subTest(angle=angle, background=background):
                    changed = frame.copy()
                    changed[changed[:, :, 0] == 48] = background
                    result = character_heading(changed, None, locked_direction=True)
                    self.assertIsNotNone(result)
                    self.assertLess(abs(math.remainder(result-angle, math.tau)), math.radians(10))

    def test_gold_tip_abstains_on_ambiguous_noncentral_and_non_arrow_shapes(self):
        from minimap_symbols import character_heading
        for frame in (
            self.gold_mark([(0, -7), (5, 0), (0, 7), (-5, 0)]),
            self.gold_mark([(-3, -8), (3, -8), (5, 2), (0, 6), (-5, 2)]),
            self.gold_mark([(0, -8), (5, 4), (0, 6), (-5, 4)], offset=(7, 0)),
            self.gold_mark([(0, -8), (5, 4), (0, 6), (-5, 4)])[:, :170],
        ):
            self.assertIsNone(character_heading(frame, None, locked_direction=True))

    def test_gold_tip_abstains_when_fainter_connected_foreground_changes_the_shape(self):
        from minimap_symbols import character_heading
        frame = self.gold_mark([(0, -8), (5, 4), (0, 6), (-5, 4)])
        cv2.fillPoly(frame, [np.array([(87, 93), (93, 93), (90, 100)])], (196, 186, 164))
        self.assertIsNone(character_heading(frame, None, locked_direction=True))

    def test_missing_optional_witness_cannot_fall_back_to_gold_geometry(self):
        from minimap_symbols import character_heading
        frame = self.gold_mark([(0, -8), (5, 4), (0, 6), (-5, 4)])
        self.assertIsNone(character_heading(frame, self.load(heading=self.heading_entry).heading,
                                            locked_direction=True))

    def test_heading_requires_strict_opt_in_even_with_valid_calibration(self):
        from minimap_symbols import character_heading
        frame = self.frame.copy()
        frame[12:19, 86:93] = self.north
        frame[86:95, 86:95] = self.head
        profile = self.load(heading=self.heading_entry)
        self.assertIsNone(character_heading(frame, profile.heading))
        for value in (False, None, 'true', 1):
            self.assertIsNone(character_heading(frame, profile.heading, locked_direction=value))

    def test_worker_does_not_bypass_invalid_local_heading_configuration(self):
        frame = self.gold_mark([(0, -8), (5, 4), (0, 6), (-5, 4)])
        self.load(heading=dict(self.heading_entry, north_up=False))
        settings = {'show_character_heading': True}
        result = self.run_heading_worker(settings, [(frame, 9.9)], [True])[0]
        self.assertTrue(result.trusted)
        self.assertIsNone(result.heading)
        self.path.write_text('not JSON', encoding='utf-8')
        with self.assertLogs('overlay', 'WARNING'):
            result = self.run_heading_worker(settings, [(frame, 9.9)], [True])[0]
        self.assertTrue(result.trusted)
        self.assertIsNone(result.heading)

    def test_worker_never_publishes_replay_heading_even_when_opted_in(self):
        self.load(heading=self.heading_entry)
        self.frame[12:19, 86:93] = self.north
        self.frame[86:95, 86:95] = self.head
        result = self.run_heading_worker({'video': 'fixture', 'show_character_heading': True},
                                         [(self.frame, 0.)], [True])[0]
        self.assertTrue(result.trusted)
        self.assertIsNone(result.heading)

    def run_heading_worker(self, settings, frames, trusted, *, context=True, seen=None):
        results, published = queue.Queue(maxsize=1), []
        source, stop = Mock(), Mock()
        source.capture_context = (overlay.CaptureContext(10, (1920, 1080), (55, 33, 235, 213), (0, 0))
                                  if context else None)
        source.read.side_effect = frames
        stop.is_set.side_effect = [False]*len(frames) + [True]
        stop.wait.side_effect = lambda _: published.append(results.get_nowait())
        def update(rgb, stamp, *, validate=None, **options):
            if seen is not None:
                seen.append((rgb, options))
            if validate is not None:
                validate()
            return (8, 9), next(decisions), 4
        decisions = iter(trusted)
        modules = {'vision': SimpleNamespace(Tracker=lambda: SimpleNamespace(update=update), ROI=(55, 33, 180, 180))}
        with patch.dict(sys.modules, modules), patch.object(overlay, 'LiveSource', return_value=source), \
             patch.object(overlay, 'ReplaySource', return_value=source), patch.object(overlay, '_validate_capture'), \
             patch.object(overlay.time, 'monotonic', return_value=10.), \
             patch.dict(overlay.os.environ, AZUR_MINIMAP_SYMBOLS=str(self.path)):
            overlay._tracking_worker(settings, {'excluded': ()}, stop, results, (20, 20))
        return published

    def test_worker_builtin_requires_opt_in_native_context_and_fresh_independent_trust(self):
        self.load()
        frame = self.gold_mark([(0, -8), (5, 4), (0, 6), (-5, 4)])
        frames = []
        for value in (1, 2, 2, 3, 4):
            changed = frame.copy()
            changed[0, 0] = value
            frames.append(changed)
        settings = {'show_character_heading': True}
        results = self.run_heading_worker(settings, list(zip(frames, (9.9, 9.95, 9.96, 8., 9.97))),
                                          [False, True, True, True, True])
        self.assertEqual([r.trusted for r in results], [False, True, True, True, True])
        self.assertEqual([r.heading is not None for r in results], [False, True, False, False, True])
        for opts, context in (({}, True), (settings, False), ({'show_character_heading': 1}, True)):
            with self.subTest(opts=opts, context=context):
                self.assertIsNone(self.run_heading_worker(opts, [(frame, 9.9)], [True], context=context)[0].heading)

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
        frames = list(zip((frame, changed, changed, newer), (9.6, 9.7, 9.8, 9.9)))
        for settings, expected in (({}, [None]*4), ({'show_character_heading': True}, [None, 0., None, 0.])):
            with self.subTest(settings=settings):
                seen = []
                published = self.run_heading_worker(settings, frames, [False, True, True, True], seen=seen)
                self.assertEqual([r.trusted for r in published], [False, True, True, True])
                self.assertEqual([r.heading for r in published], expected)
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
