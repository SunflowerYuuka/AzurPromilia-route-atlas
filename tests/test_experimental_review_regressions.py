import json
import queue
import tempfile
import threading
import unittest
from concurrent.futures import Future
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch

import numpy as np


class InlinePool:
    def submit(self, fn, *args):
        future = Future()
        future.set_result(fn(*args))
        return future

    def shutdown(self, **kwargs):
        pass


class NoMatch:
    def match(self, *args, **kwargs):
        return None


def frame(seed):
    return np.random.default_rng(seed).integers(30, 120, (180, 180, 3), np.uint8)


class ResultScopedDiagnosticsTests(unittest.TestCase):
    def run_worker(self, frames, tracker=None, *, settings=None, writer=None, rotate_at=None):
        import overlay
        from contextlib import nullcontext
        settings = {'susu_area': 'fixture', 'record_diagnostics': True, **(settings or {})}
        factory = patch('susu_tracker.tracker_for', return_value=tracker) if tracker is not None else nullcontext()
        events, outputs = [], []
        stop = threading.Event()
        geometry = (1920, 1080), (0, 0)
        generations = [overlay.WindowGeneration(1, geometry, measure=lambda _: geometry) for _ in range(2)]
        backend = 'screen' if settings.get('capture_mode') == overlay.FOREGROUND_COMPAT else 'window'

        class Source:
            capture_context = None
            arrival_epoch = None

            def read(self, excluded):
                index, value = next(inputs)
                if isinstance(value, Exception):
                    raise value
                generation = generations[int(rotate_at is not None and index >= rotate_at)]
                if generation is generations[1]:
                    generations[0].set()
                self.capture_context = overlay.CaptureContext(1, geometry[0], (55, 33, 235, 213),
                                                               geometry[1], backend, generation)
                return value

            def close(self):
                pass

        class Results(queue.Queue):
            def put_nowait(self, result):
                outputs.append(result)
                if len(outputs) == sum(not isinstance(value, Exception) for value in frames):
                    stop.set()
                return super().put_nowait(result)

        def emit(event, *, crop):
            events.append((event, crop))
            if writer is not None:
                writer.emit(event, crop=crop)

        inputs = iter(enumerate(frames))
        shared = {'excluded': (), 'diagnostic_session': SimpleNamespace(enabled=True, screenshots=True, emit=emit)}
        with (patch.object(overlay, 'LiveSource', return_value=Source()),
              patch.object(overlay, '_fast_tracking', return_value=True),
              patch.object(overlay, '_validate_capture'),
              patch.object(overlay, '_window_frame_current', return_value=True),
              patch('minimap_symbols.load_calibration', return_value=SimpleNamespace(heading=None, heading_configured=False)),
              patch('minimap_symbols.color_terrain_mask', return_value=None),
              factory):
            overlay._tracking_worker(settings, shared, stop, Results(maxsize=1), (400, 400))
        return events, outputs

    def test_worker_publishes_continuous_locks_only_after_two_frame_acquisition(self):
        import cv2
        from susu_tracker import FastSusuTracker, LocalTerrain
        rng = np.random.default_rng(51)
        gray = cv2.GaussianBlur(rng.normal(120, 45, (420,420)).astype(np.float32), (0,0), 1.25)
        gray = np.uint8(np.clip(120+2.7*(gray-120), 10, 245))
        def crop(x):
            return np.repeat(gray[80:260, x-90:x+90,None], 3, axis=2)
        inputs = [(crop(x), 1.+i*.15) for i,x in enumerate((157,158,160,162,164,166))]
        tracker = FastSusuTracker(LocalTerrain(gray), lambda _: ((158.,170.), 1., 9), InlinePool())
        events, outputs = self.run_worker(inputs, tracker, settings={'experimental_continuous': True})
        self.assertEqual([r.trusted for r in outputs], [False, False, True, True, True, True],
                         [(event.stage, event.reason, event.source) for event, _ in events])
        self.assertEqual([r.position for r in outputs[2:]], [(x,170.) for x in (160,162,164,166)])
        self.assertTrue(all(r.diagnostic_source in {'continuous_overlap','continuous_new_terrain'} for r in outputs[3:]))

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
                ('search_started', '1', 1., 1), ('no_candidate', '1', 1., 1), ('search_started', '2', 1.1, 1),
                ('coarse_candidate', '2', 1.1, 1), ('verify_current', '3', 1.2, 1), ('rejected', '3', 1.2, 1),
            ])
            self.assertTrue(rows[0]['image_file'].endswith('-1.jpg'))
            no_candidate_row = next(row for row in rows if row['stage'] == 'no_candidate')
            self.assertTrue(no_candidate_row['image_file'].endswith('-1.jpg'),
                            'async no_candidate must carry its true origin frame')
            self.assertTrue(all('image_file' not in row for row in rows if row['stage'] == 'coarse_candidate'))
        self.assertEqual([(o.capture_sample_id, o.captured_at) for o in outputs],
                         [('1', 1.), ('2', 1.1), ('3', 1.2)])
        self.assertEqual([(e.stage, e.sample_id) for e, _ in events], [
            ('search_started', '1'), ('no_candidate', '1'), ('search_started', '2'),
            ('coarse_candidate', '2'), ('verify_current', '3'), ('rejected', '3'),
        ])
        for event, crop in events:
            rgb, stamp = inputs[int(event.sample_id) - 1]
            self.assertEqual((event.captured_at, event.generation, event.backend), (stamp, 1, 'window'))
            self.assertIsNone(event.trusted_xy)
            if event.stage == 'coarse_candidate':
                self.assertIsNone(crop)
                self.assertIsNone(event.capture_ms)
            elif event.stage == 'no_candidate':
                # The search's true origin frame, never the consumer frame.
                self.assertIsNotNone(crop)
                self.assertEqual((crop.sample_id, crop.captured_at, crop.generation, crop.backend, crop.rgb),
                                 (event.sample_id, stamp, 1, 'window', rgb.tobytes()))
                self.assertIsNone(event.capture_ms)
            else:
                self.assertEqual((crop.sample_id, crop.captured_at, crop.generation, crop.rgb),
                                 (event.sample_id, stamp, 1, rgb.tobytes()))
        self.assertEqual(tracker.coarse_origin_sample, '1')
        self.assertEqual(tracker.coarse_query_time, 1.1)
        self.assertEqual(tracker.pop_diagnostics(), ())

    def test_real_generation_tokens_keep_old_notes_distinct_in_both_live_modes(self):
        import overlay
        from susu_tracker import FastSusuTracker
        for mode, backend in [(overlay.FIXED, 'window'), (overlay.FOREGROUND_COMPAT, 'screen')]:
            with self.subTest(mode=mode):
                tracker = FastSusuTracker(NoMatch(), lambda _: (None, 1., 0), InlinePool(),
                                          coarse_search=lambda _: ((120., 130.), 1., 1))
                events, outputs = self.run_worker([(frame(n), 1. + n / 10) for n in range(5)], tracker,
                    settings={'capture_mode': mode, 'experimental_coarse': True}, rotate_at=3)
                self.assertEqual([(r.diagnostic_crop.generation, r.diagnostic_crop.backend) for r in outputs],
                                 [(1, backend)] * 3 + [(2, backend)] * 2)
                self.assertEqual([(e.sample_id, e.generation, e.backend, crop is None) for e, crop in events
                                  if e.event == 'coarse_candidate'], [('2', 1, backend, True)])
                self.assertEqual([(e.sample_id, e.generation, e.backend, crop is None) for e, crop in events
                                  if e.event == 'no_candidate'], [('1', 1, backend, False), ('4', 2, backend, False)])
                for event, crop in ((e, c) for e, c in events if e.event == 'no_candidate'):
                    self.assertEqual((crop.sample_id, crop.captured_at, crop.generation, crop.backend),
                                     (event.sample_id, event.captured_at, event.generation, backend))

    def test_healthy_no_frame_logs_once_when_throttled_without_using_previous_crop(self):
        from overlay import _open_tracking_diagnostics
        from susu_tracker import FastSusuTracker
        from window_capture import NoNewWindowFrame
        tracker = FastSusuTracker(NoMatch(), lambda _: (None, 1., 0), InlinePool())
        with tempfile.TemporaryDirectory() as tmp:
            writer = _open_tracking_diagnostics({'_diagnostics_root': tmp, 'record_diagnostics': True})
            try:
                self.run_worker([(frame(1), 1.), NoNewWindowFrame('miss'), NoNewWindowFrame('miss'),
                                 (frame(2), 1.2)], tracker, writer=writer)
            finally:
                writer.close(timeout=2)
            rows = [json.loads(line) for line in next(Path(tmp).rglob('*.jsonl')).read_text().splitlines()][1:]
            missed = [r for r in rows if r['event'] == 'no_frame']
            self.assertEqual(len(missed), 1)
            self.assertEqual((missed[0]['sample_id'], missed[0]['captured_at'], missed[0]['generation'], missed[0]['backend']),
                             ('0', None, 1, 'window'))
            self.assertFalse({'image_file', 'candidate_xy', 'trusted_xy'} & missed[0].keys())

    def test_second_correlation_outcome_and_hud_source_and_timing(self):
        import overlay
        from susu_tracker import FastSusuTracker
        for source in ('standard', 'coarse'):
            for succeeds in (False, True):
                with self.subTest(source=source, succeeds=succeeds):
                    class Match(NoMatch):
                        matches = iter([(120., 130.), (120., 130.) if succeeds else None])

                        def match(self, *args, **kwargs):
                            return next(self.matches)

                    hit = ((120., 130.), 1., 1)
                    tracker = FastSusuTracker(Match(), lambda _: hit if source == 'standard' else (None, 1., 0),
                                              InlinePool(), coarse_search=lambda _: hit)
                    count = 3 if source == 'standard' else 4
                    events, outputs = self.run_worker([(frame(n), 1. + n / 10) for n in range(count)], tracker,
                        settings={'experimental_coarse': source == 'coarse'})
                    result = outputs[-1]
                    self.assertEqual([(e.reason, e.source, e.sample_id) for e, _ in events if e.stage == 'verify_second'],
                                     [('correlation_succeeded' if succeeds else 'correlation_failed', source, str(count))])
                    self.assertTrue(all(e.trusted_xy is None and e.timings_ms is None for e, _ in events))
                    if succeeds:
                        summaries = []
                        session = SimpleNamespace(enabled=True, emit=lambda event, *, crop: summaries.append(event))
                        overlay._record_tracking_summary(session, result, trusted=True, fresh=True)
                        self.assertEqual([(e.source, e.generation, e.timings_ms, e.trusted_xy) for e in summaries],
                                         [(source, 1, (result.diagnostic.update_ms,), (120., 130.))])
                        self.assertGreater(summaries[0].timings_ms[0], 0.)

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
            def match(self, *args, **kwargs):
                return (120., 130.)

        tracker = FastSusuTracker(Match(), lambda _: ((120., 130.), 1., 2), InlinePool())
        events, _ = self.run_worker([(frame(1), 1.), (frame(2), 1.1), (frame(3), 2.)], tracker)
        timeout = [(e.sample_id, e.captured_at, e.generation, e.capture_ms, crop)
                   for e, crop in events if e.event == 'timeout']
        self.assertEqual(timeout, [('2', 1.1, 1, None, None)])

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
            crop = DiagnosticCrop(sample_id, 1., '', None, True, 1, 1, b'abc')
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
        for options, mode in [({}, 'fixed'), ({'capture_mode': overlay.FOREGROUND_COMPAT}, 'foreground_compat')]:
            with self.subTest(mode=mode), tempfile.TemporaryDirectory() as tmp:
                s = overlay._open_tracking_diagnostics({'_diagnostics_root': tmp, 'record_diagnostics': True,
                    'experimental_coarse': True, 'susu_area': 'fixture',
                    'game_title': 'private title', 'version': 'private address', **options})
                s.emit(DiagnosticEvent(event='lost', elapsed_ms=1., sample_id='5', captured_at=2.5))
                s.close(timeout=2)
                rows = [json.loads(x) for x in next(Path(tmp).rglob('*.jsonl')).read_text().splitlines()]
                self.assertEqual(rows[0], {'record_type': 'session', 'version': '0.2.6', 'capture_mode': mode,
                    'flags': {'experimental_coarse': True,
                              'experimental_recovery': False, 'experimental_continuous': False}})
                self.assertEqual((rows[1]['sample_id'], rows[1]['captured_at']), ('5', 2.5))


    def test_async_no_candidate_origin_image_is_dropped_after_capture_gap(self):
        from overlay import _open_tracking_diagnostics
        from susu_tracker import FastSusuTracker
        from window_capture import NoNewWindowFrame
        tracker = FastSusuTracker(NoMatch(), lambda _: (None, 1., 0), InlinePool())
        with tempfile.TemporaryDirectory() as tmp:
            writer = _open_tracking_diagnostics({'_diagnostics_root': tmp, 'record_diagnostics': True})
            try:
                events, _ = self.run_worker(
                    [(frame(1), 1.0), NoNewWindowFrame('miss'), (frame(2), 1.2)],
                    tracker, writer=writer)
            finally:
                writer.close(timeout=2)
        crops = [crop for event, crop in events if event.event == 'no_candidate']
        self.assertEqual(len(crops), 1)
        self.assertIsNone(crops[0], 'a capture gap must discard the retained origin frame')


class AsyncOriginCropTests(unittest.TestCase):
    def test_origin_crop_requires_exact_identity(self):
        import overlay
        from tracking_diagnostics import DiagnosticCrop
        crop = DiagnosticCrop('7', 12.5, 'screen', 3, True, 2, 2, bytes([1, 2, 3]) * 4)
        note = SimpleNamespace(sample='7', captured_at=12.5, generation=3)
        self.assertIs(crop, overlay._origin_crop((crop,), note, 'screen'))
        for attr, value in (('sample', '8'), ('captured_at', 12.6), ('generation', 4)):
            miss = SimpleNamespace(sample='7', captured_at=12.5, generation=3)
            setattr(miss, attr, value)
            self.assertIsNone(overlay._origin_crop((crop,), miss, 'screen'))
        self.assertIsNone(overlay._origin_crop((crop,), note, 'window'))

    def test_origin_crop_expires_and_is_bounded(self):
        import overlay
        from tracking_diagnostics import DiagnosticCrop
        def crop(sample, when):
            return DiagnosticCrop(sample, when, 'screen', 1, True, 2, 2, bytes([1, 2, 3]) * 4)
        kept = overlay._prune_origins([crop('1', 1.0), crop('2', 2.5)], 3.01)
        self.assertEqual([c.sample_id for c in kept], ['2'])
        kept = overlay._prune_origins([crop(str(i), 1.0) for i in range(10)], 1.0)
        self.assertEqual([c.sample_id for c in kept], ['7', '8', '9'])

    def test_no_candidate_never_uses_the_current_crop(self):
        import overlay
        from experimental_minimap import ExperimentDiagnostic
        events = []
        session = SimpleNamespace(emit=lambda event, *, crop: events.append((event, crop)))
        note = ExperimentDiagnostic('no_candidate', 'no_candidate', 'standard', '5', 1, 2.5)
        overlay._record_experiment_notes(session, (note,), '5', 2.5, 'screen', 1, 1.0,
                                         object(), origins=())
        self.assertEqual(len(events), 1)
        self.assertIsNone(events[0][1], 'no_candidate must not attach the consumer frame')

    def test_no_candidate_uses_the_retained_origin_instead(self):
        import overlay
        from experimental_minimap import ExperimentDiagnostic
        from tracking_diagnostics import DiagnosticCrop
        events = []
        session = SimpleNamespace(emit=lambda event, *, crop: events.append((event, crop)))
        origin = DiagnosticCrop('5', 2.5, 'screen', 1, True, 2, 2, bytes([9]) * 12)
        note = ExperimentDiagnostic('no_candidate', 'no_candidate', 'standard', '5', 1, 2.5)
        overlay._record_experiment_notes(session, (note,), '6', 2.7, 'screen', 1, None,
                                         object(), origins=(origin,))
        self.assertEqual(len(events), 1)
        self.assertIs(events[0][1], origin)


if __name__ == '__main__':
    unittest.main()
