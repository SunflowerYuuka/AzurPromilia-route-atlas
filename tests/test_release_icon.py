import tempfile
import unittest
from pathlib import Path
from PIL import Image, ImageDraw

from tools.build_windows import create_windows_icon


class ReleaseIcon(unittest.TestCase):
    def test_icon_contains_readable_multiresolution_windows_images(self):
        with tempfile.TemporaryDirectory() as tmp:
            source = Path(tmp) / 'source.png'
            target = Path(tmp) / 'app.ico'
            image = Image.new('RGBA', (256,256), (0,0,0,0))
            ImageDraw.Draw(image).rounded_rectangle((36,36,220,220),radius=40,fill=(26,85,160,255))
            image.save(source)
            create_windows_icon(source,target)
            with Image.open(target) as icon:
                self.assertEqual(icon.format,'ICO')
                self.assertEqual(set(icon.ico.sizes()), {(16,16),(24,24),(32,32),(48,48),(64,64),(128,128),(256,256)})
                icon.load()
            self.assertTrue(target.is_file())
        with Image.open(Path(__file__).resolve().parents[1] / 'assets' / 'app-icon.ico') as icon:
            self.assertEqual(icon.format, 'ICO')
            self.assertEqual(set(icon.ico.sizes()), {(16,16),(24,24),(32,32),(48,48),(64,64),(128,128),(256,256)})
