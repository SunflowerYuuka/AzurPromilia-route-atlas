"""Build the portable x64 release. Run on Windows with uv and CPython 3.14.3 + Tk:
    uv run --no-project --python 3.14.3 --script tools/build_windows.py
The outer interpreter needs only the standard library. Temporary build trees can
be recycled after the build. Only the EXE, public notices and hashes are shipped.
"""
import hashlib
import os
import shutil
import subprocess
import sys
import tempfile
import zipfile
from importlib import metadata
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
NAME = 'AzurPromilia-Route-Atlas-Windows-x64'
PINS = ('pyinstaller==6.22.3', 'pyinstaller-hooks-contrib==2026.10',
        'numpy==2.5.5', 'pillow==13.0.0', 'opencv-python==5.1.0.95',
        'altgraph==0.17.5', 'packaging==26.4', 'pefile==2024.8.26',
        'pywin32-ctypes==0.2.3', 'setuptools==84.2.1')


def digest(path):
    with path.open('rb') as stream:
        return hashlib.file_digest(stream, 'sha256').hexdigest()


def collect_notices(folder):
    folder.mkdir()
    shutil.copy2(ROOT / 'assets/susu/NOTICE.md', folder / 'Susu-Map.md')
    shutil.copy2(Path(sys.base_prefix) / 'LICENSE.txt', folder / 'CPython.txt')
    tk_license = next(Path(sys.base_prefix).glob('tcl/tk*/license.terms'))
    shutil.copy2(tk_license, folder / 'Tk-license.terms')
    for name in ('numpy', 'pillow', 'opencv-python', 'pyinstaller'):
        dist = metadata.distribution(name)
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


def build(work):
    notices = work / 'NOTICES'
    collect_notices(notices)
    assets = ROOT / 'assets'
    args = [sys.executable, '-I', '-m', 'PyInstaller', '--onefile', '--windowed',
            '--noupx', '--name', NAME, '--specpath', str(work), '--distpath', str(work / 'dist'),
            '--workpath', str(work / 'build'), '--add-data', f'{notices}:NOTICES']
    icon_path = work / 'app.ico'
    create_windows_icon(ROOT / 'assets/app-icon.png', icon_path)
    args.extend(['--icon', str(icon_path)])
    for source, dest in [('susu', 'assets/susu'), ('map.png', 'assets'), ('map-source.json', 'assets')]:

        args.extend(['--add-data', f'{assets / source}:{dest}'])
    subprocess.run(args + [str(ROOT / 'app.py')], cwd=work, check=True)
    exe = work / 'dist' / (NAME + '.exe')
    trial_name = 'AzurPromilia-LoFTR-Trial'
    subprocess.run([sys.executable,'-I','-m','PyInstaller','--onefile','--windowed','--noupx',
                    '--name',trial_name,'--icon',str(icon_path),'--specpath',str(work),'--distpath',str(work/'dist'),
                    '--workpath',str(work/'build'),str(ROOT/'loftr_launcher.pyw')],cwd=work,check=True)
    trial = work / 'dist' / (trial_name+'.exe')
    archive = work / (NAME + '.zip')
    with zipfile.ZipFile(archive, 'w', zipfile.ZIP_DEFLATED, compresslevel=6) as bundle:
        bundle.write(exe, exe.name, compress_type=zipfile.ZIP_STORED)
        bundle.write(trial, trial.name, compress_type=zipfile.ZIP_STORED)
        runtime = Path('loftr-runtime')
        for module in ('app','routes','route_symbols','exploration','point_editor','settings_ui','susu_ui','susu_data','overlay','theme','marker_style','susu_tracker','vision','sift_candidates','dense_verify'):
            bundle.write(ROOT/(module+'.py'),runtime/(module+'.py'))
        for asset in [assets/'map.png',assets/'map-source.json',*(assets/'susu').rglob('*')]:
            if asset.is_file(): bundle.write(asset,runtime/asset.relative_to(ROOT))
        bundle.write(ROOT/'README.md','README.md')
        for path in sorted(notices.rglob('*')):
            if path.is_file():
                bundle.write(path, path.relative_to(work))
    out = ROOT / 'release'
    out.mkdir(exist_ok=True)
    for path in (exe, archive):
        shutil.copy2(path, out / path.name)
    (out / 'SHA256SUMS.txt').write_text(''.join(f'{digest(p)}  {p.name}\n' for p in (exe, archive)), encoding='ascii')


if __name__ == '__main__':
    if os.name != 'nt' or sys.maxsize < 2**32 or sys.version_info[:3] != (3, 14, 3):
        raise SystemExit('Use Windows x64 CPython 3.14.3 with Tk.')
    if len(sys.argv) == 3 and sys.argv[1] == '--isolated-build':
        build(Path(sys.argv[2]).resolve())
    else:
        work = Path(tempfile.mkdtemp(prefix='azur-atlas-build-'))
        print(f'Build directory (recyclable): {work}', flush=True)
        venv = work / 'venv'
        subprocess.run(['uv', 'venv', '--python', sys.executable, str(venv)], check=True)
        python = venv / 'Scripts/python.exe'
        subprocess.run(['uv', 'pip', 'install', '--python', str(python), '--only-binary', ':all:', *PINS], check=True)
        subprocess.run([str(python), '-I', __file__, '--isolated-build', str(work)], check=True)
