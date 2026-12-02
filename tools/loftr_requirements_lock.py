"""Offline format-1 download lock. Mirrors must replicate PyPI's /packages/ tree."""
from dataclasses import dataclass
import json
from pathlib import Path
import re
from urllib.parse import urlsplit

REVISION = 'ccc5764ce31dc3f36622379a598f7bea239e2e44'
FIXED = {
    'torch': ('torch', '2.13.0+cu126', 'https://download-r2.pytorch.org/whl/cu126/torch-2.13.0%2Bcu126-cp312-cp312-win_amd64.whl'),
    'python-runtime': ('python', '3.12.10', 'https://www.python.org/ftp/python/3.12.10/python-3.12.10-amd64.zip'),
    'loftr-checkpoint': ('checkpoint', REVISION, f'https://huggingface.co/kornia/loftr/resolve/{REVISION}/loftr_outdoor.ckpt'),
}


PROFILE_FILES = {'requirements-loftr-win.txt': 'cuda', 'requirements-loftr-cpu-win.txt': 'cpu'}
CPU_TORCH = ('torch', '2.13.0+cpu', 'https://download-r2.pytorch.org/whl/cpu/torch-2.13.0%2Bcpu-cp312-cp312-win_amd64.whl')


@dataclass(frozen=True)
class LockedArtifact:
    name: str
    version: str
    url: str
    sha256: str
    size: int
    source: str = 'pypi'


def _unique_fields(pairs):
    fields = dict(pairs)
    if len(fields) != len(pairs):
        raise ValueError('duplicate JSON field')
    return fields


def _mirror_origin(value):
    if not isinstance(value, str) or any(c.isspace() or ord(c) < 32 or c == '\\' for c in value):
        raise ValueError('mirror must be a valid HTTPS simple-index URL')
    parsed = urlsplit(value)
    if (parsed.scheme != 'https' or not parsed.hostname or parsed.username is not None
            or parsed.password is not None or parsed.query or parsed.fragment
            or parsed.port not in (None, 443) or parsed.hostname.lower() == 'files.pythonhosted.org'):
        raise ValueError('mirror must be an HTTPS simple-index origin without credentials, query or fragment')
    if parsed.path not in ('', '/') and parsed.path.rstrip('/').split('/')[-1].lower() != 'simple':
        raise ValueError('mirror path must be the PyPI simple-index root')
    return value.rstrip('/') + '/'



def load_lock(path: Path, mirror_url: str | None = None, *, profile: str | None = None) -> list[LockedArtifact]:
    try:
        data = path.read_bytes()
    except OSError as exc:
        raise ValueError(f'cannot read lock: {exc}') from exc
    return parse_lock(path, data, mirror_url, profile=profile)


def parse_lock(path, data, mirror_url=None, *, profile=None):
    """Parse the exact bytes hashed for consent, not a second read of the file."""
    named_profile = PROFILE_FILES.get(path.name)
    profile = profile if profile is not None else (named_profile or 'cuda')
    if profile not in ('cpu', 'cuda') or (named_profile and profile != named_profile):
        raise ValueError('Unexpected or mismatched installation profile')
    fixed = FIXED if profile == 'cuda' else {**FIXED, 'torch': CPU_TORCH}
    try:
        doc = json.loads(data.decode('utf-8'), object_pairs_hook=_unique_fields)
    except (OSError, UnicodeError, json.JSONDecodeError) as exc:
        raise ValueError(f'cannot read lock: {exc}') from exc
    if (not isinstance(doc, dict) or set(doc) != {'format', 'artifacts'}
            or type(doc['format']) is not int or doc['format'] != 1
            or not isinstance(doc['artifacts'], list) or not doc['artifacts']):
        raise ValueError('invalid format-1 lock')
    mirror = _mirror_origin(mirror_url) if mirror_url is not None else None
    seen = set()
    artifacts = []
    for row in doc['artifacts']:
        if not isinstance(row, dict) or set(row) != {'name', 'version', 'source', 'url', 'sha256', 'size'}:
            raise ValueError('invalid artifact fields')
        name, version, source, url, digest, size = (row[k] for k in ('name', 'version', 'source', 'url', 'sha256', 'size'))
        if not all(isinstance(v, str) for v in (name, version, source, url, digest)):
            raise ValueError('invalid artifact field types')
        if not re.fullmatch(r'[a-z0-9]+(?:-[a-z0-9]+)*', name) or not re.fullmatch(r'[A-Za-z0-9.+]+', version):
            raise ValueError('invalid canonical artifact name or version')
        if name in seen:
            raise ValueError(f'duplicate artifact: {name}')
        seen.add(name)
        if not re.fullmatch('[0-9a-f]{64}', digest) or type(size) is not int or size <= 0:
            raise ValueError(f'invalid SHA-256 or size for {name}')
        if name in fixed:
            if (source, version, url) != fixed[name]:
                raise ValueError(f'{name}: cannot remap immutable source (torch requires official {profile.upper()} wheel)')
        else:
            if source != 'pypi' or not re.fullmatch(r'https://files\.pythonhosted\.org/packages/[a-f0-9]{2}/[a-f0-9]{2}/[a-f0-9]{60}/[A-Za-z0-9_.+-]+\.whl', url):
                raise ValueError(f'invalid PyPI wheel URL for {name}')
            filename = url.rsplit('/', 1)[-1]
            if not filename.startswith(f"{name.replace('-', '_')}-{version}-"):
                raise ValueError(f'wheel filename does not match {name} {version}')
            if mirror:
                url = mirror.rstrip('/') + urlsplit(url).path
        artifacts.append(LockedArtifact(name, version, url, digest, size, source))
    return artifacts


def estimate_download(lock: list[LockedArtifact]) -> int:
    return sum(item.size for item in lock)
