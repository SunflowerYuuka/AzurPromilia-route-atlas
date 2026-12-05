"""Exercise real settings commands with Tcl variables and no graphical Tk widgets."""
import json
import sys
from pathlib import Path
from tempfile import TemporaryDirectory
import tkinter as tk
from types import SimpleNamespace
import unittest
from unittest.mock import Mock, patch

from app import App
import settings_ui
from theme import theme_for


class Widget:
    def __init__(self, parent=None, **options):
        self.parent, self.options = parent, options
        self.children, self.pack_order, self.protocols, self.states = [], [], {}, set()
        self.after_calls = []
        self.destroyed = False
        if parent is not None:
            parent.children.append(self)

    def pack(self, **options):
        self.options['packing'] = options
        self.parent.pack_order.append(self)
    def grid(self, **_): pass
    def columnconfigure(self, *_args, **_kwargs): pass
    def title(self, _): pass
    def transient(self, _): pass
    def grab_set(self): pass
    def lift(self): pass
    def bind(self, *args, **kwargs):
        self.bindings = getattr(self, 'bindings', {})
        callbacks = self.bindings.setdefault(args[0], [])
        callbacks.append(args[1])
    def after(self, delay, callback):
        self.after_calls.append((delay, callback))
        return len(self.after_calls)
    def after_cancel(self, callback_id):
        self.cancelled_after = getattr(self, 'cancelled_after', [])
        self.cancelled_after.append(callback_id)
    def enable_traversal(self): pass

    def configure(self, **options):
        self.options.update(options)

    def protocol(self, event, command):
        self.protocols[event] = command

    def winfo_exists(self):
        return not self.destroyed

    def destroy(self):
        self.destroyed = True
        self.parent.children.remove(self)
        for callback in getattr(self, 'bindings', {}).get('<Destroy>', []):
            callback(SimpleNamespace(widget=self))

    def state(self, states):
        self.states.update(states)

    def invoke(self):
        if 'disabled' in self.states:
            return
        if 'value' in self.options:
            self.options['variable'].set(self.options['value'])
        elif 'variable' in self.options:
            variable = self.options['variable']
            variable.set(not variable.get())
        if 'command' in self.options:
            self.options['command']()


class Notebook(Widget):
    def __init__(self, parent, **options):
        super().__init__(parent, **options)
        self.pages = {}
        self.selected = None

    def add(self, page, *, text):
        self.pages[text] = page
        if self.selected is None:
            self.selected = page

    def select(self, page=None):
        if page is not None:
            self.selected = page
        return self.selected

    def event_generate(self, event):
        self.events[event]()


class ThemeSession:
    def __init__(self, saved):
        self.set_theme(saved)

    def set_theme(self, theme_id):
        self.current = theme_for(theme_id)

    def bind(self, widget, render):
        render(self.current)


class GeometryValidationTests(unittest.TestCase):
    def draft(self, geometry):
        return dict(theme='a', opacity='0.66', geometry=geometry, roi='0,0,64,64',
                    roi_auto=False, game_title='', show_character_heading=False,
                    rare_kibo_enabled=False, rare_kibo_wav='', done='F6', skip='F7',
                    undo='F8', interact='F9', view='F10', hide='F11', close='F12')

    def test_geometry_rejects_non_ascii_digits_in_dimensions_or_positions(self):
        for geometry in ('２４０x１６０+０+０', '240x160+٠+-١'):
            with self.subTest(geometry=geometry):
                with self.assertRaises(settings_ui.InvalidSetting) as exc:
                    settings_ui.validate_draft(self.draft(geometry))
                self.assertEqual(exc.exception.page, '外观')

    def test_geometry_preserves_existing_signed_position_syntax(self):
        for geometry in ('240x160+0+0', '360x300-20+10', '360x300+10-20', '360x300+-20+-10'):
            with self.subTest(geometry=geometry):
                self.assertEqual(settings_ui.validate_draft(self.draft(geometry))['geometry'], geometry)


class ThemedSettingsTests(unittest.TestCase):
    def setUp(self):
        self.interpreter = tk.Tcl()  # useTk=False: no window, display or focus
        self.assertFalse(self.interpreter.call('info', 'commands', 'wm'))
        self.root = Widget()
        self.settings = {'theme': 'a', 'active': 'original', 'foreign': {'v': 1}}
        self.theme = ThemeSession(self.settings['theme'])
        self.save = Mock()
        widget_types = {kind: Widget for kind in ('Frame', 'Button', 'Label', 'Entry', 'Checkbutton', 'Radiobutton')}
        widget_types['Notebook'] = Notebook
        self.enterContext(patch.object(settings_ui, 'ttk', SimpleNamespace(**widget_types)))
        self.enterContext(patch.object(settings_ui, 'tk', SimpleNamespace(
            Toplevel=Widget,
            TclError=tk.TclError,
            StringVar=lambda **kw: tk.StringVar(self.interpreter, value=kw['value']),
            BooleanVar=lambda **kw: tk.BooleanVar(self.interpreter, value=kw['value']),
        )))
        self.enterContext(patch.object(settings_ui, 'theme_manager', return_value=self.theme, create=True))
        self.errors = self.enterContext(patch.object(settings_ui.messagebox, 'showerror'))

    def open(self):
        win = settings_ui.configure(self.root, self.settings, self.save)
        self.assertIsNotNone(win, 'configure must return the single settings window')
        return win

    def descendants(self, widget):
        for child in widget.children:
            yield child
            yield from self.descendants(child)

    def control(self, parent, text):
        matches = [w for w in self.descendants(parent) if w.options.get('text') == text]
        self.assertEqual(len(matches), 1, text)
        return matches[0]

    def notebook(self, win):
        return next(w for w in win.children if isinstance(w, Notebook))

    def field(self, win, page, position):
        fields = [w.options['textvariable'] for w in self.descendants(self.notebook(win).pages[page])
                  if 'textvariable' in w.options]
        return fields[position]

    def test_unavailable_masks_cannot_be_enabled_even_with_legacy_preferences(self):
        self.settings.update(experimental_boss=True, experimental_egg=True)
        win = self.open()
        page = self.notebook(win).pages['开发者模式']
        masks = [widget for widget in self.descendants(page) if '当前不可用' in widget.options.get('text', '')]
        self.assertEqual(len(masks), 2)
        for widget in masks:
            self.assertFalse(widget.options['variable'].get())
            widget.invoke()
            self.assertFalse(widget.options['variable'].get())
        coarse = next(widget for widget in self.descendants(page) if '粗搜候选' in widget.options.get('text', ''))
        self.assertFalse(coarse.options['variable'].get())
        coarse.invoke()
        self.control(win, '保存').invoke()
        self.assertFalse(self.settings['experimental_boss'])
        self.assertFalse(self.settings['experimental_egg'])
        self.assertTrue(self.settings['experimental_coarse'])

    def test_preview_cancel_and_window_close_do_not_persist(self):
        for theme_id, title in [('b', '星空观测终端'), ('c', '奇波贴纸旅记')]:
            with self.subTest(theme=theme_id):
                win = self.open()
                self.control(win, title).invoke()
                self.assertEqual(self.theme.current.id, theme_id)
                self.field(win, '取景与定位', 0).set('draft only')
                self.assertEqual(self.settings, {'theme': 'a', 'active': 'original', 'foreign': {'v': 1}})
                if theme_id == 'b':
                    self.control(win, '取消').invoke()
                else:
                    win.protocols['WM_DELETE_WINDOW']()
                self.assertTrue(win.destroyed)
                self.assertEqual(self.theme.current.id, 'a')
                self.assertNotIn('game_title', self.settings)
                self.save.assert_not_called()

    def test_single_window_and_draft_across_tabs(self):
        home = Widget(self.root)
        app = SimpleNamespace(root=self.root, settings=self.settings, save_settings=self.save)
        win = App.configure(app, home)
        self.assertIsNotNone(win, 'App.configure must retain and return the dialog')
        notebook = self.notebook(win)
        self.assertEqual(list(notebook.pages), ['外观', '取景与定位', '快捷键', '提示音', '开发者模式'])
        footer = self.control(win, '保存').parent
        # The packer must reserve footer space before laying out shrinkable content.
        self.assertLess(win.pack_order.index(footer), win.pack_order.index(notebook))
        self.assertEqual(footer.options['packing']['side'], 'bottom')
        title = self.field(win, '取景与定位', 0)
        title.set('draft title')
        for page in notebook.pages.values():
            notebook.select(page)
            self.assertIs(App.configure(app), win)
            self.assertEqual(len(home.children), 1)
            self.assertIsNot(self.control(win, '保存').parent, notebook.selected)
            self.assertIsNot(self.control(win, '取消').parent, notebook.selected)
        self.assertEqual(title.get(), 'draft title')
        self.control(win, '取消').invoke()
        self.assertIsNot(App.configure(app), win)

    def test_save_merges_known_fields_preserving_latest_active_and_unknown(self):
        self.settings['keys'] = {'other': 'F22'}
        with TemporaryDirectory() as tmp:
            path = Path(tmp) / 'settings.json'
            owner = SimpleNamespace(config_path=path, settings=self.settings)
            self.save.side_effect = lambda: App.save_settings(owner)
            win = self.open()
            self.control(win, '森林任务公会').invoke()
            self.field(win, '取景与定位', 0).set(' game ')
            self.settings.update(active='new route', foreign={'latest': 2})
            self.settings['keys']['other'] = 'F23'
            self.control(win, '保存').invoke()
            self.save.assert_called_once_with()
            self.assertTrue(win.destroyed)
            saved = json.loads(path.read_text(encoding='utf-8'))
            self.assertEqual((saved['theme'], saved['game_title'], saved['active'], saved['foreign'],
                              saved['keys']['other']), ('d', 'game', 'new route', {'latest': 2}, 'F23'))
            self.settings = saved
            self.theme.set_theme(saved['theme'])
            reopened = self.open()
            self.assertEqual(self.control(reopened, '森林任务公会').options['variable'].get(), 'd')
            self.assertEqual(self.field(reopened, '取景与定位', 0).get(), 'game')

    def test_validation_selects_owning_page(self):
        for page, position, value in [('取景与定位', 1, '5,6,20,40'), ('取景与定位', 1, 'x,6,32,40'),
                                      ('快捷键', 0, 'f7'), ('快捷键', 0, 'shift+ctrl+q'),
                                      ('快捷键', 0, 'Ctrl+'), ('外观', 0, 'NaN'), ('外观', 0, '1.01'),
                                      ('外观', 1, '239x160-20+8'), ('外观', 1, '２４０x１６０+０+０')]:
            with self.subTest(value=value):
                win = self.open()
                notebook = self.notebook(win)
                notebook.select(notebook.pages['提示音'])
                self.field(win, page, position).set(value)
                self.control(win, '保存').invoke()
                self.assertIs(notebook.select(), notebook.pages[page])
                self.errors.assert_called_once()
                self.errors.reset_mock()
                self.assertFalse(win.destroyed)
                self.assertEqual(self.settings, {'theme': 'a', 'active': 'original', 'foreign': {'v': 1}})
                self.save.assert_not_called()
                self.control(win, '取消').invoke()

    def test_failed_save_restores_config_and_retains_draft(self):
        self.settings.update(roi=[10, 20, 50, 60], keys={'close': 'F24'})

        def write_error():
            self.assertEqual((self.settings['theme'], self.settings['roi']), ('b', [5, 6, 40, 50]))
            self.settings.update(active='latest', foreign={'kept': True}, added='not ours')
            raise OSError('disk unavailable')

        self.save.side_effect = write_error
        win = self.open()
        self.control(win, '星空观测终端').invoke()
        roi = self.field(win, '取景与定位', 1)
        roi.set('5，6,40,50')
        self.control(win, '保存').invoke()
        self.save.assert_called_once_with()
        self.errors.assert_called_once()
        self.assertFalse(win.destroyed)
        self.assertEqual(self.settings, {'theme': 'a', 'roi': [10, 20, 50, 60], 'keys': {'close': 'F24'},
                                         'active': 'latest', 'foreign': {'kept': True}, 'added': 'not ours'})
        self.assertEqual((self.theme.current.id, roi.get()), ('b', '5，6,40,50'))
        self.control(win, '取消').invoke()
        self.assertTrue(win.destroyed)
        self.assertEqual(self.theme.current.id, 'a')

    def test_failed_atomic_replace_keeps_old_file_and_can_retry(self):
        with TemporaryDirectory() as tmp:
            path = Path(tmp) / 'settings.json'
            owner = SimpleNamespace(config_path=path, settings=self.settings)
            App.save_settings(owner)
            old_contents = path.read_bytes()
            self.save.side_effect = lambda: App.save_settings(owner)
            win = self.open()
            self.control(win, '森林任务公会').invoke()
            save = self.control(win, '保存')
            with patch.object(Path, 'replace', side_effect=OSError('cannot replace')):
                save.invoke()
            self.assertFalse(win.destroyed)
            self.assertEqual(path.read_bytes(), old_contents)
            self.assertEqual(self.settings['theme'], 'a')
            save.invoke()
            self.assertTrue(win.destroyed)
            self.assertEqual(self.save.call_count, 2)  # one attempt per click
            self.assertEqual(json.loads(path.read_bytes())['theme'], 'd')

    def test_supported_positioning_controls_only(self):
        self.settings['experimental_reacquire'] = True  # Unknown without a backing runtime capability.
        win = self.open()
        page = self.notebook(win).pages['取景与定位']
        toggles = [w.options['text'] for w in self.descendants(page) if 'variable' in w.options]
        self.assertEqual(toggles, ['随窗口缩放取景', '显示角色朝向（仅限游戏小地图设为『锁定方向』）',
                                  '固定窗口取景（默认）', '前台兼容取景（手动选择）'])
        compat = self.control(win, '前台兼容取景（手动选择）')
        self.assertEqual(compat.options['variable'].get(), 'fixed')
        compat.invoke()
        self.control(win, '保存').invoke()
        self.assertEqual(self.settings['capture_mode'], 'foreground_compat')
        self.assertIs(self.settings['experimental_reacquire'], True)

    def test_developer_page_owns_diagnostics_experiments_and_both_log_entries(self):
        win = self.open()
        notebook = self.notebook(win)
        developer = notebook.pages.get('开发者模式')
        self.assertIsNotNone(developer, 'Developer Mode must replace the diagnostics-only category')
        for text in ('记录定位诊断', '保存关键事件小地图裁图', '保存候选与可信坐标',
                     'Boss 遮罩', '闪烁蛋遮罩', '粗搜候选', '打开日志目录', '打开错误日志目录',
                     '导出定位问题报告'):
            matches = [widget for widget in self.descendants(win) if text in widget.options.get('text', '')]
            self.assertEqual(len(matches), 1, text)
            self.assertIs(matches[0].parent, developer, text)
        self.assertIs(self.control(win, '窗口标题筛选（不绑定）').parent, notebook.pages['取景与定位'])
        self.assertIs(self.control(win, '完成').parent, notebook.pages['快捷键'])
        self.assertIs(self.control(win, '固定窗口取景（默认）').parent, notebook.pages['取景与定位'])
        self.assertTrue(any('实机导航' in w.options.get('text', '') for w in self.descendants(developer)))

    def test_raw_log_access_never_launches_a_non_directory(self):
        self.settings['_diagnostics_directory'] = 'not-a-directory'
        with (patch.object(settings_ui.os, 'name', 'nt'),
              patch.object(settings_ui.os, 'startfile', create=True) as launch,
              patch.object(Path, 'is_dir', return_value=False),
              patch.object(settings_ui.messagebox, 'showinfo') as info):
            win = self.open()
            self.control(win, '打开日志目录').invoke()
            launch.assert_not_called()
            info.assert_called_once()

    def test_raw_log_directory_is_opened_in_explorer_only_on_click(self):
        self.settings['_diagnostics_directory'] = 'logs'
        with (patch.object(settings_ui.os, 'name', 'nt'),
              patch.object(settings_ui.os, 'startfile', create=True) as launch,
              patch.object(Path, 'is_dir', return_value=True)):
            win = self.open()
            launch.assert_not_called()
            self.control(win, '打开日志目录').invoke()
            launch.assert_called_once_with('logs', 'explore')

    def test_open_error_logs_is_explicit_and_independent_of_diagnostics(self):
        with (patch('error_log.open_log_directory', side_effect=[False, True]) as open_logs,
              patch.object(settings_ui.messagebox, 'showinfo') as info):
            win = self.open()
            open_logs.assert_not_called()
            self.control(win, '打开错误日志目录').invoke()
            self.assertIn('暂', info.call_args.args[1])
            self.control(win, '打开错误日志目录').invoke()
            self.assertEqual(open_logs.call_count, 2)
            info.assert_called_once()
            self.save.assert_not_called()

    def run_report_export(self, *, report=None, get_error=None, destination='', chooser_error=None, write_error=None):
        # The only substitutes are the ring boundary, native chooser and widget shells.
        # No user files, real windows, capture, network or error-log sinks are used.
        self.settings['record_diagnostics'] = False
        fetch = Mock(return_value=report, side_effect=get_error)
        writer = Mock(side_effect=write_error)
        ring = SimpleNamespace(latest_ended_report=fetch, export_report=writer)
        win = self.open()
        page = self.notebook(win).pages.get('开发者模式')
        self.assertIsNotNone(page, 'the export command needs a Developer Mode category')
        self.field(win, '取景与定位', 0).set('unsaved game title')
        draft_diagnostics = next(w.options['variable'] for w in self.descendants(page)
                                 if w.options.get('text', '').startswith('记录定位诊断'))
        draft_diagnostics.set(True)
        before = self.settings.copy()

        def chooser(**options):
            fetch.assert_called_once_with()  # Pin the recent ended session before opening the modal.
            self.assertIs(options['parent'], win)
            self.assertEqual(options['defaultextension'], '.json')
            self.assertFalse(options['confirmoverwrite'])
            if chooser_error is not None:
                raise chooser_error
            return destination

        with (patch.dict(sys.modules, {'tracking_report': ring}),
              patch.object(settings_ui.filedialog, 'asksaveasfilename', side_effect=chooser) as dialog,
              patch.object(settings_ui.messagebox, 'showinfo') as info):
            self.control(page, '导出定位问题报告').invoke()
        self.assertEqual(self.settings, before)
        self.assertTrue(draft_diagnostics.get())
        self.assertEqual(self.field(win, '取景与定位', 0).get(), 'unsaved game title')
        self.assertFalse(win.destroyed)
        self.save.assert_not_called()
        messages = [call.args[1] for messenger in (info, self.errors) for call in messenger.call_args_list]
        self.assertEqual(len(messages), 1)
        return dialog, writer, messages[0]

    def test_report_empty_does_not_request_destination_or_write(self):
        dialog, writer, message = self.run_report_export()
        dialog.assert_not_called()
        writer.assert_not_called()
        self.assertIn('已结束', message)
        self.assertIn('实机导航', message)
        self.assertIn('暂无', message)

    def test_report_cancel_does_not_write(self):
        dialog, writer, message = self.run_report_export(report=b'safe snapshot')
        dialog.assert_called_once()
        writer.assert_not_called()
        self.assertIn('取消', message)

    def test_report_export_saves_pinned_snapshot_even_when_diagnostics_off(self):
        snapshot = b'safe snapshot'
        dialog, writer, message = self.run_report_export(report=snapshot, destination='chosen.json')
        dialog.assert_called_once()
        writer.assert_called_once_with(snapshot, 'chosen.json')
        self.assertIn('已导出', message)
        self.assertIn('不会自动上传', message)

    def test_report_chooser_failure_does_not_write(self):
        dialog, writer, message = self.run_report_export(
            report=b'safe snapshot', chooser_error=tk.TclError('private filename'))
        dialog.assert_called_once()
        writer.assert_not_called()
        self.assertIn('保存对话框', message)
        self.assertNotIn('private filename', message)

    def test_report_existing_file_is_not_retried_or_replaced(self):
        snapshot = b'safe snapshot'
        dialog, writer, message = self.run_report_export(
            report=snapshot, destination='existing.json', write_error=FileExistsError('private filename'))
        dialog.assert_called_once()
        writer.assert_called_once_with(snapshot, 'existing.json')
        self.assertIn('已存在', message)
        self.assertIn('未覆盖', message)
        self.assertNotIn('private filename', message)

    def test_report_write_failure_has_safe_feedback_and_keeps_dialog_open(self):
        snapshot = b'safe snapshot'
        dialog, writer, message = self.run_report_export(
            report=snapshot, destination='unwritable.json', write_error=OSError('private filename'))
        dialog.assert_called_once()
        writer.assert_called_once_with(snapshot, 'unwritable.json')
        self.assertIn('不能写入', message)
        self.assertIn('不完整文件', message)
        self.assertIn('请勿分享', message)
        self.assertNotIn('private filename', message)

    def test_report_snapshot_failure_does_not_request_destination_or_write(self):
        dialog, writer, message = self.run_report_export(get_error=OSError('private filename'))
        dialog.assert_not_called()
        writer.assert_not_called()
        self.assertIn('读取', message)
        self.assertNotIn('private filename', message)

    def test_diagnostics_error_refresh_is_scheduled_on_ui_loop_and_updated_on_tab_open(self):
        from queue import Queue
        errors = Queue(maxsize=1)
        self.settings['_diagnostics_errors'] = errors
        win = self.open()
        notebook = self.notebook(win)
        label = self.control(win, '当前会话尚无日志')
        self.assertTrue(win.after_calls)
        self.assertEqual(label.options['text'], '当前会话尚无日志')
        errors.put('session limit reached; collection stopped')
        notebook.select(notebook.pages['开发者模式'])
        notebook.bindings['<<NotebookTabChanged>>'][0]()
        self.assertEqual(label.options['text'], '诊断停止：session limit reached; collection stopped')
        win.after_calls[0][1]()
        callbacks = [delay for delay, _ in win.after_calls]
        self.assertIn(500, callbacks)
        self.assertFalse(errors.qsize())
        button = self.control(win, '打开日志目录')
        with patch.object(settings_ui.messagebox, 'showinfo') as info:
            button.invoke()
            info.assert_called_once()
        self.assertEqual(label.options['text'], '诊断停止：session limit reached; collection stopped')

    def test_diagnostics_error_text_is_sanitized_and_bounded(self):
        from queue import Queue
        errors = Queue(maxsize=1)
        self.settings['_diagnostics_errors'] = errors
        win = self.open()
        label = self.control(win, '当前会话尚无日志')
        long_error = 'failure\n' + 'x' * 500
        errors.put(long_error)
        self.notebook(win).select(self.notebook(win).pages['开发者模式'])
        self.notebook(win).bindings['<<NotebookTabChanged>>'][0]()
        shown = label.options['text']
        self.assertLessEqual(len(shown), 180)
        self.assertNotIn('\\n', shown)
        self.assertTrue(shown.endswith('…'))

    def test_diagnostics_poll_is_cancelled_when_dialog_is_destroyed(self):
        win = self.open()
        callback_id = len(win.after_calls)
        win.bindings['<Destroy>'][0](SimpleNamespace(widget=win))
        win.destroyed = True
        self.assertIn(callback_id, win.cancelled_after)
        scheduled_before = len(win.after_calls)
        win.after_calls[0][1]()
        self.assertEqual(len(win.after_calls), scheduled_before)

    def test_diagnostics_private_values_are_not_persisted(self):
        from queue import Queue
        errors = Queue(maxsize=1)
        self.settings.update(_diagnostics_errors=errors, _diagnostics_directory='private/path',
                             _diagnostics_filename='private-name.jsonl')
        with TemporaryDirectory() as tmp:
            path = Path(tmp) / 'settings.json'
            owner = SimpleNamespace(config_path=path, settings=self.settings)
            self.save.side_effect = lambda: App.save_settings(owner)
            win = self.open()
            self.control(win, '保存').invoke()
            saved = json.loads(path.read_text('utf-8'))
        self.assertNotIn('_diagnostics_errors', saved)
        self.assertNotIn('_diagnostics_directory', saved)
        self.assertNotIn('_diagnostics_filename', saved)
        self.assertIs(self.settings['_diagnostics_errors'], errors)
        self.assertEqual(self.settings['_diagnostics_directory'], 'private/path')
        self.assertEqual(self.settings['_diagnostics_filename'], 'private-name.jsonl')

    def test_wav_preview_uses_draft_without_saving_and_is_disabled_off_windows(self):
        with (patch.object(settings_ui, 'WINDOWS', True),
              patch.object(settings_ui.filedialog, 'askopenfilename', return_value='local.wav'),
              patch.object(settings_ui.alert_sound, 'request') as play):
            win = self.open()
            self.control(win, '选择 WAV').invoke()
            self.control(win, '试听').invoke()
            self.control(win, '取消').invoke()
            play.assert_called_once_with('local.wav')
        self.assertNotIn('rare_kibo_wav', self.settings)
        self.save.assert_not_called()
        with patch.object(settings_ui, 'WINDOWS', False):
            win = self.open()
            for label in ('稀有奇波提示音', '试听'):
                self.assertIn('disabled', self.control(win, label).states)

    def test_new_dialog_snapshots_live_theme_not_persisted_value(self):
        self.theme.set_theme('b')
        win = self.open()
        choice = self.control(win, '奇波贴纸旅记')
        self.assertEqual(choice.options['variable'].get(), 'b')
        choice.invoke()
        win.protocols['WM_DELETE_WINDOW']()
        self.assertEqual(self.theme.current.id, 'b')
        self.assertEqual(self.settings['theme'], 'a')
        self.save.assert_not_called()

    def test_missing_or_unknown_theme_saves_as_default(self):
        for invalid in (None, 'unknown'):
            self.settings = {} if invalid is None else {'theme': invalid}
            self.theme.set_theme(invalid)
            win = self.open()
            self.control(win, '保存').invoke()
            self.assertEqual(self.settings['theme'], 'a')

    def test_heading_opt_in_and_defaults_round_trip(self):
        for initial, checked in [(None, False), ('true', False), (1, False), (True, True)]:
            self.settings = {} if initial is None else {'show_character_heading': initial}
            win = self.open()
            toggle = self.control(win, '显示角色朝向（仅限游戏小地图设为『锁定方向』）')
            self.assertIs(toggle.options['variable'].get(), checked)
            toggle.invoke()
            self.control(win, '保存').invoke()
            self.assertIs(self.settings['show_character_heading'], not checked)


if __name__ == '__main__':
    unittest.main()
