"""Mirror speed test, official-consent gate and proxy policy for the installer.

Only in-memory fakes represent the network; no test downloads a locked artifact.
"""
import contextlib
import hashlib
import io
import os
import tempfile
import threading
import time
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch
from urllib.parse import urlsplit

from tools import powershell_installer as inst
from tools.loftr_requirements_lock import LockedArtifact, load_lock

ROOT = Path(__file__).resolve().parents[1]
BODY = b'pinned payload'
SHA = hashlib.sha256(BODY).hexdigest()
NUMPY = 'https://files.pythonhosted.org/packages/aa/bb/cc/numpy-2.2.6-cp312-cp312-win_amd64.whl'
TORCH = 'https://download-r2.pytorch.org/whl/cpu/torch-2.13.0%2Bcpu-cp312-cp312-win_amd64.whl'
# The measured CUDA 12.6 artifact (official lock URL, size 2,594,590,371) and the
# two mainland mirrors that were observed serving the same filename.
CUDA_TORCH = ('https://download-r2.pytorch.org/whl/cu126/'
              'torch-2.13.0%2Bcu126-cp312-cp312-win_amd64.whl')
ALIYUN_TORCH = ('https://mirrors.aliyun.com/pytorch-wheels/cu126/'
                'torch-2.13.0%2Bcu126-cp312-cp312-win_amd64.whl')
SJTU_TORCH = ('https://mirror.sjtu.edu.cn/pytorch-wheels/cu126/'
              'torch-2.13.0%2Bcu126-cp312-cp312-win_amd64.whl')
SJTU_CDN = ('https://s3.jcloud.sjtu.edu.cn/pytorch-wheels/cu126/'
            'torch-2.13.0%2Bcu126-cp312-cp312-win_amd64.whl')
PROXY = 'http://127.0.0.1:7890'
CUDA_PROXY = {'http': PROXY, 'https': PROXY}


def artifact(source='pypi', name='numpy', version='2.2.6', url=NUMPY):
    return LockedArtifact(name, version, url, SHA, len(BODY), source)


def cuda_artifact():
    return artifact('torch', 'torch', '2.13.0+cu126', CUDA_TORCH)


class TrustedMirrorListTests(unittest.TestCase):
    def test_trusted_lists_are_https_without_credentials(self):
        for group in (inst.TRUSTED_PYPI_MIRRORS, inst.TRUSTED_MODEL_MIRRORS):
            self.assertTrue(group)
            for name, url in group:
                with self.subTest(name=name, url=url):
                    self.assertTrue(name)
                    self.assertTrue(url.startswith('https://'), url)
                    self.assertNotIn('@', url)
                    self.assertNotIn('?', url)
                    self.assertNotIn('#', url)

    def test_pypi_entries_are_validated_simple_index_roots(self):
        for _, url in inst.TRUSTED_PYPI_MIRRORS:
            with self.subTest(url=url):
                self.assertTrue(inst.validate_mirror(url).endswith('/'))

    def test_official_sources_are_not_mirror_candidates(self):
        trusted = [url for _, url in inst.TRUSTED_PYPI_MIRRORS + inst.TRUSTED_MODEL_MIRRORS]
        self.assertNotIn(inst.OFFICIAL_MODEL, trusted)
        self.assertNotIn('https://pypi.org/simple', trusted)
        self.assertNotIn('pytorch', ' '.join(trusted))


class ProxyPolicyTests(unittest.TestCase):
    def test_proxy_comes_only_from_the_process_environment(self):
        with patch.dict(os.environ, {'HTTPS_PROXY': 'http://127.0.0.1:7890'}, clear=True):
            self.assertEqual(inst.proxy_settings(),
                             {'http': 'http://127.0.0.1:7890', 'https': 'http://127.0.0.1:7890'})
        with patch.dict(os.environ, {'http_proxy': 'http://127.0.0.1:7891'}, clear=True):
            self.assertEqual(inst.proxy_settings(),
                             {'http': 'http://127.0.0.1:7891', 'https': 'http://127.0.0.1:7891'})
        with patch.dict(os.environ, {}, clear=True):
            self.assertEqual(inst.proxy_settings(), {})

    def test_direct_mode_builds_an_opener_that_ignores_system_proxies(self):
        with patch.dict(os.environ, {}, clear=True), patch.object(inst, 'build_opener') as build:
            inst.build_installer_opener()
            proxy = build.call_args.args[0]
        # An empty mapping means "never use a proxy", not "use the Windows default".
        self.assertIsInstance(proxy, inst.ProxyHandler)
        self.assertEqual(proxy.proxies, {})

    def test_all_proxy_is_an_accepted_fallback(self):
        with patch.dict(os.environ, {'ALL_PROXY': 'http://127.0.0.1:7890'}, clear=True):
            self.assertEqual(inst.proxy_settings(),
                             {'http': 'http://127.0.0.1:7890', 'https': 'http://127.0.0.1:7890'})

    def test_proxy_scheme_must_be_supported_by_both_stages(self):
        # Windows PowerShell 5.1 cannot negotiate TLS with the proxy itself, so an
        # https:// proxy would look fine here and fail during the real download.
        with patch.dict(os.environ, {'HTTPS_PROXY': 'https://127.0.0.1:7890'}, clear=True):
            with self.assertRaises(ValueError):
                inst.proxy_settings()
        with patch.dict(os.environ, {'HTTPS_PROXY': 'socks5://127.0.0.1:7890'}, clear=True):
            with self.assertRaises(ValueError):
                inst.proxy_settings()
        with patch.dict(os.environ, {'HTTPS_PROXY': 'http://user:pass@127.0.0.1:7890'}, clear=True):
            with self.assertRaises(ValueError):
                inst.proxy_settings()


class MirrorOrderingTests(unittest.TestCase):
    def setUp(self):
        inst.clear_mirror_cache()

    def test_probe_uses_the_download_redirect_policy(self):
        """A probe must measure a route the download would accept, and drop others."""
        guard = inst.redirect_guard('https://m.example/pkg.whl', 'pypi')
        self.assertIsInstance(guard, inst.HTTPRedirectHandler)
        with self.assertRaises(ValueError):
            guard.redirect_request(None, None, 302, 'Found', {}, 'http://plain.example/pkg.whl')
        with self.assertRaises(ValueError):
            guard.redirect_request(None, None, 302, 'Found', {}, 'https://other.example/pkg.whl')

    def test_probe_stops_at_its_deadline_instead_of_trickling(self):
        class Trickle:
            def __enter__(self):
                return self

            def __exit__(self, *exc):
                return False

            def read(self, size):
                time.sleep(0.02)
                return b'\x00'

        class Opener:
            def open(self, request, timeout=None):
                return Trickle()

        with patch.object(inst, 'build_installer_opener', return_value=Opener()):
            started = time.monotonic()
            speed = inst.probe_speed('https://m.example/pkg.whl', timeout=0.05)
            elapsed = time.monotonic() - started
        self.assertLess(elapsed, 0.5, 'a trickling endpoint must not stretch the probe')
        self.assertGreater(speed, 0)

    def test_failed_probe_returns_zero_without_raising(self):
        class Failing:
            def open(self, request, timeout=None):
                raise OSError('backend down')

        with patch.object(inst, 'build_installer_opener', return_value=Failing()):
            self.assertEqual(inst.probe_speed('https://m.example/pkg.whl'), 0.0)

    def test_order_is_fastest_first_with_bounded_concurrency(self):
        active = peak = 0
        lock = threading.Lock()

        def probe(url):
            nonlocal active, peak
            with lock:
                active += 1
                peak = max(peak, active)
            time.sleep(0.02)
            with lock:
                active -= 1
            return {'https://a/': 1.0, 'https://b/': 3.0, 'https://c/': 2.0,
                    'https://d/': 0.0}[url]

        candidates = [(name, url, url) for name, url in
                      (('A', 'https://a/'), ('B', 'https://b/'), ('C', 'https://c/'), ('D', 'https://d/'))]
        order = inst.order_mirrors(candidates, probe=probe)
        # A mirror whose sample failed still sorts last rather than disappearing.
        self.assertEqual([name for name, _ in order], ['B', 'C', 'A', 'D'])
        self.assertLessEqual(peak, inst.PROBE_WORKERS)

    def test_failed_probes_stay_as_fallback_candidates(self):
        # A slow or failed sample is not proof the mirror cannot serve the file.
        order = inst.order_mirrors(
            [('Slow', 'https://slow/', 'https://slow/'), ('Fast', 'https://fast/', 'https://fast/'),
             ('ProbeFail', 'https://fail/', 'https://fail/')],
            probe=lambda url: {'https://fast/': 5.0, 'https://slow/': 1.0}.get(url, 0.0))
        self.assertEqual([name for name, _ in order], ['Fast', 'Slow', 'ProbeFail'])

    def test_an_empty_ordering_is_not_cached_for_other_artifacts(self):
        calls = []

        def resolver(base, item):
            calls.append((base, item.name))
            if item.name == 'numpy':
                raise ValueError('Mirror index does not list the pinned wheel')
            return base + '/pkg-2.2.6-cp312-cp312-win_amd64.whl'

        mirrors = (('Good', 'https://good.example/simple'),)
        with patch.object(inst, 'TRUSTED_PYPI_MIRRORS', mirrors):
            first = inst.mirror_order('pypi', sample=artifact(), resolver=resolver, probe=lambda url: 1.0)
            second = inst.mirror_order('pypi', sample=artifact(name='python-dateutil'),
                                       resolver=resolver, probe=lambda url: 1.0)
        self.assertEqual(first, [])
        self.assertEqual(second, [('Good', 'https://good.example/simple')])
        self.assertEqual(len(calls), 2)

    def test_pypi_order_only_keeps_mirrors_listing_the_same_locked_file(self):
        calls = []

        def resolver(base, item):
            calls.append(base)
            if 'missing' in base:
                raise ValueError('Mirror index does not list the pinned wheel')
            return base + '/numpy-2.2.6-cp312-cp312-win_amd64.whl'

        mirrors = (('Good', 'https://good.example/simple'),
                   ('Missing', 'https://missing.example/simple'))
        with patch.object(inst, 'TRUSTED_PYPI_MIRRORS', mirrors):
            order = inst.mirror_order('pypi', sample=artifact(), resolver=resolver,
                                      probe=lambda url: 5.0 if 'good' in url else 0.0)
        self.assertEqual(order, [('Good', 'https://good.example/simple')])
        self.assertEqual(len(calls), 2)


class OfficialGateTests(unittest.TestCase):
    def test_gate_asks_once_per_source_and_declines_on_eof(self):
        asked = []

        def answer(prompt):
            asked.append(prompt)
            return 'yes'

        gate = inst.OfficialGate(ask=answer)
        self.assertTrue(gate('torch'))
        self.assertTrue(gate('torch'))
        self.assertEqual(len(asked), 1)
        self.assertIn('PyTorch', asked[0])

        self.assertFalse(inst.OfficialGate(ask=lambda prompt: '')('pypi'))
        self.assertFalse(inst.OfficialGate(ask=lambda prompt: (_ for _ in ()).throw(EOFError()))('checkpoint'))


class TorchMirrorCandidateTests(unittest.TestCase):
    def test_only_the_measured_cuda_wheel_mirrors_are_candidates(self):
        candidates = inst.torch_mirrors(cuda_artifact())
        self.assertEqual(candidates, (('Aliyun', ALIYUN_TORCH), ('SJTU', SJTU_TORCH)))
        self.assertEqual({urlsplit(url).hostname for _, url in candidates},
                         {'mirrors.aliyun.com', 'mirror.sjtu.edu.cn'})
        # Only the verified CUDA 12.6 line is offered; no generic origin was added.
        self.assertEqual(set(inst.TORCH_MIRRORS), {'cu126'})

    def test_unverified_cpu_and_other_cuda_lines_have_no_candidate(self):
        cpu = artifact('torch', 'torch', '2.13.0+cpu', TORCH)
        self.assertEqual(inst.torch_mirrors(cpu), ())
        other = artifact('torch', 'torch', '2.13.0+cu121',
                         'https://download-r2.pytorch.org/whl/cu121/'
                         'torch-2.13.0%2Bcu121-cp312-cp312-win_amd64.whl')
        self.assertEqual(inst.torch_mirrors(other), ())

    def test_forged_or_remapped_torch_urls_never_produce_a_mirror(self):
        forged = artifact('torch', 'torch', '2.13.0+cu126',
                          'https://evil.example/whl/cu126/'
                          'torch-2.13.0%2Bcu126-cp312-cp312-win_amd64.whl')
        self.assertEqual(inst.torch_mirrors(forged), ())
        other_file = artifact('torch', 'torch', '2.13.0+cu126',
                              'https://download-r2.pytorch.org/whl/cu126/other.whl')
        self.assertEqual(inst.torch_mirrors(other_file), ())

    def test_candidates_never_change_the_locked_official_artifact(self):
        cuda = next(item for item in load_lock(ROOT / 'requirements-loftr-win.txt')
                    if item.source == 'torch')
        before = (cuda.url, cuda.size, cuda.sha256)
        self.assertTrue(inst.torch_mirrors(cuda))
        self.assertEqual((cuda.url, cuda.size, cuda.sha256), before)
        self.assertEqual(cuda.url, CUDA_TORCH)
        self.assertEqual(cuda.size, 2594590371)
        self.assertEqual(len(cuda.sha256), 64)
        self.assertNotEqual(cuda.url, ALIYUN_TORCH)


class DirectRouteTests(unittest.TestCase):
    def test_known_mainland_mirrors_bypass_a_selected_proxy(self):
        with patch.dict(os.environ, {'HTTPS_PROXY': PROXY}, clear=True), \
                patch.object(inst, 'build_opener') as build:
            for url in (ALIYUN_TORCH, SJTU_TORCH, SJTU_CDN):
                with self.subTest(url=url):
                    inst.build_installer_opener(url=url)
                    proxy = build.call_args.args[0]
                    self.assertIsInstance(proxy, inst.ProxyHandler)
                    self.assertEqual(proxy.proxies, {})

    def test_overseas_origins_follow_the_proxy_choice(self):
        for env, expected in (({'HTTPS_PROXY': PROXY}, CUDA_PROXY), ({}, {})):
            with self.subTest(env=env), patch.dict(os.environ, env, clear=True), \
                    patch.object(inst, 'build_opener') as build:
                inst.build_installer_opener(url=CUDA_TORCH)
                self.assertEqual(build.call_args.args[0].proxies, expected)

    def test_an_unmeasured_mirror_is_not_assumed_to_be_mainland(self):
        with patch.dict(os.environ, {'HTTPS_PROXY': PROXY}, clear=True), \
                patch.object(inst, 'build_opener') as build:
            inst.build_installer_opener(url='https://mirror.example/simple/')
            self.assertEqual(build.call_args.args[0].proxies, CUDA_PROXY)

    def test_probe_and_download_apply_their_target_route(self):
        probed = SimpleNamespace(status=200, geturl=lambda: ALIYUN_TORCH, read=lambda count: b'',
                                 fp=SimpleNamespace(raw=SimpleNamespace(
                                     _sock=SimpleNamespace(settimeout=lambda timeout: None))))
        opener = SimpleNamespace(
            open=lambda request, timeout=None: contextlib.nullcontext(probed))
        with patch.object(inst, 'build_installer_opener', return_value=opener) as build:
            inst.probe_speed(ALIYUN_TORCH)
        self.assertEqual(build.call_args.kwargs.get('url'), ALIYUN_TORCH)

        response = SimpleNamespace(status=200, geturl=lambda: CUDA_TORCH,
                                   fp=SimpleNamespace(raw=SimpleNamespace(
                                       _sock=SimpleNamespace(settimeout=lambda timeout: None))))
        opener = SimpleNamespace(open=lambda request, timeout=None: response)
        with patch.object(inst, 'build_installer_opener', return_value=opener) as build:
            self.assertEqual(inst.open_url(CUDA_TORCH, 'torch'), response)
        self.assertEqual(build.call_args.kwargs.get('url'), CUDA_TORCH)


class TorchRedirectTests(unittest.TestCase):
    def test_sjtu_may_hop_only_to_its_measured_cdn(self):
        self.assertEqual(inst.validate_redirect(SJTU_TORCH, SJTU_CDN, 'torch'), SJTU_CDN)
        for bad in ('https://s3.jcloud.sjtu.edu.cn.evil.example/x.whl',
                    'https://evil.example/x.whl',
                    'https://mirror.sjtu.edu.cn.evil.example/x.whl',
                    'http://s3.jcloud.sjtu.edu.cn/x.whl'):
            with self.subTest(bad=bad), self.assertRaises(ValueError):
                inst.validate_redirect(SJTU_TORCH, bad, 'torch')

    def test_aliyun_must_not_hop_off_its_origin(self):
        self.assertTrue(inst.validate_redirect(ALIYUN_TORCH, ALIYUN_TORCH, 'torch'))
        for bad in (SJTU_CDN, 'https://mirrors.aliyun.com.evil.example/x.whl'):
            with self.subTest(bad=bad), self.assertRaises(ValueError):
                inst.validate_redirect(ALIYUN_TORCH, bad, 'torch')

    def test_official_torch_must_not_hop_to_a_mirror(self):
        self.assertTrue(inst.validate_redirect(CUDA_TORCH, CUDA_TORCH, 'torch'))
        with self.assertRaises(ValueError):
            inst.validate_redirect(CUDA_TORCH, ALIYUN_TORCH, 'torch')

    def test_torch_hop_rule_does_not_widen_other_sources(self):
        for source in ('pypi', 'checkpoint'):
            with self.subTest(source=source), self.assertRaises(ValueError):
                inst.validate_redirect(SJTU_TORCH, SJTU_CDN, source)
        # The pre-existing Hugging Face policy is unchanged.
        self.assertTrue(inst.validate_redirect('https://huggingface.co/a',
                                               'https://cdn-lfs.huggingface.co/b', 'checkpoint'))


class TorchOrderingTests(unittest.TestCase):
    def setUp(self):
        inst.clear_mirror_cache()

    def test_ordering_probes_the_exact_mirrored_file_with_the_torch_policy(self):
        with patch.object(inst, 'probe_speed', return_value=1000.0) as probe:
            # Measuring is opt-in: the default Torch path keeps the reviewed preset
            # order so planning never touches the network before a download.
            order = inst.mirror_order('torch', sample=cuda_artifact(), probe=inst.probe_speed)
        self.assertEqual([name for name, _ in order], ['Aliyun', 'SJTU'])
        self.assertEqual({url for _, url in order}, {ALIYUN_TORCH, SJTU_TORCH})
        probed = {call.args[0] for call in probe.call_args_list}
        self.assertEqual(probed, {ALIYUN_TORCH, SJTU_TORCH})
        self.assertTrue(all(call.kwargs.get('source') == 'torch'
                            for call in probe.call_args_list))


class AutoAcquireTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.root = Path(self.tmp.name)
        inst.clear_mirror_cache()

    def cache(self, name='cache'):
        path = self.root / name
        path.mkdir()
        return path

    def test_pytorch_has_no_mirror_so_official_source_is_asked_first(self):
        item = artifact('torch', 'torch', '2.13.0+cpu', TORCH)
        asked = []
        gate = inst.OfficialGate(ask=lambda prompt: asked.append(prompt) or 'y')
        with patch.object(inst, 'open_url', return_value=io.BytesIO(BODY)) as net:
            out = inst.acquire(item, self.cache(), None, mirror_mode='auto', official_gate=gate)
        self.assertEqual(out.read_bytes(), BODY)
        self.assertEqual(net.call_args.args[0], item.url)
        self.assertEqual(len(asked), 1)
        self.assertIn('PyTorch', asked[0])

    def test_pytorch_declined_authorization_never_touches_the_network(self):
        item = artifact('torch', 'torch', '2.13.0+cpu', TORCH)
        with patch.object(inst, 'open_url', side_effect=AssertionError('must not download')):
            with self.assertRaises(inst.InstallCancelled):
                inst.acquire(item, self.cache(), None, mirror_mode='auto',
                             official_gate=inst.OfficialGate(ask=lambda prompt: ''))

    def test_cuda_torch_uses_the_verified_mirror_before_asking_for_official(self):
        item = cuda_artifact()
        asked = []

        def opener(url, source):
            self.assertEqual(source, 'torch')
            self.assertEqual(url, ALIYUN_TORCH)
            return io.BytesIO(BODY)

        with patch.object(inst, 'open_url', side_effect=opener) as net:
            out = inst.acquire(item, self.cache(), None, mirror_mode='auto',
                               official_gate=inst.OfficialGate(ask=lambda prompt: asked.append(prompt) or 'y'))
        self.assertEqual(out.read_bytes(), BODY)
        self.assertEqual(asked, [], 'a working mirror must not prompt for the official source')
        self.assertEqual(net.call_count, 1)

    def test_cuda_torch_mirror_bytes_that_fail_the_lock_move_to_the_next_mirror(self):
        item = cuda_artifact()
        bodies = {ALIYUN_TORCH: io.BytesIO(b'evil'), SJTU_TORCH: io.BytesIO(BODY)}

        with patch.object(inst, 'open_url', side_effect=lambda url, source: bodies[url]) as net:
            out = inst.acquire(item, self.cache(), None, mirror_mode='auto',
                               official_gate=inst.OfficialGate(
                                   ask=lambda prompt: self.fail('unexpected official prompt')))
        self.assertEqual(out.read_bytes(), BODY)
        self.assertEqual([call.args[0] for call in net.call_args_list], [ALIYUN_TORCH, SJTU_TORCH])

    def test_cuda_torch_asks_official_only_after_every_mirror_is_exhausted(self):
        item = cuda_artifact()

        def fail(url, source):
            raise OSError('mirror down')

        with patch.object(inst, 'open_url', side_effect=fail):
            with self.assertRaises(inst.InstallCancelled) as declined:
                inst.acquire(item, self.cache(), None, mirror_mode='auto',
                             official_gate=inst.OfficialGate(ask=lambda prompt: ''))
        self.assertIn('PyTorch', str(declined.exception))

        asked = []

        def opener(url, source):
            asked.append((url, source))
            if url == CUDA_TORCH:
                return io.BytesIO(BODY)
            # Mirrors are genuinely unusable here; only the official source works.
            raise OSError('mirror down')

        with patch.object(inst, 'open_url', side_effect=opener):
            out = inst.acquire(item, self.cache('authorized'), None, mirror_mode='auto',
                               official_gate=inst.OfficialGate(ask=lambda prompt: asked.append(prompt) or 'y'))
        self.assertEqual(out.read_bytes(), BODY)
        # Both mirrors were attempted before the single official prompt and download.
        self.assertEqual([row[0] for row in asked if isinstance(row, tuple)],
                         [ALIYUN_TORCH, SJTU_TORCH, CUDA_TORCH])
        self.assertEqual(len([row for row in asked if isinstance(row, str)]), 1)

    def test_cuda_torch_in_official_mode_never_reaches_a_mirror(self):
        item = cuda_artifact()
        with patch.object(inst, 'mirror_order', side_effect=AssertionError('mirrors are off')), \
                patch.object(inst, 'open_url', return_value=io.BytesIO(BODY)) as net:
            out = inst.acquire(item, self.cache(), None, mirror_mode='official')
        self.assertEqual(out.read_bytes(), BODY)
        self.assertEqual(net.call_args.args[0], CUDA_TORCH)

    def test_cuda_torch_verified_cache_needs_no_mirror_probe(self):
        item = cuda_artifact()
        cache = self.cache()
        (cache / item.sha256).write_bytes(BODY)
        with patch.object(inst, 'mirror_order', side_effect=AssertionError('no probe on a cache hit')), \
                patch.object(inst, 'open_url', side_effect=AssertionError('must not download')):
            self.assertEqual(inst.acquire(item, cache, None, mirror_mode='auto').read_bytes(), BODY)

    def test_pypi_auto_skips_a_mirror_missing_the_locked_wheel(self):
        item = artifact()
        gate = inst.OfficialGate(ask=lambda prompt: self.fail('unexpected official prompt'))

        def resolver(base, artifact):
            if 'm1' in base:
                raise ValueError('Mirror index does not list the pinned wheel')
            return 'https://m2.example/numpy-2.2.6-cp312-cp312-win_amd64.whl'

        with patch.object(inst, 'mirror_order',
                          return_value=[('M1', 'https://m1.example/simple'),
                                        ('M2', 'https://m2.example/simple')]), \
                patch.object(inst, 'resolve_mirror_wheel', side_effect=resolver), \
                patch.object(inst, 'open_url', return_value=io.BytesIO(BODY)) as net:
            out = inst.acquire(item, self.cache(), None, mirror_mode='auto', official_gate=gate)
        self.assertEqual(out.read_bytes(), BODY)
        self.assertEqual(net.call_args.args[0], 'https://m2.example/numpy-2.2.6-cp312-cp312-win_amd64.whl')

    def test_pypi_exhaustion_requires_official_authorization(self):
        item = artifact()
        with patch.object(inst, 'mirror_order', return_value=[('M1', 'https://m1.example/simple')]), \
                patch.object(inst, 'resolve_mirror_wheel', side_effect=ValueError('missing')), \
                patch.object(inst, 'open_url', side_effect=AssertionError('must not download')):
            with self.assertRaises(inst.InstallCancelled):
                inst.acquire(item, self.cache(), None, mirror_mode='auto',
                             official_gate=inst.OfficialGate(ask=lambda prompt: ''))
        with patch.object(inst, 'mirror_order', return_value=[]), \
                patch.object(inst, 'open_url', return_value=io.BytesIO(BODY)) as net:
            out = inst.acquire(item, self.cache('authorized'), None, mirror_mode='auto',
                               official_gate=inst.OfficialGate(ask=lambda prompt: 'y'))
        self.assertEqual(out.read_bytes(), BODY)
        self.assertEqual(net.call_args.args[0], item.url)

    def test_pypi_mirror_bytes_that_fail_the_lock_move_to_the_next_mirror(self):
        item = artifact()
        bodies = {'m1': io.BytesIO(b'evil'), 'm2': io.BytesIO(BODY)}

        def opener(url, source):
            return bodies['m1' if 'm1' in url else 'm2']

        with patch.object(inst, 'mirror_order',
                          return_value=[('M1', 'https://m1.example/simple'),
                                        ('M2', 'https://m2.example/simple')]), \
                patch.object(inst, 'resolve_mirror_wheel',
                             side_effect=lambda base, item: base + '/numpy-2.2.6-cp312-cp312-win_amd64.whl'), \
                patch.object(inst, 'open_url', side_effect=opener):
            out = inst.acquire(item, self.cache(), None, mirror_mode='auto',
                               official_gate=inst.OfficialGate(
                                   ask=lambda prompt: self.fail('unexpected official prompt')))
        self.assertEqual(out.read_bytes(), BODY)

    def test_checkpoint_mirror_bytes_that_fail_the_lock_move_to_the_next_mirror(self):
        item = artifact('checkpoint', 'loftr-checkpoint', 'rev', inst.OFFICIAL_MODEL)
        bodies = {'hf': io.BytesIO(b'evil'), 'cvut': io.BytesIO(BODY)}

        def opener(url, source):
            return bodies['hf' if 'huggingface' in url or 'hf-mirror' in url else 'cvut']

        with patch.dict(os.environ, {'USERPROFILE': str(self.root / 'nohome')}), \
                patch.object(inst, 'mirror_order',
                             return_value=[('HF-Mirror', inst.MIRROR_MODEL),
                                           ('CVUT', inst.CVUT_MODEL)]), \
                patch.object(inst, 'open_url', side_effect=opener):
            out = inst.acquire(item, self.cache(), None, checkpoint_source='auto',
                               official_gate=inst.OfficialGate(
                                   ask=lambda prompt: self.fail('unexpected official prompt')))
        self.assertEqual(out.read_bytes(), BODY)

    def test_checkpoint_auto_uses_fastest_mirror_and_asks_official_only_when_empty(self):
        item = artifact('checkpoint', 'loftr-checkpoint', 'rev', inst.OFFICIAL_MODEL)
        with patch.dict(os.environ, {'USERPROFILE': str(self.root / 'nohome')}), \
                patch.object(inst, 'mirror_order', return_value=[('CVUT', inst.CVUT_MODEL)]), \
                patch.object(inst, 'open_url', return_value=io.BytesIO(BODY)) as net:
            out = inst.acquire(item, self.cache('mirror'), None, checkpoint_source='auto',
                               official_gate=inst.OfficialGate(ask=lambda prompt: self.fail('unexpected')))
        self.assertEqual(out.read_bytes(), BODY)
        self.assertEqual(net.call_args.args[0], inst.CVUT_MODEL)

        with patch.dict(os.environ, {'USERPROFILE': str(self.root / 'nohome')}), \
                patch.object(inst, 'mirror_order', return_value=[]), \
                patch.object(inst, 'open_url', return_value=io.BytesIO(BODY)) as net:
            out = inst.acquire(item, self.cache('official'), None, checkpoint_source='auto',
                               official_gate=inst.OfficialGate(ask=lambda prompt: 'y'))
        self.assertEqual(out.read_bytes(), BODY)
        self.assertEqual(net.call_args.args[0], inst.OFFICIAL_MODEL)


if __name__ == '__main__':
    unittest.main()
