"""Smoke-test and archive a directory bundle, with no onefile runtime extraction."""
from pathlib import Path
import hashlib
import json
import subprocess
import sys
import tempfile
import zipfile
import shutil
import base64
import os



def write_folder_checker(folder):
    script = r'''$ErrorActionPreference='Stop'
$failures=New-Object System.Collections.Generic.List[string]
try {
    $rootPath=[IO.Path]::GetFullPath($env:VIDEOASSISTANT_FOLDER)
    $lines=[IO.File]::ReadAllLines((Join-Path $rootPath 'SHA256SUMS.txt'),[Text.Encoding]::UTF8)
    $count=0
    foreach($line in $lines){
        if($line -notmatch '^([0-9a-f]{64})  (.+)$'){throw '校验清单格式错误'}
        $expected=$Matches[1]; $relative=$Matches[2]
        $path=[IO.Path]::GetFullPath((Join-Path $rootPath $relative))
        if(-not $path.StartsWith($rootPath.TrimEnd('\')+'\',[StringComparison]::OrdinalIgnoreCase)){throw '校验清单路径异常'}
        if(-not (Test-Path -LiteralPath $path -PathType Leaf)){$failures.Add('缺失：'+$relative)}
        elseif((Get-FileHash -LiteralPath $path -Algorithm SHA256).Hash.ToLowerInvariant() -ne $expected){$failures.Add('内容不一致：'+$relative)}
        $count++
        if($count%100 -eq 0){Write-Host "Checked $count / $($lines.Length)"}
    }
}catch{$failures.Add($_.Exception.Message)}
$result=if($failures.Count){'文件校验未通过：'+[Environment]::NewLine+($failures -join [Environment]::NewLine)}else{'目录文件完整。请双击视频助手EXE启动，并保留_internal文件夹。'}
if($env:VIDEOASSISTANT_NO_UI -eq '1'){
    Write-Host $result
    if($failures.Count){exit 1}else{exit 0}
}
$report=Join-Path $rootPath 'folder-check-result.txt'
try{[IO.File]::WriteAllText($report,$result,[Text.UTF8Encoding]::new($true))}catch{}
Add-Type -AssemblyName System.Windows.Forms
[System.Windows.Forms.MessageBox]::Show($result+[Environment]::NewLine+'结果：'+$report,'视频助手目录检查')|Out-Null
if($failures.Count){exit 1}else{exit 0}
'''
    command='powershell.exe -NoProfile -STA -EncodedCommand '+base64.b64encode(script.encode('utf-16-le')).decode('ascii')
    if len(command)>8100: raise ValueError('Directory checker command too long')
    (folder/'CheckFolder.cmd').write_bytes(('\r\n'.join(['@echo off','setlocal','set "VIDEOASSISTANT_FOLDER=%~dp0"',command,'exit /b %ERRORLEVEL%'])+'\r\n').encode('ascii'))

def build(folder, version):
    folder = Path(folder).resolve()
    exe = folder/f'videoAssistant-{version}-portable.exe'
    if not exe.is_file(): raise ValueError('Directory bundle EXE missing')
    internal = folder/'_internal'
    if not (internal/'cv2/cv2.pyd').is_file(): raise ValueError('Directory OpenCV binary missing')
    print('Directory EXE bytes:', exe.stat().st_size, flush=True)
    with tempfile.TemporaryDirectory(prefix='portable-中文-', ignore_cleanup_errors=True) as temp:
        output=Path(temp)
        result=subprocess.run([str(exe),'--screenshot-self-test',str(output)],timeout=360)
        report=json.loads((output/'result.json').read_text(encoding='utf-8')) if (output/'result.json').is_file() else {}
        if result.returncode or not report.get('success') or not report.get('opencv') or not report.get('onnxruntime'):
            raise ValueError('Directory native-runtime self-test failed: '+json.dumps(report,ensure_ascii=False))
        if not report.get('dedup',{}).get('cancelPreservesOutput') or len(report.get('dedup',{}).get('outputs',[]))!=3:
            raise ValueError('Directory dedup self-test missing: '+json.dumps(report,ensure_ascii=False))
        print('Directory OpenCV/ORT/Chromium/FableCut/dedup startup passed:',json.dumps(report,ensure_ascii=False),flush=True)
    for name in ('THIRD_PARTY_NOTICES.txt','FFmpeg-GPLv3-LICENSE.txt','ffmpeg-build-info.txt'):
        shutil.copyfile(folder.parent/name,folder/name)
    (folder/'README.txt').write_text(
        f'视频助手 {version} Windows目录兼容版\r\n'
        f'请把整个文件夹解压到本地，再运行 {exe.name}。\r\n'
        '必须保留 _internal 文件夹，不能只复制EXE。此版本启动时不再解压OpenCV/DLL到临时目录。\r\n',encoding='utf-8-sig')
    write_folder_checker(folder)
    files=sorted(p for p in folder.rglob('*') if p.is_file() and p.name!='SHA256SUMS.txt')
    checksums=[]
    for path in files:
        with path.open('rb') as stream:digest=hashlib.file_digest(stream,'sha256').hexdigest()
        checksums.append(f'{digest}  {path.relative_to(folder).as_posix()}')
    (folder/'SHA256SUMS.txt').write_text('\n'.join(checksums)+'\n',encoding='utf-8')
    if sys.platform=='win32':
        environment=dict(os.environ,VIDEOASSISTANT_NO_UI='1')
        subprocess.run(['cmd.exe','/c',str(folder/'CheckFolder.cmd')],env=environment,timeout=180,check=True)
    target=folder.parent/f'videoAssistant-{version}-portable-win64.zip'
    staged=target.with_suffix('.zip.pending')
    try:
        with zipfile.ZipFile(staged,'w',compression=zipfile.ZIP_DEFLATED,compresslevel=6,allowZip64=True) as archive:
            for path in sorted(p for p in folder.rglob('*') if p.is_file()):
                archive.write(path,folder.name+'/'+path.relative_to(folder).as_posix())
        with zipfile.ZipFile(staged) as archive:
            bad=archive.testzip()
            if bad:raise ValueError('Portable ZIP CRC failed: '+bad)
        staged.replace(target)
    finally:staged.unlink(missing_ok=True)
    print(target,flush=True)
    return target


if __name__=='__main__':
    build(sys.argv[1],sys.argv[2])
