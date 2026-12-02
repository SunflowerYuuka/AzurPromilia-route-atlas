"""Exercise the real PowerShell 5.1 UI without installing software or using a GPU."""
import base64
import hashlib
import json
import os
from pathlib import Path
import subprocess
import tempfile
import unittest


SCRIPT = Path(__file__).resolve().parents[1] / 'Install-LoFTR.ps1'


@unittest.skipUnless(os.name == 'nt', 'Windows PowerShell installer')
class InstallerChoices(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.profile = Path(self.tmp.name)

    def launch(self, gpu, answers='', args='', script=SCRIPT, preset=False, prelude=''):
        cmd = ("[Console]::OutputEncoding=[Text.UTF8Encoding]::new($false); "
               "$env:USERPROFILE=$env:TEST_USER; function Get-CimInstance { " + gpu + " }; " +
               prelude + "; & $env:SCRIPT " + args + "; if (!$?) {exit 1}; exit $LASTEXITCODE")
        run = subprocess.run(['powershell.exe', '-NoProfile', '-ExecutionPolicy', 'Bypass',
                              '-OutputFormat', 'Text', '-EncodedCommand', base64.b64encode(cmd.encode('utf-16le')).decode()],
                             input=answers, encoding='utf-8', errors='replace', capture_output=True,
                             env=dict(os.environ, SCRIPT=str(script), LOCALAPPDATA=self.tmp.name,
                                      TEST_USER=str(self.profile / 'user')), timeout=25)
        self.assertEqual(run.returncode, 0, run.stderr + run.stdout)
        if not preset:
            self.assertEqual(list(self.profile.iterdir()), [])
        return run.stdout

    def test_unknown_gpu_requires_choice_not_silent_cuda(self):
        text = self.launch("throw 'CIM disabled'", '\n0\n')
        self.assertIn('unknown', text.lower())
        self.assertNotIn('Type INSTALL', text)
        self.assertNotIn('Maximum download:', text)

    def test_non_nvidia_recommends_cpu_plan_only(self):
        text = self.launch("[pscustomobject]@{PNPDeviceID='PCI\\VEN_8086&DEV_1234'; Name='Intel Graphics'}", '\n\nNO\n')
        self.assertIn('Profile: CPU', text)
        self.assertIn('/whl/cpu/', text)
        self.assertNotIn('/whl/cu126/', text)
        self.assertIn('SHA256', text)

    def test_external_check_cancel_is_read_only(self):
        text = self.launch("throw 'CIM disabled'", '3\n\n0\n')
        self.assertIn('检查我已有的 Python 环境（已有 AI/Conda/PyTorch 环境的用户；只检查，不安装或修改包）', text)
        self.assertIn('python.exe', text)
        self.assertNotIn('Type INSTALL', text)

    def test_only_verified_cache_bytes_reduce_network_estimate(self):
        script = self.profile / 'Setup.ps1'
        script.write_bytes(SCRIPT.read_bytes())
        lockfile = SCRIPT.with_name('requirements-loftr-cpu-win.txt')
        doc = json.loads(lockfile.read_bytes())
        item = next(row for row in doc['artifacts'] if row['name'] == 'numpy')
        item.update(size=4, sha256=hashlib.sha256(b'data').hexdigest())
        (self.profile / lockfile.name).write_text(json.dumps(doc), encoding='utf-8')
        cache = self.profile / 'AzurPromiliaNavigator-LoFTR' / 'runtime' / 'cache'
        cache.mkdir(parents=True)
        for data, expected in [(b'data', 4), (b'xxxx', 0)]:
            (cache / (item['sha256'] + '.part')).write_bytes(data)
            text = self.launch("throw 'offline'", args='-Device cpu -DryRun', script=script, preset=True)
            self.assertIn('Verify cache numpy:', text)
            self.assertIn(f'Verified cache: {expected} bytes', text)
            self.assertEqual((cache / (item['sha256'] + '.part')).read_bytes(), data)

    def test_known_checkpoint_reduces_download_not_private_cache_disk_budget(self):
        script = self.profile / 'Setup.ps1'
        script.write_bytes(SCRIPT.read_bytes())
        doc = json.loads(SCRIPT.with_name('requirements-loftr-cpu-win.txt').read_bytes())
        item = next(row for row in doc['artifacts'] if row['source'] == 'checkpoint')
        item.update(size=5, sha256=hashlib.sha256(b'model').hexdigest())
        script.with_name('requirements-loftr-cpu-win.txt').write_text(json.dumps(doc), encoding='utf-8')
        weights = self.profile / 'user/.cache/torch/hub/checkpoints/loftr_outdoor.ckpt'
        weights.parent.mkdir(parents=True)
        for payload, expected in [(b'xxxxx', 0), (b'model', 5)]:
            weights.write_bytes(payload)
            text = self.launch("throw 'offline'", args='-Device cpu -DryRun', script=script, preset=True)
            self.assertIn(f'Local checkpoint import: {expected} bytes', text)
            self.assertIn('Verified cache: 0 bytes', text)
            self.assertIn(f'remaining download: {sum(row["size"] for row in doc["artifacts"]) - expected:,} bytes', text)
            self.assertEqual(weights.read_bytes(), payload)
            self.assertFalse((self.profile / 'AzurPromiliaNavigator-LoFTR').exists())
        text = self.launch("throw 'offline'", '1\nNO\n', args='-Device cpu -PythonSource official', script=script, preset=True)
        self.assertNotIn('[2] HF-Mirror', text)
        self.assertIn('Type INSTALL', text)
        os.link(weights, self.profile / 'alias.ckpt')
        text = self.launch("throw 'offline'", args='-Device cpu -DryRun', script=script, preset=True)
        self.assertIn('Local checkpoint import: 0 bytes', text)

    def test_display_adapter_and_driver_both_required_for_recommendation(self):
        source = SCRIPT.read_text(encoding='utf-8-sig')
        for version, expected in [('600.1', 'cuda'), ('528.33', 'unknown'), ('520.1', 'cpu')]:
            with self.subTest(version=version):
                script = self.profile / 'Setup.ps1'
                script.write_text(source.replace('$versions = @(Get-DriverVersions)',
                                                 f"$versions = @([version]'{version}')"), encoding='utf-8-sig')
                text = self.launch("[pscustomobject]@{PNPDeviceID='PCI\\VEN_10DE&DEV_ABCD'}", '0\n',
                                   script=script, preset=True)
                self.assertIn('预检：' + expected, text)
                self.assertNotIn('Type INSTALL', text)

    def test_legacy_private_runtime_reuses_only_after_successful_probe(self):
        runtime = self.profile / 'AzurPromiliaNavigator-LoFTR' / 'runtime'
        build = 'build-' + 'a' * 32
        (runtime / 'builds' / build).mkdir(parents=True)
        (runtime / 'builds' / build / 'python.exe').touch()
        (runtime / 'active.json').write_text(json.dumps(dict(format=1, build=build,
            lock_sha256='00aca214ba886c4d505606f23e168cf2f0e7d9c3222446185f2cd99966408828')))
        # Replace only the actual process boundary; assert isolated arguments + launch target.
        script = self.profile / 'Setup.ps1'
        (self.profile / 'tools').mkdir()
        (self.profile / 'tools' / 'loftr_env_probe.py').touch()
        (self.profile / 'AzurPromilia-LoFTR-Trial.exe').touch()
        source = SCRIPT.read_text(encoding='utf-8-sig')
        for rc, expected in [(0, True), (10, True), (1, False)]:
            script.write_text(source.replace('& $Python @argv | Out-Host',
                              f'Write-Host "PROBE:$argv"; $global:LASTEXITCODE={rc}'), encoding='utf-8-sig')
            text = self.launch("throw 'no GPU query'", '1\n' if expected else '0\n', script=script,
                               preset=True, prelude='function Start-Process {param($FilePath) Write-Host "LAUNCH:$FilePath"}')
            self.assertIn('PROBE:-I -S -B -X utf8', text)
            self.assertIn('--mode active --root', text)
            self.assertEqual('LAUNCH:' in text, expected)
            self.assertNotIn('Maximum download:', text)

    def test_mirror_menu_uses_only_pypi_index_and_does_not_imply_consent(self):
        for answer, expected in [('1', None), ('2', 'tuna.tsinghua'),
                                 ('3', 'mirrors.ustc.edu.cn'), ('4', 'mirrors.aliyun.com'),
                                 ('5', 'repo.huaweicloud.com'),
                                 ('6\nhttps://example.org/pypi/simple/', 'example.org'),
                                 ('https://example.net/simple/', 'example.net')]:
            with self.subTest(answer=answer):
                text = self.launch("throw 'offline'", answer + '\n\n', '-Device cpu -CheckpointSource official -PythonSource official')
                self.assertIn('[2] 清华 TUNA', text)
                if expected:
                    self.assertIn('Ordinary PyPI wheels ONLY use https://', text)
                    self.assertIn(expected, text)
                else:
                    self.assertNotIn('Ordinary PyPI wheels ONLY use', text)
                self.assertIn('Cancelled; no changes.', text)

    def test_checkpoint_menu_is_separate_from_package_mirror_and_consent(self):
        for num, source in [('1', 'official'), ('2', 'hf-mirror'), ('3', 'official-then-hf-mirror'),
                            ('4', 'cvut'), ('5', 'official-then-cvut')]:
            text = self.launch("throw 'offline'", '2\n' + num + '\nNO\n', '-Device cpu -PythonSource official')
            self.assertIn('Ordinary PyPI wheels ONLY use https://pypi.tuna.tsinghua.edu.cn/simple/', text)
            self.assertIn('Checkpoint source: ' + source, text)
            self.assertIn('[2] HF-Mirror', text)
            self.assertIn('Cancelled; no changes.', text)

    def test_dash_y_is_interactive_consent_only(self):
        script = self.profile / 'Setup.ps1'
        lock = SCRIPT.with_name('requirements-loftr-cpu-win.txt')
        script.with_name(lock.name).write_bytes(lock.read_bytes())
        # Stop at the first post-confirmation statement; no network or real installation.
        source = SCRIPT.read_text(encoding='utf-8-sig').replace(
            '[Net.ServicePointManager]::SecurityProtocol = [Net.SecurityProtocolType]::Tls12',
            "Write-Host 'CONSENT ACCEPTED'; exit 0")
        script.write_text(source, encoding='utf-8-sig')
        text = self.launch("throw 'offline'", '1\n1\n1\n -Y \n', '-Device cpu', script=script, preset=True)
        self.assertIn('CONSENT ACCEPTED', text)
        self.assertNotIn('Cancelled; no changes.', text)

    def test_bootstrap_cache_and_network_only_authorized_fallback(self):
        # Keep real URL selection, cache, validation and retry logic; replace only the transfer.
        script = self.profile / 'Probe.ps1'
        prefix = SCRIPT.read_text(encoding='utf-8-sig').split('function Expand-Bootstrap', 1)[0]
        script.write_text(prefix + r'''
function Receive-Bootstrap($Item,$Url,$partial) {
    Write-Host "ATTEMPT:$Url"
    if ($Url -eq $Item.url) {
        if ($env:CASE -eq 'bad') { [IO.File]::WriteAllText($partial,'junk'); return }
        if ($env:CASE -eq 'short') { [IO.File]::WriteAllText($partial,'x'); return }
        if ($env:CASE -eq 'disk') { throw [IO.IOException]::new('disk full') }
        if ($env:CASE -eq 'tls') { throw [Net.WebException]::new('certificate',[Net.WebExceptionStatus]::TrustFailure) }
        throw [Net.WebException]::new('offline',[Net.WebExceptionStatus]::Timeout)
    }
    [IO.File]::WriteAllText($partial,'data')
}
$item = @{name='test';url='https://www.python.org/test';size=4;sha256='3a6eb0790f39ac87c94f3856b2dd2c5d110e6811602261a9a923d3bb23adc8b7'}
try { $path = Get-Bootstrap $item $env:TEST_USER $PythonSource; Write-Host "DONE:$path" }
catch { Write-Host "STOP:$($_.Exception.Message)" }
''', encoding='utf-8-sig')
        cache = self.profile / 'user'; cache.mkdir()
        name = hashlib.sha256(b'data').hexdigest()
        for case, mode, attempts, success in [
                ('network', 'official', 1, False), ('bad', 'official-then-tuna', 1, False),
                ('short', 'official-then-tuna', 1, False), ('disk', 'official-then-tuna', 1, False),
                ('tls', 'official-then-tuna', 1, False), ('network', 'official-then-tuna', 2, True),
                ('cache', 'nju', 0, True), ('part', 'ustc', 0, True)]:
            with self.subTest(case=case, mode=mode):
                if case == 'part': (cache / name).rename(cache / (name + '.part'))
                text = self.launch("throw 'offline'", args='-PythonSource ' + mode, script=script,
                                   preset=True, prelude=f"$env:CASE='{case}'")
                self.assertEqual(text.count('ATTEMPT:'), attempts, text)
                self.assertEqual('DONE:' in text, success, text)
                if success: self.assertEqual((cache / name).read_bytes(), b'data')

    def test_python_mirror_is_independent_and_dry_run_is_read_only(self):
        text = self.launch("throw 'offline'", args='-Device cpu -DryRun -PythonSource official-then-tuna -CheckpointSource cvut')
        self.assertIn('Python source: official-then-tuna', text)
        self.assertIn('https://mirrors.tuna.tsinghua.edu.cn/python/3.12.10/python-3.12.10-amd64.zip', text)
        self.assertIn('Checkpoint source: cvut', text)
        self.assertNotIn('Type INSTALL', text)

    def test_explicit_cuda_override_shows_selected_official_sources(self):
        text = self.launch("throw 'CIM disabled'", args='-Device cuda -DryRun')
        self.assertIn('Profile: CUDA', text)
        self.assertIn('/whl/cu126/', text)
        self.assertIn('Verified cache:', text)
        self.assertNotIn('/whl/cpu/', text)


if __name__ == '__main__':
    unittest.main()
