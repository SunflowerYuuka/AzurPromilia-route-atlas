import json
import queue
import threading
from dataclasses import FrozenInstanceError
from unittest.mock import Mock, patch

import numpy as np
import pytest

import overlay
import tracking_report as report


class Clock:
    now = 0.0

    def __call__(self):
        return self.now

    def record(self, session, seconds, observation, *, breaks_lock=False, reason=''):
        self.now = seconds
        session.observe(observation, breaks_lock=breaks_lock, reason=reason)


def test_groups_distinct_capture_gaps_and_recovery_without_inventing_startup_loss():
    clock = Clock()
    live = report.TrackingReport(clock=clock)
    clock.record(live, 1, report.Observation.UNCLASSIFIED, breaks_lock=True)
    clock.record(live, 2, report.Observation.WORKER_LOCK)
    clock.record(live, 3, report.Observation.NO_FRAME)
    clock.record(live, 4, report.Observation.NO_FRAME)
    clock.record(live, 5, report.Observation.NO_FRAME, breaks_lock=True)
    clock.record(live, 6, report.Observation.NO_FRAME, breaks_lock=True)
    clock.record(live, 7, report.Observation.NO_CANDIDATE, breaks_lock=True)
    clock.record(live, 8, report.Observation.VERIFICATION_REJECTED, breaks_lock=True)
    clock.record(live, 9, report.Observation.WORKER_LOCK)
    clock.record(live, 10, report.Observation.WORKER_LOCK)
    clock.record(live, 11, report.Observation.UNCLASSIFIED, breaks_lock=True)

    clock.now = 12
    snapshot = live.finish()
    assert snapshot.first_worker_acquisition_s == 2
    assert snapshot.no_frame_gaps == 1
    assert snapshot.worker_recoveries == 1
    assert [(e.start_s, e.worker_recovery_s, e.left_censored, e.no_frame_gaps,
             e.no_candidate, e.verification_rejected, e.unclassified)
            for e in snapshot.loss_episodes] == [(5, 9, False, 1, 1, 1, 0), (11, None, False, 0, 0, 0, 1)]


def test_window_is_event_aged_and_pinned_at_termination_with_left_censoring():
    clock = Clock()
    live = report.TrackingReport(clock=clock)
    clock.record(live, 1, report.Observation.WORKER_LOCK)
    clock.record(live, 2, report.Observation.NO_CANDIDATE, breaks_lock=True)
    clock.record(live, 71, report.Observation.VERIFICATION_REJECTED, breaks_lock=True)
    clock.now = 90
    snapshot = live.finish()
    assert snapshot.window_seconds == 60
    assert snapshot.first_worker_acquisition_s is None
    assert snapshot.ever_worker_acquired
    assert snapshot.no_candidate == 0
    assert snapshot.verification_rejected == 1
    episode, = snapshot.loss_episodes
    assert (episode.start_s, episode.left_censored, episode.worker_recovery_s) == (0, True, None)
    clock.now = 900
    live.observe(report.Observation.WORKER_LOCK)
    assert report.latest_ended_report() is snapshot
    assert live.finish() is snapshot


def test_burst_is_bounded_and_report_discloses_truncation_until_events_age_out():
    clock = Clock()
    live = report.TrackingReport(clock=clock)
    for _ in range(5000):
        live.observe(report.Observation.WORKER_LOCK)
        live.observe(report.Observation.UNCLASSIFIED, breaks_lock=True)
    snapshot = live.finish()
    assert snapshot.capacity_limited
    assert 0 < len(snapshot.loss_episodes) < 5000
    assert snapshot.worker_locks < 5000

    live = report.TrackingReport(clock=clock)
    for _ in range(5000):
        live.observe(report.Observation.WORKER_LOCK)
    clock.now = 61
    snapshot = live.finish()
    assert not snapshot.capacity_limited
    assert snapshot.worker_locks == 0


def test_export_is_immutable_explicit_and_exclusive(tmp_path, monkeypatch):
    monkeypatch.chdir(tmp_path)
    clock = Clock()
    live = report.TrackingReport(clock=clock)
    ended = live.finish()
    assert not list(tmp_path.iterdir())
    active = report.TrackingReport(clock=clock)
    active.observe(report.Observation.WORKER_LOCK)
    assert report.latest_ended_report() is ended
    with pytest.raises((AttributeError, FrozenInstanceError)):
        ended.worker_locks = 4
    with pytest.raises(TypeError):
        active.observe('private path title or coordinates')
    assert active.finish() is not ended
    destination = tmp_path / 'chosen.json'
    report.export_report(ended, destination)
    payload = json.loads(destination.read_text('utf-8'))
    assert payload['worker_locks'] == 0
    assert payload['evidence_scope'] == 'tracking_worker_only'
    assert payload['schema_version'] == 2
    assert set(payload) == {'schema_version', 'app_version', 'evidence_scope', 'summary_zh', 'limitations',
                            'window_seconds', 'capacity_limited', 'capture_mode', 'tracker_profile',
                            'ever_worker_acquired', 'first_worker_acquisition_s', 'worker_locks',
                            'worker_recoveries', 'loss_episodes', 'no_frame_gaps', 'no_frame_gap_open',
                            'no_candidate', 'verification_rejected', 'unclassified', 'counts', 'key_times',
                            'diagnostics'}
    with pytest.raises(FileExistsError):
        report.export_report(active.finish(), destination)
    assert json.loads(destination.read_text('utf-8')) == payload


def test_export_version_matches_the_diagnostic_session_record(tmp_path):
    from tracking_diagnostics import DIAGNOSTIC_VERSION, DiagnosticEvent, DiagnosticSession

    live = report.TrackingReport()
    session = DiagnosticSession(tmp_path, flags={'record_diagnostics': True})
    assert session.emit(DiagnosticEvent(event='locked', elapsed_ms=1, sample_id='1'))
    live.attach_diagnostics(session)
    session.close(timeout=2.0)
    session.worker.join(2.0)
    snapshot = live.finish()
    destination = tmp_path / 'version.json'
    report.export_report(snapshot, destination)
    payload = json.loads(destination.read_text('utf-8'))
    header = json.loads((session.path / 'events.jsonl').read_text('utf-8').splitlines()[0])
    # The report must carry the same version as the linked diagnostic record,
    # not the separately maintained error-log version.
    assert header['version'] == DIAGNOSTIC_VERSION
    assert payload['app_version'] == header['version']
    assert payload['app_version'] == DIAGNOSTIC_VERSION

    # A report without a linked session still uses the diagnostic version.
    report.export_report(report.TrackingReport().finish(), tmp_path / 'no_session.json')
    assert json.loads((tmp_path / 'no_session.json').read_text('utf-8'))['app_version'] == DIAGNOSTIC_VERSION


@pytest.mark.parametrize('weights', [None, 'private weights path'])
def test_worker_counts_independent_outcomes_with_full_diagnostics_off(weights, monkeypatch):
    from experimental_minimap import ExperimentDiagnostic
    import susu_tracker

    clock = Clock()
    live = report.TrackingReport(clock=clock)
    sample = np.zeros((44, 44, 3), dtype=np.uint8)
    private = 'private capture/title'
    # Repeated identical pixels must not start a loss or count as recovery.
    inputs = iter([sample, sample, overlay.NoNewWindowFrame(private), overlay.NoNewWindowFrame(private),
                   sample + 1, sample + 2, sample + 3, sample + 3, sample + 4])
    underlying_stop = threading.Event()

    class Source:
        capture_context = None

        def read(self, _):
            clock.now += 1
            try:
                value = next(inputs)
            except StopIteration:
                underlying_stop.set()
                raise EOFError
            if isinstance(value, Exception):
                raise value
            return value, clock.now

        def close(self):
            pass

    class Stop:
        is_set = underlying_stop.is_set

        def wait(self, _):
            return underlying_stop.is_set()

    class Tracker:
        def update(self, frame, timestamp, **_):
            self.last_stage = 'searching'
            self.notes = ()
            if timestamp == 5:
                self.notes = (ExperimentDiagnostic('no_candidate', 'sift_miss', 'standard', '4'),)
            elif timestamp == 6:
                self.notes = (ExperimentDiagnostic('verify_second', 'correlation_failed', 'standard', '5'),)
            # At 7 (and duplicate 8) a result is out of bounds, not a rejected verification.
            if int(frame[0, 0, 0]) == 3:
                return (1000, 1), True, 4
            return (4, 5), timestamp in (1, 9), 4

        def pop_diagnostics(self):
            return self.notes

        def close(self):
            pass

    monkeypatch.setenv('AZUR_FAST_TRACKING', '1')
    if weights is None:
        monkeypatch.delenv('AZUR_LOFTR_WEIGHTS', raising=False)
    else:
        monkeypatch.setenv('AZUR_LOFTR_WEIGHTS', weights)
    with patch.object(overlay, 'LiveSource', return_value=Source()), patch.object(susu_tracker, 'tracker_for', return_value=Tracker()):
        overlay._tracking_worker({'susu_area': {'id': 'private map name'}},
                                 {'tracking_report': live, 'excluded': ()}, Stop(), queue.Queue(maxsize=1), (50, 50))
    snapshot = live.finish()
    assert snapshot.worker_locks == 2
    assert snapshot.tracker_profile == ('fast_sift' if weights is None else 'fast_sift_loftr_fallback')
    assert snapshot.worker_recoveries == 1
    assert snapshot.no_frame_gaps == 1
    assert snapshot.no_candidate == snapshot.verification_rejected == snapshot.unclassified == 1
    assert len(snapshot.loss_episodes) == 1
    # Lightweight reasons survive with the diagnostics sink switched off.
    reasons = {(item.layer, item.reason): item.count for item in snapshot.reasons}
    assert reasons[('standard', 'sift_miss')] == 1
    assert snapshot.diagnostics.state == 'not_enabled'
    assert snapshot.diagnostics.folder == ''


def test_navigator_links_its_own_diagnostic_session_before_starting_workers():
    from PIL import Image

    root, target = Mock(), Mock()
    root.state.return_value = 'normal'
    published = []
    session_id = 'a' * 32
    session = Mock()
    session.enabled = False
    session.report_descriptor.return_value = (f'diagnostics/session-{session_id}', 'pending', '')
    with patch.object(overlay.tk, 'Canvas'), patch.object(overlay.tk, 'Button'), patch.object(overlay.tk, 'Label'), \
         patch.object(overlay.Navigator, '_window', side_effect=lambda _: Mock()), \
         patch.object(overlay.Navigator, '_show'), patch.object(overlay.Navigator, '_bounds'), \
         patch.object(overlay.Navigator, '_tick'), patch.object(overlay, 'theme_manager'), \
         patch.object(overlay, '_keys_worker'), patch.object(overlay, '_tracking_worker'), \
         patch.object(overlay, '_open_tracking_diagnostics', return_value=session):
        nav = overlay.Navigator(root, {'points': []}, Image.new('RGB', (4, 4)), None, None,
                                lambda: published.append(report.latest_ended_report()),
                                {'record_diagnostics': False,
                                 'capture_mode': overlay.FOREGROUND_COMPAT}, target=target)
        nav.shared['tracking_report'].observe(report.Observation.WORKER_LOCK)
        nav.close()
    assert published[0].diagnostics.folder == f'diagnostics/session-{session_id}'
    assert published[0].diagnostics.session_id == session_id


def test_navigator_ends_only_live_session_and_publishes_before_returning_to_planner():
    from PIL import Image

    root, target = Mock(), Mock()
    root.state.return_value = 'normal'
    before = report.TrackingReport().finish()
    published = []
    with patch.object(overlay.tk, 'Canvas'), patch.object(overlay.tk, 'Button'), patch.object(overlay.tk, 'Label'), \
         patch.object(overlay.Navigator, '_window', side_effect=lambda _: Mock()), \
         patch.object(overlay.Navigator, '_show'), patch.object(overlay.Navigator, '_bounds'), \
         patch.object(overlay.Navigator, '_tick'), patch.object(overlay, 'theme_manager'), \
         patch.object(overlay, '_keys_worker'), patch.object(overlay, '_tracking_worker'):
        nav = overlay.Navigator(root, {'points': []}, Image.new('RGB', (4, 4)), None, None,
                                lambda: published.append(report.latest_ended_report()),
                                {'record_diagnostics': False,
                                 'capture_mode': overlay.FOREGROUND_COMPAT}, target=target)
        assert report.latest_ended_report() is before
        live = nav.shared.get('tracking_report')
        live.observe(report.Observation.WORKER_LOCK)
        nav.close()
    assert published[0] is not before
    assert published[0].worker_locks == 1
    assert published[0].capture_mode == 'foreground_compat'
    assert published[0].tracker_profile == 'unknown'


def test_ongoing_no_frame_run_is_visible_when_its_start_ages_out():
    clock = Clock()
    live = report.TrackingReport(clock=clock)
    clock.record(live, 1, report.Observation.NO_FRAME)
    clock.now = 90
    snapshot = live.finish()
    assert snapshot.no_frame_gaps == 0
    assert snapshot.no_frame_gap_open
    assert snapshot.loss_episodes == ()


@pytest.mark.parametrize('backend', ['screen', 'window'])
def test_post_read_vetoes_without_usable_frames_form_one_capture_gap(monkeypatch, backend):
    from types import SimpleNamespace
    import vision

    live = report.TrackingReport()
    ongoing = threading.Event()
    clock = Clock()
    sample = np.zeros((44, 44, 3), dtype=np.uint8)
    context = SimpleNamespace(generation=None, backend=backend)

    class Source:
        capture_context, arrival_epoch = context, None

        def read(self, _):
            clock.now += 1
            if clock.now == 4:
                ongoing.set()
                raise EOFError
            return sample + int(clock.now), clock.now

        def close(self):
            pass

    class Tracker:
        def update(self, frame, timestamp, *, validate=None, **_):
            if backend == 'screen':
                validate()
            # In the window case model invalidation after tracker acceptance:
            # only the later overlay validation will see the failed generation.
            return (4, 5), True, 1

    def validate(*_):
        if clock.now > 1:
            raise ValueError('late capture veto')

    stop = SimpleNamespace(is_set=ongoing.is_set, wait=lambda _: None)
    monkeypatch.setattr(overlay, '_validate_capture', validate)
    monkeypatch.setattr(overlay, '_window_frame_current', lambda _: True)
    monkeypatch.setattr(overlay, 'LiveSource', lambda *a, **k: Source())
    monkeypatch.setattr(vision, 'Tracker', Tracker)
    overlay._tracking_worker({'roi': (0, 0, 44, 44)}, {'tracking_report': live, 'excluded': ()},
                             stop, queue.Queue(maxsize=1), (50, 50))
    snapshot = live.finish()
    assert snapshot.no_frame_gaps == 1
    assert snapshot.no_frame_gap_open
    assert snapshot.worker_locks == 1
    assert snapshot.loss_episodes[0].no_frame_gaps == 1


def test_reason_layer_is_bounded_and_independent_of_primary_counts(tmp_path):
    clock = Clock()
    live = report.TrackingReport(clock=clock)
    clock.record(live, 1, report.Observation.NO_CANDIDATE, breaks_lock=True, reason='standard_sift_miss')
    clock.record(live, 2, report.Observation.NO_CANDIDATE, breaks_lock=True, reason='standard_sift_miss')
    clock.record(live, 3, report.Observation.NO_CANDIDATE, breaks_lock=True, reason='coarse_no_match')
    clock.record(live, 4, report.Observation.UNCLASSIFIED, breaks_lock=True, reason='standard_timeout')
    # Free text, paths and coordinates are never part of the closed vocabulary.
    clock.record(live, 5, report.Observation.UNCLASSIFIED, breaks_lock=True,
                 reason='C:\\private\\title.png coordinates (12, 34)')
    clock.now = 6
    snapshot = live.finish()
    assert snapshot.no_candidate == 3
    assert snapshot.unclassified == 2
    reasons = {(item.layer, item.reason): item.count for item in snapshot.reasons}
    assert reasons[('standard', 'sift_miss')] == 2
    assert reasons[('coarse', 'no_match')] == 1
    assert reasons[('standard', 'timeout')] == 1

    destination = tmp_path / 'reasons.json'
    report.export_report(snapshot, destination)
    text = destination.read_text('utf-8')
    payload = json.loads(text)
    assert payload['counts']['search']['reasons'] == {
        'standard': {'sift_miss': 2, 'loftr_not_configured': 0, 'no_index_candidate': 0,
                     'inference_rejected': 0, 'precheck_skipped': 0, 'execution_error': 0, 'timeout': 1},
        'coarse': {'no_match': 1, 'execution_error': 0, 'timeout': 0},
    }
    assert 'title.png' not in text and 'C:\\\\private' not in text
    assert '(12, 34)' not in text
    assert '不证明' in payload['summary_zh'] and '到达' in payload['summary_zh']
    assert '标准搜索 SIFT 未命中 2 次' in payload['summary_zh']


def test_key_times_are_relative_to_the_retained_window():
    clock = Clock()
    live = report.TrackingReport(clock=clock)
    clock.record(live, 1, report.Observation.WORKER_LOCK)
    clock.record(live, 2, report.Observation.NO_FRAME, breaks_lock=True)
    clock.record(live, 3, report.Observation.NO_FRAME)  # A poll inside the gap is not independent.
    clock.record(live, 4, report.Observation.VERIFICATION_REJECTED, breaks_lock=True)
    clock.record(live, 5, report.Observation.WORKER_LOCK)
    clock.record(live, 6, report.Observation.NO_CANDIDATE, breaks_lock=True)
    clock.now = 7
    snapshot = live.finish()
    times = snapshot.key_times
    assert times.last_lock_s == 5
    assert times.last_capture_gap_start_s == 2
    assert times.open_capture_gap_since_s is None
    assert times.last_verification_rejected_s == 4
    assert times.last_no_candidate_s == 6
    assert times.last_unclassified_s is None


def test_open_capture_gap_start_is_only_reported_inside_the_window():
    clock = Clock()
    live = report.TrackingReport(clock=clock)
    clock.record(live, 55, report.Observation.WORKER_LOCK)
    clock.record(live, 58, report.Observation.NO_FRAME, breaks_lock=True)
    clock.now = 60
    snapshot = live.finish()
    assert snapshot.no_frame_gap_open
    assert snapshot.key_times.open_capture_gap_since_s == 58
    assert snapshot.key_times.last_capture_gap_start_s == 58

    clock = Clock()
    live = report.TrackingReport(clock=clock)
    clock.record(live, 1, report.Observation.NO_FRAME, breaks_lock=True)
    clock.now = 90
    snapshot = live.finish()
    assert snapshot.no_frame_gap_open
    assert snapshot.no_frame_gaps == 0  # The start aged out; the gap did not.
    assert snapshot.key_times.open_capture_gap_since_s is None
    assert snapshot.key_times.last_capture_gap_start_s is None


def _locked_sample(sample='1', when=10.0):
    from tracking_diagnostics import DiagnosticCrop, DiagnosticEvent
    crop = DiagnosticCrop(sample, when, 'screen', 1, True, 2, 2, bytes([9, 8, 7]) * 4)
    event = DiagnosticEvent(event='locked', elapsed_ms=1, sample_id=sample, backend='screen',
                            generation=1, captured_at=when)
    return event, crop


def test_diagnostic_session_is_linked_exactly_and_never_guessed(tmp_path):
    from tracking_diagnostics import DiagnosticEvent, DiagnosticSession

    first = DiagnosticSession(tmp_path, flags={'record_diagnostics': True})
    event, crop = _locked_sample()
    assert first.emit(event, crop=crop)
    second = DiagnosticSession(tmp_path, flags={'record_diagnostics': True})
    assert second.emit(DiagnosticEvent(event='locked', elapsed_ms=1, sample_id='1'))
    live = report.TrackingReport()
    live.attach_diagnostics(first)
    first.close(timeout=2.0)
    first.worker.join(2.0)
    second.close(timeout=2.0)
    second.worker.join(2.0)
    snapshot = live.finish()
    destination = tmp_path / 'report.json'
    report.export_report(snapshot, destination)
    text = destination.read_text('utf-8')
    payload = json.loads(text)
    assert payload['diagnostics'] == {
        'folder': f'diagnostics/session-{first.session_id}',
        'session_id': first.session_id,
        'state': 'closed',
        'images': 1,
    }
    assert second.session_id not in text
    assert str(tmp_path) not in text


def test_diagnostic_states_distinguish_writing_missing_no_images_and_disabled(tmp_path):
    from tracking_diagnostics import DiagnosticEvent, DiagnosticSession

    live = report.TrackingReport()
    session = DiagnosticSession(tmp_path, flags={'record_diagnostics': True})
    assert session.emit(DiagnosticEvent(event='locked', elapsed_ms=1, sample_id='1'))
    live.attach_diagnostics(session)
    report.export_report(live.finish(), tmp_path / 'writing.json')
    writing = json.loads((tmp_path / 'writing.json').read_text('utf-8'))
    assert writing['diagnostics']['state'] == 'writing'
    assert writing['diagnostics']['folder'] == f'diagnostics/session-{session.session_id}'
    assert writing['diagnostics']['images'] == 0
    session.close(timeout=2.0)
    session.worker.join(2.0)

    live = report.TrackingReport()
    session = DiagnosticSession(tmp_path, flags={'record_diagnostics': True}, screenshots=False)
    assert session.emit(DiagnosticEvent(event='locked', elapsed_ms=1, sample_id='1'))
    live.attach_diagnostics(session)
    session.close(timeout=2.0)
    session.worker.join(2.0)
    snapshot = live.finish()
    report.export_report(snapshot, tmp_path / 'no_images.json')
    no_images = json.loads((tmp_path / 'no_images.json').read_text('utf-8'))
    assert no_images['diagnostics']['state'] == 'closed_no_images'
    assert no_images['diagnostics']['images'] == 0
    assert '没有截图' in no_images['summary_zh']

    # Moving the exact directory keeps the link but reports it missing.
    session.path.rename(session.path.with_name('moved-session'))
    report.export_report(snapshot, tmp_path / 'missing.json')
    missing = json.loads((tmp_path / 'missing.json').read_text('utf-8'))
    assert missing['diagnostics']['state'] == 'missing'
    assert missing['diagnostics']['folder'] == f'diagnostics/session-{session.session_id}'
    assert '缺失' in missing['summary_zh']

    live = report.TrackingReport()
    report.export_report(live.finish(), tmp_path / 'off.json')
    off = json.loads((tmp_path / 'off.json').read_text('utf-8'))
    assert off['diagnostics'] == {'folder': None, 'session_id': None, 'state': 'not_enabled', 'images': None}
    assert '未开启' in off['summary_zh']


def test_export_reads_the_linked_session_without_waiting_for_the_writer(tmp_path):
    from tracking_diagnostics import DiagnosticEvent, DiagnosticSession

    live = report.TrackingReport()
    session = DiagnosticSession(tmp_path, flags={'record_diagnostics': True})
    assert session.emit(DiagnosticEvent(event='locked', elapsed_ms=1, sample_id='1'))
    live.attach_diagnostics(session)
    snapshot = live.finish()
    finished = threading.Event()

    def write():
        report.export_report(snapshot, tmp_path / 'live.json')
        finished.set()

    worker = threading.Thread(target=write, daemon=True)
    worker.start()
    assert finished.wait(2.0), 'export waited for the diagnostic writer'
    payload = json.loads((tmp_path / 'live.json').read_text('utf-8'))
    assert payload['diagnostics']['state'] == 'writing'
    session.close(timeout=2.0)
    session.worker.join(2.0)
