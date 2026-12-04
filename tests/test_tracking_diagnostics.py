import json
import tempfile
import unittest
from pathlib import Path

from tracking_diagnostics import DiagnosticEvent, DiagnosticSession


class DiagnosticTests(unittest.TestCase):
    def test_all_off_does_not_create_files(self):
        with tempfile.TemporaryDirectory() as tmp:
            session = DiagnosticSession(Path(tmp), flags={})
            self.assertFalse(session.emit(DiagnosticEvent(event='lock', elapsed_ms=5, sample_id='s1')))
            session.close()
            self.assertEqual(list(Path(tmp).iterdir()), [])

    def test_explicit_recording_accepts_only_explicit_finite_coordinates(self):
        with tempfile.TemporaryDirectory() as tmp:
            session = DiagnosticSession(Path(tmp), flags={'record_diagnostics': True}, coordinates=True)
            self.assertTrue(session.emit(DiagnosticEvent(event='candidate', elapsed_ms=5, sample_id='s1',
                                                         candidate_xy=(1.5, 2), trusted_xy=None)))
            session.close()
            files = list(Path(tmp).rglob('*.jsonl'))
            self.assertEqual(len(files), 1)
            text = files[0].read_text('utf-8')
            self.assertIn('candidate_xy', text)
            self.assertNotIn('trusted_xy', text)
            self.assertNotIn('username', text)

    def test_experiment_enables_auto_session(self):
        with tempfile.TemporaryDirectory() as tmp:
            session = DiagnosticSession(Path(tmp), flags={'experimental_boss': True}, screenshots=False)
            self.assertTrue(session.emit(DiagnosticEvent(event='boss', elapsed_ms=2, sample_id='s')))
            session.close()
            self.assertEqual(len(list(Path(tmp).rglob('*.jsonl'))), 1)

    def test_images_and_coordinates_are_independent_and_capped(self):
        with tempfile.TemporaryDirectory() as tmp:
            session = DiagnosticSession(Path(tmp), flags={'record_diagnostics': True}, screenshots=False, coordinates=True)
            self.assertTrue(session.emit(DiagnosticEvent(event='x', elapsed_ms=1, sample_id='id', candidate_xy=(3, 4)),
                                         sample_rgb=None))
            session.close()
            self.assertFalse(list(Path(tmp).rglob('*.jpg')))

    def test_session_and_image_counts_are_hard_stops_without_deletion(self):
        import tracking_diagnostics as diagnostics
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            for i in range(diagnostics.MAX_SESSIONS):
                (root / f'session-existing-{i}').mkdir()
            session = DiagnosticSession(root, flags={'record_diagnostics': True})
            session.worker.join(1)
            self.assertFalse(session.emit(DiagnosticEvent(event='x', elapsed_ms=1, sample_id='s')))
            session.close()
            self.assertEqual(len(list(root.iterdir())), diagnostics.MAX_SESSIONS)

    def test_jsonl_and_jpeg_share_sample_id_elapsed_time_and_provenance(self):
        with tempfile.TemporaryDirectory() as tmp:
            session = DiagnosticSession(Path(tmp), flags={'record_diagnostics': True}, screenshots=True)
            event = DiagnosticEvent(event='lost', elapsed_ms=75.5, sample_id='sample-7', candidate_xy=(3, 4), trusted_xy=None)
            self.assertTrue(session.emit(event, sample_rgb=(4, 4, bytes([20, 40, 60]) * 16)))
            session.close()
            log = next(Path(tmp).rglob('*.jsonl'))
            row = json.loads(log.read_text('utf-8'))
            from PIL import Image
            with Image.open(log.parent / row['image_file']) as image:
                self.assertEqual(image.format, 'JPEG')
            self.assertEqual((row['sample_id'], row['elapsed_ms']), ('sample-7', 75.5))
            self.assertEqual(row['candidate_xy'], [3.0, 4.0])
            self.assertNotIn('trusted_xy', row)

    def test_disk_failure_is_nonfatal_to_emit(self):
        with tempfile.TemporaryDirectory() as tmp:
            import threading
            gate = threading.Event()
            def fail_after_gate():
                gate.wait()
                raise PermissionError('denied')
            session = DiagnosticSession(Path(tmp) / 'child', flags={'record_diagnostics': True}, writer_hook=fail_after_gate)
            self.assertTrue(session.emit(DiagnosticEvent(event='queued', elapsed_ms=1, sample_id='s')))
            gate.set()
            session.close()
            self.assertTrue(session.errors.qsize())
            self.assertFalse(session.emit(DiagnosticEvent(event='lost', elapsed_ms=2, sample_id='s2')))

    def test_stalled_writer_does_not_block_producer(self):
        import threading
        gate = threading.Event()
        with tempfile.TemporaryDirectory() as tmp:
            session = DiagnosticSession(Path(tmp), flags={'record_diagnostics': True}, writer_hook=gate.wait)
            self.assertTrue(session.emit(DiagnosticEvent(event='lost', elapsed_ms=1, sample_id='s')))
            session.close(timeout=0)
            gate.set()
            session.worker.join(1)

    def test_invalid_crop_rejected_without_user_fields(self):
        with tempfile.TemporaryDirectory() as tmp:
            session = DiagnosticSession(Path(tmp), flags={'record_diagnostics': True}, screenshots=True)
            with self.assertRaises(ValueError):
                session.emit(DiagnosticEvent(event='x', elapsed_ms=1, sample_id='s'), sample_rgb=(1024, 1024, b'x' * 3))
            session.close()


if __name__ == '__main__':
    unittest.main()
