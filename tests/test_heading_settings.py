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
    def test_heading_defaults_off_and_round_trips_as_explicit_boolean(self):
        try:
            root = tk.Tk()
        except tk.TclError as exc:
            self.skipTest(str(exc))
        self.addCleanup(root.destroy)
        root.withdraw()

        def widgets(parent):
            for child in parent.winfo_children():
                yield child
                yield from widgets(child)

        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / 'settings.json'
            for initial, selected in (({}, False), ({'show_character_heading': 'true'}, False),
                                      ({'show_character_heading': 1}, False), ({'show_character_heading': True}, True)):
                with self.subTest(initial=initial):
                    data = dict(initial, active='untouched')
                    owner = SimpleNamespace(config_path=path, settings=data)
                    configure(root, data, lambda: App.save_settings(owner))
                    dialog = next(w for w in root.winfo_children() if isinstance(w, tk.Toplevel))
                    toggle = next((w for w in widgets(dialog) if isinstance(w, ttk.Checkbutton)
                                   and '显示角色朝向' in w.cget('text')), None)
                    if toggle is None:
                        dialog.destroy()
                        self.fail('Heading opt-in is not exposed in settings')
                    self.assertFalse(toggle.instate(['disabled']))
                    self.assertEqual(toggle.instate(['selected']), selected)
                    toggle.invoke()
                    next(w for w in widgets(dialog) if isinstance(w, ttk.Button) and w.cget('text') == '保存').invoke()
                    saved = json.loads(path.read_text(encoding='utf-8'))
                    self.assertIs(saved['show_character_heading'], not selected)
                    self.assertEqual(saved['active'], 'untouched')
