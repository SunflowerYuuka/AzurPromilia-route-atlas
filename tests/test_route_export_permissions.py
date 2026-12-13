"""Headless regressions for a route ZIP / progress JSON that Explorer cannot open.

User report (Windows, app started elevated): a ZIP exported into ``K:`` shows
"需要读取权限" in Properties/Security and cannot be opened in Explorer.

Mechanism under test, without touching any real ACL, process or user file:

* ``tempfile.TemporaryDirectory`` creates its directory with mode ``0o700``.
  On Python 3.14 the Windows ``mkdir`` implementation maps that mode onto a
  *private* DACL (owner + SYSTEM + Administrators, user ACE marked protected)
  instead of letting the directory inherit the target folder's normal DACL.
* :meth:`routes.Library.export_zip` used to stage the package inside such a
  private directory and then ``os.replace`` it onto the chosen path.  A
  same-volume rename keeps the staged file's own DACL, so the exported ZIP
  carried the private staging directory's DACL instead of the target folder's.
  The fix creates the temporary package with ``mkstemp`` directly in the target
  folder, so it inherits that folder's normal permissions.

The tests below pin the accepted mechanism: a delegating ``os.replace`` spy
records the real source and destination and requires the source to be a
sibling of the target, the published ZIP itself to verify, no temporary entry
to survive a success or a failure, and the previously exported ZIP to stay
untouched when the rename is denied.  No ACL is weakened anywhere and no real
security descriptor is read.

The second half covers the export / preview / import round trip of the route
ZIP and of the exploration-progress JSON, whose ``app.export_exploration``
behavior stays unchanged.  Every test is headless: no Tk interpreter, no
dialogs, no GUI, no subprocess, no user file.
"""
import _tkinter
import errno
import os
import tempfile
import unittest
import zipfile
from pathlib import Path
from unittest.mock import Mock, patch

from PIL import Image

import exploration_transfer
import routes
from exploration import Exploration

SCENARIO = '用户报告：提权启动后导出到 K: 的路线 ZIP 在资源管理器里提示需要读取权限'
STAGING = '私有暂存目录 DACL 经同卷 rename 带到导出文件'
UNSTAGED = '临时包未在目标目录内创建，无法继承其普通权限'
UNWRITABLE = '目标目录不可写时应明确失败且不留下 ZIP'

try:
    from routes import Library
except ModuleNotFoundError as exc:  # pragma: no cover - routes has no heavy deps
    if exc.name != 'routes':
        raise
    Library = None

_ORIGINAL_CREATE = None


def _forbidden_create(*args, **kwargs):
    raise AssertionError('these tests must never start a Tk interpreter')


def setUpModule():
    global _ORIGINAL_CREATE
    _ORIGINAL_CREATE = _tkinter.create
    _tkinter.create = _forbidden_create


def tearDownModule():
    _tkinter.create = _ORIGINAL_CREATE


class _ReplaceSpy:
    """Delegating ``os.replace`` recorder: the real rename still happens.

    The original callable is captured before ``routes.os.replace`` is patched.
    ``routes.os is os``, so resolving ``os.replace`` inside ``__call__`` would
    find the spy itself and recurse.
    """

    def __init__(self):
        self.calls = []
        self.replace = os.replace

    def __call__(self, source, target):
        self.calls.append((Path(source), Path(target)))
        return self.replace(source, target)


class _RouteCase(unittest.TestCase):
    def setUp(self):
        self.assertIsNotNone(Library, '需要本地路线库')
        self.root = Path(self.enterContext(tempfile.TemporaryDirectory())).resolve()
        self.map = dict(id='region', version='v2', width=80, height=60)
        self.author = Library(self.root / 'author', self.map)
        self.reader = Library(self.root / 'reader', self.map)
        self.out = self.root / '导出'
        self.out.mkdir()
        self.route = dict(id='a', name='洞口', map=self.map.copy(), progress=[], points=[
            dict(id='p0', name='矿', type='resource', x=1, y=2, note='过桥', images=[])])
        for color in ('red', 'blue'):
            shot = self.root / f'{color}.png'
            Image.new('RGB', (2, 3), color).save(shot)
            self.route['points'][0]['images'].append(self.author.add_image(shot))
        self.author.save(self.route)
        self.zip = self.out / '路线.zip'

    def export(self):
        self.author.export_zip(self.route, self.zip)

    def leftover(self):
        return sorted(p.name for p in self.out.iterdir())

    def assertStrictZip(self, path):
        """A complete, readable package: local headers, members, central directory."""
        with zipfile.ZipFile(path) as archive:
            self.assertIsNone(archive.testzip())
            self.assertIn('manifest.json', archive.namelist())
        self.assertGreater(path.stat().st_size, 22)


class ExportStagingMechanism(_RouteCase):
    def test_package_is_created_in_the_target_folder_then_renamed_onto_it(self):
        """RED: a nested staging directory hands its private DACL to the renamed ZIP."""
        spy = _ReplaceSpy()
        with patch.object(routes.os, 'replace', spy):
            self.export()
        self.assertEqual(len(spy.calls), 1, f'[{STAGING}] 导出应恰好原子替换一次：{spy.calls!r}')
        source, target = spy.calls[0]
        self.assertEqual(target, self.zip)
        self.assertEqual(
            source.parent, self.out,
            f'[{STAGING}] os.replace 的来源 {source} 不在目标目录 {self.out} 下，而是嵌在'
            f'{source.parent} 里：tempfile.TemporaryDirectory 的 0o700 目录在 Windows 上拿的是'
            '受保护的私有 DACL，同卷 rename 保留它，导出 ZIP 因此只对提权进程可读，'
            '资源管理器提示“需要读取权限”。临时包必须在目标目录内直接用 mkstemp 或独占'
            '创建，使其继承该目录的普通权限。')
        self.assertStrictZip(self.zip)

    def test_export_is_a_single_atomic_package(self):
        self.export()
        self.assertStrictZip(self.zip)

    def test_replacing_an_existing_export_keeps_it_readable(self):
        self.zip.write_bytes(b'stale export')
        self.export()
        self.assertStrictZip(self.zip)

    def test_failed_packaging_leaves_no_zip_behind(self):
        """A failure inside packaging must not leave the target or a temp file."""
        original = routes.zipfile.ZipFile.writestr
        calls = []

        def flaky(archive, name, data, *args, **kwargs):
            calls.append(name)
            if len(calls) > 1:
                raise OSError(errno.EACCES, '写入临时包失败')
            return original(archive, name, data, *args, **kwargs)

        with patch.object(routes.zipfile.ZipFile, 'writestr', flaky):
            with self.assertRaises(OSError):
                self.author.export_zip(self.route, self.zip)
        self.assertEqual(self.leftover(), [],
                         f'[{UNWRITABLE}] 打包失败后目标目录仍有残留（半成品 ZIP 或临时文件）。')

    def test_unwritable_target_fails_cleanly_without_touching_previous_export(self):
        """Permission denied on replace must raise and leave the previous ZIP intact."""
        self.export()
        before = self.zip.read_bytes()

        def denied(source, target):
            raise PermissionError(errno.EACCES, '目标目录拒绝写入', str(source))

        with patch.object(routes.os, 'replace', denied):
            with self.assertRaises(OSError):
                self.author.export_zip(self.route, self.zip)
        self.assertEqual(self.zip.read_bytes(), before)
        self.assertEqual(self.leftover(), ['路线.zip'],
                         f'[{UNWRITABLE}] 原子替换被拒绝后目标目录多出了临时文件。')

    def test_staging_leftovers_are_cleaned_up_after_success(self):
        self.export()
        self.assertEqual(self.leftover(), ['路线.zip'],
                         f'[{UNSTAGED}] 导出成功后目标目录残留临时条目。')


class RouteZipRoundTrip(_RouteCase):
    def test_preview_then_import_reads_back_the_exported_route(self):
        self.export()
        summary = self.reader.preview_zip(self.zip)
        self.assertIn('洞口', summary)
        self.assertEqual(self.reader.all(), [])
        imported = self.reader.import_zip(self.zip)
        self.assertEqual([p['name'] for p in imported['points']], ['矿'])
        self.assertEqual(imported['map'], self.map)
        with Image.open(self.reader.image_path(imported['points'][0]['images'][0])) as im:
            self.assertEqual(im.convert('RGB').getpixel((0, 0)), (255, 0, 0))

    def test_exported_zip_opens_as_a_plain_stream(self):
        self.export()
        with self.zip.open('rb') as stream:
            with zipfile.ZipFile(stream) as archive:
                self.assertIsNone(archive.testzip())


class ExplorationExport(unittest.TestCase):
    def planner(self, directory):
        import app

        planner = app.App.__new__(app.App)
        planner.root = Mock()
        planner.root.winfo_exists.return_value = True
        planner.home = Mock()
        planner.home.winfo_exists.return_value = True
        planner.home.winfo_viewable.return_value = True
        planner.catalog = [{'id': 'area-a', 'version': '1', 'width': 10, 'height': 10,
                            'points': [{'id': 'p1'}, {'id': 'p2'}]}]
        planner.exploration = Exploration(Path(directory) / 'marks.sqlite')
        planner.draw = Mock()
        planner.refresh = Mock()
        planner.status = Mock()
        return planner

    def test_exported_json_reopens_and_imports(self):
        import app

        with tempfile.TemporaryDirectory() as tmp:
            planner = self.planner(tmp)
            planner.exploration.mark_many('area-a', ['p1'])
            target = Path(tmp) / 'progress.json'
            with (patch.object(app.filedialog, 'asksaveasfilename', return_value=str(target)),
                  patch.object(app.messagebox, 'showinfo'),
                  patch.object(app.error_log, 'show_error') as error):
                self.assertTrue(planner.export_exploration())
            error.assert_not_called()
            document = exploration_transfer.parse_document(target.read_text(encoding='utf-8'))
            self.assertEqual(document['areas'], [{'area': 'area-a', 'points': ['p1']}])
            self.assertNotIn(tmp, target.read_text(encoding='utf-8'))
            planner.exploration.change('area-a', 'p1', False)
            with (patch.object(app.filedialog, 'askopenfilename', return_value=str(target)),
                  patch.object(app.messagebox, 'askokcancel', return_value=True),
                  patch.object(app.messagebox, 'showinfo'),
                  patch.object(app.error_log, 'show_error') as error):
                self.assertTrue(planner.import_exploration())
            error.assert_not_called()
            self.assertEqual(planner.exploration.marked, {('area-a', 'p1')})

    def test_export_that_cannot_write_reports_and_returns_false(self):
        import app

        with tempfile.TemporaryDirectory() as tmp:
            planner = self.planner(tmp)
            target = Path(tmp) / 'progress.json'
            failure = PermissionError(errno.EACCES, '拒绝访问', str(target))
            with (patch.object(app.filedialog, 'asksaveasfilename', return_value=str(target)),
                  patch.object(Path, 'write_text', side_effect=failure),
                  patch.object(app.messagebox, 'showinfo') as info,
                  patch.object(app.error_log, 'show_error') as error):
                self.assertFalse(planner.export_exploration())
            error.assert_called_once()
            self.assertEqual(error.call_args.args[1], 'app.exploration.export')
            info.assert_not_called()
            self.assertFalse(target.exists())

    def test_import_reads_a_file_another_reader_still_holds_open(self):
        """Explorer may hold the exported JSON open; the import must still work."""
        import app

        with tempfile.TemporaryDirectory() as tmp:
            planner = self.planner(tmp)
            target = Path(tmp) / 'progress.json'
            target.write_text(exploration_transfer.dumps(
                exploration_transfer.build_document({('area-a', 'p2')})), encoding='utf-8')
            with target.open('rb'):
                with (patch.object(app.filedialog, 'askopenfilename', return_value=str(target)),
                      patch.object(app.messagebox, 'askokcancel', return_value=True),
                      patch.object(app.messagebox, 'showinfo') as info,
                      patch.object(app.error_log, 'show_error') as error):
                    self.assertTrue(planner.import_exploration())
            error.assert_not_called()
            info.assert_called_once()
            self.assertEqual(planner.exploration.marked, {('area-a', 'p2')})


if __name__ == '__main__':
    unittest.main()
