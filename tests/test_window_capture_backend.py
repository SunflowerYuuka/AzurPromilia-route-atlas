"""Window capture contract tests, with fake native callbacks (no game needed)."""
from types import SimpleNamespace
import threading
import unittest
from unittest.mock import Mock, patch

import numpy as np

import overlay


class WindowFrameTests(unittest.TestCase):
    def setUp(self):
        from window_capture import WindowFrameSource
        self.now = 10.
        self.geometry = ((260, 180), (101, 231), (100, 200, 362, 412))
        self.sessions = []
        self.source = WindowFrameSource(capture_factory=self.capture, geometry=lambda _: self.geometry,
                                        clock=lambda: self.now, native_clock=lambda: self.native_now)
        self.source.bind_target_check(lambda _: True)
        self.native_now = 1
        self.addCleanup(self.source.close)

    def capture(self, **options):
        session = SimpleNamespace(options=options, events={}, control=Mock())
        session.event = lambda fn: session.events.update({fn.__name__: fn})
        session.start_free_threaded = lambda: session.control
        self.sessions.append(session)
        return session

    def read(self, hwnd=77, size=(260, 180), box=(20, 30, 70, 80)):
        return self.source.read(hwnd, size, box)

    def push(self, timespan, *, size=(262, 212), color=(33, 77, 211, 255), index=-1):
        if timespan < 1_000:
            self.native_now = timespan
        w, h = size
        bgra = np.zeros((h, w, 4), dtype='uint8')
        bgra[:, :, 3] = 255
        bgra[61:111, 21:71] = color
        frame = SimpleNamespace(width=w, height=h, timespan=timespan, frame_buffer=bgra)
        self.sessions[index].events['on_frame_arrived'](frame, None)
        bgra[:] = 0  # mapped pixels must not survive the callback by reference

    def test_background_geometry_change_retires_and_never_restarts_session(self):
        self.source._confirm_target = lambda hwnd: False
        with self.assertRaises(ValueError):
            self.read()
        self.assertEqual(len(self.sessions), 0)
        self.source._confirm_target = lambda hwnd: True
        with self.assertRaises(ValueError):
            self.read()
        self.source._confirm_target = lambda hwnd: False
        self.push(12)
        self.read()
        generation = self.source.generation
        self.geometry = ((260, 180), (101, 231), (99, 200, 363, 412))
        with self.assertRaises(ValueError):
            self.read()
        self.assertTrue(generation.is_set())
        self.assertEqual(len(self.sessions), 1)

    def test_callback_cannot_publish_a_pre_session_or_delayed_native_frame(self):
        self.source._native_clock = lambda: round((self.now + 90.) * 10_000_000)
        with self.assertRaises(ValueError):
            self.read()
        self.now = 11.
        self.push(999_000_000)  # pre-session and over a second before receipt
        with self.assertRaises(ValueError):
            self.read()
        self.push(1_008_000_000)  # 10.8 at acquisition; 11 at receipt
        self.assertAlmostEqual(self.read()[1], 10.8)
        self.now = 12.
        self.push(1_012_000_000)  # over MAX_FRAME_AGE despite a fresh receipt
        with self.assertRaises(ValueError):
            self.read()

    def test_stop_during_start_prevents_callback_access_to_pixel_buffer(self):
        stop = self.source._stop = threading.Event()
        observed = []
        class Frame:
            width, height, timespan = 262, 212, 12
            @property
            def frame_buffer(self):
                observed.append('pixel read')
                return np.ones((212, 262, 4), dtype='uint8')
        def capture(**options):
            session = self.capture(**options)
            def start():
                stop.set()
                session.events['on_frame_arrived'](Frame(), None)
                return session.control
            session.start_free_threaded = start
            return session
        self.source._factory = capture
        with self.assertRaises(ValueError):
            self.read()
        self.assertEqual(observed, [])
        self.sessions[0].control.stop.assert_called_once_with()

    def test_future_native_callback_cannot_replace_or_poison_current_generation(self):
        self.source._native_clock = lambda: 100_000_000
        with self.assertRaises(ValueError):
            self.read()
        self.push(100_000_000)
        self.push(900_000_000)
        self.read()  # invalid future callback must not clear the valid slot
        self.source._native_clock = lambda: 100_100_000
        self.now += .01
        self.push(100_100_000)
        self.assertAlmostEqual(self.read()[1], 10.01)
        self.assertEqual(len(self.sessions), 1)

    def test_healthy_empty_slot_expires_without_resetting_session(self):
        from window_capture import NoNewWindowFrame
        with self.assertRaises(ValueError):
            self.read()
        self.push(12)
        self.read()
        generation = self.source.generation
        with self.assertRaises(NoNewWindowFrame):
            self.read()
        self.now += 1.
        with self.assertRaises(ValueError) as expired:
            self.read()
        self.assertNotIsInstance(expired.exception, NoNewWindowFrame)
        self.assertFalse(generation.is_set())
        self.assertEqual(len(self.sessions), 1)

    def test_callback_during_unapproved_start_does_not_copy(self):
        fg, observed = [True], []
        self.source.bind_target_check(lambda _: fg[0])
        class Frame:
            width, height, timespan = 262, 212, 12
            @property
            def frame_buffer(self):
                observed.append('pixel read')
                return np.ones((212, 262, 4), dtype='uint8')
        def capture(**options):
            session = self.capture(**options)
            def start():
                fg[0] = False
                self.native_now = 12
                session.events['on_frame_arrived'](Frame(), None)
                return session.control
            session.start_free_threaded = start
            return session
        self.source._factory = capture
        with self.assertRaises(ValueError):
            self.read()
        self.assertEqual(observed, [])

    def test_target_roi_and_callback_timestamp(self):
        with self.assertRaises(ValueError):
            self.read()
        self.assertEqual(self.sessions[0].options, {'window_hwnd': 77, 'cursor_capture': False})
        self.push(12, color=(1, 2, 3, 255))
        self.now += .05
        self.push(13)
        self.now += .05
        rgb, captured_at = self.read()
        self.assertEqual(rgb.shape, (50, 50, 3))
        self.assertTrue(np.all(rgb == [211, 77, 33]))
        self.assertAlmostEqual(captured_at, 10.05)

    def test_duplicate_out_of_order_black_and_stale_are_not_recaptured(self):
        with self.assertRaises(ValueError):
            self.read()
        self.push(12)
        self.read()
        for stamp in (12, 11):
            self.now += .05
            self.push(stamp)
            with self.assertRaises(ValueError):
                self.read()
        self.push(13, color=(0, 0, 0, 255))
        with self.assertRaises(ValueError):
            self.read()
        self.push(14)
        self.now += 2
        with self.assertRaises(ValueError):
            self.read()
        self.push(15)
        self.assertEqual(self.read()[1], self.now)

    def test_native_close_invalidates_context_even_before_next_read(self):
        with self.assertRaises(ValueError):
            self.read()
        self.push(12)
        self.read()
        generation = self.source.generation
        self.assertFalse(generation.is_set())
        self.sessions[0].events['on_closed']()
        self.assertTrue(generation.is_set())
        self.assertEqual(self.source.closed_hwnd, 77)

    def test_wrong_frame_dimensions_do_not_guess_at_client_mapping(self):
        with self.assertRaises(ValueError):
            self.read()
        self.push(12, size=(260, 180))
        with self.assertRaises(ValueError):
            self.read()
        self.push(13)
        self.read()

    def test_move_target_change_and_close_do_not_reuse_callback(self):
        with self.assertRaises(ValueError):
            self.read()
        self.push(11)
        self.geometry = ((260, 180), (201, 231), (200, 200, 462, 412))
        with self.assertRaises(ValueError):
            self.read()
        self.push(12, index=0)  # retired callbacks cannot seed a new session
        with self.assertRaises(ValueError):
            self.read()
        self.push(13)
        self.read()
        with self.assertRaises(ValueError):
            self.read(hwnd=78)
        self.assertEqual(self.sessions[-1].options['window_hwnd'], 78)
        self.push(14)
        self.sessions[-1].events['on_closed']()
        with self.assertRaises(ValueError):
            self.read(hwnd=78)


@unittest.skipUnless(overlay.WINDOWS, 'Windows source selector')
class LiveSelectorTests(unittest.TestCase):
    def test_stop_during_wgc_startup_does_not_grab_legacy_screen(self):
        import queue
        import sys
        import window_capture as wgc
        stop, results = threading.Event(), queue.Queue(1)
        tracker = Mock()
        class Capture:
            def event(self, fn):
                pass

            def start_free_threaded(self):
                stop.set()
                return Mock()

        geometry = ((800, 450), (100, 200), (99, 169, 901, 651))
        with patch.object(overlay, 'foreground', return_value=77), \
             patch.object(overlay, '_window_title', return_value='Test Game'), \
             patch.object(overlay, '_client_geometry', return_value=geometry[:2]), \
             patch.object(overlay, '_check_crop_visibility'), \
             patch.object(overlay, '_grab_roi', return_value=np.ones((40, 40, 3), dtype='uint8')) as screen, \
             patch.object(overlay, 'WindowFrameSource', side_effect=lambda **kw: wgc.WindowFrameSource(
                 capture_factory=lambda **_: Capture(), geometry=lambda _: geometry, **kw)), \
             patch.dict(sys.modules, vision=SimpleNamespace(Tracker=lambda: tracker, ROI=(0, 0, 40, 40))):
            with patch.object(stop, 'wait', side_effect=lambda _: stop.set()):
                overlay._tracking_worker({'game_title': 'Test Game', 'roi': (0, 0, 40, 40), 'roi_auto': False},
                                         {'excluded': ()}, stop, results, (100, 100))
        screen.assert_not_called()
        self.assertTrue(results.empty(), list(results.queue))
        tracker.update.assert_not_called()

    def test_empty_slot_preserves_window_backend_but_mapping_failure_falls_back(self):
        import window_capture as wgc
        rgb = np.full((40, 40, 3), 9, dtype='uint8')
        window = Mock(generation=None, arrival_epoch=None, closed_hwnd=None)
        with patch.object(overlay, 'foreground', return_value=77), \
             patch.object(overlay, '_window_title', return_value='Test Game'), \
             patch.object(overlay, '_client_geometry', return_value=((800, 450), (100, 200))), \
             patch.object(overlay, '_check_crop_visibility'), patch.object(overlay, '_grab_roi', return_value=rgb) as screen, \
             patch.object(overlay.time, 'monotonic', return_value=10.5), \
             patch.object(overlay, '_validate_capture', side_effect=[None, ValueError('DWM changed'), None]):
            source = overlay.LiveSource((0, 0, 40, 40), 'Test Game', False, window_source=window)
            self.addCleanup(source.close)
            window.read.side_effect = [(rgb, 10.), wgc.NoNewWindowFrame('empty'), (rgb, 10.25)]
            source.read(())
            with self.assertRaises(wgc.NoNewWindowFrame):
                source.read(())
            screen.assert_not_called()
            self.assertEqual(source.capture_context.backend, 'window')
            source.read(())
            self.assertEqual(source.capture_context.backend, 'screen')
            screen.assert_called_once()

    def test_matching_retires_generation_on_dwm_only_geometry_change(self):
        import queue
        import sys
        import window_capture as wgc
        geometry = ((800, 450), (100, 200), (99, 169, 901, 651))
        current = [geometry]
        generation = wgc.WindowGeneration(77, geometry, lambda _: current[0])
        context = overlay.CaptureContext(77, (800, 450), (100, 200, 140, 240), (100, 200),
                                         'window', generation)
        tracker, stop, results = Mock(), Mock(), queue.Queue(1)
        stop.is_set.side_effect = lambda: stop.wait.call_count >= 1
        source = Mock(capture_context=context, arrival_epoch=None)
        source.read.return_value = np.ones((40, 40, 3), dtype='uint8'), 10.
        def update(rgb, timestamp, *, validate):
            current[0] = (*geometry[:2], (98, 169, 901, 651))
            validate()
            return (12, 13), True, 8
        tracker.update.side_effect = update
        with patch.object(overlay.time, 'monotonic', return_value=10.1), \
             patch.object(overlay, 'LiveSource', return_value=source), \
             patch.dict(sys.modules, vision=SimpleNamespace(Tracker=lambda: tracker, ROI=(0, 0, 40, 40))):
            overlay._tracking_worker({}, {'excluded': ()}, stop, results, (100, 100))
        self.assertTrue(generation.is_set())
        self.assertFalse(results.get_nowait().trusted)
        tracker.reset_tracking.assert_called_once_with()

    def test_window_frame_older_than_published_screen_is_not_replayed(self):
        rgb = np.full((40, 40, 3), 9, dtype='uint8')
        window = Mock(generation=None, arrival_epoch=None)
        window.read.side_effect = [ValueError('startup'), (rgb, 9.99), (rgb, 10.5)]
        with patch.object(overlay, 'foreground', return_value=77), \
             patch.object(overlay, '_window_title', return_value='Test Game'), \
             patch.object(overlay, '_client_geometry', return_value=((800, 450), (100, 200))), \
             patch.object(overlay, '_check_crop_visibility'), patch.object(overlay, '_grab_roi', return_value=rgb), \
             patch.object(overlay.time, 'monotonic', side_effect=[10., 10.25]):
            source = overlay.LiveSource((0, 0, 40, 40), 'Test Game', False, window_source=window)
            self.addCleanup(source.close)
            self.assertEqual(source.read(())[1], 10.)
            self.assertEqual(source.read(())[1], 10.25)
            self.assertEqual(source.capture_context.backend, 'screen')
            self.assertEqual(source.read(())[1], 10.5)
            self.assertEqual(source.capture_context.backend, 'window')

    def test_native_close_unpins_hwnd_until_it_is_selected_in_foreground_again(self):
        rgb = np.full((40, 40, 3), 9, dtype='uint8')
        window = Mock(generation=None, arrival_epoch=None, closed_hwnd=None)
        window.read.side_effect = [(rgb, 10.), (rgb, 10.25)]
        fg = [77]
        with patch.object(overlay, 'foreground', side_effect=lambda: fg[0]), \
             patch.object(overlay, '_window_title', side_effect=lambda h: 'Test Game' if h == 77 else 'Other'), \
             patch.object(overlay, '_client_geometry', return_value=((800, 450), (100, 200))):
            source = overlay.LiveSource((0, 0, 40, 40), 'Test Game', False, window_source=window)
            self.addCleanup(source.close)
            source.read(())
            fg[0] = 88
            window.closed_hwnd = 77  # numerical handle could be reused by another window
            with self.assertRaises(ValueError):
                source.read(())
            self.assertEqual(window.read.call_count, 1)

    def test_pinned_target_fallback_and_geometry_generation(self):
        state = {'fg': 77, 'size': (800, 450)}
        window = Mock()
        window.arrival_epoch = window.generation = None
        rgb = np.full((40, 40, 3), 71, dtype='uint8')
        window.read.side_effect = [ValueError('timeout'), (rgb, 10.), (rgb, 11.),
                                   ValueError('timeout'), (rgb, 12.), (rgb, 13.)]
        with patch.object(overlay, 'foreground', side_effect=lambda: state['fg']), \
             patch.object(overlay, '_window_title', side_effect=lambda h: 'Test Game' if h == 77 else 'Other'), \
             patch.object(overlay, '_client_geometry', side_effect=lambda _: (state['size'], (100, 200))), \
             patch.object(overlay, '_check_crop_visibility') as visibility, \
             patch.object(overlay, '_grab_roi', return_value=rgb) as screen, \
             patch.object(overlay.time, 'monotonic', return_value=9.):
            source = overlay.LiveSource((0, 0, 40, 40), 'Test Game', False, window_source=window)
            self.addCleanup(source.close)
            source.read(())
            old = source.capture_context
            self.assertEqual(old.backend, 'screen')
            self.assertEqual(screen.call_count, 1)
            self.assertGreater(visibility.call_count, 0)
            state['fg'] = 88
            for _ in range(2):
                source.read(())
                self.assertEqual(source.capture_context.handle, 77)
                self.assertEqual(source.capture_context.backend, 'window')
                self.assertIsNone(source.arrival_epoch)
            with self.assertRaises(ValueError):
                source.read(())
            self.assertEqual(screen.call_count, 1)
            state['fg'] = 77
            window.arrival_epoch = 3
            source.read(())
            self.assertIsNotNone(source.arrival_epoch)
            self.assertNotEqual(source.capture_context, old)
            before_resize = source.capture_context
            state['size'] = (900, 500)
            with self.assertRaisesRegex(ValueError, '取景已更新'):
                source.read(())
            source.read(())
            self.assertNotEqual(source.capture_context, before_resize)
            self.assertEqual([c.args[0] for c in window.read.call_args_list], [77]*6)
