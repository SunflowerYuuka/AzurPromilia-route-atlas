"""Bounded live-navigation telemetry: counts, relative times and an opaque session token.

The export never contains frames, coordinates, raw errors or filesystem paths.
The linked diagnostic folder is an opaque relative token; its absolute location
stays inside this process.
"""

import json
import re
import time
from collections import deque
from dataclasses import asdict, dataclass
from enum import Enum, auto
from pathlib import Path
from threading import Lock

from tracking_diagnostics import DIAGNOSTIC_VERSION, SESSION_FOLDER_PREFIX, _plain_diagnostic_path

_CAPTURE_MODES = ('fixed', 'foreground_compat')
_TRACKER_PROFILES = ('reference_tracker', 'fast_sift', 'fast_sift_loftr_fallback',
                     'legacy_sift', 'legacy_sift_loftr_fallback')


_WINDOW_SECONDS = 60
_MAX_EVENTS = 1024
_latest = None
_latest_lock = Lock()

SCHEMA_VERSION = 2

# Bounded, ordered reason vocabulary. Only these tokens can reach an export;
# every other observation keeps its primary category and no reason layer.
# At most one reason is recorded per independent update (the note that decided
# the primary category), so reason counts never exceed that category's count.
SEARCH_REASONS = (
    ('standard', ('sift_miss', 'loftr_not_configured', 'no_index_candidate',
                  'inference_rejected', 'precheck_skipped', 'execution_error', 'timeout')),
    ('coarse', ('no_match', 'execution_error', 'timeout')),
)
_SEARCH_TOKENS = frozenset(layer + '_' + reason for layer, reasons in SEARCH_REASONS for reason in reasons)

# Closed vocabulary for the linked screenshot directory. Never a path or an
# inference about which directory looks newest.
DIAGNOSTIC_STATES = ('not_enabled', 'pending', 'linked', 'writing', 'closed', 'closed_no_images', 'missing')
_SESSION_ID = re.compile(r'[0-9a-f]{32}')


class Observation(Enum):
    WORKER_LOCK = auto()
    NO_FRAME = auto()
    NO_CANDIDATE = auto()
    VERIFICATION_REJECTED = auto()
    UNCLASSIFIED = auto()


@dataclass(frozen=True, slots=True)
class LossEpisode:
    start_s: float
    worker_recovery_s: float | None
    left_censored: bool
    no_frame_gaps: int
    no_candidate: int
    verification_rejected: int
    unclassified: int


@dataclass(frozen=True, slots=True)
class ReasonCount:
    layer: str
    reason: str
    count: int


@dataclass(frozen=True, slots=True)
class KeyTimes:
    """Last retained occurrence of each outcome, relative to the window start."""
    last_lock_s: float | None = None
    last_capture_gap_start_s: float | None = None
    open_capture_gap_since_s: float | None = None
    last_no_candidate_s: float | None = None
    last_verification_rejected_s: float | None = None
    last_unclassified_s: float | None = None


@dataclass(frozen=True, slots=True)
class DiagnosticsLink:
    """Exact diagnostic session frozen with this report; the directory is internal."""
    folder: str = ''
    session_id: str = ''
    directory: str = ''
    state: str = 'not_enabled'


@dataclass(frozen=True, slots=True)
class ReportSnapshot:
    window_seconds: float
    capacity_limited: bool
    capture_mode: str
    tracker_profile: str
    ever_worker_acquired: bool
    first_worker_acquisition_s: float | None
    worker_locks: int
    worker_recoveries: int
    loss_episodes: tuple[LossEpisode, ...]
    no_frame_gap_open: bool
    no_frame_gaps: int
    no_candidate: int
    verification_rejected: int
    unclassified: int
    reasons: tuple[ReasonCount, ...] = ()
    key_times: KeyTimes = KeyTimes()
    diagnostics: DiagnosticsLink = DiagnosticsLink()


@dataclass(frozen=True, slots=True)
class _Event:
    when: float
    observation: Observation
    first_lock: bool
    loss_started: bool
    recovered: bool
    frame_gap_started: bool
    episode_gap_started: bool
    reason: str = ''


class TrackingReport:
    """One live session; a worker records events and the caller freezes on close.

    The ring stores only closed-vocabulary observation types, booleans, bounded
    reason tokens and monotonic times. The export uses offsets from the final
    window's start.
    """

    def __init__(self, *, capture_mode=None, clock=time.monotonic):
        self._capture_mode = capture_mode if type(capture_mode) is str and capture_mode in _CAPTURE_MODES else 'unknown'
        self._tracker_profile = 'unknown'
        self._clock = clock
        self._lock = Lock()
        self._started = clock()
        self._events = deque()
        self._prefix_loss = False
        self._last_capacity_drop = -float('inf')
        self._seen_lock = self._in_loss = self._in_frame_gap = False
        self._gap_started_at = None
        self._diagnostics = None
        self._finished = None

    def _discard_oldest(self):
        event = self._events.popleft()
        if event.loss_started or event.recovered:
            self._prefix_loss = event.loss_started
        return event.when

    def _age(self, now):
        if not self._events or now - self._events[0].when > _WINDOW_SECONDS:
            cutoff = now - _WINDOW_SECONDS
            while self._events and self._events[0].when < cutoff:
                self._discard_oldest()

    def tracker_ready(self, profile):
        """Record the closed-vocabulary configured profile after setup succeeds."""
        with self._lock:
            if self._finished is None and type(profile) is str and profile in _TRACKER_PROFILES:
                self._tracker_profile = profile

    def attach_diagnostics(self, session):
        """Link the exact diagnostic session of this navigation; never guessed."""
        with self._lock:
            if self._finished is None:
                self._diagnostics = session

    def frame_received(self):
        """End a no-frame run even if the usable image is a duplicate."""
        with self._lock:
            if self._finished is None:
                self._in_frame_gap = False

    def observe(self, observation, *, breaks_lock=False, reason=''):
        """Record one independent frame outcome or one acquisition-gap signal."""
        if type(observation) is not Observation:
            raise TypeError('Expected an Observation')
        if type(reason) is not str or reason not in _SEARCH_TOKENS:
            reason = ''  # Free text can never enter the bounded reason layer.
        with self._lock:
            if self._finished is not None:
                return
            now = self._clock()
            self._age(now)
            lock = observation is Observation.WORKER_LOCK
            no_frame = observation is Observation.NO_FRAME
            first_lock = lock and not self._seen_lock
            recovered = lock and self._in_loss
            loss_started = not lock and breaks_lock and self._seen_lock and not self._in_loss
            frame_gap_started = no_frame and not self._in_frame_gap
            if frame_gap_started:
                self._gap_started_at = now
            self._in_frame_gap = no_frame
            self._seen_lock |= lock
            self._in_loss = (self._in_loss or loss_started) and not recovered
            if no_frame and not (frame_gap_started or loss_started):
                return  # Polls inside a gap aren't independent observations.
            if len(self._events) == _MAX_EVENTS:
                self._last_capacity_drop = self._discard_oldest()
            self._events.append(_Event(now, observation, first_lock, loss_started, recovered,
                                       frame_gap_started, no_frame and self._in_loss, reason))

    def finish(self):
        """Freeze the last 60 seconds as of navigation termination; publish once.

        The descriptor is read outside the lock because it touches the session
        directory. If ``attach_diagnostics`` lands between that read and the
        freeze, the loop retries so the published report always names the exact
        session that was linked at the moment it froze.
        """
        global _latest
        while True:
            with self._lock:
                if self._finished is not None:
                    return self._finished
                session = self._diagnostics
            diagnostics = self._diagnostics_link(session)
            with self._lock:
                if self._finished is not None:
                    return self._finished
                if self._diagnostics is not session:
                    continue  # An attach raced this freeze; retry with the exact session.
                now = self._clock()
                self._age(now)
                self._finished = self._summarize(now, diagnostics)
                self._events.clear()
                with _latest_lock:
                    _latest = self._finished
                return self._finished

    def _diagnostics_link(self, session):
        """Closed-vocabulary identity of the linked session; never a scan of the root."""
        describe = getattr(session, 'report_descriptor', None) if session is not None else None
        if describe is None:
            return DiagnosticsLink()
        try:
            folder, state, directory = describe()
        except Exception:
            return DiagnosticsLink(state='pending')
        if state not in DIAGNOSTIC_STATES:
            return DiagnosticsLink(state='pending')
        if not isinstance(folder, str) or not folder.startswith(SESSION_FOLDER_PREFIX):
            return DiagnosticsLink(state=state if state in ('not_enabled', 'pending') else 'pending')
        session_id = folder[len(SESSION_FOLDER_PREFIX):]
        if _SESSION_ID.fullmatch(session_id) is None:
            return DiagnosticsLink(state='pending')
        return DiagnosticsLink(folder, session_id,
                               directory if isinstance(directory, str) else '', state)

    def _summarize(self, now, diagnostics):
        start = max(self._started, now - _WINDOW_SECONDS)
        first = None
        counts = dict.fromkeys(Observation, 0)
        recoveries, episodes = 0, []
        onset = 0.0 if self._prefix_loss else None
        left_censored = self._prefix_loss
        reason_counts = [0, 0, 0, 0]
        reason_index = {Observation.NO_FRAME: 0, Observation.NO_CANDIDATE: 1,
                        Observation.VERIFICATION_REJECTED: 2, Observation.UNCLASSIFIED: 3}
        last = {}
        tokens = dict.fromkeys(_SEARCH_TOKENS, 0)
        for event in self._events:
            at = round(event.when - start, 3)
            kind = event.observation
            if kind is not Observation.NO_FRAME or event.frame_gap_started:
                counts[kind] += 1
                last[kind] = at
            if event.reason:
                tokens[event.reason] += 1
            if event.first_lock:
                first = at
            if event.loss_started:
                onset, left_censored = at, False
            if event.recovered:
                recoveries += 1
                episodes.append(LossEpisode(onset, at, left_censored, *reason_counts))
                onset, reason_counts = None, [0, 0, 0, 0]
            elif onset is not None and kind in reason_index:
                if kind is not Observation.NO_FRAME or event.episode_gap_started:
                    reason_counts[reason_index[kind]] += 1
        if onset is not None:
            episodes.append(LossEpisode(onset, None, left_censored, *reason_counts))
        open_since = None
        if self._in_frame_gap and self._gap_started_at is not None and self._gap_started_at >= start:
            open_since = round(self._gap_started_at - start, 3)
        key_times = KeyTimes(last.get(Observation.WORKER_LOCK), last.get(Observation.NO_FRAME), open_since,
                             last.get(Observation.NO_CANDIDATE), last.get(Observation.VERIFICATION_REJECTED),
                             last.get(Observation.UNCLASSIFIED))
        reasons = tuple(ReasonCount(layer, reason, tokens[layer + '_' + reason])
                        for layer, reasons in SEARCH_REASONS for reason in reasons)
        return ReportSnapshot(round(now - start, 3), self._last_capacity_drop >= start,
                              self._capture_mode, self._tracker_profile, self._seen_lock, first,
                              counts[Observation.WORKER_LOCK], recoveries, tuple(episodes), self._in_frame_gap,
                              *(counts[kind] for kind in reason_index), reasons, key_times, diagnostics)


def latest_ended_report():
    """Return an immutable ended-live snapshot, or None; never expose an active ring."""
    with _latest_lock:
        return _latest


_LIMITATIONS = (
    'Worker results are before HUD acceptance and do not prove position accuracy or arrival.',
    'Tracker profile describes setup, not which engine processed a frame. Unknown means setup did not report a profile.',
    'Frame outcomes count changed image content within the current capture continuity, not repeated UI ticks.',
    'No-frame counts continuous acquisition or validation gap starts; poll misses alone do not imply loss. '
    'An open gap may predate the report window. A gap that starts before loss can count inside the episode '
    'if a capture veto starts that episode.',
    'Each independent update has one primary outcome (lock, verification rejection, no candidate, or '
    'unclassified, in that order). Search results are counted when consumed, not when their source frame was taken.',
    'No candidate means a completed search returned no candidate, not that it generated no internal proposals.',
    'Search reasons are a separate layer that never changes the four primary outcome counts. Standard search '
    'splits a completed miss into SIFT miss (SIFT was the only stage; the tracker profile shows whether a dense '
    'fallback was configured), LoFTR not configured (a checkpoint was requested but no model was loaded), '
    'no indexed candidate (so no inference ran), precheck skipped (the verifier rejected its inputs before any '
    'inference), and inference rejected; a failed or timed-out attempt stays unclassified in the primary layer.',
    'Search reasons cover only standard and coarse searches of the fast tracker. A coarse attempt that was '
    'throttled before searching has no reason. Reference and legacy trackers keep their existing unclassified '
    'category, and other vetoes are not split further.',
    'Unclassified includes paths without specific phase evidence (reference and non-fast trackers), '
    'waiting, and other worker vetoes. Zero category counts do not show that the underlying stage never failed.',
    'All-zero observations with no open gap or loss mean no retained evidence, not confirmed healthy tracking.',
    'Initial acquisition is only shown if observed in the retained interval. Left-censored losses began '
    'before retained evidence; a null recovery means none was observed before navigation ended.',
    'Key relative times are the last retained occurrence inside the report window; a null value means it was '
    'not observed there, not that it never happened.',
    'The diagnostics folder is an opaque relative token for the exact session linked when this report was '
    'frozen; it is never guessed from the newest directory and no absolute path is exported. Its state is '
    'evaluated when the report is written, so the same snapshot exported later can report a later state. '
    'A missing directory means the recorded session was moved or deleted.',
    'The Chinese summary is assembled from the counts and closed-vocabulary states above only; it contains no '
    'frames, coordinates, raw errors, absolute paths or free text.',
    'Times are relative to the start of the reported interval; counts may be incomplete if capacity-limited.',
)


def _seconds(value):
    return '未观测到' if value is None else f'{value:.3f}s'


_IMAGE_NAME = re.compile(r'image-[0-9]{3}-[0-9]{1,12}\.jpg')
_MAX_SCANNED_ENTRIES = 512


def _diagnostics_payload(link):
    """Identity is frozen at finish; the directory state is re-read exactly here.

    The scan is bounded, accepts only the writer's own image names, and refuses
    redirected directories, so a tampered or busy folder cannot inflate counts.
    """
    state = link.state if link.state in DIAGNOSTIC_STATES else 'not_enabled'
    images = None
    if link.folder and link.directory:
        try:
            path = Path(link.directory)
            if not path.is_dir() or not _plain_diagnostic_path(path):
                state = 'missing'
            else:
                images = 0
                for scanned, entry in enumerate(path.iterdir()):
                    if scanned >= _MAX_SCANNED_ENTRIES:
                        break
                    if _IMAGE_NAME.fullmatch(entry.name):
                        images += 1
                state = (('closed' if images else 'closed_no_images')
                         if (path / '.finished').exists() else 'writing')
        except OSError:
            state, images = 'missing', None
    elif state == 'linked':
        state = 'pending'  # Identity only; no directory to inspect.
    return {'folder': link.folder or None, 'session_id': link.session_id or None,
            'state': state, 'images': images}


def _diagnostics_text(diagnostics):
    state, folder, images = diagnostics['state'], diagnostics['folder'], diagnostics['images']
    if state == 'not_enabled':
        return '本次导航未开启定位诊断，无对应截图目录。'
    if state == 'pending':
        return '诊断会话尚未建立，暂无截图目录。'
    if state == 'missing':
        return f'相对目录 {folder} 缺失（可能已移动或删除）。' if folder else '诊断目录缺失。'
    if state == 'writing':
        return f'相对目录 {folder} 仍在写入。'
    if state == 'closed':
        return f'相对目录 {folder} 已关闭，共 {images} 张截图。'
    return f'相对目录 {folder} 已关闭，但没有截图。'


def _summary_zh(snapshot, reasons, diagnostics):
    """Bounded Chinese summary: fixed labels plus counts, never free text."""
    times = snapshot.key_times
    if not snapshot.no_frame_gap_open:
        gap = '当前无断档'
    elif times.open_capture_gap_since_s is None:
        gap = '当前仍在断档，起点早于本报告窗口'
    else:
        gap = f'当前仍在断档，自 {times.open_capture_gap_since_s:.3f}s 起'
    standard, coarse = reasons['standard'], reasons['coarse']
    return (
        f'最近 {snapshot.window_seconds:.3f} 秒（容量限制：{"是" if snapshot.capacity_limited else "否"}）：'
        f'worker 锁定 {snapshot.worker_locks} 次（首次 {_seconds(snapshot.first_worker_acquisition_s)}，'
        f'最后 {_seconds(times.last_lock_s)}）；恢复 {snapshot.worker_recoveries} 次；'
        f'取景断档开始 {snapshot.no_frame_gaps} 次（{gap}）；'
        f'无候选 {snapshot.no_candidate} 次；复核拒绝 {snapshot.verification_rejected} 次；'
        f'未分类 {snapshot.unclassified} 次。'
        f'搜索原因：标准搜索 SIFT 未命中 {standard["sift_miss"]} 次、'
        f'LoFTR 未配置 {standard["loftr_not_configured"]} 次、'
        f'无索引候选 {standard["no_index_candidate"]} 次、推理拒绝 {standard["inference_rejected"]} 次、'
        f'预检跳过 {standard["precheck_skipped"]} 次、'
        f'执行异常 {standard["execution_error"]} 次、超时 {standard["timeout"]} 次；'
        f'粗搜未命中 {coarse["no_match"]} 次、执行异常 {coarse["execution_error"]} 次、'
        f'超时 {coarse["timeout"]} 次。'
        f'截图目录：{_diagnostics_text(diagnostics)}'
        f'本报告只记录 worker 观测，不证明定位准确，也不证明已到达。'
    )


def _payload(snapshot):
    reasons = {layer: {reason: 0 for reason in reasons} for layer, reasons in SEARCH_REASONS}
    for item in snapshot.reasons:
        if item.layer in reasons and item.reason in reasons[item.layer]:
            reasons[item.layer][item.reason] = item.count
    diagnostics = _diagnostics_payload(snapshot.diagnostics)
    counts = {
        'capture': {'gap_starts': snapshot.no_frame_gaps, 'gap_open': snapshot.no_frame_gap_open},
        'search': {'no_candidate': snapshot.no_candidate, 'reasons': reasons},
        'verification': {'rejected': snapshot.verification_rejected},
        'worker': {'locks': snapshot.worker_locks, 'recoveries': snapshot.worker_recoveries,
                   'unclassified': snapshot.unclassified},
    }
    return {
        'schema_version': SCHEMA_VERSION,
        'app_version': DIAGNOSTIC_VERSION,
        'evidence_scope': 'tracking_worker_only',
        'summary_zh': _summary_zh(snapshot, reasons, diagnostics),
        'limitations': _LIMITATIONS,
        'window_seconds': snapshot.window_seconds,
        'capacity_limited': snapshot.capacity_limited,
        'capture_mode': snapshot.capture_mode,
        'tracker_profile': snapshot.tracker_profile,
        'ever_worker_acquired': snapshot.ever_worker_acquired,
        'first_worker_acquisition_s': snapshot.first_worker_acquisition_s,
        'worker_locks': snapshot.worker_locks,
        'worker_recoveries': snapshot.worker_recoveries,
        'loss_episodes': [asdict(episode) for episode in snapshot.loss_episodes],
        'no_frame_gap_open': snapshot.no_frame_gap_open,
        'no_frame_gaps': snapshot.no_frame_gaps,
        'no_candidate': snapshot.no_candidate,
        'verification_rejected': snapshot.verification_rejected,
        'unclassified': snapshot.unclassified,
        'counts': counts,
        'key_times': asdict(snapshot.key_times),
        'diagnostics': diagnostics,
    }


def export_report(snapshot, path):
    """Export the selected snapshot without overwriting an existing destination."""
    if type(snapshot) is not ReportSnapshot:
        raise TypeError('Expected a ReportSnapshot')
    text = json.dumps(_payload(snapshot), indent=2, ensure_ascii=False, allow_nan=False) + '\n'
    with open(path, 'x', encoding='utf-8') as stream:
        stream.write(text)
