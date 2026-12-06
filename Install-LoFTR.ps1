#requires -Version 5.1
# Consent-first private CPython bootstrap. No system Python, pip, elevation or registry setup.
[CmdletBinding()]
param([string]$MirrorUrl, [string]$InstallRoot, [switch]$DryRun, [switch]$NoPrompt,
      [ValidateSet('cpu','cuda')][string]$Device,
      [switch]$PreferMirror, [switch]$NoMirror, [string]$Proxy,
      [ValidateSet('official','hf-mirror','official-then-hf-mirror','cvut','official-then-cvut','auto')][string]$CheckpointSource = 'official',
      [ValidateSet('official','tuna','ustc','nju','official-then-tuna','official-then-ustc','official-then-nju','auto')][string]$PythonSource = 'official')
$ErrorActionPreference = 'Stop'
Set-StrictMode -Version Latest
$script:ProxyUrl = ''
$script:ProxyRestore = $null
$script:SampleBytes = 64KB
$script:SampleWorkers = 3
# Domestic mirrors must never be tunnelled through an overseas proxy: the user's
# proxy exists for the foreign origins, and a round trip through it only slows a
# mirror down. This list is an exact allowlist (case-insensitive, HTTPS/443 only):
# lookalikes such as mirrors.aliyun.com.evil.example stay proxied.
$script:DomesticHosts = @(
    'mirrors.tuna.tsinghua.edu.cn',
    'pypi.tuna.tsinghua.edu.cn',
    'mirrors.ustc.edu.cn',
    'mirrors.nju.edu.cn',
    'mirrors.aliyun.com',
    'repo.huaweicloud.com',
    'mirror.sjtu.edu.cn',
    's3.jcloud.sjtu.edu.cn'
)
$script:ProbeTimeoutMs = 8000

function Assert-Part([string]$Part) {
    if (!$Part -or $Part -in '.', '..' -or $Part -match '[<>:"/\\|?*\x00-\x1f]|[. ]$|^(CON|NUL|AUX|PRN|CONIN\$|CONOUT\$|(COM|LPT)[0-9\u00b9\u00b2\u00b3]) *(\.|$)') {
        throw "Unsafe Windows path component: '$Part'"
    }
}
function Assert-Path([string]$Path) {
    if ($Path -notmatch '^[A-Za-z]:\\') { throw 'Install location must be a local absolute drive path.' }
    $current = $Path.Substring(0,3)
    foreach ($part in $Path.Substring(3).Split('\')) {
        Assert-Part $part
        $current = [IO.Path]::Combine($current,$part)
        try { $attrs = [IO.File]::GetAttributes($current) }
        catch [IO.FileNotFoundException] { continue }
        catch [IO.DirectoryNotFoundException] { continue }
        if ($attrs -band [IO.FileAttributes]::ReparsePoint) { throw "Reparse points are forbidden: $current" }
    }
}
function Ensure-Folder([string]$Path) {
    Assert-Path $Path
    [void][IO.Directory]::CreateDirectory($Path)
    Assert-Path $Path
}
function Get-Mirror([string]$Url) {
    if (!$Url) { return '' }
    $uri = [Uri]$Url
    if (!$uri.IsAbsoluteUri -or $uri.Scheme -ne 'https' -or !$uri.Host -or $uri.UserInfo -or $uri.Query -or $uri.Fragment -or $Url -match '[\s\\@?#]') {
        throw 'Use an HTTPS PyPI simple-index URL without credentials, query or fragment.'
    }
    if ($uri.Port -ne 443 -or $uri.Host -eq 'files.pythonhosted.org' -or $uri.AbsolutePath -notmatch '/simple/?$') { throw 'Provide an HTTPS PyPI simple-index root ending in /simple/, port 443.' }
    return $Url.TrimEnd('/') + '/'
}
function Get-CacheDigest([string]$Path,[string]$Name) {
    # The CUDA wheel can exceed 2 GiB. Do not leave the user staring at an idle menu.
    $stream = [IO.File]::OpenRead($Path)
    $sha = [Security.Cryptography.SHA256]::Create()
    $timer = [Diagnostics.Stopwatch]::StartNew(); $reported = -2
    try {
        $buffer = New-Object byte[] (1MB)
        while (($n = $stream.Read($buffer,0,$buffer.Length)) -gt 0) {
            [void]$sha.TransformBlock($buffer,0,$n,$null,0)
            $sec = $timer.Elapsed.TotalSeconds
            if ($sec - $reported -ge 1 -or $stream.Position -eq $stream.Length) {
                $speed = $stream.Position / [Math]::Max(0.001,$sec)
                Write-Host ('Verify cache {0}: {1:N1}/{2:N1} MiB ({3:P0}) {4:N1} MiB/s ETA {5:N0}s' -f $Name,($stream.Position/1MB),($stream.Length/1MB),($stream.Position/$stream.Length),($speed/1MB),(($stream.Length-$stream.Position)/$speed))
                $reported = $sec
            }
        }
        [void]$sha.TransformFinalBlock($buffer,0,0)
        return [BitConverter]::ToString($sha.Hash).Replace('-','')
    } finally { $sha.Dispose(); $stream.Dispose() }
}
function Check-Bootstrap([string]$Path, $Item) {
    Assert-Path $Path
    if (([IO.FileInfo]$Path).Length -ne $Item.size -or (Get-CacheDigest $Path $Item.name) -ne $Item.sha256) {
        throw "Invalid Python archive (size or SHA256): $Path"
    }
}
function Get-PythonUrls($Item, [string]$Source) {
    if ($Source -eq 'official' -or $Source.StartsWith('official-then-')) { $Item.url }
    if ($Source -ne 'official') {
        $site = @{ tuna = 'mirrors.tuna.tsinghua.edu.cn'; ustc = 'mirrors.ustc.edu.cn'; nju = 'mirrors.nju.edu.cn' }[$Source.Replace('official-then-', '')]
        if (!$site) { throw 'Unknown Python mirror.' }
        "https://$site/python/3.12.10/python-3.12.10-amd64.zip"
    }
}
function Get-PythonMirrors($Item) {
    # Preset HTTPS mirrors serve the identical locked filename; the digest decides trust.
    $path = $Item.url.Replace('https://www.python.org/ftp/', '')
    @(
        [pscustomobject]@{ name = 'TUNA'; url = 'https://mirrors.tuna.tsinghua.edu.cn/' + $path },
        [pscustomobject]@{ name = 'USTC'; url = 'https://mirrors.ustc.edu.cn/' + $path },
        [pscustomobject]@{ name = 'NJU'; url = 'https://mirrors.nju.edu.cn/' + $path }
    )
}
function Get-ProxyUrl([string]$Value) {
    if (!$Value) { return '' }
    $text = $Value.Trim().Trim('"')
    if (!$text) { return '' }
    if ($text -notmatch '^[A-Za-z][A-Za-z0-9+.-]*://') { $text = 'http://' + $text }
    if ($text -notmatch '^(?<scheme>https?)://(?:\[[0-9A-Fa-f:.]+\]|[A-Za-z0-9](?:[A-Za-z0-9.-]*[A-Za-z0-9])?):(?<port>[0-9]{1,5})/?$') {
        throw 'Use http://host:port without credentials, path, query or fragment.'
    }
    if ($Matches['scheme'] -ne 'http') {
        # Windows PowerShell 5.1 cannot negotiate TLS with the proxy itself, so a
        # later stage would fail with a misleading network error. Reject it here.
        throw 'Windows PowerShell 5.1 cannot use a TLS proxy; enter http://host:port (HTTPS still tunnels through it).'
    }
    $port = [int]$Matches['port']
    if ($port -lt 1 -or $port -gt 65535) { throw 'Proxy port must be between 1 and 65535.' }
    return $text.TrimEnd('/')
}
function Test-DomesticHost([string]$Url) {
    # The one routing decision: this exact allowlist, over HTTPS on 443, may skip
    # the tunnel. Everything else - including a mirror's lookalike domain and
    # hf-mirror.com - uses the user's proxy when one was chosen.
    if (!$Url -or $Url -match '[\s\\@?#]') { return $false }
    $uri = $null
    if (![Uri]::TryCreate($Url, [UriKind]::Absolute, [ref]$uri)) { return $false }
    if ($uri.Scheme -ne 'https' -or $uri.Port -ne 443 -or !$uri.Host -or $uri.UserInfo) { return $false }
    $hostName = $uri.Host.ToLowerInvariant()
    foreach ($name in $script:DomesticHosts) {
        if ($hostName -ceq $name) { return $true }
    }
    return $false
}
function Get-RoutedNoProxy {
    # Keep the user's own bypass entries, then append the exact domestic hosts so
    # the Python helper routes each hop the same way this script does. A bare '*'
    # is dropped: it would silently send every overseas download direct and defeat
    # the proxy the user just chose for this install.
    $entries = New-Object System.Collections.ArrayList
    $seen = New-Object 'System.Collections.Generic.HashSet[string]' ([StringComparer]::OrdinalIgnoreCase)
    $droppedWildcard = $false
    $existing = [string]$script:ProxyRestore['NO_PROXY']
    foreach ($entry in $existing.Split(',')) {
        $item = $entry.Trim()
        if (!$item) { continue }
        if ($item -eq '*') { $droppedWildcard = $true; continue }
        if ($seen.Add($item)) { [void]$entries.Add($item) }
    }
    foreach ($name in $script:DomesticHosts) {
        if ($seen.Add($name)) { [void]$entries.Add($name) }
    }
    if ($droppedWildcard) {
        Write-Host '注意：原 NO_PROXY 中的 “*” 会绕过本次选择的代理，已忽略；其余 NO_PROXY 条目保留。'
    }
    return ($entries -join ',')
}
function Set-ProxyEnvironment {
    # Process (and therefore child-process) environment only; never user or machine scope.
    if ($null -ne $script:ProxyRestore) { return }
    $script:ProxyRestore = @{}
    foreach ($name in 'HTTP_PROXY','HTTPS_PROXY','ALL_PROXY','NO_PROXY','no_proxy') {
        $script:ProxyRestore[$name] = [Environment]::GetEnvironmentVariable($name,'Process')
    }
    if ($script:ProxyUrl) {
        foreach ($name in 'HTTP_PROXY','HTTPS_PROXY','ALL_PROXY') { [Environment]::SetEnvironmentVariable($name,$script:ProxyUrl,'Process') }
        # NO_PROXY carries the exact domestic allowlist; the proxy still serves
        # every other host, so no unknown origin becomes direct by accident.
        $noProxy = Get-RoutedNoProxy
        [Environment]::SetEnvironmentVariable('NO_PROXY',$noProxy,'Process')
        [Environment]::SetEnvironmentVariable('no_proxy',$noProxy,'Process')
    } else {
        # Direct mode: clear inherited proxies but leave the user's bypass rules alone.
        foreach ($name in 'HTTP_PROXY','HTTPS_PROXY','ALL_PROXY','no_proxy') { [Environment]::SetEnvironmentVariable($name,$null,'Process') }
        [Environment]::SetEnvironmentVariable('NO_PROXY',$script:ProxyRestore['NO_PROXY'],'Process')
    }
}
function Restore-ProxyEnvironment {
    if ($null -eq $script:ProxyRestore) { return }
    foreach ($name in $script:ProxyRestore.Keys) {
        [Environment]::SetEnvironmentVariable($name,$script:ProxyRestore[$name],'Process')
    }
    $script:ProxyRestore = $null
}
function Set-RequestProxy($Request, [string]$Url) {
    if ($script:ProxyUrl -and !(Test-DomesticHost $Url)) {
        $Request.Proxy = [Net.WebProxy]::new([Uri]$script:ProxyUrl)
    } else {
        # An empty proxy forbids the inherited system proxy. A domestic mirror is
        # reachable directly; a direct-mode install never uses any proxy at all.
        $Request.Proxy = [Net.GlobalProxySelection]::GetEmptyWebProxy()
    }
}
function Test-ProbeUrl([string]$Url) {
    # A probe may only reach a preset HTTPS origin: no credentials, no other port,
    # no query or fragment. Downloads accept exactly the same shape, so a route
    # the probe measured is a route the download would actually use.
    if (!$Url -or $Url -match '[\s\\@?#]') { return $false }
    $uri = $null
    if (![Uri]::TryCreate($Url, [UriKind]::Absolute, [ref]$uri)) { return $false }
    return ($uri.Scheme -eq 'https' -and $uri.Port -eq 443 -and $uri.Host -and !$uri.UserInfo)
}
function New-ProbeClient([string]$Url, [switch]$Direct) {
    # One policy for every probe: this installer's own routing decision (never the
    # inherited system proxy) and no redirect following, so a probe measures the
    # exact origin the downloader would accept.
    Add-Type -AssemblyName System.Net.Http
    $handler = New-Object Net.Http.HttpClientHandler
    $handler.AllowAutoRedirect = $false
    if (!$Direct -and $script:ProxyUrl -and !(Test-DomesticHost $Url)) {
        $handler.Proxy = [Net.WebProxy]::new([Uri]$script:ProxyUrl)
        $handler.UseProxy = $true
    } else {
        $handler.UseProxy = $false
    }
    $client = New-Object Net.Http.HttpClient($handler)
    $client.Timeout = [TimeSpan]::FromMilliseconds([int]$script:ProbeTimeoutMs)
    return [pscustomobject]@{ Client = $client; Handler = $handler }
}
function Get-ProbeSamples($Candidates) {
    # Bounded batches; every request has one deadline for connect, headers and body.
    # Redirects are never followed here, exactly as the downloader refuses them, so
    # a redirecting mirror scores zero instead of measuring someone else's route.
    $items = @($Candidates)
    if (!$items.Count) { return @() }
    $timeout = [int]$script:ProbeTimeoutMs
    $clients = @{}
    $samples = New-Object System.Collections.ArrayList
    $batch = New-Object System.Collections.ArrayList
    try {
        for ($i = 0; $i -lt $items.Count; $i++) {
            [void]$batch.Add($items[$i])
            if ($batch.Count -lt $script:SampleWorkers -and $i -lt $items.Count - 1) { continue }
            $entries = New-Object System.Collections.ArrayList
            foreach ($candidate in $batch) {
                $entry = [pscustomobject]@{ candidate = $candidate; request = $null; cts = $null
                                            task = $null; ok = $false; bytes = 0; seconds = 0.0; speed = 0.0 }
                if (Test-ProbeUrl $candidate.url) {
                    $cts = New-Object Threading.CancellationTokenSource
                    $cts.CancelAfter($timeout)
                    $request = New-Object Net.Http.HttpRequestMessage([Net.Http.HttpMethod]::Get, [Uri]$candidate.url)
                    $request.Headers.Range = New-Object Net.Http.Headers.RangeHeaderValue(0, ([int]$script:SampleBytes - 1))
                    $entry.request = $request
                    $entry.cts = $cts
                    $route = if (Test-DomesticHost $candidate.url) { 'direct' } else { 'other' }
                    if (!$clients.ContainsKey($route)) { $clients[$route] = New-ProbeClient $candidate.url }
                    $entry.task = $clients[$route].Client.SendAsync($request, [Net.Http.HttpCompletionOption]::ResponseHeadersRead, $cts.Token)
                }
                [void]$entries.Add($entry)
            }
            try {
                $tasks = @($entries | Where-Object { $_.task } | ForEach-Object { $_.task })
                # A refused connection faults its task; that candidate simply scores zero.
                if ($tasks.Count) { try { [void][Threading.Tasks.Task]::WaitAll($tasks, $timeout) } catch { } }
                foreach ($entry in $entries) {
                    if (!$entry.task -or $entry.task.Status -ne [Threading.Tasks.TaskStatus]::RanToCompletion) { continue }
                    $response = $null; $stream = $null
                    try {
                        $response = $entry.task.Result
                        if (!$response.IsSuccessStatusCode) { continue }
                        $stream = $response.Content.ReadAsStreamAsync().Result
                        $buffer = New-Object byte[] ([int]$script:SampleBytes)
                        $timer = [Diagnostics.Stopwatch]::StartNew()
                        while ($entry.bytes -lt $buffer.Length) {
                            $remaining = $timeout - $timer.ElapsedMilliseconds
                            if ($remaining -le 0) { break }
                            $readTask = $stream.ReadAsync($buffer, $entry.bytes, $buffer.Length - $entry.bytes)
                            if (!$readTask.Wait([int]$remaining)) { break }
                            $n = $readTask.Result
                            if ($n -le 0) { break }
                            $entry.bytes += $n
                        }
                        $timer.Stop()
                        if ($entry.bytes -gt 0) {
                            $entry.ok = $true
                            $entry.seconds = $timer.Elapsed.TotalSeconds
                            $entry.speed = $entry.bytes / [Math]::Max(0.001, $entry.seconds)
                        }
                    } catch {
                    } finally {
                        if ($stream) { $stream.Dispose() }
                        if ($response) { $response.Dispose() }
                    }
                }
            } finally {
                # Cancel first: a stalled read must not outlive the batch.
                foreach ($entry in $entries) {
                    if ($entry.cts) { try { $entry.cts.Cancel() } catch { } }
                    if ($entry.request) { $entry.request.Dispose() }
                    if ($entry.cts) { $entry.cts.Dispose() }
                }
            }
            foreach ($entry in $entries) {
                $candidate = $entry.candidate
                [void]$samples.Add([pscustomobject]@{ name = $candidate.name; url = $candidate.url; ok = $entry.ok
                                                     bytes = $entry.bytes; seconds = $entry.seconds; speed = $entry.speed })
            }
            $batch.Clear()
        }
    } finally {
        foreach ($pair in $clients.Values) {
            $pair.Client.CancelPendingRequests()
            $pair.Client.Dispose()
            $pair.Handler.Dispose()
        }
    }
    return @($samples)
}
function Select-FastestCandidates($Candidates) {
    $items = @($Candidates)
    if ($items.Count -le 1) { return $items }
    Write-Host '正在并发测速可信镜像（每次只读取少量数据，结果不代表完整下载速度）…'
    $samples = @(Get-ProbeSamples $items)
    $usable = @($samples | Where-Object { $_.ok -and $_.speed -gt 0 } | Sort-Object speed -Descending)
    if ($usable.Count) {
        foreach ($sample in $usable) { Write-Host ('镜像测速 {0}: {1:N0} KiB/s' -f $sample.name, ($sample.speed / 1KB)) }
    } else {
        Write-Host '镜像测速均失败，将按预设顺序尝试。'
    }
    $ordered = New-Object System.Collections.ArrayList
    foreach ($sample in $usable) {
        $match = @($items | Where-Object { $_.url -eq $sample.url } | Select-Object -First 1)
        if ($match.Count) { [void]$ordered.Add($match[0]) }
    }
    foreach ($candidate in $items) {
        if (!@($ordered | Where-Object { $_.url -eq $candidate.url }).Count) { [void]$ordered.Add($candidate) }
    }
    return @($ordered)
}
function Confirm-OfficialSource([string]$Kind) {
    $label = @{ Python = 'Python'; PyPI = 'PyPI 普通依赖'; checkpoint = '模型' }[$Kind]
    if (!$label) { $label = $Kind }
    $answer = Read-Choice "没有可用的$label 镜像（或全部失败）；是否改用官方源继续？（y/N）"
    return $answer -in 'y','Y','yes','YES'
}
function Get-Bootstrap($Item, [string]$Cache, [string]$Source) {
    $target = Join-Path $Cache $Item.sha256
    Assert-Path $target
    if ([IO.File]::Exists($target)) {
        try { Check-Bootstrap $target $Item } catch {
            [IO.File]::Move($target, "$target-$([Guid]::NewGuid().ToString('N')).corrupt")
            throw 'Corrupt Python cache quarantined. Please retry.'
        }
        Write-Host 'Python: 已校验并复用缓存，无需下载。'
        return $target
    }
    $partial = "$target.part"
    Assert-Path $partial
    if ([IO.File]::Exists($partial)) {
        try { Check-Bootstrap $partial $Item }
        catch {
            [IO.File]::Move($partial, "$partial-$([Guid]::NewGuid().ToString('N')).corrupt")
        }
        if ([IO.File]::Exists($partial)) {
            [IO.File]::Move($partial, $target)
            Write-Host 'Python: 已校验并复用完整的部分下载。'
            return $target
        }
    }
    if ($Source -eq 'auto') {
        # Mirror probing happens only after the INSTALL consent, never during planning.
        foreach ($candidate in @(Select-FastestCandidates @(Get-PythonMirrors $Item))) {
            Write-Host "Python download: $($candidate.url)"
            try {
                Receive-Bootstrap $Item $candidate.url $partial
                # A mirror that truncates or serves other bytes is unusable: the
                # size/hash check must move on to the next mirror, not abort.
                Check-Bootstrap $partial $Item
            } catch {
                if ([IO.File]::Exists($partial)) {
                    Assert-Path $partial
                    [IO.File]::Move($partial, "$partial-$([Guid]::NewGuid().ToString('N')).corrupt")
                }
                Write-Host "Python 镜像不可用（$($_.Exception.Message)），尝试下一个。"
                continue
            }
            Assert-Path $target
            [IO.File]::Move($partial,$target)
            return $target
        }
        if (Confirm-OfficialSource 'Python') {
            Write-Host "Python download: $($Item.url)"
            Receive-Bootstrap $Item $Item.url $partial
            Check-Bootstrap $partial $Item
            Assert-Path $target
            [IO.File]::Move($partial,$target)
            return $target
        }
        throw 'No authorized Python download source; nothing was installed.'
    }
    $urls = @(Get-PythonUrls $Item $Source)
    for ($i = 0; $i -lt $urls.Count; $i++) {
        Write-Host "Python download: $($urls[$i])"
        try { Receive-Bootstrap $Item $urls[$i] $partial }
        catch [Net.WebException] {
            $ex = $_.Exception
            while ($ex -isnot [Net.WebException] -and $ex.InnerException) { $ex = $ex.InnerException }
            $retry = $ex.Status -in 'ConnectFailure','NameResolutionFailure','ProxyNameResolutionFailure','ReceiveFailure','SendFailure','Timeout','ConnectionClosed','KeepAliveFailure'
            if ($ex.Status -eq 'ProtocolError' -and $ex.Response) {
                $code = [int]$ex.Response.StatusCode; $ex.Response.Dispose()
                $retry = $code -in 408,429,500,502,503,504
            }
            if (!$retry -or $i + 1 -ge $urls.Count) { throw }
            if ([IO.File]::Exists($partial)) {
                Assert-Path $partial
                [IO.File]::Move($partial, "$partial-$([Guid]::NewGuid().ToString('N')).interrupted")
            }
            Write-Host 'Python 网络请求失败，使用已授权的备用镜像。'
            continue
        }
        Check-Bootstrap $partial $Item
        Assert-Path $target
        [IO.File]::Move($partial,$target)
        return $target
    }
}
function Receive-Bootstrap($Item, [string]$Url, [string]$partial) {
    $request = [Net.HttpWebRequest]::Create([Uri]$Url)
    Set-RequestProxy $request $Url
    $request.UserAgent = 'AzurPromilia-LoFTR-Installer/0.2'
    $request.AllowAutoRedirect = $false
    $request.Timeout = 90000
    $request.ReadWriteTimeout = 90000
    $response = $request.GetResponse()
    try {
        if ([int]$response.StatusCode -ne 200) { throw "Unexpected bootstrap HTTP response: $($response.StatusCode)" }
        $stream = $response.GetResponseStream()
        $out = [IO.File]::Open($partial, 'CreateNew', 'Write', 'None')
        try {
            $buffer = New-Object byte[] (1024*1024)
            $timer = [Diagnostics.Stopwatch]::StartNew()
            $reported = -2
            while ($true) {
                try { $n = $stream.Read($buffer,0,$buffer.Length) }
                catch [IO.IOException] { throw [Net.WebException]::new('Python download stream interrupted.', $_.Exception, [Net.WebExceptionStatus]::ReceiveFailure, $null) }
                if ($n -eq 0) { break }
                if ($out.Length + $n -gt $Item.size) { throw 'Python archive exceeds pinned size.' }
                $out.Write($buffer,0,$n)
                $sec = $timer.Elapsed.TotalSeconds
                if ($sec - $reported -ge 1 -or $out.Length -eq $Item.size) {
                    $speed = $out.Length / [Math]::Max(0.001,$sec)
                    Write-Host ('Python {0:N1}/{1:N1} MiB ({2:P0}), {3:N1} MiB/s, ETA {4:N0}s' -f ($out.Length/1MB),($Item.size/1MB),($out.Length/$Item.size),($speed/1MB),(($Item.size-$out.Length)/$speed))
                    $reported = $sec
                }
            }
        } finally { $out.Dispose(); $stream.Dispose() }
    } finally { $response.Dispose() }
}
function Expand-Bootstrap([string]$Zip, [string]$Build) {
    Add-Type -AssemblyName System.IO.Compression.FileSystem
    $archive = [IO.Compression.ZipFile]::OpenRead($Zip)
    try {
        $destinations = New-Object 'System.Collections.Generic.HashSet[string]' ([StringComparer]::OrdinalIgnoreCase)
    foreach ($entry in $archive.Entries) {
        $name = $entry.FullName.TrimEnd('/')
        foreach ($part in $name.Split('/')) { Assert-Part $part }
        $unixMode = ($entry.ExternalAttributes -shr 16) -band 0xF000
        if ($unixMode -ne 0 -and $unixMode -ne 0x8000 -and $unixMode -ne 0x4000) {
            throw "Python archive contains a special file: $name"
        }
        $dest = [IO.Path]::Combine($Build, $name.Replace('/', '\'))
        if (!$destinations.Add($dest)) { throw "Python archive contains duplicate/case-colliding paths: $name" }
        Assert-Path $dest
    }
    foreach ($entry in $archive.Entries) {
        $name = $entry.FullName.TrimEnd('/')
        $dest = [IO.Path]::Combine($Build, $name.Replace('/', '\'))
        Assert-Path $dest
        if (!$entry.Name) { Ensure-Folder $dest; continue }
        [void][IO.Directory]::CreateDirectory([IO.Path]::GetDirectoryName($dest))
        [IO.Compression.ZipFileExtensions]::ExtractToFile($entry,$dest,$false)
    }
    } finally { $archive.Dispose() }
    foreach ($name in @('python.exe','pythonw.exe','DLLs\_tkinter.pyd','Lib\tkinter\__init__.py')) {
        if (![IO.File]::Exists((Join-Path $Build $name))) { throw "Full private Python missing $name" }
    }
    $pth = Join-Path $Build 'python312._pth'
    Assert-Path $pth
    $tempPth = Join-Path $Build ('python312-' + [Guid]::NewGuid().ToString('N') + '.tmp')
    $out = [IO.File]::Open($tempPth,'CreateNew','Write','None')
    try {
        $bytes = [Text.Encoding]::ASCII.GetBytes(".`r`nLib`r`nDLLs`r`nLib/site-packages`r`n")
        $out.Write($bytes,0,$bytes.Length)
        $out.Flush($true)
    } finally { $out.Dispose() }
    if ([IO.File]::Exists($pth)) { throw 'Unexpected Python archive layout: an isolation file already exists.' }
    [IO.File]::Move($tempPth,$pth)
}

function Read-Choice([string]$Prompt) {
    # Unlike Read-Host, distinguish an empty line from EOF when stdin is redirected.
    Write-Host -NoNewline ($Prompt + ': ')
    $line = [Console]::ReadLine()
    if ($null -eq $line) { Write-Host 'Cancelled.'; exit 0 }
    return $line.Trim()
}
function Get-DriverVersions {
    # Never execute a lookalike nvidia-smi from the package, CWD or user PATH.
    $paths = @((Join-Path $env:SystemRoot 'System32\nvidia-smi.exe'),
               (Join-Path $env:ProgramFiles 'NVIDIA Corporation\NVSMI\nvidia-smi.exe'))
    foreach ($path in $paths) {
        if (![IO.File]::Exists($path)) { continue }
        $info = New-Object Diagnostics.ProcessStartInfo
        $info.FileName = $path
        $info.Arguments = '--query-gpu=driver_version,name --format=csv,noheader'
        $info.UseShellExecute = $false; $info.RedirectStandardOutput = $true; $info.CreateNoWindow = $true
        $p = [Diagnostics.Process]::Start($info)
        try {
            $out = $p.StandardOutput.ReadToEndAsync()
            if (!$p.WaitForExit(3500)) { $p.Kill(); return }
            if ($p.ExitCode -eq 0) {
                foreach ($line in ($out.Result -split '\r?\n')) {
                    if ($line -match '^\s*(\d+\.\d+)\s*,\s*\S') { [version]$Matches[1] }
                }
            }
        } finally { $p.Dispose() }
        return
    }
}
function Get-DeviceAdvice {
    try {
        $gpus = @(Get-CimInstance -ClassName Win32_VideoController -OperationTimeoutSec 4 -ErrorAction Stop)
        $ids = @($gpus | ForEach-Object { [string]$_.PNPDeviceID })
        if ($ids -match '^PCI\\VEN_10DE&') {
            $versions = @(Get-DriverVersions)
            Write-Host "NVIDIA GPU; nvidia-smi driver: $($versions -join ', ')"
            # NVIDIA CUDA 12.6 GA release notes: Windows packaged driver >=560.76;
            # CUDA 12.x minor compatibility floor 528.33; middle range is uncertain.
            if (@($versions | Where-Object { $_ -ge [version]'560.76' }).Count) { return 'cuda' }
            if ($versions.Count -and !@($versions | Where-Object { $_ -ge [version]'528.33' }).Count) {
                Write-Host '驱动低于 CUDA 12.x Windows 最低兼容版本 528.33；建议 CPU。'; return 'cpu'
            }
            Write-Host '未确认 CUDA 12.6 兼容性（560.76 为 GA 配套驱动版本，非绝对下限）。'
        } elseif ($ids.Count -and !@($ids | Where-Object { $_ -notmatch '^PCI\\VEN_[0-9A-F]{4}&' }).Count) { return 'cpu' }
    } catch { Write-Host "GPU query unavailable: $($_.Exception.Message)" }
    return 'unknown'
}
function Get-LockPath([string]$Profile) {
    if ($Profile -eq 'cpu') { return (Join-Path $PSScriptRoot 'requirements-loftr-cpu-win.txt') }
    return (Join-Path $PSScriptRoot 'requirements-loftr-win.txt')
}
function Enter-InstallGuard([string]$Root) {
    Ensure-Folder $Root
    $guard = Join-Path $Root 'installer.lock'; Assert-Path $guard
    try { return [IO.File]::Open($guard,'OpenOrCreate','ReadWrite','None') }
    catch [IO.IOException] { throw 'Could not exclusively lock the runtime. Wait for any other installer and retry.' }
}
function Invoke-LocalProbe([string]$Python,[string]$Mode,[string]$Weights) {
    Assert-Path $Python
    if ([IO.Path]::GetFileName($Python) -ne 'python.exe' -or ![IO.File]::Exists($Python)) { throw 'Select an existing local python.exe.' }
    $probe = Join-Path $PSScriptRoot 'tools\loftr_env_probe.py'
    if (![IO.File]::Exists($probe)) { throw 'Missing offline probe; extract the complete installer.' }
    $argv = @('-I','-S','-B','-X','utf8',$probe,'--mode',$Mode,'--root',$root)
    if ($Weights) { Assert-Path $Weights; $argv += @('--weights',$Weights) }
    Write-Host '正在离线校验本地权重并执行 LoFTR 推理；不会安装任何包。'
    & $Python @argv | Out-Host
    return $LASTEXITCODE
}
function Check-ActiveRuntime {
    $active = Join-Path $root 'active.json'; Assert-Path $active
    if (![IO.File]::Exists($active)) { return $false }
    try {
        if (([IO.FileInfo]$active).Length -gt 64KB) { throw 'Oversized manifest.' }
        $meta = [IO.File]::ReadAllText($active) | ConvertFrom-Json
        if ($meta.format -isnot [int] -and $meta.format -isnot [long]) { throw 'Invalid manifest type.' }
        if ($meta.format -eq 1) {
            if ($meta.build -isnot [string] -or $meta.build -cnotmatch '^build-[a-f0-9]{32}\z') { throw 'Invalid private build name.' }
            $digests = @('00aca214ba886c4d505606f23e168cf2f0e7d9c3222446185f2cd99966408828','5b2b57e9453e0c067dfebd85a2f1ef04d3bf5459c7f7b68a59b76973194062e6')
            foreach ($kind in 'cuda','cpu') {
                $path = Get-LockPath $kind
                if ([IO.File]::Exists($path)) { $digests += (Get-FileHash -LiteralPath $path -Algorithm SHA256).Hash }
            }
            if ($meta.lock_sha256 -isnot [string] -or $meta.lock_sha256 -notin $digests) { throw 'Unknown lock digest.' }
            $python = Join-Path $root ('builds\' + $meta.build + '\python.exe')
        } elseif ($meta.format -eq 2) {
            $python = $meta.python; Assert-Path $python
            Write-Host "已登记的外部解释器：$python"
            if ((Read-Choice '仅当信任此程序时输入 CHECK 重新检查，回车跳过') -ne 'CHECK') { return $false }
        } else { throw 'Unknown active manifest.' }
        $code = Invoke-LocalProbe $python 'active' ''
        if ($code -in 0,10) { Write-Host "兼容环境已验证：$(@('CUDA','CPU（实验，较慢）')[[int]($code -eq 10)])"; return $true }
        Write-Host '现有环境未通过推理测试，保留原安装。'
    } catch { Write-Host "无法使用现有环境：$($_.Exception.Message)" }
    return $false
}
function Start-Trial {
    $exe = Join-Path $PSScriptRoot 'AzurPromilia-LoFTR-Trial.exe'
    if (![IO.File]::Exists($exe)) { throw 'Missing AzurPromilia-LoFTR-Trial.exe; extract the complete installer.' }
    Start-Process -FilePath $exe -WorkingDirectory $PSScriptRoot
}
function Check-SelectedEnvironment {
    $python = (Read-Choice '请输入你信任的 python.exe 完整路径（回车返回）；将执行该程序，不扫描系统').Trim('"')
    if (!$python) { return $false }
    $weights = (Read-Choice '本地 LoFTR checkpoint 完整路径（回车仅检查本应用已有权重）').Trim('"')
    $code = Invoke-LocalProbe $python 'external' $weights
    if ($code -notin 0,10) { Write-Host '此环境未通过检查，未修改任何包。'; return $false }
    $modeName = if ($code -eq 0) { 'CUDA' } else { '实验 CPU（可能很慢）' }
    if ((Read-Choice "已验证 $modeName；输入 USE 登记此解释器并使用本地权重，不修改环境（回车返回）") -ne 'USE') { return $false }
    $handle = Enter-InstallGuard $root
    try {
        if ((Invoke-LocalProbe $python 'register' $weights) -notin 0,10) { throw 'Could not register selected runtime.' }
    } finally { $handle.Dispose() }
    Start-Trial
    return $true
}
$installGuard = $null
try {
    if ($NoPrompt -and !$DryRun) { throw '-NoPrompt is allowed only with -DryRun; actual installation requires explicit consent.' }
    $root = [IO.Path]::Combine($env:LOCALAPPDATA, 'AzurPromiliaNavigator-LoFTR\runtime')
    Assert-Path $root
    if ($InstallRoot -and $InstallRoot -ne $root) { throw 'InstallRoot must equal the private runtime under LOCALAPPDATA.' }
    $guard = Join-Path $root 'installer.lock'; Assert-Path $guard
    if ([IO.File]::Exists($guard)) {
        try { [IO.File]::Open($guard,'Open','Read','None').Dispose() }
        catch [IO.IOException] { throw 'Could not exclusively lock the runtime. Another installer is running; wait for it to finish.' }
    }
    if (!$DryRun -and (Check-ActiveRuntime)) {
        $choice = Read-Choice '已安装兼容环境：[Enter/1] 使用现有环境启动（无需下载） [2] 重新选择 [0] 退出'
        if (!$choice -or $choice -eq '1') { Start-Trial; exit 0 }
        if ($choice -ne '2') { exit 0 }
    }
    $advice = Get-DeviceAdvice
    Write-Host "NVIDIA / CUDA 12.6 预检：$advice（仅作安装建议，最终以实际推理为准）。"
    Write-Host '仅安装到当前用户目录；不修改驱动、注册表、系统 PATH 或全局 Python。'
    if (!$Device -and $DryRun -and $advice -eq 'unknown') {
        Write-Host 'Dry run: GPU unknown. Choose -Device cpu or -Device cuda to preview that SHA256-locked plan.'; exit 0
    }
    if (!$Device -and $DryRun) { $Device = $advice }
    while (!$Device) {
        Write-Host '[1] 安装 CUDA 私有环境（需要兼容的 NVIDIA 驱动）'
        Write-Host '[2] 安装 CPU 私有环境（实验，运行较慢；不下载 CUDA 包）'
        Write-Host '[3] 检查我已有的 Python 环境（已有 AI/Conda/PyTorch 环境的用户；只检查，不安装或修改包）'
        Write-Host '[0] 退出'
        $hint = if ($advice -eq 'unknown') { '检测不确定，请明确选择' } else { "回车采用建议：$advice" }
        $choice = Read-Choice "请选择（$hint）"
        if (!$choice -and $advice -ne 'unknown') { $Device = $advice }
        elseif ($choice -in '1','cuda') { $Device = 'cuda' }
        elseif ($choice -in '2','cpu') { $Device = 'cpu' }
        elseif ($choice -eq '3') {
            try { if (Check-SelectedEnvironment) { exit 0 } } catch { Write-Host "检查失败：$($_.Exception.Message)" }
        } elseif ($choice -in '0','q') { exit 0 }
    }
    $lockPath = Get-LockPath $Device
    if (![IO.File]::Exists($lockPath)) { throw "Missing selected $Device lock; extract the complete installer. No alternative profile will be installed." }
    $helper = Join-Path $PSScriptRoot 'tools\powershell_installer.py'
    $raw = [IO.File]::ReadAllBytes($lockPath)
    $hasher = [Security.Cryptography.SHA256]::Create()
    try { $lockDigest = [BitConverter]::ToString($hasher.ComputeHash($raw)).Replace('-','').ToLowerInvariant() } finally { $hasher.Dispose() }
    $lock = [Text.Encoding]::UTF8.GetString($raw) | ConvertFrom-Json
    if ($lock.format -ne 1) { throw 'Unsupported lock format.' }
    $py = @($lock.artifacts | Where-Object source -eq 'python')
    if ($py.Count -ne 1 -or $py[0].version -ne '3.12.10' -or
        $py[0].url -cne 'https://www.python.org/ftp/python/3.12.10/python-3.12.10-amd64.zip' -or
        $py[0].size -ne 32399361 -or $py[0].sha256 -cne '8649692de846c56a7189d6dae5c322ab20deb1b5908b6f39426b62a36f39415d') {
        throw 'Lock does not specify the pinned full CPython 3.12.10 archive with Tk.'
    }
    $total = [long]0; $verified = [long]0; $localCheckpoint = [long]0
    $cache = Join-Path $root 'cache'
    $torch = @($lock.artifacts | Where-Object source -eq 'torch')
    $variant = if ($Device -eq 'cpu') { 'cpu' } else { 'cu126' }
    if ($torch.Count -ne 1 -or !$torch[0].version.EndsWith("+$variant") -or $torch[0].url -notmatch "/whl/$variant/") { throw 'Torch artifact does not match selected profile.' }
    Write-Host "Profile: $($Device.ToUpperInvariant()) | Install target: $root"
    if ($Device -eq 'cpu') { Write-Host '实验 CPU 模式，比 CUDA 慢。' }
    $pythonAvailable = $false
    $checkpointAvailable = $false
    foreach ($item in $lock.artifacts) {
        if ($item.size -lt 1 -or $item.sha256 -cnotmatch '^[0-9a-f]{64}$' -or $item.url -notmatch '^https://') { throw 'Invalid lock entry.' }
        $total += [long]$item.size
        $found = $false
        foreach ($name in $item.sha256,($item.sha256 + '.part')) {
            $candidate = Join-Path $cache $name; Assert-Path $candidate
            if ([IO.File]::Exists($candidate) -and ([IO.FileInfo]$candidate).Length -eq $item.size -and
                (Get-CacheDigest $candidate $item.name) -eq $item.sha256) {
                $verified += [long]$item.size; $found = $true; break
            }
        }
        if ($found -and $item.source -eq 'python') { $pythonAvailable = $true }
        if ($found -and $item.source -eq 'checkpoint') { $checkpointAvailable = $true }
        # Mirror stage 2's one optional legacy source. No enumeration, resolving links, or writes.
        if (!$found -and $item.source -eq 'checkpoint' -and $item.name -eq 'loftr-checkpoint' -and $env:USERPROFILE) {
            try {
                $known = [IO.Path]::Combine($env:USERPROFILE,'.cache\torch\hub\checkpoints\loftr_outdoor.ckpt')
                Assert-Path $known
                if ([IO.File]::Exists($known) -and !(Get-Item -LiteralPath $known -Force).LinkType -and
                    ([IO.FileInfo]$known).Length -eq $item.size -and
                    (Get-CacheDigest $known 'local checkpoint') -eq $item.sha256) {
                    $localCheckpoint = [long]$item.size
                    Write-Host '已验证用户 Torch Hub 缓存中的本地权重；同意后复制到私有缓存，无需下载模型。'
                }
            } catch { Write-Host '无法验证本地权重，仍按官方模型下载计入预算。' }
        }
        Write-Host "$($item.name) $($item.version) [$($item.source)] $($item.size) bytes $($item.url) SHA256 $($item.sha256)"
    }
    Write-Host "Shared verified download cache: $cache"
    Write-Host ("Maximum download: {0:N0} bytes ({1:N2} GiB). Verified downloads are cached for retry." -f $total,($total/1GB))
    # Every question below runs before any network request. No prompt is skipped silently.
    $autoMirror = $false
    if ($DryRun) {
        $autoMirror = [bool]$PreferMirror -and !$NoMirror
    } elseif ($PSBoundParameters.ContainsKey('PreferMirror') -or $NoMirror) {
        $autoMirror = [bool]$PreferMirror -and !$NoMirror
    } else {
        Write-Host '下载来源：'
        Write-Host '[1/Enter] 优先使用镜像（自动测速；无可用镜像或失败后再询问是否改用官方源）'
        Write-Host '[2] 仅使用官方源直连（不访问第三方镜像）'
        $choice = Read-Choice '是否优先使用镜像'
        if ($choice -in '','1','y','yes') { $autoMirror = $true }
        elseif ($choice -in '2','n','no') { $autoMirror = $false }
        else { Write-Host 'Cancelled; no changes.'; exit 0 }
    }
    if (!$autoMirror) {
        # "Official only" must mean exactly that; a conflicting switch would
        # otherwise silently keep reaching third-party mirrors.
        if ($PSBoundParameters.ContainsKey('MirrorUrl') -and $MirrorUrl) {
            throw '仅官方源模式不能同时使用 -MirrorUrl；请去掉该参数，或选择优先使用镜像。'
        }
        if ($PythonSource -eq 'auto') {
            throw '仅官方源模式不能使用 -PythonSource auto；请改为 official 或选择优先使用镜像。'
        }
        if ($CheckpointSource -eq 'auto') {
            throw '仅官方源模式不能使用 -CheckpointSource auto；请改为 official 或选择优先使用镜像。'
        }
    }
    $proxyUrl = ''
    if ($PSBoundParameters.ContainsKey('Proxy')) {
        $proxyUrl = Get-ProxyUrl $Proxy
    } elseif (!$DryRun) {
        Write-Host '本次安装专用代理：只设置本进程及其子进程的环境变量，不修改系统设置，也不写入日志。HTTP 代理会以 CONNECT 隧道承载 HTTPS 下载。'
        while ($true) {
            $answer = Read-Choice '代理地址 http://host:port（回车强制直连，q 取消安装）'
            if ($answer -in 'q','Q') { Write-Host 'Cancelled; no changes.'; exit 0 }
            if (!$answer) { break }
            try { $proxyUrl = Get-ProxyUrl $answer; break }
            catch { Write-Host "代理格式无效：$($_.Exception.Message) 请重输，或回车直连。" }
        }
    }
    $script:ProxyUrl = $proxyUrl

    if ($autoMirror) {
        if (!$PSBoundParameters.ContainsKey('PythonSource')) { $PythonSource = 'auto' }
        if (!$PSBoundParameters.ContainsKey('CheckpointSource')) { $CheckpointSource = 'auto' }
        if (!$PSBoundParameters.ContainsKey('MirrorUrl')) { $MirrorUrl = '' }
        Write-Host '镜像模式：自动测速。Python、普通 PyPI 包和模型各自使用预设 HTTPS 镜像列表；候选失败后才询问是否改用官方源。'
    } else {
        if (!$PSBoundParameters.ContainsKey('PythonSource')) { $PythonSource = 'official' }
        if (!$PSBoundParameters.ContainsKey('CheckpointSource')) { $CheckpointSource = 'official' }
        if (!$PSBoundParameters.ContainsKey('MirrorUrl')) { $MirrorUrl = '' }
        Write-Host '来源：仅官方源直连（不使用第三方镜像）。'
    }
    $mirrorMode = if ($autoMirror) { 'auto' } else { 'official' }
    $mirror = Get-Mirror $MirrorUrl
    if ($mirror) { Write-Host "Ordinary PyPI wheels use $mirror（显式 -MirrorUrl 只覆盖普通 PyPI 包；PyTorch 仍用锁定的官方地址）。" }
    if ($checkpointAvailable -or $localCheckpoint) {
        Write-Host '模型使用已验证的本地文件；如果文件在安装前变化或丢失，将使用以下网络来源重新校验下载。'
    }
    $CheckpointSource = $CheckpointSource.ToLowerInvariant()
    Write-Host "Checkpoint source: $CheckpointSource"
    if ($CheckpointSource -eq 'auto') {
        Write-Host '模型镜像：HF-Mirror / CVUT（自动测速；无候选或全部失败时再询问官方源）。'
    } elseif ($CheckpointSource -in 'cvut','official-then-cvut') {
        Write-Host '独立模型镜像：https://cmp.felk.cvut.cz/~mishkdmy/models/loftr_outdoor.ckpt'
    } elseif ($CheckpointSource -ne 'official') {
        $checkpoint = @($lock.artifacts | Where-Object source -eq 'checkpoint')
        if ($checkpoint.Count -ne 1 -or $checkpoint[0].url -cnotmatch '^https://huggingface\.co/kornia/loftr/resolve/[0-9a-f]{40}/loftr_outdoor\.ckpt$') { throw 'Invalid pinned checkpoint URL.' }
        Write-Host ('备用模型入口（可能跳回官方）：' + $checkpoint[0].url.Replace('https://huggingface.co/','https://hf-mirror.com/'))
    }
    if ($pythonAvailable) {
        Write-Host 'Python 完整缓存已校验，将优先复用，无需下载。'
    }
    $PythonSource = $PythonSource.ToLowerInvariant()
    if ($PythonSource -eq 'auto') {
        Write-Host 'Python source: auto | TUNA / USTC / NJU 测速排序；无可用镜像时再询问官方源'
    } else {
        Write-Host "Python source: $PythonSource | $( (Get-PythonUrls $py[0] $PythonSource) -join ' -> ' )"
    }
    $remaining = $total - $verified - $localCheckpoint
    Write-Host ('Local checkpoint import: {0:N0} bytes' -f $localCheckpoint)
    $expanded = if ($Device -eq 'cpu') { [long](2GB) } else { [long](6GB) }
    $required = $expanded + $remaining + $localCheckpoint # import still occupies private cache space
    Write-Host ('Verified cache: {0:N0} bytes; remaining download: {1:N0} bytes; estimated additional disk space: {2:N2} GiB.' -f $verified,$remaining,($required/1GB))
    if ($DryRun) { Write-Host 'Dry run: no downloads or changes.'; exit 0 }
    if ((Read-Choice 'Type INSTALL to consent（也可输入 -y / y / yes，不分大小写；回车或其他输入取消）') -notin 'INSTALL','-y','y','yes') {
        Write-Host 'Cancelled; no changes.'; exit 0
    }

    Set-ProxyEnvironment
    [Net.ServicePointManager]::SecurityProtocol = [Net.SecurityProtocolType]::Tls12
    $cache = Join-Path $root 'cache'
    $builds = Join-Path $root 'builds'
    foreach ($path in @($root,$cache,$builds,(Join-Path $root 'active.json'))) { Assert-Path $path }
    $drive = [IO.DriveInfo]::new([IO.Path]::GetPathRoot($root))
    # AvailableFreeSpace already excludes every old build, cached artifact and partial.
    if ($drive.AvailableFreeSpace -lt $required) { throw "Insufficient free disk space including prior staged data; need $required bytes." }
    $installGuard = Enter-InstallGuard $root
    Ensure-Folder $cache
    Ensure-Folder $builds
    if ([IO.Directory]::GetFiles($cache,'*.part').Count) { Write-Host 'Verified-size/hash partial downloads will be reused; invalid partials are quarantined.' }
    $build = Join-Path $builds ('build-' + [Guid]::NewGuid().ToString('N'))
    if ([IO.Directory]::Exists($build)) { throw 'Build ID collision; retry.' }
    Write-Host 'Verifying/installing private Python ...'
    $zip = Get-Bootstrap $py[0] $cache $PythonSource
    Ensure-Folder $build
    Expand-Bootstrap $zip $build
    $arguments = @('-I','-S','-B',$helper,$lockPath,$lockDigest,$root,$build)
    if ($mirror) { $arguments += $mirror }
    if ($mirrorMode -eq 'auto') { $arguments += @('--mirror-mode','auto') }
    if ($CheckpointSource -ne 'official') { $arguments += @('--checkpoint-source',$CheckpointSource) }
    & (Join-Path $build 'python.exe') @arguments
    if ($LASTEXITCODE -ne 0) { throw "Private installer exited $LASTEXITCODE. Existing activation is unchanged." }
    Write-Host "Installation complete. Double-click AzurPromilia-LoFTR-Trial.exe. Private runtime: $root"
    exit 0
} catch {
    [Console]::Error.WriteLine("Installation stopped: $($_.Exception.Message) Previous installations are not removed. See the private runtime folder and retry.")
    exit 1
} finally {
    if ($null -ne $installGuard) { $installGuard.Dispose() }
    Restore-ProxyEnvironment
}
