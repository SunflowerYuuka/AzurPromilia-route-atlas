import json
import tempfile
from datetime import datetime
from tracking_report import ReportSnapshot
import unittest
from pathlib import Path
from unittest.mock import patch

import settings_ui


class ReportExport(unittest.TestCase):
    def test_click_exports_to_package_logs_without_opening_explorer(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            with (patch.object(settings_ui, '__file__', str(root / 'loftr-runtime' / 'settings_ui.py')),
                  patch('sys.frozen', False, create=True),
                  patch('tracking_report.latest_ended_report', return_value=ReportSnapshot(
                      1.0, False, 'foreground_compat', 'unknown', False, None, 0, 0, (), False, 0, 0, 0, 0)),
                  patch.object(settings_ui, 'datetime', create=True) as clock,
                  patch.object(settings_ui.filedialog, 'asksaveasfilename', return_value='') as chooser,
                  patch.object(settings_ui, 'messagebox'),
                  patch.object(settings_ui.os, 'startfile', create=True) as open_folder,
                  patch('subprocess.Popen') as launch):
                clock.now.return_value = datetime(2026, 12, 6, 20, 19, 26)
                settings_ui._export_position_report(None)
                settings_ui._export_position_report(None)
                chooser.assert_not_called()
                open_folder.assert_not_called()
                launch.assert_not_called()
            reports = sorted((root / 'logs').glob('定位问题报告-*.json'))
            self.assertEqual(len(reports), 2)
            self.assertEqual({p.name for p in reports}, {
                '定位问题报告-20261206-201926.json', '定位问题报告-20261206-201926-2.json'})
            for report in reports:
                self.assertEqual(json.loads(report.read_text(encoding='utf-8'))['window_seconds'], 1.0)

    def test_explicit_open_targets_executable_sibling_logs(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            logs = root / 'logs'
            logs.mkdir()
            with (patch('sys.frozen', True, create=True),
                  patch('sys.executable', str(root / 'atlas.exe')),
                  patch.object(settings_ui, 'WINDOWS', True),
                  patch.object(settings_ui.os, 'startfile', create=True) as open_folder):
                settings_ui._open_report_folder(None)
                open_folder.assert_called_once_with(str(logs), 'explore')
