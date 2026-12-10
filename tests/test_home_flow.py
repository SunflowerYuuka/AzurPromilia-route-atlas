import tempfile
import tkinter as tk
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import Mock, patch

import app


class HomeNavigation(unittest.TestCase):
    def test_picker_to_live_overlay_and_back(self):
        with tempfile.TemporaryDirectory() as temp, patch.object(app, 'DATA', Path(temp)):
            root = tk.Tk()
            try:
                root.withdraw()
                planner = app.App(root)
                planner.search_catalog()
                root.update()
                home = planner.home
                self.assertTrue(home.winfo_viewable())
                self.assertEqual(home.results.size(), 0)
                home.legacy_button.invoke()
                root.update()
                self.assertTrue(root.winfo_viewable())
                planner.search_catalog()
                home.modes.select(1)
                root.update()
                for event in ('<ButtonPress-1>', '<ButtonRelease-1>'):
                    home.canvas.event_generate(event, x=home.canvas.winfo_width()//2, y=home.canvas.winfo_height()//2)
                target = Mock(witness=SimpleNamespace(foreground_epoch=lambda *_: None))
                with (patch('window_picker.choose_target', return_value=target),
                      patch('overlay._tracking_worker'), patch('overlay._keys_worker')):
                    home.navigate_button.invoke()
                root.update()
                self.assertTrue(planner.nav.hud.winfo_viewable())
                self.assertFalse(home.winfo_viewable())
                self.assertEqual(planner.route['points'][0]['type'], 'waypoint')
                planner.nav.close()
                root.update()
                self.assertTrue(home.winfo_viewable())
                self.assertEqual(len(home.chosen), 1)
            finally:
                root.destroy()
