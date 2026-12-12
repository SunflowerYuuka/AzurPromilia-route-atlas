"""Headless wiring checks for exploration-progress export/import in the planner UI.

No Tk interpreter is created: the picker is built from mocked widget factories and
the app methods use a temporary SQLite store (or an isolated explorer stand-in)
with mocked dialogs.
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

VALID_DOCUMENT = ('{"schema": "azurpromilia.exploration", "version": 1, '
                  '"areas": [{"area": "a", "points": ["p1"]}]}')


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
        planner.home.winfo_viewable.return_value = True
        planner.catalog = [{'id': 'area-a', 'points': [{'id': 'p1'}, {'id': 'p2'}]}]
        planner.exploration = Exploration(Path(tmp) / 'marks.sqlite')
        # The transfer refreshes both planners after a successful write; draw()
        # needs a real canvas, so the headless fixture stubs it like refresh().
        planner.draw = Mock()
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
            self.assertIs(chooser.call_args.kwargs['parent'], planner.home)
            info.assert_called_once()
            error.assert_not_called()
            planner.home.refresh_explored.assert_called_once_with()
            planner.draw.assert_called_once_with()
            planner.refresh.assert_called_once_with()

    def test_export_cancelled_writes_nothing(self):
        with tempfile.TemporaryDirectory() as tmp:
            planner = self.planner(tmp)
            with patch.object(app.filedialog, 'asksaveasfilename', return_value=''):
                self.assertFalse(planner.export_exploration())
            self.assertEqual(list(Path(tmp).glob('*.json')), [])
            planner.home.refresh_explored.assert_not_called()
            planner.draw.assert_not_called()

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
            planner.draw.assert_called_once_with()
            planner.refresh.assert_called_once_with()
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
            planner.draw.assert_not_called()
            planner.refresh.assert_not_called()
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
            planner.home.refresh_explored.assert_not_called()
            planner.draw.assert_not_called()

    def test_import_cancelled_file_dialog_does_nothing(self):
        with tempfile.TemporaryDirectory() as tmp:
            planner = self.planner(tmp)
            with (patch.object(app.filedialog, 'askopenfilename', return_value=''),
                  patch.object(app.messagebox, 'askokcancel') as confirm):
                self.assertFalse(planner.import_exploration())
            confirm.assert_not_called()
            self.assertEqual(planner.exploration.marked, set())
            planner.draw.assert_not_called()


class _FakeExploration:
    """Isolated explorer stand-in: `mark_many` inserts only missing points."""

    def __init__(self, marked=()):
        self.marked = set(marked)
        self.writes = []

    def mark_many(self, area, points):
        added = 0
        for point in points:
            key = (str(area), str(point))
            self.writes.append(key)
            if key not in self.marked:
                self.marked.add(key)
                added += 1
        return added


class _ExplorationTransferCases:
    """App.__new__ stand-in; no widgets, no Tk, dialogs and file reads replaced."""

    def import_planner(self, marked=()):
        """No dialog patch is pre-installed: each case replaces the chooser itself,
        so `chooser.assert_called_once()` proves the injected function ran."""
        planner = app.App.__new__(app.App)
        planner.root = Mock()
        planner.hub = None
        planner.home = Mock(winfo_exists=Mock(return_value=True),
                            winfo_viewable=Mock(return_value=True))
        self.explorer = _FakeExploration(marked)
        planner.exploration = self.explorer
        planner.catalog = [{'id': 'a', 'points': [{'id': 'p1'}]}]
        planner.draw = Mock()
        planner.refresh = Mock()
        planner.status = Mock()
        return planner

    def test_export_uses_the_visible_surface_as_dialog_parent(self):
        planner = self.import_planner()
        with patch.object(app.filedialog, 'asksaveasfilename', return_value='') as chooser:
            self.assertFalse(planner.export_exploration())
        self.assertIs(chooser.call_args.kwargs['parent'], planner.home)

    def test_export_anchors_to_an_explicit_hub_parent(self):
        planner = self.import_planner()
        hub = Mock()
        planner.hub = hub
        with patch.object(app.filedialog, 'asksaveasfilename', return_value='') as chooser:
            self.assertFalse(planner.export_exploration(parent=hub))
        self.assertIs(chooser.call_args.kwargs['parent'], hub)

    def test_import_anchors_to_an_explicit_hub_parent(self):
        planner = self.import_planner()
        hub = Mock()
        planner.hub = hub
        with patch.object(app.filedialog, 'askopenfilename', return_value='') as chooser:
            self.assertFalse(planner.import_exploration(parent=hub))
        self.assertIs(chooser.call_args.kwargs['parent'], hub)

    def test_picker_callbacks_forward_the_picker_as_dialog_parent(self):
        planner = app.App.__new__(app.App)
        planner.root = Mock()
        planner.home = None
        planner.catalog = []
        planner.export_exploration = Mock(return_value=True)
        planner.import_exploration = Mock(return_value=True)
        for name in ('save_home_route', 'navigate_home', 'free_navigate_home', 'show_legacy',
                     'close', 'show_hub', 'is_explored', 'mark_explored', 'mark_route',
                     'unmark_route', 'import_home_route', 'export_home_route', 'configure'):
            setattr(planner, name, Mock())
        picker = Mock(winfo_exists=Mock(return_value=True))
        with patch.object(susu_ui, 'choose_points', return_value=picker) as choose:
            planner.search_catalog()
        callbacks = choose.call_args.kwargs
        callbacks['on_export_exploration']()
        planner.export_exploration.assert_called_once_with(parent=picker)
        callbacks['on_import_exploration']()
        planner.import_exploration.assert_called_once_with(parent=picker)

    def test_cancelled_import_writes_nothing(self):
        planner = self.import_planner()
        with patch.object(app.filedialog, 'askopenfilename',
                          return_value='C:/tmp/x.json') as chooser, \
             patch.object(app.Path, 'read_text', return_value=VALID_DOCUMENT), \
             patch.object(app.messagebox, 'askokcancel', return_value=False) as ask:
            self.assertFalse(planner.import_exploration())
        chooser.assert_called_once()
        ask.assert_called_once()
        self.assertEqual(planner.exploration.writes, [])
        self.assertEqual(planner.exploration.marked, set())
        planner.draw.assert_not_called()

    def test_corrupt_document_reports_an_error_and_keeps_the_database(self):
        planner = self.import_planner()
        with patch.object(app.filedialog, 'askopenfilename',
                          return_value='C:/tmp/x.json') as chooser, \
             patch.object(app.Path, 'read_text', return_value='{not json'), \
             patch.object(app.error_log, 'show_error') as show:
            self.assertFalse(planner.import_exploration())
        chooser.assert_called_once()
        show.assert_called_once()
        self.assertEqual(planner.exploration.writes, [])
        self.assertEqual(planner.exploration.marked, set())
        planner.draw.assert_not_called()

    def test_import_without_new_points_does_not_ask_and_does_not_write(self):
        planner = self.import_planner(marked={('a', 'p1')})
        with patch.object(app.filedialog, 'askopenfilename',
                          return_value='C:/tmp/x.json') as chooser, \
             patch.object(app.Path, 'read_text', return_value=VALID_DOCUMENT), \
             patch.object(app.messagebox, 'askokcancel') as ask:
            self.assertFalse(planner.import_exploration())
        chooser.assert_called_once()
        ask.assert_not_called()
        self.assertEqual(planner.exploration.writes, [])
        self.assertEqual(planner.exploration.marked, {('a', 'p1')})
        planner.draw.assert_not_called()

    def test_commit_import_itself_skips_an_empty_preview(self):
        planner = self.import_planner(marked={('a', 'p1')})
        preview = exploration_transfer.preview_import(
            planner.exploration.marked, {'a': {'p1'}}, VALID_DOCUMENT)
        self.assertEqual((preview.new, preview.existing_count), ([], 1))
        result = exploration_transfer.commit_import(planner.exploration, preview)
        self.assertEqual(result.added, 0)
        self.assertEqual(planner.exploration.writes, [])
        self.assertEqual(planner.exploration.marked, {('a', 'p1')})

    def test_import_refreshes_both_planners_and_the_hub_footer(self):
        planner = self.import_planner()
        planner.hub = Mock()
        with patch.object(app.filedialog, 'askopenfilename',
                          return_value='C:/tmp/x.json') as chooser, \
             patch.object(app.Path, 'read_text', return_value=VALID_DOCUMENT), \
             patch.object(app.messagebox, 'askokcancel', return_value=True), \
             patch.object(app.messagebox, 'showinfo') as info:
            self.assertTrue(planner.import_exploration())
        chooser.assert_called_once()
        # A visible hub is the first visible surface, so the default parent is it.
        self.assertIs(chooser.call_args.kwargs['parent'], planner.hub)
        info.assert_called_once()
        self.assertEqual(planner.exploration.writes, [('a', 'p1')])
        self.assertEqual(planner.exploration.marked, {('a', 'p1')})
        planner.home.refresh_explored.assert_called_once_with()
        planner.draw.assert_called_once_with()
        planner.refresh.assert_called_once_with()
        planner.hub.refresh_footer.assert_called_once_with()

    def test_import_without_a_hub_still_refreshes_both_planners(self):
        planner = self.import_planner()
        self.assertIsNone(planner.hub)
        with patch.object(app.filedialog, 'askopenfilename',
                          return_value='C:/tmp/x.json'), \
             patch.object(app.Path, 'read_text', return_value=VALID_DOCUMENT), \
             patch.object(app.messagebox, 'askokcancel', return_value=True), \
             patch.object(app.messagebox, 'showinfo'):
            self.assertTrue(planner.import_exploration())
        planner.home.refresh_explored.assert_called_once_with()
        planner.draw.assert_called_once_with()
        planner.refresh.assert_called_once_with()

    def test_refresh_data_surfaces_tolerates_a_missing_picker(self):
        planner = self.import_planner()
        planner.home = None
        planner.hub = Mock()
        planner._refresh_data_surfaces()
        planner.draw.assert_called_once_with()
        planner.refresh.assert_called_once_with()
        planner.hub.refresh_footer.assert_called_once_with()

    def test_legacy_exploration_row_packs_before_the_navigation_row(self):
        planner = app.App.__new__(app.App)
        planner.export_exploration = Mock()
        planner.import_exploration = Mock()
        parent, nav_row = Mock(), Mock()
        rows, created = [], []

        def surface(p):
            row = Mock()
            rows.append((p, row))
            return row

        def button(p, **options):
            widget = Mock(text=options['text'], options=options)
            created.append((p, widget))
            return widget

        row = planner._exploration_action_row(parent, surface, button, before=nav_row)
        self.assertIs(row, rows[0][1])
        self.assertIs(rows[0][0], parent)
        self.assertIs(row.pack.call_args.kwargs['before'], nav_row)
        self.assertEqual(row.pack.call_args.kwargs['fill'], 'x')
        row.grid.assert_not_called()
        self.assertEqual([w.text for _, w in created], ['导出探索进度', '导入探索进度'])
        self.assertTrue(all(p is row for p, _ in created))
        self.assertIs(planner.export_exploration_button, created[0][1])
        self.assertIs(planner.import_exploration_button, created[1][1])
        self.assertIs(created[0][1].options['command'], planner.export_exploration)
        self.assertIs(created[1][1].options['command'], planner.import_exploration)
        created[0][1].options['command']()
        created[1][1].options['command']()
        planner.export_exploration.assert_called_once_with()
        planner.import_exploration.assert_called_once_with()
        for _, widget in created:
            self.assertEqual(widget.pack.call_args.kwargs['side'], 'left')
            self.assertIs(widget.pack.call_args.kwargs['expand'], True)
            widget.grid.assert_not_called()


class ExplorationTransfer(_ExplorationTransferCases, unittest.TestCase):
    pass


if __name__ == '__main__':
    unittest.main()
