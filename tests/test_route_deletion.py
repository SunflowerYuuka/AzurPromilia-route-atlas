"""Route archive and planner flow tests; no Tk interpreter or windows required."""
import hashlib
import json
import stat
import tempfile
import unittest
from contextlib import ExitStack
from pathlib import Path
from unittest.mock import Mock, patch

from PIL import Image

import app
from routes import Library, ROUTE_FOLLOWING


MAP = dict(id='fixture', version=1, width=900, height=400)
ARCHIVE = 'archived_routes'


def make_route(route_id, name='同名路线', *, images=()):
    return dict(id=route_id, name=name, mode=ROUTE_FOLLOWING, map=MAP.copy(),
                points=[dict(id='point', name='资源', type='resource', x=10, y=10,
                             note='沿岸', images=list(images))], progress=['done'])


class RouteDeletion(unittest.TestCase):
    def setUp(self):
        self.root = Path(self.enterContext(tempfile.TemporaryDirectory())).resolve()
        self.data = self.root / 'data'
        self.lib = Library(self.data, MAP)

    def planner(self):
        Image.new('RGB', (900, 400)).save(self.root / 'map.png')
        (self.root / 'map-source.json').write_text('{"map_id":"fixture","version":1}', encoding='utf-8')
        buttons = {}

        def button(_parent, *, text, command, **kwargs):
            widget = buttons[text] = Mock(command=command, options=kwargs)
            return widget

        with ExitStack() as mocks:
            mocks.enter_context(patch.object(app, 'DATA', self.data))
            mocks.enter_context(patch.object(app, 'ASSETS', self.root))
            mocks.enter_context(patch('susu_data.areas', return_value=[]))
            mocks.enter_context(patch.object(app, 'theme_manager'))
            mocks.enter_context(patch.object(app, 'HomeGlass'))
            mode_switch = Mock(winfo_class=lambda: 'TCheckbutton')
            mode_label = Mock(winfo_class=lambda: 'TLabel')
            mocks.enter_context(patch.object(app, 'RouteModeControl', return_value=Mock(
                winfo_children=lambda: [mode_switch, mode_label])))
            for kind in ('Frame', 'Canvas', 'Label', 'Listbox', 'StringVar'):
                mocks.enter_context(patch.object(app.tk, kind, side_effect=lambda *a, **k: Mock(
                    winfo_width=lambda: 1, winfo_height=lambda: 1, curselection=lambda: ())))
            for kind in ('Panedwindow', 'Frame', 'Label', 'Combobox'):
                mocks.enter_context(patch.object(app.ttk, kind, side_effect=lambda *a, **k: Mock()))
            mocks.enter_context(patch.object(app.ttk, 'Button', side_effect=button))
            root = Mock()
            root.winfo_screenwidth.return_value = 1920
            root.winfo_screenheight.return_value = 1080
            root.winfo_fpixels.return_value = 96
            self.window = root              # 供几何断言读取最后一次 geometry/minsize 调用
            planner = app.App(root)
        return planner, buttons

    def manifest(self, route_id):
        return self.lib.routes / (hashlib.sha256(route_id.encode()).hexdigest() + '.json')

    def test_planner_window_is_centred_on_the_screen_work_area(self):
        self.planner()
        # geometry_for(1920,1080) 给出 1160x750；默认居中偏移为 (1920-1160)//2、(1080-750)//2。
        self.assertEqual(self.window.geometry.call_args.args, ('1160x750+380+165',))
        self.assertEqual(self.window.minsize.call_args.args, (860, 580))

    def test_button_cancel_does_not_write_and_defaults_to_no(self):
        self.lib.save(make_route('keep'))
        (self.data / 'settings.json').write_text('{"active":"keep"}', encoding='utf-8')
        planner, buttons = self.planner()
        self.assertIn('删除路线', buttons, 'planner needs a standalone archive action')
        settings_before = planner.config_path.read_bytes()
        manifest_before = self.manifest('keep').read_bytes()
        with patch.object(app.messagebox, 'askyesno', return_value=False) as confirm:
            buttons['删除路线'].command()
        self.assertIn('同名路线', confirm.call_args.args[1])
        self.assertIn('进度', confirm.call_args.args[1])
        self.assertEqual(confirm.call_args.kwargs['default'], app.messagebox.NO)
        self.assertEqual(planner.config_path.read_bytes(), settings_before)
        self.assertEqual(self.manifest('keep').read_bytes(), manifest_before)
        self.assertFalse((self.data / ARCHIVE).exists())

    def test_only_selected_id_is_archived_with_exact_progress_bytes(self):
        image = self.lib.images / 'reference.png'
        Image.new('RGB', (4, 4), 'blue').save(image)
        image_before = image.read_bytes()
        for route_id in ('a', 'b', 'c'):
            self.lib.save(make_route(route_id, images=('images/reference.png',)))
        planner, buttons = self.planner()
        self.assertIn('删除路线', buttons)
        self.assertEqual([r['id'] for r in planner.items], ['c', 'b', 'a'])
        planner.select(1)
        selected = self.manifest('b')
        exact = b'  ' + selected.read_bytes() + b'\r\n'
        selected.write_bytes(exact)
        planner.exploration.change('fixture', 'resource', True, 'b/point')
        database_before = planner.exploration.path.read_bytes()
        planner.progress_errors = {'a': 'keep', 'b': 'discard'}
        planner.planner_undo = {'a': [(0, (None, False))], 'b': [(0, (None, False))]}
        planner.ambiguous_progress = {'a', 'b'}
        with patch.object(app.messagebox, 'askyesno', return_value=True):
            buttons['删除路线'].command()
        self.assertFalse(selected.exists())
        self.assertEqual([r['id'] for r in self.lib.all()], ['c', 'a'])
        self.assertEqual([r['id'] for r in planner.items], ['c', 'a'])
        self.assertEqual(planner.route['id'], 'a')
        self.assertEqual(planner.settings['active'], 'a')
        self.assertEqual(set(planner.progress_errors), {'a'})
        self.assertEqual(set(planner.planner_undo), {'a'})
        self.assertEqual(planner.ambiguous_progress, {'a'})
        backup, = (self.data / ARCHIVE).glob('*.json')
        self.assertIn(selected.stem, backup.name)
        self.assertEqual(backup.read_bytes(), exact)
        self.assertEqual(image.read_bytes(), image_before)
        self.assertEqual(planner.exploration.path.read_bytes(), database_before)
        self.assertTrue(planner.exploration.contains_source('fixture', 'resource', 'b/point'))
        with patch.object(app.messagebox, 'askyesno', return_value=True):
            buttons['删除路线'].command()
        self.assertEqual(planner.route['id'], 'c')

    def test_archive_uses_legacy_manifest_path_and_unique_suffix(self):
        source = self.lib.routes / 'legacy-name.json'
        raw = json.dumps(make_route('legacy'), indent=2).encode()
        self.assertTrue(hasattr(self.lib, 'archive_route'), 'archive API is not implemented')
        backups = []
        for _ in range(2):
            source.write_bytes(raw)
            backups.append(self.lib.archive_route('legacy'))
            self.assertEqual(self.lib.all(), [])
        self.assertNotEqual(*backups)
        for backup in backups:
            self.assertEqual(backup.parent, self.data / ARCHIVE)
            self.assertEqual(backup.read_bytes(), raw)

    def test_archive_rejects_legacy_route_after_edit_creates_second_manifest(self):
        legacy = self.lib.routes / 'legacy-name.json'
        legacy_bytes = json.dumps(make_route('legacy'), indent=2).encode('utf-8')
        legacy.write_bytes(legacy_bytes)
        route, = self.lib.all()
        route['name'] = 'Edited legacy route'
        self.lib.save(route)
        canonical = self.manifest('legacy')
        edited_bytes = canonical.read_bytes()
        self.assertEqual(json.loads(edited_bytes)['name'], 'Edited legacy route')

        with self.assertRaisesRegex(ValueError, '找不到唯一的路线清单，未归档任何路线'):
            self.lib.archive_route('legacy')

        self.assertEqual(legacy.read_bytes(), legacy_bytes)
        self.assertEqual(canonical.read_bytes(), edited_bytes)
        self.assertFalse((self.data / ARCHIVE).exists())

    def test_archive_rejects_non_regular_source_and_destination(self):
        self.assertTrue(hasattr(self.lib, 'archive_route'), 'archive API is not implemented')
        source = self.manifest('invalid')
        source.mkdir()
        with self.assertRaises((OSError, ValueError)):
            self.lib.archive_route('invalid')
        self.assertTrue(source.is_dir())
        source.rename(self.root / 'unused-fixture-directory')
        self.lib.save(make_route('invalid'))
        bad_dest = self.data / ARCHIVE
        bad_dest.write_bytes(b'untouched')
        with self.assertRaises((OSError, ValueError)):
            self.lib.archive_route('invalid')
        self.assertEqual(self.lib.all()[0]['id'], 'invalid')
        self.assertEqual(bad_dest.read_bytes(), b'untouched')

    def test_archive_rejects_aliased_paths_even_inside_library(self):
        self.assertTrue(hasattr(self.lib, 'archive_route'), 'archive API is not implemented')
        source = self.manifest('linked')
        local = self.lib.root / 'local-manifest.json'
        local.write_text(json.dumps(make_route('linked')), encoding='utf-8')
        try:
            source.symlink_to(local)
        except OSError as exc:
            self.skipTest(f'symlink creation unavailable: {exc}')
        with self.assertRaises((OSError, ValueError)):
            self.lib.archive_route('linked')
        self.assertTrue(source.is_symlink())
        source.rename(self.root / 'unused-fixture-link')
        self.lib.save(make_route('linked'))
        other = self.root / 'outside'
        other.mkdir()
        (self.data / ARCHIVE).symlink_to(other, target_is_directory=True)
        with self.assertRaises((OSError, ValueError)):
            self.lib.archive_route('linked')
        self.assertEqual(list(other.iterdir()), [])
        self.assertTrue(source.is_file())

    def test_move_failure_preserves_active_route_and_temporary_progress(self):
        self.lib.save(make_route('keep'))
        (self.data / 'settings.json').write_text('{"active":"keep"}', encoding='utf-8')
        planner, buttons = self.planner()
        self.assertIn('删除路线', buttons)
        current = planner.route
        planner.planner_undo['keep'] = [(0, (None, False))]
        settings_before = planner.config_path.read_bytes()
        manifest_before = self.manifest('keep').read_bytes()
        with (patch.object(app.messagebox, 'askyesno', return_value=True),
              patch.object(app.messagebox, 'showerror') as error,
              patch.object(Path, 'rename', side_effect=PermissionError('fixture move denied'))):
            buttons['删除路线'].command()
        error.assert_called_once()
        self.assertIs(planner.route, current)
        self.assertEqual(planner.items, [current])
        self.assertIn('keep', planner.planner_undo)
        self.assertEqual(planner.config_path.read_bytes(), settings_before)
        self.assertEqual(self.manifest('keep').read_bytes(), manifest_before)

    def test_archive_rejects_reparse_points_without_needing_link_privilege(self):
        self.lib.save(make_route('keep'))
        archive = self.data / ARCHIVE
        archive.mkdir()
        source = self.manifest('keep')
        original_lstat = Path.lstat
        for alias in (self.lib.routes, source, archive):
            with self.subTest(alias=alias.name):
                def lstat(path):
                    info = original_lstat(path)
                    if path == alias:
                        return Mock(st_mode=info.st_mode, st_file_attributes=stat.FILE_ATTRIBUTE_REPARSE_POINT)
                    return info

                with patch.object(Path, 'lstat', lstat), self.assertRaises(ValueError):
                    self.lib.archive_route('keep')
        self.assertTrue(source.is_file())
        self.assertEqual(list(archive.iterdir()), [])

    def test_navigation_blocks_archive_before_confirmation(self):
        self.lib.save(make_route('keep'))
        planner, buttons = self.planner()
        self.assertIn('删除路线', buttons)
        with (patch.object(app.messagebox, 'askokcancel', return_value=True),
              patch.object(planner, '_choose_live_target', return_value=Mock()),
              patch('overlay.Navigator') as nav,
              patch.object(app.messagebox, 'askyesno') as confirm):
            buttons['开始游戏导航'].command()
            buttons['删除路线'].state.assert_called_with(['disabled'])
            buttons['删除路线'].command()  # Even direct dispatch must not bypass the guard.
            confirm.assert_not_called()
            nav.call_args.args[5]()  # existing Navigator on_close callback
            buttons['删除路线'].state.assert_called_with(['!disabled'])
        self.assertEqual(planner.route['id'], 'keep')
        self.assertTrue(self.manifest('keep').is_file())
        self.assertFalse((self.data / ARCHIVE).exists())

    def test_last_route_is_empty_until_user_creates_or_imports(self):
        planner, buttons = self.planner()
        self.assertEqual(len(planner.items), 1, 'one-time example for a fresh library')
        self.assertIn('删除路线', buttons)
        package = self.root / 'share.zip'
        self.lib.export_zip(make_route('shared', '导入路线'), package)
        zip_before = package.read_bytes()
        with patch.object(app.messagebox, 'askyesno', return_value=True):
            buttons['删除路线'].command()
        self.assertIsNone(planner.route)
        self.assertEqual(planner.items, [])
        self.assertNotIn('active', planner.settings)
        self.assertEqual(self.lib.all(), [])
        planner.combo.set.assert_called_with('')
        for title in ('删除路线', '导出 ZIP', '编辑点位', '完成', '开始游戏导航', '整条路线标记已探索'):
            buttons[title].state.assert_called_with(['disabled'])
        for title in ('新建', '导入 ZIP', '素素地图 · 查找资源', '设置'):
            buttons[title].state.assert_not_called()
        with patch('susu_ui.choose_points', return_value=Mock()) as home:
            buttons['素素地图 · 查找资源'].command()
        home.assert_called_once()
        planner, buttons = self.planner()
        self.assertIsNone(planner.route)
        self.assertEqual(planner.items, [])
        with patch('point_editor.ask_route_name', return_value='新路线'):
            buttons['新建'].command()
        self.assertEqual(planner.route['name'], '新路线')
        buttons['删除路线'].state.assert_called_with(['!disabled'])
        with (patch.object(app.messagebox, 'askyesno', return_value=True),
              patch.object(app.filedialog, 'askopenfilename', return_value=package),
              patch.object(app.messagebox, 'askokcancel', return_value=True)):
            buttons['删除路线'].command()
            self.assertIsNone(planner.route)
            buttons['导入 ZIP'].command()
        self.assertEqual(planner.route['name'], '导入路线')
        self.assertEqual(planner.route['progress'], [])
        self.assertEqual(package.read_bytes(), zip_before)

    def test_unreadable_successor_leaves_current_route_and_manifest_untouched(self):
        image = self.lib.images / 'custom.png'
        Image.new('RGB', (900, 400)).save(image)
        self.lib.save(make_route('b'))
        custom = make_route('a')
        custom['map']['image'] = 'images/custom.png'
        self.lib.save(custom)
        for damage in ('absent', 'corrupt'):
            with self.subTest(damage=damage):
                if damage == 'absent':
                    image.rename(self.root / 'original-custom.png')
                else:
                    image.write_bytes(b'invalid image fixture')
                (self.data / 'settings.json').write_text('{"active":"b"}', encoding='utf-8')
                self.lib.save(make_route('b'))
                planner, buttons = self.planner()
                current = planner.route
                self.assertEqual(current['id'], 'b')
                settings = planner.config_path.read_bytes()
                active = self.manifest('b').read_bytes()
                planner.planner_undo['b'] = [(0, (None, False))]
                with (patch.object(app.messagebox, 'askyesno', return_value=True),
                      patch.object(app.messagebox, 'showerror') as error):
                    buttons['删除路线'].command()
                error.assert_called_once()
                self.assertIs(planner.route, current)
                self.assertEqual([r['id'] for r in planner.items], ['b', 'a'])
                self.assertIs(planner.img, planner.default_map)
                self.assertEqual(planner.settings['active'], 'b')
                self.assertIn('b', planner.planner_undo)
                self.assertEqual(planner.config_path.read_bytes(), settings)
                self.assertEqual(self.manifest('b').read_bytes(), active)
                self.assertFalse((self.data / ARCHIVE).exists())

    def test_settings_failure_after_archive_preserves_committed_view_and_warns(self):
        for has_successor in (True, False):
            with self.subTest(has_successor=has_successor):
                self.lib.save(make_route('b'))
                if has_successor:
                    self.lib.save(make_route('a'))
                (self.data / 'settings.json').write_text('{"active":"b"}', encoding='utf-8')
                planner, buttons = self.planner()
                planner.planner_undo['b'] = [(0, (None, False))]
                expected = ['a'] if has_successor else []
                with (patch.object(planner, 'save_settings', side_effect=OSError('fixture settings path denied')),
                      patch.object(app.messagebox, 'askyesno', return_value=True),
                      patch.object(app.messagebox, 'showwarning') as warning):
                    buttons['删除路线'].command()
                warning.assert_called_once()
                self.assertIn('已归档', warning.call_args.args[1])
                self.assertIn('设置', warning.call_args.args[1])
                self.assertFalse(self.manifest('b').exists())
                self.assertTrue(any((self.data / ARCHIVE).glob(f'{self.manifest("b").stem}-*.json')))
                self.assertEqual([r['id'] for r in self.lib.all()], expected)
                self.assertEqual([r['id'] for r in planner.items], expected)
                self.assertEqual(planner.settings.get('active'), 'a' if has_successor else None)
                self.assertNotIn('b', planner.planner_undo)
                if has_successor:
                    self.assertEqual(planner.route['id'], 'a')
                    planner.combo.current.assert_called_with(0)
                    # Leave only the last-route fixture for the next subtest.
                    self.lib.archive_route('a')
                else:
                    self.assertIsNone(planner.route)
                    buttons['删除路线'].state.assert_called_with(['disabled'])
                    restarted, _ = self.planner()
                    self.assertIsNone(restarted.route)

    def test_restart_with_persistent_settings_denial_never_rewrites_stale_active_id(self):
        stale = '{"active":"b"}'
        settings_path = self.data / 'settings.json'
        settings_path.write_text(stale, encoding='utf-8')
        self.lib.save(make_route('b'))
        manifest_bytes = self.manifest('b').read_bytes()
        backup = self.lib.archive_route('b')
        for expected in (None, 'a'):
            with self.subTest(expected=expected):
                if expected:
                    self.lib.save(make_route(expected))
                with patch.object(app.App, 'save_settings', side_effect=PermissionError('persistent denial')) as save:
                    restarted, buttons = self.planner()
                save.assert_not_called()
                self.assertEqual(restarted.settings.get('active'), expected)
                self.assertEqual(settings_path.read_text(encoding='utf-8'), stale)
                self.assertEqual(backup.read_bytes(), manifest_bytes)
                self.assertFalse(self.manifest('b').exists())
                if expected:
                    self.assertEqual([r['id'] for r in restarted.items], [expected])
                    self.assertEqual(restarted.route['id'], expected)
                    buttons['删除路线'].state.assert_called_with(['!disabled'])
                else:
                    self.assertEqual(restarted.items, [])
                    self.assertIsNone(restarted.route)
                    buttons['删除路线'].state.assert_called_with(['disabled'])

    def test_archive_presence_prevents_example_without_settings(self):
        (self.data / ARCHIVE).mkdir()
        planner, _ = self.planner()
        self.assertEqual(planner.items, [])
        self.assertIsNone(planner.route)

    def test_initialized_empty_legacy_library_does_not_seed_again(self):
        (self.data / 'settings.json').write_text('{"active":"stale"}', encoding='utf-8')
        planner, _ = self.planner()
        self.assertEqual(planner.items, [])
        self.assertNotIn('active', planner.settings)
