import sqlite3
import tempfile
import time
import tkinter as tk
import unittest
from contextlib import closing
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import Mock, patch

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
        self.enterContext(patch.object(self.planner, '_choose_live_target', side_effect=lambda _:
                                      Mock(hwnd=77, witness=SimpleNamespace(foreground_epoch=lambda *_: 1))))
        self.enterContext(patch('overlay._validate_capture'))  # uses injected crop contexts, not native capture
        self.planner.search_catalog()
        self.home = self.planner.home
        self.area = self.home.area
        self.a, self.b = self.area['points'][:2]
        self.free = dict(self.a, type='waypoint', id='free')
        for p in (self.a, self.a, self.b, self.free):
            self.home._append(p)

    def test_saved_route_unexplore_uses_catalog_symbols_and_preserves_progress(self):
        self.planner.create_catalog_route(self.area, '清除路线', [self.a, self.free, self.b])
        self.planner.exploration.mark_many(self.area['id'], [self.a['id'], self.b['id']])
        self.planner.route['progress'] = ['done']
        with patch('tkinter.messagebox.askyesno', return_value=True) as confirm:
            self.planner.mark_saved_route_unexplored()
        self.assertIn('共享', confirm.call_args.args[1])
        self.assertFalse(self.planner.is_explored(self.area, self.a))
        self.assertFalse(self.planner.is_explored(self.area, self.b))
        self.assertEqual(self.planner.route['progress'], ['done'])
        self.assertEqual(len(self.planner.route['points']), 3)
        self.assertEqual(self.planner.route['points'][1]['type'], 'waypoint')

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

    def feed_arrival(self, nav, point, start=0):
        from overlay import CaptureContext, TrackingResult
        context = CaptureContext(nav.target.hwnd, (40, 40), (0, 0, 40, 40), (0, 0), target=nav.target)
        for t in (start, start+.25, start+.5):
            sequence = (nav.last_sequence or 0)+1
            nav.results.put(TrackingResult((point['x'], point['y']), '已定位', 4, None, True, t, sequence,
                                           context=context, arrival_epoch=1))
            nav.root.after_cancel(nav.after_id)
            nav._tick()

    def test_automatic_arrival_does_not_write_exploration(self):
        from copy import deepcopy
        from routes import ROUTE_FOLLOWING, TARGET_NAVIGATION
        for mode in (ROUTE_FOLLOWING, TARGET_NAVIGATION):
            with self.subTest(mode=mode):
                self.planner.create_catalog_route(self.area, '导航', [self.a, self.b], mode)
                route = self.planner.route
                points = deepcopy(route['points'])
                zip_path = self.path / 'shared.zip'
                self.planner.lib.export_zip(route, zip_path)
                original_zip = zip_path.read_bytes()
                with patch('overlay._keys_worker'), patch('overlay._tracking_worker'):
                    self.planner.navigate(False)
                nav = self.planner.nav
                try:
                    self.feed_arrival(nav, self.a)
                    self.assertEqual(nav.session.index, 1)
                    self.feed_arrival(nav, self.b, 1)
                    self.assertEqual(nav.session.index, 2)
                    self.assertEqual(route['progress'], [])
                    saved = next(r for r in self.planner.lib.all() if r['id'] == route['id'])
                    self.assertEqual(saved['progress'], [])
                    self.assertEqual(route['points'], points)
                    self.assertEqual(zip_path.read_bytes(), original_zip)
                    for p in (self.a, self.b):
                        self.assertFalse(self.planner.is_explored(self.area, p))
                        self.assertFalse(Exploration(self.path / 'exploration.sqlite').contains(self.area['id'], p['id']))
                finally:
                    nav.close()
                with patch('overlay._keys_worker'), patch('overlay._tracking_worker'):
                    self.planner.navigate(False)
                self.addCleanup(self.planner.nav.close)
                self.assertEqual(self.planner.nav.session.index, 0)
                self.planner.nav.close()

    def test_manual_confirmation_and_undo_use_actual_target_after_automatic_arrivals(self):
        c = self.area['points'][2]
        self.planner.create_catalog_route(self.area, '混合导航', [self.a, self.b, c, self.free])
        with patch('overlay._keys_worker'), patch('overlay._tracking_worker'):
            self.planner.navigate(False)
        nav = self.planner.nav
        self.addCleanup(nav.close)
        self.feed_arrival(nav, self.a)
        self.feed_arrival(nav, self.b, 1)
        self.assertEqual(nav.session.index, 2)
        with patch.object(self.planner.lib, 'save', side_effect=OSError('disk full')):
            nav._act('done')
        self.assertEqual(nav.session.index, 2)
        self.assertFalse(self.planner.is_explored(self.area, c))
        nav._act('done')
        self.assertEqual(nav.session.index, 3)
        dbpath = self.path / 'exploration.sqlite'
        self.assertTrue(Exploration(dbpath).contains(self.area['id'], c['id']))
        self.assertEqual(self.planner.route['progress'], [None, None, 'done'])
        self.assertFalse(Exploration(dbpath).contains(self.area['id'], self.a['id']))
        self.assertFalse(Exploration(dbpath).contains(self.area['id'], self.b['id']))
        self.feed_arrival(nav, self.free, 2)
        self.assertEqual(nav.session.index, 4)
        nav._act('undo')  # Reverses the transient arrival at the free waypoint, not the manual transaction.
        self.assertEqual(nav.session.index, 3)
        self.assertTrue(Exploration(dbpath).contains(self.area['id'], c['id']))
        with patch.object(self.planner.lib, 'save', side_effect=OSError('disk full')):
            nav._act('undo')
        self.assertEqual(nav.session.index, 3)
        self.assertTrue(Exploration(dbpath).contains(self.area['id'], c['id']))
        nav._act('undo')
        self.assertEqual(nav.session.index, 2)
        self.assertFalse(Exploration(dbpath).contains(self.area['id'], c['id']))
        nav._act('undo')
        self.assertEqual(nav.session.index, 1)
        nav._act('skip')
        self.assertEqual(nav.session.index, 2)
        nav._act('undo')
        self.assertEqual(nav.session.index, 1)
        self.assertEqual(self.planner.route['progress'], [])

    def test_queued_manual_confirmation_cannot_apply_to_an_unshown_next_target(self):
        self.planner.create_catalog_route(self.area, '同时到达', [self.a, self.b])
        with patch('overlay._keys_worker'), patch('overlay._tracking_worker'):
            self.planner.navigate(False)
        nav = self.planner.nav
        self.addCleanup(nav.close)
        from overlay import CaptureContext, TrackingResult
        context = CaptureContext(nav.target.hwnd, (40, 40), (0, 0, 40, 40), (0, 0), target=nav.target)
        start = time.monotonic() - 1
        for sequence, t in enumerate((0, .25, .5), 1):
            if sequence == 3:
                nav._queue_action('done')
            nav.results.put(TrackingResult((self.a['x'], self.a['y']), '已定位', 4, start+t, True, t, sequence,
                                           context=context, arrival_epoch=1))
            nav.root.after_cancel(nav.after_id)
            nav._tick()
        self.assertEqual(nav.session.index, 1)
        self.assertTrue(self.planner.is_explored(self.area, self.a))
        self.assertFalse(self.planner.is_explored(self.area, self.b))

    def test_immediate_native_confirm_then_undo_reverses_that_confirmation(self):
        self.planner.create_catalog_route(self.area, '立即撤回', [self.a, self.b])
        with patch('overlay._keys_worker'), patch('overlay._tracking_worker'):
            self.planner.navigate(False)
        nav = self.planner.nav
        self.addCleanup(nav.close)
        nav._queue_action('done')
        nav._queue_action('undo')
        nav.root.after_cancel(nav.after_id)
        nav._tick()
        self.assertEqual(nav.session.index, 0)
        self.assertEqual(self.planner.route['progress'], [])
        self.assertFalse(self.planner.is_explored(self.area, self.a))
        nav._act('done')
        nav._act('done')
        nav._queue_action('undo')
        nav._queue_action('undo')
        nav._queue_action('undo')  # no valid step remains by the time this is drained
        nav._queue_action('done')  # stamped at completion, so cannot confirm restored A
        nav.root.after_cancel(nav.after_id)
        nav._tick()
        self.assertEqual(nav.session.index, 0)
        self.assertEqual(self.planner.route['progress'], [])
        self.assertFalse(self.planner.is_explored(self.area, self.a))
        self.assertFalse(self.planner.is_explored(self.area, self.b))

    def test_hidden_hud_undo_uses_latest_step_without_exposing_unseen_target_to_confirm(self):
        self.planner.create_catalog_route(self.area, '隐藏撤回', [self.a, self.b])
        with patch('overlay._keys_worker'), patch('overlay._tracking_worker'):
            self.planner.navigate(False)
        nav = self.planner.nav
        self.addCleanup(nav.close)
        nav._act('hide')
        nav._queue_action('done')
        nav.root.after_cancel(nav.after_id)
        nav._tick()
        self.assertEqual(nav.session.index, 1)
        nav._queue_action('done')  # B has never been displayed.
        nav._queue_action('undo')
        nav.root.after_cancel(nav.after_id)
        nav._tick()
        self.assertEqual(nav.session.index, 0)
        self.assertFalse(self.planner.is_explored(self.area, self.a))
        self.assertFalse(self.planner.is_explored(self.area, self.b))
        nav._act('hide')
        nav._act('done')
        nav._queue_action('undo')
        nav.close()
        nav._tick()
        self.assertEqual(self.planner.route['progress'], ['done'])
        self.assertTrue(self.planner.is_explored(self.area, self.a))
        with patch('overlay._keys_worker'), patch('overlay._tracking_worker'):
            self.planner.navigate(False)
        reopened = self.planner.nav
        self.addCleanup(reopened.close)
        reopened.root.after_cancel(reopened.after_id)
        reopened._tick()
        self.assertEqual(reopened.session.index, 1)
        self.assertTrue(self.planner.is_explored(self.area, self.a))

    def test_reopening_revisits_automatic_targets_without_erasing_saved_manual_mark(self):
        self.planner.create_catalog_route(self.area, '继续导航', [self.a, self.b])
        with patch('overlay._keys_worker'), patch('overlay._tracking_worker'):
            self.planner.navigate(False)
            nav = self.planner.nav
            self.addCleanup(nav.close)
            self.feed_arrival(nav, self.a)
            self.assertEqual(nav.session.index, 1)
            nav._act('done')
            self.assertTrue(self.planner.is_explored(self.area, self.b))
            nav.close()
            self.planner.navigate(False)
        nav = self.planner.nav
        self.addCleanup(nav.close)
        self.assertEqual(nav.session.index, 0)
        self.feed_arrival(nav, self.a)
        for action in ('skip', 'undo', 'done', 'undo'):
            nav._act(action)
            self.assertTrue(self.planner.is_explored(self.area, self.b))
            self.assertEqual(self.planner.route['progress'], [None, 'done'])
        self.planner.mark_explored(self.area, self.b, False)
        self.assertFalse(self.planner.is_explored(self.area, self.b))
        nav._act('done')
        self.assertEqual(nav.session.index, 2)
        self.assertTrue(self.planner.is_explored(self.area, self.b))
        nav._act('undo')
        self.assertEqual(nav.session.index, 1)
        self.assertFalse(self.planner.is_explored(self.area, self.b))
        self.assertEqual(self.planner.route['progress'], [None, 'done'])

    def test_planner_undo_reverses_latest_confirmation_in_a_sparse_gap(self):
        self.planner.create_catalog_route(self.area, '规划器撤回', [self.a, self.b])
        route = self.planner.route
        area_id = self.area['id']
        a_source, b_source = (f"{route['id']}/{p['id']}" for p in route['points'])
        db = Exploration(self.path / 'exploration.sqlite')
        with patch('overlay._keys_worker'), patch('overlay._tracking_worker'):
            self.planner.navigate(False)
        nav = self.planner.nav
        self.addCleanup(nav.close)
        self.feed_arrival(nav, self.a)
        self.assertEqual(nav.session.index, 1)
        nav._act('done')
        nav.close()
        self.assertEqual(route['progress'], [None, 'done'])
        self.assertFalse(db.contains_source(area_id, self.a['id'], a_source))
        self.assertTrue(db.contains_source(area_id, self.b['id'], b_source))

        self.planner.progress('done')
        self.assertEqual(route['progress'], ['done', 'done'])
        self.assertTrue(db.contains_source(area_id, self.a['id'], a_source))
        # Selecting A on the canvas must not discard its pending undo.
        a = route['points'][0]
        scale, left, top = self.planner.transform()
        click = SimpleNamespace(x=left + a['x']*scale, y=top + a['y']*scale)
        self.planner.press(click)
        self.planner.release(click)
        self.assertEqual(self.planner.index(), 0)
        self.planner.progress('undo')
        self.assertEqual(route['progress'], [None, 'done'])
        saved = next(r for r in self.planner.lib.all() if r['id'] == route['id'])
        self.assertEqual(saved['progress'], [None, 'done'])
        self.assertFalse(db.contains_source(area_id, self.a['id'], a_source))
        self.assertTrue(db.contains_source(area_id, self.b['id'], b_source))

        self.planner.progress('undo')  # No planner token remains for this sparse history.
        self.assertEqual(route['progress'], [None, 'done'])
        self.assertTrue(db.contains_source(area_id, self.b['id'], b_source))

    def test_planner_undo_does_not_guess_when_hud_fills_the_last_sparse_gap(self):
        c = self.area['points'][2]
        self.planner.create_catalog_route(self.area, '混合撤回', [self.a, self.b, c])
        route = self.planner.route
        area_id = self.area['id']
        sources = [f"{route['id']}/{p['id']}" for p in route['points']]
        db = Exploration(self.path / 'exploration.sqlite')
        with patch('overlay._keys_worker'), patch('overlay._tracking_worker'):
            self.planner.navigate(False)
            nav = self.planner.nav
            self.addCleanup(nav.close)
            self.feed_arrival(nav, self.a)
            self.feed_arrival(nav, self.b, 1)
            self.assertEqual(nav.session.index, 2)
            nav._act('done')
            nav.close()
            self.assertEqual(route['progress'], [None, None, 'done'])
            self.planner.progress('done')
            self.assertEqual(route['progress'], ['done', None, 'done'])
            self.planner.navigate(False)
        nav = self.planner.nav
        self.addCleanup(nav.close)
        self.assertEqual(nav.session.index, 1)
        nav._act('done')
        nav.close()
        self.assertEqual(route['progress'], ['done', 'done', 'done'])

        self.planner.progress('undo')
        self.assertEqual(route['progress'], ['done', 'done', 'done'])
        for p, source in zip((self.a, self.b, c), sources):
            self.assertTrue(db.contains_source(area_id, p['id'], source))

    def test_double_save_failure_reports_inconsistency_and_blocks_stale_progress(self):
        self.planner.create_catalog_route(self.area, '恢复证据', [self.a, self.b])
        route = self.planner.route
        dbpath = self.path / 'exploration.sqlite'
        # Defer the failure until SQLite commits, after the JSON replacement.
        connect = sqlite3.connect
        def fk_connect(*args, **kwargs):
            db = connect(*args, **kwargs)
            db.execute('PRAGMA foreign_keys=ON')
            return db
        with closing(connect(dbpath)) as db, db:
            db.executescript('CREATE TABLE expected (id INTEGER PRIMARY KEY); '
                             'CREATE TABLE deferred (id INTEGER REFERENCES expected(id) DEFERRABLE INITIALLY DEFERRED); '
                             'CREATE TRIGGER fail_commit AFTER INSERT ON marks BEGIN INSERT INTO deferred VALUES (1); END;')
        with patch('overlay._keys_worker'), patch('overlay._tracking_worker'):
            self.planner.navigate(False)
        nav = self.planner.nav
        self.addCleanup(nav.close)
        save = self.planner.lib.save
        attempts = []
        def fail_restore(value):
            attempts.append(value['progress'].copy())
            if len(attempts) == 2:
                raise OSError('rollback disk full')
            save(value)
        with patch.object(sqlite3, 'connect', side_effect=fk_connect), patch.object(self.planner.lib, 'save', side_effect=fail_restore):
            nav._act('done')
            self.assertIn('不一致', nav.feedback)
            self.assertIn('FOREIGN KEY constraint failed', nav.feedback)
            self.assertIn('rollback disk full', nav.feedback)
            nav._act('skip')
            nav._act('done')
            nav._act('undo')
            self.planner.progress('done')
            with patch('app.messagebox.askyesno', return_value=True):
                self.planner.reset()
            self.assertEqual(nav.session.index, 0)
            self.feed_arrival(nav, self.a)
            self.assertEqual(nav.session.index, 1)  # arrival itself remains read-only
            nav._act('undo')  # even transient manual actions are locked
            self.assertEqual(nav.session.index, 1)
            self.assertIn('不一致', nav.feedback)
        self.assertEqual(attempts, [['done'], []])
        self.assertEqual(route['progress'], [])
        self.assertEqual(next(r for r in self.planner.lib.all() if r['id'] == route['id'])['progress'], ['done'])
        self.assertFalse(Exploration(dbpath).contains(self.area['id'], self.a['id']))
        nav.close()
        with patch('overlay._keys_worker'), patch('overlay._tracking_worker'):
            self.planner.navigate(False)
        self.assertIsNone(self.planner.nav)
        self.assertIn('不一致', self.planner.status.get())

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
