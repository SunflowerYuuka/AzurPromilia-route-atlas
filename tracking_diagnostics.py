"""Bounded, local-only diagnostic sessions. Only explicit tracking fields are serialized."""
from dataclasses import dataclass
import hashlib
import io
import json
import math
from pathlib import Path
import queue
import re
import stat
import threading
import time
import uuid

DIAGNOSTIC_VERSION = '0.2.6.2'
CAPTURE_MODES = frozenset({'fixed', 'foreground_compat'})
EXPERIMENT_KEYS = ('experimental_coarse', 'experimental_recovery')
SESSION_FOLDER_PREFIX = 'diagnostics/session-'

MAX_SESSIONS = 16
MAX_JSONL = 4 * 1024 * 1024
MAX_IMAGES = 12 * 1024 * 1024
MAX_IMAGE_COUNT = 120
MAX_EVENT_BYTES = 4096
MAX_REASON_CHARS = 80
MAX_SAMPLE_ID_CHARS = 12
QUEUE_SIZE = 64
LOCK_INIT_TIMEOUT = 2.0
EVENTS = frozenset({'no_frame', 'search_failed', 'rejected', 'locked', 'lost', 'coarse_candidate', 'verification', 'motion_veto', 'timeout', 'no_candidate', 'proposal'})
STAGES = EVENTS | {'verify_current', 'verify_second', 'motion_veto', 'timeout', 'no_candidate', 'duplicate', 'proposal', 'search_started', 'rejected', ''}
KEY_EVENTS = EVENTS - {'no_frame'}
REASONS = frozenset({'', 'timeout', 'stale', 'invalid', 'insufficient_evidence', 'motion_conflict', 'no_candidate', 'candidate', 'proposal', 'rejected', 'budget', 'duplicate', 'pending_recheck', 'correlation_failed', 'correlation_succeeded', 'sift_miss', 'loftr_not_configured', 'no_index_candidate', 'inference_rejected', 'no_match'})
BACKENDS = frozenset({'', 'window', 'screen'})
SOURCES = frozenset({'', 'candidate', 'sift', 'loftr', 'dense', 'coarse', 'standard',
                     'none', 'local', 'relock', 'recovery', 'recovery_local', 'recording'})
PROPOSAL_BACKENDS = frozenset({'', 'sift', 'loftr', 'coarse', 'recovery'})


def diagnostics_root(module_path, *, frozen=False, executable=None, loftr=False, local_data=None):
    if local_data is not None:
        return Path(local_data) / 'diagnostics'
    root = Path(executable if frozen else module_path).absolute().parent
    if not frozen and root.name.casefold() == 'loftr-runtime':
        root = root.parent
    return root / 'diagnostics'


def _plain_diagnostic_path(path):
    # Reject redirection even at ancestors before a packaged process writes.
    for component in (*reversed(path.parents), path):
        try:
            info = component.lstat()
        except FileNotFoundError:
            continue
        if stat.S_ISLNK(info.st_mode) or getattr(info, 'st_file_attributes', 0) & getattr(stat, 'FILE_ATTRIBUTE_REPARSE_POINT', 0x400):
            return False
        if stat.S_ISREG(info.st_mode) and info.st_nlink != 1:
            return False
    return True


def _legacy_inventory(directory):
    if not _plain_diagnostic_path(directory):
        return None
    entries = tuple(directory.iterdir())
    if not 1 <= len(entries) <= MAX_IMAGE_COUNT+2:
        return None
    log = directory/'events.jsonl'
    if log not in entries or any(not p.is_file() or not _plain_diagnostic_path(p) for p in entries):
        return None
    if log.stat().st_size > MAX_JSONL:
        return None
    with log.open('rb') as stream:
        rows = [json.loads(line) for line in stream]
    if not rows or not isinstance(rows[0], dict) or rows[0].get('record_type') != 'session':
        return None
    v = rows[0].get('version', '')
    if not isinstance(v, str) or re.fullmatch(r'0\.2\.(?:4c|5)(?:-local(?:[1-9]|1[0-5]))?', v) is None:
        return None
    images = [p for p in entries if p != log and p.name != '.finished']
    if (any(not re.fullmatch(r'image-[0-9]{3}-[0-9]{1,12}\.jpg', p.name) for p in images)
            or sum(p.stat().st_size for p in images) > MAX_IMAGES):
        return None
    if any(not isinstance(row, dict) for row in rows):
        return None
    named = [row['image_file'] for row in rows[1:] if 'image_file' in row]
    if any(not isinstance(name, str) for name in named) or set(named) != {p.name for p in images}:
        return None
    return {p.name: (p.stat().st_size, p.stat().st_mtime_ns) for p in entries}


@dataclass(frozen=True)
class DiagnosticImport:
    copied: int = 0
    failed: int = 0
    skipped: int = 0


def _legacy_bytes(path, expected_size):
    if not _plain_diagnostic_path(path):
        raise OSError('legacy session redirected')
    with path.open('rb') as stream:
        data = stream.read(expected_size+1)
    if len(data) != expected_size:
        raise OSError('legacy session changed')
    return data


def import_legacy_sessions(source, destination):
    """Copy verified legacy sessions into the new root; never deletes or overwrites."""
    source, destination = Path(source).absolute(), Path(destination).absolute()
    if source == destination or not source.is_dir():
        return DiagnosticImport()
    imported = destination/'legacy-import'
    copied = failed = skipped = 0
    try:
        if not _plain_diagnostic_path(source) or not _plain_diagnostic_path(imported):
            return DiagnosticImport(failed=1)
        candidates = sorted(p for p in source.iterdir() if re.fullmatch(r'session-[0-9a-f]{32}', p.name))
    except OSError:
        return DiagnosticImport(failed=1)
    for directory in candidates:
        try:
            if not directory.is_dir():
                continue
            inv = _legacy_inventory(directory)
            if inv is None:
                continue
            published = imported/directory.name
            if published.exists() or published.is_symlink():
                # Already imported, or an unrelated tree owns the name: keep both.
                skipped += 1
                continue
            imported.mkdir(parents=True, exist_ok=True)
            staging = imported/('.copy-'+uuid.uuid4().hex)
            staging.mkdir()
            for name, (size, _) in inv.items():
                content = _legacy_bytes(directory/name, size)
                with (staging/name).open('xb') as stream:
                    stream.write(content)
                if hashlib.sha256((staging/name).read_bytes()).digest() != hashlib.sha256(content).digest():
                    raise OSError('legacy copy not verified')
            if _legacy_inventory(directory) != inv or published.exists() or published.is_symlink():
                raise OSError('legacy session changed or destination occupied')
            staging.rename(published)
            copied += 1
        except (OSError, ValueError, UnicodeError, RecursionError):
            failed += 1
    return DiagnosticImport(copied, failed, skipped)


@dataclass(frozen=True)
class DiagnosticEvent:
    event: str
    elapsed_ms: float
    sample_id: str
    stage: str = ''
    reason: str = ''
    backend: str = ''
    generation: int | None = None
    source: str = ''
    candidate_count: int | None = None
    scores: tuple | None = None
    timings_ms: tuple | None = None
    candidate_xy: tuple | None = None
    trusted_xy: tuple | None = None
    captured_at: float | None = None
    capture_ms: float | None = None
    candidate_scale: float | None = None
    proposal_backend: str = ''


@dataclass(frozen=True)
class DiagnosticCrop:
    sample_id: str
    captured_at: float
    backend: str
    generation: int | None
    valid_roi: bool
    width: int
    height: int
    rgb: bytes


def _num(value, low=-1_000_000, high=1_000_000):
    return value if isinstance(value, (int, float)) and not isinstance(value, bool) and math.isfinite(value) and low <= value <= high else None


def _xy(value):
    if not isinstance(value, (tuple, list)) or len(value) != 2:
        return None
    out = tuple(_num(v) for v in value)
    return out if all(v is not None for v in out) else None


def _reserve(root, session_id):
    """Reserve one counted slot under an OS lock; existing sessions are never removed."""
    lock_path = root / '.session-cap.lock'
    try:
        import msvcrt
        try:
            lock = lock_path.open('xb')
        except FileExistsError:
            deadline = time.monotonic() + LOCK_INIT_TIMEOUT
            while lock_path.stat().st_size < 1:
                remaining = deadline - time.monotonic()
                if remaining <= 0:
                    raise OSError('session-cap lock initialization timed out')
                time.sleep(min(.01, remaining))
            lock = lock_path.open('r+b')
        else:
            lock.write(b'0')
            lock.flush()
        lock.seek(0)
        msvcrt.locking(lock.fileno(), msvcrt.LK_LOCK, 1)
    except ImportError:
        import fcntl
        lock = lock_path.open('a+b')
        fcntl.flock(lock.fileno(), fcntl.LOCK_EX)
    try:
        if not re.fullmatch(r'[0-9a-f]{32}', session_id) or not _plain_diagnostic_path(root):
            raise ValueError('invalid diagnostic reservation')
        entries = [p for p in root.iterdir() if p.is_dir() and (p.name.startswith('session-') or p.name.startswith('.claim-'))]
        if len(entries) >= MAX_SESSIONS:
            # Full means full: stop collecting instead of deleting the user's evidence.
            return None
        # Create a visible slot placeholder before releasing the global lock.
        claim = root / ('.claim-' + session_id)
        claim.mkdir()
        return claim
    finally:
        try:
            import msvcrt
            lock.seek(0)
            msvcrt.locking(lock.fileno(), msvcrt.LK_UNLCK, 1)
        except ImportError:
            import fcntl
            fcntl.flock(lock.fileno(), fcntl.LOCK_UN)
        lock.close()


class DiagnosticSession:
    def __init__(self, root, *, flags, screenshots=True, coordinates=True, writer_hook=None,
                 capture_mode=None, session_metadata=None):
        self.root = Path(root)
        self.flags = {key: flags.get(key) is True for key in EXPERIMENT_KEYS}
        self.enabled = any(self.flags.values()) or bool(flags.get('record_diagnostics'))
        self.screenshots = bool(screenshots and flags.get('diagnostic_screenshots', True))
        self.coordinates = bool(coordinates and flags.get('diagnostic_coordinates', True))
        self.metadata = {
            'record_type': 'session',
            'version': DIAGNOSTIC_VERSION,
            'capture_mode': capture_mode if isinstance(capture_mode, str) and capture_mode in CAPTURE_MODES else 'unknown',
            'flags': self.flags.copy(),
        }
        self._describe_session(session_metadata)
        self.errors = queue.Queue(maxsize=1)
        self.q = queue.Queue(maxsize=QUEUE_SIZE)
        self.stop = threading.Event()
        self.writer_hook = writer_hook
        self._writer_failed = False
        self._emit_lock = threading.Lock()
        self._drops = 0
        self._started_at = time.monotonic()
        self._last = {}
        self.path = None
        self._reserved = False
        self._started = threading.Event()
        if self.enabled:
            self.session_id = uuid.uuid4().hex
            self.worker = threading.Thread(target=self._run, name='diagnostic-writer', daemon=True)
            self.worker.start()
            self._started.wait(.2)

    def _describe_session(self, metadata):
        """Closed-vocabulary session identity; never a path, handle or frame."""
        if not isinstance(metadata, dict):
            return
        area_id = metadata.get('area_id')
        if isinstance(area_id, (str, int)) and not isinstance(area_id, bool):
            area_id = str(area_id)
            if re.fullmatch(r'[0-9A-Za-z_-]{1,32}', area_id):
                self.metadata['area_id'] = area_id
        size = metadata.get('map_size')
        if (isinstance(size, (list, tuple)) and len(size) == 2
                and all(type(v) is int and 0 < v <= 100000 for v in size)):
            self.metadata['map_size'] = [int(size[0]), int(size[1])]

    def describe_capture(self, *, roi_requested=None, roi_effective=None, client_size=None,
                         crop_size=None, canonical_scale=None, terrain_mask=None):
        """First capture snapshot: effective geometry before the header is written.

        ``roi_requested`` is the configured ROI. ``roi_effective`` is the
        client-relative x, y, w, h actually captured (``context.box`` minus the
        client origin); a screen origin is never stored. ``canonical_scale`` is
        kept only for square crops, where one scalar is meaningful. Only fixed
        numeric/size fields are accepted; anything else is ignored. Later calls
        after the header is written are harmless.
        """
        self.metadata['capture_snapshot'] = 'first_sample'

        def box(value):
            values = tuple(value)
            if (len(values) == 4 and all(type(v) is int and 0 <= v <= 100000 for v in values)
                    and values[2] > 0 and values[3] > 0):
                return [int(v) for v in values]
            return None

        if roi_requested is not None:
            values = box(roi_requested)
            if values is not None:
                self.metadata['roi_requested'] = values
        if roi_effective is not None:
            values = box(roi_effective)
            if values is not None:
                self.metadata['roi_effective'] = values
        if client_size is not None:
            values = tuple(client_size)
            if len(values) == 2 and all(type(v) is int and 0 < v <= 100000 for v in values):
                self.metadata['client_size'] = [int(values[0]), int(values[1])]
        crop = None
        if crop_size is not None:
            values = tuple(crop_size)
            if len(values) == 2 and all(type(v) is int and 0 < v <= 4096 for v in values):
                crop = [int(values[0]), int(values[1])]
                self.metadata['crop_size'] = crop
        if (crop is not None and crop[0] == crop[1]
                and isinstance(canonical_scale, (int, float)) and not isinstance(canonical_scale, bool)):
            value = float(canonical_scale)
            if math.isfinite(value) and 0 < value <= 64:
                self.metadata['canonical_scale'] = round(value, 6)
        if terrain_mask is not None:
            self.metadata['terrain_mask'] = terrain_mask is True

    def _fail(self, exc):
        try:
            self.errors.put_nowait(str(exc))
        except queue.Full:
            pass
        self._writer_failed = True
        self.stop.set()

    def emit(self, event: DiagnosticEvent, *, crop: DiagnosticCrop | None = None):
        if not self.enabled or self._writer_failed:
            return False
        if not isinstance(event, DiagnosticEvent):
            raise TypeError('event must be DiagnosticEvent')
        if crop is not None and not self.screenshots:
            crop = None
        if crop is not None:
            if (not crop.valid_roi or crop.sample_id != event.sample_id or crop.backend != event.backend
                    or crop.generation != event.generation or event.captured_at is None or crop.captured_at != event.captured_at):
                crop = None
        if crop is not None:
            if (not isinstance(crop.width, int) or not isinstance(crop.height, int) or crop.width < 1 or crop.height < 1
                    or crop.width * crop.height > 262144 or not isinstance(crop.rgb, bytes)
                    or len(crop.rgb) != crop.width * crop.height * 3):
                crop = None
        if event.event not in EVENTS or event.stage not in STAGES or event.reason not in REASONS or event.backend not in BACKENDS or event.source not in SOURCES:
            return False
        if event.captured_at is not None and _num(event.captured_at, 0, 86_400_000) is None:
            return False
        if (not isinstance(event.sample_id, str) or not event.sample_id.isascii()
                or not event.sample_id.isdecimal() or len(event.sample_id) > MAX_SAMPLE_ID_CHARS):
            return False
        if len(event.reason) > MAX_REASON_CHARS:
            return False
        elapsed = _num(event.elapsed_ms, 0, 86_400_000)
        capture_ms = _num(event.capture_ms, 0, 86_400_000) if event.capture_ms is not None else None
        generation = event.generation if isinstance(event.generation, int) and 0 <= event.generation <= 2**31 - 1 else None
        count = event.candidate_count if isinstance(event.candidate_count, int) and not isinstance(event.candidate_count, bool) and 0 <= event.candidate_count <= 1000 else None
        scale = None
        if event.candidate_scale is not None:
            scale = _num(event.candidate_scale, .05, 10.)
            if scale is None:
                return False
        if event.proposal_backend not in PROPOSAL_BACKENDS:
            return False
        if elapsed is None or (event.capture_ms is not None and capture_ms is None) or (event.generation is not None and generation is None) or (event.candidate_count is not None and count is None):
            return False
        row = {'event': event.event, 'elapsed_ms': round((time.monotonic() - self._started_at) * 1000, 3),
               'captured_at': event.captured_at, 'capture_ms': capture_ms, 'sample_id': event.sample_id, 'stage': event.stage,
               'reason': event.reason, 'backend': event.backend, 'generation': generation, 'source': event.source,
               'candidate_count': count}
        if scale is not None:
            row['candidate_scale'] = scale
        if event.proposal_backend:
            row['proposal_backend'] = event.proposal_backend
        for field in ('scores', 'timings_ms'):
            vals = getattr(event, field)
            max_len = 4
            if vals is not None:
                if not isinstance(vals, (tuple, list)) or len(vals) > max_len:
                    return False
                clean = [_num(v, -1_000_000, 1_000_000) for v in vals]
                if any(v is None for v in clean):
                    return False
                row[field] = clean
        if self.coordinates:
            if event.candidate_xy is not None and event.trusted_xy is not None:
                return False
            for field in ('candidate_xy', 'trusted_xy'):
                xy = _xy(getattr(event, field))
                if getattr(event, field) is not None and xy is None:
                    return False
                if xy is not None:
                    row[field] = xy
        encoded = (json.dumps(row, ensure_ascii=True, allow_nan=False, separators=(',', ':')) + '\n').encode('ascii')
        if len(encoded) > MAX_EVENT_BYTES:
            return False
        with self._emit_lock:
            if self.stop.is_set():
                return False
            now = time.monotonic()
            key = (event.event, event.stage)
            if key in self._last and now - self._last[key] < 1 and event.event not in KEY_EVENTS:
                self._drops += 1
                return False
            # Same-frame failures and an async no_candidate that carries its true
            # origin frame keep an independent 1 s budget so a lock image cannot
            # starve them. The origin identity itself is enforced by the worker;
            # this only decides whether the already-matched crop is stored. The
            # unchanged count/byte caps still bound the whole session.
            priority = (event.event in ('rejected', 'no_candidate')
                        or (event.event == 'verification'
                            and event.reason in ('correlation_failed', 'insufficient_evidence')))
            same_capture = (event.sample_id, event.captured_at) == self._last.get('_crop_sample')
            if crop is not None and same_capture and event.event != 'no_candidate':
                crop = None  # The same captured frame is normally stored once.
            budget = '_image_priority' if priority else '_image'
            if crop is not None and now - self._last.get(budget, -math.inf) < 1:
                crop = None
            try:
                self.q.put_nowait((row, crop))
            except queue.Full:
                self._drops += 1
                return False
            self._last[key] = now
            if crop is not None:
                self._last['_crop_sample'] = (event.sample_id, event.captured_at)
                self._last[budget] = now
            return True

    def _run(self):
        try:
            if self.writer_hook:
                self.writer_hook()
            if not _plain_diagnostic_path(self.root):
                raise OSError('定位诊断目录不能通过链接或重解析点重定向')
            self.root.mkdir(parents=True, exist_ok=True)
            claim = _reserve(self.root, self.session_id)
            if claim is None:
                self._fail(OSError('session limit reached; collection stopped'))
                self._started.set()
                return
            self.path = self.root / ('session-' + self.session_id)
            claim.rename(self.path)
            self._reserved = True
            self._started.set()
            log = self.path / 'events.jsonl'
            header = None  # Serialized at first write so first-sample geometry is included.
            used = image_bytes = image_count = 0
            images_full = False
            while not self.stop.is_set() or not self.q.empty():
                try:
                    row, crop = self.q.get(timeout=.05)
                except queue.Empty:
                    continue
                with self._emit_lock:
                    if self._drops:
                        row['dropped_events'] = self._drops
                        self._drops = 0
                if crop is not None and not images_full:
                    from PIL import Image
                    out = io.BytesIO()
                    Image.frombytes('RGB', (crop.width, crop.height), crop.rgb).save(out, format='JPEG', quality=80)
                    image = out.getvalue()
                    if image_count < MAX_IMAGE_COUNT and image_bytes + len(image) <= MAX_IMAGES:
                        name = f'image-{image_count:03d}-{row["sample_id"]}.jpg'
                        (self.path / name).write_bytes(image)
                        row['image_file'] = name
                        image_count += 1
                        image_bytes += len(image)
                        images_full = image_count >= MAX_IMAGE_COUNT or image_bytes >= MAX_IMAGES
                    else:
                        images_full = True
                    if images_full:
                        self.screenshots = False
                        row['images_capped'] = True
                encoded = (json.dumps(row, ensure_ascii=True, allow_nan=False, separators=(',', ':')) + '\n').encode('ascii')
                if not used and header is None:
                    header = (json.dumps(self.metadata, ensure_ascii=True, allow_nan=False,
                                         separators=(',', ':')) + '\n').encode('ascii')
                payload = header + encoded if not used else encoded
                if len(encoded) > MAX_EVENT_BYTES or used + len(payload) > MAX_JSONL:
                    self._fail(OSError('JSONL limit reached; collection stopped'))
                    break
                with log.open('ab') as stream:
                    stream.write(payload)
                used += len(payload)
                if used >= MAX_JSONL:
                    self._fail(OSError('JSONL limit reached; collection stopped'))
        except Exception as exc:
            self._fail(exc)
            self._started.set()
        finally:
            if self._reserved and self.path is not None:
                # The writer is done with this tree before it becomes eligible
                # for rotation. A process killed mid-write never sets the marker.
                try:
                    (self.path / '.finished').touch(exist_ok=False)
                except OSError:
                    pass

    def report_descriptor(self):
        """Exact, closed-vocabulary identity of this session for the tracking report.

        Cheap and non-blocking: it never joins the writer, never scans the
        directory (state is resolved by the exporter) and never guesses which
        session looks newest. The folder is a relative token; the absolute
        directory stays internal and never reaches the report.
        """
        if not self.enabled:
            return '', 'not_enabled', ''
        session_id = getattr(self, 'session_id', '')
        path = self.path
        if not isinstance(session_id, str) or re.fullmatch(r'[0-9a-f]{32}', session_id) is None or path is None:
            return '', 'pending', ''
        return SESSION_FOLDER_PREFIX + session_id, 'linked', str(path.absolute())

    def close(self, timeout=.25):
        if self.enabled:
            with self._emit_lock:
                self.stop.set()
            self.worker.join(max(0, timeout))

