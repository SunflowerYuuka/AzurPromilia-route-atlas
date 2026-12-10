import json
import tempfile
import unittest
from pathlib import Path

from exploration import Exploration


class ExportTest(unittest.TestCase):
    def test_export_groups_marked_points_with_schema_and_version(self):
        from exploration_transfer import SCHEMA, VERSION, build_document

        marked = {('area-b', 'p2'), ('area-a', 'p1'), ('area-a', 'p0'), ('area-b', 'p2')}

        self.assertEqual(build_document(marked), {
            'schema': SCHEMA,
            'version': VERSION,
            'areas': [
                {'area': 'area-a', 'points': ['p0', 'p1']},
                {'area': 'area-b', 'points': ['p2']},
            ],
        })

    def test_export_json_round_trips_through_parse_document(self):
        from exploration_transfer import build_document, dumps, parse_document

        marked = {('100000', 'transfer.1000001'), ('701001', 'kibo.1~2')}
        text = dumps(build_document(marked))

        self.assertEqual(parse_document(text), build_document(marked))
        self.assertNotIn('\\', text)
        self.assertNotIn('/', text)

    def test_export_reads_current_exploration_marked_data(self):
        from exploration_transfer import build_document

        with tempfile.TemporaryDirectory() as tmp:
            store = Exploration(Path(tmp) / 'marks.sqlite')
            store.mark_many('100000', ['a', 'b'])
            store.change('101000', 'c', True)

            document = build_document(store.marked)

        self.assertEqual(document['areas'], [
            {'area': '100000', 'points': ['a', 'b']},
            {'area': '101000', 'points': ['c']},
        ])


def pairs(items):
    return [(item.area, item.point) for item in items]


class PreviewTest(unittest.TestCase):
    known = {'area-a': {'p1', 'p2', 'new'}, 'area-b': {'x'}}

    def document(self, areas):
        from exploration_transfer import SCHEMA, VERSION
        return {'schema': SCHEMA, 'version': VERSION, 'areas': areas}

    def test_preview_classifies_new_and_existing_without_overwriting(self):
        from exploration_transfer import preview_import

        marked = {('area-a', 'p1'), ('area-a', 'p2')}
        preview = preview_import(marked, self.known, self.document([
            {'area': 'area-a', 'points': ['p1', 'new', 'new', 'p2']},
        ]))

        self.assertEqual(pairs(preview.new), [('area-a', 'new')])
        self.assertEqual(pairs(preview.existing), [('area-a', 'p1'), ('area-a', 'p2')])
        self.assertEqual(preview.new_count, 1)
        self.assertEqual(preview.existing_count, 2)
        self.assertEqual(preview.unknown_count, 0)
        self.assertEqual(preview.invalid_count, 0)

    def test_preview_reports_unknown_area_and_unknown_point(self):
        from exploration_transfer import preview_import

        preview = preview_import(set(), self.known, self.document([
            {'area': 'area-z', 'points': ['q']},
            {'area': 'area-a', 'points': ['missing']},
        ]))

        self.assertEqual(pairs(preview.unknown), [('area-z', 'q'), ('area-a', 'missing')])
        self.assertIn('未知区域', preview.unknown[0].reason)
        self.assertIn('未知点位', preview.unknown[1].reason)
        self.assertEqual(preview.new_count, 0)
        self.assertEqual(preview.existing_count, 0)

    def test_preview_reports_invalid_entries_and_keeps_confirmable_points(self):
        from exploration_transfer import preview_import

        preview = preview_import(set(), self.known, self.document([
            {'area': 'area-a', 'points': [123, '', 'bad/../path', 'new']},
            {'area': 7, 'points': []},
            {'area': 'area-a', 'points': 'nope'},
            {'points': []},
            'nope',
        ]))

        self.assertEqual(pairs(preview.new), [('area-a', 'new')])
        self.assertEqual(preview.invalid_count, 7)
        self.assertTrue(all(item.reason for item in preview.invalid))

    def test_preview_deduplicates_the_same_point_across_area_blocks(self):
        from exploration_transfer import preview_import

        preview = preview_import({('area-a', 'p1')}, self.known, self.document([
            {'area': 'area-a', 'points': ['new']},
            {'area': 'area-a', 'points': ['new', 'p1']},
        ]))

        self.assertEqual(pairs(preview.new), [('area-a', 'new')])
        self.assertEqual(pairs(preview.existing), [('area-a', 'p1')])

    def test_preview_accepts_text_and_does_not_mutate_marked(self):
        from exploration_transfer import dumps, preview_import

        marked = {('area-a', 'p1')}
        before = set(marked)
        text = dumps(self.document([{'area': 'area-a', 'points': ['new']}]))

        preview = preview_import(marked, self.known, text)

        self.assertEqual(pairs(preview.new), [('area-a', 'new')])
        self.assertEqual(marked, before)


class CommitTest(unittest.TestCase):
    known = {'area-a': {'p1', 'new', 'p2'}, 'area-b': {'x'}}

    def document(self, areas):
        from exploration_transfer import SCHEMA, VERSION
        return {'schema': SCHEMA, 'version': VERSION, 'areas': areas}

    def test_commit_merges_only_confirmable_new_points(self):
        from exploration_transfer import commit_import, preview_import

        with tempfile.TemporaryDirectory() as tmp:
            store = Exploration(Path(tmp) / 'marks.sqlite')
            store.mark_many('area-a', ['p1'])
            store.mark_many('area-b', ['keep', 'x'])
            preview = preview_import(store.marked, self.known, self.document([
                {'area': 'area-a', 'points': ['p1', 'new', 123]},
                {'area': 'area-b', 'points': ['x']},
                {'area': 'area-z', 'points': ['q']},
                {'area': 'area-a', 'points': ['missing']},
            ]))

            result = commit_import(store, preview)

            self.assertEqual(result.added, 1)
            self.assertEqual(result.existing, 2)
            self.assertEqual(result.unknown, 2)
            self.assertEqual(result.invalid, 1)
            self.assertEqual(store.marked,
                             {('area-a', 'p1'), ('area-a', 'new'), ('area-b', 'keep'), ('area-b', 'x')})
            self.assertEqual(Exploration(store.path).marked, store.marked)

    def test_commit_does_not_replace_an_existing_mark_from_another_source(self):
        from exploration_transfer import commit_import, preview_import

        with tempfile.TemporaryDirectory() as tmp:
            store = Exploration(Path(tmp) / 'marks.sqlite')
            store.change('area-a', 'p1', True, 'position')
            preview = preview_import(store.marked, self.known, self.document([
                {'area': 'area-a', 'points': ['p1', 'new']},
            ]))

            commit_import(store, preview)

            self.assertTrue(store.contains_source('area-a', 'p1', 'position'))
            self.assertFalse(store.contains_source('area-a', 'p1', 'manual'))
            self.assertTrue(store.contains_source('area-a', 'new', 'manual'))

    def test_reimporting_the_same_document_is_idempotent(self):
        from exploration_transfer import commit_import, dumps, preview_import

        with tempfile.TemporaryDirectory() as tmp:
            store = Exploration(Path(tmp) / 'marks.sqlite')
            document = dumps(self.document([{'area': 'area-a', 'points': ['new', 'p2']}]))

            first = commit_import(store, preview_import(store.marked, self.known, document))
            second_preview = preview_import(store.marked, self.known, document)
            second = commit_import(store, second_preview)

            self.assertEqual(first.added, 2)
            self.assertEqual(second.added, 0)
            self.assertEqual(second.existing, 2)
            self.assertEqual(store.marked, {('area-a', 'new'), ('area-a', 'p2')})

    def test_commit_of_an_empty_preview_changes_nothing(self):
        from exploration_transfer import commit_import, preview_import

        with tempfile.TemporaryDirectory() as tmp:
            store = Exploration(Path(tmp) / 'marks.sqlite')
            store.mark_many('area-a', ['p1'])
            preview = preview_import(store.marked, self.known, self.document([
                {'area': 'area-z', 'points': ['q']},
            ]))

            result = commit_import(store, preview)

            self.assertEqual(result.added, 0)
            self.assertEqual(store.marked, {('area-a', 'p1')})


class EnvelopeTest(unittest.TestCase):
    def test_malformed_json_is_rejected_with_a_readable_error(self):
        from exploration_transfer import TransferError, parse_document

        with self.assertRaises(TransferError) as caught:
            parse_document('{not json')

        self.assertIn('JSON', str(caught.exception))

    def test_wrong_schema_version_or_areas_shape_is_rejected(self):
        from exploration_transfer import SCHEMA, TransferError, parse_document

        for document in (
            {'schema': 'something-else', 'version': 1, 'areas': []},
            {'schema': SCHEMA, 'version': 2, 'areas': []},
            {'schema': SCHEMA, 'version': 1, 'areas': {}},
            {'schema': SCHEMA, 'version': 1, 'areas': [], 'path': r'C:\Users\me'},
        ):
            with self.subTest(document=document):
                with self.assertRaises(TransferError):
                    parse_document(json.dumps(document))

    def test_duplicate_json_keys_are_rejected(self):
        from exploration_transfer import TransferError, parse_document

        with self.assertRaises(TransferError) as caught:
            parse_document('{"schema":"x","schema":"y","version":1,"areas":[]}')

        self.assertIn('重复', str(caught.exception))

    def test_non_utf8_bytes_are_rejected(self):
        from exploration_transfer import TransferError, parse_document

        with self.assertRaises(TransferError):
            parse_document(b'\xff\xfe\x00')

    def test_empty_export_round_trips(self):
        from exploration_transfer import build_document, dumps, parse_document

        document = build_document(set())

        self.assertEqual(document['areas'], [])
        self.assertEqual(parse_document(dumps(document)), document)


class ReportTest(unittest.TestCase):
    def test_report_summarizes_counts_and_explains_skips(self):
        from exploration_transfer import format_report, preview_import

        preview = preview_import(
            {('area-a', 'p1')},
            {'area-a': {'p1', 'new'}, 'area-b': {'x'}},
            {'schema': 'azurpromilia.exploration', 'version': 1, 'areas': [
                {'area': 'area-a', 'points': ['p1', 'new', 123]},
                {'area': 'area-z', 'points': ['q']},
                {'area': 'area-b', 'points': ['missing']},
            ]})
        report = format_report(preview)

        self.assertIn('新增 1', report)
        self.assertIn('已有 1', report)
        self.assertIn('未知 2', report)
        self.assertIn('非法 1', report)
        self.assertIn('area-a / new', report)
        self.assertIn('area-z / q', report)
        self.assertIn('未知区域', report)
        self.assertIn('area-b / missing', report)
        self.assertIn('未知点位', report)

    def test_report_and_export_do_not_echo_paths_or_user_data(self):
        from exploration_transfer import build_document, dumps, format_report, preview_import

        preview = preview_import(set(), {}, {
            'schema': 'azurpromilia.exploration', 'version': 1, 'areas': [
                {'area': r'C:\Users\alice', 'points': []},
                {'area': 'area-a', 'points': [r'C:\Users\alice\secret.txt']},
            ]})
        report = format_report(preview)
        exported = dumps(build_document({('area-a', 'p1')}))

        self.assertEqual(preview.invalid_count, 2)
        for text in (report, exported):
            self.assertNotIn('alice', text)
            self.assertNotIn('C:\\', text)
            self.assertNotIn(str(Path.home()), text)
            self.assertNotIn(str(Path.cwd()), text)


if __name__ == '__main__':
    unittest.main()
