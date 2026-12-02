import json
import tempfile
import unittest
from pathlib import Path

from tools.loftr_requirements_lock import load_lock, estimate_download


class LockTests(unittest.TestCase):
    def write(self, artifacts):
        d = tempfile.TemporaryDirectory()
        self.addCleanup(d.cleanup)
        p = Path(d.name) / 'lock.json'
        p.write_text(json.dumps({'format': 1, 'artifacts': artifacts}), encoding='utf-8')
        return p

    @staticmethod
    def artifact(name='pkg', version='1.0', url=None,
                 sha='a' * 64, size=123, source='pypi'):
        if url is None:
            url = 'https://files.pythonhosted.org/packages/aa/bb/' + 'c' * 60 + f'/{name}-{version}-py3-none-any.whl'
        return {'name': name, 'version': version, 'url': url, 'sha256': sha,
                'size': size, 'source': source}

    def test_parses_size_and_pinned_https_artifacts(self):
        lock = load_lock(self.write([self.artifact()]))
        self.assertEqual(lock[0].name, 'pkg')
        self.assertEqual(estimate_download(lock), 123)

    def test_rejects_duplicate_names(self):
        with self.assertRaisesRegex(ValueError, 'duplicate|重复'):
            load_lock(self.write([self.artifact(), self.artifact(version='2')]))

    def test_rejects_missing_package_name(self):
        item = self.artifact()
        del item['name']
        with self.assertRaises(ValueError):
            load_lock(self.write([item]))

    def test_rejects_malformed_sha256(self):
        with self.assertRaises(ValueError):
            load_lock(self.write([self.artifact(sha='xyz')]))

    def test_rejects_invalid_sizes(self):
        for size in (0, -1, 1.5, True, '123'):
            with self.subTest(size=size), self.assertRaises(ValueError):
                load_lock(self.write([self.artifact(size=size)]))

    def test_rejects_non_https_mirror(self):
        with self.assertRaisesRegex(ValueError, 'HTTPS'):
            load_lock(self.write([self.artifact()]), mirror_url='http://mirror.example/simple')

    def test_remaps_only_pypi_wheel_to_validated_mirror(self):
        lock = load_lock(self.write([self.artifact()]), mirror_url='https://mirror.example')
        self.assertEqual(lock[0].url, self.artifact()['url'].replace('files.pythonhosted.org', 'mirror.example'))

    def test_mirror_must_be_a_validated_origin_without_path(self):
        with self.assertRaises(ValueError):
            load_lock(self.write([self.artifact()]), mirror_url='https://mirror.example/not-a-pypi-index')

    def test_rejects_pypi_source_url_from_noncanonical_host(self):
        with self.assertRaises(ValueError):
            load_lock(self.write([self.artifact(url='https://evil.example/pkg.whl')]))

    def test_rejects_torch_mirror_remap(self):
        item = self.artifact('torch', '2.13.0+cu126',
                             'https://download.pytorch.org/whl/cu126/torch-2.13.0%2Bcu126-cp312-cp312-win_amd64.whl',
                             source='torch')
        with self.assertRaisesRegex(ValueError, 'mirror|官方|remap'):
            load_lock(self.write([item]), mirror_url='https://mirror.example')

    def test_rejects_checkpoint_mirror_remap(self):
        item = self.artifact('loftr-checkpoint', 'ccc5764ce31dc3f36622379a598f7bea239e2e44',
                             'https://huggingface.co/kornia/loftr/resolve/ccc5764ce31dc3f36622379a598f7bea239e2e44/weights_outdoor.ckpt',
                             source='checkpoint')
        with self.assertRaisesRegex(ValueError, 'mirror|固定|remap'):
            load_lock(self.write([item]), mirror_url='https://mirror.example')

    def test_rejects_forged_torch_host_even_without_mirror(self):
        item = self.artifact('torch', '2.13.0+cu126', 'https://evil.example/torch.whl', source='torch')
        with self.assertRaisesRegex(ValueError, 'official CUDA'):
            load_lock(self.write([item]))

    def test_estimate_download_sums_locked_bytes(self):
        lock = load_lock(self.write([self.artifact(size=123), self.artifact('other', size=456)]))
        self.assertEqual(estimate_download(lock), 579)

    def test_complete_lock_mirror_preserves_immutable_artifacts(self):
        path = Path(__file__).resolve().parents[1] / 'requirements-loftr-win.txt'
        for before, after in zip(load_lock(path), load_lock(path, 'https://mirror.example'), strict=True):
            if before.source == 'pypi':
                self.assertEqual(after.url, before.url.replace('files.pythonhosted.org', 'mirror.example'))
                self.assertEqual((after.sha256, after.size), (before.sha256, before.size))
            else:
                self.assertEqual(after, before)

    def test_reserved_names_cannot_be_marked_pypi(self):
        for name in ('torch', 'loftr-checkpoint', 'python-runtime'):
            with self.subTest(name=name), self.assertRaises(ValueError):
                load_lock(self.write([self.artifact(name)]))

    def test_python_runtime_is_full_official_31210_archive(self):
        lock_path = Path(__file__).resolve().parents[1] / 'requirements-loftr-win.txt'
        doc = json.loads(lock_path.read_text(encoding='utf-8'))
        python = next(row for row in doc['artifacts'] if row['name'] == 'python-runtime')
        self.assertEqual(python['name'], 'python-runtime')
        self.assertEqual(python['source'], 'python')
        self.assertEqual(python['url'], 'https://www.python.org/ftp/python/3.12.10/python-3.12.10-amd64.zip')
        self.assertEqual(python['sha256'], '8649692de846c56a7189d6dae5c322ab20deb1b5908b6f39426b62a36f39415d')
        self.assertEqual(python['size'], 32399361)
        import zipfile
        archive = Path(r'C:\Users\43578\AppData\Local\Temp\azur-full312-211b7603-fc2b-42d8-9760-730f1af024d2\python-3.12.10-amd64.zip')
        if archive.is_file():
            with zipfile.ZipFile(archive) as bundle:
                members = set(bundle.namelist())
            self.assertIn('Lib/tkinter/__init__.py', members)
            self.assertIn('tcl/tcl8.6/init.tcl', members)

    def test_lock_file_has_exact_runtime_and_immutable_sources(self):
        lock_path = Path(__file__).resolve().parents[1] / 'requirements-loftr-win.txt'
        records = load_lock(lock_path)
        self.assertGreater(len(records), 1)
        by_name = {r.name: r for r in records}
        self.assertIn('torch', by_name)
        self.assertIn('loftr-checkpoint', by_name)
        self.assertTrue(all(r.size > 0 and len(r.sha256) == 64 for r in records))
        self.assertIn('3.12.10-amd64.zip', lock_path.read_text(encoding='utf-8'))


if __name__ == '__main__':
    unittest.main()
