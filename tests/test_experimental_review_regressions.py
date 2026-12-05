import json
import queue
import tempfile
import threading
import unittest
from concurrent.futures import Future
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch

import cv2
import numpy as np

from experimental_minimap import ExperimentFlags, ExperimentalMasker
from minimap_evidence import MotionEvidence


class InlinePool:
    def submit(self, fn, *args):
        future = Future()
        future.set_result(fn(*args))
        return future

    def shutdown(self, **kwargs):
        pass


class NoMatch:
    def match(self, *args):
        return None


def frame(seed):
    return np.random.default_rng(seed).integers(30, 120, (180, 180, 3), np.uint8)


def egg_fixture():
    ref = np.full((19, 15, 3), 70, np.uint8)
    cv2.ellipse(ref, (7, 9), (5, 8), 0, 0, 360, (248, 227, 168), -1)
    bright = frame(4)
    bright[56:75, 35:50] = ref
    return ref, bright


class MaskCompositionTests(unittest.TestCase):
    def test_strict_experiment_mask_is_intersected_with_color_mask_and_disables_raw(self):
        from overlay import combine_terrain_masks
        strict = np.ones((180, 180), np.uint8) * 255
        strict[44:67, 32:56] = 0
        color = np.ones((180, 180), np.uint8) * 255
        color[80:90, 80:90] = 0
        combined, allow_raw = combine_terrain_masks(strict, color, color_allow_raw=True)
        self.assertFalse(combined[50, 40])
        self.assertFalse(combined[85, 85])
        self.assertFalse(allow_raw)


class EggMotionTests(unittest.TestCase):
    def test_hold_sign_is_positive_for_scene_displacement(self):
        ref, bright = egg_fixture()
        masker = ExperimentalMasker(ExperimentFlags(egg=True), egg_reference=ref)
        masker.update(bright, sample_id='b', captured_at=1., generation=1, terrain_shift=None)
        obs = masker.update(frame(5), sample_id='c', captured_at=1.2, generation=1,
                            terrain_shift=MotionEvidence(4, 2, 18, .5))
        self.assertEqual(obs.outcomes[-1], ('egg', 'held'))
        self.assertFalse(obs.mask[62, 41])
        self.assertTrue(obs.mask[62, 33])


class ResultScopedDiagnosticsTests(unittest.TestCase):
    def run_worker(self, frames, tracker=None, *, masker=None, settings=None, writer=None):
        import overlay
        from contextlib import nullcontext
        settings = {'susu_area': 'fixture', 'record_diagnostics': True, **(settings or {})}
        factory = patch('susu_tracker.tracker_for', return_value=tracker) if tracker is not None else nullcontext()
        events, outputs = [], []
        stop = threading.Event()
        generation = SimpleNamespace(generation=4)

        class Source:
            capture_context = overlay.CaptureContext(1, (1920, 1080), (55, 33, 235, 213),
                                                     (0, 0), 'window', generation)
            arrival_epoch = None

            def read(self, excluded):
                return next(inputs)

            def close(self):
                pass

        class Results(queue.Queue):
            def put_nowait(self, result):
                outputs.append(result)
                if len(outputs) == len(frames):
                    stop.set()
                return super().put_nowait(result)

        def emit(event, *, crop):
            events.append((event, crop))
            if writer is not None:
                writer.emit(event, crop=crop)

        inputs = iter(frames)
        shared = {'excluded': (), 'diagnostic_session': SimpleNamespace(enabled=True, screenshots=True, emit=emit)}
        with (patch.object(overlay, 'LiveSource', return_value=Source()),
              patch.object(overlay, '_fast_tracking', return_value=True),
              patch.object(overlay, '_validate_capture'),
              patch.object(overlay, '_window_frame_current', return_value=True),
              patch('minimap_symbols.load_calibration', return_value=SimpleNamespace(heading=None, heading_configured=False)),
              patch('minimap_symbols.color_terrain_mask', return_value=None),
              factory,
              patch('experimental_minimap.ExperimentalMasker', wraps=ExperimentalMasker if masker is None else lambda _: masker)):
            overlay._tracking_worker(settings, shared, stop, Results(maxsize=1), (400, 400))
        return events, outputs

    def test_worker_emits_each_phase_once_and_preserves_async_origin_without_later_crop(self):
        from overlay import _open_tracking_diagnostics
        from susu_tracker import FastSusuTracker
        tracker = FastSusuTracker(NoMatch(), lambda _: (None, 1., 0), InlinePool(),
                                  coarse_search=lambda _: ((120., 130.), 1., 1))
        inputs = [(frame(n), 1. + n / 10) for n in range(3)]
        with tempfile.TemporaryDirectory() as tmp:
            writer = _open_tracking_diagnostics({'_diagnostics_root': tmp, 'record_diagnostics': True})
            try:
                events, outputs = self.run_worker(inputs, tracker, settings={'experimental_coarse': True}, writer=writer)
            finally:
                writer.close(timeout=2)
            rows = [json.loads(line) for line in next(Path(tmp).rglob('*.jsonl')).read_text().splitlines()][1:]
            self.assertEqual([(r['stage'], r['sample_id'], r['captured_at'], r['generation']) for r in rows], [
                ('search_started', '1', 1., 4), ('no_candidate', '1', 1., 4), ('search_started', '2', 1.1, 4),
                ('coarse_candidate', '2', 1.1, 4), ('verify_current', '3', 1.2, 4), ('rejected', '3', 1.2, 4),
            ])
            self.assertTrue(rows[0]['image_file'].endswith('-1.jpg'))
            self.assertTrue(all('image_file' not in row for row in rows if row['stage'] in {'no_candidate', 'coarse_candidate'}))
        self.assertEqual([(o.capture_sample_id, o.captured_at) for o in outputs],
                         [('1', 1.), ('2', 1.1), ('3', 1.2)])
        self.assertEqual([(e.stage, e.sample_id) for e, _ in events], [
            ('search_started', '1'), ('no_candidate', '1'), ('search_started', '2'),
            ('coarse_candidate', '2'), ('verify_current', '3'), ('rejected', '3'),
        ])
        for event, crop in events:
            rgb, stamp = inputs[int(event.sample_id) - 1]
            self.assertEqual((event.captured_at, event.generation, event.backend), (stamp, 4, 'window'))
            self.assertIsNone(event.trusted_xy)
            if event.stage in {'no_candidate', 'coarse_candidate'}:
                self.assertIsNone(crop)
                self.assertIsNone(event.capture_ms)
            else:
                self.assertEqual((crop.sample_id, crop.captured_at, crop.generation, crop.rgb),
                                 (event.sample_id, stamp, 4, rgb.tobytes()))
        self.assertEqual(tracker.coarse_origin_sample, '1')
        self.assertEqual(tracker.coarse_query_time, 1.1)
        self.assertEqual(tracker.pop_diagnostics(), ())

    def test_standard_factory_and_worker_enable_coarse_only_on_opt_in(self):
        from susu_tracker import SusuTracker
        ground = np.random.default_rng(52).integers(20, 235, (420, 420), np.uint8)
        # Stable, distinct crops centered around known pixels. Stub only the
        # standard search (force a miss); the factory and coarse search are real.
        frames = [(np.repeat(ground[120:300, x-90:x+90, None], 3, axis=2), stamp)
                  for x, stamp in [(200, 1.), (202, 1.1), (204, 1.2)]]
        with (patch('susu_tracker.load_gray', return_value=ground),
              patch('susu_tracker.ThreadPoolExecutor', return_value=InlinePool()),
              patch.object(SusuTracker, '_prepare_index', return_value=True),
              patch.object(SusuTracker, '_terrain', return_value=(None, 0, 1.)),
              patch.dict('os.environ', {'AZUR_LOFTR_WEIGHTS': ''})):
            for coarse in (False, True):
                with self.subTest(coarse=coarse):
                    events, outputs = self.run_worker(frames, settings={
                        'susu_area': {'id': 'synthetic', 'image': Path('fixture-only.png')},
                        'experimental_coarse': coarse})
                    candidates = [(e.sample_id, e.candidate_xy) for e, _ in events if e.event == 'coarse_candidate']
                    self.assertEqual(candidates, [('2', (202., 210.))] if coarse else [])
                    self.assertEqual(len(outputs), 3)
                    self.assertFalse(any(o.trusted for o in outputs))

    def test_pending_timeout_belongs_to_frame_that_formed_the_pending_fix(self):
        from susu_tracker import FastSusuTracker

        class Match(NoMatch):
            def match(self, *args):
                return (120., 130.)

        tracker = FastSusuTracker(Match(), lambda _: ((120., 130.), 1., 2), InlinePool())
        events, _ = self.run_worker([(frame(1), 1.), (frame(2), 1.1), (frame(3), 2.)], tracker)
        timeout = [(e.sample_id, e.captured_at, e.generation, e.capture_ms, crop)
                   for e, crop in events if e.event == 'timeout']
        self.assertEqual(timeout, [('2', 1.1, 4, None, None)])

    def test_worker_does_not_use_previous_motion_for_egg_hold(self):
        from susu_tracker import FastSusuTracker
        ref, bright = egg_fixture()
        masker = ExperimentalMasker(ExperimentFlags(egg=True), egg_reference=ref)
        tracker = FastSusuTracker(NoMatch(), lambda _: (None, 1., 0), InlinePool())
        tracker.motion = SimpleNamespace(linked=True, evidence=MotionEvidence(4, 2, 18, .5))
        tracker.last_good = .8
        tracker.update = lambda *a, **k: (None, False, 0)
        events, _ = self.run_worker([(bright, 1.), (frame(5), 1.2)], tracker, masker=masker)
        self.assertEqual([(e.event, e.sample_id, e.source) for e, _ in events],
                         [('mask_hit', '1', 'egg'), ('rejected', '2', 'egg')])

    def test_worker_never_promotes_tracker_lock_outside_map(self):
        from susu_tracker import FastSusuTracker
        tracker = FastSusuTracker(NoMatch(), lambda _: (None, 1., 0), InlinePool())

        def update(rgb, stamp, **kwargs):
            tracker.last_stage = 'locked'
            return (401., 20.), True, 2

        tracker.update = update
        events, outputs = self.run_worker([(frame(1), 1.), (frame(2), 1.2)], tracker)
        self.assertEqual([(o.position, o.trusted, o.diagnostic.stage) for o in outputs],
                         [(None, False, 'rejected'), (None, False, 'rejected')])
        self.assertEqual([(e.event, e.sample_id, e.trusted_xy, e.candidate_xy) for e, _ in events],
                         [('rejected', '1', None, None), ('rejected', '2', None, None)])

    def test_hud_summary_does_not_promote_a_vetoed_or_stale_lock(self):
        import overlay
        from tracking_diagnostics import DiagnosticCrop
        events = []
        session = SimpleNamespace(enabled=True, emit=lambda event, *, crop: events.append((event, crop)))
        for sample_id, trusted, fresh in [('1', False, True), ('2', True, False), ('3', True, True)]:
            crop = DiagnosticCrop(sample_id, 1., 'replay', None, True, 1, 1, b'abc')
            result = overlay.TrackingResult((50., 60.), '', 2, 1., True, 1., 10,
                                            diagnostic=overlay.TrackingDiagnostic('locked', 2., 3.),
                                            diagnostic_crop=crop, capture_sample_id=sample_id)
            overlay._record_tracking_summary(session, result, trusted=trusted, fresh=fresh)
        self.assertEqual([(e.event, e.sample_id, e.trusted_xy, e.candidate_xy) for e, _ in events],
                         [('rejected', '1', None, None), ('rejected', '2', None, None),
                          ('locked', '3', (50., 60.), None)])
        self.assertEqual([c.sample_id if c else None for _, c in events], [None, None, '3'])

    def test_production_header_has_actual_mode_effective_flags_and_no_input_labels(self):
        import overlay
        from tracking_diagnostics import DiagnosticEvent
        for options, mode in [({}, 'fixed'), ({'capture_mode': overlay.FOREGROUND_COMPAT}, 'foreground_compat'),
                              ({'video': 'private/replay.mp4'}, 'replay')]:
            with self.subTest(mode=mode), tempfile.TemporaryDirectory() as tmp:
                s = overlay._open_tracking_diagnostics({'_diagnostics_root': tmp, 'record_diagnostics': True,
                    'experimental_boss': True, 'experimental_egg': True, 'experimental_coarse': True, 'susu_area': 'fixture',
                    'game_title': 'private title', 'version': 'private address', **options})
                s.emit(DiagnosticEvent(event='lost', elapsed_ms=1., sample_id='5', captured_at=2.5))
                s.close(timeout=2)
                rows = [json.loads(x) for x in next(Path(tmp).rglob('*.jsonl')).read_text().splitlines()]
                self.assertEqual(rows[0], {'record_type': 'session', 'version': '0.2.5-local1', 'capture_mode': mode,
                    'flags': {'experimental_boss': False, 'experimental_egg': False, 'experimental_coarse': mode != 'replay'}})
                self.assertEqual((rows[1]['sample_id'], rows[1]['captured_at']), ('5', 2.5))


if __name__ == '__main__':
    unittest.main()
