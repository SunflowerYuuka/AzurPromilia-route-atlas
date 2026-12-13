import hashlib
import json
import os
import subprocess
import sys
import shutil
import tempfile
import unittest
import zipfile
from pathlib import Path

from tools import build_windows as release
from tracking_diagnostics import DIAGNOSTIC_VERSION


LOCAL_VERSION = '1.0.0'
V025_THEMES = tuple(f'assets/themes/{key}.webp' for key in 'abcd')
V025_MODULES = (
    'app', 'capture_target', 'dense_verify', 'error_log', 'experimental_minimap', 'exploration',
    'loftr_preflight', 'loftr_startup', 'marker_style', 'minimap_evidence', 'minimap_symbols',
    'navigation_session', 'overlay', 'point_editor', 'rare_kibo', 'route_symbols', 'routes',
    'calibration_ui', 'exploration_transfer', 'rare_kibo_calibration',
    'settings_ui', 'sift_candidates', 'susu_data', 'susu_tracker', 'susu_ui', 'theme',
    'tracking_diagnostics', 'tracking_report', 'vision', 'window_capture', 'window_picker',
    'launch_hub', 'layout_metrics',
)

WGC_WHEEL = 'windows_capture-2.0.1-cp39-abi3-win_amd64.whl'
WGC_FILES = {
    'windows_capture/__init__.py': b'from .windows_capture import WindowsCapture\n',
    'windows_capture/windows_capture.pyd': b'fixture extension',
    'windows_capture-2.0.1.dist-info/licenses/LICENCE': b'fixture MIT licence',
    'windows_capture-2.0.1.dist-info/METADATA': b'Name: windows-capture\nVersion: 2.0.1\n',
    'windows_capture-2.0.1.dist-info/WHEEL': b'Tag: cp39-abi3-win_amd64\n',
    'windows_capture-2.0.1.dist-info/RECORD': b'',
    'windows_capture-2.0.1.dist-info/sboms/windows-capture-python.cyclonedx.json': b'{}',
}
WGC_NOTICE = 'windows-capture-2.0.1-LICENCE.txt'


def write_wgc_fixture(root, *, extra=None):
    wheel = root / WGC_WHEEL
    with zipfile.ZipFile(wheel, 'w') as archive:
        for name, data in (WGC_FILES | (extra or {})).items():
            archive.writestr(name, data)
    return wheel, hashlib.sha256(wheel.read_bytes()).hexdigest()


class InstallerRelease(unittest.TestCase):
    def test_capture_wheel_staging_keeps_only_runtime_files_and_license(self):
        from unittest.mock import patch
        with tempfile.TemporaryDirectory() as temp:
            root = Path(temp)
            wheel, sha = write_wgc_fixture(root)
            runtime, notices = root / 'staged', root / 'NOTICES'
            notices.mkdir()
            with patch.object(release, 'WGC_WHEEL_SHA256', sha, create=True):
                self.assertTrue(hasattr(release, 'stage_capture_wheel'), 'Missing capture-wheel packaging')
                release.stage_capture_wheel(wheel, runtime, notices)
            self.assertEqual({p.relative_to(runtime).as_posix(): p.read_bytes()
                              for p in runtime.rglob('*') if p.is_file()},
                             {name: data for name, data in WGC_FILES.items()
                              if name.startswith('windows_capture/')})
            self.assertEqual((notices / WGC_NOTICE).read_bytes(), b'fixture MIT licence')

    def test_capture_wheel_staging_rejects_unpinned_bytes_without_writing(self):
        with tempfile.TemporaryDirectory() as temp:
            root = Path(temp)
            wheel, _ = write_wgc_fixture(root)
            self.assertTrue(hasattr(release, 'stage_capture_wheel'), 'Missing capture-wheel packaging')
            with self.assertRaisesRegex(ValueError, 'SHA-256'):
                release.stage_capture_wheel(wheel, root / 'staged', root / 'NOTICES')
            self.assertCountEqual(root.iterdir(), [wheel])

    def test_capture_wheel_staging_rejects_unexpected_members_even_with_matching_hash(self):
        from unittest.mock import patch
        with tempfile.TemporaryDirectory() as temp:
            root = Path(temp)
            wheel, sha = write_wgc_fixture(root, extra={'windows_capture/../../outside.py': b'bad'})
            with patch.object(release, 'WGC_WHEEL_SHA256', sha, create=True):
                self.assertTrue(hasattr(release, 'stage_capture_wheel'), 'Missing capture-wheel packaging')
                with self.assertRaisesRegex(ValueError, 'inventory'):
                    release.stage_capture_wheel(wheel, root / 'staged', root / 'NOTICES')
            self.assertCountEqual(root.iterdir(), [wheel])
    def test_collect_notices_rejects_wrong_runtime_version(self):
        from unittest.mock import patch
        with tempfile.TemporaryDirectory() as temp:
            root = Path(temp); (root / 'python.exe').touch(); (root / 'python312.dll').touch()
            (root / 'LICENSE.txt').write_text('wrong source', encoding='utf-8')
            (root / 'tcl/tk8.6').mkdir(parents=True)
            (root / 'tcl/tk8.6/license.terms').write_text('Tk terms', encoding='utf-8')
            with patch.object(release, 'ROOT', Path(__file__).resolve().parents[1]), \
                    patch.object(release.subprocess, 'check_output', return_value='3.14.3'), \
                    patch.object(release, 'metadata') as metadata:
                metadata.distribution.side_effect = release.metadata.PackageNotFoundError
                with self.assertRaisesRegex(ValueError, '3.14.3'):
                    release.collect_notices(root / 'notices', root)

    def test_python_runtime_notice_refuses_wrong_runtime_version(self):
        from types import SimpleNamespace
        with tempfile.TemporaryDirectory() as temp:
            root = Path(temp); folder = root / 'NOTICES'; folder.mkdir()
            (folder / 'LICENSE.txt').write_text('PSF', encoding='utf-8')
            (folder / 'tcl/tk8.6').mkdir(parents=True)
            (folder / 'tcl/tk8.6/license.terms').write_text('Tk', encoding='utf-8')
            artifact = SimpleNamespace(name='python-runtime', version='3.12.10',
                                       url='https://www.python.org/ftp/python/3.12.10/python-3.12.10-amd64.zip',
                                       sha256='a' * 64, size=32399361, source='python')
            with self.assertRaisesRegex(ValueError, '3.12.10'):
                release.python_runtime_notice(folder, artifact, runtime_root=root)

    def test_python_runtime_notice_uses_installed_runtime_licenses(self):
        from types import SimpleNamespace
        with tempfile.TemporaryDirectory() as temp:
            root = Path(temp); folder = root / 'NOTICES'; folder.mkdir()
            (root / 'python.exe').touch(); (root / 'python312.dll').touch()
            (root / 'LICENSE.txt').write_text('PSF license terms', encoding='utf-8')
            (root / 'tcl/tk8.6').mkdir(parents=True)
            (root / 'tcl/tk8.6/license.terms').write_text('Tk license terms', encoding='utf-8')
            item = SimpleNamespace(name='python-runtime', version='3.12.10',
                                   url='https://www.python.org/ftp/python/3.12.10/python-3.12.10-amd64.zip',
                                   sha256='a' * 64, size=32399361, source='python')
            from unittest.mock import patch
            with patch.object(release.subprocess, 'check_output', return_value='3.12.10'):
                notice = release.python_runtime_notice(folder, item, runtime_root=root)
            shutil.copy2(notice, folder / 'CPython-3.12.10-notice.txt')
            text = notice.read_text('utf-8')
            for expected in (item.url, str(item.size), item.sha256, 'PSF license terms', 'Tk license terms'):
                self.assertIn(expected, text)

    def test_collect_notices_copies_verified_runtime_license_not_build_interpreter(self):
        from unittest.mock import patch
        with tempfile.TemporaryDirectory() as temp:
            root = Path(temp); build_python = root / 'buildpython'; runtime312 = root / 'runtime312'
            for base, content in ((build_python, 'wrong build interpreter terms'),
                                  (runtime312, 'verified CPython 3.12.10 terms')):
                base.mkdir(); (base / 'python.exe').touch(); (base / 'python312.dll').touch()
                (base / 'LICENSE.txt').write_text(content, encoding='utf-8')
                (base / 'tcl/tk8.6').mkdir(parents=True)
                (base / 'tcl/tk8.6/license.terms').write_text('same Tk terms', encoding='utf-8')
            out = root / 'notices'
            with patch.object(release, 'ROOT', Path(__file__).resolve().parents[1]), \
                    patch.object(release.subprocess, 'check_output', return_value='3.12.10'):
                # Avoid unrelated package license reads; focus the selected CPython runtime text.
                with patch.object(release, 'metadata') as metadata:
                    metadata.distribution.side_effect = release.metadata.PackageNotFoundError
                    release.collect_notices(out, runtime312)
            self.assertEqual((out / 'CPython.txt').read_text('utf-8'), 'verified CPython 3.12.10 terms')
            self.assertEqual((out / 'Tk-license.terms').read_text('utf-8'), 'same Tk terms')

    def test_python_runtime_notice_can_be_collected_without_zip_cache(self):
        from tools import build_windows as release
        from tools.loftr_requirements_lock import load_lock
        item = next(x for x in load_lock(Path(__file__).resolve().parents[1] / 'requirements-loftr-win.txt') if x.name == 'python-runtime')
        with tempfile.TemporaryDirectory() as temp:
            folder = Path(temp) / 'notices'
            from unittest.mock import patch
            runtime312 = Path(r'K:\AI\AzurPromilia\本地版本归档\v0.2.1\运行环境测试\AzLoFTR-offline-f4a850a7\AzurPromiliaNavigator-LoFTR\runtime\builds\build-c50e039b036a40f692e65f1e3b102276')
            self.assertTrue((runtime312 / 'LICENSE.txt').is_file())
            self.assertTrue((runtime312 / 'tcl/tk8.6/license.terms').is_file())
            with patch.object(release.sys, 'base_prefix', str(runtime312)):
                release.collect_notices(folder)
                with patch.object(release, 'locked_artifacts', return_value=[item]):
                    release.collect_external_notices(folder / 'install-time', [], runtime312)
            notice = folder / f'{item.name}-{item.version}-{item.sha256}.txt'
            self.assertTrue(notice.is_file())
            body = notice.read_text('utf-8')
            self.assertIn(item.sha256, body)
            self.assertIn('Python Software Foundation', body)
            self.assertIn('Tk', body)
            self.assertNotIn('Tcl-license.terms', body)

    @unittest.skipUnless(os.name == 'nt', 'requires actual Windows PowerShell 5.1')
    def test_ps51_gate_rejects_missing_bom_and_syntax_errors(self):
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / 'installer.ps1'
            path.write_text("Write-Output '地图'", encoding='utf-8')
            self.assertTrue(hasattr(release, 'validate_installer_script'))
            with self.assertRaisesRegex(ValueError, 'BOM'):
                release.validate_installer_script(path)
            path.write_text("if ($true) { Write-Output '地图'", encoding='utf-8-sig')
            with self.assertRaisesRegex(ValueError, '5.1'):
                release.validate_installer_script(path)
            path.write_text("Write-Output '地图'", encoding='utf-8-sig')
            release.validate_installer_script(path)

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
                        *V025_THEMES, 'assets/themes/e.webp', 'assets/theme-source/a.png',
                        'assets/susu/indexed.webp', 'assets/susu/private.webp', 'assets/susu/route.db',
                        'assets/susu/recording.mp4', 'assets/susu/model.ckpt']:
                path = root / rel; path.parent.mkdir(parents=True, exist_ok=True); path.touch()
            subprocess.run(['git', '-C', str(root), 'add', 'assets/susu/indexed.webp',
                            'assets/themes', 'assets/theme-source'], check=True)
            self.assertTrue(hasattr(release, 'application_assets'), 'Missing source inventory contract')
            self.assertCountEqual([p.as_posix() for p in release.application_assets(root)],
                                  ['assets/map.png', 'assets/map-source.json', 'assets/app-icon.ico',
                                   'assets/app-icon.png', 'assets/susu/catalog.json.gz',
                                   'assets/susu/NOTICE.md', 'assets/susu/indexed.webp', *V025_THEMES])

    def test_v0261_local_release_version(self):
        self.assertEqual(release.VERSION, LOCAL_VERSION)
        self.assertEqual(release.VERSION, DIAGNOSTIC_VERSION)

    def test_v0261_dry_run_runtime_inventory(self):
        root = Path(release.__file__).resolve().parents[1]
        self.assertCountEqual(release.THEME_ASSETS, V025_THEMES)
        for relative in (*V025_THEMES, *(f'{module}.py' for module in V025_MODULES)):
            self.assertTrue((root / relative).is_file(), relative)
        self.assertCountEqual(release.MODULES, V025_MODULES)
        self.assertEqual(release.NAME, 'AzurPromilia-Route-Atlas-Windows-x64')
        self.assertEqual(release.TRIAL, 'AzurPromilia-LoFTR-Trial')

    def test_only_application_files_and_both_launchers_are_packaged(self):
        # A tiny git-backed source tree makes unrelated files tempting to package.
        with tempfile.TemporaryDirectory() as temp:
            base = Path(temp)
            src, work, out = (base / part for part in ('source', 'work', 'release'))
            src.mkdir(); work.mkdir(); out.mkdir()
            modules = [f'{module}.py' for module in V025_MODULES]
            public = ['README.md', 'LICENSE', 'docs/tutorial.md', 'Install-LoFTR.cmd', 'Install-LoFTR.ps1',
                      'tools/loftr_env_probe.py',
                      'tools/powershell_installer.py', 'tools/loftr_requirements_lock.py']
            assets = ['assets/map.png', 'assets/map-source.json', 'assets/app-icon.ico',
                      'assets/app-icon.png', 'assets/susu/catalog.json.gz', 'assets/susu/NOTICE.md',
                      'assets/susu/100000-a07a3df7b411.webp', 'assets/susu/markers/030f6239f5c3148a4854.webp',
                      *V025_THEMES]
            lock = 'requirements-loftr-win.txt'
            for rel in public + assets + modules + [lock, 'assets/themes/e.webp',
                                                     'assets/theme-source/a.png']:
                path = src / rel; path.parent.mkdir(parents=True, exist_ok=True)
                path.write_text(rel)
            (src / 'Install-LoFTR.ps1').write_text('# Synthetic parser-only fixture\n', encoding='ascii')
            lock_bytes = (Path(release.__file__).resolve().parents[1] / lock).read_bytes()
            (src / lock).write_bytes(lock_bytes)
            cpu_lock = 'requirements-loftr-cpu-win.txt'
            cpu_path = Path(release.__file__).resolve().parents[1] / cpu_lock
            self.assertTrue(cpu_path.is_file(), 'CPU download lock must be shipped in the repository')
            cpu_bytes = cpu_path.read_bytes()
            (src / cpu_lock).write_bytes(cpu_bytes)
            subprocess.run(['git', 'init', '-q', str(src)], check=True)
            subprocess.run(['git', '-C', str(src), 'add', 'assets'], check=True)
            for rel in ['assets/susu/private.webp', 'assets/susu/route.db', 'assets/susu/model.ckpt',
                        'tools/.env', 'python.exe', 'venv/lib.whl', 'loftr_frozen.py',
                        'private-calibration/rare-kibo.json', 'private-calibration/icon.png', 'private-calibration/alert.wav']:
                path = src / rel; path.parent.mkdir(parents=True, exist_ok=True); path.touch()
            dist = work / 'dist'; dist.mkdir()
            exes = ['AzurPromilia-Route-Atlas-Windows-x64.exe', 'AzurPromilia-LoFTR-Trial.exe']
            for exe in exes:
                (dist / exe).write_bytes(exe.encode())
            (work / 'NOTICES').mkdir(); (work / 'NOTICES' / 'Release.txt').write_text('notice')
            previous = {'SHA256SUMS.txt': b'old', 'SHA256SUMS-v0.2.1.txt': b'021 sums',
                        'AzurPromilia-LoFTR-Installer-0.2.1.zip': b'021 archive',
                        'SHA256SUMS-v0.2.4c.txt': b'024c sums',
                        'AzurPromilia-LoFTR-Installer-0.2.4c.zip': b'024c archive'}
            for name, body in previous.items():
                (out / name).write_bytes(body)
            runtime = work / 'capture-wheel'
            for name, data in WGC_FILES.items():
                target = runtime / name
                target.parent.mkdir(parents=True, exist_ok=True)
                target.write_bytes(data)
            (work / 'NOTICES' / WGC_NOTICE).write_bytes(WGC_FILES['windows_capture-2.0.1.dist-info/licenses/LICENCE'])
            try:
                release.package_release(src, work, out)
            finally:
                for name, body in previous.items():
                    self.assertEqual((out / name).read_bytes(), body)
            archive = out / f'AzurPromilia-LoFTR-Installer-{LOCAL_VERSION}.zip'
            self.assertTrue(archive.is_file(), f'Missing distinct v{LOCAL_VERSION} release')
            with zipfile.ZipFile(archive) as z:
                self.assertIsNone(z.testzip())
                expected = (public + exes + [lock, cpu_lock, 'NOTICES/Release.txt', 'NOTICES/' + WGC_NOTICE]
                            + ['loftr-runtime/' + rel for rel in assets + modules])
                expected += ['loftr-runtime/' + p for p in WGC_FILES if p.startswith('windows_capture/')]
                self.assertCountEqual(z.namelist(), expected)
                for exe in exes:
                    self.assertEqual(z.read(exe), exe.encode())
                self.assertEqual(z.read('loftr-runtime/windows_capture/windows_capture.pyd'), b'fixture extension')
                self.assertEqual(z.read('NOTICES/' + WGC_NOTICE), b'fixture MIT licence')
                self.assertEqual(z.read(lock), lock_bytes)
            sums_path = out / f'SHA256SUMS-v{LOCAL_VERSION}.txt'
            sums = sums_path.read_text('ascii')
            self.assertIn(hashlib.sha256(archive.read_bytes()).hexdigest()+'  '+archive.name, sums.splitlines())
            for artifact in json.loads(lock_bytes)['artifacts'] + json.loads(cpu_bytes)['artifacts']:
                self.assertEqual(1, sum(artifact['sha256'] in line and str(artifact['size']) in line
                                        for line in sums.splitlines() if line.startswith('#')))
            with zipfile.ZipFile(archive) as z:
                self.assertEqual(z.read(cpu_lock), cpu_bytes)
            self.assertCountEqual([p.name for p in out.iterdir()], [archive.name, sums_path.name, *previous])
            prior_archive, prior_sums = archive.read_bytes(), sums_path.read_bytes()
            with self.assertRaisesRegex(FileExistsError, 'already exists'):
                release.package_release(src, work, out)
            self.assertEqual(archive.read_bytes(), prior_archive)
            self.assertEqual(sums_path.read_bytes(), prior_sums)
