$ErrorActionPreference = 'Stop'
$ProgressPreference = 'SilentlyContinue'

$clientRoot = Split-Path -Parent $PSScriptRoot
$downloadDir = Join-Path $clientRoot 'build\ffmpeg-download'
$extractDir = Join-Path $downloadDir 'extracted'
$binDir = Join-Path $clientRoot 'vendor\ffmpeg\bin'
$runtime = Get-Content -LiteralPath (Join-Path $PSScriptRoot 'ffmpeg_runtime.json') -Raw | ConvertFrom-Json
$archiveName = $runtime.archive
$archivePath = Join-Path $downloadDir $archiveName
$bundleHashPath = Join-Path $binDir 'ffmpeg-build.sha256'
$licensePath = Join-Path $binDir 'LICENSE.txt'
$expectedHash = $runtime.sha256.ToUpperInvariant()
if ($expectedHash -notmatch '^[A-F0-9]{64}$') { throw 'Invalid pinned FFmpeg archive hash' }

New-Item -ItemType Directory -Force -Path $downloadDir, $binDir | Out-Null
$verified = (Test-Path -LiteralPath $archivePath) -and ((Get-FileHash -LiteralPath $archivePath -Algorithm SHA256).Hash -eq $expectedHash)
if (-not $verified) {
    $pending = $archivePath + '.pending'
    for ($attempt = 1; $attempt -le 3; $attempt++) {
        try {
            Write-Host "Downloading pinned FFmpeg runtime, attempt $attempt/3..."
            Invoke-WebRequest -Uri $runtime.url -OutFile $pending -TimeoutSec 180
            $downloadHash = (Get-FileHash -LiteralPath $pending -Algorithm SHA256).Hash
            if ($downloadHash -ne $expectedHash) { throw "FFmpeg download hash mismatch: $downloadHash" }
            Move-Item -LiteralPath $pending -Destination $archivePath -Force
            $verified = $true
            break
        } catch {
            Remove-Item -LiteralPath $pending -Force -ErrorAction SilentlyContinue
            if ($attempt -eq 3) { throw }
            Write-Host "Runtime download not complete, retrying: $($_.Exception.Message)"
            Start-Sleep -Seconds 2
        }
    }
}
$actualHash = (Get-FileHash -LiteralPath $archivePath -Algorithm SHA256).Hash.ToUpperInvariant()
if (-not $verified -or $actualHash -ne $expectedHash) { throw 'Pinned FFmpeg archive hash mismatch' }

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

foreach ($tool in @('ffmpeg', 'ffprobe')) {
    $binary = Join-Path $binDir "$tool.exe"
    $property = $tool + 'SHA256'
    $expectedBinaryHash = $runtime.$property
    if ((Get-FileHash -LiteralPath $binary -Algorithm SHA256).Hash -ne $expectedBinaryHash) {
        throw "Pinned $tool.exe SHA-256 mismatch"
    }
}

$ffmpegVersionOutput = & (Join-Path $binDir 'ffmpeg.exe') -version
if ($LASTEXITCODE -ne 0) { throw 'Bundled ffmpeg.exe failed its version check.' }
$ffmpegVersion = $ffmpegVersionOutput[0]
$ffprobeVersionOutput = & (Join-Path $binDir 'ffprobe.exe') -version
if ($LASTEXITCODE -ne 0) { throw 'Bundled ffprobe.exe failed its version check.' }
$ffprobeVersion = $ffprobeVersionOutput[0]
@(
    "Archive: $($runtime.url)"
    "Preserved from: $($runtime.sourceRelease)"
    "Source EXE SHA-256: $($runtime.sourceExeSHA256)"
    "Archive SHA-256: $actualHash"
    $ffmpegVersion
    $ffprobeVersion
) | Set-Content -Path (Join-Path $binDir 'ffmpeg-build-info.txt') -Encoding UTF8
Write-Host "Verified FFmpeg archive SHA-256: $actualHash"
