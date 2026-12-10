import json
import multiprocessing
import tempfile
import threading
import unittest
from pathlib import Path
from tracking_diagnostics import DiagnosticCrop, DiagnosticEvent, DiagnosticSession


def _reserve_worker(root, start, results):
    start.wait()
    from tracking_diagnostics import _reserve
    session = _reserve(Path(root), __import__('uuid').uuid4().hex)
    results.put(session is not None)


class DiagnosticTests(unittest.TestCase):
    def test_session_elapsed_and_capture_latency_are_serialized_separately(self):
        from unittest.mock import patch
        with tempfile.TemporaryDirectory() as tmp, patch('tracking_diagnostics.time.monotonic', side_effect=[10.0, 12.5, 12.5, 12.5]):
            session = DiagnosticSession(Path(tmp), flags={'record_diagnostics': True})
            event = DiagnosticEvent(event='locked', elapsed_ms=37.5, sample_id='1', capture_ms=37.5)
            self.assertTrue(session.emit(event))
            session.close()
            row = [json.loads(line) for line in next(Path(tmp).rglob('*.jsonl')).read_text('utf-8').splitlines()][-1]
            self.assertEqual(row['elapsed_ms'], 2500.0)
            self.assertEqual(row['capture_ms'], 37.5)

    def test_screenshots_false_does_not_drop_numeric_event(self):
        with tempfile.TemporaryDirectory() as tmp:
            session = DiagnosticSession(Path(tmp), flags={'record_diagnostics': True}, screenshots=False)
            accepted = session.emit(DiagnosticEvent(event='lost', elapsed_ms=3, sample_id='1', candidate_count=2))
            session.close()
            self.assertTrue(accepted)
            row = [json.loads(line) for line in next(Path(tmp).rglob('*.jsonl')).read_text('utf-8').splitlines()][-1]
            self.assertEqual(row['candidate_count'], 2)
            self.assertNotIn('image_file', row)

    def test_all_event_strings_and_array_sizes_are_closed(self):
        with tempfile.TemporaryDirectory() as tmp:
            session = DiagnosticSession(Path(tmp), flags={'record_diagnostics': True})
            accepted = session.emit(DiagnosticEvent(event='x' * 10000, elapsed_ms=1, sample_id='1', scores=tuple(range(10000))))
            session.close()
            self.assertFalse(accepted)
            self.assertFalse(list(Path(tmp).rglob('*.jsonl')))

    def test_explicit_coordinate_provenance_is_separate(self):
        with tempfile.TemporaryDirectory() as tmp:
            session = DiagnosticSession(Path(tmp), flags={'record_diagnostics': True})
            self.assertTrue(session.emit(DiagnosticEvent(event='locked', elapsed_ms=5, sample_id='1', candidate_xy=(1.5, 2))))
            session.close()
            row = [json.loads(line) for line in next(Path(tmp).rglob('*.jsonl')).read_text('utf-8').splitlines()][-1]
            self.assertEqual(row['candidate_xy'], [1.5, 2])
            self.assertNotIn('trusted_xy', row)

    def test_crop_sample_metadata_mismatch_omits_image_without_dropping_event(self):
        with tempfile.TemporaryDirectory() as tmp:
            session = DiagnosticSession(Path(tmp), flags={'record_diagnostics': True})
            crop = DiagnosticCrop(sample_id='2', captured_at=10, backend='screen', generation=1,
                                  valid_roi=True, width=2, height=2, rgb=b'x'*12)
            event = DiagnosticEvent(event='locked', elapsed_ms=10, sample_id='1', backend='screen', generation=1,
                                    captured_at=10)
            self.assertTrue(session.emit(event, crop=crop))
            session.close()
            row = [json.loads(line) for line in next(Path(tmp).rglob('*.jsonl')).read_text('utf-8').splitlines()][-1]
            self.assertNotIn('image_file', row)
            self.assertFalse(list(Path(tmp).rglob('*.jpg')))

    def test_captured_at_is_required_to_pair_sample(self):
        with tempfile.TemporaryDirectory() as tmp:
            session=DiagnosticSession(Path(tmp),flags={'record_diagnostics':True})
            crop=DiagnosticCrop(sample_id='4',captured_at=8.0,backend='screen',generation=None,valid_roi=True,width=2,height=2,rgb=b'x'*12)
            event=DiagnosticEvent(event='lost',elapsed_ms=2.0,sample_id='4',backend='screen',captured_at=None)
            self.assertTrue(session.emit(event,crop=crop))
            session.close()
            row=[json.loads(line) for line in next(Path(tmp).rglob('*.jsonl')).read_text('utf-8').splitlines()][-1]
            self.assertNotIn('image_file',row)

    def test_matching_crop_becomes_jpeg_with_same_sample_id(self):
        with tempfile.TemporaryDirectory() as tmp:
            session = DiagnosticSession(Path(tmp), flags={'record_diagnostics': True})
            crop = DiagnosticCrop(sample_id='7', captured_at=75.5, backend='screen', generation=3,
                                  valid_roi=True, width=4, height=4, rgb=bytes([20,40,60])*16)
            event = DiagnosticEvent(event='lost', elapsed_ms=75.5, sample_id='7', backend='screen', generation=3,
                                    captured_at=75.5)
            self.assertTrue(session.emit(event, crop=crop))
            session.close()
            row = [json.loads(line) for line in next(Path(tmp).rglob('*.jsonl')).read_text('utf-8').splitlines()][-1]
            from PIL import Image
            with Image.open(next(Path(tmp).rglob('*.jpg'))) as image:
                self.assertEqual(image.format, 'JPEG')
            self.assertEqual(row['sample_id'], '7')

    def test_json_record_limit_is_under_4k(self):
        import tracking_diagnostics as diagnostics
        with tempfile.TemporaryDirectory() as tmp:
            session=DiagnosticSession(Path(tmp), flags={'record_diagnostics':True})
            self.assertLessEqual(diagnostics.MAX_EVENT_BYTES,4096)
            self.assertFalse(session.emit(DiagnosticEvent(event='locked',elapsed_ms=1,sample_id='1',scores=(1e100,)*4)))
            session.close()

    @unittest.skipIf(__import__('os').environ.get('DSH_HEADLESS_GUARD') == '1', 'spawn children are incompatible with guard bootstrap')
    def test_multiprocess_reservation_respects_cap_and_never_removes_existing(self):
        import tracking_diagnostics as diagnostics
        with tempfile.TemporaryDirectory() as tmp:
            root=Path(tmp)
            for i in range(diagnostics.MAX_SESSIONS-1): (root/f'session-old-{i}').mkdir()
            ctx=multiprocessing.get_context('spawn'); start,results=ctx.Event(),ctx.Queue()
            ps=[ctx.Process(target=_reserve_worker,args=(str(root),start,results)) for _ in range(4)]
            for p in ps:p.start()
            start.set()
            for p in ps:p.join(20)
            accepted=[]
            for p in ps:
                if p.exitcode == 0:
                    accepted.append(results.get(timeout=5))
                else:
                    accepted.append(False)
            self.assertEqual([p.exitcode for p in ps], [0] * len(ps))
            self.assertEqual(sum(accepted),1)
            self.assertEqual(sum(p.name.startswith('session-old-') for p in root.iterdir()), diagnostics.MAX_SESSIONS-1)
            claims = [p for p in root.iterdir() if p.name.startswith('.claim-')]
            self.assertEqual(len(claims), 1)
            self.assertTrue(claims[0].is_dir())
            self.assertEqual((root / '.session-cap.lock').read_bytes(), b'0')

    def test_stale_empty_lock_fails_after_bounded_wait_without_removing_it(self):
        import tracking_diagnostics as diagnostics
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            lock_path = root / '.session-cap.lock'
            lock_path.touch()
            outcome = []

            def reserve():
                try:
                    diagnostics._reserve(root, 'stale-lock-test')
                except Exception as exc:
                    outcome.append(exc)

            worker = threading.Thread(target=reserve, daemon=True)
            worker.start()
            worker.join(5)
            self.assertFalse(worker.is_alive(), 'reservation waited indefinitely for the lock sentinel')
            self.assertEqual(len(outcome), 1)
            self.assertIsInstance(outcome[0], OSError)
            self.assertRegex(str(outcome[0]), 'lock.*initializ')
            self.assertTrue(lock_path.exists())
            self.assertEqual(lock_path.read_bytes(), b'')

    def test_disk_failure_is_nonblocking(self):
        with tempfile.TemporaryDirectory() as tmp:
            gate=threading.Event()
            def fail():
                gate.wait(); raise PermissionError('denied')
            session=DiagnosticSession(Path(tmp),flags={'record_diagnostics':True},writer_hook=fail)
            self.assertTrue(session.emit(DiagnosticEvent(event='lost',elapsed_ms=1,sample_id='1')))
            gate.set(); session.close()
            self.assertTrue(session.errors.qsize())

    def test_all_off_creates_no_output(self):
        with tempfile.TemporaryDirectory() as tmp:
            root=Path(tmp)/'diagnostics'
            session=DiagnosticSession(root,flags={})
            self.assertFalse(session.emit(DiagnosticEvent(event='locked',elapsed_ms=1,sample_id='1')))
            session.close()
            self.assertFalse(root.exists())

    def test_report_descriptor_is_identity_only_and_never_scans(self):
        with tempfile.TemporaryDirectory() as tmp:
            session = DiagnosticSession(Path(tmp), flags={'record_diagnostics': True})
            folder, state, directory = session.report_descriptor()
            self.assertEqual(folder, 'diagnostics/session-' + session.session_id)
            self.assertEqual(state, 'linked')  # The exporter resolves the live state.
            self.assertTrue(Path(directory).is_absolute())
            self.assertEqual(Path(directory), session.path.absolute())
            session.close(timeout=2.0)
            session.worker.join(2.0)
            # The identity survives a later move; the state is resolved at export.
            session.path.rename(session.path.with_name('moved-session'))
            self.assertEqual(session.report_descriptor()[:2],
                             ('diagnostics/session-' + session.session_id, 'linked'))

    def test_report_descriptor_never_invents_a_directory(self):
        import tracking_diagnostics as diagnostics
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            for i in range(diagnostics.MAX_SESSIONS):
                (root / f'session-old-{i}').mkdir()
            session = DiagnosticSession(root, flags={'record_diagnostics': True})
            self.assertEqual(session.report_descriptor(), ('', 'pending', ''))
            session.close(timeout=2.0)
            self.assertIsNone(session.path)
            disabled = DiagnosticSession(root / 'off', flags={})
            self.assertEqual(disabled.report_descriptor(), ('', 'not_enabled', ''))

    def test_close_with_bounded_timeout_does_not_extend_writer_waiting(self):
        import time
        with tempfile.TemporaryDirectory() as tmp:
            gate = threading.Event()
            session = DiagnosticSession(Path(tmp), flags={'record_diagnostics': True}, writer_hook=gate.wait)
            closed = threading.Event()

            def close():
                session.close(timeout=.25)
                closed.set()

            worker = threading.Thread(target=close, daemon=True)
            started = time.monotonic()
            worker.start()
            try:
                self.assertTrue(closed.wait(2.0), 'close waited for the stuck writer')
                self.assertLess(time.monotonic() - started, 1.5)
            finally:
                gate.set()
                session.worker.join(5)

class TelemetryTests(unittest.TestCase):
    @staticmethod
    def _rows(root):
        path = next(Path(root).rglob('*.jsonl'))
        return [json.loads(line) for line in path.read_text('utf-8').splitlines()]

    def test_candidate_scale_and_proposal_backend_are_bounded(self):
        with tempfile.TemporaryDirectory() as tmp:
            session = DiagnosticSession(Path(tmp), flags={'record_diagnostics': True})
            self.assertTrue(session.emit(DiagnosticEvent(
                event='verification', stage='verify_current', reason='candidate',
                elapsed_ms=1, sample_id='1', candidate_scale=1.0, proposal_backend='coarse',
                scores=(.71, .40, .31, 2.1))))
            self.assertFalse(session.emit(DiagnosticEvent(
                event='verification', stage='verify_second', reason='correlation_failed',
                elapsed_ms=1, sample_id='2', candidate_scale=11.0)))
            self.assertFalse(session.emit(DiagnosticEvent(
                event='rejected', stage='rejected', reason='correlation_failed',
                elapsed_ms=1, sample_id='3', candidate_scale=0.0)))
            self.assertFalse(session.emit(DiagnosticEvent(
                event='rejected', stage='rejected', reason='correlation_failed',
                elapsed_ms=1, sample_id='4', proposal_backend='C:/secret')))
            session.close(timeout=2.0)
            session.worker.join(2.0)
            rows = self._rows(tmp)
            self.assertEqual(len(rows), 2)
            row = rows[-1]
            self.assertEqual(row['candidate_scale'], 1.0)
            self.assertEqual(row['proposal_backend'], 'coarse')
            self.assertEqual(row['scores'], [.71, .40, .31, 2.1])

    def test_same_frame_failure_crop_keeps_an_independent_budget(self):
        from unittest.mock import patch
        clock = [100.0]
        with tempfile.TemporaryDirectory() as tmp, \
                patch('tracking_diagnostics.time.monotonic', lambda: clock[0]):
            session = DiagnosticSession(Path(tmp), flags={'record_diagnostics': True})

            def emit(kind, sample, when, reason='', stage=None):
                clock[0] = when
                crop = DiagnosticCrop(sample, when, 'screen', 1, True, 2, 2,
                                      bytes([7, 8, 9]) * 4)
                event = DiagnosticEvent(event=kind, stage=stage or kind, reason=reason,
                                        elapsed_ms=1, sample_id=sample, backend='screen',
                                        generation=1, captured_at=when)
                return session.emit(event, crop=crop)

            self.assertTrue(emit('locked', '1', 100.0))
            self.assertTrue(emit('rejected', '2', 100.2, 'correlation_failed'))
            self.assertTrue(emit('rejected', '3', 100.4, 'correlation_failed'))
            self.assertTrue(emit('locked', '4', 100.5))
            self.assertTrue(emit('locked', '5', 101.3))
            self.assertTrue(emit('rejected', '6', 101.4, 'correlation_failed'))
            self.assertTrue(emit('verification', '7', 102.5, 'correlation_failed', 'verify_second'))
            self.assertTrue(emit('rejected', '7', 102.5, 'correlation_failed'))
            session.close(timeout=2.0)
            session.worker.join(2.0)
            saved = [(row['sample_id'], row['stage'], 'image_file' in row)
                     for row in self._rows(tmp) if row.get('record_type') != 'session']
            self.assertEqual(saved, [
                ('1', 'locked', True),          # success budget
                ('2', 'rejected', True),        # same-frame failure bypasses it
                ('3', 'rejected', False),       # failure budget is still 1 s
                ('4', 'locked', False),         # success budget still 1 s
                ('5', 'locked', True),          # next success window
                ('6', 'rejected', True),        # next failure window
                ('7', 'verify_second', True),
                ('7', 'rejected', False),       # identical capture stored once
            ])

    def test_first_capture_snapshot_records_effective_geometry(self):
        with tempfile.TemporaryDirectory() as tmp:
            session = DiagnosticSession(
                Path(tmp), flags={'record_diagnostics': True},
                session_metadata={'area_id': '101000', 'map_size': [2048, 2048]})
            session.describe_capture(roi_requested=(55, 33, 180, 180),
                                     roi_effective=(46, 27, 150, 150),
                                     client_size=(1600, 900), crop_size=(150, 150),
                                     canonical_scale=1.2, terrain_mask=False)
            self.assertTrue(session.emit(DiagnosticEvent(event='locked', elapsed_ms=1, sample_id='1')))
            session.close(timeout=2.0)
            session.worker.join(2.0)
            header = self._rows(tmp)[0]
            self.assertEqual(header['area_id'], '101000')
            self.assertEqual(header['map_size'], [2048, 2048])
            self.assertEqual(header['capture_snapshot'], 'first_sample')
            self.assertEqual(header['roi_requested'], [55, 33, 180, 180])
            self.assertEqual(header['roi_effective'], [46, 27, 150, 150])
            self.assertEqual(header['client_size'], [1600, 900])
            self.assertEqual(header['crop_size'], [150, 150])
            self.assertEqual(header['canonical_scale'], 1.2)
            self.assertIs(header['terrain_mask'], False)
            self.assertNotIn('roi', header)

    def test_first_capture_snapshot_ignores_invalid_geometry(self):
        with tempfile.TemporaryDirectory() as tmp:
            session = DiagnosticSession(
                Path(tmp), flags={'record_diagnostics': True},
                session_metadata={'area_id': 'not/a/path', 'map_size': [0, 1]})
            session.describe_capture(roi_requested=('x', 1, 2, 3),
                                     roi_effective=(0, 0, 0, 1),
                                     client_size=(0, 1), crop_size=(150, 160),
                                     canonical_scale=1.2, terrain_mask='yes')
            self.assertTrue(session.emit(DiagnosticEvent(event='locked', elapsed_ms=1, sample_id='1')))
            session.close(timeout=2.0)
            session.worker.join(2.0)
            header = self._rows(tmp)[0]
            self.assertNotIn('area_id', header)
            self.assertNotIn('map_size', header)
            self.assertNotIn('roi_requested', header)
            self.assertNotIn('roi_effective', header)
            self.assertNotIn('client_size', header)
            self.assertEqual(header['crop_size'], [150, 160])
            self.assertNotIn('canonical_scale', header)  # non-square crop
            self.assertIs(header['terrain_mask'], False)
            self.assertEqual(header['record_type'], 'session')
            self.assertEqual(header['version'], '0.2.6.2')

    def test_plain_session_header_stays_backward_compatible(self):
        with tempfile.TemporaryDirectory() as tmp:
            session = DiagnosticSession(Path(tmp), flags={'record_diagnostics': True})
            self.assertTrue(session.emit(DiagnosticEvent(event='locked', elapsed_ms=1, sample_id='1')))
            session.close(timeout=2.0)
            session.worker.join(2.0)
            header = self._rows(tmp)[0]
            self.assertEqual(header['record_type'], 'session')
            self.assertEqual(header['version'], '0.2.6.2')
            self.assertIn('capture_mode', header)
            self.assertIn('flags', header)
            for key in ('area_id', 'map_size', 'capture_snapshot', 'crop_size',
                        'canonical_scale', 'terrain_mask'):
                self.assertNotIn(key, header)


if __name__=='__main__':
    unittest.main()
