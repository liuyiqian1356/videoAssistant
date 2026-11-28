"""Create a double-click Windows package check; no user terminal commands needed."""
import base64
from pathlib import Path
import hashlib
import sys
import re


def build(exe, target, extra_hashes=()):
    exe, target = Path(exe), Path(target)
    match = re.search(r'-(\d+\.\d+\.\d+)(?:-windows-x64)?\.(?:exe|zip)$', exe.name)
    if not match: raise ValueError('EXE文件名缺少版本号')
    version = match.group(1)
    digest = hashlib.file_digest(exe.open('rb'), 'sha256').hexdigest()
    size = exe.stat().st_size
    script = r'''
$ErrorActionPreference = 'Stop'
Add-Type -AssemblyName System.Windows.Forms
$folder = $env:VIDEOASSISTANT_CHECK_DIR
$inputFile = $env:VIDEOASSISTANT_CHECK_INPUT
$result = ''
$report = ''
try {
    if (-not $inputFile -or -not (Test-Path -LiteralPath $inputFile -PathType Leaf)) {
        $candidate = Join-Path $folder '__EXE__'
        if (Test-Path -LiteralPath $candidate -PathType Leaf) { $inputFile = $candidate }
        else {
            $dialog = New-Object System.Windows.Forms.OpenFileDialog
            $dialog.Title = '请选择打不开的视频助手安装包'
            $dialog.Filter = '安装包 (*.exe;*.zip)|*.exe;*.zip'
            if ($dialog.ShowDialog() -ne 'OK') { exit 0 }
            $inputFile = $dialog.FileName
        }
    }
    $file = Get-Item -LiteralPath $inputFile
    $actual = (Get-FileHash -LiteralPath $inputFile -Algorithm SHA256).Hash.ToLowerInvariant()
    $expectedHashes = @('__HASH__'__EXTRA_HASHES__)
    $valid = ($actual -in $expectedHashes -and $file.Length -eq __SIZE__)
    if ($valid) {
        $result = '文件完整，与官方 __VERSION__ 安装包一致。'
        $advice = '如果仍提示解压失败，请把检查结果发回；无需继续反复下载安装。'
        $icon = [System.Windows.Forms.MessageBoxIcon]::Information
    } else {
        $result = '文件不完整，或不是官方 __VERSION__ 安装包。'
        $advice = '请重新获取官方安装包。此次结果不要用于判断其他版本是否损坏。'
        $icon = [System.Windows.Forms.MessageBoxIcon]::Warning
    }
    $report = "结果：$result`r`n文件名：$($file.Name)`r`n实际字节数：$($file.Length)`r`n实际 SHA256：$actual`r`n预期字节数：__SIZE__`r`n允许 SHA256：$($expectedHashes -join ", ")`r`n系统：$([Environment]::OSVersion.VersionString)`r`n$advice"
} catch {
    $result = '暂时无法检查文件。'
    $advice = $_.Exception.Message
    $report = "$result`r`n$advice"
    $icon = [System.Windows.Forms.MessageBoxIcon]::Warning
}
$reportPath = Join-Path $folder 'package-check-result.txt'
try { [IO.File]::WriteAllText($reportPath, $report, [Text.UTF8Encoding]::new($true)) }
catch {
    $reportPath = Join-Path ([Environment]::GetFolderPath('Desktop')) 'package-check-result.txt'
    try { [IO.File]::WriteAllText($reportPath, $report, [Text.UTF8Encoding]::new($true)) }
    catch { $reportPath = '结果文件无法保存，请截取此弹窗。' }
}
[System.Windows.Forms.MessageBox]::Show("$result`r`n`r`n$advice`r`n`r`n检查结果：$reportPath", '视频助手安装包检查（仅适用__VERSION__）', 'OK', $icon) | Out-Null
'''.replace('__EXE__', exe.name).replace('__HASH__', digest).replace('__SIZE__', str(size)).replace('__VERSION__', version).replace('__EXTRA_HASHES__', ''.join(",'"+value+"'" for value in extra_hashes if len(value)==64 and all(c in '0123456789abcdef' for c in value)))
    encoded = base64.b64encode(script.encode('utf-16-le')).decode('ascii')
    # UTF-16LE EncodedCommand avoids Windows codepage assumptions for Chinese UI.
    lines = ['@echo off', 'setlocal', 'set "VIDEOASSISTANT_CHECK_DIR=%~dp0"',
             'set "VIDEOASSISTANT_CHECK_INPUT=%~f1"',
             'powershell.exe -NoProfile -STA -EncodedCommand '+encoded,
             'if errorlevel 1 (', '  echo Package checker could not start. Please send a screenshot of this window.', '  pause', ')']
    target.write_bytes(('\r\n'.join(lines)+'\r\n').encode('ascii'))
    print(target)


if __name__ == '__main__':
    build(sys.argv[1], sys.argv[2])
