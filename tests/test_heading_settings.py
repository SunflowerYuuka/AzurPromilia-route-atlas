import json
from pathlib import Path
import tempfile
import tkinter as tk
from tkinter import ttk
from types import SimpleNamespace
import unittest

from app import App
from settings_ui import configure


class HeadingSettingsTest(unittest.TestCase):
    def test_retired_preview_setting_is_dropped_on_save(self):
        import settings_ui
        initial = {'show_minimap_preview': True, 'active': 'untouched'}
        saved = {}
        fields = settings_ui.validate_draft({
            'theme': 'a', 'opacity': '.45', 'geometry': '360x300+0+0',
            'roi': '55,33,180,180', 'roi_auto': True, 'game_title': '',
            'capture_mode': 'fixed', 'done': 'F6', 'skip': 'F7', 'undo': 'F8',
            'interact': 'F9', 'view': 'F10', 'hide': 'F11', 'close': 'F12',
            'rare_kibo_enabled': False, 'rare_kibo_wav': ''})
        settings_ui.save_fields(initial, fields, lambda: saved.update(initial))
        self.assertNotIn('show_minimap_preview', initial)
        self.assertNotIn('show_minimap_preview', saved)
        self.assertEqual(saved['active'], 'untouched')
