import json
from pathlib import Path
import tempfile
import threading
import time
import tkinter as tk
from tkinter import ttk
import unittest
from unittest.mock import patch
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
    data = {'version': 1, 'client_size': [240, 160], 'window_title': 'QA Game',
            'window_executable': 'qa-game.exe'}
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


def make_wave(path, seconds=.1):
    with wave.open(str(path), 'wb') as handle:
        handle.setparams((1, 2, 8000, 0, 'NONE', 'not compressed'))
        handle.writeframes(b'\0\0'*round(8000*seconds))
    return path


class AudioTests(unittest.TestCase):
    def test_default_is_one_short_decaying_in_memory_bell(self):
        import io
        import rare_kibo
        calls = []
        rare_kibo._default_sound(custom=calls.append)
        self.assertEqual(len(calls), 1)
        with wave.open(io.BytesIO(calls[0]), 'rb') as clip:
            self.assertEqual(clip.getnchannels(), 1)
            self.assertEqual(clip.getsampwidth(), 2)
            count = clip.getnframes()
            self.assertGreaterEqual(count/clip.getframerate(), .2)
            self.assertLessEqual(count/clip.getframerate(), .4)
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
        from rare_kibo import _default_sound
        with patch.object(winsound, 'PlaySound') as api:
            _default_sound()
        api.assert_called_once()
        data, flags = api.call_args.args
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
        def play(path, eligible):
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
    def test_slow_monitor_does_not_block_either_navigation_hud_mode(self):
        root = tk.Tk()
        self.addCleanup(root.destroy)
        root.withdraw()
        waiting, released = threading.Event(), threading.Event()
        def alert_worker(settings, shared, stop):
            waiting.set()
            released.wait(2)
        def tracker(settings, shared, stop, results, size):
            waiting.wait(1)
            results.put(overlay.TrackingResult((140, 140), '已定位', 5, time.monotonic(), True,
                                               time.monotonic(), 1))
        with (patch.object(overlay, '_tracking_worker', side_effect=tracker),
              patch.object(overlay, '_rare_worker', side_effect=alert_worker),
              patch.object(overlay, '_keys_worker')):
            for mode in ('route_following', 'target_navigation'):
                with self.subTest(mode=mode):
                    waiting.clear()
                    released.clear()
                    progress = []
                    nav = overlay.Navigator(root, {'mode': mode, 'points': [dict(x=280, y=280, name='target')]},
                                            Image.new('RGB', (400, 400)), None, progress.append, lambda: None,
                                            {'rare_kibo_enabled': True})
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
                configure(root, settings, lambda: App.save_settings(app))
                dialog = next(child for child in root.winfo_children() if isinstance(child, tk.Toplevel))
                return dialog, list(descendants(dialog))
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

    @unittest.skipUnless(overlay.WINDOWS, 'Windows foreground capture')
    def test_alert_capture_uses_only_validated_game_client(self):
        from overlay import RareGameSource
        from rare_kibo import load_profile
        with tempfile.TemporaryDirectory() as tmp:
            path, data, bodies = synthetic_profile(tmp)
            profile = load_profile(path)
            state = {'handle': 7, 'title': 'QA Game', 'exe': 'qa-game.exe', 'size': (240, 160),
                     'late_focus': False, 'late_title': False}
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
                  patch.object(overlay, '_window_executable', side_effect=lambda _: state['exe'], create=True),
                  patch.object(overlay, '_client_geometry', side_effect=lambda _: (state['size'], (100, 50))),
                  patch.object(overlay, '_check_crop_visibility'), patch.object(overlay, '_grab_client_roi', side_effect=read_client),
                  patch.object(overlay, '_grab_roi', side_effect=AssertionError('alert used desktop DC'))):
                source = RareGameSource(profile, (0, 0, 64, 52), 'QA Game', False, {'excluded': ()})
                shot = source.sample()
                self.assertEqual(shot[1:3], (True, True))
                self.assertEqual(captured, [(7, 0, 0, 64, 52), (7, 80, 45, 150, 100)])
                state['title'] = 'QA Game Guide - Web Browser'
                self.assertFalse(shot[3]())
                self.assertIsNone(source.sample())
                self.assertEqual(len(captured), 2)
                state.update(title='QA Game', exe='browser.exe')
                self.assertIsNone(source.sample())
                self.assertEqual(len(captured), 2)
                state.update(exe='qa-game.exe', late_focus=True)
                self.assertIsNone(source.sample())
                self.assertEqual(len(captured), 3)
                state.update(handle=7, late_focus=False, late_title=True)
                self.assertIsNone(source.sample())
                self.assertEqual(len(captured), 4)

    @unittest.skipUnless(overlay.WINDOWS, 'Windows foreground capture')
    def test_invalid_minimap_roi_does_not_disable_eligible_viewport(self):
        from overlay import RareGameSource
        from rare_kibo import load_profile
        with tempfile.TemporaryDirectory() as tmp:
            path, data, bodies = synthetic_profile(tmp)
            view = scene(data['viewport']['size'], bodies['viewport'])
            with (patch.object(overlay, 'foreground', return_value=7),
                  patch.object(overlay, '_window_title', return_value='QA Game'),
                  patch.object(overlay, '_window_executable', return_value='qa-game.exe', create=True),
                  patch.object(overlay, '_client_geometry', return_value=((240, 160), (100, 50))),
                  patch.object(overlay, '_check_crop_visibility'),
                  patch.object(overlay, '_grab_client_roi', return_value=view)):
                source = RareGameSource(load_profile(path), (0, 0, 500, 500), 'QA Game', False, {'excluded': ()})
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
        self.assertEqual(overlay._window_executable(hwnd).casefold(), Path(sys.executable).name.casefold())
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

    def test_replay_disabled_and_missing_profile_do_not_start_alert_monitor(self):
        from overlay import _rare_worker
        stop = threading.Event()
        with (patch.object(overlay, 'WINDOWS', True),
              patch.object(overlay, 'RareGameSource', side_effect=AssertionError('started live capture')),
              patch.dict('os.environ', {}, clear=True)):
            _rare_worker({'rare_kibo_enabled': True, 'video': 'test.mp4'}, {}, stop)
            _rare_worker({'rare_kibo_enabled': False}, {}, stop)
            _rare_worker({'rare_kibo_enabled': True}, {}, stop)
