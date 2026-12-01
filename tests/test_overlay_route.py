"""Offline checks for the navigation HUD and tracker selection."""
import queue
import sys
import threading
import unittest
from types import SimpleNamespace
from unittest.mock import Mock, patch

from PIL import Image

import overlay


class RouteHudTest(unittest.TestCase):
    def setUp(self):
        nav = self.nav = object.__new__(overlay.Navigator)
        nav.hidden = nav.closed = nav.interactive = False
        nav.canvas, nav.base = Mock(), Mock()
        nav.canvas.winfo_width.return_value = 100
        nav.canvas.winfo_height.return_value = 80
        nav.position, nav.status = (200, 200), '已定位'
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

    def test_entire_plan_including_crossing_with_offscreen_endpoints(self):
        self.nav._draw()
        # Both endpoints of the first segment lie outside the 100px viewport.
        paths = [call.args for call in self.nav.canvas.create_line.call_args_list]
        self.assertIn((-50, 40, 150, 40, 60, 50), paths)
        self.assertEqual(self.nav.cached_map, (150, 160, 100, 80))

    def test_first_fix_and_freeze(self):
        nav = self.nav
        nav.position, nav.status = None, '定位中'
        nav._draw()
        self.assertEqual(nav.canvas.create_oval.call_count, 1)  # target only
        nav.root, nav.actions, nav.results = Mock(), queue.Queue(), queue.Queue()
        nav._bounds = lambda: None
        nav.results.put(((8, 9), '已定位', 4, None))
        nav._tick()
        self.assertEqual(nav.cached_map, (-42, -31, 100, 80))
        nav.results.put((None, '定位中', 0, None))
        nav._tick()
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
