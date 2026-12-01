import sqlite3
import tempfile
import tkinter as tk
import unittest
from contextlib import closing
from pathlib import Path
from unittest.mock import patch

import app
from exploration import Exploration


class RouteMarks(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.path = Path(temp.name)
        data = patch.object(app, 'DATA', self.path)
        data.start()
        self.addCleanup(data.stop)
        self.root = tk.Tk()
        self.addCleanup(self.root.destroy)
        self.planner = app.App(self.root)
        self.planner.search_catalog()
        self.home = self.planner.home
        self.area = self.home.area
        self.a, self.b = self.area['points'][:2]
        self.free = dict(self.a, type='waypoint', id='free')
        for p in (self.a, self.a, self.b, self.free):
            self.home._append(p)

    def test_draft_then_saved_route_preserves_progress(self):
        self.planner.mark_explored(self.area, self.a, True)
        self.home.refresh_explored()
        with patch('tkinter.messagebox.askyesno', return_value=False) as confirm:
            self.home.mark_route_button.invoke()
            prompt = confirm.call_args.args[1]
            for label in ('新增 1', '已有 1', '重复 1', '跳过 1'):
                self.assertIn(label, prompt)
        self.assertFalse(self.planner.is_explored(self.area, self.b))
        with patch('tkinter.messagebox.askyesno', return_value=True):
            self.home.mark_route_button.invoke()
        self.assertIn(self.b['id'], self.home.explored_ids)
        self.assertEqual(len(self.home.chosen), 4)
        self.planner.save_home_route(self.area, '保存路线', self.home.chosen)
        self.planner.mark_explored(self.area, self.b, False)
        with patch('tkinter.messagebox.askyesno', return_value=True):
            self.planner.mark_route_button.invoke()
        self.assertTrue(self.planner.is_explored(self.area, self.b))
        self.assertEqual(self.planner.route['progress'], [])
        self.assertFalse(self.planner.is_explored(self.area, self.free))

    def test_bulk_failure_rolls_back_disk_and_cache(self):
        dbpath = self.path / 'exploration.sqlite'
        with closing(sqlite3.connect(dbpath)) as db:
            db.execute('CREATE TRIGGER fail_second BEFORE INSERT ON marks WHEN (SELECT count(*) FROM marks) = 1 BEGIN SELECT RAISE(ABORT, \'full\'); END')
        with patch('tkinter.messagebox.askyesno', return_value=True), patch('tkinter.messagebox.showerror') as error:
            self.home.mark_route_button.invoke()
            self.assertTrue(error.called)
        for store in (Exploration(dbpath), self.planner.exploration):
            self.assertFalse(store.contains(self.area['id'], self.a['id']))
            self.assertFalse(store.contains(self.area['id'], self.b['id']))

    def test_route_save_failure_leaves_current_target_and_marks_intact(self):
        self.planner.create_catalog_route(self.area, '保存失败', [self.a])
        with patch.object(self.planner.lib, 'save', side_effect=OSError('disk full')):
            self.assertIn('失败', self.planner.progress('done'))
        self.assertEqual(self.planner.route['progress'], [])
        self.assertFalse(self.planner.is_explored(self.area, self.a))
        self.assertFalse(Exploration(self.path / 'exploration.sqlite').contains(self.area['id'], self.a['id']))
        self.planner.progress('done')
        self.assertTrue(self.planner.is_explored(self.area, self.a))

    def test_navigation_action_feedback_and_undo(self):
        self.planner.create_catalog_route(self.area, '导航', [self.a, self.b, self.free])
        with patch('overlay._keys_worker'), patch('overlay._tracking_worker'):
            self.planner.navigate(False)
            nav = self.planner.nav
            self.root.update()
            try:
                nav._act('done')
                self.assertTrue(self.planner.is_explored(self.area, self.a))
                texts = [nav.canvas.itemcget(i, 'text') for i in nav.canvas.find_all() if nav.canvas.type(i) == 'text']
                self.assertTrue(any('已探索' in text for text in texts), texts)
                nav._act('skip')
                nav._act('done')
                self.assertEqual(self.planner.route['progress'], ['done', 'skip', 'done'])
                self.assertFalse(self.planner.is_explored(self.area, self.free))
                self.assertFalse(self.planner.is_explored(self.area, self.b))
                for _ in range(3):
                    nav._act('undo')
                self.assertFalse(self.planner.is_explored(self.area, self.a))
            finally:
                nav.close()
