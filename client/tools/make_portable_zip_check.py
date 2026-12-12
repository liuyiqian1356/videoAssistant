"""Create a double-click ZIP checker and optional native Windows extractor."""
import base64
import hashlib
from pathlib import Path
import re
import sys
import zipfile


def build(archive, target):
    archive, target = Path(archive), Path(target)
    version=re.search(r'videoAssistant-(\d+\.\d+\.\d+)-portable-win64',archive.name)[1]
    with archive.open('rb') as stream:digest=hashlib.file_digest(stream,'sha256').hexdigest()
    with zipfile.ZipFile(archive) as bundle:
        if bundle.testzip():raise ValueError('Source ZIP failed CRC')
        expanded=sum(i.file_size for i in bundle.infolist())
    script=r'''
$ErrorActionPreference='Stop'
Add-Type -AssemblyName System.Windows.Forms
$homeDir=Split-Path -LiteralPath $env:VA_CHECK_TOOL
$report=New-Object System.Collections.Generic.List[string]
$result=''
try {
    $zip=$env:VA_CHECK_INPUT
    if (-not $zip -or -not (Test-Path -LiteralPath $zip -PathType Leaf)) {
        $files=@(Get-ChildItem -LiteralPath $homeDir -Filter 'videoAssistant-__VERSION__-portable-win64*.zip')
        if ($files.Count -eq 1) {$zip=$files[0].FullName}
        else {
            $dialog=New-Object System.Windows.Forms.OpenFileDialog
            $dialog.Title='请选择报错的__VERSION__目录兼容版ZIP'
            $dialog.Filter='ZIP (*.zip)|*.zip'
            if ($dialog.ShowDialog() -ne 'OK') {exit 0}
            $zip=$dialog.FileName
        }
    }
    $file=Get-Item -LiteralPath $zip
    $hash=(Get-FileHash -LiteralPath $zip -Algorithm SHA256).Hash.ToLowerInvariant()
    $report.Add('文件：'+$zip)
    $report.Add('实际字节数：'+$file.Length+'；官方字节数：__SIZE__')
    $report.Add('实际SHA256：'+$hash)
    $report.Add('官方SHA256：__HASH__')
    $report.Add('Windows：'+[Environment]::OSVersion.VersionString+'；PowerShell：'+$PSVersionTable.PSVersion)
    $rar=Join-Path $env:ProgramFiles 'WinRAR\WinRAR.exe'
    if (Test-Path -LiteralPath $rar) {$report.Add('WinRAR：'+(Get-Item -LiteralPath $rar).VersionInfo.FileVersion)}
    if ($file.Length -ne __SIZE__ -or $hash -ne '__HASH__') {
        $result='此ZIP与官方__VERSION__目录兼容包不一致，不能安全解压。请重新下载，或把检查结果发回。'
    } else {
        $result='ZIP与官方文件完全一致。'
        $report.Add($result)
        $answer=[System.Windows.Forms.MessageBox]::Show('文件完整。是否使用Windows内置解压并逐文件校验？'+[Environment]::NewLine+'将创建新的本地文件夹，保留原ZIP，请等待完成。','视频助手目录包检查','YesNo','Question')
        if ($answer -eq 'Yes') {
            $base=Join-Path $env:LOCALAPPDATA 'VideoAssistantChecked'
            $dest=Join-Path $base ('v__VERSION__-'+[Guid]::NewGuid().ToString('N').Substring(0,8))
            $drive=New-Object IO.DriveInfo ([IO.Path]::GetPathRoot($dest))
            $report.Add('磁盘可用：'+$drive.AvailableFreeSpace+'；解压至少需要：__EXPANDED__')
            if ($drive.AvailableFreeSpace -lt (__EXPANDED__+209715200)) {throw '目标磁盘空间不足，请至少预留2GB'}
            Write-Host 'Extracting with Windows. Please wait...'
            Expand-Archive -LiteralPath $zip -DestinationPath $dest
            $folder=Join-Path $dest 'videoAssistant-__VERSION__-portable'
            $count=0
            foreach ($line in [IO.File]::ReadAllLines((Join-Path $folder 'SHA256SUMS.txt'),[Text.Encoding]::UTF8)) {
                if ($line -notmatch '^([a-f0-9]{64})  (.+)$') {throw '文件清单格式错误'}
                $expected=$Matches[1];$path=Join-Path $folder $Matches[2]
                if ((Get-FileHash -LiteralPath $path -Algorithm SHA256).Hash.ToLowerInvariant() -ne $expected) {throw ('解压后文件不一致：'+$path)}
                $count++
                if ($count%100 -eq 0) {Write-Host "Checked $count files"}
            }
            $result='Windows内置解压成功，'+$count+'个文件全部校验通过。请在打开的文件夹中运行EXE，保留_internal目录。'
            $report.Add('解压目录：'+$folder)
            Start-Process explorer.exe -ArgumentList ('"'+$folder+'"')
        }
    }
} catch {
    $result='检查或内置解压未完成：'+$_.Exception.Message
    $report.Add('完整异常：'+$_.Exception.ToString())
}
$report.Add($result)
$reportPath=Join-Path $homeDir 'portable-check-result.txt'
try {[IO.File]::WriteAllLines($reportPath,$report,[Text.UTF8Encoding]::new($true))}
catch {$reportPath=Join-Path ([Environment]::GetFolderPath('Desktop')) 'portable-check-result.txt';[IO.File]::WriteAllLines($reportPath,$report,[Text.UTF8Encoding]::new($true))}
[System.Windows.Forms.MessageBox]::Show($result+[Environment]::NewLine+'检查结果：'+$reportPath,'视频助手__VERSION__目录包检查')|Out-Null
'''.replace('__VERSION__',version).replace('__HASH__',digest).replace('__SIZE__',str(archive.stat().st_size)).replace('__EXPANDED__',str(expanded))
    payload=base64.b64encode(script.encode('utf-8')).decode('ascii')
    bootstrap="$s=([IO.File]::ReadAllLines($env:VA_CHECK_TOOL)|Where-Object {$_.StartsWith('::VA_DATA ')}|ForEach-Object {$_.Substring(10)}) -join '';Invoke-Expression ([Text.Encoding]::UTF8.GetString([Convert]::FromBase64String($s)))"
    encoded=base64.b64encode(bootstrap.encode('utf-16-le')).decode('ascii')
    lines=['@echo off','setlocal','set "VA_CHECK_TOOL=%~f0"','set "VA_CHECK_INPUT=%~f1"',
           'powershell.exe -NoProfile -STA -EncodedCommand '+encoded,
           'if errorlevel 1 pause','exit /b',
           *['::VA_DATA '+payload[i:i+100] for i in range(0,len(payload),100)]]
    assert max(map(len,lines))<8000
    target.write_bytes(('\r\n'.join(lines)+'\r\n').encode('ascii'))
    print(target)
    return target

if __name__=='__main__':build(sys.argv[1],sys.argv[2])
