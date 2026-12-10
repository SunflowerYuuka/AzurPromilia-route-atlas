from pathlib import Path
import json
import tempfile
import unittest
from unittest.mock import patch

from tracking_diagnostics import diagnostics_root, import_legacy_sessions, _reserve


class DiagnosticStorage(unittest.TestCase):
    def test_image_cap_does_not_discard_later_stage_events(self):
        from tracking_diagnostics import DiagnosticCrop, DiagnosticEvent, DiagnosticSession
        with tempfile.TemporaryDirectory() as basedir, patch('tracking_diagnostics.MAX_IMAGE_COUNT', 1):
            session = DiagnosticSession(basedir, flags={'record_diagnostics':True}, capture_mode='fixed')
            try:
                for i in range(3):
                    if i:
                        session.worker.join(.1)
                    sample = str(i+1)
                    crop = DiagnosticCrop(sample, float(i), 'window', 1, True, 2, 2, bytes((50,60,70))*4)
                    self.assertTrue(session.emit(DiagnosticEvent('locked', i, sample, stage='locked',
                                           captured_at=float(i), backend='window', generation=1), crop=crop))
            finally:
                session.close(timeout=2)
            rows = [json.loads(line) for line in (session.path/'events.jsonl').read_text(encoding='ascii').splitlines()]
            self.assertEqual([row['sample_id'] for row in rows[1:]], ['1','2','3'])
            self.assertEqual(sum('image_file' in row for row in rows), 1)
            self.assertTrue(rows[1]['images_capped'])
            self.assertFalse(session.screenshots)
            self.assertTrue((session.path/'.finished').is_file())

    def test_orphan_claim_at_cap_stops_collection_and_preserves_all_sessions(self):
        with tempfile.TemporaryDirectory() as tmp, patch('tracking_diagnostics.MAX_SESSIONS', 3):
            root = Path(tmp)
            locked = [root/('session-'+c*32) for c in ('a','b')]
            for folder in locked:
                folder.mkdir(); (folder/'events.jsonl').write_text('partial', encoding='ascii')
            claim = root/('.claim-'+'c'*32); claim.mkdir(); (claim/'other').write_bytes(b'x')
            self.assertIsNone(_reserve(root, 'd'*32))
            self.assertTrue(all(p.exists() for p in (*locked,claim)))
            self.assertFalse((root/('.claim-'+'d'*32)).exists())

    def test_full_cap_never_retires_finished_sessions(self):
        with tempfile.TemporaryDirectory() as basedir, patch('tracking_diagnostics.MAX_SESSIONS', 3):
            root = Path(basedir)
            folders = [root/('session-'+c*32) for c in ('1','2','3')]
            for folder in folders:
                folder.mkdir()
                (folder/'events.jsonl').write_text('{"record_type":"session","version":"0.2.5-local12"}\n', encoding='ascii')
                (folder/'.finished').touch()
            before = {p.name for p in root.iterdir()}
            self.assertIsNone(_reserve(root, '0'*32))
            after = {p.name for p in root.iterdir()}
            self.assertEqual(after - before, {'.session-cap.lock'})
            self.assertTrue(before <= after)
            self.assertTrue(all(folder.is_dir() for folder in folders))

    def test_release_root_for_both_entry_points(self):
        root = Path.cwd()
        self.assertEqual(diagnostics_root(root/'app.py', frozen=True, executable=root/'Atlas.exe'), root/'diagnostics')
        self.assertEqual(diagnostics_root(root/'loftr-runtime'/'app.py'), root/'diagnostics')

    def test_migration_accepts_previous_local12_session_and_keeps_original(self):
        with tempfile.TemporaryDirectory() as basedir:
            base = Path(basedir)
            old = base/'old'; old.mkdir()
            new = base/'new'; new.mkdir()
            session = old/('session-'+'e'*32); session.mkdir()
            log = session/'events.jsonl'
            log.write_text('{"record_type":"session","version":"0.2.5-local12"}\n', encoding='ascii')
            (session/'.finished').touch()
            result = import_legacy_sessions(old, new)
            self.assertEqual((result.copied, result.failed), (1, 0))
            self.assertTrue(session.is_dir())
            self.assertEqual((new/'legacy-import'/session.name/'events.jsonl').read_bytes(), log.read_bytes())

    def test_migration_copies_and_keeps_the_original_sessions(self):
        with tempfile.TemporaryDirectory() as basedir:
            base = Path(basedir)
            old = base/'old'; old.mkdir()
            new = base/'new'; new.mkdir()
            session = old/('session-'+'d'*32); session.mkdir()
            log = session/'events.jsonl'
            log.write_text('{"record_type":"session","version":"0.2.5-local12"}\n', encoding='ascii')
            (session/'.finished').touch()
            log.write_text('{"record_type":"session","version":"0.2.5-local12"}\n{"sample_id":"1","stage":"locked"}\n', encoding='ascii')
            original = (log.read_bytes(), (session/'.finished').read_bytes())
            result = import_legacy_sessions(old, new)
            self.assertEqual((result.copied, result.failed, result.skipped), (1, 0, 0))
            copied = new/'legacy-import'/session.name
            self.assertEqual((copied/'events.jsonl').read_bytes(), original[0])
            # The migration must never delete the user's original evidence.
            self.assertTrue(session.is_dir())
            self.assertEqual((log.read_bytes(), (session/'.finished').read_bytes()), original)
            again = import_legacy_sessions(old, new)
            self.assertEqual((again.copied, again.failed, again.skipped), (0, 0, 1))
            self.assertTrue(session.is_dir())

    def test_import_only_verified_sessions_and_never_overwrite(self):
        with tempfile.TemporaryDirectory() as basedir:
            base = Path(basedir)
            old = base/'old'; old.mkdir()
            new = base/'new'; new.mkdir()
            def session(key, *, extra=False):
                d = old/('session-'+key*32); d.mkdir()
                events = [{'record_type':'session','version':'0.2.5-local12','capture_mode':'foreground_compat'},
                          {'image_file':'image-000-3.jpg'}]
                (d/'events.jsonl').write_text(''.join(json.dumps(e)+'\n' for e in events), encoding='ascii')
                (d/'image-000-3.jpg').write_bytes(b'test image bytes')
                if extra:
                    (d/'route.json').write_text('untouched', encoding='ascii')
                return d
            valid = session('a'); invalid = session('b', extra=True); collision = session('c')
            (new/collision.name).mkdir()
            (new/collision.name/'keep').write_bytes(b'unrelated')
            destination = new/'legacy-import'
            result = import_legacy_sessions(old, new)
            self.assertEqual(result.copied, 2)
            self.assertTrue(valid.is_dir())
            self.assertEqual((destination/valid.name/'image-000-3.jpg').read_bytes(), b'test image bytes')
            self.assertFalse((destination/invalid.name).exists())
            self.assertEqual((new/collision.name/'keep').read_bytes(), b'unrelated')
            self.assertEqual(import_legacy_sessions(old, new).copied, 0)
            self.assertEqual((new/collision.name/'keep').read_bytes(), b'unrelated')
