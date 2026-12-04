"""Offline checks for the navigation HUD and tracker selection."""
import queue
import sys
import threading
import unittest
from types import SimpleNamespace
from unittest.mock import Mock, patch

from PIL import Image

import minimap_symbols
import overlay


class RouteHudTest(unittest.TestCase):
    def setUp(self):
        nav = self.nav = object.__new__(overlay.Navigator)
        nav.hidden = nav.closed = nav.interactive = False
        nav.canvas, nav.base, nav.hud = Mock(), Mock(), Mock()
        nav.displayed_target = nav.progress_error = None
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
        self.assertEqual(nav.canvas.create_polygon.call_args.args, (70, 30, 80, 40, 70, 50, 60, 40))
        self.assertEqual(nav.canvas.create_polygon.call_count, 1)
        nav.session.skip()
        nav.canvas.reset_mock()
        nav._draw()
        nav.canvas.create_line.assert_not_called()
        nav.canvas.create_polygon.assert_not_called()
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

    def test_heading_triangle_is_independent_of_goal_and_cleared_on_untrusted_or_stale_capture(self):
        nav = self.nav
        nav.route['mode'] = 'target_navigation'
        nav.settings['show_character_heading'] = True
        self.reset_session()
        self.start_tick()
        context = overlay.CaptureContext(10, (800, 450), (20, 20, 60, 60), (0, 0))
        for stamp, trusted, context_arg, rejected, want in (
                (1, True, context, False, True), (1, True, context, False, False),
                (2, True, context, False, True), (3, True, context, True, False),
                (4, False, None, False, False), (5, True, None, False, False),
                (6, True, context, False, False)):
            if stamp == 6:
                nav.settings['show_character_heading'] = 'true'
            nav.canvas.reset_mock()
            result = overlay.TrackingResult((200, 200), '已定位' if trusted else '定位中', 4,
                                            9.8, trusted, 9.9 + stamp * .001,
                                            (nav.last_sequence or 0)+1, True, context_arg, 0.)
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

    def test_heading_expires_while_waiting_for_next_capture(self):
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
        self.assertFalse(any(len(p.args) == 6 for p in nav.canvas.create_polygon.call_args_list))
        self.assertEqual(nav.canvas.create_oval.call_args.args, (44, 34, 56, 46))

    def test_heading_clears_if_live_context_is_lost_before_next_result(self):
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
        self.assertFalse(any(len(p.args) == 6 for p in nav.canvas.create_polygon.call_args_list))
        self.assertEqual(nav.canvas.create_oval.call_args.args, (44, 34, 56, 46))

    def reset_session(self):
        from navigation_session import NavigationSession
        nav = self.nav
        nav.session = NavigationSession(nav.route['points'], nav.route.get('mode', 'route_following'),
                                        18, len(nav.route['progress']))

    def start_tick(self):
        nav = self.nav
        nav.root, nav.actions, nav.results = Mock(), queue.Queue(), queue.Queue()
        nav._bounds = lambda: None
        nav.shared = {'excluded': ()}
        nav.last_sequence = nav.last_context = nav.target_changed_at = None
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
            nav = overlay.Navigator(root, self.nav.route, self.nav.map, None, None, lambda: None, {})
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
                stop.is_set.side_effect = [False]*4 + [True]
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

    def test_worker_passes_builtin_mask_and_unmodified_pixels_to_tracking(self):
        from tests.test_minimap_symbols import MinigameSymbolsTest
        from PIL import Image
        bg = Image.new('RGB', (180, 180), (63, 75, 69))
        marked = bg.copy()
        with Image.open(MinigameSymbolsTest.assets / 'mapnode_wumi.webp') as icon:
            icon = icon.convert('RGBA')
            marked.paste(icon, (42, 46), icon)
        frames = [overlay.np.array(f) for f in (bg, marked, marked)]
        local = Mock()
        context = overlay.CaptureContext(1, (1920, 1080), (65, 53, 245, 233), (10, 20))
        source = Mock(capture_context=context)
        source.read.side_effect = zip(frames, (0, .25, .5))
        stop = Mock()
        stop.is_set.side_effect = [False]*3 + [True]
        tracker = Mock()
        tracker.update.return_value = (90, 90), True, 8
        modules = {'vision': SimpleNamespace(Tracker=lambda: tracker, ROI=(55, 33, 180, 180))}
        symbols = minimap_symbols
        with patch.dict(overlay.os.environ, AZUR_MINIMAP_MASK='template'), \
             patch.dict(sys.modules, modules), patch.object(overlay, 'LiveSource', return_value=source), \
             patch.object(overlay, '_validate_capture'), \
             patch.object(symbols, 'load_calibration', side_effect=[symbols.MinimapCalibration(),
                          symbols.MinimapCalibration(icons=(local,))]):
            overlay._tracking_worker({}, {'excluded': ()}, stop, queue.Queue(1), (180, 180))
            self.assertEqual(len(tracker.update.call_args_list), 3)
            self.assertEqual(set(tracker.update.call_args_list[0].kwargs), {'validate'})
            for call in tracker.update.call_args_list[1:]:
                self.assertTrue(overlay.np.array_equal(call.args[0], overlay.np.array(marked)))
                self.assertEqual(call.kwargs['terrain_mask'][46, 42], 0)
                self.assertTrue(call.kwargs['allow_raw_fallback'])
            tracker.reset_mock()
            stop.is_set.side_effect = [False, True]
            source.read.side_effect = iter([(frames[1], 0)])
            local_mask = overlay.np.full((180, 180), 255, dtype='uint8')
            local_mask[114:120, 118:128] = 0
            with patch.object(symbols, 'terrain_mask', return_value=local_mask):
                overlay._tracking_worker({}, {'excluded': ()}, stop, queue.Queue(1), (180, 180))
            keep = tracker.update.call_args.kwargs['terrain_mask']
            self.assertEqual((keep[46, 42], keep[116, 120]), (0, 0))

    def test_builtin_masks_require_default_native_layout_but_local_masks_do_not(self):
        from tests.test_minimap_symbols import MinigameSymbolsTest
        bg = Image.new('RGB', (180, 180), (63, 75, 69))
        with Image.open(MinigameSymbolsTest.assets / 'mapnode_wumi.webp') as asset:
            icon = asset.convert('RGBA')
        bg.paste(icon, (42, 46), icon)
        rgb = overlay.np.array(bg)
        source = Mock(capture_context=overlay.CaptureContext(1, (1920, 1080), (61, 35, 241, 215), (0, 0)))
        tracker = Mock()
        tracker.update.return_value = (90, 90), True, 8
        modules = {'vision': SimpleNamespace(Tracker=lambda: tracker, ROI=(55, 33, 180, 180))}
        local = overlay.np.full((180, 180), 255, dtype='uint8')
        local[114:120, 118:128] = 0
        for settings in ({'roi': [61, 35, 180, 180]}, {'video': 'fixture'}, {}):
            with self.subTest(settings=settings), patch.dict(sys.modules, modules), \
                 patch.object(overlay, 'LiveSource', return_value=source), \
                 patch.object(overlay, 'ReplaySource', return_value=source), \
                 patch.object(overlay, '_validate_capture'), \
                 patch.object(minimap_symbols, 'load_calibration', return_value=minimap_symbols.MinimapCalibration(icons=(object(),))), \
                 patch.object(minimap_symbols, 'terrain_mask', return_value=local):
                source.read.return_value = rgb, 0
                stop = Mock()
                stop.is_set.side_effect = [False, True]
                overlay._tracking_worker(settings, {'excluded': ()}, stop, queue.Queue(1), (180, 180))
                overlay.np.testing.assert_array_equal(tracker.update.call_args.kwargs['terrain_mask'], local)

    def test_replay_excludes_duplicate_pixels_and_passes_per_frame_mask(self):
        self.start_tick()
        frames = [overlay.np.full((40, 40, 3), n, dtype='uint8') for n in (1, 1, 1, 2, 3, 4)]
        masks = [overlay.np.full((40, 40), n, dtype='uint8') for n in (1, 2, 3, 4, 5, 6)]
        source = Mock()
        source.read.side_effect = zip(frames, (0, .25, .5, .75, 1, 1.25))
        stop = Mock()
        stop.is_set.side_effect = [False]*6 + [True]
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
        stop.is_set.side_effect = [False]*6 + [True]
        tracker = Mock()
        tracker.update.return_value = (300, 200), True, 4
        indexes = []
        def consume(_):
            self.nav._tick()
            indexes.append(self.nav.session.index)
        stop.wait.side_effect = consume
        modules = {'vision': SimpleNamespace(Tracker=lambda: tracker, ROI=(0, 0, 40, 40))}
        with patch.dict(sys.modules, modules), patch.object(overlay, 'LiveSource', return_value=source):
            overlay._tracking_worker({}, {'excluded': ()}, stop, self.nav.results, (400, 400))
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
