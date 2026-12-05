"""Offline checks for the navigation HUD and tracker selection."""
import queue
import sys
import threading
import unittest
from types import SimpleNamespace
from unittest.mock import Mock, patch

from PIL import Image

import overlay
from theme import theme_for


class RouteHudTest(unittest.TestCase):
    def setUp(self):
        nav = self.nav = object.__new__(overlay.Navigator)
        nav.hidden = nav.closed = nav.interactive = False
        nav.canvas, nav.base, nav.hud = Mock(), Mock(), Mock()
        nav.displayed_target = nav.progress_error = nav.last_context = None
        nav.root = Mock()
        nav.root._root.return_value = nav.root
        nav.root._azur_theme_manager = SimpleNamespace(current=theme_for('a'))
        nav.canvas.winfo_width.return_value = 100
        nav.canvas.winfo_height.return_value = 80
        nav.position, nav.status = (200, 200), '已定位'
        nav.heading = nav.heading_expires = None
        nav.route = {'points': [dict(x=x, y=y, name=str(x)) for x, y in
                                [(100, 200), (300, 200), (210, 210)]], 'progress': ['done']}
        nav.map = Image.new('RGB', (400, 400))
        nav.cached_map = None
        nav.settings, nav.keys, nav.metrics = {}, overlay.DEFAULT_KEYS, {'hz': 0}
        nav.warning, nav.votes = '', 0
        nav.diagnostic = nav.capture_idle = None
        nav.feedback, nav.feedback_until = '', 0
        photo = patch.object(overlay.ImageTk, 'PhotoImage', side_effect=lambda image, master: image)
        self.photo_patch = photo
        photo.start()
        self.addCleanup(photo.stop)
        self.reset_session()

    def test_remaining_plan_including_crossing_with_offscreen_endpoints(self):
        self.nav._draw()
        # Both endpoints of the first segment lie outside the 100px viewport.
        paths = [call.args for call in self.nav.canvas.create_line.call_args_list]
        self.assertIn((-50, 40, 150, 40, 60, 50), paths)
        self.assertEqual(self.nav.cached_map, (150, 160, 100, 80))

    def test_route_hides_walked_segments_and_clears_at_finish(self):
        a, b, c = self.nav.route['points']
        for index, pins, line in ((0, [a, b, c], [a, b, c]),
                                  (1, [b, c], [a, b, c]),
                                  (2, [c], [b, c]), (3, [], [])):
            self.assertEqual(overlay.visible_route([a, b, c], index, 'route_following'), (pins, line))
        self.assertEqual(overlay.visible_route([a, b, c], 1, 'target_navigation'), ([b], []))
        self.assertEqual(overlay.visible_route([a], 0, 'route_following'), ([a], []))

    def test_hud_shows_only_remaining_pins_and_next_segment(self):
        nav = self.nav
        for p, x in zip(nav.route['points'], (180, 190, 220)):
            p.update(x=x, y=200)
        self.reset_session()
        nav.session.skip()
        nav._draw()
        self.assertEqual([call.args for call in nav.canvas.create_line.call_args_list],
                         [(40, 40, 70, 40), (40, 40, 70, 40), (50, 40, 70, 40)])
        pins = [call.args for call in nav.canvas.create_polygon.call_args_list if not call.kwargs.get('tags')]
        self.assertEqual(pins, [(70, 30, 80, 40, 70, 50, 60, 40)])
        nav.session.skip()
        nav.canvas.reset_mock()
        nav._draw()
        nav.canvas.create_line.assert_not_called()
        self.assertFalse(any(not call.kwargs.get('tags') for call in nav.canvas.create_polygon.call_args_list))
        self.assertIn('路线已完成', [call.kwargs.get('text') for call in nav.canvas.create_text.call_args_list])

    def test_capture_already_in_flight_before_manual_action_cannot_count_for_next_target(self):
        nav = self.nav
        self.start_tick()
        nav.target_changed_at = None
        nav.steps = [(None, 'done')]
        nav.on_progress = None
        nav.on_indexed_progress = None
        with patch.object(overlay.time, 'monotonic', return_value=10):
            nav._act('skip')
        for t, sample_start in ((0, 9), (.25, 10.25), (.5, 10.5)):
            self.track((210, 210), captured_at=t, sample_start=sample_start)
            self.assertEqual(nav.session.index, 2)
        self.track((210, 210), captured_at=.75, sample_start=10.75)
        self.assertEqual(nav.session.index, 3)

    def test_target_ray_is_clipped_and_requires_trust(self):
        nav = self.nav
        nav.route['mode'] = 'target_navigation'
        self.reset_session()
        nav._draw()
        self.assertEqual([call.args for call in nav.canvas.create_line.call_args_list], [(50, 40, 100, 40)])
        nav.canvas.reset_mock()
        nav.status = '定位中'
        nav._draw()
        nav.canvas.create_line.assert_not_called()

    def test_focus_and_crop_discontinuities_reset_partial_arrival(self):
        for status in ('已暂停 · 请切回游戏', '取景已更新 · 正在重新定位'):
            with self.subTest(status=status):
                nav = self.nav
                self.reset_session()
                self.start_tick()
                for stamp in (0, .25):
                    self.track((300, 200), captured_at=stamp)
                self.track(None, status=status, trusted=False)
                for stamp in (.5, .75):
                    self.track((300, 200), captured_at=stamp)
                    self.assertEqual(nav.session.index, 1)
                self.track((300, 200), captured_at=1)
                self.assertEqual(nav.session.index, 2)

    def test_missing_capture_may_have_left_radius(self):
        nav = self.nav
        self.start_tick()
        self.track((300, 200), captured_at=0, sequence=1)
        self.track((300, 200), captured_at=.25, sequence=2)
        for stamp, sequence in ((.75, 4), (1, 5)):
            self.track((300, 200), captured_at=stamp, sequence=sequence)
            self.assertEqual(nav.session.index, 1)
        self.track((300, 200), captured_at=1.25, sequence=6)
        self.assertEqual(nav.session.index, 2)

    def test_stale_trusted_capture_cannot_thaw_frozen_position(self):
        nav = self.nav
        self.start_tick()
        self.track((8, 9), captured_at=2)
        self.track(None, status='定位中', captured_at=2.25, trusted=False)
        self.track((300, 200), captured_at=2.25)
        self.track((300, 200), captured_at=1.5)
        self.assertEqual(nav.position, (8, 9))
        self.assertNotEqual(nav.status, '已定位')
        self.assertEqual(nav.session.index, 1)

    def test_stop_pointer_drag_moves_window_without_stopping(self):
        nav = self.nav
        nav.stop_window = Mock()
        nav.stop_window.winfo_x.return_value = 420
        nav.stop_window.winfo_y.return_value = 50
        nav.stop_button = Mock()
        nav._stop_faces = dict(normal='n', hover='h', pressed='p')
        nav._stop_state, nav._stop_armed = 'normal', False
        nav._stop_drag = None
        nav.close = Mock()
        nav._bounds = Mock()
        def mouse(x, y):
            return SimpleNamespace(x_root=x, y_root=y, x=20, y=15, state=0x100)
        self.assertEqual(nav._stop_pointer(mouse(440,65), 'press'), 'break')
        nav._stop_pointer(mouse(442,65), 'motion')
        nav.stop_window.geometry.assert_not_called()
        nav._stop_pointer(mouse(460,72), 'motion')
        nav.stop_window.geometry.assert_called_once_with('+440+57')
        self.assertEqual(nav._stop_pointer(mouse(460,72), 'release'), 'break')
        nav.close.assert_not_called()
        nav._stop_pointer(mouse(460,72), 'press')
        nav._stop_pointer(mouse(460,72), 'release')
        nav.close.assert_called_once_with()

    def test_stop_face_has_no_square_backing(self):
        from theme import theme_for
        face = overlay._stop_face(theme_for('a'), '#173659')
        self.assertEqual(face.mode, 'RGBA')
        for p in ((0,0), (0,41), (154,0), (154,41)):
            self.assertEqual(face.getpixel(p)[3], 0)
        self.assertEqual(face.getpixel((78,21)), (23,54,89,255))

    def test_native_preview_displays_while_unlocked_and_clears_on_capture_veto(self):
        nav = self.nav
        self.start_tick()
        nav.position = None
        nav.canvas.winfo_height.return_value = 240
        ctx = overlay.CaptureContext(10, (800,450), (20,20,60,60), (0,0))
        preview = overlay.MinimapPreview(2, 2, bytes((240, 32, 11))*4, ctx, 9.9)
        idx = nav.session.index
        with patch.object(overlay.time, 'monotonic', return_value=10.), patch.object(overlay, '_validate_capture'):
            nav.results.put(overlay.TrackingResult(None, '定位中', 0, 9.8, False, 9.9, 1, minimap_preview=preview))
            nav._tick()
        self.assertEqual(nav.session.index, idx)
        self.assertIsNone(nav.position)
        self.assertTrue(any(c.kwargs.get('tags') == ('hud:minimap-preview',) for c in nav.canvas.create_image.call_args_list))
        nav.canvas.reset_mock()
        with patch.object(overlay.time, 'monotonic', return_value=10.05), \
             patch.object(overlay, '_validate_capture', side_effect=ValueError('focus')):
            nav._tick()
        self.assertIsNone(nav.minimap_preview)
        self.assertFalse(any(c.kwargs.get('tags') == ('hud:minimap-preview',) for c in nav.canvas.create_image.call_args_list))

    def test_estimate_draws_without_advancing_arrival_or_replacing_trusted_anchor(self):
        nav = self.nav
        self.start_tick()
        nav.position = (5, 5)
        old_index = nav.session.index
        context = overlay.CaptureContext(10, (800,450), (20,20,60,60), (0,0))
        with patch.object(overlay.time, 'monotonic', return_value=10.), patch.object(overlay, '_validate_capture'):
            nav.results.put(overlay.TrackingResult(None, '定位中', 0, 9.8, False, 9.9, 1,
                                                    context=context, estimated_position=(250.,250.)))
            nav._tick()
        self.assertEqual(nav.position, (5,5))
        self.assertEqual(nav.session.index, old_index)
        self.assertEqual(nav.cached_map[:2], (200,210))
        self.assertIn('估计位置', nav.status)
        with patch.object(overlay.time, 'monotonic', return_value=10.5):
            nav._tick()
        self.assertIsNone(nav.estimated_display)
        self.assertEqual(nav.cached_map[:2], (-45,-35))

    def test_fixed_marker_is_independent_of_goal_or_reported_angle(self):
        nav = self.nav
        nav.route['mode'] = 'target_navigation'
        nav.settings['show_character_heading'] = True
        self.reset_session()
        self.start_tick()
        context = overlay.CaptureContext(10, (800, 450), (20, 20, 60, 60), (0, 0))
        for stamp, trusted, context_arg, rejected, want in (
                (1, True, context, False, True), (1, True, context, False, True),
                (2, True, context, False, True), (3, True, context, True, False),
                (4, False, None, False, False), (5, True, None, False, True),
                (6, True, context, False, False)):
            if stamp == 6:
                nav.settings['show_character_heading'] = 'true'
            nav.canvas.reset_mock()
            result = overlay.TrackingResult((200, 200), '已定位' if trusted else '定位中', 4,
                                            9.8, trusted, 9.9 + stamp * .001,
                                            (nav.last_sequence or 0)+1, True, context_arg, stamp*.4)
            with patch.object(overlay.time, 'monotonic', return_value=10.), \
                 patch.object(overlay, '_validate_capture', side_effect=ValueError('focus') if rejected else None):
                nav.results.put(result)
                nav._tick()
            triangles = [p.args for p in nav.canvas.create_polygon.call_args_list if len(p.args) == 6]
            if want:
                self.assertEqual(triangles, [(50., 30., 44., 46., 56., 46.)])
                self.assertIn((50, 40, 100, 40), [p.args for p in nav.canvas.create_line.call_args_list])
            else:
                self.assertEqual(triangles, [])
                self.assertEqual(nav.canvas.create_oval.call_args.args, (44, 34, 56, 46))

    def test_fixed_marker_does_not_depend_on_angle_expiry(self):
        nav = self.nav
        self.start_tick()
        nav.settings['show_character_heading'] = True
        context = overlay.CaptureContext(10, (800, 450), (20, 20, 60, 60), (0, 0))
        validate = patch.object(overlay, '_validate_capture')
        validate.start()
        self.addCleanup(validate.stop)
        nav.results.put(overlay.TrackingResult((200, 200), '已定位', 4, 10., True, 10.05, 1, True, context, 0.))
        with patch.object(overlay.time, 'monotonic', return_value=10.1):
            nav._tick()
        self.assertTrue(any(len(p.args) == 6 for p in nav.canvas.create_polygon.call_args_list))
        nav.canvas.reset_mock()
        with patch.object(overlay.time, 'monotonic', return_value=12.):
            nav._tick()
        self.assertTrue(any(len(p.args) == 6 for p in nav.canvas.create_polygon.call_args_list))

    def test_fixed_marker_does_not_use_stale_angle_when_context_changes(self):
        nav = self.nav
        self.start_tick()
        context = overlay.CaptureContext(10, (800, 450), (20, 20, 60, 60), (0, 0))
        nav.settings['show_character_heading'] = True
        now = overlay.time.monotonic()
        nav.results.put(overlay.TrackingResult((200, 200), '已定位', 4, now, True, now, 1, True, context, 0.))
        with patch.object(overlay, '_validate_capture'):
            nav._tick()
        self.assertTrue(any(len(p.args) == 6 for p in nav.canvas.create_polygon.call_args_list))
        nav.canvas.reset_mock()
        nav.actions.put(('error', 'unrelated warning'))
        with patch.object(overlay, '_validate_capture', side_effect=ValueError('focus')):
            nav._tick()
        self.assertIsNone(nav.heading)
        self.assertEqual([p.args for p in nav.canvas.create_polygon.call_args_list if len(p.args) == 6],
                         [(50, 30, 44, 46, 56, 46)])

    def reset_session(self):
        from navigation_session import NavigationSession
        nav = self.nav
        nav.session = NavigationSession(nav.route['points'], nav.route.get('mode', 'route_following'),
                                        18, len(nav.route['progress']))

    def start_tick(self):
        nav = self.nav
        nav.actions, nav.results = queue.Queue(), queue.Queue()
        nav._bounds = lambda: None
        nav.shared = {'excluded': (), 'capture_target': None}
        nav.last_sequence = nav.last_context = nav.target_changed_at = None
        nav.last_focus_epoch = nav.last_window_stamp = None
        nav.steps = [(None, action) for action in nav.route['progress']]
        nav.viewer = None
        nav.hud = Mock()
        nav.timings = []

    def track(self, pos, *, status='已定位', captured_at=None, trusted=True, sample_start=None, sequence=None):
        if sequence is None:
            sequence = (self.nav.last_sequence or 0)+1
        self.nav.results.put(overlay.TrackingResult(pos, status, 4, sample_start, trusted, captured_at, sequence))
        self.nav._tick()

    def test_first_fix_and_freeze(self):
        nav = self.nav
        nav.route['mode'] = 'target_navigation'
        self.reset_session()
        nav.position, nav.status = None, '定位中'
        nav._draw()
        self.assertEqual(nav.canvas.create_oval.call_count, 1)  # target only
        self.start_tick()
        self.track((8, 9), captured_at=0)
        self.assertEqual(nav.cached_map, (-42, -31, 100, 80))
        self.track(None, status='定位中', captured_at=.25, trusted=False)
        self.assertEqual(nav.position, (8, 9))
        self.assertEqual(nav.cached_map, (-42, -31, 100, 80))
        self.assertEqual(nav.canvas.create_oval.call_args.args, (44, 34, 56, 46))

    @unittest.skipUnless(overlay.WINDOWS, 'Windows layered window attributes')
    def test_default_window_opacity_and_stacking(self):
        self.photo_patch.stop()
        root = overlay.tk.Tk()
        self.addCleanup(root.destroy)
        root.update()
        # No global hotkeys or game capture are needed to inspect the real windows.
        with patch.object(overlay, '_keys_worker'), patch.object(overlay, '_tracking_worker'):
            nav = overlay.Navigator(root, self.nav.route, self.nav.map, None, None, lambda: None, {'video': 'fixture'})
            self.addCleanup(nav.close)
            root.update()
            self.assertAlmostEqual(nav.background.attributes('-alpha'), .66, places=2)
            for win in (nav.background, nav.hud):
                self.assertTrue(int(win.attributes('-topmost')))

    def test_worker_publishes_source_clock_and_never_trusts_frozen_result(self):
        rgb = overlay.np.zeros((40, 40, 3), dtype='uint8')
        for area, weights in ((None, ''), ({'id': 'area-x'}, ''), ({'id': 'area-x'}, 'fixture')):
            with self.subTest(area=area, weights=weights):
                source = Mock()
                source.read.side_effect = [(rgb, 0), (rgb, .25), ValueError('取景已更新'), (rgb, .75)]
                stop = Mock()
                stop.is_set.side_effect = lambda: stop.wait.call_count >= 4
                tracker = Mock()
                tracker.update.side_effect = [((8, 9), True, 4), ((8, 9), False, 1), ((8, 9), False, 0), ((9, 10), True, 5)]
                results = queue.Queue(maxsize=1)
                published = []
                stop.wait.side_effect = lambda _: published.append(results.get_nowait())
                modules = {'vision': SimpleNamespace(Tracker=lambda: tracker, ROI=(0, 0, 40, 40)),
                           'susu_tracker': SimpleNamespace(tracker_for=lambda area, **kw: tracker)}
                with patch.dict(sys.modules, modules), patch.object(overlay, 'ReplaySource', return_value=source), \
                     patch.dict(overlay.os.environ, AZUR_LOFTR_WEIGHTS=weights):
                    overlay._tracking_worker({'susu_area': area, 'video': 'fixture'}, {'excluded': ()}, stop, results, (50, 50))
                self.assertEqual([(r.position, r.trusted, r.captured_at, r.sequence) for r in published],
                                 [((8, 9), True, 0, 1), (None, False, .25, 2),
                                  (None, False, None, 3), ((9, 10), True, .75, 4)])

                self.assertEqual(published[1].diagnostic.stage, 'duplicate')
                self.assertIsNotNone(published[1].diagnostic.update_ms)

    def test_worker_passes_optional_native_color_mask_and_unmodified_pixels(self):
        plain = overlay.np.full((180, 180, 3), (63, 75, 69), dtype='uint8')
        marked = plain.copy()
        marked[46:49, 42:45] = (255, 255, 255)
        before = marked.copy()
        context = overlay.CaptureContext(1, (1920, 1080), (65, 53, 245, 233), (10, 20))
        source = Mock(capture_context=context)
        source.read.side_effect = [(plain, 0), (marked, .25)]
        stop = Mock()
        stop.is_set.side_effect = lambda: stop.wait.call_count >= 2
        tracker = Mock()
        tracker.update.return_value = (90, 90), True, 8
        modules = {'vision': SimpleNamespace(Tracker=lambda: tracker, ROI=(55, 33, 180, 180))}
        # Stale environment settings must no longer select the old masking mode.
        with patch.dict(overlay.os.environ, AZUR_MINIMAP_MASK='template', AZUR_MINIMAP_SYMBOLS=''), \
             patch.dict(sys.modules, modules), patch.object(overlay, 'LiveSource', return_value=source), \
             patch.object(overlay, '_validate_capture'):
            overlay._tracking_worker({}, {'excluded': (), 'capture_target': None},
                                     stop, queue.Queue(1), (180, 180), target=Mock())
        no_match, match = tracker.update.call_args_list
        self.assertEqual(set(no_match.kwargs), {'validate'})
        overlay.np.testing.assert_array_equal(match.args[0], before)
        keep = match.kwargs.get('terrain_mask')
        self.assertIsNotNone(keep)
        self.assertEqual((keep[46, 42], keep[90, 90]), (0, 255))
        self.assertTrue(match.kwargs['allow_raw_fallback'])

    def test_color_mask_requires_native_live_layout(self):
        rgb = overlay.np.full((180, 180, 3), (63, 75, 69), dtype='uint8')
        rgb[46:49, 42:45] = (255, 255, 255)
        native = overlay.CaptureContext(1, (1920, 1080), (55, 33, 235, 213), (0, 0))
        shifted = overlay.CaptureContext(1, (1920, 1080), (61, 35, 241, 215), (0, 0))
        resized = overlay.CaptureContext(1, (1280, 720), native.box, (0, 0))
        tracker = Mock()
        tracker.update.return_value = (90, 90), True, 8
        modules = {'vision': SimpleNamespace(Tracker=lambda: tracker, ROI=(55, 33, 180, 180))}
        for settings, context in (({'roi': [61, 35, 180, 180]}, shifted), ({'video': 'fixture'}, native),
                                  ({}, shifted), ({}, resized), ({}, None)):
            with self.subTest(settings=settings, context=context), patch.dict(sys.modules, modules), \
                 patch.object(overlay, 'LiveSource') as live, patch.object(overlay, 'ReplaySource') as replay, \
                 patch.object(overlay, '_validate_capture'):
                source = Mock(capture_context=context)
                source.read.return_value = rgb, 0
                live.return_value = replay.return_value = source
                stop = Mock()
                stop.is_set.side_effect = lambda: stop.wait.call_count >= 1
                tracker.reset_mock()
                overlay._tracking_worker(settings, {'excluded': ()}, stop, queue.Queue(1), (180, 180))
                tracker.update.assert_called_once()
                self.assertNotIn('terrain_mask', tracker.update.call_args.kwargs)
                self.assertNotIn('allow_raw_fallback', tracker.update.call_args.kwargs)

    def test_replay_excludes_duplicate_pixels_and_passes_per_frame_mask(self):
        self.start_tick()
        frames = [overlay.np.full((40, 40, 3), n, dtype='uint8') for n in (1, 1, 1, 2, 3, 4)]
        masks = [overlay.np.full((40, 40), n, dtype='uint8') for n in (1, 2, 3, 4, 5, 6)]
        source = Mock()
        source.read.side_effect = zip(frames, (0, .25, .5, .75, 1, 1.25))
        stop = Mock()
        stop.is_set.side_effect = lambda: stop.wait.call_count >= 6
        indexes, received = [], []
        def update(_rgb, _time, *, terrain_mask=None):
            received.append(terrain_mask)
            return (300, 200), True, 4
        def consume(_):
            self.nav._tick()
            indexes.append(self.nav.session.index)
        stop.wait.side_effect = consume
        modules = {'vision': SimpleNamespace(Tracker=lambda: SimpleNamespace(update=update), ROI=(0, 0, 40, 40))}
        with patch.dict(sys.modules, modules), patch.object(overlay, 'ReplaySource', return_value=source):
            overlay._tracking_worker({'video': 'fixture'}, {'excluded': ()}, stop, self.nav.results, (400, 400),
                                     terrain_mask_for=Mock(side_effect=masks))
        self.assertEqual(indexes, [1, 1, 1, 1, 1, 2])
        self.assertTrue(all(a is b for a, b in zip(received, masks)))
        self.assertEqual(len(received), 6)

    def test_live_duplicate_pixels_cannot_confirm_arrival_but_changed_pixels_at_same_position_can(self):
        self.start_tick()
        frames = [overlay.np.full((40, 40, 3), n, dtype='uint8') for n in (1, 1, 1, 2, 3, 4)]
        source = Mock(capture_context=None)
        source.read.side_effect = zip(frames, (0, .25, .5, .75, 1, 1.25))
        stop = Mock()
        stop.is_set.side_effect = lambda: stop.wait.call_count >= 6
        tracker = Mock()
        tracker.update.return_value = (300, 200), True, 4
        indexes = []
        def consume(_):
            self.nav._tick()
            indexes.append(self.nav.session.index)
        stop.wait.side_effect = consume
        modules = {'vision': SimpleNamespace(Tracker=lambda: tracker, ROI=(0, 0, 40, 40))}
        with patch.dict(sys.modules, modules), patch.object(overlay, 'LiveSource', return_value=source):
            overlay._tracking_worker({}, {'excluded': (), 'capture_target': None},
                                     stop, self.nav.results, (400, 400), target=Mock())
        self.assertEqual(indexes, [1, 1, 1, 1, 1, 2])

    @unittest.skipUnless(overlay.WINDOWS, 'Windows capture')
    def test_hud_revalidates_live_context_after_publish_before_consuming(self):
        self.start_tick()
        self.track((300, 200), captured_at=0)
        self.track((300, 200), captured_at=.25)
        self.nav.canvas.reset_mock()
        context = overlay.CaptureContext(10, (800, 450), (20, 20, 60, 60), (0, 0))
        result = overlay.TrackingResult((302, 200), '已定位', 4, None, True, .5, 3, context=context)
        with patch.object(overlay, 'foreground', return_value=11):
            self.nav.results.put(result)
            self.nav._tick()
        self.assertEqual(self.nav.position, (300, 200))
        self.assertEqual(self.nav.session.index, 1)
        self.assertNotEqual(self.nav.status, '已定位')
        self.assertNotIn('#fff1c2', [c.kwargs['fill'] for c in self.nav.canvas.create_line.call_args_list])
        for t in (.75, 1):
            self.track((300, 200), captured_at=t)
            self.assertEqual(self.nav.session.index, 1)
        self.track((300, 200), captured_at=1.25)
        self.assertEqual(self.nav.session.index, 2)

    def test_new_valid_crop_context_starts_a_new_arrival_streak(self):
        self.start_tick()
        first = overlay.CaptureContext(10, (800, 450), (20, 20, 60, 60), (0, 0))
        moved = overlay.CaptureContext(10, (800, 450), (30, 20, 70, 60), (10, 0))
        with patch.object(overlay, '_validate_capture'):
            for sequence, (t, context) in enumerate(((0, first), (.25, first), (.5, moved), (.75, moved), (1, moved)), 1):
                self.nav.results.put(overlay.TrackingResult((300, 200), '已定位', 4, None, True, t, sequence, context=context))
                self.nav._tick()
                self.assertEqual(self.nav.session.index, 1 if t < 1 else 2)

    @unittest.skipUnless(overlay.WINDOWS, 'Windows capture')
    def test_window_background_can_draw_but_requires_a_new_foreground_streak(self):
        self.start_tick()
        nav = self.nav
        context = overlay.CaptureContext(10, (800, 450), (20, 20, 60, 60), (0, 0), 'window')
        clock, fg = [10.], [10]
        focus = nav.shared['capture_focus'] = overlay.CaptureFocus()
        with patch.object(overlay.time, 'monotonic', side_effect=lambda: clock[0]), \
             patch.object(overlay, 'foreground', side_effect=lambda: fg[0]), \
             patch.object(overlay, '_client_geometry', return_value=(context.size, context.origin)):
            def sample(t, position=(300, 200), *, captured_in_foreground=True):
                clock[0] = t
                epoch = focus.observe(10) if captured_in_foreground else None
                nav.results.put(overlay.TrackingResult(position, '已定位', 4, t, True, t,
                                                        (nav.last_sequence or 0)+1, context=context,
                                                        arrival_epoch=epoch))
                nav._tick()

            sample(10.)
            sample(10.25)
            fg[0] = 11
            nav._tick()  # focus transition observed even without a result
            fg[0] = 10
            sample(10.5)
            self.assertEqual(nav.session.index, 1)
            fg[0] = 11
            sample(10.75, (304, 201), captured_in_foreground=False)
            self.assertEqual(nav.position, (304, 201))
            self.assertEqual(nav.status, '已定位')
            nav._tick()
            fg[0] = 10
            sample(11., captured_in_foreground=False)  # captured before return to foreground
            self.assertEqual(nav.session.index, 1)
            for t in (11.25, 11.5):
                sample(t)
                self.assertEqual(nav.session.index, 1)
            sample(11.75)
            self.assertEqual(nav.session.index, 2)
            clock[0] = 14.
            nav._tick()
            self.assertNotEqual(nav.status, '已定位')
            self.assertEqual(nav.position, (300, 200))  # only a frozen map center

    @unittest.skipUnless(overlay.WINDOWS, 'Windows capture')
    def test_queued_window_frame_before_manual_action_cannot_count_for_new_target(self):
        self.start_tick()
        nav = self.nav
        nav.target_changed_at = 10.1
        context = overlay.CaptureContext(10, (800, 450), (20, 20, 60, 60), (0, 0), 'window')
        focus = nav.shared['capture_focus'] = overlay.CaptureFocus()
        with patch.object(overlay, 'foreground', return_value=10), \
             patch.object(overlay, '_client_geometry', return_value=(context.size, context.origin)):
            for sequence, t in enumerate((10., 10.25, 10.5, 10.75), 1):
                with patch.object(overlay.time, 'monotonic', return_value=t + .15):
                    nav.results.put(overlay.TrackingResult((300, 200), '已定位', 4, t + .15, True, t,
                                                            sequence, context=context, arrival_epoch=focus.observe(10)))
                    nav._tick()
                self.assertEqual(nav.session.index, 1 if sequence < 4 else 2)

    @unittest.skipUnless(overlay.WINDOWS, 'Windows capture')
    def test_pre_focus_native_frame_cannot_vote_even_with_a_fresh_callback(self):
        focus = overlay.CaptureFocus()
        with patch.object(overlay, 'foreground', return_value=10), \
             patch.object(overlay.time, 'perf_counter_ns', return_value=5000):
            self.assertIsNone(focus.observe(10, 49))
            self.assertIsNotNone(focus.observe(10, 51))

    @unittest.skipUnless(overlay.WINDOWS, 'Windows capture')
    def test_hud_rejects_dwm_only_change_after_publication(self):
        import window_capture as wgc
        self.start_tick()
        nav = self.nav
        geometry = ((800, 450), (100, 200), (99, 169, 901, 651))
        generation = wgc.WindowGeneration(10, geometry)
        context = overlay.CaptureContext(10, geometry[0], (105, 205, 145, 245), geometry[1],
                                         'window', generation)
        with patch.object(overlay.time, 'monotonic', return_value=10.), \
             patch.object(wgc, '_physical_geometry', return_value=(*geometry[:2], (98, 169, 901, 651))):
            nav.results.put(overlay.TrackingResult((300, 200), '已定位', 4, 9.9, True, 9.9, 1, context=context))
            nav._tick()
        self.assertTrue(generation.is_set())
        self.assertEqual(nav.position, (200, 200))
        self.assertNotEqual(nav.status, '已定位')

    def test_stop_during_inflight_window_match_prevents_result_publication(self):
        stop, results = threading.Event(), queue.Queue(1)
        context = overlay.CaptureContext(10, (800, 450), (20, 20, 60, 60), (0, 0), 'window')
        source = Mock(capture_context=context, arrival_epoch=None)
        source.read.return_value = overlay.np.ones((40, 40, 3), dtype='uint8'), 10.
        tracker = Mock()
        def update(*args, **kwargs):
            stop.set()
            return (8, 9), True, 4
        tracker.update.side_effect = update
        with patch.dict(sys.modules, vision=SimpleNamespace(Tracker=lambda: tracker, ROI=(0, 0, 40, 40))), \
             patch.object(overlay, 'ReplaySource', return_value=source), patch.object(overlay, '_validate_capture'), \
             patch.object(overlay.time, 'monotonic', return_value=10.1):
            overlay._tracking_worker({'video': 'fixture'}, {'excluded': (), 'capture_target': None},
                                     stop, results, (100, 100), target=None)
        tracker.update.assert_called_once()
        source.close.assert_called_once_with()
        self.assertTrue(results.empty())

    def test_hud_reports_idle_capture_without_removing_a_still_fresh_fix(self):
        self.start_tick()
        nav = self.nav
        nav.shared['capture_idle'] = SimpleNamespace(stage='no_frame', capture_ms=12., update_ms=None)
        nav._tick()
        self.assertEqual(nav.status, '已定位')
        self.assertEqual(nav.position, (200, 200))
        self.assertTrue(any('无新帧' in call.kwargs.get('text', '')
                            for call in nav.canvas.create_text.call_args_list))

    def test_hud_distinguishes_search_outcomes_and_labels_both_timers(self):
        self.start_tick()
        nav = self.nav
        for sequence, (stage, label) in enumerate((('indexing', '建索引'), ('searching', '搜索中'),
                                                   ('waiting', '等待搜索'), ('no_candidate', '无候选'),
                                                   ('search_failed', '搜索失败'), ('expired', '候选过期'),
                                                   ('rejected', '复核失败'), ('duplicate', '重复画面')), 1):
            with self.subTest(stage=stage):
                nav.canvas.reset_mock()
                result = overlay.TrackingResult(None, '定位中', 0, None, False, sequence*.25, sequence)
                diagnostic_type = getattr(overlay, 'TrackingDiagnostic', None)
                self.assertIsNotNone(diagnostic_type)
                nav.results.put(result._replace(diagnostic=diagnostic_type(stage, 3., 8.)))
                nav._tick()
                hud_lines = {call.kwargs.get('tags'): call.kwargs['text']
                             for call in nav.canvas.create_text.call_args_list}
                self.assertEqual(hud_lines[('hud:status',)], '定位中')
                details = hud_lines[('hud:diagnostic',)]
                self.assertTrue(details.startswith(label))
                self.assertIn('取景 3ms · 定位 8ms', details)
                self.assertEqual(nav.session.index, 1)

    def test_worker_separates_capture_update_and_missing_window_frame(self):
        source, stop, results = Mock(), Mock(), queue.Queue(maxsize=1)
        shared, samples = {'excluded': (), 'capture_target': None}, []
        context = overlay.CaptureContext(10, (800, 450), (0, 0, 40, 40), (0, 0), 'window')
        source.capture_context = context
        source.arrival_epoch = 17
        tracker = Mock()
        frame = overlay.np.ones((40, 40, 3), dtype='uint8')
        clock = [10.]

        def read(_):
            clock[0] += .02
            if samples:
                raise overlay.NoNewWindowFrame('empty')
            return frame, 10.

        def update(*args, **kwargs):
            clock[0] += .035
            return (8, 9), True, 4

        source.read.side_effect = read
        tracker.update.side_effect = update
        stop.is_set.side_effect = lambda: len(samples) >= 2
        stop.wait.side_effect = lambda _: samples.append((
            results.get_nowait() if not results.empty() else None, shared.get('capture_idle')))
        with patch.dict(sys.modules, vision=SimpleNamespace(Tracker=lambda: tracker, ROI=(0, 0, 40, 40))), \
             patch.object(overlay, 'LiveSource', return_value=source), patch.object(overlay, '_validate_capture'), \
             patch.object(overlay.time, 'monotonic', side_effect=lambda: clock[0]):
            overlay._tracking_worker({}, shared, stop, results, (100, 100), target=None)
        (first, not_idle), (second, idle) = samples
        self.assertIsNone(not_idle)
        self.assertEqual((first.trusted, first.arrival_epoch, first.captured_at), (True, 17, 10.))
        self.assertEqual(getattr(getattr(first, 'diagnostic', None), 'stage', None), 'locked')
        self.assertAlmostEqual(first.diagnostic.capture_ms, 20.)
        self.assertAlmostEqual(first.diagnostic.update_ms, 35.)
        self.assertIsNone(second)  # a short capture poll must not replace a result or vote on arrival
        self.assertEqual(idle.stage, 'no_frame')
        self.assertAlmostEqual(idle.capture_ms, 20.)
        self.assertIsNone(idle.update_ms)
        tracker.reset_tracking.assert_not_called()
        tracker.update.assert_called_once()

    def test_worker_resets_before_matching_on_new_backend_and_invalid_sample(self):
        rgb = overlay.np.full((40, 40, 3), 7, dtype='uint8')
        screen = overlay.CaptureContext(10, (800, 450), (20, 20, 60, 60), (0, 0))
        events, published = [], []
        source, stop = Mock(), Mock()
        class Tracker:
            def reset_tracking(self):
                events.append('reset')

            def update(self, frame, t, *, validate=None):
                events.append(t)
                return (8, 9), True, 4

        def read(_):
            t, context = next(frames)
            if context is None:
                raise ValueError('no new frame')
            source.capture_context = context
            return rgb, t

        frames = iter([(10., screen), (10.25, screen),
                       (10.5, screen._replace(backend='window', generation=object())),
                       (10.75, None), (11., screen._replace(backend='window', generation=object()))])
        source.read.side_effect = read
        source.arrival_epoch = None
        stop.is_set.side_effect = lambda: stop.wait.call_count >= 5
        results = queue.Queue(1)
        stop.wait.side_effect = lambda _: published.append(results.get_nowait())
        with patch.dict(sys.modules, vision=SimpleNamespace(Tracker=Tracker, ROI=(0, 0, 40, 40))), \
             patch.object(overlay, 'LiveSource', return_value=source), patch.object(overlay, '_validate_capture'), \
             patch.object(overlay.time, 'monotonic', return_value=11.):
            overlay._tracking_worker({}, {'excluded': (), 'capture_target': None},
                                     stop, results, (400, 400), target=Mock())
        self.assertEqual(events, [10., 10.25, 'reset', 10.5, 'reset', 11.])
        self.assertEqual([r.independent for r in published if r.trusted], [True, False, True, True])
        self.assertEqual([r.diagnostic.stage for r in published if r.trusted],
                         ['locked', 'duplicate', 'locked', 'locked'])

    def test_hotkey_enqueued_between_drain_and_redraw_is_not_applied_to_the_next_target(self):
        self.start_tick()
        nav = self.nav
        nav.on_indexed_progress = None
        nav.on_progress = None
        nav._draw()
        self.track((300, 200), captured_at=0)
        self.track((300, 200), captured_at=.25)
        original_draw = nav._draw
        def draw_after_auto():
            nav._queue_action('done')  # key worker sees the old displayed target
            original_draw()
        with patch.object(nav, '_draw', side_effect=draw_after_auto):
            self.track((300, 200), captured_at=.5)
        nav._tick()
        self.assertEqual(nav.session.index, 2)
        nav._queue_action('done')  # key now refers to the newly displayed target
        nav._tick()
        self.assertEqual(nav.session.index, 3)

    def test_worker_selects_area_or_default_tracker(self):
        for area in ({'id': 'area-x'}, {}, None):
            with self.subTest(area=area):
                default, regional = Mock(), Mock()
                stop = threading.Event()
                stop.set()
                modules = {'vision': SimpleNamespace(Tracker=default, ROI=(0, 0, 20, 20)),
                           'susu_tracker': SimpleNamespace(tracker_for=regional)}
                with patch.dict(sys.modules, modules), patch.object(overlay, 'ReplaySource'):
                    results = queue.Queue()
                    overlay._tracking_worker({'susu_area': area, 'video': 'fixture'}, {}, stop, results, (50, 50))
                self.assertTrue(results.empty())
                if area:
                    regional.assert_called_once_with(area)
                    default.assert_not_called()
                else:
                    default.assert_called_once_with()
                    regional.assert_not_called()
