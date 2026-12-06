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

    def launch_failure(self, args, answers='', script=SCRIPT, preset=True, prelude=''):
        """Run the real installer and require a non-zero exit; nothing may be written."""
        cmd = ("[Console]::OutputEncoding=[Text.UTF8Encoding]::new($false); "
               "$env:USERPROFILE=$env:TEST_USER; function Get-CimInstance { throw 'offline' }; " +
               prelude + "; & $env:SCRIPT " + args + "; if (!$?) {exit 1}; exit $LASTEXITCODE")
        run = subprocess.run(['powershell.exe', '-NoProfile', '-ExecutionPolicy', 'Bypass',
                              '-OutputFormat', 'Text', '-EncodedCommand',
                              base64.b64encode(cmd.encode('utf-16le')).decode()],
                             input=answers, encoding='utf-8', errors='replace', capture_output=True,
                             env=dict(os.environ, SCRIPT=str(script), LOCALAPPDATA=self.tmp.name,
                                      TEST_USER=str(self.profile / 'user')), timeout=25)
        self.assertNotEqual(run.returncode, 0, run.stderr + run.stdout)
        return run.stderr + run.stdout

    def launch_after_consent(self, answers, prelude='', args='-Device cpu'):
        """Stop right after consent so the proxy environment can be observed."""
        source = SCRIPT.read_text(encoding='utf-8-sig').replace(
            '[Net.ServicePointManager]::SecurityProtocol = [Net.SecurityProtocolType]::Tls12',
            "Write-Host 'CONSENT ACCEPTED'; "
            'Write-Host "HTTPS_PROXY_ENV:[$env:HTTPS_PROXY]"; '
            'Write-Host "HTTP_PROXY_ENV:[$env:HTTP_PROXY]"; exit 0')
        script = self.profile / 'Setup.ps1'
        script.write_text(source, encoding='utf-8-sig')
        lock = SCRIPT.with_name('requirements-loftr-cpu-win.txt')
        script.with_name(lock.name).write_bytes(lock.read_bytes())
        return self.launch("throw 'offline'", answers, args=args, script=script, preset=True, prelude=prelude)

    def test_shipped_installer_keeps_utf8_bom_and_ps51_syntax(self):
        # PS 5.1 reads BOM-less non-ASCII scripts as ANSI, which would garble every prompt.
        from tools import build_windows
        build_windows.validate_installer_script(SCRIPT)

    def test_unknown_gpu_requires_choice_not_silent_cuda(self):
        text = self.launch("throw 'CIM disabled'", '\n0\n')
        self.assertIn('unknown', text.lower())
        self.assertNotIn('Type INSTALL', text)
        self.assertNotIn('Maximum download:', text)

    def test_non_nvidia_recommends_cpu_plan_only(self):
        text = self.launch("[pscustomobject]@{PNPDeviceID='PCI\\VEN_8086&DEV_1234'; Name='Intel Graphics'}",
                           '\n2\n\nNO\n')
        self.assertIn('Profile: CPU', text)
        self.assertIn('/whl/cpu/', text)
        self.assertNotIn('/whl/cu126/', text)
        self.assertIn('SHA256', text)
        self.assertIn('来源：仅官方源直连', text)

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
        text = self.launch("throw 'offline'", '2\n\n\nNO\n', args='-Device cpu -PythonSource official',
                           script=script, preset=True)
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

    def test_mirror_question_precedes_proxy_question_and_cancel_is_read_only(self):
        text = self.launch("throw 'offline'", '2\n\n\nNO\n')
        self.assertIn('是否优先使用镜像', text)
        self.assertIn('代理地址', text)
        self.assertLess(text.index('是否优先使用镜像'), text.index('代理地址'))
        self.assertIn('Cancelled; no changes.', text)
        self.assertNotIn('Python download:', text)
        self.assertNotIn('正在并发测速', text)

    def test_declining_mirrors_keeps_every_source_official(self):
        text = self.launch("throw 'offline'", '2\n2\n\nNO\n')
        self.assertIn('来源：仅官方源直连', text)
        self.assertIn('Python source: official', text)
        self.assertIn('Checkpoint source: official', text)
        self.assertNotIn('Ordinary PyPI wheels', text)
        self.assertNotIn('[2] 清华 TUNA', text)

    def test_prefer_mirror_flag_skips_the_question_and_keeps_explicit_sources(self):
        text = self.launch("throw 'offline'", '\nNO\n',
                           args='-Device cpu -PreferMirror -CheckpointSource official -PythonSource official')
        self.assertNotIn('是否优先使用镜像', text)
        self.assertIn('镜像模式：自动测速', text)
        self.assertIn('Checkpoint source: official', text)
        self.assertIn('Python source: official', text)

    def test_auto_mirror_probes_only_after_consent(self):
        text = self.launch_after_consent('\n\nINSTALL\n')
        self.assertIn('CONSENT ACCEPTED', text)
        self.assertNotIn('正在并发测速', text)
        self.assertNotIn('Python download:', text)
        self.assertNotIn('查询镜像', text)

    def test_proxy_validation_reprompts_then_blank_means_direct(self):
        text = self.launch_after_consent('2\nnot a proxy\nhttp://user:pass@host:1\n\nINSTALL\n')
        self.assertEqual(text.count('代理格式无效'), 2)
        self.assertIn('HTTPS_PROXY_ENV:[]', text)
        self.assertIn('HTTP_PROXY_ENV:[]', text)

    def test_tls_proxy_is_rejected_instead_of_failing_mid_download(self):
        text = self.launch_after_consent('2\nhttps://127.0.0.1:7890\n\nINSTALL\n')
        self.assertIn('代理格式无效', text)
        self.assertIn('TLS', text)
        self.assertIn('HTTPS_PROXY_ENV:[]', text)

    def test_blank_proxy_forces_direct_and_overrides_inherited_proxy(self):
        text = self.launch_after_consent('2\n\nINSTALL\n',
                                         prelude="$env:HTTPS_PROXY='http://system-proxy:3128'; $env:HTTP_PROXY='http://system-proxy:3128'")
        self.assertIn('HTTPS_PROXY_ENV:[]', text)
        self.assertIn('HTTP_PROXY_ENV:[]', text)
        self.assertNotIn('system-proxy', text)

    def test_selected_proxy_is_used_for_the_installer_process_only(self):
        text = self.launch_after_consent('2\nhttp://127.0.0.1:7890\nINSTALL\n')
        self.assertIn('HTTPS_PROXY_ENV:[http://127.0.0.1:7890]', text)
        self.assertIn('HTTP_PROXY_ENV:[http://127.0.0.1:7890]', text)
        # No proxy value is persisted in the profile or printed as a log line.
        self.assertEqual(sorted(path.name for path in self.profile.iterdir()),
                         ['Setup.ps1', 'requirements-loftr-cpu-win.txt'])
        self.assertNotIn('HTTP_PROXY=', text)

    def test_proxy_q_cancels_before_consent(self):
        text = self.launch("throw 'offline'", '2\nq\n', args='-Device cpu')
        self.assertIn('Cancelled; no changes.', text)
        self.assertNotIn('Type INSTALL', text)

    def test_dash_y_is_interactive_consent_only(self):
        script = self.profile / 'Setup.ps1'
        lock = SCRIPT.with_name('requirements-loftr-cpu-win.txt')
        script.with_name(lock.name).write_bytes(lock.read_bytes())
        # Stop at the first post-confirmation statement; no network or real installation.
        source = SCRIPT.read_text(encoding='utf-8-sig').replace(
            '[Net.ServicePointManager]::SecurityProtocol = [Net.SecurityProtocolType]::Tls12',
            "Write-Host 'CONSENT ACCEPTED'; exit 0")
        script.write_text(source, encoding='utf-8-sig')
        text = self.launch("throw 'offline'", '2\n\n -Y \n', '-Device cpu', script=script, preset=True)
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

    def test_auto_python_mirrors_use_speed_order_then_ask_official(self):
        # Keep the real mirror list/probe ordering and download loop; replace only network + prompt.
        script = self.profile / 'Probe.ps1'
        prefix = SCRIPT.read_text(encoding='utf-8-sig').split('function Expand-Bootstrap', 1)[0]
        script.write_text(prefix + r'''
function Get-ProbeSamples($Candidates) {
    Write-Host ('PROBE:' + (($Candidates | ForEach-Object { $_.name }) -join ','))
    $speeds = @{ TUNA = 100; USTC = 300; NJU = 0 }
    foreach ($c in $Candidates) {
        [pscustomobject]@{ name=$c.name; url=$c.url; ok=($speeds[$c.name] -gt 0); bytes=1; seconds=1; speed=$speeds[$c.name] }
    }
}
function Confirm-OfficialSource($Kind) { Write-Host "OFFICIAL-PROMPT:$Kind"; return $env:ALLOW_OFFICIAL -eq '1' }
function Receive-Bootstrap($Item,$Url,$partial) {
    Write-Host "ATTEMPT:$Url"
    if ($env:CASE -eq 'all-fail' -and $Url -ne $Item.url) {
        throw [Net.WebException]::new('offline',[Net.WebExceptionStatus]::Timeout)
    }
    [IO.File]::WriteAllText($partial,'data')
}
$item = @{name='test';url='https://www.python.org/ftp/python/3.12.10/python-3.12.10-amd64.zip';size=4;sha256='3a6eb0790f39ac87c94f3856b2dd2c5d110e6811602261a9a923d3bb23adc8b7'}
try { $path = Get-Bootstrap $item $env:TEST_USER 'auto'; Write-Host "DONE:$path" }
catch { Write-Host "STOP:$($_.Exception.Message)" }
''', encoding='utf-8-sig')
        sha = hashlib.sha256(b'data').hexdigest()
        cache = self.profile / 'fastest'; cache.mkdir()
        text = self.launch("throw 'offline'", script=script, preset=True,
                           prelude=f"$env:CASE='ok'; $env:TEST_USER='{cache}'")
        self.assertIn('PROBE:TUNA,USTC,NJU', text)
        first = next(line for line in text.splitlines() if line.startswith('ATTEMPT:'))
        self.assertIn('ustc', first)
        self.assertNotIn('OFFICIAL-PROMPT', text)
        self.assertIn('DONE:', text)
        self.assertEqual((cache / sha).read_bytes(), b'data')

        for allow, expected_attempts in [('0', 3), ('1', 4)]:
            with self.subTest(allow=allow):
                folder = self.profile / ('failed-' + allow); folder.mkdir()
                text = self.launch("throw 'offline'", script=script, preset=True,
                                   prelude=f"$env:CASE='all-fail'; $env:ALLOW_OFFICIAL='{allow}'; $env:TEST_USER='{folder}'")
                self.assertEqual(text.count('ATTEMPT:'), expected_attempts, text)
                self.assertIn('OFFICIAL-PROMPT:Python', text)
                self.assertEqual('DONE:' in text, allow == '1', text)
                if allow == '1':
                    self.assertEqual((folder / sha).read_bytes(), b'data')

    def test_auto_python_mirror_with_wrong_bytes_tries_next_mirror(self):
        # A fast mirror that serves other bytes is unusable; the lock decides trust.
        script = self.profile / 'Probe.ps1'
        prefix = SCRIPT.read_text(encoding='utf-8-sig').split('function Expand-Bootstrap', 1)[0]
        script.write_text(prefix + r'''
function Get-ProbeSamples($Candidates) {
    $speeds = @{ TUNA = 900; USTC = 500; NJU = 100 }
    foreach ($c in $Candidates) {
        [pscustomobject]@{ name=$c.name; url=$c.url; ok=$true; bytes=1; seconds=0.01; speed=$speeds[$c.name] }
    }
}
function Confirm-OfficialSource($Kind) { Write-Host "OFFICIAL-PROMPT:$Kind"; return $false }
function Receive-Bootstrap($Item,$Url,$partial) {
    Write-Host "ATTEMPT:$Url"
    if ($Url -match 'tuna') { [IO.File]::WriteAllText($partial,'evil') }
    else { [IO.File]::WriteAllText($partial,'data') }
}
$item = @{name='test';url='https://www.python.org/ftp/python/3.12.10/python-3.12.10-amd64.zip';size=4;sha256='3a6eb0790f39ac87c94f3856b2dd2c5d110e6811602261a9a923d3bb23adc8b7'}
try { $path = Get-Bootstrap $item $env:TEST_USER 'auto'; Write-Host "DONE:$path" }
catch { Write-Host "STOP:$($_.Exception.Message)" }
''', encoding='utf-8-sig')
        cache = self.profile / 'wrongbytes'; cache.mkdir()
        text = self.launch("throw 'offline'", script=script, preset=True, prelude=f"$env:TEST_USER='{cache}'")
        attempts = [line for line in text.splitlines() if line.startswith('ATTEMPT:')]
        self.assertEqual(len(attempts), 2, text)
        self.assertIn('tuna', attempts[0])
        self.assertIn('ustc', attempts[1])
        self.assertNotIn('OFFICIAL-PROMPT', text)
        self.assertIn('DONE:', text)
        self.assertEqual((cache / hashlib.sha256(b'data').hexdigest()).read_bytes(), b'data')

    def test_auto_python_mirror_prompt_declined_stops_without_official(self):
        script = self.profile / 'Probe.ps1'
        prefix = SCRIPT.read_text(encoding='utf-8-sig').split('function Expand-Bootstrap', 1)[0]
        script.write_text(prefix + r'''
function Get-ProbeSamples($Candidates) { foreach ($c in $Candidates) { [pscustomobject]@{ name=$c.name; url=$c.url; ok=$false; bytes=0; seconds=1; speed=0 } } }
function Confirm-OfficialSource($Kind) { Write-Host "OFFICIAL-PROMPT:$Kind"; return $false }
function Receive-Bootstrap($Item,$Url,$partial) { Write-Host "ATTEMPT:$Url"; throw [Net.WebException]::new('offline',[Net.WebExceptionStatus]::Timeout) }
$item = @{name='test';url='https://www.python.org/ftp/python/3.12.10/python-3.12.10-amd64.zip';size=4;sha256='3a6eb0790f39ac87c94f3856b2dd2c5d110e6811602261a9a923d3bb23adc8b7'}
try { $path = Get-Bootstrap $item $env:TEST_USER 'auto'; Write-Host "DONE:$path" }
catch { Write-Host "STOP:$($_.Exception.Message)" }
''', encoding='utf-8-sig')
        cache = self.profile / 'user'; cache.mkdir()
        text = self.launch("throw 'offline'", script=script, preset=True)
        # Every probe failed, yet the mirrors are still attempted in their original order once.
        self.assertEqual(text.count('ATTEMPT:'), 3, text)
        self.assertIn('OFFICIAL-PROMPT:Python', text)
        self.assertNotIn('DONE:', text)
        self.assertIn('STOP:', text)

    def test_python_mirror_is_independent_and_dry_run_is_read_only(self):
        text = self.launch("throw 'offline'", args='-Device cpu -DryRun -PythonSource official-then-tuna -CheckpointSource cvut')
        self.assertIn('Python source: official-then-tuna', text)
        self.assertIn('https://mirrors.tuna.tsinghua.edu.cn/python/3.12.10/python-3.12.10-amd64.zip', text)
        self.assertIn('Checkpoint source: cvut', text)
        self.assertNotIn('Type INSTALL', text)

    def test_dry_run_skips_mirror_proxy_prompts_and_network(self):
        text = self.launch("throw 'offline'", args='-Device cpu -DryRun', preset=True)
        self.assertNotIn('是否优先使用镜像', text)
        self.assertNotIn('代理地址', text)
        self.assertNotIn('Python download:', text)
        self.assertNotIn('正在并发测速', text)
        self.assertIn('Dry run: no downloads or changes.', text)

    def test_explicit_mirror_url_overrides_automatic_pypi_selection(self):
        text = self.launch("throw 'offline'", '\nNO\n',
                           args='-Device cpu -PreferMirror -MirrorUrl https://pypi.tuna.tsinghua.edu.cn/simple')
        self.assertIn('Ordinary PyPI wheels use https://pypi.tuna.tsinghua.edu.cn/simple/', text)

    def test_official_only_mode_rejects_conflicting_mirror_settings(self):
        for args, expected in (
                ('-Device cpu -NoMirror -MirrorUrl https://pypi.tuna.tsinghua.edu.cn/simple', '-MirrorUrl'),
                ('-Device cpu -NoMirror -PythonSource auto', '-PythonSource auto'),
                ('-Device cpu -NoMirror -CheckpointSource auto', '-CheckpointSource auto')):
            with self.subTest(args=args):
                text = self.launch_failure(args + ' -DryRun')
                self.assertIn('仅官方源模式', text)
                self.assertIn(expected, text)
                self.assertNotIn('Type INSTALL', text)

    def test_probe_url_requires_the_same_https_origin_the_download_accepts(self):
        script = self.profile / 'Probe.ps1'
        prefix = SCRIPT.read_text(encoding='utf-8-sig').split('function Get-Bootstrap', 1)[0]
        script.write_text(prefix + r'''
$cases = @(
    @('ok',      'https://mirrors.tuna.tsinghua.edu.cn/python/3.12.10/python-3.12.10-amd64.zip'),
    @('http',    'http://mirrors.tuna.tsinghua.edu.cn/python/3.12.10/python-3.12.10-amd64.zip'),
    @('creds',   'https://user:pass@mirrors.tuna.tsinghua.edu.cn/x.zip'),
    @('port',    'https://mirrors.tuna.tsinghua.edu.cn:8443/x.zip'),
    @('query',   'https://mirrors.tuna.tsinghua.edu.cn/x.zip?q=1'),
    @('empty',   ''))
foreach ($case in $cases) { Write-Host ("PROBEURL:{0}={1}" -f $case[0], (Test-ProbeUrl $case[1])) }
$watch = [Diagnostics.Stopwatch]::StartNew()
$rows = @(Get-ProbeSamples @([pscustomobject]@{name='http';url='http://192.0.2.1/x'},
                             [pscustomobject]@{name='creds';url='https://u:p@192.0.2.1/x'}))
$watch.Stop()
Write-Host ('SAMPLES:' + (($rows | ForEach-Object { "$($_.name)=$($_.ok)" }) -join ','))
Write-Host ('ELAPSED:{0:N1}' -f $watch.Elapsed.TotalSeconds)
''', encoding='utf-8-sig')
        text = self.launch("throw 'offline'", script=script, preset=True)
        for name, expected in (('ok', 'True'), ('http', 'False'), ('creds', 'False'),
                               ('port', 'False'), ('query', 'False'), ('empty', 'False')):
            self.assertIn(f'PROBEURL:{name}={expected}', text)
        # Neither rejected URL may reach the network: 192.0.2.1 would hang until the
        # probe deadline, so a fast return proves the policy rejected them first.
        self.assertIn('SAMPLES:http=False,creds=False', text)
        elapsed = float(next(line.split(':', 1)[1] for line in text.splitlines()
                             if line.startswith('ELAPSED:')))
        self.assertLess(elapsed, 3.0, 'rejected candidates must not be requested')

    def test_probe_client_refuses_redirects_and_system_proxies(self):
        script = self.profile / 'Probe.ps1'
        prefix = SCRIPT.read_text(encoding='utf-8-sig').split('function Get-Bootstrap', 1)[0]
        script.write_text(prefix + r'''
$pair = New-ProbeClient
Write-Host ('PROBE-CLIENT:' + $pair.Handler.AllowAutoRedirect + ':' + $pair.Handler.UseProxy)
$pair.Client.Dispose(); $pair.Handler.Dispose()
''', encoding='utf-8-sig')
        text = self.launch("throw 'offline'", script=script, preset=True,
                           prelude="$env:HTTPS_PROXY='http://system-proxy:3128'")
        self.assertIn('PROBE-CLIENT:False:False', text)

    # --- Domestic mirrors stay direct; only foreign origins use the chosen proxy ---

    DOMESTIC = ('mirrors.tuna.tsinghua.edu.cn', 'pypi.tuna.tsinghua.edu.cn',
                'mirrors.ustc.edu.cn', 'mirrors.nju.edu.cn', 'mirrors.aliyun.com',
                'repo.huaweicloud.com', 'mirror.sjtu.edu.cn', 's3.jcloud.sjtu.edu.cn')

    def policy_script(self, body):
        script = self.profile / 'Policy.ps1'
        prefix = SCRIPT.read_text(encoding='utf-8-sig').split('function Get-Bootstrap', 1)[0]
        script.write_text(prefix + body, encoding='utf-8-sig')
        return script

    def test_domestic_host_route_is_exact_https_and_never_a_suffix_match(self):
        script = self.policy_script(r'''
foreach ($domain in @('mirrors.tuna.tsinghua.edu.cn','pypi.tuna.tsinghua.edu.cn',
        'mirrors.ustc.edu.cn','mirrors.nju.edu.cn','mirrors.aliyun.com',
        'repo.huaweicloud.com','mirror.sjtu.edu.cn','s3.jcloud.sjtu.edu.cn')) {
    Write-Host ('DOMESTIC:{0}={1}' -f $domain, (Test-DomesticHost ('https://' + $domain + '/x.whl')))
}
foreach ($domain in @('hf-mirror.com','huggingface.co','download-r2.pytorch.org',
        'cmp.felk.cvut.cz','files.pythonhosted.org','mirrors.aliyun.com.evil.example',
        'evil.example','aliyun.com','notmirrors.tuna.tsinghua.edu.cn')) {
    Write-Host ('FOREIGN:{0}={1}' -f $domain, (Test-DomesticHost ('https://' + $domain + '/x.whl')))
}
Write-Host ('SUFFIX:mirrors.aliyun.com.evil.example=' + (Test-DomesticHost 'https://mirrors.aliyun.com.evil.example/x.whl'))
Write-Host ('HTTP:' + (Test-DomesticHost 'http://mirrors.aliyun.com/x.whl'))
Write-Host ('PORT:' + (Test-DomesticHost 'https://mirrors.aliyun.com:8443/x.whl'))
Write-Host ('CREDS:' + (Test-DomesticHost 'https://user:pass@mirrors.aliyun.com/x.whl'))
''')
        text = self.launch("throw 'offline'", script=script, preset=True)
        for host in self.DOMESTIC:
            self.assertIn(f'DOMESTIC:{host}=True', text)
        for host in ('hf-mirror.com', 'huggingface.co', 'download-r2.pytorch.org',
                     'cmp.felk.cvut.cz', 'files.pythonhosted.org',
                     'mirrors.aliyun.com.evil.example', 'evil.example', 'aliyun.com',
                     'notmirrors.tuna.tsinghua.edu.cn'):
            self.assertIn(f'FOREIGN:{host}=False', text)
        self.assertIn('SUFFIX:mirrors.aliyun.com.evil.example=False', text)
        self.assertIn('HTTP:False', text)
        self.assertIn('PORT:False', text)
        self.assertIn('CREDS:False', text)

    def test_probe_client_routes_each_host_through_its_own_route(self):
        script = self.policy_script(r'''
$script:ProxyUrl = 'http://127.0.0.1:7890'
foreach ($case in @(
        @('domestic', 'https://mirrors.aliyun.com/pytorch-wheels/cu126/x.whl'),
        @('offshore', 'https://download-r2.pytorch.org/whl/cu126/x.whl'),
        @('hfmirror', 'https://hf-mirror.com/kornia/loftr/resolve/abc/x.ckpt'),
        @('pypi',     'https://files.pythonhosted.org/packages/aa/bb/x.whl'))) {
    $pair = New-ProbeClient $case[1]
    Write-Host ('ROUTE:{0}:UseProxy={1}:Redirect={2}' -f $case[0], $pair.Handler.UseProxy, $pair.Handler.AllowAutoRedirect)
    $pair.Client.Dispose(); $pair.Handler.Dispose()
}
''')
        text = self.launch("throw 'offline'", script=script, preset=True,
                           prelude="$env:HTTPS_PROXY='http://system-proxy:3128'")
        self.assertIn('ROUTE:domestic:UseProxy=False:Redirect=False', text)
        self.assertIn('ROUTE:offshore:UseProxy=True:Redirect=False', text)
        self.assertIn('ROUTE:hfmirror:UseProxy=True:Redirect=False', text)
        self.assertIn('ROUTE:pypi:UseProxy=True:Redirect=False', text)
        self.assertNotIn('system-proxy', text)

    def test_download_request_routes_domestic_direct_and_offshore_proxied(self):
        script = self.policy_script(r'''
$script:ProxyUrl = 'http://127.0.0.1:7890'
foreach ($case in @(
        @('domestic', 'https://mirrors.tuna.tsinghua.edu.cn/python/3.12.10/x.zip'),
        @('offshore', 'https://www.python.org/ftp/python/3.12.10/x.zip'),
        @('hfmirror', 'https://hf-mirror.com/kornia/loftr/x.ckpt'))) {
    $request = [Net.HttpWebRequest]::Create([Uri]$case[1])
    Set-RequestProxy $request $case[1]
    $selectedProxy = $request.Proxy
    $address = if ($selectedProxy -and !$selectedProxy.IsBypassed($request.RequestUri)) { $selectedProxy.GetProxy($request.RequestUri).Authority } else { '' }
    Write-Host ('REQ:{0}:proxy=[{1}]:explicit={2}' -f $case[0], $address, ($null -ne $selectedProxy))
}
''')
        text = self.launch("throw 'offline'", script=script, preset=True)
        self.assertIn('REQ:domestic:proxy=[]:explicit=True', text)
        self.assertIn('REQ:offshore:proxy=[127.0.0.1:7890]:explicit=True', text)
        self.assertIn('REQ:hfmirror:proxy=[127.0.0.1:7890]:explicit=True', text)

    def test_no_proxy_keeps_user_entries_and_adds_exact_domestic_hosts(self):
        source = SCRIPT.read_text(encoding='utf-8-sig').replace(
            '[Net.ServicePointManager]::SecurityProtocol = [Net.SecurityProtocolType]::Tls12',
            "Write-Host 'CONSENT ACCEPTED'; "
            'Write-Host "NO_PROXY_ENV:[$env:NO_PROXY]"; '
            'Write-Host "HTTPS_PROXY_ENV:[$env:HTTPS_PROXY]"; exit 0')
        script = self.profile / 'Setup.ps1'
        script.write_text(source, encoding='utf-8-sig')
        lock = SCRIPT.with_name('requirements-loftr-cpu-win.txt')
        script.with_name(lock.name).write_bytes(lock.read_bytes())
        text = self.launch("throw 'offline'", '2\nhttp://127.0.0.1:7890\nINSTALL\n', args='-Device cpu',
                           script=script, preset=True,
                           prelude="$env:NO_PROXY='intranet.example,10.0.0.0/8'")
        line = next(line for line in text.splitlines() if line.startswith('NO_PROXY_ENV:'))
        entries = [entry.strip() for entry in line.split('[', 1)[1].rstrip(']').split(',') if entry.strip()]
        self.assertIn('intranet.example', entries, 'the user entry must survive')
        self.assertIn('10.0.0.0/8', entries, 'the user entry must survive')
        for host in self.DOMESTIC:
            self.assertIn(host, entries)
        self.assertNotIn('hf-mirror.com', entries)
        self.assertFalse([e for e in entries if e.startswith('*')], 'no wildcard may be added')
        self.assertIn('HTTPS_PROXY_ENV:[http://127.0.0.1:7890]', text)

    def test_direct_mode_leaves_user_no_proxy_untouched(self):
        source = SCRIPT.read_text(encoding='utf-8-sig').replace(
            '[Net.ServicePointManager]::SecurityProtocol = [Net.SecurityProtocolType]::Tls12',
            "Write-Host 'CONSENT ACCEPTED'; Write-Host \"NO_PROXY_ENV:[$env:NO_PROXY]\"; "
            'Write-Host "HTTPS_PROXY_ENV:[$env:HTTPS_PROXY]"; exit 0')
        script = self.profile / 'Setup.ps1'
        script.write_text(source, encoding='utf-8-sig')
        lock = SCRIPT.with_name('requirements-loftr-cpu-win.txt')
        script.with_name(lock.name).write_bytes(lock.read_bytes())
        text = self.launch("throw 'offline'", '2\n\nINSTALL\n', args='-Device cpu', script=script,
                           preset=True,
                           prelude="$env:NO_PROXY='intranet.example'; $env:HTTPS_PROXY='http://system-proxy:3128'")
        self.assertIn('HTTPS_PROXY_ENV:[]', text)
        self.assertIn('NO_PROXY_ENV:[intranet.example]', text)

    def test_explicit_cuda_override_shows_selected_official_sources(self):
        text = self.launch("throw 'CIM disabled'", args='-Device cuda -DryRun')
        self.assertIn('Profile: CUDA', text)
        self.assertIn('/whl/cu126/', text)
        self.assertIn('Verified cache:', text)
        self.assertNotIn('/whl/cpu/', text)


if __name__ == '__main__':
    unittest.main()
