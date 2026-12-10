import hashlib
import os
import subprocess
import tempfile
import unittest
from pathlib import Path
import zipfile

from tools import powershell_installer
from tools.loftr_requirements_lock import load_lock
from tools.powershell_installer import load_install_lock


class InstallerValidationTests(unittest.TestCase):
    def test_lock_mirror_remaps_ordinary_wheels_but_retains_fixed_sources(self):
        lock_path = Path(__file__).resolve().parents[1] / 'requirements-loftr-win.txt'
        direct = load_lock(lock_path)
        mirrored = load_install_lock(lock_path, mirror_url='https://mirror.example/simple')
        by_name = {item.name: item for item in mirrored}
        original = {item.name: item for item in direct}
        for name in ('python-runtime', 'torch', 'loftr-checkpoint'):
            self.assertEqual(by_name[name].url, original[name].url)
        self.assertEqual(by_name['numpy'].url, original['numpy'].url.replace(
            'https://files.pythonhosted.org/packages/', 'https://mirror.example/simple/packages/'))

    def test_wheel_zip_rejects_parent_traversal_before_extraction(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp) / 'stage'; root.mkdir()
            with self.assertRaisesRegex(ValueError, 'unsafe wheel path'):
                powershell_installer.validate_wheel_entries(['../../../outside.txt'], root)

    def test_rejects_windows_aliases_and_bad_schemes(self):
        with tempfile.TemporaryDirectory() as tmp:
            for entry in ('pkg/aux.txt', 'pkg/a:stream', 'pkg\\bad', 'pkg-1.data/purelib',
                          'pkg//bad', 'pkg/./bad', 'pkg/x?'):
                with self.subTest(entry=entry), self.assertRaises(ValueError):
                    powershell_installer.validate_wheel_entries([entry], Path(tmp))

    def test_wheel_data_relocation_rewrites_record_paths_and_hashes(self):
        import base64, csv, io
        with tempfile.TemporaryDirectory() as tmp:
            wheel=Path(tmp)/'sample-1.0-py3-none-any.whl';build=Path(tmp)/'build';build.mkdir()
            payload=b'hello'
            with zipfile.ZipFile(wheel,'w') as z:
                z.writestr('sample-1.0.data/purelib/pkg/__init__.py',payload)
                z.writestr('sample-1.0.data/data/share/example',payload)
                z.writestr('sample-1.0.dist-info/METADATA','Name: sample\nVersion: 1.0\n')
                rec=io.StringIO();w=csv.writer(rec,lineterminator='\n');w.writerow(['sample-1.0.data/purelib/pkg/__init__.py','sha256='+base64.urlsafe_b64encode(hashlib.sha256(payload).digest()).rstrip(b'=').decode(),str(len(payload))]);w.writerow(['sample-1.0.data/data/share/example','','']);w.writerow(['sample-1.0.dist-info/METADATA','','']);w.writerow(['sample-1.0.dist-info/RECORD','','']);z.writestr('sample-1.0.dist-info/RECORD',rec.getvalue())
            class A:name='sample';version='1.0';url='https://files.example/sample-1.0-py3-none-any.whl'
            powershell_installer.install_wheel(wheel,A,build)
            installed=build/'Lib/site-packages/sample-1.0.dist-info/RECORD'
            with installed.open(encoding='utf-8', newline='') as stream:
                rows=list(csv.reader(stream))
            self.assertEqual(len(rows), 4)
            self.assertIn(['../../share/example', 'sha256=' + base64.urlsafe_b64encode(hashlib.sha256(payload).digest()).rstrip(b'=').decode(), str(len(payload))], rows)
            self.assertIn('pkg/__init__.py',[r[0] for r in rows]);self.assertEqual(hashlib.sha256((build/'Lib/site-packages/pkg/__init__.py').read_bytes()).hexdigest(),'2cf24dba5fb0a30e26e83b2ac5b9e29e1b161e5c1fa7425e73043362938b9824')

    def test_wheel_record_must_cover_every_archive_file(self):
        with tempfile.TemporaryDirectory() as tmp:
            wheel = Path(tmp) / 'sample-1.0-py3-none-any.whl'
            build = Path(tmp) / 'build'; build.mkdir()
            with zipfile.ZipFile(wheel, 'w') as archive:
                archive.writestr('sample-1.0.data/purelib/other/__init__.py', '')
                archive.writestr('sample-1.0.dist-info/METADATA', 'Name: sample\nVersion: 1.0\n')
                archive.writestr('sample-1.0.dist-info/RECORD', '')
            class Artifact:
                name='sample'; version='1.0'; url='https://files.example/sample-1.0-py3-none-any.whl'
            with self.assertRaisesRegex(ValueError, 'RECORD omits archive files'):
                powershell_installer.install_wheel(wheel, Artifact, build)

    def test_wheel_data_schemes_map_only_inside_private_build(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp) / 'stage'; site = root / 'Lib' / 'site-packages'
            for scheme, relative, entry in [
                ('purelib', site / 'pkg' / '__init__.py', 'sample.data/purelib/pkg/__init__.py'),
                ('platlib', site / 'pkg.pyd', 'sample.data/platlib/pkg.pyd'),
                ('scripts', root / 'Scripts' / 'tool.exe', 'sample.data/scripts/tool.exe')]:
                self.assertEqual(powershell_installer.validate_wheel_entries([entry], root, site)[0].destination,
                                 relative)

    def test_simple_index_finds_pinned_filename_and_pins_origin(self):
        index = 'https://mirror.example/pypi/simple/pkg/'
        self.assertEqual(powershell_installer.index_link(index,
            '<a href="../../../pool/pkg-1.whl#sha256=f">download</a>', 'pkg-1.whl'),
            'https://mirror.example/pool/pkg-1.whl')
        for link in ('https://other.example/pkg-1.whl', 'http://mirror.example/pkg-1.whl',
                     'https://x@mirror.example/pkg-1.whl', 'pkg-2.whl'):
            with self.subTest(link=link), self.assertRaises(ValueError):
                powershell_installer.index_link(index, '<a href="' + link + '">wheel</a>', 'pkg-1.whl')

    def test_tampered_download_cannot_be_used(self):
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / 'cache-item'; path.write_bytes(b'bad')
            with self.assertRaisesRegex(ValueError, 'SHA256'):
                powershell_installer.verify(path, 3, hashlib.sha256(b'old').hexdigest())

    def test_retry_reuses_verified_python_partial_and_quarantines_corrupt_partial(self):
        class Artifact:
            url = 'https://python.org/python.zip'; size = 4
            sha256 = hashlib.sha256(b'data').hexdigest()
        with tempfile.TemporaryDirectory() as tmp:
            cache = Path(tmp); partial = cache / (Artifact.sha256 + '.part'); partial.write_bytes(b'data')
            self.assertEqual(powershell_installer.find_partial(cache, Artifact), partial)
            partial.write_bytes(b'bad!')
            self.assertIsNone(powershell_installer.find_partial(cache, Artifact))
            self.assertFalse(partial.exists())
            self.assertEqual(len(list(cache.glob('*.corrupt'))), 1)

    @unittest.skipUnless(os.name == 'nt', 'requires Windows PowerShell 5.1')
    def test_fresh_root_reaches_bootstrap_and_installs_absent_pth(self):
        # Exercise the real PS5.1 directory preflight and ZIP expansion on a tiny
        # local fixture. Replace only network acquisition and executable launch.
        import zipfile
        repo = Path(__file__).resolve().parents[1]
        with tempfile.TemporaryDirectory() as tmp:
            base = Path(tmp); profile = base / 'absent-profile'
            archive = base / 'minimal.zip'
            with zipfile.ZipFile(archive, 'w') as z:
                for name in ('python.exe','pythonw.exe','DLLs/_tkinter.pyd','Lib/tkinter/__init__.py'):
                    z.writestr(name, b'fixture')
            source = (repo / 'Install-LoFTR.ps1').read_text(encoding='utf-8')
            source = source.replace('$zip = Get-Bootstrap $py[0] $cache $PythonSource', '$zip = $env:TEST_ZIP')
            source = source.replace("& (Join-Path $build 'python.exe') @arguments", '$global:LASTEXITCODE = 0')
            script = base / 'Install-LoFTR.ps1'; script.write_text(source, encoding='utf-8')
            (base / 'requirements-loftr-win.txt').write_bytes((repo / 'requirements-loftr-win.txt').read_bytes())
            result = subprocess.run(['powershell.exe','-NoProfile','-ExecutionPolicy','Bypass','-File',str(script),'-Device','cuda','-CheckpointSource','official','-PythonSource','official'], input='2\n\niNsTaLl\n', env=dict(os.environ, LOCALAPPDATA=str(profile), TEST_ZIP=str(archive)), text=True, errors='replace', capture_output=True, timeout=20)
            self.assertEqual(result.returncode, 0, result.stderr)
            pth, = profile.glob('AzurPromiliaNavigator-LoFTR/runtime/builds/build-*/python312._pth')
            self.assertEqual(pth.read_text().splitlines(), ['.', 'Lib', 'DLLs', 'Lib/site-packages'])

    @unittest.skipUnless(os.name == 'nt', 'requires Windows PowerShell 5.1')
    def test_another_installer_cannot_create_staging_while_lock_held(self):
        script = Path(__file__).resolve().parents[1] / 'Install-LoFTR.ps1'
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp) / 'AzurPromiliaNavigator-LoFTR/runtime'; root.mkdir(parents=True)
            guard = root / 'installer.lock'
            cmd = "$f=[IO.File]::Open($env:GUARD,'OpenOrCreate','ReadWrite','None'); try {[Console]::WriteLine('ready'); [Console]::ReadLine()} finally {$f.Dispose()}"
            env = dict(os.environ, LOCALAPPDATA=tmp, GUARD=str(guard))
            with subprocess.Popen(['powershell.exe','-NoProfile','-Command',cmd], env=env, stdin=subprocess.PIPE, stdout=subprocess.PIPE, text=True) as holder:
                try:
                    self.assertEqual(holder.stdout.readline().strip(), 'ready')
                    result = subprocess.run(['powershell.exe','-NoProfile','-ExecutionPolicy','Bypass','-File',str(script)], env=env, input='2\n\nINSTALL\n', text=True, capture_output=True, timeout=20)
                    self.assertNotEqual(result.returncode, 0)
                    self.assertIn('exclusively lock', result.stderr)
                    self.assertEqual(list(root.iterdir()), [guard])
                finally:
                    holder.communicate('\n', timeout=10)

    def test_cache_corruption_is_quarantined_before_redownload(self):
        class Artifact:
            sha256 = 'a' * 64; size = 3; source = 'pypi'; url = 'https://files.example/pkg.whl'; name = 'pkg'
        with tempfile.TemporaryDirectory() as tmp:
            cache = Path(tmp); (cache / Artifact.sha256).write_bytes(b'bad')
            # The bad bytes are quarantined, and a complete verified replacement can be retried.
            from unittest.mock import patch
            with patch.object(powershell_installer, 'open_url', side_effect=OSError('offline')), self.assertRaisesRegex(OSError, 'offline'):
                powershell_installer.acquire(Artifact, cache, None)
            self.assertEqual(len(list(cache.glob('*.corrupt'))), 1)
            self.assertFalse((cache / Artifact.sha256).exists())

    def test_preflight_space_accounts_for_existing_builds_and_partials(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp); build = root / 'builds' / 'build-a'; build.mkdir(parents=True)
            (build / 'partial').write_bytes(b'12345'); (root / 'download.part').write_bytes(b'1234567')
            self.assertEqual(powershell_installer.existing_bytes(root), 12)

    def test_refuses_junction_runtime_root(self):
        if os.name != 'nt': self.skipTest('junctions require Windows')
        with tempfile.TemporaryDirectory() as tmp:
            root, target = Path(tmp) / 'root', Path(tmp) / 'target'; target.mkdir()
            result = subprocess.run(['cmd.exe', '/d', '/c', 'mklink', '/J', str(root), str(target)],
                                    capture_output=True, text=True)
            if result.returncode: self.skipTest(f'Junction unavailable: {result.stdout} {result.stderr}')
            with self.assertRaisesRegex(ValueError, 'Reparse'):
                powershell_installer.check_path(root / 'cache')

    def test_redirect_and_checkpoint_host_policies(self):
        self.assertTrue(powershell_installer.validate_redirect('https://mirror.example/a','https://mirror.example/b'))
        with self.assertRaisesRegex(ValueError, '(?i)redirect'):
            powershell_installer.validate_redirect('https://mirror.example/a','https://evil.invalid/b')
        with self.assertRaisesRegex(ValueError, 'HTTPS'):
            powershell_installer.validate_redirect('https://mirror.example/a','http://mirror.example/b')
        self.assertTrue(powershell_installer.validate_redirect('https://huggingface.co/a',
                         'https://cdn-lfs.huggingface.co/b', 'checkpoint'))
        with self.assertRaises(ValueError):
            powershell_installer.validate_redirect('https://huggingface.co/a','https://evil.invalid/b','checkpoint')

    def test_bad_source_and_cancel_have_no_write_plan(self):
        with self.assertRaisesRegex(ValueError, 'HTTPS'):
            powershell_installer.validate_mirror('http://example.invalid/simple')
        plan = powershell_installer.install_plan(confirmed=False, root=Path('unused'), lock=[])
        self.assertEqual(plan.network_requests, 0); self.assertFalse(plan.create_staging)

    @unittest.skipUnless(os.name == 'nt', 'requires Windows PowerShell 5.1')
    def test_actual_ps51_preflight_and_decline_do_not_create_state(self):
        script = Path(__file__).resolve().parents[1] / 'Install-LoFTR.ps1'
        with tempfile.TemporaryDirectory() as tmp:
            env = dict(os.environ, LOCALAPPDATA=tmp)
            for args, answer in ((['-Device', 'cuda', '-DryRun'], ''), (['-Device', 'cuda', '-CheckpointSource', 'official', '-PythonSource', 'official'], '2\n\nNO\n')):
                result = subprocess.run(['powershell.exe', '-NoProfile', '-ExecutionPolicy', 'Bypass',
                                         '-File', str(script), *args], env=env, input=answer,
                                        capture_output=True, text=True, errors='replace', timeout=30)
                self.assertEqual(result.returncode, 0, result.stderr + result.stdout)
                self.assertIn('NVIDIA', result.stdout); self.assertIn('SHA256', result.stdout)
                self.assertEqual(list(Path(tmp).iterdir()), [])


if __name__ == '__main__': unittest.main()
