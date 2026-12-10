"""Second installer stage, run by the newly extracted private CPython (no pip)."""
from concurrent.futures import ThreadPoolExecutor
from contextlib import contextmanager
from dataclasses import dataclass
from http.client import HTTPException
from email.parser import BytesParser
import argparse
import base64
import csv
import hashlib
import io
from html.parser import HTMLParser
import json
import os
from pathlib import Path
import re
import shutil
import stat
import subprocess
import sys
import threading
import time
from urllib.parse import unquote, urldefrag, urljoin, urlsplit
from urllib.request import build_opener, HTTPRedirectHandler, ProxyHandler, Request
from uuid import uuid4
import zipfile

CHUNK = 1024 * 1024
HF_REDIRECTS = {'huggingface.co', 'cdn-lfs.huggingface.co', 'cdn-lfs.hf.co',
                'cdn-lfs-us-1.hf.co', 'cas-bridge.xethub.hf.co', 'us.aws.cdn.hf.co'}
MODEL_PATH = '/kornia/loftr/resolve/ccc5764ce31dc3f36622379a598f7bea239e2e44/loftr_outdoor.ckpt'
OFFICIAL_MODEL = 'https://huggingface.co' + MODEL_PATH
MIRROR_MODEL = 'https://hf-mirror.com' + MODEL_PATH
CVUT_MODEL = 'https://cmp.felk.cvut.cz/~mishkdmy/models/loftr_outdoor.ckpt'
ALTERNATES = {'cvut': CVUT_MODEL, 'hf-mirror': MIRROR_MODEL}
CHECKPOINT_SOURCES = ('official', 'cvut', 'hf-mirror', 'official-then-cvut', 'official-then-hf-mirror', 'auto')
# Preset, reviewed HTTPS origins. Only exact lock-matched files are fetched from them.
TRUSTED_PYPI_MIRRORS = (
    ('TUNA', 'https://pypi.tuna.tsinghua.edu.cn/simple'),
    ('USTC', 'https://mirrors.ustc.edu.cn/pypi/simple'),
    ('Aliyun', 'https://mirrors.aliyun.com/pypi/simple'),
    ('Huawei', 'https://repo.huaweicloud.com/repository/pypi/simple'),
)
TRUSTED_MODEL_MIRRORS = (
    ('HF-Mirror', MIRROR_MODEL),
    ('CVUT', CVUT_MODEL),
)
# Only the measured CUDA 12.6 wheel has reviewed mainland copies; the same filename
# is served under each mirror's own path. Every byte is still checked against the lock.
OFFICIAL_TORCH_CUDA = ('https://download-r2.pytorch.org/whl/cu126/'
                       'torch-2.13.0%2Bcu126-cp312-cp312-win_amd64.whl')
TORCH_MIRRORS = {
    'cu126': (
        ('Aliyun', 'https://mirrors.aliyun.com/pytorch-wheels/cu126/'
                   'torch-2.13.0%2Bcu126-cp312-cp312-win_amd64.whl'),
        ('SJTU', 'https://mirror.sjtu.edu.cn/pytorch-wheels/cu126/'
                 'torch-2.13.0%2Bcu126-cp312-cp312-win_amd64.whl'),
    ),
}
# Measured host pairs for the one authorised Torch hop: SJTU hands the same file to
# its object store. Nothing else may redirect a Torch download.
TORCH_HOPS = {(('mirror.sjtu.edu.cn', 443), ('s3.jcloud.sjtu.edu.cn', 443))}
# Exactly these measured mainland origins are fetched directly; everything else
# follows the installer's proxy choice, and a redirect re-decides per hop.
MAINLAND_HOSTS = frozenset({
    'mirrors.tuna.tsinghua.edu.cn', 'pypi.tuna.tsinghua.edu.cn', 'mirrors.ustc.edu.cn',
    'mirrors.nju.edu.cn', 'mirrors.aliyun.com', 'repo.huaweicloud.com',
    'mirror.sjtu.edu.cn', 's3.jcloud.sjtu.edu.cn',
})
# A bounded probe reads one small sample and never the whole artifact.
PROBE_BYTES = 64 * 1024
PROBE_WORKERS = 3
PROBE_TIMEOUT = 6.0
# Observed mirror routes: directly to Xet or through the official resolver to the AWS CDN.
MIRROR_REDIRECTS = {'huggingface.co', 'us.aws.cdn.hf.co', 'cas-bridge.xethub.hf.co'}
FORBIDDEN = re.compile(r'[<>:"\\|?*\x00-\x1f]|[. ]$|^(?:CON|PRN|AUX|NUL|CONIN\$|CONOUT\$|(?:COM|LPT)[0-9¹²³]) *(?:\.|$)', re.I)


@dataclass(frozen=True)
class WheelEntry:
    source: str
    destination: Path


@dataclass(frozen=True)
class InstallPlan:
    network_requests: int
    create_staging: bool


def install_plan(*, confirmed, root, lock):
    return InstallPlan(len(lock) if confirmed else 0, bool(confirmed))


def origin(url):
    if any(c.isspace() or ord(c) < 32 or c == '\\' for c in url):
        raise ValueError('Unsafe HTTPS URL')
    p = urlsplit(url)
    if p.scheme != 'https' or not p.hostname or p.username is not None or p.password is not None:
        raise ValueError('Expected HTTPS URL without credentials')
    return p.hostname.lower(), p.port if p.port is not None else 443


def validate_mirror(url):
    host, port = origin(url)
    if port != 443 or host == 'files.pythonhosted.org':
        raise ValueError('Expected an HTTPS simple-index origin on port 443')
    parts = urlsplit(url)
    if parts.query or parts.fragment:
        raise ValueError('Simple index URL must not contain a query or fragment')
    path = parts.path.rstrip('/')
    if path not in ('', '/'):
        if path.split('/')[-1].lower() != 'simple':
            raise ValueError('Mirror path must be the PyPI simple-index root')
    return url.rstrip('/') + '/'


def validate_redirect(original, destination, source='pypi'):
    target = origin(destination)
    initial = origin(original)
    if target != initial:
        if source == 'torch' and target[1] == 443:
            # One measured hop, and only to the same mirrored path.
            if ((initial, target) in TORCH_HOPS
                    and urlsplit(destination).path == urlsplit(original).path):
                return destination
        allowed = set()
        if source == 'checkpoint' and target[1] == 443:
            if initial == ('huggingface.co', 443):
                allowed = HF_REDIRECTS
            elif original == MIRROR_MODEL:
                allowed = MIRROR_REDIRECTS
        if target[0] not in allowed:
            raise ValueError('Redirect changed the allowed HTTPS origin')
    return destination


def torch_mirrors(item):
    """Reviewed mirror copies of exactly one locked artifact, or no candidate.

    Identity is the lock's own source/name/version/URL, so a forged or remapped
    artifact can never borrow a mirror and the locked record is never edited.
    """
    if item.source != 'torch' or item.name != 'torch':
        return ()
    if item.version != '2.13.0+cu126' or item.url != OFFICIAL_TORCH_CUDA:
        return ()
    return tuple(TORCH_MIRRORS['cu126'])


class Links(HTMLParser):
    def __init__(self):
        super().__init__()
        self.hrefs = []

    def handle_starttag(self, tag, attrs):
        if tag == 'a':
            href = dict(attrs).get('href')
            if href:
                self.hrefs.append(href)


def index_link(index, html, filename):
    page = Links()
    page.feed(html)
    for href in page.hrefs:
        url = urldefrag(urljoin(index, href)).url
        if unquote(urlsplit(url).path.rsplit('/', 1)[-1]) == filename:
            return validate_redirect(index, url)
    raise ValueError(f'Mirror index does not list the pinned wheel: {filename}')


class InstallCancelled(RuntimeError):
    """The user declined the only remaining (official) source; nothing was changed."""


def _proxy_url(value):
    """Accept only the proxy form every layer can honour: an HTTP CONNECT proxy.

    Windows PowerShell 5.1 cannot negotiate TLS with the proxy itself, so an
    https:// proxy would work in urllib and fail in the same install later.
    Rejecting it here keeps the two stages on one protocol instead of failing
    halfway with a misleading network error.
    """
    text = str(value).strip()
    if not text:
        return ''
    parts = urlsplit(text)
    if parts.scheme not in ('http', 'https') or not parts.hostname:
        raise ValueError('代理地址必须是 http://host:port')
    if parts.username is not None or parts.password is not None:
        raise ValueError('代理地址不能包含凭据')
    if parts.path not in ('', '/') or parts.query or parts.fragment:
        raise ValueError('代理地址不能包含路径、查询或片段')
    if parts.scheme == 'https':
        raise ValueError('Windows PowerShell 5.1 不支持与代理之间再建立 TLS；请使用 http://host:port')
    host = parts.hostname
    if ':' in host:
        host = f'[{host}]'
    return f'http://{host}:{parts.port or 80}'


def proxy_settings():
    """Read only this process's proxy environment; never the Windows registry.

    An empty mapping is handed to ProxyHandler, which disables every proxy. That is
    how the installer's "force direct" choice is enforced for downloads and probes.
    """
    proxies = {}
    for scheme in ('http', 'https'):
        for name in (f'{scheme}_proxy', f'{scheme.upper()}_PROXY'):
            value = os.environ.get(name)
            if value:
                proxies[scheme] = value
                break
    if not proxies:
        # ALL_PROXY is the one variable a user-set proxy is most likely to live in.
        for name in ('all_proxy', 'ALL_PROXY'):
            value = os.environ.get(name)
            if value:
                proxies['http'] = proxies['https'] = value
                break
    if not proxies:
        return {}
    normalized = {scheme: _proxy_url(value) for scheme, value in proxies.items()}
    # One installer-only proxy serves both schemes unless the user set them differently.
    for scheme in ('http', 'https'):
        normalized.setdefault(scheme, next(iter(normalized.values())))
    return normalized


def is_mainland_origin(url):
    """True only for the measured mainland hosts; unknown origins are not assumed."""
    return urlsplit(url).hostname in MAINLAND_HOSTS


class RouteProxyHandler(ProxyHandler):
    """Route each request by its own destination, including after a redirect.

    urllib restarts the handler chain for a redirected request, so this is the one
    place that decides: a measured mainland origin is fetched directly even when a
    proxy was selected, and every other origin follows that selection.
    """

    def __init__(self, selected):
        super().__init__(selected)
        self.selected = dict(selected)

    def proxy_open(self, req, proxy, type):
        if is_mainland_origin(req.full_url):
            return None  # Fall through to the direct HTTP(S) handler.
        return super().proxy_open(req, proxy, type)


def build_installer_opener(*handlers, url=None):
    """One opener for probes and downloads, so both use the same proxy decision."""
    selected = proxy_settings()
    if url is not None and is_mainland_origin(url):
        selected = {}
    return build_opener(RouteProxyHandler(selected), *handlers)


def probe_speed(url, timeout=PROBE_TIMEOUT, source='pypi'):
    """Return bytes/second for a small ranged sample, or 0 when the probe fails.

    The probe reuses the download redirect policy, so a route it measures is one
    the download would actually accept; an unlisted hop scores 0 and is dropped.
    """
    request = Request(url, headers={'Accept': '*/*', 'Range': f'bytes=0-{PROBE_BYTES - 1}',
                                    'User-Agent': 'AzurPromilia-LoFTR-Installer/1'})
    try:
        with build_installer_opener(redirect_guard(url, source), url=url).open(request, timeout=timeout) as response:
            start = time.monotonic()
            deadline = start + timeout
            count = 0
            while count < PROBE_BYTES:
                # One total budget, not just a per-read socket timeout: a trickling
                # server must not stretch the whole probe round past its deadline.
                if time.monotonic() >= deadline:
                    break
                block = response.read(PROBE_BYTES - count)
                if not block:
                    break
                count += len(block)
            elapsed = min(time.monotonic() - start, timeout)
    except (OSError, HTTPException, ValueError):
        return 0.0
    return count / elapsed if count and elapsed > 0 else 0.0


def order_mirrors(candidates, probe=None):
    """Order (name, base, probe_url) candidates fastest-first with bounded workers."""
    probe = probe or probe_speed

    def measure(candidate):
        name, base, target = candidate
        try:
            speed = float(probe(target))
        except Exception:
            speed = 0.0
        return name, base, speed

    with ThreadPoolExecutor(max_workers=PROBE_WORKERS) as pool:
        measured = list(pool.map(measure, candidates))
    # A failed sample only says the probe did not finish quickly. The mirror is
    # still a valid fallback attempt; it just sorts behind the measured ones.
    measured.sort(key=lambda row: row[2], reverse=True)
    return [(name, base) for name, base, speed in measured]


_ORDER_CACHE = {}
_SPEED_CACHE = {}
_ORDER_LOCK = threading.Lock()


def clear_mirror_cache():
    with _ORDER_LOCK:
        _ORDER_CACHE.clear()
        _SPEED_CACHE.clear()


def _order_key(kind, sample):
    # A PyPI ordering depends on which pinned wheel was found, and a Torch ordering
    # exists only for one locked file: neither may inherit another item's failure.
    if kind in ('pypi', 'torch') and sample is not None:
        return kind, wheel_filename(sample)
    return kind, None


def speed_order(kind, probe=None):
    """Probe the preset origins once per family; a host's speed is not per-file."""
    with _ORDER_LOCK:
        if kind in _SPEED_CACHE:
            return list(_SPEED_CACHE[kind])
    if kind == 'pypi':
        candidates = [(name, base, base) for name, base in TRUSTED_PYPI_MIRRORS]
        ordered = order_mirrors(candidates, probe=probe or probe_speed)
    elif kind == 'checkpoint':
        checkpoint_probe = probe or (lambda target: probe_speed(target, source='checkpoint'))
        ordered = order_mirrors([(name, url, url) for name, url in TRUSTED_MODEL_MIRRORS],
                                probe=checkpoint_probe)
    else:
        raise ValueError(f'Unknown mirror family: {kind}')
    with _ORDER_LOCK:
        _SPEED_CACHE.setdefault(kind, ordered)
        return list(_SPEED_CACHE[kind])


def mirror_order(kind, *, sample=None, probe=None, resolver=None):
    """Return mirrors usable for this artifact, fastest first.

    The Torch family has a reviewed preset order and only measures when a probe is
    supplied, so the default path never touches the network before a download.
    """
    if kind == 'pypi' and sample is None:
        raise ValueError('PyPI mirror ordering needs a lock-matched sample artifact')
    key = _order_key(kind, sample)
    with _ORDER_LOCK:
        if key in _ORDER_CACHE:
            return list(_ORDER_CACHE[key])
    if kind == 'torch':
        candidates = [(name, url, url) for name, url in torch_mirrors(sample)]
        if not candidates:
            return []
        if probe is None:
            ordered = [(name, url) for name, url, _ in candidates]
        else:
            ordered = order_mirrors(
                candidates, probe=lambda target: probe(target, source='torch'))
        with _ORDER_LOCK:
            if ordered:
                _ORDER_CACHE.setdefault(key, ordered)
            return list(ordered)
    candidates = speed_order(kind, probe=probe)
    if kind == 'pypi':
        resolver = resolver or resolve_mirror_wheel

        def usable(entry):
            name, base = entry
            try:
                resolver(base, sample)
            except (OSError, HTTPException, ValueError):
                return None
            return name, base

        with ThreadPoolExecutor(max_workers=PROBE_WORKERS) as pool:
            ordered = [row for row in pool.map(usable, candidates) if row]
    else:
        ordered = candidates
    with _ORDER_LOCK:
        # Never remember an empty ordering: that is a failure of this one
        # artifact's lookup, not proof that no mirror can serve later items.
        if ordered:
            _ORDER_CACHE.setdefault(key, ordered)
        return list(ordered)


class OfficialGate:
    """Ask once per source family before falling back to the official origin."""

    LABELS = {'pypi': 'PyPI 普通依赖', 'checkpoint': '模型', 'torch': 'PyTorch'}

    def __init__(self, ask=None):
        self._ask = ask or input
        self._decisions = {}

    def __call__(self, kind):
        if kind not in self._decisions:
            prompt = (f'{self.LABELS.get(kind, kind)} 没有可用的可信镜像：'
                      f'是否改用官方源下载锁定的文件？（y/N） ')
            try:
                answer = self._ask(prompt)
            except EOFError:
                answer = ''
            self._decisions[kind] = str(answer).strip().lower() in ('y', 'yes', '1', 'install')
        return self._decisions[kind]


def wheel_filename(item):
    return unquote(urlsplit(item.url).path.rsplit('/', 1)[-1])


def project_index_url(mirror, item):
    project = re.sub(r'[-_.]+', '-', item.name).lower()
    if not re.fullmatch(r'[a-z0-9]+(?:-[a-z0-9]+)*', project):
        raise ValueError('Invalid PyPI project name')
    return validate_mirror(mirror) + project + '/'


def resolve_mirror_wheel(mirror, item):
    """Resolve only the exact pinned wheel; a mirror without it is not a candidate."""
    index = project_index_url(mirror, item)
    with open_url(index, 'pypi') as page:
        html = page.read(32 * CHUNK + 1)
        if len(html) > 32 * CHUNK:
            raise ValueError('Mirror project index too large')
        return index_link(page.geturl(), html.decode('utf-8'), wheel_filename(item))


def redirect_guard(url, source):
    """The one redirect policy for probes and downloads: no unlisted HTTPS origin."""
    class Guard(HTTPRedirectHandler):
        def redirect_request(self, req, fp, code, msg, headers, newurl):
            validate_redirect(url, newurl, source)
            redirected = super().redirect_request(req, fp, code, msg, headers, newurl)
            if redirected and origin(req.full_url) != origin(newurl):
                for header in ('Authorization', 'Cookie', 'Proxy-authorization'):
                    redirected.remove_header(header)
            return redirected

    return Guard()


def open_url(url, source):
    origin(url)
    response = build_installer_opener(redirect_guard(url, source), url=url).open(Request(url, headers={'Accept': 'text/html, */*;q=0.1',
                                                        'User-Agent': 'AzurPromilia-LoFTR-Installer/1'}), timeout=300)
    # urllib uses this socket timeout for every read; PyPI hosts sometimes stall between chunks.
    response.fp.raw._sock.settimeout(300)
    validate_redirect(url, response.geturl(), source)
    if response.status != 200:
        response.close()
        raise ValueError('Incomplete HTTP response (expected 200)')
    return response


def check_path(path):
    """Check the lexical path: resolving first would hide junctions and dangling links."""
    path = Path(path).absolute()
    for component in (*reversed(path.parents), path):
        if component.name and (component.name in ('.', '..') or FORBIDDEN.search(component.name)):
            raise ValueError(f'Unsafe Windows path: {component}')
        try:
            info = component.lstat()
        except FileNotFoundError:
            continue
        if stat.S_ISLNK(info.st_mode) or getattr(info, 'st_file_attributes', 0) & 1024:
            raise ValueError(f'Reparse point not allowed: {component}')
    return path


def free_space(path, required):
    if shutil.disk_usage(path).free < required + 64 * CHUNK:
        raise OSError(f'Not enough disk space: need {required + 64 * CHUNK:,} free bytes on {path.anchor}')


PROGRESS_INTERVAL = 2.0


class Progress:
    """Periodic flushed lines, including while connect/read/IO blocks on the main thread."""
    def __init__(self, label, total=None):
        self.label, self.total = label, total
        self.count = 0
        self.stop = threading.Event()
        self.thread = threading.Thread(target=self._heartbeat, daemon=True)

    def __enter__(self):
        self.start = self.last = time.monotonic()
        self.report()
        self.thread.start()
        return self

    def advance(self, amount):
        self.count += amount
        self.last = time.monotonic()

    def _heartbeat(self):
        while not self.stop.wait(PROGRESS_INTERVAL):
            self.report()

    def report(self, status=''):
        now = time.monotonic()
        count, total = self.count, self.total
        elapsed = now - self.start
        rate = count / elapsed if elapsed > 0 else 0
        if not status and now - self.last >= PROGRESS_INTERVAL:
            status = f'waiting ({now-self.last:.0f}s since last bytes)'
        if total is None:
            measures = f'{count} bytes' if count else 'working'
        else:
            percentage = (100 * count / total) if total else 0
            eta = f'{(total-count)/rate:.0f}s' if rate and not status.startswith('waiting') else '--'
            filled = min(20, int(percentage / 5))
            measures = f'[{"#"*filled}{"-"*(20-filled)}] {count}/{total} bytes ({percentage:.1f}%) {rate/CHUNK:.1f} MiB/s ETA {eta}'
        print(f'{self.label}: {measures} | elapsed {elapsed:.0f}s {status}', flush=True)

    def __exit__(self, kind, value, traceback):
        self.stop.set()
        self.thread.join()
        self.report('stopped' if kind else 'done')


def verify(path, size, expected, label=None):
    path = check_path(path)
    if not path.is_file() or path.stat().st_size != size:
        raise ValueError(f'Incomplete/corrupt artifact (size): {path.name}')
    digest = hashlib.sha256()
    with Progress(label or f'verify {path.name}', size) as progress, path.open('rb') as stream:
        while block := stream.read(CHUNK):
            digest.update(block)
            progress.advance(len(block))
        if digest.hexdigest() != expected:
            raise ValueError(f'SHA256 mismatch: {path.name}')


def find_partial(cache, item):
    """Recognize only the deterministic, digest-named partial; quarantine invalid bytes."""
    partial = check_path(Path(cache) / (item.sha256 + '.part'))
    if not partial.exists():
        # Quarantine deterministic digest-prefix partials from earlier installer versions.
        for stale in Path(cache).glob(item.sha256 + '-*.part'):
            check_path(stale)
            stale.rename(check_path(stale.with_name(stale.name + '-' + uuid4().hex + '.corrupt')))
        return None
    try:
        verify(partial, item.size, item.sha256, 'verify partial ' + getattr(item, 'name', partial.name))
    except ValueError:
        quarantine = check_path(partial.with_name(partial.name + '-' + uuid4().hex + '.corrupt'))
        partial.rename(quarantine)
        return None
    return partial


def existing_bytes(root):
    """Account for every existing staged/build byte; nothing is silently discarded."""
    root = check_path(root)
    total = 0
    if root.exists():
        for path in root.rglob('*'):
            check_path(path)
            if path.is_file():
                total += path.stat().st_size
    return total


HUB_CHECKPOINT = Path('.cache/torch/hub/checkpoints/loftr_outdoor.ckpt')


def import_hub_checkpoint(item, cache, target):
    """Only the conventional per-user file; never import torch or deserialize it."""
    profile = os.environ.get('USERPROFILE')
    if not profile or not Path(profile).is_absolute():
        return False
    try:
        src = check_path(Path(profile) / HUB_CHECKPOINT)
        info = src.stat()
        if not stat.S_ISREG(info.st_mode) or info.st_nlink != 1 or info.st_size != item.size:
            return False
        verify(src, item.size, item.sha256, 'verify local torch hub model')
        stream = check_path(src).open('rb')
    except FileNotFoundError:
        return False
    except (OSError, ValueError) as exc:
        print(f'Skipping local model: {exc}', flush=True)
        return False
    part = check_path(cache / (item.sha256 + '-' + uuid4().hex + '.part'))
    with stream, Progress('import local torch hub model', item.size) as progress, part.open('xb') as out:
        remaining = item.size
        while remaining:
            try:
                block = stream.read(min(CHUNK, remaining))
            except OSError:
                # An unreadable/changing optional source is not an installation failure.
                # The short copy fails disk verification below; destination IO failures propagate.
                break
            if not block:
                break
            out.write(block)
            remaining -= len(block)
            progress.advance(len(block))
        out.flush()
        os.fsync(out.fileno())
    try:
        verify(part, item.size, item.sha256, 'verify imported model')
    except ValueError:
        # Source changed while copying. Never promote unverified bytes.
        part.rename(check_path(part.with_suffix('.corrupt')))
        return False
    os.replace(check_path(part), check_path(target))
    return True


class TransferError(OSError):
    """Transport failed, as distinct from invalid bytes, policy, or local disk IO."""


@contextmanager
def network_errors(item, url=None):
    try:
        yield
    except (OSError, HTTPException) as exc:
        if item.source == 'checkpoint':
            host = urlsplit(url or item.url).hostname
            hint = (f'LoFTR model download from {host} failed (canonical: Hugging Face); PyPI mirrors do not serve this checkpoint. '
                    f'Retry with the independent CVUT source, or use the verified local cache. '
                    f'Place the pinned model from {item.url} at %USERPROFILE%\\{HUB_CHECKPOINT} '
                    f'({item.size} bytes, SHA256 {item.sha256}) and retry.')
        elif item.source == 'torch':
            hint = 'Official PyTorch wheel download failed; the PyPI mirror does not serve this wheel.'
        else:
            hint = 'Ordinary PyPI wheel download failed; retry or choose a compatible HTTPS simple-index mirror.'
        raise TransferError(f'{item.name}: {hint} Network error: {exc}') from exc


def _promote_verified_partial(item, cache, target):
    """Promote only a complete, hash-matched partial left by the failed attempt."""
    partial = find_partial(cache, item)
    if partial:
        os.replace(partial, check_path(target))
        return True
    return False


def acquire_pypi_from_mirrors(item, cache, target, gate):
    for name, base in mirror_order('pypi', sample=item):
        try:
            candidate = resolve_mirror_wheel(base, item)
        except (OSError, HTTPException, ValueError):
            print(f'镜像 {name} 未提供锁定的 {wheel_filename(item)}；尝试下一个。', flush=True)
            continue
        try:
            return download_artifact(item, cache, target, candidate)
        except (TransferError, ValueError):
            # A mirror that redirects off-policy, truncates, or serves wrong bytes
            # is simply not usable; the next mirror may still be correct.
            print(f'镜像 {name} 下载校验失败；尝试下一个。', flush=True)
            if _promote_verified_partial(item, cache, target):
                return target
            free_space(cache, item.size)
    if gate('pypi'):
        return download_artifact(item, cache, target, item.url)
    raise InstallCancelled('没有可用的 PyPI 镜像，且未授权改用官方源；安装已停止。')


def acquire_checkpoint_from_mirrors(item, cache, target, gate):
    if item.name != 'loftr-checkpoint' or item.url != OFFICIAL_MODEL:
        raise ValueError('Alternate transport is only for the canonical LoFTR checkpoint')
    for name, candidate in mirror_order('checkpoint'):
        try:
            return download_artifact(item, cache, target, candidate)
        except (TransferError, ValueError):
            print(f'模型镜像 {name} 下载校验失败；尝试下一个。', flush=True)
            if _promote_verified_partial(item, cache, target):
                return target
            free_space(cache, item.size)
    if gate('checkpoint'):
        return download_artifact(item, cache, target, OFFICIAL_MODEL)
    raise InstallCancelled('没有可用的模型镜像，且未授权改用官方源；安装已停止。')


def acquire_torch_from_mirrors(item, cache, target, gate):
    """Try reviewed copies in order; only fully verified bytes are kept."""
    for name, candidate in mirror_order('torch', sample=item):
        try:
            return download_artifact(item, cache, target, candidate)
        except (TransferError, ValueError):
            print(f'镜像 {name} 下载校验失败；尝试下一个。', flush=True)
            if _promote_verified_partial(item, cache, target):
                return target
            free_space(cache, item.size)
    if gate('torch'):
        return download_artifact(item, cache, target, item.url)
    raise InstallCancelled('没有可用的 PyTorch 镜像，且未授权改用官方源；安装已停止。')


def acquire(item, cache, mirror, *, checkpoint_source='official', mirror_mode='official', official_gate=None):
    if checkpoint_source not in CHECKPOINT_SOURCES:
        raise ValueError('Unknown checkpoint source')
    if mirror_mode not in ('official', 'auto'):
        raise ValueError('Unknown mirror mode')
    gate = official_gate or OfficialGate()
    target = check_path(cache / item.sha256)
    partial = find_partial(cache, item)
    if partial:
        os.replace(partial, target)
    if target.exists():
        try:
            verify(target, item.size, item.sha256, 'verify cache ' + item.name)
        except ValueError:
            # Never open a potentially corrupt cache file for writing (could be a hard link).
            target.rename(check_path(cache / (item.sha256 + '-' + uuid4().hex + '.corrupt')))
        else:
            return target
    # Available bytes already exclude every retained build/partial. Expansion has a separate check.
    free_space(cache, item.size)
    if item.source == 'checkpoint' and item.name == 'loftr-checkpoint' and import_hub_checkpoint(item, cache, target):
        return target
    if item.source == 'pypi' and mirror_mode == 'auto' and not mirror:
        return acquire_pypi_from_mirrors(item, cache, target, gate)
    if item.source == 'torch' and mirror_mode == 'auto':
        if torch_mirrors(item):
            return acquire_torch_from_mirrors(item, cache, target, gate)
        # No reviewed mirror for this line: the lock URL stays authoritative.
        if not gate('torch'):
            raise InstallCancelled('PyTorch 没有可验证的镜像，且未授权改用官方源；安装已停止。')
    url = item.url
    if mirror and item.source == 'pypi':
        url = resolve_mirror_wheel(mirror, item)
    if item.source == 'checkpoint' and checkpoint_source == 'auto':
        return acquire_checkpoint_from_mirrors(item, cache, target, gate)
    urls = [url]
    if item.source == 'checkpoint' and checkpoint_source != 'official':
        if item.name != 'loftr-checkpoint' or url != OFFICIAL_MODEL:
            raise ValueError('Alternate transport is only for the canonical LoFTR checkpoint')
        alternate = ALTERNATES[checkpoint_source.removeprefix('official-then-')]
        urls = [url, alternate] if checkpoint_source.startswith('official-then-') else [alternate]
    for index, candidate in enumerate(urls):
        try:
            return download_artifact(item, cache, target, candidate)
        except TransferError:
            if index + 1 == len(urls):
                raise
            print(f'Model connection failed; retrying this checkpoint only via {urlsplit(urls[index+1]).hostname} as authorized.', flush=True)
            if _promote_verified_partial(item, cache, target):
                return target
            free_space(cache, item.size)


def download_artifact(item, cache, target, url):
    part = check_path(cache / (item.sha256 + '.part'))
    if part.exists():
        # A complete partial was already promoted by the caller. Anything left
        # now is an interrupted earlier attempt (another mirror), and opening it
        # exclusively would abort the whole retry chain.
        os.replace(part, check_path(part.with_name(part.name + '-' + uuid4().hex + '.corrupt')))
    count = 0
    digest = hashlib.sha256()
    with Progress('download ' + item.name, item.size) as progress:
        with network_errors(item, url):
            connection = open_url(url, item.source)
        with connection as response, part.open('xb') as output:
            # read1 returns partial socket reads rather than waiting for a full MiB.
            read = getattr(response, 'read1', response.read)
            while True:
                with network_errors(item, url):
                    block = read(CHUNK)
                if not block:
                    break
                count += len(block)
                if count > item.size:
                    raise ValueError(f'Download exceeds locked size: {item.name}')
                output.write(block)
                digest.update(block)
                progress.advance(len(block))
        if count != item.size or digest.hexdigest() != item.sha256:
            raise ValueError(f'Incomplete download or SHA256 mismatch: {item.name}; retry installation')
    verify(part, item.size, item.sha256, 'verify download ' + item.name)
    os.replace(part, check_path(target))
    return target


def archive_parts(name):
    parts = name.split('/')
    if any(not part or part in ('.', '..') or FORBIDDEN.search(part) for part in parts):
        raise ValueError(f'unsafe wheel path: {name}')
    return parts


def validate_wheel_entries(entries, stage_root, site_packages=None):
    stage = check_path(stage_root)
    site = check_path(site_packages or stage / 'Lib' / 'site-packages')
    if stage not in site.parents:
        raise ValueError('Private site-packages outside build')
    seen = set()
    result = []
    for name in entries:
        parts = archive_parts(name)
        base = site
        if parts[0].endswith('.data'):
            if len(parts) < 3:
                raise ValueError(f'unsafe wheel path scheme: {name}')
            schemes = {'purelib': site, 'platlib': site, 'data': stage, 'scripts': stage / 'Scripts',
                       'headers': stage / 'Include' / parts[0].split('-')[0]}
            if parts[1] not in schemes:
                raise ValueError(f'unsafe wheel path scheme: {name}')
            base, parts = schemes[parts[1]], parts[2:]
        dest = base.joinpath(*parts)
        key = str(dest).casefold()
        if key in seen:
            raise ValueError(f'Duplicate wheel destination: {dest}')
        seen.add(key)
        result.append(WheelEntry(name, dest))
    return result


def normalized(name):
    return re.sub(r'[-_.]+', '-', name).lower()


def install_wheel(artifact, item, build):
    filename = unquote(urlsplit(item.url).path.rsplit('/', 1)[-1])
    if not filename.lower().endswith('.whl'):
        raise ValueError(f'Invalid wheel filename: {filename}')
    stem = filename[:-4]
    tags = stem.split('-')
    if len(tags) < 5:
        raise ValueError(f'Invalid wheel filename: {filename}')
    tag_start = len(tags) - 3
    distribution = '-'.join(tags[:tag_start - 1])
    version = tags[tag_start - 1]
    if normalized(distribution) != normalized(item.name) or version != item.version:
        # URL-encoded local version separators (%2B) normalize to the wheel's plus.
        if not (normalized(distribution) == normalized(item.name) and version == item.version):
            raise ValueError(f'Wheel filename disagrees with lock: {filename}')
    py, abi, platform = tags[-3:]
    compatible = (platform in ('any', 'win_amd64') and ((abi == 'none' and
        bool({'py3', 'py312', 'cp312'} & set(py.split('.')))) or (abi == 'cp312' and py == 'cp312')
        or (abi == 'abi3' and re.fullmatch('cp3(?:[2-9]|1[0-2])', py))))
    if not compatible:
        raise ValueError(f'Incompatible Windows CPython 3.12 wheel: {filename}')
    with Progress('extract ' + item.name) as progress, zipfile.ZipFile(artifact) as archive:
        files = []
        for entry in archive.infolist():
            # ZipInfo.filename can be truncated at NUL or normalized on Windows.
            archive_parts(entry.orig_filename.removesuffix('/'))
            mode = stat.S_IFMT(entry.external_attr >> 16)
            if mode not in (0, stat.S_IFDIR, stat.S_IFREG) or entry.external_attr & 1024:
                raise ValueError(f'Wheel contains special file: {entry.filename}')
            if not entry.is_dir():
                files.append(entry)
        entries = validate_wheel_entries((e.orig_filename for e in files), build)
        site = check_path(build / 'Lib' / 'site-packages')
        records = [e for e in files if re.fullmatch('[^/]+\\.dist-info/RECORD', e.filename)]
        if len(records) != 1 or records[0].file_size > 32*CHUNK:
            raise ValueError(f'Invalid wheel RECORD: {filename}')
        metadata = [e for e in files if re.fullmatch('[^/]+\\.dist-info/METADATA', e.filename)]
        if len(metadata) != 1 or metadata[0].file_size > 8 * CHUNK:
            raise ValueError(f'Invalid wheel metadata: {filename}')
        meta = BytesParser().parsebytes(archive.read(metadata[0]))
        if normalized(meta.get('Name', '')) != normalized(item.name) or meta.get('Version') != item.version:
            raise ValueError(f'Wheel METADATA disagrees with lock: {filename}')
        uncompressed = sum(e.file_size for e in files)
        # RECORD is regenerated, not extracted from the wheel.
        progress.total = uncompressed - records[0].file_size
        free_space(build, uncompressed)
        parents = {entry.destination.parent for entry in entries}
        # Complete install is expected to expand the CUDA wheel to several GiB.
        for folder in parents:
            check_path(folder).mkdir(parents=True, exist_ok=True)
        record_info = records[0]
        record_rows = list(csv.reader(io.StringIO(archive.read(record_info).decode('utf-8'))))
        if any(len(row) != 3 for row in record_rows):
            raise ValueError(f'Invalid wheel RECORD row: {filename}')
        source_map = {entry.source: entry.destination for entry in entries}
        installed_rows = []
        seen_records = set()
        record_source = record_info.filename
        for row in record_rows:
            source_name, file_hash, declared_size = row
            if source_name == record_source:
                continue
            if not source_name:
                raise ValueError(f'Wheel RECORD contains an empty entry: {filename}')
            try:
                source_name = '/'.join(archive_parts(source_name))
            except ValueError as exc:
                raise ValueError(f'Unsafe wheel RECORD path: {filename}') from exc
            if source_name not in source_map or source_name in seen_records:
                raise ValueError(f'Wheel RECORD path is missing or duplicated: {source_name}')
            seen_records.add(source_name)
            dest = source_map[source_name]
            with archive.open(source_name) as src, dest.open('xb') as dst:
                digest = hashlib.sha256(); size = 0
                while block := src.read(CHUNK):
                    size += len(block); digest.update(block); dst.write(block)
                    progress.advance(len(block))
            if declared_size and size != int(declared_size):
                raise ValueError(f'Wheel RECORD size mismatch: {source_name}')
            encoded_hash = base64.urlsafe_b64encode(digest.digest()).rstrip(b'=').decode('ascii')
            installed_rows.append((Path(os.path.relpath(dest, site)).as_posix(), 'sha256='+encoded_hash, str(size)))
        if seen_records != set(source_map)-{record_source}:
            raise ValueError(f'Wheel RECORD omits archive files: {filename}')
        # RECORD itself is rewritten with its installed relative path and empty digest.
        record_dest = source_map[record_source]
        record_dest.parent.mkdir(parents=True, exist_ok=True)
        installed_rows.append((record_dest.relative_to(site).as_posix(), '', ''))
        output = io.StringIO(newline='')
        csv.writer(output, lineterminator='\n').writerows(sorted(installed_rows))
        with record_dest.open('x', encoding='utf-8', newline='') as stream:
            stream.write(output.getvalue())


def activate(root, build, digest):
    active = check_path(root / 'active.json')
    temp = check_path(root / ('active-' + uuid4().hex + '.tmp'))
    with temp.open('x', encoding='utf-8') as out:
        json.dump({'format': 1, 'build': build.name, 'lock_sha256': digest}, out)
        out.flush()
        os.fsync(out.fileno())
    os.replace(temp, check_path(active))


def load_install_lock(lock_path, mirror_url=None):
    # Import the shipped sibling parser explicitly under isolated Python.
    sys.path.insert(0, str(Path(__file__).resolve().parent))
    from loftr_requirements_lock import load_lock
    return load_lock(lock_path, mirror_url=mirror_url)


def install(lock_path, digest, root, build, mirror=None, *, checkpoint_source='official',
            mirror_mode='official', official_gate=None):
    # -I excludes the source tree: load only the shipped sibling parser.
    sys.path.insert(0, str(Path(__file__).resolve().parent))
    from loftr_requirements_lock import PROFILE_FILES, parse_lock
    if lock_path.name not in PROFILE_FILES:
        raise ValueError('Unknown distributed lock profile')
    if mirror_mode not in ('official', 'auto'):
        raise ValueError('Unknown mirror mode')
    lock_bytes = lock_path.read_bytes()
    actual_digest = hashlib.sha256(lock_bytes).hexdigest()
    if actual_digest != digest:
        # PowerShell hashes the lock's exact on-disk bytes. Keep this check strict.
        raise ValueError(f'Distributed lock changed since consent ({actual_digest} != {digest})')
    items = parse_lock(lock_path, lock_bytes, mirror_url=mirror)
    if {item.source for item in items} != {'python', 'torch', 'checkpoint', 'pypi'}:
        raise ValueError('Incomplete runtime lock')
    root, build = check_path(root), check_path(build)
    expected = Path(os.environ['LOCALAPPDATA']) / 'AzurPromiliaNavigator-LoFTR' / 'runtime'
    if root != expected or build.parent != root / 'builds' or not re.fullmatch(r'build-[a-f0-9]{32}', build.name):
        raise ValueError('Unexpected private installation path')
    if Path(sys.executable) != build / 'python.exe' or sys.version_info[:3] != (3, 12, 10):
        raise ValueError('Expected verified private CPython 3.12.10')
    cache = check_path(root / 'cache')
    gate = official_gate or OfficialGate()
    # The preceding run's build is deliberately left intact; create a distinct build for retry.
    for index, item in enumerate(items, 1):
        if item.source == 'python':
            continue  # Verified and extracted by PowerShell before running this program.
        print(f'[{index}/{len(items)}] {item.name} {item.version} ({item.source}, {item.size} bytes)', flush=True)
        path = acquire(item, cache, mirror, checkpoint_source=checkpoint_source,
                       mirror_mode=mirror_mode, official_gate=gate)
        if item.source == 'checkpoint':
            target = check_path(build / 'models' / 'loftr_outdoor.ckpt')
            target.parent.mkdir(exist_ok=True)
            with Progress('copy ' + item.name, item.size) as progress, path.open('rb') as src, target.open('xb') as dst:
                while block := src.read(CHUNK):
                    dst.write(block)
                    progress.advance(len(block))
            verify(target, item.size, item.sha256, 'verify installed ' + item.name)
        else:
            install_wheel(path, item, build)
    # Native DLL imports fail on incompatible hosts; never point the launcher at such a build.
    print('Testing private native libraries and Tk before activation ...', flush=True)
    probe = 'import tkinter,cv2,numpy,PIL,torch,kornia; assert tkinter.Tcl().eval("info patchlevel"); print(torch.__version__)'
    with Progress('test private runtime'):
        subprocess.run([sys.executable, '-I', '-B', '-c', probe], cwd=build, check=True)
    activate(root, build, digest)


if __name__ == '__main__':
    try:
        cli = argparse.ArgumentParser(allow_abbrev=False)
        cli.add_argument('lock', type=Path)
        cli.add_argument('digest')
        cli.add_argument('root', type=Path)
        cli.add_argument('build', type=Path)
        cli.add_argument('mirror', nargs='?')
        cli.add_argument('--checkpoint-source', choices=CHECKPOINT_SOURCES, default='official')
        cli.add_argument('--mirror-mode', choices=('official', 'auto'), default='official')
        args = cli.parse_args()
        install(args.lock, args.digest, args.root, args.build, args.mirror,
                checkpoint_source=args.checkpoint_source, mirror_mode=args.mirror_mode)
    except Exception as exc:
        sys.exit(f'Installation stopped: {exc}')
