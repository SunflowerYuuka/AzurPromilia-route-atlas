"""Second installer stage, run by the newly extracted private CPython (no pip)."""
from dataclasses import dataclass
from email.parser import BytesParser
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
from urllib.parse import unquote, urldefrag, urljoin, urlsplit
from urllib.request import build_opener, HTTPRedirectHandler, Request
from uuid import uuid4
import zipfile

CHUNK = 1024 * 1024
HF_REDIRECTS = {'huggingface.co', 'cdn-lfs.huggingface.co', 'cdn-lfs.hf.co',
                'cdn-lfs-us-1.hf.co', 'cas-bridge.xethub.hf.co'}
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
    origin(url)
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
    if target != origin(original) and not (source == 'checkpoint' and
            origin(original) == ('huggingface.co', 443) and target[0] in HF_REDIRECTS and target[1] == 443):
        raise ValueError('Redirect changed the allowed HTTPS origin')
    return destination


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


def open_url(url, source):
    origin(url)

    class Guard(HTTPRedirectHandler):
        def redirect_request(self, req, fp, code, msg, headers, newurl):
            validate_redirect(url, newurl, source)
            return super().redirect_request(req, fp, code, msg, headers, newurl)

    response = build_opener(Guard()).open(Request(url, headers={'Accept': 'text/html, */*;q=0.1',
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


def verify(path, size, expected):
    path = check_path(path)
    if not path.is_file() or path.stat().st_size != size:
        raise ValueError(f'Incomplete/corrupt artifact (size): {path.name}')
    with path.open('rb') as stream:
        if hashlib.file_digest(stream, 'sha256').hexdigest() != expected:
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
        verify(partial, item.size, item.sha256)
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


def acquire(item, cache, mirror):
    target = check_path(cache / item.sha256)
    partial = find_partial(cache, item)
    if partial:
        os.replace(partial, target)
    if target.exists():
        try:
            verify(target, item.size, item.sha256)
        except ValueError:
            # Never open a potentially corrupt cache file for writing (could be a hard link).
            target.rename(check_path(cache / (item.sha256 + '-' + uuid4().hex + '.corrupt')))
        else:
            return target
    # Available bytes already exclude every retained build/partial. Expansion has a separate check.
    free_space(cache, item.size)
    url = item.url
    if mirror and item.source == 'pypi':
        project = re.sub(r'[-_.]+', '-', item.name).lower()
        if not re.fullmatch(r'[a-z0-9]+(?:-[a-z0-9]+)*', project):
            raise ValueError('Invalid PyPI project name')
        index = validate_mirror(mirror) + project + '/'
        with open_url(index, 'pypi') as page:
            html = page.read(32 * CHUNK + 1)
            if len(html) > 32 * CHUNK:
                raise ValueError('Mirror project index too large')
            url = index_link(page.geturl(), html.decode('utf-8'), unquote(urlsplit(item.url).path.rsplit('/', 1)[-1]))
    part = check_path(cache / (item.sha256 + '.part'))
    count = 0
    digest = hashlib.sha256()
    response = open_url(url, item.source)
    try:
        with part.open('xb') as output:
            while block := response.read(CHUNK):
                count += len(block)
                if count > item.size:
                    raise ValueError(f'Download exceeds locked size: {item.name}')
                output.write(block)
                digest.update(block)
    finally:
        response.close()
    if count != item.size or digest.hexdigest() != item.sha256:
        raise ValueError(f'Incomplete download or SHA256 mismatch: {item.name}; retry installation')
    verify(part, item.size, item.sha256)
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
    with zipfile.ZipFile(artifact) as archive:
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
        free_space(build, sum(e.file_size for e in files))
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


def install(lock_path, digest, root, build, mirror=None):
    # -I excludes the source tree: load only the shipped sibling parser.
    sys.path.insert(0, str(Path(__file__).resolve().parent))
    from loftr_requirements_lock import load_lock
    lock_bytes = lock_path.read_bytes()
    actual_digest = hashlib.sha256(lock_bytes).hexdigest()
    if actual_digest != digest:
        # PowerShell hashes the lock's exact on-disk bytes. Keep this check strict.
        raise ValueError(f'Distributed lock changed since consent ({actual_digest} != {digest})')
    items = load_lock(lock_path, mirror_url=mirror)
    if {item.source for item in items} != {'python', 'torch', 'checkpoint', 'pypi'}:
        raise ValueError('Incomplete runtime lock')
    root, build = check_path(root), check_path(build)
    expected = Path(os.environ['LOCALAPPDATA']) / 'AzurPromiliaNavigator-LoFTR' / 'runtime'
    if root != expected or build.parent != root / 'builds' or not re.fullmatch(r'build-[a-f0-9]{32}', build.name):
        raise ValueError('Unexpected private installation path')
    if Path(sys.executable) != build / 'python.exe' or sys.version_info[:3] != (3, 12, 10):
        raise ValueError('Expected verified private CPython 3.12.10')
    cache = check_path(root / 'cache')
    # The preceding run's build is deliberately left intact; create a distinct build for retry.
    for item in items:
        if item.source == 'python':
            continue  # Verified and extracted by PowerShell before running this program.
        print(f'Verifying/installing {item.name} {item.version} ...', flush=True)
        path = acquire(item, cache, mirror)
        if item.source == 'checkpoint':
            target = check_path(build / 'models' / 'loftr_outdoor.ckpt')
            target.parent.mkdir(exist_ok=True)
            with path.open('rb') as src, target.open('xb') as dst:
                shutil.copyfileobj(src, dst, CHUNK)
            verify(target, item.size, item.sha256)
        else:
            install_wheel(path, item, build)
    # Native DLL imports fail on incompatible hosts; never point the launcher at such a build.
    print('Testing private native libraries and Tk before activation ...', flush=True)
    probe = 'import tkinter,cv2,numpy,PIL,torch,kornia; assert tkinter.Tcl().eval("info patchlevel"); print(torch.__version__)'
    subprocess.run([sys.executable, '-I', '-B', '-c', probe], cwd=build, check=True)
    activate(root, build, digest)


if __name__ == '__main__':
    try:
        lock, digest, root, build, *mirror = sys.argv[1:]
        install(Path(lock), digest, Path(root), Path(build), mirror[0] if mirror else None)
    except Exception as exc:
        sys.exit(f'Installation stopped: {exc}')
