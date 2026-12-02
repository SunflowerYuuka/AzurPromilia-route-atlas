"""Select a verified, installer-owned runtime. Never import ML in the launcher."""
from dataclasses import dataclass
import hashlib
import json
import os
from pathlib import Path
import re
import stat
import subprocess

CHECKPOINT_SHA256 = '21f5bec5968178e8bc8b7633441836fe5de4f47d861dd2cd7dc38e271b0479ec'
INSTALL = '请从完整解压的发布包重新运行 Install-LoFTR.cmd。'
ROOT = Path('AzurPromiliaNavigator-LoFTR') / 'runtime'


@dataclass(frozen=True)
class RuntimeManifest:
    root: Path
    python: Path
    site_packages: Path
    checkpoint: Path


def payload_paths(release, frozen):
    return ((release / 'loftr-runtime' if frozen else release) / 'app.py',
            release / 'requirements-loftr-win.txt')


def _sha(path):
    with path.open('rb') as stream:
        return hashlib.file_digest(stream, 'sha256').hexdigest()


def _plain(path):
    info = path.lstat()
    if stat.S_ISLNK(info.st_mode) or getattr(info, 'st_file_attributes', 0) & stat.FILE_ATTRIBUTE_REPARSE_POINT:
        raise ValueError(f'运行时不能使用链接或重解析点: {path}')


def load_installed_runtime(root, lock_path):
    """Derive every executable/model path locally; never follow paths in metadata."""
    root = Path(root)
    try:
        for path in (root.parent, root, root / 'active.json'):
            _plain(path)
        active = json.loads((root / 'active.json').read_text('utf-8-sig'))
        if not isinstance(active, dict) or type(active.get('format')) is not int or active['format'] != 1:
            raise ValueError('未知的运行时清单格式')
        name = active.get('build')
        if (not isinstance(name, str) or not re.fullmatch(r'[a-zA-Z0-9][a-zA-Z0-9._-]{0,127}', name)
                or name.endswith('.') or re.fullmatch(r'CON|NUL|AUX|PRN|(?:COM|LPT)[0-9]',
                                                       name.split('.')[0], re.I)):
            raise ValueError('运行时清单中的版本目录无效')
        if active.get('lock_sha256') != _sha(lock_path):
            raise ValueError('运行时清单与当前发布包的 SHA-256 不匹配')
        builds = root / 'builds'
        build = builds / name
        python = build / 'pythonw.exe'
        site = build / 'Lib' / 'site-packages'
        checkpoint = build / 'models' / 'loftr_outdoor.ckpt'
        for path in (builds, build, python, site.parent, site, checkpoint.parent, checkpoint):
            _plain(path)
        if not (python.is_file() and site.is_dir() and checkpoint.is_file()):
            raise ValueError('私有 Python 或模型文件不完整')
        if _sha(checkpoint) != CHECKPOINT_SHA256:
            raise ValueError('LoFTR 模型的 SHA-256 校验失败')
        return RuntimeManifest(root, python, site, checkpoint)
    except (ValueError, OSError) as exc:
        raise RuntimeError(f'{exc}\n{INSTALL}') from exc


class StartupCancelled(Exception):
    pass


def choose_compute_device(cuda_probe, prompt):
    try:
        if cuda_probe() is False:
            raise RuntimeError('此设备不支持 CUDA')
    except RuntimeError as exc:
        if prompt(f'CUDA 模型自检未通过：{exc}\n\n切换到 CPU 实验模式？速度较慢，不能实时导航。取消将退出。'):
            return 'cpu'
        raise StartupCancelled from None
    return 'cuda'


# -I and -S ignore host Python/user site/registry paths in conjunction with
# the installer's _pth file. Set the search list explicitly even without it.
_CHILD = '''import sys
from pathlib import Path
build = Path(sys.executable).parent
script = Path(sys.argv[1])
sys.path[:] = [str(build / p) for p in ('Lib', 'DLLs', '.', 'Lib/site-packages')] + [str(script.parent)]
sys.argv[:] = [str(script)]
import runpy
runpy.run_path(str(script), run_name='__main__')
'''


def _environment(runtime, device):
    env = {k: v for k, v in os.environ.items() if not k.upper().startswith(('PYTHON', '_PYI_', 'CONDA_'))
           and k.upper() not in {'TCL_LIBRARY', 'TK_LIBRARY', 'TCLLIBPATH', 'VIRTUAL_ENV', 'CUDA_PATH', 'CUDA_HOME'}}
    build = runtime.python.parent
    windows = Path(env.get('SystemRoot') or env.get('SYSTEMROOT') or 'C:/Windows')
    env.update(PATH=os.pathsep.join(map(str, (build, build / 'DLLs', windows / 'System32', windows))),
               AZUR_LOFTR_WEIGHTS=str(runtime.checkpoint), AZUR_LOFTR_DEVICE=device,
               AZUR_NAV_DATA=str(runtime.root.parent))
    return env


def launch(runtime, app, prompt, *, run=subprocess.run):
    """Probe in a disposable process. A failed/cancelled probe never starts the UI."""
    probe_script = app.with_name('loftr_preflight.py')
    if not (app.is_file() and probe_script.is_file()):
        raise RuntimeError(f'缺少随包提供的 LoFTR 应用。{INSTALL}')

    def invoke(script, device, **kwargs):
        cmd = [str(runtime.python), '-I', '-S', '-B', '-X', 'utf8', '-c', _CHILD, str(script)]
        return run(cmd, cwd=runtime.python.parent, env=_environment(runtime, device),
                   creationflags=getattr(subprocess, 'CREATE_NO_WINDOW', 0), stdin=subprocess.DEVNULL,
                   stdout=subprocess.DEVNULL, **kwargs)

    def probe(device):
        try:
            result = invoke(probe_script, device, timeout=180, stderr=subprocess.PIPE)
        except subprocess.TimeoutExpired as exc:
            raise RuntimeError(f'{device.upper()} 自检超时') from exc
        if result.returncode:
            reason = (result.stderr or b'').decode('utf-8', 'replace').strip().splitlines()
            raise RuntimeError(f'{device.upper()}: {reason[-1][:500] if reason else result.returncode}')

    try:
        device = choose_compute_device(lambda: probe('cuda'), prompt)
    except StartupCancelled:
        return 0
    if device == 'cpu':
        probe('cpu')
    result = invoke(app, device, stderr=subprocess.DEVNULL)
    if result.returncode:
        raise RuntimeError(f'LoFTR 导航已退出（错误代码 {result.returncode}）。{INSTALL}')
    return 0
