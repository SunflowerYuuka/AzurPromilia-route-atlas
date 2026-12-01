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
