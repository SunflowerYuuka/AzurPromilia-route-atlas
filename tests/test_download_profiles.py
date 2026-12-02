import contextlib
import hashlib
import io
import os
import tempfile
import threading
import unittest
from pathlib import Path
from unittest.mock import patch
from zipfile import ZipFile

from tools import powershell_installer as installer
from tools.loftr_requirements_lock import LockedArtifact, load_lock

ROOT = Path(__file__).resolve().parents[1]
CPU = 'requirements-loftr-cpu-win.txt'
CUDA = 'requirements-loftr-win.txt'


class DownloadProfileTests(unittest.TestCase):
    def test_cpu_closure_differs_only_in_official_torch(self):
        cpu = {r.name: r for r in load_lock(ROOT / CPU)}
        cuda = {r.name: r for r in load_lock(ROOT / CUDA)}
        wheel = cpu.pop('torch'); cuda.pop('torch')
        self.assertEqual(cpu, cuda)
        self.assertEqual((wheel.version, wheel.size, wheel.sha256), ('2.13.0+cpu', 121933498,
            'a8b450c1e58e5800e5b4691dac412f8d2d65a1dc3298166f91596603a3531e6f'))
        with tempfile.TemporaryDirectory() as tmp, patch.object(installer, 'open_url', side_effect=OSError('offline')) as net:
            with self.assertRaises(OSError):
                installer.acquire(wheel, Path(tmp), 'https://mirror.example/simple')
            net.assert_called_once_with('https://download-r2.pytorch.org/whl/cpu/torch-2.13.0%2Bcpu-cp312-cp312-win_amd64.whl', 'torch')

    def test_profile_mismatch_and_lock_substitution_fail(self):
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / CPU
            path.write_bytes((ROOT / CUDA).read_bytes())
            with self.assertRaises(ValueError):
                load_lock(path)
            with self.assertRaises(ValueError):
                load_lock(path, profile='cuda')
            with self.assertRaises(ValueError):
                load_lock(path, profile='other')

    def test_mirror_rejects_ambiguous_backslash_and_nonstandard_port(self):
        for url in ('https://a.example\\evil/simple', 'https://a.example:444/simple'):
            for parse in (lambda url: load_lock(ROOT / CPU, url), installer.validate_mirror):
                with self.subTest(url=url, parse=parse), self.assertRaises(ValueError):
                    parse(url)

    def test_waiting_progress_during_blocked_network_then_cache_hit(self):
        body = b'x' * 123
        wheel = LockedArtifact('torch', '2.13.0+cpu', 'https://example.invalid/cpu', hashlib.sha256(body).hexdigest(), len(body), 'torch')
        heartbeat = threading.Event()
        class Output(io.StringIO):
            def write(self, text):
                if 'waiting' in text.lower(): heartbeat.set()
                return super().write(text)
        def connect(*args):
            self.assertTrue(heartbeat.wait(2), 'heartbeat never arrived while connection blocked')
            return io.BytesIO(body)
        out = Output()
        with tempfile.TemporaryDirectory() as tmp, contextlib.redirect_stdout(out), patch.object(installer, 'PROGRESS_INTERVAL', .02, create=True), patch.object(installer, 'open_url', side_effect=connect) as net:
            installer.acquire(wheel, Path(tmp), None)
            installer.acquire(wheel, Path(tmp), None)
            self.assertEqual(net.call_count, 1)
        text = out.getvalue()
        for value in ('download torch', '123/123', '100.0%', 'verify cache torch', 'MiB/s', 'ETA'):
            self.assertIn(value, text)

    def test_model_read_stall_keeps_last_real_byte_count(self):
        first_block_seen = threading.Event()
        body = b'abcdefgh'
        model = LockedArtifact('loftr-checkpoint', 'rev', 'https://example.invalid/model',
                               hashlib.sha256(body).hexdigest(), len(body), 'checkpoint')
        class Output(io.StringIO):
            def write(self, text):
                if '4/8 bytes (50.0%)' in text and 'waiting' in text:
                    first_block_seen.set()
                return super().write(text)
        class Slow(io.BytesIO):
            def read1(self, size):
                if self.tell() == 4 and not first_block_seen.wait(2):
                    raise AssertionError('no heartbeat during network read')
                return self.read(4)
        with tempfile.TemporaryDirectory() as tmp, contextlib.redirect_stdout(Output()) as out, patch.object(installer, 'PROGRESS_INTERVAL', .02), patch.object(installer, 'open_url', return_value=Slow(body)):
            self.assertEqual(installer.acquire(model, Path(tmp), None).read_bytes(), body)
        self.assertIn('download loftr-checkpoint', out.getvalue())
        self.assertIn('8/8 bytes (100.0%)', out.getvalue())

    def test_only_verified_torch_hub_checkpoint_is_imported(self):
        body = b'known model'
        model = LockedArtifact('loftr-checkpoint', 'rev', 'https://huggingface.co/pinned',
                               hashlib.sha256(body).hexdigest(), len(body), 'checkpoint')
        for local, expect_network in ((body, False), (b'wrong model', True), (None, True)):
            with self.subTest(local=local), tempfile.TemporaryDirectory() as tmp, patch.dict(os.environ, USERPROFILE=tmp):
                cache = Path(tmp) / 'product'; cache.mkdir()
                src = Path(tmp) / '.cache/torch/hub/checkpoints/loftr_outdoor.ckpt'; src.parent.mkdir(parents=True)
                if local is not None: src.write_bytes(local)
                with patch.object(installer, 'open_url', return_value=io.BytesIO(body)) as net:
                    result = installer.acquire(model, cache, None)
                self.assertEqual(net.called, expect_network)
                self.assertEqual(result, cache / model.sha256)
                self.assertEqual(result.read_bytes(), body)
                self.assertEqual(src.read_bytes() if src.exists() else None, local)
                if local is not None: self.assertFalse(src.samefile(result))

    def test_rejects_linked_hub_checkpoint_even_with_right_digest(self):
        body = b'good'; model = LockedArtifact('loftr-checkpoint','rev','https://example.invalid/model', hashlib.sha256(body).hexdigest(), len(body), 'checkpoint')
        with tempfile.TemporaryDirectory() as tmp, patch.dict(os.environ, USERPROFILE=tmp):
            src = Path(tmp) / installer.HUB_CHECKPOINT; src.parent.mkdir(parents=True)
            other = Path(tmp) / 'real'; other.write_bytes(body); os.link(other, src)
            with patch.object(installer, 'open_url', side_effect=OSError('offline')) as net, self.assertRaises(OSError):
                installer.acquire(model, Path(tmp), None)
            net.assert_called_once_with(model.url, 'checkpoint')
            self.assertFalse((Path(tmp) / model.sha256).exists())
            self.assertEqual(other.read_bytes(), body)

    def test_model_changed_after_source_check_never_promoted(self):
        body = b'good'; model = LockedArtifact('loftr-checkpoint','rev','https://example.invalid/model', hashlib.sha256(body).hexdigest(), len(body), 'checkpoint')
        with tempfile.TemporaryDirectory() as tmp, patch.dict(os.environ, USERPROFILE=tmp):
            src = Path(tmp) / installer.HUB_CHECKPOINT; src.parent.mkdir(parents=True); src.write_bytes(body)
            original_verify = installer.verify
            def verify_then_replace(path, *args):
                original_verify(path, *args)
                if path == src: src.write_bytes(b'evil')
            with patch.object(installer, 'verify', side_effect=verify_then_replace), patch.object(installer, 'open_url', side_effect=OSError('offline')), self.assertRaises(OSError):
                installer.acquire(model, Path(tmp), None)
            self.assertFalse((Path(tmp) / model.sha256).exists())
            self.assertEqual(src.read_bytes(), b'evil')

    def test_model_error_names_source_cache_path_and_digest(self):
        model = next(r for r in load_lock(ROOT / CPU) if r.source == 'checkpoint')
        with tempfile.TemporaryDirectory() as tmp, patch.dict(os.environ, USERPROFILE=tmp), patch.object(installer, 'open_url', side_effect=OSError('connection refused')):
            with self.assertRaises(OSError) as failure:
                installer.acquire(model, Path(tmp), None)
            for word in ('Hugging Face', 'loftr_outdoor.ckpt', model.sha256, 'connection refused'):
                self.assertIn(word, str(failure.exception))
            self.assertFalse((Path(tmp) / model.sha256).exists())

    def test_extract_reports_actual_uncompressed_bytes(self):
        with tempfile.TemporaryDirectory() as tmp:
            build = Path(tmp); wheel = build / 'sample-1-py3-none-any.whl'
            record = 'sample-1.dist-info/RECORD'; meta = 'sample-1.dist-info/METADATA'
            metadata = 'Name: sample\nVersion: 1\n'; body = b'x' * 515000
            with ZipFile(wheel, 'w') as archive:
                archive.writestr('sample/data', body); archive.writestr(meta, metadata)
                archive.writestr(record, f'sample/data,,\n{meta},,\n{record},,\n')
            item = LockedArtifact('sample','1',wheel.as_uri(),'a'*64, wheel.stat().st_size)
            with contextlib.redirect_stdout(io.StringIO()) as out:
                installer.install_wheel(wheel, item, build)
            size = len(body) + len(metadata)
            self.assertIn('extract sample', out.getvalue())
            self.assertIn(f'{size}/{size}', out.getvalue())
