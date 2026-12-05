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
    claim = _reserve(Path(root), str(__import__('uuid').uuid4()))
    if claim is not None:
        claim.rename(Path(root) / ('session-test-' + claim.name[7:]))
    results.put(claim is not None)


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
            self.assertEqual(sum(p.name.startswith('session-') for p in root.iterdir()), diagnostics.MAX_SESSIONS)
            self.assertEqual(sum(p.name.startswith('session-old-') for p in root.iterdir()), diagnostics.MAX_SESSIONS-1)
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

if __name__=='__main__':
    unittest.main()
