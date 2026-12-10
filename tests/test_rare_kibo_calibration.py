"""Synthetic tests for guided, local-only rare Kibo calibration creation.

No game art, screenshot, executable, or recording is stored in the repository:
every image and executable below is generated inside a temporary directory.
"""
import io
import json
import os
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch

import numpy as np

from PIL import Image


CLIENT = (640, 480)
VIEWPORT = (240, 150, 200, 140)
ICON = (300, 200, 24, 24)


def synthetic_screenshot(client=CLIENT, icon=ICON):
    """A flat synthetic client with one deliberately textured icon body."""
    width, height = client
    frame = np.full((height, width, 3), [18, 70, 48], np.uint8)
    x, y, w, h = icon
    rows, columns = np.indices((h, w))
    # Checker + stripes guarantee a high-variance, non-flat sample without art.
    frame[y:y+h, x:x+w] = np.stack(
        (120 + 100*(rows % 2), 40 + 180*(columns % 3 == 0), 90 + 120*((rows+columns) % 2)),
        axis=-1)
    return frame


def synthetic_executable(root):
    executable = Path(root)/'game'/'qa-game.exe'
    executable.parent.mkdir(parents=True, exist_ok=True)
    executable.write_bytes(b'MZ synthetic test executable')
    return executable


def icon_crop(screenshot, icon=ICON):
    x, y, w, h = icon
    return screenshot[y:y+h, x:x+w].copy()


def viewport_scene(screenshot, viewport=VIEWPORT, icon=ICON):
    vx, vy, vw, vh = viewport
    frame = np.full((vh, vw, 3), [18, 70, 48], np.uint8)
    x, y, w, h = icon
    frame[y-vy:y-vy+h, x-vx:x-vx+w] = icon_crop(screenshot, icon)
    return frame


class BuildTests(unittest.TestCase):
    def build(self, root, **overrides):
        from rare_kibo_calibration import build_calibration
        values = dict(client_size=CLIENT, screenshot=synthetic_screenshot(),
                      icon_box=ICON, viewport_box=VIEWPORT, window_title='QA Game',
                      window_executable=str(synthetic_executable(root)))
        values.update(overrides)
        return build_calibration(**values)

    def test_build_records_window_identity_viewport_and_one_bounded_template(self):
        with tempfile.TemporaryDirectory() as tmp:
            screenshot = synthetic_screenshot()
            before = screenshot.copy()
            draft = self.build(tmp, screenshot=screenshot)
        data = draft.data
        self.assertEqual(data['version'], 1)
        self.assertEqual(data['capture_mode'], 'foreground_compat')
        self.assertEqual(data['client_size'], [640, 480])
        self.assertEqual(data['window_title'], 'QA Game')
        self.assertEqual(data['window_executable'],
                         os.path.normcase(str(Path(tmp)/'game'/'qa-game.exe')))
        self.assertNotIn('minimap', data)
        self.assertEqual(data['viewport']['box'], [240, 150, 200, 140])
        self.assertEqual(data['viewport']['size'], [200, 140])
        template, = data['viewport']['templates']
        self.assertRegex(template['image'], r'^[^<>:"/\\|?*\x00-\x1f]+\.png$')
        self.assertEqual(template['max_error'], 8)
        self.assertTrue(template['positive_evidence'].strip())
        self.assertTrue(template['negative_evidence'].strip())
        self.assertEqual(draft.icon_name, template['image'])
        self.assertTrue(draft.icon_png.startswith(b'\x89PNG\r\n\x1a\n'))
        # The caller's screenshot is only read.
        self.assertTrue(np.array_equal(screenshot, before))
        # A pure draft is plain JSON-serializable data plus PNG bytes.
        self.assertLessEqual(len(json.dumps(data, ensure_ascii=False).encode('utf-8')), 16_384)

    def test_viewport_defaults_to_the_whole_client_when_within_limits(self):
        with tempfile.TemporaryDirectory() as tmp:
            draft = self.build(tmp, viewport_box=None)
        self.assertEqual(draft.data['viewport']['box'], [0, 0, 640, 480])

    def test_viewport_must_be_supplied_when_the_client_exceeds_scan_limits(self):
        screenshot = synthetic_screenshot(client=(1920, 1080), icon=(900, 500, 24, 24))
        with tempfile.TemporaryDirectory() as tmp:
            with self.assertRaises(ValueError):
                self.build(tmp, client_size=(1920, 1080), screenshot=screenshot,
                           icon_box=(900, 500, 24, 24), viewport_box=None)

    def test_rectangle_limits_are_enforced_before_anything_is_written(self):
        cases = {
            'client too small': dict(client_size=(39, 480), viewport_box=(0, 0, 39, 100)),
            'screenshot shape mismatch': dict(screenshot=np.zeros((480, 641, 3), np.uint8)),
            'icon outside screenshot': dict(icon_box=(630, 470, 24, 24)),
            'icon too narrow': dict(icon_box=(300, 200, 4, 24)),
            'icon too tall': dict(icon_box=(300, 200, 24, 97)),
            'icon outside viewport': dict(icon_box=(10, 10, 24, 24)),
            'negative icon origin': dict(icon_box=(-1, 0, 24, 24)),
            'viewport outside client': dict(viewport_box=(600, 400, 100, 100)),
            'viewport too wide': dict(viewport_box=(0, 0, 1025, 140)),
            'viewport too short': dict(viewport_box=(240, 150, 200, 39)),
            'viewport area too large': dict(viewport_box=(0, 0, 1000, 700), client_size=(1024, 768),
                                            screenshot=synthetic_screenshot(client=(1024, 768))),
        }
        with tempfile.TemporaryDirectory() as tmp:
            for name, changes in cases.items():
                with self.subTest(name=name), self.assertRaises(ValueError):
                    overrides = dict(changes)
                    overrides.setdefault('icon_box', ICON)
                    self.build(tmp, **overrides)

    def test_untextured_icon_sample_is_rejected(self):
        flat = np.full((480, 640, 3), [18, 70, 48], np.uint8)
        with tempfile.TemporaryDirectory() as tmp:
            with self.assertRaises(ValueError):
                self.build(tmp, screenshot=flat)

    def test_text_identity_and_max_error_are_restricted(self):
        with tempfile.TemporaryDirectory() as tmp:
            exe = str(synthetic_executable(tmp))
            cases = {
                'blank title': dict(window_title='   '),
                'long title': dict(window_title='x'*511),
                'nul title': dict(window_title='QA\0Game'),
                'relative executable': dict(window_executable='qa-game.exe'),
                'missing executable': dict(window_executable=str(Path(tmp)/'missing.exe')),
                'wrong executable suffix': dict(window_executable=str(Path(tmp)/'game'/'qa-game.txt')),
                'network executable': dict(window_executable=r'\\server\share\game.exe'),
                'max_error zero': dict(max_error=0),
                'max_error too high': dict(max_error=21),
                'max_error boolean': dict(max_error=True),
                'max_error text': dict(max_error='8'),
                'empty evidence': dict(positive_evidence=''),
                'long evidence': dict(negative_evidence='x'*300),
            }
            for name, changes in cases.items():
                with self.subTest(name=name), self.assertRaises(ValueError):
                    self.build(tmp, **changes)
            # A caller-supplied evidence pair is preserved verbatim.
            draft = self.build(tmp, window_executable=exe,
                               positive_evidence='用户确认：唯一稀有图标',
                               negative_evidence='用户确认：普通图标不作为目标')
        template, = draft.data['viewport']['templates']
        self.assertEqual(template['positive_evidence'], '用户确认：唯一稀有图标')
        self.assertEqual(template['negative_evidence'], '用户确认：普通图标不作为目标')


class SaveTests(unittest.TestCase):
    def create(self, root, destination=None, **overrides):
        from rare_kibo_calibration import create_calibration
        destination = Path(root)/'rare.json' if destination is None else destination
        values = dict(client_size=CLIENT, screenshot=synthetic_screenshot(),
                      icon_box=ICON, viewport_box=VIEWPORT, window_title='QA Game',
                      window_executable=str(synthetic_executable(root)))
        values.update(overrides)
        return create_calibration(destination, **values)

    def test_saved_calibration_loads_and_matches_the_sampled_icon(self):
        from rare_kibo import load_profile
        from rare_kibo_calibration import build_calibration
        with tempfile.TemporaryDirectory() as tmp:
            screenshot = synthetic_screenshot()
            path = self.create(tmp, screenshot=screenshot)
            text = path.read_text('utf-8')
            data = json.loads(text)
            # Only the JSON and its sibling PNG template are stored locally.
            self.assertEqual(sorted(p.name for p in Path(tmp).iterdir()),
                             sorted(['game', 'rare.json', data['viewport']['templates'][0]['image']]))
            self.assertEqual(data['capture_mode'], 'foreground_compat')
            self.assertIn(data['viewport']['templates'][0]['image'], text)
            profile = load_profile(path, viewport_only=True)
            self.assertEqual(profile.client_size, CLIENT)
            self.assertEqual(profile.window_title, 'QA Game')
            self.assertEqual(profile.viewport.size, (200, 140))
            self.assertIs(profile.viewport.match(viewport_scene(screenshot)), True)
            self.assertIs(profile.viewport.match(np.zeros((140, 200, 3), np.uint8)), False)
            # A different, synthetic icon in the same crop is not the target.
            other = screenshot.copy()
            rows, columns = np.indices((24, 24))
            other[200:224, 300:324] = np.stack(
                (30 + 4*rows, 200 + 2*columns, np.full((24, 24), 60)), axis=-1)
            self.assertIs(profile.viewport.match(viewport_scene(other)), False)

    def test_loading_still_rejects_hand_edited_out_of_bounds_or_invalid_files(self):
        from rare_kibo import load_profile
        with tempfile.TemporaryDirectory() as tmp:
            path = self.create(tmp)
            original = json.loads(path.read_text('utf-8'))
            mutants = {
                'viewport outside client': lambda d: d['viewport'].update(box=[500, 400, 200, 140]),
                'viewport size mismatch': lambda d: d['viewport'].update(size=[201, 140]),
                'viewport too large': lambda d: (d.update(client_size=[2000, 1500]),
                                                 d['viewport'].update(box=[0, 0, 1024, 900], size=[1024, 900])),
                'template escape': lambda d: d['viewport']['templates'][0].update(image='../rare.png'),
                'template absolute': lambda d: d['viewport']['templates'][0].update(image='C:/rare.png'),
                'max_error zero': lambda d: d['viewport']['templates'][0].update(max_error=0),
                'missing evidence': lambda d: d['viewport']['templates'][0].update(negative_evidence=''),
                'unsupported version': lambda d: d.update(version=2),
                'non foreground mode': lambda d: d.update(capture_mode='fixed'),
            }
            for name, mutate in mutants.items():
                with self.subTest(name=name):
                    data = json.loads(json.dumps(original))
                    mutate(data)
                    path.write_text(json.dumps(data), encoding='utf-8')
                    with self.assertRaises(ValueError):
                        load_profile(path)

    def test_save_rejects_non_local_or_non_json_destinations(self):
        with tempfile.TemporaryDirectory() as tmp:
            for name, destination in {
                'relative': Path('rare.json'),
                'wrong suffix': Path(tmp)/'rare.txt',
                'network share': Path(r'\\server\share\rare.json'),
                'ntfs stream': Path(tmp)/'rare.json:stream',
                'missing parent': Path(tmp)/'missing'/'rare.json',
            }.items():
                with self.subTest(name=name), self.assertRaises(ValueError):
                    self.create(tmp, destination=destination)

    def test_failed_validation_leaves_no_partial_files_and_no_temp_directory(self):
        from rare_kibo_calibration import build_calibration, save_calibration
        with tempfile.TemporaryDirectory() as tmp:
            draft = build_calibration(
                client_size=CLIENT, screenshot=synthetic_screenshot(), icon_box=ICON,
                viewport_box=VIEWPORT, window_title='QA Game',
                window_executable=str(synthetic_executable(tmp)))
            destination = Path(tmp)/'rare.json'
            with patch('rare_kibo.load_profile', side_effect=ValueError('rejected')):
                with self.assertRaises(ValueError):
                    save_calibration(destination, draft)
            self.assertFalse(destination.exists())
            self.assertEqual([p.name for p in Path(tmp).iterdir() if p.name.startswith('.rare-kibo-')], [])
            self.assertFalse(any(p.suffix == '.png' for p in Path(tmp).iterdir()))

    def test_failed_validation_does_not_overwrite_an_existing_calibration(self):
        from rare_kibo_calibration import build_calibration, save_calibration
        with tempfile.TemporaryDirectory() as tmp:
            destination = Path(tmp)/'rare.json'
            destination.write_bytes(b'{"sentinel": true}\n')
            draft = build_calibration(
                client_size=CLIENT, screenshot=synthetic_screenshot(), icon_box=ICON,
                viewport_box=VIEWPORT, window_title='QA Game',
                window_executable=str(synthetic_executable(tmp)))
            with patch('rare_kibo.load_profile', side_effect=ValueError('rejected')):
                with self.assertRaises(ValueError):
                    save_calibration(destination, draft)
            self.assertEqual(destination.read_bytes(), b'{"sentinel": true}\n')

    def test_a_replacement_calibration_is_validated_and_wins_atomically(self):
        from rare_kibo import load_profile
        with tempfile.TemporaryDirectory() as tmp:
            first = self.create(tmp)
            first_data = json.loads(first.read_text('utf-8'))
            other_icon = (300, 200, 20, 20)
            second = self.create(tmp, icon_box=other_icon)
            second_data = json.loads(second.read_text('utf-8'))
            self.assertNotEqual(first_data['viewport']['templates'][0]['image'],
                                second_data['viewport']['templates'][0]['image'])
            profile = load_profile(second, viewport_only=True)
            self.assertIs(profile.viewport.match(viewport_scene(synthetic_screenshot(), icon=other_icon)), True)

    def test_generated_icon_png_is_the_framed_body_and_nothing_else(self):
        from rare_kibo_calibration import build_calibration
        with tempfile.TemporaryDirectory() as tmp:
            screenshot = synthetic_screenshot()
            draft = build_calibration(
                client_size=CLIENT, screenshot=screenshot, icon_box=ICON,
                viewport_box=VIEWPORT, window_title='QA Game',
                window_executable=str(synthetic_executable(tmp)))
            image = Image.open(io.BytesIO(draft.icon_png))
            self.assertEqual(image.size, (24, 24))
            self.assertEqual(image.mode, 'RGBA')
            rgba = np.asarray(image)
            self.assertTrue(np.array_equal(rgba[:, :, :3], icon_crop(screenshot)))
            self.assertTrue(np.all(rgba[:, :, 3] == 255))
            self.assertNotIn('screenshot', draft.data)


if __name__ == '__main__':
    unittest.main()
