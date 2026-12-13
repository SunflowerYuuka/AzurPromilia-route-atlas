"""Exercise the actual home, planner, settings window and ZIP library on synthetic data."""
import json
import tempfile
import tkinter as tk
import unittest
import zipfile
from pathlib import Path
from tkinter import ttk
from unittest.mock import patch

from PIL import Image
import app


def children(parent):
    for w in parent.winfo_children():
        yield w
        yield from children(w)


class HomeActions(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.tmp = Path(temp.name)
        image = self.tmp / 'map.png'
        Image.new('RGB', (1000, 500), 'navy').save(image)
        (self.tmp / 'map-source.json').write_text('{"map_id":"base","version":"1"}')
        pin = dict(name='草', category='植物', id=11, x=140, y=30)
        areas = [dict(id=key, name=key, image=image, version='v', width=1000,
                      height=500, points=[pin]) for key in ('first', 'second')]
        self.data = self.tmp / 'isolated'
        self.root = tk.Tk()
        self.addCleanup(self.root.destroy)
        with patch.object(app, 'ASSETS', self.tmp), patch.object(app, 'DATA', self.data), patch('susu_data.areas', return_value=areas):
            self.a = app.App(self.root)
        self.a.search_catalog()
        self.w = self.a.home
        self.root.update()
        self.w.area_menu.current(1)
        self.w._switch()
        self.w._append(pin)
        self.w._append(dict(id='free', type='waypoint', category='自由点', name='桥', x=170.75, y=42.25))
        self.w._append(pin)
        self.w.route_name.set('  临时草稿  ')
        self.w.zoom = 1.5
        self.w.pan_x = 17
        self.w.route.selection_set(1)
        self.w._draw()

    def button(self, name, parent=None):
        parent = parent or self.w
        found = [w for w in children(parent) if w.winfo_toplevel() == parent
                 and isinstance(w, ttk.Button) and w.cget('text') == name]
        self.assertEqual(len(found), 1, name)
        return found[0]

    def draft(self):
        w = self.w
        return (w.area['id'], w.route_name.get(), w.route.get(0, 'end'), w.route.curselection(), w.zoom, w.pan_x, w.pan_y)

    def files(self):
        return {p.relative_to(self.data): p.read_bytes() for p in self.data.rglob('*') if p.is_file()}

    def test_toolbar_exports_current_area_mixed_order_without_selecting_or_saving(self):
        actions = [self.button(name) for name in ('导入ZIP', '导出ZIP', '导入探索进度',
                                                 '导出探索进度', '自定义地图规划器', '设置')]
        for button in actions:
            self.assertTrue(button.winfo_viewable())
            self.assertLess(button.winfo_rooty(), self.w.canvas.winfo_rooty())
        self.assertEqual(len({button.winfo_rooty() for button in actions}), 1)
        self.assertEqual([button.winfo_rootx() for button in actions], sorted(button.winfo_rootx() for button in actions))
        before = self.files(), self.draft(), self.a.route['id']
        target = self.tmp / 'export.zip'
        with patch('app.messagebox.askokcancel', return_value=True) as confirm, patch('app.filedialog.asksaveasfilename', return_value=target) as save:
            self.button('导出ZIP').invoke()
        self.assertIs(confirm.call_args.kwargs['parent'], self.w)
        self.assertIs(save.call_args.kwargs['parent'], self.w)
        with zipfile.ZipFile(target) as package:
            r = json.loads(package.read('manifest.json'))['route']
        self.assertEqual((r['map']['id'], r['name']), ('second', '临时草稿'))
        self.assertEqual([(p['type'], p.get('resource_id'), p['x'], p['y']) for p in r['points']],
                         [('resource', '11', 140, 30), ('waypoint', None, 170.75, 42.25), ('resource', '11', 140, 30)])
        self.assertEqual((self.files(), self.draft(), self.a.route['id']), before)
        self.w.area_menu.current(0)
        self.w._switch()
        self.assertTrue(self.button('导出ZIP').instate(['disabled']))

    def mode_control(self, parent, label):
        widgets = [w for w in children(parent) if w.winfo_toplevel() == parent]
        controls = [w for w in widgets if isinstance(w, ttk.Checkbutton) and w.cget('text') == '显示路线']
        self.assertEqual(len(controls), 1, '显示路线')
        self.assertTrue(any(w.cget('text') == label for w in widgets if isinstance(w, ttk.Label)), label)
        return controls[0]

    def test_legacy_picker_hides_mode_and_keeps_three_argument_callback(self):
        from susu_ui import choose_points
        saved = []
        picker = choose_points(self.root, [self.w.area], lambda area, name, points: saved.append((area, name, points)))
        self.addCleanup(picker.destroy)
        self.root.update()
        pin = self.w.area['points'][0]
        picker._append(pin)
        picker.route_name.set('旧版回调')
        self.assertFalse(any(isinstance(w, ttk.Checkbutton) and w.cget('text') == '显示路线' and w.winfo_viewable()
                             for w in children(picker)))
        self.button('创建路线', picker).invoke()
        self.assertEqual(saved, [(self.w.area, '旧版回调', [pin])])

    def test_toggle_preserves_order_and_updates_export_mode(self):
        control = self.mode_control(self.w, '路线跟随')
        self.assertTrue(control.instate(['selected']))
        self.assertTrue(self.w.canvas.find_withtag('route_line'))
        before = self.files(), self.draft()
        for checked, label, mode in [(False, '目标导航', 'target_navigation'), (True, '路线跟随', 'route_following')]:
            with self.subTest(mode=mode):
                control.invoke()
                self.assertEqual(control.instate(['selected']), checked)
                self.assertIs(self.mode_control(self.w, label), control)
                self.assertEqual(bool(self.w.canvas.find_withtag('route_line')), checked)
                target = self.tmp / 'export.zip'
                with patch('app.messagebox.askokcancel', return_value=True), patch('app.filedialog.asksaveasfilename', return_value=target):
                    self.button('导出ZIP').invoke()
                with zipfile.ZipFile(target) as package:
                    route = json.loads(package.read('manifest.json'))['route']
                self.assertEqual(route['mode'], mode)
                self.assertEqual([(p['type'], p['x']) for p in route['points']],
                                 [('resource', 140), ('waypoint', 170.75), ('resource', 140)])
                self.assertEqual((self.files(), self.draft()), before)

    def test_home_mode_survives_area_switch_and_reaches_create_and_launch(self):
        control = self.mode_control(self.w, '路线跟随')
        control.invoke()
        self.w.area_menu.current(0)
        self.w._switch()
        self.assertTrue(control.instate(['selected']))
        self.w.area_menu.current(1)
        self.w._switch()
        self.assertFalse(control.instate(['selected']))
        self.assertEqual(self.w.route.size(), 3)
        self.button('创建路线').invoke()
        self.assertEqual(self.a.route['mode'], 'target_navigation')
        self.a.search_catalog()
        with patch('overlay._keys_worker'), patch('overlay._tracking_worker'):
            self.button('开始导航').invoke()
            self.assertIsNotNone(self.a.nav)
            try:
                self.assertEqual(self.a.nav.route['mode'], 'target_navigation')
            finally:
                self.a.nav.close()

    def test_planner_toggle_preserves_order_progress_and_database(self):
        self.a.show_legacy()
        self.root.update()
        self.a.route['progress'] = ['done']
        self.a.save(1)
        control = self.mode_control(self.root, '路线跟随')
        before = [p['id'] for p in self.a.route['points']]
        db = self.files()[Path('exploration.sqlite')]
        self.assertTrue(self.a.canvas.find_withtag('route_line'))
        control.invoke()
        self.assertFalse(control.instate(['selected']))
        self.mode_control(self.root, '目标导航')
        self.assertFalse(self.a.canvas.find_withtag('route_line'))
        self.assertEqual(self.a.list.curselection(), (1,))
        saved, = self.a.lib.all()
        self.assertEqual(saved['mode'], 'target_navigation')
        self.assertEqual([p['id'] for p in saved['points']], before)
        self.assertEqual(saved['progress'], ['done'])
        self.assertEqual(self.files()[Path('exploration.sqlite')], db)
        target = self.tmp / 'planner.zip'
        with patch('app.messagebox.askokcancel', return_value=True), patch('app.filedialog.asksaveasfilename', return_value=target):
            self.button('导出 ZIP', self.root).invoke()
        with zipfile.ZipFile(target) as package:
            route = json.loads(package.read('manifest.json'))['route']
        self.assertEqual(route['mode'], 'target_navigation')
        self.assertEqual([p['id'] for p in route['points']], before)
        self.assertNotIn('progress', route)

    def test_import_shows_new_route_then_returns_to_intact_draft(self):
        package = self.tmp / 'import.zip'
        self.a.lib.export_zip(dict(self.a.route, name='来自 ZIP', mode='target_navigation'), package)
        before = self.draft()
        with patch('app.filedialog.askopenfilename', return_value=package) as choose, patch('app.messagebox.askokcancel', return_value=True) as confirm:
            self.button('导入ZIP').invoke()
        self.root.update()
        self.assertIs(choose.call_args.kwargs['parent'], self.w)
        self.assertIs(confirm.call_args.kwargs['parent'], self.w)
        self.assertIn('来自 ZIP', confirm.call_args.args[1])
        self.assertIn('目标导航', confirm.call_args.args[1])
        self.assertTrue(self.root.winfo_viewable())
        control = self.mode_control(self.root, '目标导航')
        self.assertFalse(control.instate(['selected']))
        self.assertFalse(self.a.canvas.find_withtag('route_line'))
        self.a.select(0)
        self.assertIs(self.mode_control(self.root, '路线跟随'), control)
        self.assertTrue(control.instate(['selected']))
        self.a.select(1)
        self.assertFalse(control.instate(['selected']))
        self.assertEqual(self.a.combo.get(), '来自 ZIP')
        self.assertEqual(len(self.a.lib.all()), 2)
        self.a.search_catalog()
        self.root.update()
        self.assertTrue(self.w.winfo_viewable())
        self.assertEqual(self.draft(), before)

    def test_cancel_and_invalid_archive_leave_files_and_ui_unchanged(self):
        pkg = self.tmp / 'valid.zip'
        self.a.lib.export_zip(self.a.route, pkg)
        invalid = self.tmp / 'invalid.zip'
        invalid.write_bytes(b'not zip')
        before = self.files(), self.draft(), self.a.route['id']
        for name, accepted, path in [('导入ZIP', False, ''), ('导入ZIP', False, pkg), ('导入ZIP', True, invalid), ('导出ZIP', False, ''), ('导出ZIP', True, '')]:
            with self.subTest(name=name, accepted=accepted, path=path), patch('app.filedialog.askopenfilename', return_value=path), patch('app.filedialog.asksaveasfilename', return_value=''), patch('app.messagebox.askokcancel', return_value=accepted), patch('app.messagebox.showerror') as error:
                self.button(name).invoke()
                if path == invalid:
                    self.assertIs(error.call_args.kwargs['parent'], self.w)
                self.assertEqual((self.files(), self.draft(), self.a.route['id']), before)
                self.assertTrue(self.w.winfo_viewable())
                self.assertEqual(len(self.a.items), 1)

    def test_settings_owned_by_home_cancel_then_save_shared_configuration(self):
        before = self.files(), self.draft()
        for save in (False, True):
            self.button('设置').invoke()
            self.root.update()
            win = self.w.grab_current()
            self.assertIsInstance(win, tk.Toplevel)
            self.assertEqual(str(win.transient()), str(self.w))
            tabs = next(w for w in children(win) if isinstance(w, ttk.Notebook))
            positioning = next(tab for tab in tabs.tabs() if tabs.tab(tab, 'text') == '取景与定位')
            tabs.select(positioning)
            entry = next(w for w in children(win.nametowidget(positioning)) if isinstance(w, ttk.Entry))
            entry.delete(0, 'end')
            entry.insert(0, '临时测试')
            if save:
                self.button('保存', win).invoke()
                self.assertEqual(json.loads(self.a.config_path.read_text('utf-8'))['game_title'], '临时测试')
            else:
                self.button('取消', win).invoke()
                self.assertEqual(self.files(), before[0])
            self.root.update()
            self.assertTrue(self.w.winfo_viewable())
            self.assertEqual(self.draft(), before[1])
