"""Validate and launch either an installer-owned runtime or an explicitly enrolled interpreter."""
from dataclasses import dataclass
import hashlib
import json
import os
from pathlib import Path
import re
import stat
import subprocess
import uuid

CHECKPOINT_SHA256 = '21f5bec5968178e8bc8b7633441836fe5de4f47d861dd2cd7dc38e271b0479ec'
# v0.2.1 released ZIP and the identical LF source checkout. Independent of
# which profile a newer installer has selected or shipped.
LEGACY_LOCKS = {'00aca214ba886c4d505606f23e168cf2f0e7d9c3222446185f2cd99966408828',
                '5b2b57e9453e0c067dfebd85a2f1ef04d3bf5459c7f7b68a59b76973194062e6'}
INSTALL = '请从完整解压的发布包重新运行 Install-LoFTR.cmd。'
ROOT = Path('AzurPromiliaNavigator-LoFTR') / 'runtime'
MODEL = Path('models') / 'loftr_outdoor.ckpt'


@dataclass(frozen=True)
class RuntimeManifest:
    root: Path
    python: Path
    site_packages: Path
    checkpoint: Path
    external: bool = False
    cpu_only: bool = False


def payload_paths(release, frozen):
    return ((release / 'loftr-runtime' if frozen else release) / 'app.py',
            release / 'requirements-loftr-win.txt')


def _sha(path):
    digest = hashlib.sha256()
    with path.open('rb') as stream:
        for block in iter(lambda: stream.read(1 << 20), b''):
            digest.update(block)
    return digest.hexdigest()


def _plain(path, missing_ok=False):
    """Reject aliases/junctions at every component, including on a future write path."""
    if not path.is_absolute() or path.anchor.startswith('\\\\'):
        raise ValueError(f'需要本机绝对路径: {path}')
    for part in path.parts[1:]:
        if (part in {'.', '..'} or part.endswith((' ', '.')) or re.search(r'[<>:"|?*\x00-\x1f]', part)
                or re.fullmatch(r'(?:CON|NUL|AUX|PRN|CONIN\$|CONOUT\$|(?:COM|LPT)[0-9¹²³]) *(?:\..*)?', part, re.I)):
            raise ValueError(f'无效的路径: {path}')
    for item in (*reversed(path.parents), path):
        try:
            info = item.lstat()
        except FileNotFoundError:
            if missing_ok:
                return
            raise
        if stat.S_ISLNK(info.st_mode) or getattr(info, 'st_file_attributes', 0) & stat.FILE_ATTRIBUTE_REPARSE_POINT:
            raise ValueError(f'运行时不能使用链接或重解析点: {item}')


def user_root(local=None):
    local = local or os.environ.get('LOCALAPPDATA')
    if not local or not Path(local).is_absolute():
        raise RuntimeError(f'找不到本机用户数据目录。{INSTALL}')
    return Path(local) / ROOT


def _verified_model(path):
    _plain(path)
    if not path.is_file() or _sha(path) != CHECKPOINT_SHA256:
        raise ValueError(f'LoFTR 模型的 SHA-256 校验失败: {path}')
    return path


def _external_layout(python):
    _plain(python)
    if not python.is_file() or python.name.lower() != 'python.exe':
        raise ValueError('请选择受信任环境的 python.exe')
    prefix = python.parent.parent if python.parent.name.lower() == 'scripts' else python.parent
    site = prefix / 'Lib' / 'site-packages'
    _plain(site)
    if not site.is_dir():
        raise ValueError(f'找不到环境的 site-packages: {site}')
    return site


def _receipt(python):
    return {'python': str(python), 'sha256': _sha(python)}


def _receipt_path(root, record):
    key = hashlib.sha256(json.dumps(record, sort_keys=True).encode('ascii')).hexdigest()
    return root / 'trusted' / (key + '.json')


def _load_private(root, lock_path, active):
    name = active.get('build')
    if not isinstance(name, str) or not re.fullmatch(r'[a-zA-Z0-9][a-zA-Z0-9._-]{0,127}', name):
        raise ValueError('运行时清单中的版本目录无效')
    digest = active.get('lock_sha256')
    known = dict.fromkeys(LEGACY_LOCKS, 'cuda')
    for lock, profile in ((lock_path, 'cuda'), (lock_path.with_name('requirements-loftr-cpu-win.txt'), 'cpu')):
        if lock.is_file():
            known[_sha(lock)] = profile
    if not isinstance(digest, str) or digest not in known:
        raise ValueError('运行时清单与受支持的发布包 SHA-256 不匹配')
    build = root / 'builds' / name
    python = build / 'pythonw.exe'
    site = build / 'Lib' / 'site-packages'
    for path in (python, site):
        _plain(path)
    if not (python.is_file() and site.is_dir()):
        raise ValueError('私有 Python 不完整')
    return RuntimeManifest(root, python, site, _verified_model(build / MODEL), cpu_only=(known[digest] == 'cpu'))


def load_installed_runtime(root, lock_path):
    """Format 1 never follows metadata paths; format 2 needs a matching explicit enrollment."""
    root = Path(root)
    try:
        pointer = root / 'active.json'
        _plain(pointer)
        active = json.loads(pointer.read_text('utf-8-sig'))
        if isinstance(active, dict) and type(active.get('format')) is int:
            if active['format'] == 1:
                return _load_private(root, Path(lock_path), active)
            if active['format'] == 2 and isinstance(active.get('python'), str):
                python = Path(active['python'])
                site = _external_layout(python)
                record = _receipt(python)
                receipt = _receipt_path(root, record)
                _plain(receipt)
                if json.loads(receipt.read_text('utf-8')) != record:
                    raise ValueError('外部环境授权记录无效，请重新确认')
                return RuntimeManifest(root, python, site, _verified_model(root / MODEL), True)
        raise ValueError('未知的运行时清单格式')
    except (ValueError, OSError) as exc:
        raise RuntimeError(f'{exc}\n{INSTALL}') from exc


def external_candidate(root, python, lock_path, weights=None):
    """Read-only: inspect exactly the chosen environment and known private model locations."""
    site = _external_layout(python)
    _plain(root, missing_ok=True)
    if weights is not None:
        checkpoint = _verified_model(weights)
    else:
        candidates = [root / MODEL, root / 'cache' / CHECKPOINT_SHA256]
        # A legacy build may own the only local copy of the model.
        try:
            installed = load_installed_runtime(root, lock_path)
        except RuntimeError:
            pass
        else:
            candidates.insert(0, installed.checkpoint)
        for path in candidates:
            _plain(path, missing_ok=True)
            if path.is_file():
                checkpoint = _verified_model(path)
                break
        else:
            raise ValueError('缺少已校验的本地 LoFTR 权重；请指定官方模型或选择私有安装。')
    return RuntimeManifest(root, python, site, checkpoint, True)


def _publish(path, writer):
    _plain(path, missing_ok=True)
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_name(uuid.uuid4().hex + '.part')
    with tmp.open('xb') as stream:
        writer(stream)
        stream.flush()
        os.fsync(stream.fileno())
    os.replace(tmp, path)


def _write_json(path, value):
    _publish(path, lambda stream: stream.write(json.dumps(value, sort_keys=True).encode('ascii')))


def register_external(runtime):
    """Called only after the installer obtains opt-in and the real probe succeeds."""
    if not runtime.external or runtime.root != user_root():
        raise ValueError('只能注册到当前用户的专用运行时目录')
    record = _receipt(runtime.python)
    _verified_model(runtime.checkpoint)
    target = runtime.root / MODEL
    _plain(target, missing_ok=True)
    if target.exists():
        _verified_model(target)
    else:
        def copy_verified(stream):
            with runtime.checkpoint.open('rb') as src:
                digest = hashlib.sha256()
                for block in iter(lambda: src.read(1 << 20), b''):
                    digest.update(block)
                    stream.write(block)
                if digest.hexdigest() != CHECKPOINT_SHA256:
                    raise ValueError('模型复制期间 SHA-256 发生变化')
        _publish(target, copy_verified)
    _write_json(_receipt_path(runtime.root, record), record)
    _write_json(runtime.root / 'active.json', {'format': 2, 'python': str(runtime.python)})


class StartupCancelled(Exception):
    pass


def choose_compute_device(cuda_probe, prompt):
    try:
        if cuda_probe() is False:
            raise RuntimeError('此设备不支持 CUDA')
    except RuntimeError:
        if prompt('CUDA 模型自检未通过。\n\n切换到 CPU 实验模式？速度较慢，不能实时导航。取消将退出。'):
            return 'cpu'
        raise StartupCancelled from None
    return 'cuda'


# Do not execute site.py, .pth scripts, activation scripts or usercustomize.
# For a venv the base provides the stdlib, NOT the trusted environment's packages.
_CHILD = '''import os, sys
from pathlib import Path
build = Path(sys.executable).parent
script = Path(sys.argv[1])
site = os.environ.get('AZUR_LOFTR_EXTERNAL_SITE')
base = Path(sys.base_prefix) if site else build
sys.path[:] = [str(base / p) for p in ('Lib', 'DLLs', '.', f'python{sys.version_info.major}{sys.version_info.minor}.zip')] + [str(script.parent), site or str(build / 'Lib/site-packages')]
if site and os.name == 'nt':
    dll = Path(site).parents[1] / 'Library/bin'
    if dll.is_dir():
        _dll_handle = os.add_dll_directory(str(dll))
sys.argv[:] = [str(script)]
import runpy
runpy.run_path(str(script), run_name='__main__')
'''


def _environment(runtime, device):
    env = {k: v for k, v in os.environ.items() if not k.upper().startswith(('PYTHON', '_PYI_', 'CONDA_', 'AZUR_LOFTR_', 'TORCH_', 'TORCHINDUCTOR_', 'OPENCV_', 'CUDA_'))
           and k.upper() not in {'TCL_LIBRARY', 'TK_LIBRARY', 'TCLLIBPATH', 'VIRTUAL_ENV', 'QT_PLUGIN_PATH', '__PYVENV_LAUNCHER__'}}
    build = runtime.python.parent
    windows = Path(env.get('SystemRoot') or env.get('SYSTEMROOT') or 'C:/Windows')
    dirs = [build, build / 'DLLs']
    if runtime.external:
        prefix = runtime.site_packages.parents[1]
        dirs += [prefix, prefix / 'DLLs', prefix / 'Library/bin']
        env['AZUR_LOFTR_EXTERNAL_SITE'] = str(runtime.site_packages)
        for var, folder in [('TCL_LIBRARY', 'tcl8.6'), ('TK_LIBRARY', 'tk8.6')]:
            local = prefix / 'Library/lib' / folder
            if local.is_dir():
                env[var] = str(local)
    env.update(PATH=os.pathsep.join(map(str, [*dirs, windows / 'System32', windows])),
               AZUR_LOFTR_WEIGHTS=str(runtime.checkpoint), AZUR_LOFTR_DEVICE=device,
               AZUR_NAV_DATA=str(runtime.root.parent))
    return env


def _invoke(runtime, script, device, run, **kwargs):
    cmd = [str(runtime.python), '-I', '-S', '-B', '-X', 'utf8', '-c', _CHILD, str(script)]
    return run(cmd, cwd=runtime.python.parent, env=_environment(runtime, device),
               creationflags=getattr(subprocess, 'CREATE_NO_WINDOW', 0), stdin=subprocess.DEVNULL,
               stdout=subprocess.DEVNULL, **kwargs)


def probe_runtime(runtime, app, prompt, *, run=subprocess.run):
    probe_script = app.with_name('loftr_preflight.py')
    if not (app.is_file() and probe_script.is_file()):
        raise RuntimeError(f'缺少随包提供的 LoFTR 应用。{INSTALL}')
    def probe(device):
        try:
            result = _invoke(runtime, probe_script, device, run, timeout=180, stderr=subprocess.PIPE)
        except subprocess.TimeoutExpired as exc:
            raise RuntimeError(f'{device.upper()} 自检超时') from exc
        if result.returncode:
            reason = (result.stderr or b'').decode('utf-8', 'replace').strip().splitlines()
            raise RuntimeError(f'{device.upper()}: {reason[-1][:500] if reason else result.returncode}')
    # A verified private CPU lock represents the user's explicit install choice.
    # Still run the full CPU probe; only CUDA/external runtimes need fallback consent.
    device = 'cpu' if runtime.cpu_only else choose_compute_device(lambda: probe('cuda'), prompt)
    if device == 'cpu':
        probe('cpu')
    return device


class LaunchError(RuntimeError):
    """Distinguish probe failure from launching/running the real app."""
    def __init__(self, stage, message):
        super().__init__(message)
        self.stage = stage


def launch(runtime, app, prompt, *, run=subprocess.run):
    """Probe in a disposable process. A failed/cancelled probe never starts the UI."""
    try:
        device = probe_runtime(runtime, app, prompt, run=run)
    except StartupCancelled:
        return 0
    except Exception as exc:
        raise LaunchError('loftr.probe', str(exc)) from exc
    try:
        result = _invoke(runtime, app, device, run, stderr=subprocess.DEVNULL)
        if result.returncode:
            raise RuntimeError(f'LoFTR 导航已退出（错误代码 {result.returncode}）。{INSTALL}')
    except Exception as exc:
        raise LaunchError('loftr.child', 'LoFTR 导航无法启动或意外退出。') from exc
    return 0
