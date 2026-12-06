"""Real Tk integration tests for the navigation surface."""
import os
from pathlib import Path
import tkinter as tk
import unittest
from unittest.mock import Mock, patch

from PIL import Image

import overlay
from overlay import DEFAULT_KEYS, Navigator, parse_key

BASE = Path(__file__).resolve().parents[1]
MAP = BASE / 'assets/map.png'


class NavigationTest(unittest.TestCase):
    def test_key_configuration(self):
        self.assertEqual(parse_key('Ctrl+Shift+Q'), (6, 81))
        self.assertEqual(parse_key('Alt+F10'), (1, 121))
        self.assertEqual(len(set(map(parse_key, DEFAULT_KEYS.values()))), len(DEFAULT_KEYS))
        with self.assertRaises(ValueError):
            parse_key('F99')

    def test_mouse_side_buttons_parse_as_xbuttons(self):
        self.assertEqual(parse_key('MouseButton4'), (0, 0x05))
        self.assertEqual(parse_key('MouseButton5'), (0, 0x06))
        self.assertEqual(parse_key('Ctrl+Shift+MouseButton4'), (6, 0x05))
        self.assertEqual(parse_key('alt+mousebutton5'), (1, 0x06))
        self.assertEqual(parse_key('XButton1'), (0, 0x05))
        self.assertEqual(parse_key('XButton2'), (0, 0x06))

    @unittest.skipUnless(os.name == 'nt' and MAP.exists(), 'requires Windows and map')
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
        target = Mock(hwnd=1)
        target.validate.return_value = 0
        target.witness = Mock()
        with patch.object(overlay, '_keys_worker'), patch.object(overlay, '_tracking_worker'):
            nav = Navigator(root, route, map_image, lambda _: MAP, progress, lambda: closed.append(True), {},
                            target=target)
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
            nav.close()
            nav.close()
            self.assertEqual(closed, [True])
            self.assertEqual(root.state(), 'normal')
            self.assertFalse(any(thread.is_alive() for thread in nav.threads))
