"""Local exploration marks, shared by routes from the same area."""
import sqlite3
from contextlib import closing, contextmanager


class Exploration:
    def __init__(self, path):
        self.path = path
        with closing(sqlite3.connect(path)) as db, db:
            db.execute('CREATE TABLE IF NOT EXISTS marks (area TEXT, point TEXT, source TEXT, PRIMARY KEY (area, point, source))')
            self.marked = set(db.execute('SELECT DISTINCT area, point FROM marks'))

    def contains(self, area, point):
        return (str(area), str(point)) in self.marked

    def contains_source(self, area, point, source):
        with closing(sqlite3.connect(self.path)) as db:
            return db.execute('SELECT 1 FROM marks WHERE area=? AND point=? AND source=?',
                              (str(area), str(point), source)).fetchone() is not None

    def mark_many(self, area, points):
        """Add manual flags for previously unmarked resources in one transaction."""
        keys = [(str(area), p) for p in dict.fromkeys(map(str, points))]
        if not keys:
            return 0
        added = 0
        with closing(sqlite3.connect(self.path)) as db, db:
            for key in keys:
                db.execute('INSERT OR IGNORE INTO marks SELECT ?, ?, \'manual\' '
                           'WHERE NOT EXISTS (SELECT 1 FROM marks WHERE area=? AND point=?)', (*key, *key))
                added += db.execute('SELECT changes()').fetchone()[0]
            existing = {tuple(row) for row in db.execute('SELECT DISTINCT area, point FROM marks WHERE area=?',
                                                          (str(area),))}
        for key in keys:
            if key in existing:
                self.marked.add(key)
            else:
                self.marked.discard(key)
        return added

    def clear_manual_many(self, area, points):
        """Remove manual marks for distinct point keys in one transaction."""
        keys = [(str(area), point) for point in dict.fromkeys(map(str, points))]
        if not keys:
            return 0
        with closing(sqlite3.connect(self.path)) as db, db:
            result = db.executemany(
                "DELETE FROM marks WHERE area=? AND point=? AND source='manual'", keys)
            remaining = {tuple(row) for row in db.execute(
                'SELECT DISTINCT area, point FROM marks WHERE ' +
                ' OR '.join('(area=? AND point=?)' for _ in keys),
                [part for key in keys for part in key])}
        for key in keys:
            if key in remaining:
                self.marked.add(key)
            else:
                self.marked.discard(key)
        return result.rowcount

    def clear_many(self, area, points):
        """Clear all sources for these points, returning the number of affected points."""
        keys = [(str(area), point) for point in dict.fromkeys(map(str, points))]
        if not keys:
            return 0
        with closing(sqlite3.connect(self.path)) as db, db:
            db.execute('BEGIN IMMEDIATE')
            count = sum(db.execute('DELETE FROM marks WHERE area=? AND point=?', key).rowcount > 0
                        for key in keys)
        self.marked.difference_update(keys)
        return count

    def change(self, area, point, value, source='manual'):
        with self.changing(area, point, value, source):
            pass

    @contextmanager
    def changing(self, area, point, value, source):
        key = (str(area), str(point))
        with closing(sqlite3.connect(self.path)) as db, db:
            if value:
                db.execute('INSERT OR IGNORE INTO marks VALUES (?, ?, ?)', (*key, source))
            elif source == 'manual':
                db.execute('DELETE FROM marks WHERE area=? AND point=?', key)
            else:
                db.execute('DELETE FROM marks WHERE area=? AND point=? AND source=?', (*key, source))
            marked = db.execute('SELECT 1 FROM marks WHERE area=? AND point=? LIMIT 1', key).fetchone()
            yield
        if marked:
            self.marked.add(key)
        else:
            self.marked.discard(key)
