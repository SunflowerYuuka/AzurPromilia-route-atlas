#requires -Version 5.1
# Consent-first private CPython bootstrap. No system Python, pip, elevation or registry setup.
[CmdletBinding()]
param([string]$MirrorUrl, [string]$InstallRoot, [switch]$DryRun, [switch]$NoPrompt)
$ErrorActionPreference = 'Stop'
Set-StrictMode -Version Latest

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
    if ($uri.AbsolutePath -notmatch '^/.+') { throw 'Provide the PyPI simple-index path, for example /simple/.' }
    return $Url.TrimEnd('/') + '/'
}
function Check-Bootstrap([string]$Path, $Item) {
    Assert-Path $Path
    if (([IO.FileInfo]$Path).Length -ne $Item.size -or (Get-FileHash -LiteralPath $Path -Algorithm SHA256).Hash -ne $Item.sha256) {
        throw "Invalid Python archive (size or SHA256): $Path"
    }
}
function Get-Bootstrap($Item, [string]$Cache) {
    $target = Join-Path $Cache $Item.sha256
    Assert-Path $target
    if ([IO.File]::Exists($target)) {
        try { Check-Bootstrap $target $Item } catch {
            [IO.File]::Move($target, "$target-$([Guid]::NewGuid().ToString('N')).corrupt")
            throw 'Corrupt Python cache quarantined. Please retry.'
        }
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
            return $target
        }
    }
    $request = [Net.HttpWebRequest]::Create([Uri]$Item.url)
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
            while (($n = $stream.Read($buffer,0,$buffer.Length)) -gt 0) {
                if ($out.Length + $n -gt $Item.size) { throw 'Python archive exceeds pinned size.' }
                $out.Write($buffer,0,$n)
            }
        } finally { $out.Dispose(); $stream.Dispose() }
    } finally { $response.Dispose() }
    Check-Bootstrap $partial $Item
    Assert-Path $target
    [IO.File]::Move($partial,$target)
    return $target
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

$installGuard = $null
try {
    if ($NoPrompt -and !$DryRun) { throw '-NoPrompt is allowed only with -DryRun; actual installation requires explicit consent.' }
    $root = [IO.Path]::Combine($env:LOCALAPPDATA, 'AzurPromiliaNavigator-LoFTR\runtime')
    Assert-Path $root
    if ($InstallRoot -and $InstallRoot -ne $root) { throw 'InstallRoot must equal the private runtime under LOCALAPPDATA.' }
    $lockPath = Join-Path $PSScriptRoot 'requirements-loftr-win.txt'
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
    $total = [long]0
    Write-Host "Install LoFTR for the current user only. Target: $root"
    Write-Host 'Requires an existing compatible NVIDIA driver for CUDA 12.6; no driver, registry, system PATH or global Python changes.'
    foreach ($item in $lock.artifacts) {
        if ($item.size -lt 1 -or $item.sha256 -cnotmatch '^[0-9a-f]{64}$' -or $item.url -notmatch '^https://') { throw 'Invalid lock entry.' }
        $total += [long]$item.size
        Write-Host "$($item.name) $($item.version) [$($item.source)] $($item.url) SHA256 $($item.sha256)"
    }
    Write-Host ("Maximum download: {0:N0} bytes ({1:N2} GiB). Verified downloads are cached for retry." -f $total,($total/1GB))
    if (!$DryRun -and !$PSBoundParameters.ContainsKey('MirrorUrl')) {
        $MirrorUrl = Read-Host 'Optional HTTPS PyPI simple-index URL (Enter for official pinned PyPI links)'
    }
    $mirror = Get-Mirror $MirrorUrl
    if ($mirror) { Write-Host "Ordinary PyPI wheels ONLY use $mirror. Python, PyTorch CUDA and model use fixed official sources." }
    if ($DryRun) { Write-Host 'Dry run: no downloads or changes.'; exit 0 }
    if ((Read-Host 'Type INSTALL to consent (anything else cancels)') -cne 'INSTALL') { Write-Host 'Cancelled; no changes.'; exit 0 }

    [Net.ServicePointManager]::SecurityProtocol = [Net.SecurityProtocolType]::Tls12
    $cache = Join-Path $root 'cache'
    $builds = Join-Path $root 'builds'
    foreach ($path in @($root,$cache,$builds,(Join-Path $root 'active.json'))) { Assert-Path $path }
    $drive = [IO.DriveInfo]::new([IO.Path]::GetPathRoot($root))
    # Account for cached artifacts, partials and all existing builds; never reclaim old files.
    $cachedTotal = [long]0
    foreach ($item in $lock.artifacts) {
        $cached = Join-Path $cache $item.sha256
        Assert-Path $cached
        if (![IO.File]::Exists($cached) -and $item.source -ne 'python') { $cachedTotal += [long]$item.size }
    }
    $existingTotal = [long]0
    # AvailableFreeSpace already excludes old builds, cache and partials.
    $required = [long](6GB) + $cachedTotal
    if ($drive.AvailableFreeSpace -lt $required) { throw "Insufficient free disk space including prior staged data; need $required bytes." }
    Ensure-Folder $root
    $guard = Join-Path $root 'installer.lock'
    Assert-Path $guard
    try { $installGuard = [IO.File]::Open($guard,'OpenOrCreate','ReadWrite','None') }
    catch [IO.IOException] { throw 'Could not exclusively lock the runtime. Wait for any other installer and retry.' }
    Ensure-Folder $cache
    Ensure-Folder $builds
    if ([IO.Directory]::GetFiles($cache,'*.part').Count) { Write-Host 'Verified-size/hash partial downloads will be reused; invalid partials are quarantined.' }
    $build = Join-Path $builds ('build-' + [Guid]::NewGuid().ToString('N'))
    if ([IO.Directory]::Exists($build)) { throw 'Build ID collision; retry.' }
    Write-Host 'Verifying/installing private Python ...'
    $zip = Get-Bootstrap $py[0] $cache
    Ensure-Folder $build
    Expand-Bootstrap $zip $build
    $arguments = @('-I','-S','-B',$helper,$lockPath,$lockDigest,$root,$build)
    if ($mirror) { $arguments += $mirror }
    & (Join-Path $build 'python.exe') @arguments
    if ($LASTEXITCODE -ne 0) { throw "Private installer exited $LASTEXITCODE. Existing activation is unchanged." }
    Write-Host "Installation complete. Double-click AzurPromilia-LoFTR-Trial.exe. Private runtime: $root"
    exit 0
} catch {
    [Console]::Error.WriteLine("Installation stopped: $($_.Exception.Message) Previous installations are not removed. See the private runtime folder and retry.")
    exit 1
} finally {
    if ($null -ne $installGuard) { $installGuard.Dispose() }
}
