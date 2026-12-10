import json
from pathlib import Path
from queue import Queue
from tempfile import TemporaryDirectory
from types import SimpleNamespace
import unittest
from unittest.mock import patch

from app import App, DIAGNOSTICS_DIR
import settings_ui


class FakeSettingsDialog:
    def __init__(self, parent, settings, save):
        self.settings = settings
        self.save = save

    def submit(self, **fields):
        settings_ui.save_fields(self.settings, fields, self.save)


class SettingsWiringTests(unittest.TestCase):
    def setUp(self):
        temp = self.enterContext(TemporaryDirectory())
        self.app = App.__new__(App)
        self.app.root = object()
        self.app.config_path = Path(temp) / 'settings.json'
        self.live = self.app.settings = {
            'theme': 'a', 'capture_mode': 'fixed', 'opacity': .66,
            'active': 'route-1', 'foreign': {'version': 1},
            'keys': {'done': 'F6', 'extension': 'F22'},
        }
        self.app.save_settings()
        self.errors = Queue()
        self.app.nav = SimpleNamespace(diagnostic_session=SimpleNamespace(errors=self.errors))
        with patch.object(settings_ui, 'configure', FakeSettingsDialog):
            self.dialog = self.app.configure()

    def read_json(self):
        return json.loads(self.app.config_path.read_text(encoding='utf-8'))

    def test_submitted_settings_reach_live_config_and_disk(self):
        self.assertIs(self.dialog.settings['_diagnostics_errors'], self.errors)
        self.assertEqual(self.dialog.settings['_diagnostics_directory'], str(DIAGNOSTICS_DIR))
        self.dialog.submit(theme='d', capture_mode='foreground_compat', opacity=.8,
                           record_diagnostics=True, diagnostic_screenshots=False,
                           diagnostic_coordinates=False, keys={'done': 'F2'})

        expected = {
            'theme': 'd', 'capture_mode': 'foreground_compat', 'opacity': .8,
            'active': 'route-1', 'foreign': {'version': 1},
            'record_diagnostics': True, 'diagnostic_screenshots': False,
            'diagnostic_coordinates': False, 'keys': {'done': 'F2', 'extension': 'F22'},
        }
        self.assertIs(self.app.settings, self.live)
        self.assertEqual(self.live, expected)
        self.assertEqual(self.read_json(), expected)

    def test_submit_preserves_latest_unrelated_values_but_applies_explicit_fields(self):
        self.live.update(active='route-2', foreign={'version': 2}, added='since dialog opened',
                         theme='b', keys={'done': 'F7', 'extension': 'F23'})
        self.dialog.submit(theme='a', keys={'done': 'F2'})

        expected = {
            'theme': 'a', 'capture_mode': 'fixed', 'opacity': .66,
            'active': 'route-2', 'foreign': {'version': 2}, 'added': 'since dialog opened',
            'keys': {'done': 'F2', 'extension': 'F23'},
        }
        self.assertEqual(self.live, expected)
        self.assertEqual(self.read_json(), expected)

    def test_retired_continuous_key_is_cleaned_on_save_and_restored_on_failure(self):
        self.live['experimental_continuous'] = True
        self.dialog.submit(theme='a', keys={'done': 'F6'})
        self.assertNotIn('experimental_continuous', self.live)
        self.assertNotIn('experimental_continuous', self.read_json())

        self.live['experimental_continuous'] = True
        before_bytes = self.app.config_path.read_bytes()
        with patch.object(Path, 'replace', side_effect=OSError('cannot replace settings')):
            with self.assertRaisesRegex(OSError, 'cannot replace settings'):
                self.dialog.submit(theme='b', keys={'done': 'F6'})
        self.assertIs(self.live.get('experimental_continuous'), True)
        self.assertEqual(self.app.config_path.read_bytes(), before_bytes)

    def test_failed_replace_rolls_back_live_config_and_keeps_original_json(self):
        before = self.read_json()
        before_bytes = self.app.config_path.read_bytes()
        observed = []

        def fail_replace(source, target):
            observed.append(json.loads(source.read_text(encoding='utf-8')))
            raise OSError('cannot replace settings')

        with patch.object(Path, 'replace', fail_replace):
            with self.assertRaisesRegex(OSError, 'cannot replace settings'):
                self.dialog.submit(theme='c', record_diagnostics=True, keys={'done': 'F3'})

        self.assertIs(self.app.settings, self.live)
        self.assertEqual(self.live, before)
        self.assertEqual(self.app.config_path.read_bytes(), before_bytes)
        self.assertEqual(observed, [{**before, 'theme': 'c', 'record_diagnostics': True,
                                     'keys': {'done': 'F3', 'extension': 'F22'}}])
        self.dialog.submit(theme='c', record_diagnostics=True, keys={'done': 'F3'})
        self.assertEqual(self.live, observed[0])
        self.assertEqual(self.read_json(), observed[0])
