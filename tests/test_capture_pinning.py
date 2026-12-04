"""Pinned window identities, capture modes and arrival epochs: headless mocks only."""
import ctypes
import importlib
import sys
import threading
import unittest
from collections import deque
from contextlib import ExitStack
from queue import Queue
from types import SimpleNamespace
from unittest.mock import Mock, patch

from PIL import ImageGrab
import tkinter as tk
import numpy as np


def forbidden(*args, **kwargs):
    raise AssertionError('Real window, input or desktop capture attempted')


class BindOnly:
    def __getattr__(self, name):
        fn = Mock(side_effect=forbidden)
        setattr(self, name, fn)
        return fn


with patch.object(ctypes, 'WinDLL', return_value=BindOnly(), create=True):
    import overlay
import window_capture as wgc
from navigation_session import NavigationSession


class MockWindows:
    def __init__(self):
        self.front = 77
        self.lifetime_ok = self.focus_ok = True
        self.identity_map = {77: (42, 9, 123456), 88: (42, 9, 123456)}
        self.events = deque()
        self.size = (100, 100)
        self.iconic = False
        self.time = 10.

    def install(self, callback):
        self.callback = callback
        return self.lifetime_ok, self.focus_ok

    def drain(self):
        while self.events:
            self.callback(*self.events.popleft())
        return True

    def uninstall(self):
        pass

    def foreground(self):
        return self.front

    def identity(self, hwnd):
        return self.identity_map.get(hwnd)

    def windows(self):
        return [(77, 'Same Game'), (88, 'Same Game'), (99, 'Other')]

    def focus(self, hwnd):
        self.front = hwnd
        self.events.append((3, hwnd))

    def native(self):
        return round(self.time * 10_000_000)

    def geometry(self, _hwnd):
        w, h = self.size
        return self.size, (100, 200), (100, 200, 100+w, 200+h)


class Pinning(unittest.TestCase):
    def setUp(self):
        self.api = MockWindows()
        self.sessions = []
        self.stack = self.enterContext(ExitStack())
        self.stack.enter_context(patch.object(ctypes, 'WinDLL', side_effect=forbidden, create=True))
        self.stack.enter_context(patch.object(tk, 'Tk', side_effect=forbidden))
        self.stack.enter_context(patch.object(tk, 'Toplevel', side_effect=forbidden))
        self.stack.enter_context(patch.object(ImageGrab, 'grab', side_effect=forbidden))
        self.stack.enter_context(patch.object(wgc, '_start_capture', side_effect=forbidden))
        self.stack.enter_context(patch.object(overlay, 'WINDOWS', True))
        self.stack.enter_context(patch.object(overlay, 'set_capture_dpi', None, create=True))
        self.stack.enter_context(patch.object(overlay, 'is_iconic', side_effect=lambda _: self.api.iconic,
                                             create=True))
        self.stack.enter_context(patch.object(overlay, 'foreground', side_effect=lambda: self.api.front,
                                             create=True))
        self.stack.enter_context(patch.object(overlay, '_client_geometry', side_effect=lambda h: self.api.geometry(h)[:2]))
        self.stack.enter_context(patch.object(overlay, '_check_crop_visibility'))
        self.box = self.stack.enter_context(patch.object(overlay, '_client_box_fully_visible', return_value=True))
        self.screen = self.stack.enter_context(patch.object(overlay, '_grab_roi', side_effect=forbidden))
        self.stack.enter_context(patch.object(overlay.time, 'monotonic', side_effect=lambda: self.api.time))

    def observer(self):
        instance = importlib.import_module('capture_target').WindowObserver(self.api, native_clock=self.api.native)
        self.addCleanup(instance.close)
        return instance

    def candidates(self):
        picker = importlib.import_module('window_picker')
        return picker, picker.matching_windows(self.observer(), 'Same')

    def target(self):
        return self.candidates()[1][0].target

    def capture(self, **options):
        session = SimpleNamespace(events={}, options=options, control=Mock())
        session.event = lambda callback: session.events.update({callback.__name__: callback})
        session.start_free_threaded = lambda: session.control
        self.sessions.append(session)
        return session

    def source(self, target, mode='fixed'):
        backend = wgc.WindowFrameSource(capture_factory=self.capture, geometry=self.api.geometry,
                                        clock=lambda: self.api.time, native_clock=self.api.native,
                                        focus=target.witness.foreground_epoch)
        source = overlay.LiveSource((0, 0, 40, 40), 'Same', False, target=target,
                                    capture_mode=mode, window_source=backend)
        self.addCleanup(source.close)
        return source

    def push(self, source=-1, stamp=None):
        w, h = self.api.size
        frame = SimpleNamespace(width=w, height=h,
                                timespan=self.api.native() if stamp is None else stamp,
                                frame_buffer=np.full((h, w, 4), 42, dtype=np.uint8))
        self.sessions[source].events['on_frame_arrived'](frame, None)

    def test_duplicate_titles_are_individual_explicit_targets(self):
        picker, candidates = self.candidates()
        self.assertEqual(len(candidates), 2)
        self.assertNotEqual(candidates[0].label, candidates[1].label)
        self.assertIsNone(picker.selected_target(candidates, ()))
        self.assertIsNone(picker.selected_target(candidates, (0, 1)))
        self.assertEqual(picker.selected_target(candidates, (1,)).hwnd, 88)
        source = self.source(candidates[1].target)
        with self.assertRaises(ValueError):
            source.read(())
        self.push()
        source.read(())
        self.assertEqual(self.sessions[0].options['window_hwnd'], 88)
        self.screen.assert_not_called()

    def test_stale_selection_and_missing_lifetime_witness_fail_closed(self):
        picker, candidates = self.candidates()
        self.api.events.extend(((0x8001, 77), (0x8000, 77)))
        with self.assertRaisesRegex(ValueError, '重新选择'):
            picker.selected_target(candidates, (0,))
        self.api.lifetime_ok = False
        with self.assertRaisesRegex(ValueError, '监测'):
            self.candidates()

    def test_retired_same_hwnd_pid_tid_and_birth_requires_reselection(self):
        source = self.source(self.target())
        self.api.identity_map.pop(77)
        with self.assertRaises(ValueError):
            source.read(())
        self.assertEqual(self.sessions, [])
        self.api.identity_map[77] = (42, 9, 123456)
        with self.assertRaises(ValueError):
            source.read(())
        self.assertEqual(self.sessions, [])
        self.screen.assert_not_called()

    def test_minimized_waits_but_does_not_reuse_old_generation(self):
        source = self.source(self.target())
        with self.assertRaises(ValueError):
            source.read(())
        self.push()
        source.read(())
        old = source.capture_context.generation
        self.api.iconic = True
        with self.assertRaisesRegex(wgc.WindowMinimized, '最小化'):
            source.read(())
        self.api.iconic = False
        self.api.time += .1
        with self.assertRaises(ValueError):
            source.read(())
        self.assertTrue(old.is_set())
        self.assertEqual(len(self.sessions), 2)

    def test_background_resize_retires_queued_old_frame_and_callback(self):
        source = self.source(self.target())
        self.api.focus(88)
        with self.assertRaises(ValueError):
            source.read(())
        self.push()
        _, stamp = source.read(())
        old = source.capture_context
        nav = object.__new__(overlay.Navigator)
        nav.closed = False
        nav.hidden = True
        nav.background = nav.hud = nav.stop_window = None
        nav.root = Mock()
        nav.after_id = None
        nav.results, nav.actions = Queue(1), Queue()
        nav.session = NavigationSession([{'x': 20, 'y': 25}], 'route_following', 18)
        nav.shared = {'excluded': (), 'capture_target': source.target, 'capture_focus': source.target.witness}
        nav.settings = {'show_character_heading': False}
        nav.last_sequence = nav.last_context = nav.last_focus_epoch = nav.last_window_stamp = None
        nav.position = nav.capture_idle = nav.target_changed_at = nav.viewer = None
        nav.results.put(overlay.TrackingResult((20, 25), '已定位', 4, stamp, True, stamp, 1,
                                               context=old, arrival_epoch=source.arrival_epoch))
        self.api.size = (120, 100)
        self.api.events.append((0x800B, 77))
        nav._tick()
        self.assertTrue(old.generation.is_set())
        self.assertNotEqual(nav.status, '已定位')
        self.api.time += .2
        with self.assertRaises(ValueError):
            source.read(())
        self.push(source=0)
        with self.assertRaises(ValueError):
            source.read(())
        self.push()
        source.read(())

    def test_foreground_leave_return_between_ticks_invalidates_arrival_only(self):
        source = self.source(self.target())
        with self.assertRaises(ValueError):
            source.read(())
        nav = object.__new__(overlay.Navigator)
        nav.closed = False
        nav.hidden = True
        nav.background = nav.hud = nav.stop_window = None
        nav.root = Mock()
        nav.after_id = None
        nav.results, nav.actions = Queue(1), Queue()
        nav.session = NavigationSession([{'x': 20, 'y': 25}], 'route_following', 18)
        nav.shared = {'excluded': (), 'capture_target': source.target, 'capture_focus': source.target.witness}
        nav.settings = {'show_character_heading': False}
        nav.last_sequence = nav.last_context = nav.last_focus_epoch = nav.last_window_stamp = None
        nav.position = nav.capture_idle = nav.target_changed_at = nav.viewer = None
        for sequence, t in enumerate((10.1, 10.35), 1):
            self.api.time = t
            self.push()
            _, stamp = source.read(())
            nav.results.put(overlay.TrackingResult((20, 25), '已定位', 4, stamp, True, stamp, sequence,
                                                    context=source.capture_context,
                                                    arrival_epoch=source.arrival_epoch))
            nav._tick()
        self.api.time = 10.6
        self.push()
        _, stamp = source.read(())
        epoch = source.arrival_epoch
        self.api.focus(88)
        self.api.focus(77)
        nav.results.put(overlay.TrackingResult((21, 25), '已定位', 4, stamp, True, stamp, 3,
                                                context=source.capture_context, arrival_epoch=epoch))
        nav._tick()
        self.assertEqual(nav.position, (21, 25))
        self.assertEqual(nav.session.index, 0)

    def test_focus_witness_failure_keeps_position_but_abstains_from_arrival(self):
        picker, candidates = self.candidates()
        self.api.focus_ok = False
        source = self.source(candidates[0].target)
        with self.assertRaises(ValueError):
            source.read(())
        self.assertEqual(len(self.sessions), 1)
        self.assertIsNone(source.capture_context)
        self.assertIsNone(source.arrival_epoch)
        self.screen.assert_not_called()

    def test_compatibility_requires_selected_target_front_visible_crop_and_revalidation(self):
        source = self.source(self.target(), 'foreground_compat')
        self.api.focus(88)
        with self.assertRaises(ValueError):
            source.read(())
        self.screen.assert_not_called()
        self.api.focus(77)
        self.box.return_value = False
        with self.assertRaisesRegex(ValueError, '遮挡'):
            source.read(())
        self.screen.assert_not_called()
        self.box.return_value = True
        self.screen.side_effect = None
        self.screen.return_value = np.full((40, 40, 3), 42, dtype=np.uint8)
        source.read(())
        self.assertEqual(int(source.capture_context.target.hwnd), 77)
        self.assertTrue(self.box.call_count >= 2)
        self.screen.assert_called_once_with(100, 200, 40, 40)

    def test_compatibility_rejects_focus_or_lifetime_change_during_grab(self):
        source = self.source(self.target(), 'foreground_compat')
        self.screen.side_effect = lambda *_: (self.api.focus(88), self.api.focus(77),
                                               np.full((40, 40, 3), 42, dtype=np.uint8))[-1]
        with self.assertRaisesRegex(ValueError, '切换'):
            source.read(())
        self.assertIsNone(source.capture_context)

    def test_native_close_and_missing_selection_never_fall_back_to_desktop(self):
        source = self.source(self.target())
        with self.assertRaises(ValueError):
            source.read(())
        self.sessions[-1].events['on_closed']()
        with self.assertRaises(ValueError):
            source.read(())
        self.screen.assert_not_called()

    def test_replay_worker_does_not_require_a_window_target(self):
        stop = threading.Event()
        stop.set()
        tracker = Mock()
        with patch.dict(sys.modules, vision=SimpleNamespace(Tracker=lambda: tracker, ROI=(0, 0, 40, 40))), \
             patch.object(overlay, 'ReplaySource'):
            overlay._tracking_worker({'video': 'recording'}, {'excluded': ()}, stop, Queue(1), (100, 100))
        tracker.update.assert_not_called()

    def test_fixed_mode_does_not_start_legacy_alert_capture(self):
        stop = threading.Event()
        with patch('rare_kibo.load_profile', side_effect=forbidden) as load:
            overlay._rare_worker({'rare_kibo_enabled': True}, {'excluded': ()}, stop)
        load.assert_not_called()

    def test_legacy_alert_capture_cannot_follow_different_matching_window(self):
        target = self.target()
        self.api.focus(88)
        with patch.object(overlay, '_window_identity', side_effect=forbidden), \
             patch.object(overlay, '_grab_client_roi', side_effect=forbidden) as grab:
            source = overlay.RareGameSource(SimpleNamespace(window_title='Same Game'), (0, 0, 40, 40),
                                            'Same', False, {'excluded': ()}, epoch=lambda: 1, target=target)
            self.assertIsNone(source.sample())
        grab.assert_not_called()


if __name__ == '__main__':
    unittest.main()
