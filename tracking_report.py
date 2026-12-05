"""Bounded live-navigation telemetry; no frames, identifiers or diagnostics sink."""

import json
import time
from collections import deque
from dataclasses import asdict, dataclass
from enum import Enum, auto
from threading import Lock

from error_log import VERSION

_CAPTURE_MODES = ('fixed', 'foreground_compat')
_TRACKER_PROFILES = ('reference_tracker', 'fast_sift', 'fast_sift_loftr_fallback',
                     'legacy_sift', 'legacy_sift_loftr_fallback')


_WINDOW_SECONDS = 60
_MAX_EVENTS = 1024
_latest = None
_latest_lock = Lock()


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


@dataclass(frozen=True, slots=True)
class _Event:
    when: float
    observation: Observation
    first_lock: bool
    loss_started: bool
    recovered: bool
    frame_gap_started: bool
    episode_gap_started: bool


class TrackingReport:
    """One live session; a worker records events and the caller freezes on close.

    The ring stores only closed-vocabulary observation types, booleans and
    monotonic times. The export uses offsets from the final window's start.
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

    def frame_received(self):
        """End a no-frame run even if the usable image is a duplicate."""
        with self._lock:
            if self._finished is None:
                self._in_frame_gap = False

    def observe(self, observation, *, breaks_lock=False):
        """Record one independent frame outcome or one acquisition-gap signal."""
        if type(observation) is not Observation:
            raise TypeError('Expected an Observation')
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
            self._in_frame_gap = no_frame
            self._seen_lock |= lock
            self._in_loss = (self._in_loss or loss_started) and not recovered
            if no_frame and not (frame_gap_started or loss_started):
                return  # Polls inside a gap aren't independent observations.
            if len(self._events) == _MAX_EVENTS:
                self._last_capacity_drop = self._discard_oldest()
            self._events.append(_Event(now, observation, first_lock, loss_started, recovered,
                                       frame_gap_started, no_frame and self._in_loss))

    def finish(self):
        """Freeze the last 60 seconds as of navigation termination; publish once."""
        global _latest
        with self._lock:
            if self._finished is None:
                now = self._clock()
                self._age(now)
                self._finished = self._summarize(now)
                self._events.clear()
                with _latest_lock:
                    _latest = self._finished
            return self._finished

    def _summarize(self, now):
        start = max(self._started, now - _WINDOW_SECONDS)
        first = None
        counts = dict.fromkeys(Observation, 0)
        recoveries, episodes = 0, []
        onset = 0.0 if self._prefix_loss else None
        left_censored = self._prefix_loss
        reason_counts = [0, 0, 0, 0]
        reason_index = {Observation.NO_FRAME: 0, Observation.NO_CANDIDATE: 1,
                        Observation.VERIFICATION_REJECTED: 2, Observation.UNCLASSIFIED: 3}
        for event in self._events:
            at = round(event.when - start, 3)
            kind = event.observation
            if kind is not Observation.NO_FRAME or event.frame_gap_started:
                counts[kind] += 1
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
        return ReportSnapshot(round(now - start, 3), self._last_capacity_drop >= start,
                              self._capture_mode, self._tracker_profile, self._seen_lock, first,
                              counts[Observation.WORKER_LOCK], recoveries, tuple(episodes), self._in_frame_gap,
                              *(counts[kind] for kind in reason_index))


def latest_ended_report():
    """Return an immutable ended-live snapshot, or None; never expose an active ring."""
    with _latest_lock:
        return _latest


def export_report(snapshot, path):
    """Export the selected snapshot without overwriting an existing destination."""
    if type(snapshot) is not ReportSnapshot:
        raise TypeError('Expected a ReportSnapshot')
    payload = {
        'schema_version': 1,
        'app_version': VERSION,
        'evidence_scope': 'tracking_worker_only',
        'limitations': (
            'Worker results are before HUD acceptance and do not prove position accuracy or arrival.',
            'Tracker profile describes setup, not which engine processed a frame. Unknown means setup did not report a profile.',
            'Frame outcomes count changed image content within the current capture continuity, not repeated UI ticks.',
            'No-frame counts continuous acquisition or validation gap starts; poll misses alone do not imply loss. '
            'An open gap may predate the report window. A gap that starts before loss can count inside the episode '
            'if a capture veto starts that episode.',
            'Each independent update has one primary outcome (lock, verification rejection, no candidate, or '
            'unclassified, in that order). Search results are counted when consumed, not when their source frame was taken.',
            'No candidate means a completed search returned no candidate, not that it generated no internal proposals.',
            'Unclassified includes paths without specific phase evidence (reference and non-fast trackers), '
            'waiting, and other worker vetoes. Zero category counts do not show that the underlying stage never failed.',
            'All-zero observations with no open gap or loss mean no retained evidence, not confirmed healthy tracking.',
            'Initial acquisition is only shown if observed in the retained interval. Left-censored losses began '
            'before retained evidence; a null recovery means none was observed before navigation ended.',
            'Times are relative to the start of the reported interval; counts may be incomplete if capacity-limited.',
        ),
        **asdict(snapshot),
    }
    text = json.dumps(payload, indent=2, allow_nan=False) + '\n'
    with open(path, 'x', encoding='utf-8') as stream:
        stream.write(text)
