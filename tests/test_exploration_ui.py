"""Headless wiring checks for exploration-progress export/import in the planner UI.

No Tk interpreter is created: the picker is built from mocked widget factories and
the app methods use a temporary SQLite store with mocked dialogs.
"""
import _tkinter
import tempfile
import unittest
from pathlib import Path
from unittest.mock import Mock, patch

import app
import exploration_transfer
import susu_ui
from exploration import Exploration
import test_free_navigation

_ORIGINAL_CREATE = None


def _forbidden_create(*args, **kwargs):
    raise AssertionError('these tests must never start a Tk interpreter')


def setUpModule():
    global _ORIGINAL_CREATE
    _ORIGINAL_CREATE = _tkinter.create
    _tkinter.create = _forbidden_create


def tearDownModule():
    _tkinter.create = _ORIGINAL_CREATE


class _PickerExplorationMixin:
    """Plain mixin; the TestCase wrapper below is the only collected class."""

    def setUp(self):
        test_free_navigation.PickerFreeNavigation.setUp(self)

    def factories(self, module, names):
        test_free_navigation.PickerFreeNavigation.factories(self, module, names)

    def build(self, *, export=None, import_=None):
        self.factories(susu_ui.tk, 'Canvas Listbox StringVar BooleanVar')
        self.factories(susu_ui.ttk, 'Frame Label Combobox Button Notebook Entry Scrollbar Checkbutton')
        for name in ('__init__', 'configure', 'title', 'protocol', 'bind', 'geometry', 'minsize',
                     'winfo_screenwidth', 'winfo_screenheight', 'winfo_fpixels', 'destroy'):
            self.stack.enter_context(patch.object(
                susu_ui.tk.Toplevel, name,
                return_value=96 if name == 'winfo_fpixels' else
                (1200 if 'screen' in name else None)))
        self.stack.enter_context(patch.object(susu_ui, 'RouteModeControl'))
        self.stack.enter_context(patch.object(susu_ui, 'MarkerRenderer'))
        self.stack.enter_context(patch.object(susu_ui._Picker, '_switch'))
        self.stack.enter_context(patch.object(susu_ui, 'HomeGlass', return_value=self.glass))
        self.stack.enter_context(patch.object(susu_ui, 'theme_manager', return_value=self.manager))
        area = {'id': 'area-1', 'name': '区域一', 'version': '1', 'width': 100, 'height': 50,
                'image': 'map.png', 'points': []}
        picker = susu_ui.choose_points(
            Mock(), [area], Mock(), on_navigate=Mock(),
            on_export_exploration=export, on_import_exploration=import_)
        return picker

    def control(self, picker, text):
        matches = [widget for widget in self.widgets
                   if widget.kind == 'Button' and widget.options.get('text') == text]
        self.assertEqual(len(matches), 1, text)
        return matches[0]

    def test_picker_exposes_export_and_import_exploration_actions(self):
        export, import_ = Mock(), Mock()
        picker = self.build(export=export, import_=import_)
        self.assertIs(picker.on_export_exploration, export)
        self.assertIs(picker.on_import_exploration, import_)
        out = self.control(picker, '导出探索进度')
        into = self.control(picker, '导入探索进度')
        self.assertEqual(self.paints.get(out), 'toolbar_button')
        self.assertEqual(self.paints.get(into), 'toolbar_button')
        self.assertIs(out.options['command'].__func__, susu_ui._Picker._export_exploration)
        self.assertIs(into.options['command'].__func__, susu_ui._Picker._import_exploration)
        out.options['command']()
        export.assert_called_once_with()
        into.options['command']()
        import_.assert_called_once_with()

    def test_actions_follow_callback_availability(self):
        picker = self.build(export=Mock(), import_=None)
        picker._enable_create()
        self.control(picker, '导出探索进度').state.assert_called_once_with(['!disabled'])
        self.control(picker, '导入探索进度').state.assert_called_once_with(['disabled'])

    def test_import_callback_errors_are_reported_without_a_traceback(self):
        import_ = Mock(side_effect=ValueError('坏文件'))
        picker = self.build(export=None, import_=import_)
        with patch.object(susu_ui.messagebox, 'showerror') as error:
            self.control(picker, '导入探索进度').options['command']()
        error.assert_called_once()
        self.assertIn('坏文件', error.call_args.args[1])


class PickerExplorationControls(_PickerExplorationMixin, unittest.TestCase):
    pass


class AppExplorationTransfer(unittest.TestCase):
    def planner(self, tmp):
        planner = app.App.__new__(app.App)
        planner.root = Mock()
        planner.root.winfo_exists.return_value = True
        planner.home = Mock()
        planner.home.winfo_exists.return_value = True
        planner.catalog = [{'id': 'area-a', 'points': [{'id': 'p1'}, {'id': 'p2'}]}]
        planner.exploration = Exploration(Path(tmp) / 'marks.sqlite')
        planner.refresh = Mock()
        planner.status = Mock()
        return planner

    def write_document(self, path, marked):
        path.write_text(exploration_transfer.dumps(exploration_transfer.build_document(marked)),
                        encoding='utf-8')
        return path

    def test_export_writes_the_core_document_without_paths(self):
        with tempfile.TemporaryDirectory() as tmp:
            planner = self.planner(tmp)
            planner.exploration.mark_many('area-a', ['p1'])
            out = Path(tmp) / 'progress.json'
            with (patch.object(app.filedialog, 'asksaveasfilename', return_value=str(out)) as chooser,
                  patch.object(app.messagebox, 'showinfo') as info,
                  patch.object(app.error_log, 'show_error') as error):
                self.assertTrue(planner.export_exploration())
            document = exploration_transfer.parse_document(out.read_text('utf-8'))
            self.assertEqual(document['areas'], [{'area': 'area-a', 'points': ['p1']}])
            self.assertNotIn(tmp, out.read_text('utf-8'))
            chooser.assert_called_once()
            info.assert_called_once()
            error.assert_not_called()

    def test_export_cancelled_writes_nothing(self):
        with tempfile.TemporaryDirectory() as tmp:
            planner = self.planner(tmp)
            with patch.object(app.filedialog, 'asksaveasfilename', return_value=''):
                self.assertFalse(planner.export_exploration())
            self.assertEqual(list(Path(tmp).glob('*.json')), [])

    def test_import_previews_then_merges_only_new_known_points(self):
        with tempfile.TemporaryDirectory() as tmp:
            planner = self.planner(tmp)
            source = self.write_document(Path(tmp) / 'in.json',
                                         {('area-a', 'p1'), ('area-a', 'p2'), ('area-z', 'q')})
            with (patch.object(app.filedialog, 'askopenfilename', return_value=str(source)),
                  patch.object(app.messagebox, 'askokcancel', return_value=True) as confirm,
                  patch.object(app.messagebox, 'showinfo') as info,
                  patch.object(app.error_log, 'show_error') as error):
                self.assertTrue(planner.import_exploration())
            report = confirm.call_args.args[1]
            self.assertIn('新增 2', report)
            self.assertIn('未知 1', report)
            self.assertEqual(planner.exploration.marked, {('area-a', 'p1'), ('area-a', 'p2')})
            planner.home.refresh_explored.assert_called_once_with()
            self.assertIn('已合并，新增 2', info.call_args.args[1])
            error.assert_not_called()

    def test_import_cancel_leaves_marks_untouched(self):
        with tempfile.TemporaryDirectory() as tmp:
            planner = self.planner(tmp)
            source = self.write_document(Path(tmp) / 'in.json', {('area-a', 'p1')})
            with (patch.object(app.filedialog, 'askopenfilename', return_value=str(source)),
                  patch.object(app.messagebox, 'askokcancel', return_value=False) as confirm,
                  patch.object(app.messagebox, 'showinfo') as info):
                self.assertFalse(planner.import_exploration())
            confirm.assert_called_once()
            self.assertEqual(planner.exploration.marked, set())
            planner.home.refresh_explored.assert_not_called()
            info.assert_not_called()

    def test_import_rejects_a_malformed_file_with_a_readable_error(self):
        with tempfile.TemporaryDirectory() as tmp:
            planner = self.planner(tmp)
            bad = Path(tmp) / 'bad.json'
            bad.write_text('{not json', encoding='utf-8')
            with (patch.object(app.filedialog, 'askopenfilename', return_value=str(bad)),
                  patch.object(app.messagebox, 'askokcancel') as confirm,
                  patch.object(app.error_log, 'show_error') as error):
                self.assertFalse(planner.import_exploration())
            confirm.assert_not_called()
            error.assert_called_once()
            self.assertNotIn('bad.json', str(error.call_args))

    def test_import_cancelled_file_dialog_does_nothing(self):
        with tempfile.TemporaryDirectory() as tmp:
            planner = self.planner(tmp)
            with (patch.object(app.filedialog, 'askopenfilename', return_value=''),
                  patch.object(app.messagebox, 'askokcancel') as confirm):
                self.assertFalse(planner.import_exploration())
            confirm.assert_not_called()
            self.assertEqual(planner.exploration.marked, set())


if __name__ == '__main__':
    unittest.main()
