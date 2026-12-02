import hashlib
import io
import os
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch
from tools import powershell_installer as inst
from tools.loftr_requirements_lock import LockedArtifact

OFFICIAL = 'https://huggingface.co/kornia/loftr/resolve/ccc5764ce31dc3f36622379a598f7bea239e2e44/loftr_outdoor.ckpt'
MIRROR = OFFICIAL.replace('huggingface.co', 'hf-mirror.com')
BODY = b'pinned model'
MODEL = LockedArtifact('loftr-checkpoint', 'ccc5764ce31dc3f36622379a598f7bea239e2e44', OFFICIAL, hashlib.sha256(BODY).hexdigest(), len(BODY), 'checkpoint')


class CheckpointTransportTests(unittest.TestCase):
    def setUp(self):
        root = Path(self.enterContext(tempfile.TemporaryDirectory()))
        self.enterContext(patch.dict(os.environ, USERPROFILE=str(root)))
        self.cache = root / 'cache'; self.cache.mkdir()

    def test_selected_transport_only_and_verified_product_cache(self):
        for choice, url in [('hf-mirror', MIRROR), ('cvut', 'https://cmp.felk.cvut.cz/~mishkdmy/models/loftr_outdoor.ckpt'), ('official', OFFICIAL)]:
            cache = self.cache / choice; cache.mkdir()
            with patch.object(inst, 'open_url', return_value=io.BytesIO(BODY)) as net:
                out = inst.acquire(MODEL, cache, 'https://pypi.example/simple', checkpoint_source=choice)
                self.assertEqual(out.read_bytes(), BODY)
                inst.acquire(MODEL, cache, None, checkpoint_source=choice)
            self.assertEqual([c.args[0] for c in net.call_args_list], [url])

    def test_connection_drop_retries_only_model_with_consent(self):
        class Drops(io.BytesIO):
            def read1(self, n):
                if self.tell(): raise ConnectionResetError('connection lost')
                return self.read(2)
        with patch.object(inst, 'open_url', side_effect=[Drops(BODY), io.BytesIO(BODY)]) as net:
            out = inst.acquire(MODEL, self.cache, None, checkpoint_source='official-then-hf-mirror')
            self.assertEqual(out.read_bytes(), BODY)
            self.assertEqual([c.args[0] for c in net.call_args_list], [OFFICIAL, MIRROR])

    def test_independent_cvut_retry_and_offline_first(self):
        with patch.object(inst, 'open_url', side_effect=[ConnectionRefusedError(), io.BytesIO(BODY)]) as net:
            out = inst.acquire(MODEL, self.cache, None, checkpoint_source='official-then-cvut')
            self.assertEqual(out.read_bytes(), BODY)
            self.assertEqual([c.args[0] for c in net.call_args_list], [OFFICIAL, inst.CVUT_MODEL])
        cache = self.cache / 'new'; cache.mkdir()
        src = Path(os.environ['USERPROFILE']) / inst.HUB_CHECKPOINT
        src.parent.mkdir(parents=True); src.write_bytes(BODY)
        with patch.object(inst, 'open_url', side_effect=AssertionError('offline')):
            self.assertEqual(inst.acquire(MODEL, cache, None, checkpoint_source='cvut').read_bytes(), BODY)
        with self.assertRaises(ValueError):
            inst.validate_redirect(inst.CVUT_MODEL, 'https://example.org/a', 'checkpoint')

    def test_no_implicit_failover_and_never_retry_integrity_error(self):
        with patch.object(inst, 'open_url', side_effect=ConnectionRefusedError()) as net, self.assertRaises(OSError):
            inst.acquire(MODEL, self.cache, None)
        self.assertEqual(net.call_count, 1)
        with patch.object(inst, 'open_url', return_value=io.BytesIO(b'x'*len(BODY))) as net, self.assertRaises(ValueError):
            inst.acquire(MODEL, self.cache, None, checkpoint_source='official-then-hf-mirror')
        self.assertEqual(net.call_count, 1)
        self.assertFalse((self.cache / MODEL.sha256).exists())

    def test_mirror_redirect_allows_only_observed_cdn(self):
        cdn = 'https://cas-bridge.xethub.hf.co/object'
        self.assertEqual(inst.validate_redirect(MIRROR, cdn, 'checkpoint'), cdn)
        for url in ('https://cdn-lfs.huggingface.co/object', 'https://hf-mirror.com.evil.org/object', 'https://u:p@cas-bridge.xethub.hf.co/object', cdn.replace('https:', 'http:')):
            with self.subTest(url=url), self.assertRaises(ValueError):
                inst.validate_redirect(MIRROR, url, 'checkpoint')
