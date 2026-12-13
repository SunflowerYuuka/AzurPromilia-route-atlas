"""Build a local v1.0.1 Windows x64 package from the Git worktree with CPython 3.14.3.
Provide the vetted --capture-wheel, --notice-cache, --python-runtime-license-root,
and a separate --release-output directory. Only the pinned WGC module and its
license are bundled; the installer downloads its other private dependencies.
"""
import argparse
import hashlib
import os
import shutil
import subprocess
import sys
import tempfile
import zipfile
from importlib import metadata
from pathlib import Path
from urllib.parse import unquote, urlsplit

ROOT = Path(__file__).resolve().parents[1]
NAME = 'AzurPromilia-Route-Atlas-Windows-x64'
TRIAL = 'AzurPromilia-LoFTR-Trial'
# Bump only for a reviewed, non-updater release; match tracking_diagnostics.DIAGNOSTIC_VERSION.
VERSION = '1.0.1'
WGC_WHEEL = 'windows_capture-2.0.1-cp39-abi3-win_amd64.whl'
WGC_WHEEL_SHA256 = '209c2318e2168802b9afd1005e99499639e8835e71a1e188a3ddc77c7ccc3f04'
WGC_RUNTIME = ('windows_capture/__init__.py', 'windows_capture/windows_capture.pyd')
WGC_DIST = 'windows_capture-2.0.1.dist-info/'
WGC_LICENSE = WGC_DIST + 'licenses/LICENCE'
WGC_NOTICE = 'windows-capture-2.0.1-LICENCE.txt'
LOCK = 'requirements-loftr-win.txt'
CPU_LOCK = 'requirements-loftr-cpu-win.txt'
THEME_ASSETS = tuple(f'assets/themes/{key}.webp' for key in 'abcd')
MODULES = ('app', 'error_log', 'routes', 'route_symbols', 'exploration', 'point_editor', 'settings_ui',
           'susu_ui', 'susu_data', 'overlay', 'navigation_session', 'theme', 'marker_style', 'susu_tracker',
           'vision', 'minimap_evidence', 'minimap_symbols', 'rare_kibo', 'sift_candidates', 'dense_verify',
           'loftr_preflight', 'loftr_startup', 'window_capture', 'capture_target', 'window_picker',
           'experimental_minimap', 'tracking_diagnostics', 'tracking_report',
           'calibration_ui', 'rare_kibo_calibration', 'exploration_transfer',
           'launch_hub', 'layout_metrics')
INSTALL_FILES = ('README.md', 'LICENSE', 'docs/tutorial.md', LOCK, CPU_LOCK,
                 'Install-LoFTR.ps1', 'Install-LoFTR.cmd', 'tools/loftr_env_probe.py',
                 'tools/powershell_installer.py', 'tools/loftr_requirements_lock.py')
PINS = ('pyinstaller==6.22.3', 'pyinstaller-hooks-contrib==2026.10',
        'numpy==2.5.5', 'pillow==13.0.0', 'opencv-python==5.1.0.95',
        'altgraph==0.17.5', 'packaging==26.4', 'pefile==2024.8.26',
        'pywin32-ctypes==0.2.3', 'setuptools==84.2.1')


def digest(path):
    with path.open('rb') as stream:
        return hashlib.file_digest(stream, 'sha256').hexdigest()


def stage_capture_wheel(wheel, runtime, notices):
    """Copy only fixed destinations from the pinned ABI3 wheel (no installation)."""
    if wheel.name != WGC_WHEEL:
        raise ValueError(f'Expected {WGC_WHEEL}, got {wheel.name}')
    raw = wheel.read_bytes()
    if hashlib.sha256(raw).hexdigest() != WGC_WHEEL_SHA256:
        raise ValueError(f'Capture wheel SHA-256 mismatch: {wheel}')
    expected = {*WGC_RUNTIME, WGC_LICENSE, *(WGC_DIST + name for name in (
        'METADATA', 'WHEEL', 'RECORD', 'sboms/windows-capture-python.cyclonedx.json'))}
    from io import BytesIO
    with zipfile.ZipFile(BytesIO(raw)) as archive:
        names = archive.namelist()
        if set(names) != expected or len(names) != len(expected):
            raise ValueError('Unexpected capture wheel inventory')
        if (bad_member := archive.testzip()) is not None:
            raise ValueError(f'Capture wheel CRC mismatch: {bad_member}')
        payload = [(name, archive.read(name)) for name in WGC_RUNTIME]
        licence = archive.read(WGC_LICENSE)
    (runtime / 'windows_capture').mkdir(parents=True)
    for name, data in payload:
        with (runtime / name).open('xb') as stream:
            stream.write(data)
    with (notices / WGC_NOTICE).open('xb') as stream:
        stream.write(licence)


def dependency_notice(artifact, path):
    if path.stat().st_size != artifact.size or digest(path) != artifact.sha256:
        raise ValueError(f'Notice archive size or SHA-256 mismatch: {path.name}')
    sections = [f'{artifact.name} {artifact.version}\n{artifact.url}\nSHA-256 {artifact.sha256}\n'.encode()]
    with zipfile.ZipFile(path) as archive:
        for item in archive.infolist():
            filename = Path(item.filename).name.lower()
            if item.is_dir() or not filename.startswith(('license', 'licence', 'notice', 'copying',
                                                         'copyright', 'third-party', 'third_party')):
                continue
            body = archive.read(item)
            if b'\0' in body:
                raise ValueError(f'Unexpected binary license: {item.filename}')
            sections.append(b'=== ' + item.filename.encode() + b' ===\n' + body)
    if len(sections) == 1:
        raise ValueError(f'No license/notice found for {artifact.name}')
    return b'\n\n'.join(sections)


def python_runtime_notice(folder, artifact, runtime_root):
    """Record hashes and verbatim license text from verified CPython 3.12.10."""
    runtime_root = Path(runtime_root).resolve()
    if artifact.version != '3.12.10' or artifact.source != 'python':
        raise ValueError('Expected the locked CPython 3.12.10 runtime artifact')
    if not (runtime_root / 'python.exe').is_file() or not (runtime_root / 'python312.dll').is_file():
        raise ValueError(f'License source is not an installed CPython {artifact.version} runtime')
    try:
        version_output = subprocess.check_output(
            [str(runtime_root / 'python.exe'), '-I', '-S', '-c',
             'import sys; print(".".join(map(str, sys.version_info[:3])))'],
            cwd=runtime_root, stderr=subprocess.STDOUT, text=True, timeout=15).strip()
    except (OSError, subprocess.SubprocessError) as exc:
        raise ValueError(f'Could not verify CPython license source: {exc}') from exc
    if version_output != artifact.version:
        raise ValueError(f'CPython license source version mismatch: {version_output}')
    sources = (('LICENSE.txt', 'Python 3.12.10 LICENSE.txt'),
               ('tcl/tk8.6/license.terms', 'Python 3.12.10 Tcl/Tk license.terms'))
    header = (f'{artifact.name} {artifact.version}\n{artifact.url}\n'
              f'SHA-256 {artifact.sha256}\nSize {artifact.size} bytes\n'
              'Install-time Python archive is not bundled; license texts below were copied verbatim from the verified installed CPython 3.12.10 runtime.\n')
    sections = [header.encode('utf-8')]
    for relative, label in sources:
        path = runtime_root / relative
        if not path.is_file():
            raise FileNotFoundError(f'Missing CPython runtime license: {path}')
        body = path.read_bytes()
        if bytes((0,)) in body:
            raise ValueError(f'Unexpected binary license: {relative}')
        sections.append(f'=== {label} ===\n'.encode('utf-8') + body)
    target = folder / f'{artifact.name}-{artifact.version}-{artifact.sha256}.txt'
    target.write_bytes(b'\n\n'.join(sections))
    return target


def collect_external_notices(folder, caches, python_runtime_root):
    folder.mkdir(parents=True, exist_ok=True)
    for item in locked_artifacts(ROOT):
        if item.source == 'checkpoint':  # Documented separately, not a distribution archive.
            continue
        if item.source == 'python':
            python_runtime_notice(folder.parent, item, python_runtime_root)
            continue
        name = unquote(urlsplit(item.url).path.split('/')[-1])
        # Accept hash-named verified download caches as well as URL basenames.
        candidates = [((c / item.sha256) if c.is_dir() and (c / item.sha256).is_file()
                       else (c / name if c.is_dir() else c)) for c in caches]
        path = next((c for c in candidates if c.is_file() and c.stat().st_size == item.size), None)
        if path is None:
            raise FileNotFoundError(f'Missing locked artifact for notices: {name}')
        (folder / f'{item.name}-{item.version}-{item.sha256}.txt').write_bytes(dependency_notice(item, path))


def collect_notices(folder, runtime_root=None):
    folder.mkdir()
    shutil.copy2(ROOT / 'assets/susu/NOTICE.md', folder / 'Susu-Map.md')
    shutil.copy2(ROOT / 'assets/susu/loftr-checkpoint-NOTICE.md', folder / 'LoFTR-checkpoint.md')
    source = Path(runtime_root or sys.base_prefix).resolve()
    if not (source / 'python.exe').is_file() or not (source / 'python312.dll').is_file():
        raise ValueError(f'License source must be an installed CPython 3.12.10 runtime: {source}')
    try:
        version = subprocess.check_output(
            [str(source / 'python.exe'), '-I', '-S', '-c',
             'import sys; print(".".join(map(str, sys.version_info[:3])))'],
            cwd=source, stderr=subprocess.STDOUT, text=True, timeout=15).strip()
    except (OSError, subprocess.SubprocessError) as exc:
        raise ValueError(f'Could not verify CPython 3.12.10 license source: {exc}') from exc
    if version != '3.12.10':
        raise ValueError(f'CPython license source version mismatch: {version}')
    license_file = source / 'LICENSE.txt'
    tk_license = source / 'tcl/tk8.6/license.terms'
    if not license_file.is_file() or not tk_license.is_file():
        raise FileNotFoundError(f'Missing CPython 3.12.10 license files under {source}')
    shutil.copy2(license_file, folder / 'CPython.txt')
    shutil.copy2(tk_license, folder / 'Tk-license.terms')
    for name in ('numpy', 'pillow', 'opencv-python', 'pyinstaller', 'pyinstaller-hooks-contrib',
                 'altgraph', 'packaging', 'pefile', 'pywin32-ctypes', 'setuptools'):
        try:
            dist = metadata.distribution(name)
        except metadata.PackageNotFoundError:
            continue
        for item in dist.files:
            if not any(word in item.name.lower() for word in ('license', 'copying', 'notice')):
                continue
            target = folder / name / item
            target.parent.mkdir(parents=True, exist_ok=True)
            shutil.copy2(dist.locate_file(item), target)
    (folder / 'Release.txt').write_text(
        '蓝色星原探索地图手册 · Windows x64 便携版\n双击 EXE 启动。首次启动需要解压内置运行库。\n'
        '探索资料默认保存到 %LOCALAPPDATA%\\AzurPromiliaNavigator。\n'
        '离线地图数据与图标来源 © 素素地图。修改与非商业使用许可见 Susu-Map.md。\n'
        '游戏底图、示例静态地图与图标涉及游戏权利人的独立权利。公开再分发前请核实授权。\n'
        '本程序、文档、应用图标和教学视频使用生成式 AI 辅助制作。\n'
        '运行库与构建工具版本\nCPython ' + sys.version.split()[0] + '\n' + '\n'.join(PINS) + '\n',
        encoding='utf-8-sig')


def create_windows_icon(source, target):
    from PIL import Image
    with Image.open(source) as image:
        icon = image.convert('RGBA')
    if icon.width != icon.height or icon.width < 128:
        raise ValueError('App icon source must be square and at least 128 pixels.')
    if icon.width < 256:
        icon = icon.resize((256,256), Image.Resampling.LANCZOS)
    icon.save(target, format='ICO', sizes=[(16,16),(24,24),(32,32),(48,48),(64,64),(128,128),(256,256)])


def application_assets(root):
    # Only indexed Susu images; an untracked recording or route must not sneak
    # into either the editable runtime or the onefile EXE's embedded data.
    paths = subprocess.check_output(['git', '-C', str(root), 'ls-files', '-z', '--',
                                     'assets/susu/*.webp']).decode('utf-8').split('\0')
    assets = ['assets/map.png', 'assets/map-source.json', 'assets/app-icon.ico',
              'assets/app-icon.png', 'assets/susu/catalog.json.gz', 'assets/susu/NOTICE.md',
              *THEME_ASSETS]
    if not any(paths):
        raise ValueError('No indexed Susu maps/icons. Build from the Git worktree.')
    for name in assets + [p for p in paths if p]:
        path = root / name
        if path.resolve() != path or not path.is_file():
            raise ValueError(f'Missing or redirected application asset: {name}')
        yield Path(name)


def locked_artifacts(root):
    # The release build runs under -I, so Python deliberately omits the
    # script directory. Import only from this known, project-owned path.
    from importlib.util import module_from_spec, spec_from_file_location
    spec = spec_from_file_location('_atlas_build_lock', ROOT / 'tools/loftr_requirements_lock.py')
    parser = module_from_spec(spec)
    sys.modules[spec.name] = parser
    spec.loader.exec_module(parser)
    # Shared wheels/checkpoint appear in both profiles; GPU and CPU torch have
    # the same package name but distinct versions, URLs and content hashes.
    unique = {}
    for filename in (LOCK, CPU_LOCK):
        for item in parser.load_lock(root / filename):
            if unique.setdefault(item.sha256, item) != item:
                raise ValueError(f'Conflicting metadata for shared download: {item.sha256}')
    return tuple(unique.values())


def validate_installer_script(path):
    """Fail closed: Windows PowerShell 5.1 reads BOM-less scripts as ANSI."""
    raw = path.read_bytes()
    text = raw.decode('utf-8-sig')
    if not text.isascii() and not raw.startswith(b'\xef\xbb\xbf'):
        raise ValueError('Install-LoFTR.ps1 needs a UTF-8 BOM for non-ASCII text')
    host = Path(os.environ['SystemRoot']) / 'System32/WindowsPowerShell/v1.0/powershell.exe'
    result = subprocess.run([str(host), '-NoLogo', '-NoProfile', '-NonInteractive', '-Command',
                             "if ($PSVersionTable.PSVersion.ToString(2) -ne '5.1') { exit 2 }; "
                             "$errs=$null; $tok=$null; [void][Management.Automation.Language.Parser]::"
                             "ParseFile($env:ATLAS_VALIDATE_PS1,[ref]$tok,[ref]$errs); "
                             "if ($errs.Count) { $errs | Out-String | Write-Output; exit 1 }"],
                            env=dict(os.environ, ATLAS_VALIDATE_PS1=str(path.resolve())),
                            capture_output=True, text=True, errors='replace')
    if result.returncode:
        raise ValueError(f'Windows PowerShell 5.1 parser rejected installer: {result.stdout}{result.stderr}')


def package_release(root, work, out):
    expected = (out / f'AzurPromilia-LoFTR-Installer-{VERSION}.zip',
                out / f'SHA256SUMS-v{VERSION}.txt')
    collisions = [path for path in expected if path.exists()]
    if collisions:
        raise FileExistsError('Versioned release output already exists: ' + ', '.join(map(str, collisions)))
    locked = locked_artifacts(root)
    archive = work / f'AzurPromilia-LoFTR-Installer-{VERSION}.zip'
    with zipfile.ZipFile(archive, 'w', zipfile.ZIP_DEFLATED, compresslevel=6) as bundle:
        for name in (NAME, TRIAL):
            exe = work / 'dist' / (name + '.exe')
            bundle.write(exe, exe.name, compress_type=zipfile.ZIP_STORED)
        for name in INSTALL_FILES:
            bundle.write(root / name, name)
        for rel in [*(Path(m + '.py') for m in MODULES), *application_assets(root)]:
            bundle.write(root / rel, Path('loftr-runtime') / rel)
        for name in WGC_RUNTIME:
            bundle.write(work / 'capture-wheel' / name, 'loftr-runtime/' + name)
        for notice in sorted((work / 'NOTICES').rglob('*')):
            if notice.is_file():
                bundle.write(notice, notice.relative_to(work))
    if archive.stat().st_size >= 2**31:
        raise ValueError('Release ZIP exceeds the GitHub per-asset limit.')
    with zipfile.ZipFile(archive) as bundle:
        # Parse the exact archived bytes, never just an earlier source snapshot.
        with tempfile.TemporaryDirectory(dir=work) as tmp:
            installer = Path(bundle.extract('Install-LoFTR.ps1', tmp))
            validate_installer_script(installer)
        corrupt = bundle.testzip()
        if corrupt is not None:
            raise ValueError(f'Release ZIP failed CRC validation: {corrupt}')
    sums = work / f'SHA256SUMS-v{VERSION}.txt'
    sums.write_text(f'{digest(archive)}  {archive.name}\n'
                    + '# External install-time downloads (not ZIP members): bytes, SHA-256, URL\n'
                    + ''.join(f'# {a.size} {a.sha256} {a.url}\n' for a in locked), encoding='ascii')
    out.mkdir(parents=True, exist_ok=True)
    for artifact in (archive, sums):
        with artifact.open('rb') as src, (out / artifact.name).open('xb') as dst:
            shutil.copyfileobj(src, dst)


def build(work, caches, python_runtime_root, *, capture_wheel, output):
    notices = work / 'NOTICES'
    collect_notices(notices, python_runtime_root)
    capture = work / 'capture-wheel'
    stage_capture_wheel(capture_wheel, capture, notices)
    # Stage the allowlisted assets once to keep the Windows command line short.
    data = work / 'data'
    for rel in application_assets(ROOT):
        (data / rel).parent.mkdir(parents=True, exist_ok=True)
        shutil.copy2(ROOT / rel, data / rel)
    args = [sys.executable, '-B', '-I', '-m', 'PyInstaller', '--onefile', '--windowed', '--disable-windowed-traceback',
            '--noupx', '--uac-admin', '--name', NAME, '--specpath', str(work), '--distpath', str(work / 'dist'),
            '--workpath', str(work / 'build'), '--add-data', f'{notices}:NOTICES',
            '--paths', str(capture), '--hidden-import', 'windows_capture.windows_capture']
    icon_path = work / 'app.ico'
    create_windows_icon(ROOT / 'assets/app-icon.png', icon_path)
    args.extend(['--icon', str(icon_path), '--add-data', f'{data / "assets"}:assets'])
    subprocess.run(args + [str(ROOT / 'app.py')], cwd=work, check=True)
    subprocess.run([sys.executable, '-B', '-I', '-m', 'PyInstaller', '--onefile', '--windowed', '--disable-windowed-traceback', '--noupx',
                    '--uac-admin', '--name', TRIAL, '--icon', str(icon_path), '--specpath', str(work),
                    '--distpath', str(work / 'dist'), '--workpath', str(work / 'build'),
                    str(ROOT / 'loftr_launcher.pyw')], cwd=work, check=True)
    collect_external_notices(notices / 'install-time', caches, python_runtime_root)
    package_release(ROOT, work, output)


if __name__ == '__main__':
    if os.name != 'nt' or sys.maxsize < 2**32 or sys.version_info[:3] != (3, 14, 3):
        raise SystemExit('Use Windows x64 CPython 3.14.3 with Tk.')
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--notice-cache', type=Path, nargs='+', required=True,
                        help='directories or individual archives containing locked dependency licenses')
    parser.add_argument('--python-runtime-license-root', type=Path, required=True,
                        help='verified installed CPython 3.12.10 root with python.exe, python312.dll and official LICENSE.txt')
    parser.add_argument('--isolated-build', type=Path, help=argparse.SUPPRESS)
    parser.add_argument('--capture-wheel', type=Path, required=True, help=f'locally vetted {WGC_WHEEL}')
    parser.add_argument('--release-output', type=Path, required=True, help='separate local test output directory')
    options = parser.parse_args()
    caches = [p.resolve() for p in options.notice_cache]
    if options.isolated_build:
        build(options.isolated_build.resolve(), caches, options.python_runtime_license_root.resolve(),
              capture_wheel=options.capture_wheel.resolve(), output=options.release_output.resolve())
    else:
        work = Path(tempfile.mkdtemp(prefix='azur-atlas-build-'))
        print(f'Build directory (recyclable): {work}', flush=True)
        venv = work / 'venv'
        subprocess.run(['uv', 'venv', '--python', sys.executable, str(venv)], check=True)
        python = venv / 'Scripts/python.exe'
        subprocess.run(['uv', 'pip', 'install', '--python', str(python), '--only-binary', ':all:', *PINS], check=True)
        subprocess.run([str(python), '-I', __file__, '--isolated-build', str(work),
                        '--notice-cache', *map(str, caches), '--python-runtime-license-root',
                        str(options.python_runtime_license_root.resolve()), '--capture-wheel',
                        str(options.capture_wheel.resolve()), '--release-output',
                        str(options.release_output.resolve())], check=True)
