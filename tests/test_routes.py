import json
import tempfile
import unittest
from pathlib import Path
from zipfile import ZipFile

from PIL import Image

try:
    from routes import Library
except ModuleNotFoundError as exc:
    if exc.name != 'routes':
        raise
    Library = None


class RouteSharing(unittest.TestCase):
    def setUp(self):
        self.assertIsNotNone(Library, '需要本地路线库')
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name)
        self.map = dict(id='region', version='v2', width=80, height=60)
        self.author = Library(self.root / 'author', self.map)
        self.reader = Library(self.root / 'reader', self.map)
        self.zip = self.root / '路线.zip'
        self.route = dict(id='a', name='洞口', map=self.map.copy(), progress=['p1'], points=[
            dict(id=f'p{i}', name=name, type=kind, x=i, y=i + 1, note='过桥', images=[])
            for i, (name, kind) in enumerate([('矿', 'resource'), ('桥', 'waypoint'), ('草', 'resource')])])
        for color in ['red', 'blue']:
            file = self.root / f'private-{color}.png'
            Image.new('RGB', (2, 3), color).save(file)
            self.route['points'][1]['images'].append(self.author.add_image(file))
        self.author.save(self.route)
        self.author.export_zip(self.route, self.zip)

    def test_round_trip_order_progress_and_private_paths(self):
        with ZipFile(self.zip) as z:
            manifest = z.read('manifest.json').decode()
            self.assertNotIn('progress', manifest)
            self.assertNotIn('private-', str(z.namelist()) + manifest)
        self.assertIn('洞口', self.reader.preview_zip(self.zip))
        self.assertEqual(self.reader.all(), [])
        route = self.reader.import_zip(self.zip)
        self.assertEqual(route['progress'], [])
        self.assertEqual(route['map'], self.map)
        self.assertEqual([p['name'] for p in route['points']], ['矿', '桥', '草'])
        p = route['points'][1]
        self.assertEqual((p['type'], p['x'], p['y'], p['note']), ('waypoint', 1, 2, '过桥'))
        for path, want in zip(p['images'], [(255, 0, 0), (0, 0, 255)], strict=True):
            with Image.open(self.reader.image_path(path)) as im:
                self.assertEqual(im.convert('RGB').getpixel((0, 0)), want)
        route['progress'] = [p['id']]
        self.reader.save(route)
        another = self.reader.import_zip(self.zip)
        self.assertNotEqual(another['id'], route['id'])
        self.assertEqual(another['progress'], [])
        self.assertCountEqual(Library(self.root / 'reader', self.map).all(), [route, another])

    def write_manifest(self, version, **route_fields):
        route = dict(name='旧路线', map=self.map, points=[], **route_fields)
        with ZipFile(self.zip, 'w') as archive:
            archive.writestr('manifest.json', json.dumps(dict(version=version, route=route)))

    def test_v1_defaults_to_route_following(self):
        self.write_manifest(1)
        self.assertIn('路线跟随', self.reader.preview_zip(self.zip))
        self.assertEqual(self.reader.import_zip(self.zip).get('mode'), 'route_following')

    def test_legacy_local_read_does_not_rewrite_route(self):
        legacy = self.author.routes / 'legacy.json'
        raw = json.dumps(dict(id='old', name='旧路线', map=self.map, points=[], progress=[])).encode()
        legacy.write_bytes(raw)
        old = next(route for route in self.author.all() if route['id'] == 'old')
        self.assertEqual(old.get('mode'), 'route_following')
        self.assertEqual(legacy.read_bytes(), raw)
        with self.assertRaises(ValueError):
            self.author.save(dict(old, mode='unknown'))
        self.assertEqual(legacy.read_bytes(), raw)

    def test_v2_round_trips_both_modes_without_progress(self):
        for mode, label in [('route_following', '路线跟随'), ('target_navigation', '目标导航')]:
            with self.subTest(mode=mode):
                self.author.export_zip(dict(self.route, mode=mode), self.zip)
                with ZipFile(self.zip) as archive:
                    manifest = json.loads(archive.read('manifest.json'))
                self.assertEqual(manifest['version'], 2)
                self.assertEqual(manifest['route'].get('mode'), mode)
                self.assertNotIn('progress', manifest['route'])
                self.assertIn(label, self.reader.preview_zip(self.zip))
                route = self.reader.import_zip(self.zip)
                self.assertEqual(route.get('mode'), mode)
                self.assertEqual(route['progress'], [])
                self.assertEqual([p['id'] for p in route['points']], ['p0', 'p1', 'p2'])

    def test_v2_rejects_missing_or_unknown_mode(self):
        for fields in ({}, {'mode': 'unknown'}, {'mode': None}, {'mode': ['route_following']}):
            self.write_manifest(2, **fields)
            for method in (self.reader.preview_zip, self.reader.import_zip):
                with self.subTest(fields=fields, action=method.__name__), self.assertRaisesRegex(ValueError, '模式'):
                    method(self.zip)
        self.assertEqual(self.reader.all(), [])
        self.assertEqual(list(self.reader.images.iterdir()), [])

    def test_v1_rejects_nonlegacy_mode(self):
        for mode in ('target_navigation', 'unknown'):
            self.write_manifest(1, mode=mode)
            for method in (self.reader.preview_zip, self.reader.import_zip):
                with self.subTest(mode=mode, action=method.__name__), self.assertRaisesRegex(ValueError, '模式'):
                    method(self.zip)
        self.assertEqual(self.reader.all(), [])

    def test_reject_bad_archives_without_modifying_library(self):
        self.reader.import_zip(self.zip)
        before = self.reader.all()
        with ZipFile(self.zip) as z:
            entries = {name: z.read(name) for name in z.namelist()}
        image = next(name for name in entries if name.endswith('.png'))
        for case in ['missing', 'bad image', 'path', 'coordinate', 'version', 'unreferenced', 'broken zip']:
            with self.subTest(case=case):
                bad = dict(entries)
                manifest = json.loads(bad['manifest.json'])
                if case == 'missing':
                    del bad[image]
                elif case == 'bad image':
                    bad[image] = b'not an image'
                elif case == 'path':
                    bad['../outside.png'] = bad[image]
                elif case == 'unreferenced':
                    bad['images/extra.png'] = bad[image]
                elif case == 'coordinate':
                    manifest['route']['points'][0]['x'] = 80
                elif case == 'version':
                    manifest['version'] = 99
                bad['manifest.json'] = json.dumps(manifest)
                with ZipFile(self.zip, 'w') as z:
                    for key, value in bad.items():
                        z.writestr(key, value)
                if case == 'broken zip':
                    self.zip.write_bytes(b'bad')
                with self.assertRaises(ValueError):
                    self.reader.import_zip(self.zip)
                self.assertEqual(self.reader.all(), before)

    def test_custom_map_and_standard_map_mismatch(self):
        other = Library(self.root / 'other', dict(self.map, id='different'))
        with self.assertRaisesRegex(ValueError, 'region'):
            other.import_zip(self.zip)
        image = self.root / 'custom.png'
        Image.new('RGB', (80, 60), 'green').save(image)
        self.route['map']['image'] = self.author.add_image(image)
        self.author.export_zip(self.route, self.zip)
        imported = other.import_zip(self.zip)
        with Image.open(other.image_path(imported['map']['image'])) as im:
            self.assertEqual(im.size, (80, 60))

    def test_limits_file_count_and_image_dimensions_before_import(self):
        import io
        with ZipFile(self.zip) as z:
            entries = {name: z.read(name) for name in z.namelist()}
        with ZipFile(self.zip, 'a') as z:
            for index in range(257):
                z.writestr(f'images/extra-{index}.png', b'')
        with self.assertRaisesRegex(ValueError, '文件数'):
            self.reader.preview_zip(self.zip)
        stream = io.BytesIO()
        Image.new('1', (4001, 4000)).save(stream, 'PNG')
        entries[next(n for n in entries if n.endswith('.png'))] = stream.getvalue()
        with ZipFile(self.zip, 'w') as z:
            for name, data in entries.items():
                z.writestr(name, data)
        with self.assertRaisesRegex(ValueError, '尺寸'):
            self.reader.import_zip(self.zip)
        self.assertEqual(self.reader.all(), [])

    def test_local_image_and_path_validation(self):
        gif = self.root / 'x.gif'
        Image.new('RGB', (2, 2)).save(gif)
        with self.assertRaises(ValueError):
            self.author.add_image(gif)
        with self.assertRaises(ValueError):
            self.author.image_path('../outside.png')


if __name__ == '__main__':
    unittest.main()
