"""Bounded, local-only diagnostic sessions. Only explicit tracking fields are serialized."""
from dataclasses import dataclass
import io
import json
import math
from pathlib import Path
import queue
import threading
import time
import uuid

DIAGNOSTIC_VERSION = '0.2.5-local11'
CAPTURE_MODES = frozenset({'fixed', 'foreground_compat', 'replay'})
EXPERIMENT_KEYS = ('experimental_boss', 'experimental_egg', 'experimental_coarse', 'experimental_recovery', 'experimental_continuous')

MAX_SESSIONS = 16
MAX_JSONL = 4 * 1024 * 1024
MAX_IMAGES = 12 * 1024 * 1024
MAX_IMAGE_COUNT = 120
MAX_EVENT_BYTES = 4096
MAX_REASON_CHARS = 80
MAX_SAMPLE_ID_CHARS = 12
QUEUE_SIZE = 64
LOCK_INIT_TIMEOUT = 2.0
EVENTS = frozenset({'no_frame', 'search_failed', 'rejected', 'locked', 'lost', 'mask_hit', 'coarse_candidate', 'verification', 'motion_veto', 'timeout', 'no_candidate', 'proposal'})
STAGES = EVENTS | {'mask', 'mask_hit', 'mask_ignored', 'verify_current', 'verify_second', 'continuous_verify', 'motion_veto', 'timeout', 'no_candidate', 'duplicate', 'proposal', 'search_started', 'rejected', ''}
KEY_EVENTS = EVENTS - {'no_frame'}
REASONS = frozenset({'', 'timeout', 'stale', 'invalid', 'insufficient_evidence', 'motion_conflict', 'no_candidate', 'candidate', 'proposal', 'rejected', 'budget', 'duplicate', 'pending_recheck', 'mask_rejected', 'correlation_failed', 'correlation_succeeded'})
BACKENDS = frozenset({'', 'window', 'screen', 'replay'})
SOURCES = frozenset({'', 'candidate', 'sift', 'loftr', 'dense', 'coarse', 'standard',
                     'none', 'local', 'relock', 'recovery', 'recovery_local', 'continuous', 'continuous_new_terrain', 'continuous_overlap', 'continuous_relaxed', 'mosaic_atlas', 'recording', 'boss', 'egg', 'mask'})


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
    """Reserve one counted session-directory slot; placeholders are treated as existing sessions."""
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
        claimed = sum(1 for p in root.iterdir() if p.is_dir() and (p.name.startswith('session-') or p.name.startswith('.claim-')))
        if claimed >= MAX_SESSIONS:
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
    def __init__(self, root, *, flags, screenshots=True, coordinates=True, writer_hook=None, capture_mode=None):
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
        self._reservation_error = False
        if self.enabled:
            self.session_id = uuid.uuid4().hex
            self.worker = threading.Thread(target=self._run, name='diagnostic-writer', daemon=True)
            self.worker.start()
            self._started.wait(.2)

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
        if elapsed is None or (event.capture_ms is not None and capture_ms is None) or (event.generation is not None and generation is None) or (event.candidate_count is not None and count is None):
            return False
        row = {'event': event.event, 'elapsed_ms': round((time.monotonic() - self._started_at) * 1000, 3),
               'captured_at': event.captured_at, 'capture_ms': capture_ms, 'sample_id': event.sample_id, 'stage': event.stage,
               'reason': event.reason, 'backend': event.backend, 'generation': generation, 'source': event.source,
               'candidate_count': count}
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
            if crop is not None and now - self._last.get('_image', -math.inf) < 1:
                crop = None
            try:
                self.q.put_nowait((row, crop))
            except queue.Full:
                self._drops += 1
                return False
            self._last[key] = now
            if crop is not None:
                self._last['_image'] = now
            return True

    def _run(self):
        try:
            if self.writer_hook:
                self.writer_hook()
            self.root.mkdir(parents=True, exist_ok=True)
            if self.root.is_symlink():
                raise OSError('diagnostic directory may not be redirected')
            claim = _reserve(self.root, self.session_id)
            if claim is None:
                self._reservation_error = True
                self._fail(OSError('session limit reached; collection stopped'))
                self._started.set()
                return
            self.path = self.root / ('session-' + self.session_id)
            claim.rename(self.path)
            self._reserved = True
            self._started.set()
            log = self.path / 'events.jsonl'
            header = (json.dumps(self.metadata, ensure_ascii=True, allow_nan=False, separators=(',', ':')) + '\n').encode('ascii')
            used = image_bytes = image_count = 0
            while not self.stop.is_set() or not self.q.empty():
                try:
                    row, crop = self.q.get(timeout=.05)
                except queue.Empty:
                    continue
                with self._emit_lock:
                    if self._drops:
                        row['dropped_events'] = self._drops
                        self._drops = 0
                if crop is not None:
                    from PIL import Image
                    out = io.BytesIO()
                    Image.frombytes('RGB', (crop.width, crop.height), crop.rgb).save(out, format='JPEG', quality=80)
                    image = out.getvalue()
                    if image_count >= MAX_IMAGE_COUNT or image_bytes + len(image) > MAX_IMAGES:
                        self._fail(OSError('image limit reached; collection stopped'))
                        break
                    name = f'image-{image_count:03d}-{row["sample_id"]}.jpg'
                    (self.path / name).write_bytes(image)
                    row['image_file'] = name
                    image_count += 1
                    image_bytes += len(image)
                encoded = (json.dumps(row, ensure_ascii=True, allow_nan=False, separators=(',', ':')) + '\n').encode('ascii')
                payload = encoded if used else header + encoded
                if len(encoded) > MAX_EVENT_BYTES or used + len(payload) > MAX_JSONL:
                    self._fail(OSError('JSONL limit reached; collection stopped'))
                    break
                with log.open('ab') as stream:
                    stream.write(payload)
                used += len(payload)
                if used >= MAX_JSONL or image_count >= MAX_IMAGE_COUNT or image_bytes >= MAX_IMAGES:
                    self._fail(OSError('session limit reached; collection stopped'))
        except Exception as exc:
            self._fail(exc)
            self._started.set()

    def close(self, timeout=.25):
        if self.enabled:
            with self._emit_lock:
                self.stop.set()
            self.worker.join(max(0, timeout))
