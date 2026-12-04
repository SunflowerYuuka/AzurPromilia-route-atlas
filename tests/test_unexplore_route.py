import sqlite3
import tempfile
import unittest
from contextlib import closing
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import Mock, patch

from exploration import Exploration


class ClearManualManyTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.path = Path(self.temp.name) / 'marks.sqlite'
        self.store = Exploration(self.path)

    def test_clears_distinct_manual_marks_only_and_updates_cache_after_commit(self):
        self.store.mark_many('area-1', ['a', 'b', 'c'])
        self.store.change('area-1', 'b', True, 'map-data')
        self.store.change('area-2', 'a', True)

        count = self.store.clear_manual_many('area-1', ['a', 'a', 'b', 'missing'])

        self.assertEqual(count, 2)
        self.assertFalse(self.store.contains('area-1', 'a'))
        self.assertTrue(self.store.contains('area-1', 'b'))  # map-data survives
        self.assertTrue(self.store.contains('area-1', 'c'))
        self.assertTrue(self.store.contains('area-2', 'a'))
        self.assertFalse(self.store.contains_source('area-1', 'a', 'manual'))
        self.assertTrue(self.store.contains_source('area-1', 'b', 'map-data'))
        self.assertEqual(Exploration(self.path).marked, {('area-1', 'b'), ('area-1', 'c'), ('area-2', 'a')})

    def test_zero_and_empty_inputs_are_noops(self):
        self.store.mark_many('area-1', ['a'])
        self.assertEqual(self.store.clear_manual_many('area-1', ['absent']), 0)
        self.assertEqual(self.store.clear_manual_many('area-1', []), 0)
        self.assertTrue(self.store.contains('area-1', 'a'))

    def test_rollback_leaves_disk_and_cache_unchanged(self):
        self.store.mark_many('area-1', ['a', 'b'])
        with closing(sqlite3.connect(self.path)) as db:
            db.execute("CREATE TRIGGER fail_second_delete BEFORE DELETE ON marks WHEN OLD.point='b' BEGIN SELECT RAISE(ABORT, 'blocked'); END")
        with self.assertRaises(sqlite3.IntegrityError):
            self.store.clear_manual_many('area-1', ['a', 'b'])
        self.assertTrue(self.store.contains('area-1', 'a'))
        self.assertTrue(self.store.contains('area-1', 'b'))
        self.assertEqual(Exploration(self.path).marked, {('area-1', 'a'), ('area-1', 'b')})


class UnexploreRouteHandlerTests(unittest.TestCase):
    def make_app(self):
        from app import App
        planner = App.__new__(App)
        planner.exploration = Exploration(Path(self.temp.name) / 'marks.sqlite')
        planner.home = None
        planner.draw = Mock()
        planner.status = SimpleNamespace(set=Mock())
        return planner

    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.area = {'id': 'area-1', 'points': [
            {'id': 'a', 'type': 'resource', 'name': 'A', 'x': 1, 'y': 1},
            {'id': 'b', 'type': 'resource', 'name': 'B', 'x': 2, 'y': 2}]}
        self.waypoint = {'id': 'w', 'type': 'waypoint'}

    def test_route_unexplore_skips_waypoints_and_duplicates_and_preserves_progress(self):
        planner = self.make_app()
        planner.exploration.mark_many('area-1', ['a', 'b'])
        route = {'map': self.area, 'name': 'loop', 'points': [self.area['points'][0], self.waypoint,
                 self.area['points'][0], self.area['points'][1]], 'progress': ['done']}
        parent = object()
        with patch('app.messagebox.askyesno', return_value=True) as confirm:
            count = planner.unmark_route('area-1', route['name'], route['points'], parent)
        self.assertEqual(count, 2)
        self.assertEqual(route['progress'], ['done'])
        self.assertIn('共享', confirm.call_args.args[1])
        self.assertFalse(planner.exploration.contains('area-1', 'a'))
        self.assertFalse(planner.exploration.contains('area-1', 'b'))
        self.assertEqual(planner.draw.call_count, 1)

    def test_cancel_and_zero_marks_do_not_change_state(self):
        planner = self.make_app()
        planner.exploration.mark_many('area-1', ['a'])
        with patch('app.messagebox.askyesno', return_value=False):
            self.assertEqual(planner.unmark_route('area-1', 'loop', [self.area['points'][0]], object()), 0)
        self.assertTrue(planner.exploration.contains('area-1', 'a'))
        with patch('app.messagebox.showinfo') as info:
            self.assertEqual(planner.unmark_route('area-1', 'empty', [self.waypoint], object()), 0)
        info.assert_called_once()

    def test_current_route_entry_point_uses_route_catalog_symbols(self):
        from app import App
        planner = App.__new__(App)
        planner.route = {'map': dict(self.area, version='v1', width=10, height=10), 'name': 'live',
                         'points': [self.area['points'][0]], 'progress': []}
        self.area.update(version='v1', width=10, height=10)
        planner.area_by_id = {'area-1': self.area}
        planner.unmark_route = Mock()
        planner.root = object()
        planner.mark_saved_route_unexplored()
        planner.unmark_route.assert_called_once_with('area-1', 'live', [self.area['points'][0]], planner.root)


if __name__ == '__main__':
    unittest.main()
