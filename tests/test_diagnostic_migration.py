import tempfile
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch

from tracking_diagnostics import diagnostics_root


class DiagnosticMigrationTests(unittest.TestCase):
    def test_diagnostics_roots_stay_separate_for_release_and_legacy_data(self):
        install = Path('C:/release').absolute()
        data = Path('C:/Users/test/AppData/Local/AzurPromiliaNavigator').absolute()
        self.assertEqual(diagnostics_root(install/'app.py', frozen=True, executable=install/'app.exe'),
                         install/'diagnostics')
        self.assertEqual(diagnostics_root(install/'app.py', local_data=data), data/'diagnostics')

    def test_failed_legacy_import_does_not_trigger_modal_startup_warning(self):
        import app
        calls = []
        made = []
        root = type('Root', (), {
            'withdraw': lambda self: None,
            'protocol': lambda self, *_: None,
            'mainloop': lambda self: None,
            'destroy': lambda self: None,
        })()
        class Planner:
            def __init__(self, _root):
                made.append(self)
                self.home = type('Home', (), {'winfo_exists': lambda self: True})()
            def search_catalog(self):
                return None
        result = SimpleNamespace(failed=1)
        with patch.object(app, 'DATA', Path(tempfile.gettempdir())/'diagnostic-migration-test'), \
             patch.object(app, 'BASE', Path('loftr-runtime')), \
             patch.object(app.sys, 'frozen', False, create=True), \
             patch.object(app.tk, 'Tk', return_value=root), \
             patch.object(app.error_log, 'install_tk_hook'), \
             patch.object(app, 'App', Planner), \
             patch.object(app, 'import_legacy_sessions', return_value=result) as migrate, \
             patch.object(app.messagebox, 'showwarning', side_effect=lambda *a, **k: calls.append((a, k))):
            self.assertEqual(app.main(), 0)
        migrate.assert_called_once()
        self.assertIs(made[0].diagnostics_migration, result)
        self.assertEqual(made[0].diagnostics_migration.failed, 1)
        self.assertEqual(calls, [])


if __name__ == '__main__':
    unittest.main()
