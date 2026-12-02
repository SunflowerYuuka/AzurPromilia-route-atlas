import hashlib
import json
import subprocess
import tempfile
import unittest
import zipfile
from pathlib import Path

from tools import build_windows as release


class InstallerRelease(unittest.TestCase):
    def test_verified_wheel_supplies_license_text_but_not_library_content(self):
        from types import SimpleNamespace
        with tempfile.TemporaryDirectory() as temp:
            root = Path(temp)
            wheel = root / 'example.whl'
            with zipfile.ZipFile(wheel, 'w') as archive:
                archive.writestr('sample.dist-info/licenses/LICENSE', b'Main terms\n')
                archive.writestr('vendor/NOTICE.txt', b'Vendor terms\n')
                archive.writestr('cuda/runtime.dll', b'not a notice')
            artifact = SimpleNamespace(name='sample', version='1', url='https://example.org/example.whl',
                                       sha256=hashlib.sha256(wheel.read_bytes()).hexdigest(), size=wheel.stat().st_size,
                                       source='pypi')
            self.assertTrue(hasattr(release, 'dependency_notice'), 'Missing verified notice collection')
            notice = release.dependency_notice(artifact, wheel)
            self.assertIn(b'Main terms', notice)
            self.assertIn(b'Vendor terms', notice)
            self.assertNotIn(b'not a notice', notice)
            artifact.sha256 = '0' * 64
            with self.assertRaises(ValueError):
                release.dependency_notice(artifact, wheel)

    def test_inventory_excludes_untracked_files_and_all_runtime_payloads(self):
        with tempfile.TemporaryDirectory() as temp:
            root = Path(temp)
            subprocess.run(['git', 'init', '-q', str(root)], check=True)
            for rel in ['assets/map.png', 'assets/map-source.json', 'assets/app-icon.ico',
                        'assets/app-icon.png', 'assets/susu/catalog.json.gz', 'assets/susu/NOTICE.md',
                        'assets/susu/indexed.webp', 'assets/susu/route.db',
                        'assets/susu/recording.mp4', 'assets/susu/model.ckpt']:
                path = root / rel; path.parent.mkdir(parents=True, exist_ok=True); path.touch()
            subprocess.run(['git', '-C', str(root), 'add', 'assets/susu/indexed.webp'], check=True)
            self.assertTrue(hasattr(release, 'application_assets'), 'Missing source inventory contract')
            self.assertCountEqual([p.as_posix() for p in release.application_assets(root)],
                                  ['assets/map.png', 'assets/map-source.json', 'assets/app-icon.ico',
                                   'assets/app-icon.png', 'assets/susu/catalog.json.gz',
                                   'assets/susu/NOTICE.md', 'assets/susu/indexed.webp'])

    def test_only_application_files_and_both_launchers_are_packaged(self):
        # A tiny git-backed source tree makes unrelated files tempting to package.
        with tempfile.TemporaryDirectory() as temp:
            base = Path(temp)
            src, work, out = (base / part for part in ('source', 'work', 'release'))
            src.mkdir(); work.mkdir(); out.mkdir()
            modules = ('app dense_verify exploration marker_style overlay point_editor routes '
                       'route_symbols settings_ui sift_candidates susu_data susu_tracker '
                       'susu_ui theme vision loftr_preflight').split()
            public = ['README.md', 'Install-LoFTR.cmd', 'Install-LoFTR.ps1',
                      'tools/powershell_installer.py', 'tools/loftr_requirements_lock.py']
            assets = ['assets/map.png', 'assets/map-source.json', 'assets/app-icon.ico',
                      'assets/app-icon.png', 'assets/susu/catalog.json.gz', 'assets/susu/NOTICE.md',
                      'assets/susu/100000-a07a3df7b411.webp', 'assets/susu/markers/030f6239f5c3148a4854.webp']
            lock = 'requirements-loftr-win.txt'
            for rel in public + assets + [m+'.py' for m in modules] + [lock]:
                path = src / rel; path.parent.mkdir(parents=True, exist_ok=True)
                path.write_text(rel)
            lock_bytes = (Path(release.__file__).resolve().parents[1] / lock).read_bytes()
            (src / lock).write_bytes(lock_bytes)
            subprocess.run(['git', 'init', '-q', str(src)], check=True)
            subprocess.run(['git', '-C', str(src), 'add', 'assets'], check=True)
            for rel in ['assets/susu/private.webp', 'assets/susu/route.db', 'assets/susu/model.ckpt',
                        'tools/.env', 'python.exe', 'venv/lib.whl', 'loftr_frozen.py']:
                path = src / rel; path.parent.mkdir(parents=True, exist_ok=True); path.touch()
            dist = work / 'dist'; dist.mkdir()
            exes = ['AzurPromilia-Route-Atlas-Windows-x64.exe', 'AzurPromilia-LoFTR-Trial.exe']
            for exe in exes:
                (dist / exe).write_bytes(exe.encode())
            (work / 'NOTICES').mkdir(); (work / 'NOTICES' / 'Release.txt').write_text('notice')
            old = out / 'SHA256SUMS.txt'; old.write_bytes(b'old')
            self.assertTrue(hasattr(release, 'package_release'), 'Missing versioned installer packaging')
            release.package_release(src, work, out)
            archive = out / 'AzurPromilia-LoFTR-Installer-0.2.1.zip'
            with zipfile.ZipFile(archive) as z:
                self.assertIsNone(z.testzip())
                expected = (public + exes + [lock, 'NOTICES/Release.txt']
                            + ['loftr-runtime/'+rel for rel in assets + [m+'.py' for m in modules]])
                self.assertCountEqual(z.namelist(), expected)
                self.assertEqual(z.read(lock), lock_bytes)
            sums = (out / 'SHA256SUMS-v0.2.1.txt').read_text('ascii')
            self.assertIn(hashlib.sha256(archive.read_bytes()).hexdigest()+'  '+archive.name, sums.splitlines())
            for artifact in json.loads(lock_bytes)['artifacts']:
                self.assertTrue(any(artifact['sha256'] in line and str(artifact['size']) in line
                                    for line in sums.splitlines() if line.startswith('#')))
            self.assertEqual(old.read_bytes(), b'old')
            self.assertCountEqual([p.name for p in out.iterdir()], [archive.name, 'SHA256SUMS-v0.2.1.txt', old.name])
            sums_path = out / 'SHA256SUMS-v0.2.1.txt'
            prior_archive, prior_sums = archive.read_bytes(), sums_path.read_bytes()
            with self.assertRaisesRegex(FileExistsError, 'already exists'):
                release.package_release(src, work, out)
            self.assertEqual(archive.read_bytes(), prior_archive)
            self.assertEqual(sums_path.read_bytes(), prior_sums)
