import hashlib
import json
import os
import runpy
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

SOURCE = Path(__file__).resolve().parents[1]
launcher = runpy.run_path(str(SOURCE / 'loftr_launcher.pyw'))


class LauncherTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.release = Path(self.tmp.name) / 'release'
        self.release.mkdir()
        self.lock = self.release / 'requirements-loftr-win.txt'
        self.lock.write_bytes(b'test release lock')
        self.root = Path(self.tmp.name) / 'local' / 'AzurPromiliaNavigator-LoFTR' / 'runtime'
        self.build = self.root / 'builds' / 'test-1'
        (self.build / 'Lib' / 'site-packages').mkdir(parents=True)
        (self.build / 'pythonw.exe').touch()
        (self.build / 'models').mkdir()
        self.weights = self.build / 'models' / 'loftr_outdoor.ckpt'
        self.weights.write_bytes(b'checkpoint')
        self.pointer = dict(format=1, build='test-1', lock_sha256=hashlib.sha256(self.lock.read_bytes()).hexdigest())
        self.activate()

    def activate(self, **changes):
        (self.root / 'active.json').write_text(json.dumps(dict(self.pointer, **changes)), encoding='utf-8-sig')

    def load(self):
        import loftr_startup as startup
        with patch.object(startup, 'CHECKPOINT_SHA256', hashlib.sha256(b'checkpoint').hexdigest()):
            return startup.load_installed_runtime(self.root, self.lock)

    def test_missing_runtime_explains_installer_no_picker(self):
        self.assertNotIn('filedialog', (SOURCE / 'loftr_launcher.pyw').read_text('utf-8'))
        with self.assertRaisesRegex((FileNotFoundError, RuntimeError), 'Install-LoFTR.cmd'):
            launcher['resolve_runtime'](Path(self.tmp.name) / 'missing')

    def test_published_pointer_selects_only_verified_private_paths(self):
        runtime = self.load()
        self.assertEqual(runtime.python, self.build / 'pythonw.exe')
        self.assertEqual(runtime.checkpoint, self.weights)
        self.assertEqual(runtime.site_packages, self.build / 'Lib' / 'site-packages')

    def test_bad_pointer_hash_version_or_windows_filename_refused(self):
        for changes in [dict(format=True), dict(format=2), dict(lock_sha256='0'*64),
                        *(dict(build=b) for b in ('..', 'a/b', 'a\\b', 'C:x', 'NUL', 'con.txt', 'abc.', ' x'))]:
            with self.subTest(changes=changes), self.assertRaisesRegex(RuntimeError, 'Install-LoFTR.cmd'):
                self.activate(**changes)
                self.load()

    def test_tampered_checkpoint_never_probed(self):
        self.weights.write_bytes(b'bad')
        with self.assertRaisesRegex(RuntimeError, 'SHA-256'):
            self.load()

    def test_directory_junction_cannot_redirect_active_build(self):
        import subprocess
        if os.name != 'nt':
            self.skipTest('Windows junction test')
        alias = self.build.with_name('redirected')
        subprocess.run(['cmd.exe','/d','/c','mklink','/J',str(alias),str(self.build)],
                       check=True, stdout=subprocess.DEVNULL)
        self.activate(build=alias.name)
        with self.assertRaisesRegex(RuntimeError, 'Install-LoFTR.cmd'):
            self.load()

    def test_frozen_uses_sibling_payload_not_cwd_or_meipass(self):
        from loftr_startup import payload_paths
        for frozen, expected in [(True, self.release / 'loftr-runtime'), (False, self.release)]:
            self.assertEqual(payload_paths(self.release, frozen),
                             (expected / 'app.py', self.lock))

    def test_probe_then_launch_only_chosen_device_using_private_interpreter(self):
        from loftr_startup import launch
        import subprocess
        runtime = self.load()
        app = self.release / 'app.py'
        app.touch()
        (self.release / 'loftr_preflight.py').touch()
        for cuda_ok, consent, expected in [(True, False, [('probe','cuda'),('app','cuda')]),
                                            (False, False, [('probe','cuda')]),
                                            (False, True, [('probe','cuda'),('probe','cpu'),('app','cpu')])]:
            visits, warnings = [], []
            def run(cmd, *, cwd, env, **kwargs):
                script = Path(cmd[-1])
                step = 'app' if script == app else 'probe'
                self.assertEqual(script, app if step == 'app' else app.with_name('loftr_preflight.py'))
                self.assertEqual(Path(cmd[0]),runtime.python)
                self.assertTrue({'-B','-I','-S'}.issubset(cmd))
                self.assertEqual(Path(env['AZUR_LOFTR_WEIGHTS']), self.weights)
                self.assertEqual(Path(env['AZUR_NAV_DATA']), self.root.parent)
                self.assertNotEqual(Path(cwd), self.release)
                self.assertNotIn('PYTHONPATH', env)
                self.assertNotIn('TCL_LIBRARY', env)
                mode = env['AZUR_LOFTR_DEVICE']
                visits.append((step, mode))
                return subprocess.CompletedProcess(cmd, int(step == 'probe' and mode == 'cuda' and not cuda_ok), stderr=b'CUDA unavailable')
            with self.subTest(expected=expected), patch.dict(os.environ, PYTHONPATH='foreign', TCL_LIBRARY='foreign'):
                launch(runtime, app, lambda warning: warnings.append(warning) or consent, run=run)
                self.assertEqual(visits, expected)
                self.assertEqual(len(warnings), int(not cuda_ok))
                if warnings:
                    for term in ['CPU','实验','慢']:
                        self.assertIn(term, warnings[0])

    def test_device_selection_accepts_boolean_cuda_probe(self):
        from loftr_startup import choose_compute_device, StartupCancelled
        self.assertEqual(choose_compute_device(lambda: True, lambda _: self.fail('unexpected prompt')), 'cuda')
        self.assertEqual(choose_compute_device(lambda: False, lambda _: True), 'cpu')
        with self.assertRaises(StartupCancelled):
            choose_compute_device(lambda: False, lambda _: False)

    def test_real_child_bootstrap_excludes_cwd_and_ignores_foreign_pythonpath(self):
        import subprocess
        import sys
        from loftr_startup import _CHILD
        code = self.release / '脚 本.py'
        code.write_text('import sibling, json, sys\nprint(json.dumps([sibling.value, sys.path, sys.argv]))', encoding='utf-8')
        (self.release / 'sibling.py').write_text('value = 42', encoding='ascii')
        result = subprocess.run([sys.executable, '-I','-S','-B','-X','utf8','-c',_CHILD,str(code)],
                                cwd=self.root.parent, env={**os.environ, 'PYTHONPATH': str(self.root.parent)},
                                stdout=subprocess.PIPE, check=True)
        value, paths, args = json.loads(result.stdout)
        self.assertEqual(value, 42)
        self.assertEqual(args, [str(code)])
        self.assertNotIn(str(self.root.parent), paths)
        self.assertNotIn('', paths)
        self.assertFalse((self.release / '__pycache__').exists())

    def test_cpu_probe_failure_never_launches_app(self):
        import subprocess
        from loftr_startup import launch
        app = self.release / 'app.py'; app.touch()
        app.with_name('loftr_preflight.py').touch()
        with self.assertRaisesRegex(RuntimeError, 'CPU'):
            launch(self.load(), app, lambda _: True, run=lambda cmd, **kw: subprocess.CompletedProcess(cmd, 1, stderr=b'bad'))
