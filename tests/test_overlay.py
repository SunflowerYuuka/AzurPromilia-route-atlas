"""Real recording / Tk integration tests for the navigation surface."""
import os
from pathlib import Path
import time
import tkinter as tk
import unittest

from PIL import Image

from overlay import DEFAULT_KEYS, Navigator, ReplaySource, parse_key
from vision import ROI

BASE = Path(__file__).resolve().parents[1]
VIDEO = Path(os.environ.get('AZUR_TEST_VIDEO') or os.environ.get('AZUR_MOVING_VIDEO') or '.')
MAP = BASE / 'assets/map.png'


class NavigationTest(unittest.TestCase):
    def test_key_configuration(self):
        self.assertEqual(parse_key('Ctrl+Shift+Q'), (6, 81))
        self.assertEqual(parse_key('Alt+F10'), (1, 121))
        self.assertEqual(len(set(map(parse_key, DEFAULT_KEYS.values()))), len(DEFAULT_KEYS))
        with self.assertRaises(ValueError):
            parse_key('F99')

    @unittest.skipUnless(VIDEO.is_file(), 'requires the real sample recording')
    def test_replay_roi(self):
        source = ReplaySource(VIDEO, ROI)
        try:
            first, t0 = source.read(())
            second, t1 = source.read(())
            self.assertEqual(first.shape, (ROI[3], ROI[2], 3))
            self.assertEqual(second.shape, first.shape)
            self.assertGreater(t1, t0)
            self.assertGreater(first.std(), 0)
        finally:
            source.close()

    @unittest.skipUnless(os.name == 'nt' and VIDEO.is_file() and MAP.exists(), 'requires Windows, recording and map')
    def test_windows_navigation_lifecycle(self):
        root = tk.Tk()
        self.addCleanup(root.destroy)
        root.update()
        with Image.open(MAP) as source:
            map_image = source.convert('RGB')
        point = dict(name='路径点', x=300,y=300,note='路标',images=[MAP.name, MAP.name])
        route = dict(points=[point, dict(point)], progress=[])
        closed = []
        def progress(action):
            if action == 'undo':
                route['progress'].pop()
            else:
                route['progress'].append(action)
        nav = Navigator(root, route, map_image, lambda _: MAP, progress, lambda: closed.append(True), {'video': str(VIDEO)})
        self.addCleanup(nav.close)
        root.update()  # Deliver native window-map events as mainloop does in the app.
        self.assertEqual(root.state(), 'withdrawn')
        self.assertFalse(nav.interactive)
        from overlay import ancestor, get_style
        style = get_style(ancestor(nav.hud.winfo_id(), 2), -20)
        self.assertEqual(style & 0x08000020, 0x08000020)
        nav._act('interact')
        self.assertEqual(get_style(ancestor(nav.hud.winfo_id(), 2), -20) & 0x20, 0)
        # Exercise the actual arrival button hit region at a trusted position.
        nav.position, nav.status = (300, 300), '已定位'
        nav._draw()
        self.assertTrue(nav.canvas.winfo_viewable(), 'HUD canvas was not mapped')
        self.assertTrue(nav.canvas.find_withtag('act:view'), 'Arrival button was not drawn')
        nav.canvas.event_generate('<Motion>', x=30, y=nav.canvas.winfo_height()-44)
        nav.canvas.event_generate('<ButtonPress-1>', x=30, y=nav.canvas.winfo_height()-44)
        self.assertTrue(nav.viewer.winfo_exists())
        nav._close_view()
        self.assertFalse(nav.interactive)
        self.assertEqual(get_style(ancestor(nav.hud.winfo_id(), 2), -20) & 0x20, 0x20)
        nav._act('view')
        self.assertTrue(nav.viewer.winfo_exists())
        nav._close_view()
        self.assertFalse(nav.interactive)
        nav.position = None
        for action in ('done','skip','undo'):
            nav._act(action)
        self.assertEqual(route['progress'], ['done'])
        nav._act('hide')
        self.assertFalse(nav.hud.winfo_viewable())
        nav._act('hide')
        root.update()
        self.assertTrue(nav.hud.winfo_viewable())
        deadline = time.monotonic()+12
        while nav.position is None and time.monotonic() < deadline:
            root.update()
            time.sleep(.02)
        self.assertIsNotNone(nav.position, nav.status)
        nav.close()
        nav.close()
        self.assertEqual(closed, [True])
        self.assertEqual(root.state(), 'normal')
        self.assertFalse(any(thread.is_alive() for thread in nav.threads))
