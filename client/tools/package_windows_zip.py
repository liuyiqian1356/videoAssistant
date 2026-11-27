"""Build and validate a versioned Windows delivery ZIP before publishing it."""
from pathlib import Path
import hashlib
import tempfile
import zipfile

if __package__:
    from .make_package_check import build as make_check
else:
    from make_package_check import build as make_check

SIDECARS = ('THIRD_PARTY_NOTICES.txt', 'FFmpeg-GPLv3-LICENSE.txt', 'ffmpeg-build-info.txt')


def build(folder, version):
    folder = Path(folder)
    exe = folder/f'videoAssistant-{version}.exe'
    checker = folder/f'CheckPackage-{version}.cmd'
    make_check(exe, checker)
    names = (exe.name, checker.name, *SIDECARS)
    for name in names:
        if not (folder/name).is_file() or not (folder/name).stat().st_size:
            raise ValueError(f'ZIP交付文件缺失或为空：{name}')
    with exe.open('rb') as stream:
        digest = hashlib.file_digest(stream, 'sha256').hexdigest()
    prefix = f'videoAssistant-{version}/'
    target = folder/f'videoAssistant-{version}-windows-x64.zip'
    with tempfile.TemporaryDirectory(prefix='.zip-build-', dir=folder) as temporary:
        staged = Path(temporary)/target.name
        # EXE contents are already compressed; STORE adds CRC without another
        # expensive compression layer. Always verify before replacing a good ZIP.
        with zipfile.ZipFile(staged, 'w', compression=zipfile.ZIP_STORED, allowZip64=True) as archive:
            for name in names:
                archive.write(folder/name, prefix+name)
            archive.writestr(prefix+'SHA256.txt', f'{digest}  {exe.name}\n')
            archive.writestr(prefix+'README.txt',
                f'视频助手 {version} Windows x64\r\n请完整解压到本地文件夹，再运行 {exe.name}。\r\n'
                f'若解压报告CRC错误，请重新下载；若不能启动，双击 {checker.name}，将生成的 package-check-result.txt 发回。\r\n')
        with zipfile.ZipFile(staged) as archive:
            bad = archive.testzip()
            if bad: raise ValueError(f'ZIP CRC检查失败：{bad}')
            with archive.open(prefix+exe.name) as stream:
                if hashlib.file_digest(stream, 'sha256').hexdigest() != digest:
                    raise ValueError('ZIP内EXE的SHA256与原文件不一致')
        staged.replace(target)
    return target
