import json
import os
from pathlib import Path
import tempfile
import threading
import time
import tkinter as tk
from tkinter import ttk
import unittest
from types import SimpleNamespace
from unittest.mock import Mock, patch
import wave

import numpy as np
from PIL import Image

import overlay


class PresenceTests(unittest.TestCase):
    def gate(self, **kwargs):
        from rare_kibo import RareKiboAlert
        return RareKiboAlert(**kwargs)

    def test_minimap_or_world_view_can_alert(self):
        for hits in ((True, False), (False, True)):
            with self.subTest(hits=hits):
                gate = self.gate()
                self.assertFalse(gate.observe(0, *hits, True))
                self.assertTrue(gate.observe(.25, *hits, True))

    def test_dual_view_is_one_alert(self):
        gate = self.gate()
        self.assertFalse(gate.observe(0, True, False, True))
        self.assertFalse(gate.observe(.25, False, True, True))
        self.assertTrue(gate.observe(.5, True, True, True))
        for i in range(3, 30):
            self.assertFalse(gate.observe(i*.25, i % 2 == 0, True, True))

    def test_short_dropout_does_not_repeat(self):
        gate = self.gate()
        for t, hits in [(0, True), (.25, True), (.5, False), (.75, False), (1, True), (1.25, True)]:
            self.assertEqual(gate.observe(t, hits, False, True), t == .25)

    def test_reappearance_after_absence_can_alert(self):
        gate = self.gate()
        for i in range(24):
            hits = i <= 1 or i in (11, 12) or i >= 22
            # First reappearance is credible before the cooldown; no delayed sound.
            self.assertEqual(gate.observe(i*.25, hits, False, True), i in (1, 23))

    def test_background_and_disabled_are_silent(self):
        disabled = self.gate(enabled=False)
        self.assertFalse(disabled.observe(0, True, True, True))
        self.assertFalse(disabled.observe(.25, True, True, True))
        gate = self.gate()
        self.assertFalse(gate.observe(0, True, True, False))
        self.assertFalse(gate.observe(.25, True, True, True))
        self.assertTrue(gate.observe(.5, True, True, True))
        for t, present, eligible in ((.75, False, True), (3, False, False), (3.25, False, True),
                                     (3.5, True, True), (3.75, True, True)):
            self.assertFalse(gate.observe(t, present, present, eligible))

    def test_unobserved_gap_or_channel_is_not_absence(self):
        gate = self.gate()
        gate.observe(0, True, None, True)
        self.assertTrue(gate.observe(.25, True, None, True))
        gate.observe(.5, False, False, True)
        gate.observe(3, False, False, True)
        for i in range(13, 25):
            self.assertFalse(gate.observe(i*.25, False, None, True))
        self.assertFalse(gate.observe(6.25, False, True, True))
        self.assertFalse(gate.observe(6.5, False, True, True))
        gate.reset()
        self.assertFalse(gate.observe(7, False, True, True))
        self.assertTrue(gate.observe(7.25, False, True, True))


def synthetic_profile(directory):
    # Artificial checker details on a purple diamond, no game art/measurements.
    root = Path(directory)
    profile = root / 'rare.json'
    executable = root/'game'/'qa-game.exe'
    executable.parent.mkdir()
    executable.touch()
    data = {'version': 1, 'client_size': [240, 160], 'window_title': 'QA Game',
            'window_executable': str(executable)}
    bodies = {}
    for channel, span in [('minimap', 13), ('viewport', 19)]:
        y, x = np.indices((span, span))
        opaque = abs(x-span//2) + abs(y-span//2) < span//2
        rgb = np.stack([190+50*(y % 2), 30+91*(x % 3 == 0), 180+60*((x+y) % 2)], axis=-1).astype(np.uint8)
        rgba = np.dstack((rgb, opaque.astype(np.uint8)*255))
        Image.fromarray(rgba).save(root / (channel+'.png'))
        bodies[channel] = (rgb, opaque)
        data[channel] = {'size': [64, 52] if channel == 'minimap' else [150, 100],
                         'templates': [{'image': channel+'.png', 'max_error': 8,
                                        'positive_evidence': 'synthetic positive', 'negative_evidence': 'synthetic negatives'}]}
    data['viewport']['box'] = [80, 45, 150, 100]
    profile.write_text(json.dumps(data), encoding='utf-8')
    return profile, data, bodies


def scene(size, body, *, ordinary=False):
    rgb, opaque = body
    h, w = opaque.shape
    frame = np.full((size[1], size[0], 3), [20, 90, 60], np.uint8)
    frame[8:8+h, 17:17+w][opaque] = [210, 170, 30] if ordinary else rgb[opaque]
    return frame


class TemplateTests(unittest.TestCase):
    def test_viewport_only_ignores_invalid_legacy_minimap_and_requires_viewport(self):
        from rare_kibo import load_profile
        with tempfile.TemporaryDirectory() as tmp:
            path, data, bodies = synthetic_profile(tmp)
            data['minimap'] = 'obsolete malformed configuration'
            path.write_text(json.dumps(data), encoding='utf-8')
            profile = load_profile(path, viewport_only=True)
            self.assertIsNone(profile.minimap)
            self.assertTrue(profile.viewport.match(scene(data['viewport']['size'], bodies['viewport'])))
            del data['viewport']
            path.write_text(json.dumps(data), encoding='utf-8')
            self.assertIsNone(load_profile(path, viewport_only=True))

    def test_independent_calibrated_icon_bodies_match_raw_pixels(self):
        from rare_kibo import load_profile
        with tempfile.TemporaryDirectory() as tmp:
            path, data, bodies = synthetic_profile(tmp)
            profile = load_profile(path)
            for name, body in bodies.items():
                channel = getattr(profile, name)
                raw = scene(data[name]['size'], body)
                before = raw.copy()
                self.assertIs(channel.match(raw), True)
                self.assertTrue(np.array_equal(raw, before))
                self.assertIsNone(channel.match(raw[:-1]))
            self.assertIsNone(load_profile(None))

    def test_ordinary_icon_and_distance_text_do_not_trigger(self):
        from rare_kibo import load_profile
        with tempfile.TemporaryDirectory() as tmp:
            path, data, bodies = synthetic_profile(tmp)
            profile = load_profile(path)
            for name, body in bodies.items():
                channel = getattr(profile, name)
                ordinary = scene(data[name]['size'], body, ordinary=True)
                # A synthetic yellow shimmer and white digit-like markings.
                ordinary[5:7, 16:38] = [252, 230, 90]
                ordinary[-8:-2, 23:36:2] = 255
                self.assertIs(channel.match(ordinary), False)
                ordinary[8:-8] = [40, 40, 40]
                self.assertIs(channel.match(ordinary), False)
                other = 'viewport' if name == 'minimap' else 'minimap'
                self.assertIs(channel.match(scene(data[name]['size'], bodies[other])), False)

    def test_game_executable_requires_explicit_absolute_resolved_path(self):
        from rare_kibo import load_profile
        with tempfile.TemporaryDirectory() as tmp:
            path, data, _ = synthetic_profile(tmp)
            data['window_executable'] = 'qa-game.exe'
            path.write_text(json.dumps(data), encoding='utf-8')
            with self.assertRaises(ValueError):
                load_profile(path)

    def test_unsafe_unattested_or_unbounded_calibration_is_rejected(self):
        from rare_kibo import load_profile
        with tempfile.TemporaryDirectory() as tmp:
            path, data, _ = synthetic_profile(tmp)
            original = json.dumps(data)
            for change in ('../minimap.png', 'minimap.png:ads', 'missing evidence', 'huge viewport', 'flat PNG'):
                with self.subTest(change=change):
                    data = json.loads(original)
                    if change == 'huge viewport':
                        data['client_size'] = [3840, 2160]
                        data['viewport'].update(size=[3840, 2160], box=[0, 0, 3840, 2160])
                    else:
                        template = data['minimap']['templates'][0]
                        if change == 'flat PNG':
                            Image.new('RGB', (13, 13)).save(Path(tmp)/'flat.png')
                            template['image'] = 'flat.png'
                        elif change == 'missing evidence':
                            template['negative_evidence'] = ''
                        else:
                            template['image'] = change
                    path.write_text(json.dumps(data), encoding='utf-8')
                    with self.assertRaises(ValueError):
                        load_profile(path)


class CalibrationStatusTests(unittest.TestCase):
    def test_blank_values_are_unset_without_loading_anything(self):
        from rare_kibo import calibration_status
        for value in (None, '', '   '):
            with self.subTest(value=value):
                status = calibration_status(value)
                self.assertEqual(status.state, 'unset')
                self.assertIn('未选择校准文件', status.detail)
                self.assertIsNone(status.profile)

    def test_ready_profile_is_summarized_without_any_local_path(self):
        from rare_kibo import calibration_status, load_profile
        with tempfile.TemporaryDirectory() as tmp:
            path, _, _ = synthetic_profile(tmp)
            profile = load_profile(path)
            status = calibration_status(str(path), source='设置 → 提示音')
        self.assertEqual(status.state, 'ready')
        self.assertIn('设置 → 提示音', status.detail)
        self.assertIn('QA Game', status.detail)
        self.assertIn('240×160', status.detail)
        self.assertIn('150×100', status.detail)
        self.assertNotIn(tmp, status.detail)
        self.assertNotIn(profile.window_executable, status.detail)

    def test_invalid_json_and_unsupported_version_are_visible_reasons(self):
        from rare_kibo import calibration_status
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp)/'rare.json'
            path.write_text('{not json', encoding='utf-8')
            status = calibration_status(path, source='设置 → 提示音')
            self.assertEqual(status.state, 'invalid')
            self.assertIn('JSON 格式错误', status.detail)
            self.assertNotIn(str(path), status.detail)
            path.write_text(json.dumps({'version': 2}), encoding='utf-8')
            status = calibration_status(path)
            self.assertEqual(status.state, 'invalid')
            self.assertIn('版本', status.detail)

    def test_missing_file_reason_does_not_echo_the_path(self):
        from rare_kibo import calibration_status
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp)/'missing.json'
            status = calibration_status(path)
        self.assertEqual(status.state, 'invalid')
        self.assertIn('文件不存在', status.detail)
        self.assertNotIn(str(path), status.detail)

    def test_valid_file_without_viewport_is_unusable(self):
        from rare_kibo import calibration_status
        with tempfile.TemporaryDirectory() as tmp:
            path, data, _ = synthetic_profile(tmp)
            del data['viewport']
            path.write_text(json.dumps(data), encoding='utf-8')
            status = calibration_status(path)
        self.assertEqual(status.state, 'unusable')
        self.assertIn('视野通道', status.detail)

    def test_explicit_setting_source_wins_over_environment(self):
        from rare_kibo import CALIBRATION_ENV, calibration_source
        environment = {CALIBRATION_ENV: r'C:\env\rare.json'}
        self.assertEqual(calibration_source(r'C:\settings\rare.json', environment),
                         (r'C:\settings\rare.json', '设置 → 提示音'))
        self.assertEqual(calibration_source('', environment),
                         (r'C:\env\rare.json', '环境变量 ' + CALIBRATION_ENV))
        self.assertEqual(calibration_source('', {}), ('', ''))


class SettingsValidationTests(unittest.TestCase):
    def draft(self, **extra):
        data = {'theme': 'a', 'opacity': '.45', 'geometry': '360x300+0+0',
                'roi': '55,33,180,180', 'roi_auto': True, 'game_title': '',
                'capture_mode': 'fixed', 'done': 'F6', 'skip': 'F7', 'undo': 'F8',
                'interact': 'F9', 'view': 'F10', 'hide': 'F11', 'close': 'F12',
                'rare_kibo_enabled': True, 'rare_kibo_wav': ''}
        data.update(extra)
        return data

    def test_calibration_path_is_saved_and_defaults_empty(self):
        from settings_ui import validate_draft
        fields = validate_draft(self.draft(rare_kibo_calibration=r' C:\Local\rare.json '))
        self.assertEqual(fields['rare_kibo_calibration'], r'C:\Local\rare.json')
        fields = validate_draft(self.draft())
        self.assertEqual(fields['rare_kibo_calibration'], '')


class RareWorkerVisibilityTests(unittest.TestCase):
    def settings(self, calibration=''):
        return {'rare_kibo_enabled': True, 'capture_mode': overlay.FOREGROUND_COMPAT,
                'rare_kibo_calibration': calibration, 'rare_kibo_wav': 'alert.wav'}

    def run_worker(self, settings, *, target, forbid_capture=True):
        from overlay import _rare_worker
        messages = []
        patcher = (patch.object(overlay, 'RareGameSource',
                                side_effect=AssertionError('started live capture'))
                   if forbid_capture else patch.object(overlay, 'RareGameSource'))
        with (patch.object(overlay, 'WINDOWS', True),
              patch.dict('os.environ', {}, clear=True),
              patcher):
            _rare_worker(settings, {'excluded': ()}, threading.Event(),
                         target=target, notify=messages.append)
        return messages

    def test_missing_calibration_is_visible_and_never_starts_capture(self):
        messages = self.run_worker(self.settings(), target=SimpleNamespace(hwnd=1))
        self.assertEqual(len(messages), 1)
        self.assertIn('稀有奇波提示未启动', messages[0])
        self.assertIn('未选择校准文件', messages[0])

    def test_invalid_calibration_is_visible_and_never_starts_capture(self):
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp)/'rare.json'
            path.write_text('{not json', encoding='utf-8')
            messages = self.run_worker(self.settings(str(path)), target=SimpleNamespace(hwnd=1))
        self.assertIn('校准无效', messages[0])
        self.assertIn('JSON 格式错误', messages[0])

    def test_calibration_without_viewport_is_visible_and_never_starts_capture(self):
        with tempfile.TemporaryDirectory() as tmp:
            path, data, _ = synthetic_profile(tmp)
            del data['viewport']
            path.write_text(json.dumps(data), encoding='utf-8')
            messages = self.run_worker(self.settings(str(path)), target=SimpleNamespace(hwnd=1))
        self.assertIn('视野通道', messages[0])

    def test_window_mismatch_is_status_only_and_can_clear_on_recovery(self):
        from overlay import _rare_worker
        with tempfile.TemporaryDirectory() as tmp:
            path, _, _ = synthetic_profile(tmp)
            messages, observed = [], []
            target = SimpleNamespace(hwnd=7, witness=SimpleNamespace(foreground_epoch=lambda *_: 0))
            source = Mock()
            source.sample.return_value = (1., True, False, lambda: True)
            with (patch.object(overlay, 'WINDOWS', True),
                  patch.dict('os.environ', {}, clear=True),
                  patch.object(overlay, 'set_capture_dpi', None, create=True),
                  patch.object(overlay, '_window_title', return_value='Other Game', create=True),
                  patch.object(overlay, 'RareGameSource', return_value=source),
                  patch('rare_kibo.monitor', side_effect=lambda stop, sample, notify:
                        observed.append((stop, sample, notify)))):
                _rare_worker(self.settings(str(path)), {'excluded': ()}, threading.Event(),
                             target=target, notify=messages.append)
            self.assertEqual(len(observed), 1, 'mismatch must not stop the monitor')
            self.assertIn('当前未匹配', messages[0])
            self.assertIn('窗口标题', messages[0])
            # A later matching frame clears only the alert status; no capture gate changed.
            observed[0][1]()
        self.assertEqual(messages[-1], None)

    def test_matching_calibration_keeps_monitor_and_audio_request_boundary(self):
        from overlay import _rare_worker
        from rare_kibo import alert_sound, load_profile
        with tempfile.TemporaryDirectory() as tmp:
            path, _, _ = synthetic_profile(tmp)
            profile = load_profile(path)
            messages, observed = [], []
            target = SimpleNamespace(hwnd=7, witness=SimpleNamespace(foreground_epoch=lambda *_: 0))
            with (patch.object(overlay, 'WINDOWS', True),
                  patch.dict('os.environ', {}, clear=True),
                  patch.object(overlay, 'set_capture_dpi', None, create=True),
                  patch.object(overlay, '_window_title', return_value=profile.window_title, create=True),
                  patch.object(overlay, '_window_identity',
                               return_value=(profile.window_executable, 1, 2), create=True),
                  patch.object(overlay, '_client_geometry',
                               return_value=(profile.client_size, (0, 0)), create=True),
                  patch('rare_kibo.monitor', side_effect=lambda stop, sample, notify:
                        observed.append((stop, sample, notify))),
                  patch.object(alert_sound, 'request', return_value=True) as request):
                _rare_worker(self.settings(str(path)), {'excluded': ()}, threading.Event(),
                             target=target, notify=messages.append)
                self.assertEqual(messages, [])
                self.assertEqual(len(observed), 1)
                eligible = lambda: True
                observed[0][2](eligible)
                request.assert_called_once_with('alert.wav', eligible, automatic=True)


def make_wave(path, seconds=.1):
    with wave.open(str(path), 'wb') as handle:
        handle.setparams((1, 2, 8000, 0, 'NONE', 'not compressed'))
        handle.writeframes(b'\0\0'*round(8000*seconds))
    return path


class AudioTests(unittest.TestCase):
    def test_default_is_one_two_beat_decaying_in_memory_bell(self):
        import io
        import rare_kibo
        calls = []
        with patch('rare_kibo._resolve_backend', return_value=calls.append):
            self.assertTrue(rare_kibo.play_sound(''))
        self.assertEqual(len(calls), 1)
        with wave.open(io.BytesIO(calls[0]), 'rb') as clip:
            self.assertEqual(clip.getnchannels(), 1)
            self.assertEqual(clip.getsampwidth(), 2)
            count = clip.getnframes()
            # The two-beat "叮—咚" is slightly longer than the old .32 s strike.
            self.assertGreaterEqual(count/clip.getframerate(), .45)
            self.assertLessEqual(count/clip.getframerate(), .8)
            samples = np.frombuffer(clip.readframes(count), dtype='<i2').astype(float)
        self.assertGreater(np.max(np.abs(samples[:count//4])), 1000)
        self.assertLess(np.max(np.abs(samples[-count//4:])), np.max(np.abs(samples[:count//4]))/8)
        self.assertEqual(samples[0], 0)
        self.assertEqual(samples[-1], 0)

    def play(self, path, *, fail_override=False):
        from rare_kibo import play_sound
        events = []
        def custom(data):
            events.append(data[:4])
            if fail_override:
                raise RuntimeError('device refused WAV')
        play_sound(str(path), lambda: events.append('short default'), custom)
        return events

    @unittest.skipUnless(overlay.WINDOWS, 'native WinSound API')
    def test_native_synchronous_playback_flags_are_supported(self):
        import winsound
        from rare_kibo import play_sound
        with patch.object(winsound, 'PlaySound') as api:
            self.assertTrue(play_sound(''))
        api.assert_called_once()
        data, = api.call_args.args
        flags = api.call_args.kwargs['flags']
        self.assertTrue(data.startswith(b'RIFF'))
        self.assertTrue(flags & winsound.SND_MEMORY)
        self.assertFalse(flags & winsound.SND_ASYNC)

    def test_valid_override(self):
        with tempfile.TemporaryDirectory() as tmp:
            self.assertEqual(self.play(make_wave(Path(tmp)/'alert.WAV')), [b'RIFF'])

    def test_missing_invalid_truncated_or_long_wave_uses_default(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            bad = root/'bad.wav'
            bad.write_bytes(b'not a wave')
            cut = make_wave(root/'cut.wav')
            cut.write_bytes(cut.read_bytes()[:-2])
            for path in (root/'missing.wav', bad, cut, make_wave(root/'long.wav', 3), r'\\server\share\sound.wav'):
                with self.subTest(path=path):
                    self.assertEqual(self.play(path), ['short default'])

    def test_playback_error_falls_back_once(self):
        with tempfile.TemporaryDirectory() as tmp:
            self.assertEqual(self.play(make_wave(Path(tmp)/'alert.wav'), fail_override=True), [b'RIFF', 'short default'])

    def test_one_in_flight_no_repeated_preview_or_alert_queue(self):
        from rare_kibo import SoundPlayer
        start, finish = threading.Event(), threading.Event()
        events = []
        def play(path, *, eligible):
            events.append((path, eligible()))
            start.set()
            finish.wait(2)
        player = SoundPlayer(play=play)
        try:
            self.assertTrue(player.request('preview'))
            self.assertTrue(start.wait(1), 'first request did not run asynchronously')
            self.assertFalse(player.request('alert'))
            self.assertEqual(events, [('preview', True)])
        finally:
            finish.set()

    def test_automatic_cooldown_uses_playback_time_not_request_time(self):
        from rare_kibo import SoundPlayer
        with tempfile.TemporaryDirectory() as tmp:
            path = str(make_wave(Path(tmp)/'slow.wav'))
            now, played = [5.], []
            def slow_load(_):
                now[0] = 10.
                return b'validated'
            def record(_):
                played.append(now[0])
                now[0] += 2.  # blocking WinSound may begin late and only returns after playback
            class InlineThread:
                def __init__(self, *, target, **kwargs):
                    self.run = target
                def start(self):
                    self.run()
            with (patch('rare_kibo.threading.Thread', InlineThread),
                  patch('rare_kibo.time.monotonic', side_effect=lambda: now[0]),
                  patch('rare_kibo._wave_bytes', side_effect=slow_load),
                  patch('rare_kibo._resolve_backend', return_value=record)):
                player = SoundPlayer()
                player.request(path, lambda: True, automatic=True)
                now[0] = 12.99
                player.request('', lambda: True, automatic=True)
                self.assertEqual(played, [10.])
                now[0] = 13.
                player.request('', lambda: True, automatic=True)
                self.assertEqual(played, [10.])
                now[0] = 15.
                player.request('', lambda: True, automatic=True)
                self.assertEqual(played, [10., 15.])

    @unittest.skipUnless(overlay.WINDOWS, 'native WinSound backend resolution')
    def test_lost_eligibility_during_winsound_resolution_aborts_custom_and_bell(self):
        import builtins
        import winsound
        from rare_kibo import play_sound
        with tempfile.TemporaryDirectory() as tmp:
            path = str(make_wave(Path(tmp)/'local.wav'))
            for override in ('', path):
                with self.subTest(override=bool(override)):
                    ready = [True]
                    original = builtins.__import__
                    def load(name, *args, **kwargs):
                        if name == 'winsound':
                            ready[0] = False  # focus/freshness was lost during import
                        return original(name, *args, **kwargs)
                    with patch('builtins.__import__', side_effect=load), patch.object(winsound, 'PlaySound') as api:
                        play_sound(override, eligible=lambda: ready[0])
                        self.assertEqual(api.call_count, 0)
                    self.assertFalse(ready[0])

    def test_preview_and_automatic_success_cooldowns_are_independent(self):
        import rare_kibo as alert
        rejected, played, now = [], [], [0.]
        def backend(data):
            played.append(now[0])
        class InlineThread:
            def __init__(self, *, target, **kwargs):
                self.run = target
            def start(self):
                self.run()
        with (patch('rare_kibo.threading.Thread', InlineThread),
              patch('rare_kibo.time.monotonic', side_effect=lambda: now[0]),
              patch('rare_kibo._resolve_backend', return_value=backend)):
            player = alert.SoundPlayer()
            for at, automatic in ((0., True), (.1, False), (2., False), (2.9, True), (3., True), (3.05, False), (3.1, False)):
                now[0] = at
                player.request('', automatic=automatic)
        self.assertEqual(played, [0., .1, 2., 3., 3.05])

    def test_rearmed_encounter_after_total_backend_failure_can_play(self):
        import rare_kibo as alert
        stop = threading.Event()
        played, now = [], [0.]
        # First presence at .25; 2s sampled absence rearms, next presence at 3.0,
        # less than three seconds after the previous rejected automatic request.
        frames = iter(i*.25 for i in range(13))
        def sample():
            try:
                now[0] = next(frames)
            except StopIteration:
                stop.set()
                return None
            return now[0], now[0] <= .25 or now[0] >= 2.75, False, lambda: True
        def backend(data):
            played.append((now[0], data == alert._BELL))
            if now[0] == .25:
                raise RuntimeError('both custom and fallback rejected')
        class InlineThread:
            def __init__(self, *, target, **kwargs):
                self.run = target
            def start(self):
                self.run()
        with (patch.object(stop, 'wait', return_value=False),
              patch('rare_kibo.threading.Thread', InlineThread),
              patch('rare_kibo.time.monotonic', side_effect=lambda: now[0]),
              patch('rare_kibo._wave_bytes', return_value=b'validated'),
              patch('rare_kibo._resolve_backend', return_value=backend)):
            player = alert.SoundPlayer()
            alert.monitor(stop, sample, lambda check: player.request('local.wav', check, automatic=True))
        self.assertEqual(played, [(.25, False), (.25, True), (3., False)])

    def test_loss_of_eligibility_during_failed_override_suppresses_fallback(self):
        from rare_kibo import play_sound
        with tempfile.TemporaryDirectory() as tmp:
            path = make_wave(Path(tmp)/'alert.wav')
            attempted = []
            def fail(_):
                attempted.append('custom')
                raise RuntimeError('rejected')
            play_sound(str(path), lambda: attempted.append('default'), fail, eligible=lambda: not attempted)
            self.assertEqual(attempted, ['custom'])

    def test_loss_of_eligibility_suppresses_override_and_fallback(self):
        from rare_kibo import play_sound
        with tempfile.TemporaryDirectory() as tmp:
            path = make_wave(Path(tmp)/'alert.wav')
            events = []
            def custom(_):
                raise AssertionError('played after game lost foreground')
            play_sound(str(path), lambda: events.append('default'), custom, eligible=lambda: False)
            self.assertEqual(events, [])


def descendants(widget):
    for child in widget.winfo_children():
        yield child
        yield from descendants(child)


@unittest.skipUnless(overlay.WINDOWS, 'Windows HUD')
class HudTests(unittest.TestCase):
    def test_closing_hud_does_not_join_the_alert_worker(self):
        root = tk.Tk()
        self.addCleanup(root.destroy)
        root.withdraw()
        entered, release = threading.Event(), threading.Event()
        def worker(settings, shared, stop, *, target):
            entered.set()
            release.wait(2)
        with (patch.object(overlay, '_rare_worker', side_effect=worker),
              patch.object(overlay, '_tracking_worker'), patch.object(overlay, '_keys_worker')):
            nav = overlay.Navigator(root, {'points': [dict(x=10, y=10, name='x')]}, Image.new('RGB', (40, 40)),
                                    None, None, lambda: None, {'rare_kibo_enabled': True, 'capture_mode': 'foreground_compat'},
                                    target=Mock(witness=SimpleNamespace(foreground_epoch=lambda *_: None)))
            try:
                self.assertTrue(entered.wait(1))
                now = time.monotonic()
                nav.close()
                self.assertLess(time.monotonic()-now, .4)
                self.assertTrue(nav.rare_monitor_stop.is_set())
            finally:
                release.set()
                nav.close()

    def test_slow_monitor_does_not_block_either_navigation_hud_mode(self):
        root = tk.Tk()
        self.addCleanup(root.destroy)
        root.withdraw()
        waiting, released = threading.Event(), threading.Event()
        def alert_worker(settings, shared, stop, *, target):
            waiting.set()
            released.wait(2)
        def tracker(settings, shared, stop, results, size, *, target):
            waiting.wait(1)
            results.put(overlay.TrackingResult((140, 140), '已定位', 5, time.monotonic(), True,
                                               time.monotonic(), 1, context=overlay.CaptureContext(
                                                   77, (40, 40), (0, 0, 40, 40), (0, 0), target=target)))
        with (patch.object(overlay, '_tracking_worker', side_effect=tracker),
              patch.object(overlay, '_rare_worker', side_effect=alert_worker),
              patch.object(overlay, '_validate_capture'),
              patch.object(overlay, '_keys_worker')):
            for mode in ('route_following', 'target_navigation'):
                with self.subTest(mode=mode):
                    waiting.clear()
                    released.clear()
                    progress = []
                    nav = overlay.Navigator(root, {'mode': mode, 'points': [dict(x=280, y=280, name='target')]},
                                            Image.new('RGB', (400, 400)), None, progress.append, lambda: None,
                                            {'rare_kibo_enabled': True, 'capture_mode': 'foreground_compat'},
                                    target=Mock(witness=SimpleNamespace(foreground_epoch=lambda *_: None)))
                    try:
                        until = time.monotonic()+1
                        while nav.position is None and time.monotonic() < until:
                            root.update()
                            time.sleep(.015)
                        self.assertTrue(waiting.is_set())
                        self.assertFalse(released.is_set())
                        self.assertEqual(nav.position, (140, 140))
                        self.assertFalse(progress)
                    finally:
                        released.set()
                        nav.close()


class SettingsTests(unittest.TestCase):
    def test_planning_toggle_and_custom_wave_save_and_reload_without_extra_data(self):
        from app import App
        from settings_ui import configure
        try:
            root = tk.Tk()
        except tk.TclError as exc:
            self.skipTest(str(exc))
        self.addCleanup(root.destroy)
        root.withdraw()
        with tempfile.TemporaryDirectory() as tmp:
            config = Path(tmp)/'settings.json'
            data = {'active': 'unchanged'}
            app = type('ConfigOwner', (), {'config_path': config, 'settings': data})()
            audio = str(make_wave(Path(tmp)/'试听.wav'))
            def opened(settings):
                dialog = configure(root, settings, lambda: App.save_settings(app))
                widgets = list(descendants(dialog))
                tabs = next(w for w in widgets if isinstance(w, ttk.Notebook))
                sounds = next(tab for tab in tabs.tabs() if tabs.tab(tab, 'text') == '提示音')
                tabs.select(sounds)
                return dialog, widgets
            dialog, widgets = opened(data)
            toggle = next(w for w in widgets if isinstance(w, ttk.Checkbutton) and '稀有奇波' in w.cget('text'))
            self.assertFalse(toggle.instate(['selected']))
            toggle.invoke()
            choose = next(w for w in widgets if isinstance(w, ttk.Button) and w.cget('text') == '选择 WAV')
            with patch('settings_ui.filedialog.askopenfilename', return_value=audio):
                choose.invoke()
            preview = next(w for w in widgets if isinstance(w, ttk.Button) and w.cget('text') == '试听')
            with patch('settings_ui.alert_sound.request') as request:
                preview.invoke()
                request.assert_called_once_with(audio)
            next(w for w in widgets if isinstance(w, ttk.Button) and w.cget('text') == '保存').invoke()
            saved = json.loads(config.read_text('utf-8'))
            self.assertIs(saved['rare_kibo_enabled'], True)
            self.assertEqual(saved['rare_kibo_wav'], audio)
            self.assertEqual(saved['active'], 'unchanged')
            dialog, widgets = opened(saved)
            toggle = next(w for w in widgets if isinstance(w, ttk.Checkbutton) and '稀有奇波' in w.cget('text'))
            self.assertTrue(toggle.instate(['selected']))
            self.assertTrue(any(w.get() == audio for w in widgets if isinstance(w, ttk.Entry)))
            dialog.destroy()


class MonitorTests(unittest.TestCase):
    def test_monitor_uses_one_bounded_worker_and_pauses_on_unavailable_capture(self):
        from rare_kibo import monitor
        shots = iter([(0, True), (.25, None), (.5, True), (.75, True), (1, True), (1.25, True)])
        stop = threading.Event()
        waits, sounds = [], []
        def sample():
            try:
                timestamp, present = next(shots)
            except StopIteration:
                stop.set()
                return None
            return None if present is None else (timestamp, present, False, lambda: timestamp != 1)
        def wait(delay):
            waits.append(delay)
            return stop.is_set()
        with patch.object(stop, 'wait', side_effect=wait):
            monitor(stop, sample, lambda validate: sounds.append(validate()))
        self.assertEqual(sounds, [True])
        self.assertGreaterEqual(min(waits[:-1]), .25)

    def test_stop_during_expensive_playback_validation_cancels_that_alert(self):
        from rare_kibo import monitor
        stop = threading.Event()
        checks = 0
        def validate():
            nonlocal checks
            checks += 1
            if checks == 3:
                stop.set()  # closing HUD during its audio-worker context validation
            return True
        times = iter((0., .25))
        decisions = []
        def sample():
            return next(times), True, False, validate
        monitor(stop, sample, lambda allowed: decisions.append(allowed()))
        self.assertEqual(decisions, [False])

    def test_nonblocking_monitor_slot_replaces_pending_and_cancels_old_work(self):
        from rare_kibo import MonitorSlot
        slot = MonitorSlot()
        started, release, latest = threading.Event(), threading.Event(), threading.Event()
        visited = []
        def old(stop):
            started.set()
            release.wait(2)
            visited.append(('old', stop.is_set()))
        slot.start(old)
        try:
            self.assertTrue(started.wait(1))
            slot.cancel()
            slot.start(lambda stop: visited.append(('intermediate', stop.is_set())))
            slot.start(lambda stop: (visited.append(('latest', stop.is_set())), latest.set()))
            self.assertEqual(visited, [])
        finally:
            release.set()
        self.assertTrue(latest.wait(1))
        self.assertEqual(visited, [('old', True), ('latest', False)])
        slot.cancel()

    @unittest.skipUnless(overlay.WINDOWS, 'Windows foreground capture')
    def test_alert_capture_uses_only_validated_game_client(self):
        from overlay import RareGameSource
        from rare_kibo import load_profile
        with tempfile.TemporaryDirectory() as tmp:
            path, data, bodies = synthetic_profile(tmp)
            profile = load_profile(path)
            game_path = profile.window_executable
            state = {'handle': 7, 'title': 'QA Game', 'exe': game_path, 'size': (240, 160),
                     'late_focus': False, 'late_title': False}
            epoch = [0]
            instance = [100]
            unobstructed = [True]
            captured = []
            def read_client(hwnd, x, y, w, h):
                captured.append((hwnd, x, y, w, h))
                if state['late_focus']:
                    state['handle'] = 8
                if state['late_title']:
                    state['title'] = 'Other window'
                channel = 'viewport' if x == 80 else 'minimap'
                return scene(data[channel]['size'], bodies[channel])
            with (patch.object(overlay, 'foreground', side_effect=lambda: state['handle']),
                  patch.object(overlay, '_window_title', side_effect=lambda _: state['title']),
                  patch.object(overlay, '_window_identity', side_effect=lambda _: (state['exe'], 10, instance[0])),
                  patch.object(overlay, '_client_geometry', side_effect=lambda _: (state['size'], (100, 50))),
                  patch.object(overlay, '_alert_crop_still_visible', side_effect=lambda *_: unobstructed[0]),
                  patch.object(overlay, '_check_crop_visibility'), patch.object(overlay, '_grab_client_roi', side_effect=read_client),
                  patch.object(overlay, '_grab_roi', side_effect=AssertionError('alert used desktop DC'))):
                source = RareGameSource(profile, (0, 0, 64, 52), 'QA Game', False, {'excluded': ()}, epoch=lambda: epoch[0])
                shot = source.sample()
                self.assertEqual(shot[1:3], (True, True))
                self.assertEqual(captured, [(7, 0, 0, 64, 52), (7, 80, 45, 150, 100)])
                unobstructed[0] = False
                self.assertFalse(shot[3]())  # occluder arrives between match and audio
                unobstructed[0] = True
                instance[0] += 1
                self.assertFalse(shot[3]())  # same HWND/PID/path, different process creation time
                instance[0] -= 1
                epoch[0] += 2
                self.assertFalse(shot[3]())  # focus left and returned between scans
                self.assertIsNone(source.sample())  # breaks accumulated gate evidence
                fresh = source.sample()
                self.assertIsNotNone(fresh)
                with patch('overlay.time.monotonic', side_effect=[fresh[0]+.9, fresh[0]+1.1]):
                    self.assertFalse(fresh[3]())  # visible check itself can outlast the freshness window
                captured.clear()
                state['title'] = 'QA Game Guide - Web Browser'
                self.assertFalse(shot[3]())
                self.assertIsNone(source.sample())
                self.assertEqual(len(captured), 0)
                state.update(title='QA Game', exe=os.path.normcase(str(Path(tmp)/'lookalike'/'qa-game.exe')))
                self.assertIsNone(source.sample())
                self.assertEqual(len(captured), 0)
                state.update(exe=game_path, late_focus=True)
                self.assertIsNone(source.sample())
                self.assertEqual(len(captured), 1)
                state.update(handle=7, late_focus=False, late_title=True)
                self.assertIsNone(source.sample())
                self.assertEqual(len(captured), 2)

    @unittest.skipUnless(overlay.WINDOWS, 'Windows foreground capture')
    def test_invalid_minimap_roi_does_not_disable_eligible_viewport(self):
        from overlay import RareGameSource
        from rare_kibo import load_profile
        with tempfile.TemporaryDirectory() as tmp:
            path, data, bodies = synthetic_profile(tmp)
            view = scene(data['viewport']['size'], bodies['viewport'])
            with (patch.object(overlay, 'foreground', return_value=7),
                  patch.object(overlay, '_window_title', return_value='QA Game'),
                  patch.object(overlay, '_window_identity', return_value=(load_profile(path).window_executable, 10, 100)),
                  patch.object(overlay, '_client_geometry', return_value=((240, 160), (100, 50))),
                  patch.object(overlay, '_check_crop_visibility'),
                  patch.object(overlay, '_grab_client_roi', return_value=view)):
                source = RareGameSource(load_profile(path), (0, 0, 500, 500), 'QA Game', False, {'excluded': ()}, epoch=lambda: 0)
                self.assertEqual(source.sample()[1:3], (None, True))

    @unittest.skipUnless(overlay.WINDOWS, 'Windows client-only capture')
    def test_native_client_crop_refuses_occlusion_between_existing_probe_points(self):
        import ctypes
        from ctypes import wintypes
        from contextlib import ExitStack
        root = tk.Tk()
        self.addCleanup(root.destroy)
        root.title('Synthetic Client Capture QA')
        root.geometry('240x160+120+180')
        root.attributes('-topmost', True)
        root.configure(bg='#9030b0')
        root.update()
        hwnd = overlay.ancestor(root.winfo_id(), 2)
        import sys
        executable, pid, creation = overlay._window_identity(hwnd)
        self.assertEqual(executable, os.path.normcase(str(Path(sys.executable).resolve())))
        self.assertEqual(pid, os.getpid())
        self.assertGreater(creation, 0)
        # This low-level crop test does not need to take foreground focus; the
        # integration test above controls foreground at the Win32 boundary.
        # Tk's outer wrapper has no visible client surface; its inner HWND paints the client.
        hwnd = root.winfo_id()
        actual_dc = overlay.get_dc
        handles = []
        def client_dc(handle):
            handles.append(handle)
            return actual_dc(handle)
        with patch.object(overlay, 'get_dc', side_effect=client_dc):
            color = overlay._grab_client_roi(hwnd, 20, 20, 130, 100)
            self.assertEqual(color.shape, (100, 130, 3))
            get_pixel = overlay.gdi('GetPixel', wintypes.DWORD, wintypes.HDC, ctypes.c_int, ctypes.c_int)
            dc = actual_dc(hwnd)
            try:
                native = get_pixel(dc, 85, 70)
            finally:
                overlay.release_dc(hwnd, dc)
            self.assertNotEqual(native, 0xFFFFFFFF)
            self.assertEqual(color[50, 65].tolist(), [(native >> i) & 255 for i in (0, 8, 16)])
            self.assertEqual(handles, [hwnd])
            obstruction = tk.Toplevel(root)
            obstruction.overrideredirect(True)
            obstruction.attributes('-topmost', True)
            _, (x, y) = overlay._client_geometry(hwnd)
            obstruction.geometry(f'18x18+{x+43}+{y+41}')
            obstruction.update()
            with self.assertRaisesRegex(ValueError, '未完全可见'):
                overlay._grab_client_roi(hwnd, 20, 20, 130, 100)

    @unittest.skipUnless(overlay.WINDOWS, 'native WinEvent hook')
    def test_native_foreground_epoch_starts_and_releases_hook(self):
        watcher = overlay._ForegroundEpoch()
        watcher.thread.start()
        try:
            self.assertTrue(watcher.ready.wait(2))
            self.assertIsNotNone(watcher.read())
            # Emit the same WinEvent twice for a synthetic HWND; a transient departure
            # need not still be foreground when the asynchronous callback is pumped.
            import ctypes
            from ctypes import wintypes as wt
            notify = overlay.native('NotifyWinEvent', None, wt.DWORD, wt.HWND, wt.LONG, wt.LONG)
            root = tk.Tk()
            self.addCleanup(root.destroy)
            root.withdraw()
            root.update()
            hwnd = overlay.ancestor(root.winfo_id(), 2)
            before = watcher.read()
            notify(3, hwnd, 0, 0)
            notify(3, hwnd, 0, 0)
            until = time.monotonic()+1
            while watcher.read() < before+2 and time.monotonic() < until:
                threading.Event().wait(.01)
            self.assertGreaterEqual(watcher.read(), before+2)
        finally:
            watcher.stop.set()
            watcher.thread.join(2)
        self.assertFalse(watcher.thread.is_alive())
        self.assertIsNone(watcher.read())

    def test_disabled_fixed_mode_and_missing_profile_do_not_start_alert_monitor(self):
        from overlay import _rare_worker
        stop = threading.Event()
        with (patch.object(overlay, 'WINDOWS', True),
              patch.object(overlay, 'RareGameSource', side_effect=AssertionError('started live capture')),
              patch.dict('os.environ', {}, clear=True)):
            _rare_worker({'rare_kibo_enabled': True}, {}, stop)
            _rare_worker({'rare_kibo_enabled': False}, {}, stop)
            _rare_worker({'rare_kibo_enabled': True, 'capture_mode': overlay.FIXED}, {}, stop)
