"""Offline LoFTR runtime selection; no ML packages required for unit tests."""
import hashlib
import json
import os
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest
from unittest.mock import patch

import loftr_startup as startup

RELEASE = Path(__file__).resolve().parents[1]
V021 = '00aca214ba886c4d505606f23e168cf2f0e7d9c3222446185f2cd99966408828'


class ProbeTests(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.local = Path(tmp.name)
        self.root = self.local / startup.ROOT
        self.build = self.root / 'builds' / 'legacy'
        (self.build / 'Lib/site-packages').mkdir(parents=True)
        (self.build / 'pythonw.exe').touch()
        self.weights = self.build / 'models/loftr_outdoor.ckpt'
        self.weights.parent.mkdir()
        self.weights.write_bytes(b'good model')
        self.lock = self.local / 'requirements-loftr-win.txt'
        self.lock.write_bytes(b'new profile')
        self.active = self.root / 'active.json'
        self.active.write_text(json.dumps(dict(format=1,build='legacy',lock_sha256=V021)))
        self.exe = self.local / 'trusted/Scripts/python.exe'
        self.exe.parent.mkdir(parents=True)
        self.exe.touch()
        (self.exe.parents[1] / 'Lib/site-packages').mkdir(parents=True)
        self.addCleanup(patch.stopall)
        patch.object(startup, 'CHECKPOINT_SHA256', hashlib.sha256(b'good model').hexdigest()).start()
        patch.dict(os.environ, LOCALAPPDATA=str(self.local)).start()

    def test_legacy_digest_independent_of_new_profile(self):
        self.assertEqual(startup.load_installed_runtime(self.root, self.lock).checkpoint, self.weights)

    def test_cpu_lock_accepted_independent_of_default_cuda_lock(self):
        cpu = self.lock.with_name('requirements-loftr-cpu-win.txt'); cpu.write_bytes(b'CPU profile')
        self.active.write_text(json.dumps(dict(format=1,build='legacy',lock_sha256=hashlib.sha256(cpu.read_bytes()).hexdigest())))
        self.assertEqual(startup.load_installed_runtime(self.root, self.lock).checkpoint, self.weights)

    def test_installed_cpu_profile_probes_cpu_once_and_opens_planner_without_switch_prompt(self):
        cpu = self.lock.with_name('requirements-loftr-cpu-win.txt')
        cpu.write_bytes((RELEASE / cpu.name).read_bytes())
        self.active.write_text(json.dumps(dict(format=1, build='legacy', lock_sha256=hashlib.sha256(cpu.read_bytes()).hexdigest())))
        runtime = startup.load_installed_runtime(self.root, self.lock)
        visits = []
        def run(cmd, *, env, **kwargs):
            visits.append((Path(cmd[-1]).name, env['AZUR_LOFTR_DEVICE']))
            return subprocess.CompletedProcess(cmd, 0, stderr=b'')
        with patch.dict(os.environ, AZUR_LOFTR_DEVICE='cuda'):
            startup.launch(runtime, RELEASE/'app.py', lambda _: self.fail('unexpected CPU switch prompt'), run=run)
        self.assertEqual(visits, [('loftr_preflight.py', 'cpu'), ('app.py', 'cpu')])

    def test_registered_path_requires_trust_receipt_and_verified_local_copy(self):
        runtime = startup.external_candidate(self.root, self.exe, self.lock)
        self.assertEqual(runtime.checkpoint, self.weights)
        startup.register_external(runtime)
        self.weights.write_bytes(b'changed original')
        found = startup.load_installed_runtime(self.root, self.lock)
        self.assertTrue(found.external)
        self.assertEqual(found.python, self.exe)
        self.assertEqual(found.site_packages, self.exe.parents[1] / 'Lib/site-packages')
        self.assertEqual(found.checkpoint.read_bytes(), b'good model')
        self.exe.write_bytes(b'interpreter was replaced')
        with self.assertRaises(RuntimeError): startup.load_installed_runtime(self.root, self.lock)

    def test_forged_external_pointer_alone_cannot_launch(self):
        self.active.write_text(json.dumps(dict(format=2,python=str(self.exe))))
        with self.assertRaises(RuntimeError): startup.load_installed_runtime(self.root, self.lock)

    def test_invalid_weight_preserves_active_and_installs_nothing(self):
        before = self.active.read_bytes()
        self.weights.write_bytes(b'wrong')
        with self.assertRaises((RuntimeError, ValueError)):
            startup.external_candidate(self.root, self.exe, self.lock, self.weights)
        self.assertEqual(before, self.active.read_bytes())
        self.assertFalse((self.root/'models').exists())

    def test_probe_cli_refuses_other_users_root_even_when_candidate_supplied(self):
        p = subprocess.run([sys.executable, '-I','-S','-B',str(RELEASE/'tools/loftr_env_probe.py'),
                            '--mode','register','--root',str(self.local/'wrong'),'--weights',str(self.weights)],
                           capture_output=True)
        self.assertEqual(p.returncode, 1)
        self.assertFalse((self.local/'wrong').exists())

    def test_child_uses_trusted_script_before_selected_packages_and_disables_pth(self):
        run = self.local/'preflight.py'
        run.write_text('import json, sys; print(json.dumps(sys.path))')
        site = self.exe.parents[1]/'Lib/site-packages'
        (site/'ignored.pth').write_text(str(self.local/'untrusted'))
        p = subprocess.run([sys.executable,'-I','-S','-B','-c',startup._CHILD,str(run)],
                           env={**os.environ, 'AZUR_LOFTR_EXTERNAL_SITE':str(site)}, capture_output=True, check=True)
        paths = json.loads(p.stdout)
        self.assertIn(str(site),paths)
        self.assertLess(paths.index(str(run.parent)),paths.index(str(site)))
        self.assertNotIn(str(self.local/'untrusted'),paths)


class OptInRealProbeTests(unittest.TestCase):
    """Opt in with explicit QA paths; never discover environments or use live user data."""

    @unittest.skipUnless(os.getenv('LOFTR_QA_V021_LOCALAPPDATA'), 'requires explicit v0.2.1 QA runtime')
    def test_real_legacy_runtime_performs_offline_inference_without_reactivation(self):
        local = Path(os.environ['LOFTR_QA_V021_LOCALAPPDATA'])
        root = local / startup.ROOT
        before = (root/'active.json').read_bytes()
        self.assertEqual(json.loads(before)['lock_sha256'], V021)
        runtime = startup.load_installed_runtime(root, RELEASE/'requirements-loftr-win.txt')
        result = subprocess.run([runtime.python.with_name('python.exe'), '-I','-S','-B','-X','utf8',
                                 RELEASE/'tools/loftr_env_probe.py','--mode','active','--root',root],
                                env={**os.environ,'LOCALAPPDATA':str(local)}, capture_output=True, timeout=390)
        self.assertIn(result.returncode,(0,10),result.stderr)
        self.assertIn(b'LoFTR offline inference OK:',result.stdout)
        self.assertEqual((root/'active.json').read_bytes(),before)

    @unittest.skipUnless(os.getenv('LOFTR_QA_TRUSTED_PYTHON') and os.getenv('LOFTR_QA_MODEL'),
                         'requires explicitly trusted QA interpreter and model')
    def test_real_external_probe_does_not_create_an_activation(self):
        with tempfile.TemporaryDirectory() as local:
            root = Path(local)/startup.ROOT
            result = subprocess.run([os.environ['LOFTR_QA_TRUSTED_PYTHON'],'-I','-S','-B','-X','utf8',
                                     RELEASE/'tools/loftr_env_probe.py','--mode','external','--root',root,
                                     '--weights',os.environ['LOFTR_QA_MODEL']],
                                    env={**os.environ,'LOCALAPPDATA':local}, capture_output=True, timeout=390)
            self.assertIn(result.returncode,(0,10),result.stderr)
            self.assertIn(b'LoFTR offline inference OK:',result.stdout)
            self.assertFalse(root.exists())
