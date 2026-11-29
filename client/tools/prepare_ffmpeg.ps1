$ErrorActionPreference = 'Stop'
$ProgressPreference = 'SilentlyContinue'

$clientRoot = Split-Path -Parent $PSScriptRoot
$downloadDir = Join-Path $clientRoot 'build\ffmpeg-download'
$extractDir = Join-Path $downloadDir 'extracted'
$binDir = Join-Path $clientRoot 'vendor\ffmpeg\bin'
$archiveName = 'ffmpeg-n9.0.2-982-g836df4e858-win64-gpl-9.0.zip'
$releaseTag = 'autobuild-2026-11-27-12-42'
$releaseUrl = "https://github.com/BtbN/FFmpeg-Builds/releases/download/$releaseTag"
$archivePath = Join-Path $downloadDir $archiveName
$checksumsPath = Join-Path $downloadDir 'checksums.sha256'
$bundleHashPath = Join-Path $binDir 'ffmpeg-build.sha256'
$licensePath = Join-Path $binDir 'LICENSE.txt'

New-Item -ItemType Directory -Force -Path $downloadDir, $binDir | Out-Null
if (-not (Test-Path $archivePath)) {
    Write-Host 'Downloading FFmpeg GPL static binaries (about 186 MiB)...'
    Invoke-WebRequest -Uri "$releaseUrl/$archiveName" -OutFile $archivePath
}
if (-not (Test-Path $checksumsPath)) {
    Invoke-WebRequest -Uri "$releaseUrl/checksums.sha256" -OutFile $checksumsPath
}

$checksumLine = Get-Content $checksumsPath | Where-Object { $_ -match [regex]::Escape($archiveName) } | Select-Object -First 1
if (-not $checksumLine -or $checksumLine -notmatch '^([0-9a-fA-F]{64})\s+\*?') {
    throw "Could not find SHA-256 for $archiveName in checksums.sha256"
}
$expectedHash = $Matches[1].ToUpperInvariant()
$actualHash = (Get-FileHash -Algorithm SHA256 $archivePath).Hash.ToUpperInvariant()
if ($actualHash -ne $expectedHash) {
    Remove-Item -Force $archivePath
    throw "FFmpeg archive SHA-256 mismatch (expected $expectedHash, got $actualHash)"
}

if ((-not (Test-Path (Join-Path $binDir 'ffmpeg.exe'))) -or
    (-not (Test-Path (Join-Path $binDir 'ffprobe.exe'))) -or
    (-not (Test-Path $bundleHashPath)) -or
    ((Get-Content $bundleHashPath -Raw).Trim().ToUpperInvariant() -ne $expectedHash)) {
    if (Test-Path $extractDir) { Remove-Item -Recurse -Force $extractDir }
    Expand-Archive -Path $archivePath -DestinationPath $extractDir -Force
    $ffmpeg = Get-ChildItem $extractDir -Filter 'ffmpeg.exe' -Recurse | Select-Object -First 1
    $ffprobe = Get-ChildItem $extractDir -Filter 'ffprobe.exe' -Recurse | Select-Object -First 1
    if (-not $ffmpeg -or -not $ffprobe) { throw 'The FFmpeg archive did not contain ffmpeg.exe and ffprobe.exe.' }
    Copy-Item $ffmpeg.FullName (Join-Path $binDir 'ffmpeg.exe') -Force
    Copy-Item $ffprobe.FullName (Join-Path $binDir 'ffprobe.exe') -Force
    Set-Content -Path $bundleHashPath -Value $expectedHash -Encoding ascii
}
if (-not (Test-Path $licensePath)) {
    $license = Get-ChildItem $extractDir -Filter 'LICENSE.txt' -Recurse | Select-Object -First 1
    if (-not $license) { throw 'The FFmpeg archive did not contain LICENSE.txt.' }
    Copy-Item $license.FullName $licensePath -Force
}

$ffmpegVersionOutput = & (Join-Path $binDir 'ffmpeg.exe') -version
if ($LASTEXITCODE -ne 0) { throw 'Bundled ffmpeg.exe failed its version check.' }
$ffmpegVersion = $ffmpegVersionOutput[0]
$ffprobeVersionOutput = & (Join-Path $binDir 'ffprobe.exe') -version
if ($LASTEXITCODE -ne 0) { throw 'Bundled ffprobe.exe failed its version check.' }
$ffprobeVersion = $ffprobeVersionOutput[0]
@(
    "Archive: $releaseUrl/$archiveName"
    "Archive SHA-256: $actualHash"
    $ffmpegVersion
    $ffprobeVersion
) | Set-Content -Path (Join-Path $binDir 'ffmpeg-build-info.txt') -Encoding UTF8
Write-Host "Verified FFmpeg archive SHA-256: $actualHash"
