"""Install the current release's Windows Actions artifact into client/dist."""
import argparse
import hashlib
from pathlib import Path
import shutil
import struct
import subprocess
import sys
import tempfile
import zipfile

CLIENT = Path(__file__).resolve().parents[1]
REPOSITORY = "liuyiqian1356/videoAssistant"
SIDECARS = ("THIRD_PARTY_NOTICES.txt", "FFmpeg-GPLv3-LICENSE.txt", "ffmpeg-build-info.txt")


def verify_exe(path):
    with path.open("rb") as stream:
        if stream.read(2) != b"MZ":
            raise ValueError("产物缺少 Windows EXE 文件头")
        stream.seek(0x3C)
        offset = struct.unpack("<I", stream.read(4))[0]
        stream.seek(offset)
        if stream.read(6) != b"PE\0\0\x64\x86":
            raise ValueError("产物不是 Windows x64 EXE")


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    source = parser.add_mutually_exclusive_group(required=True)
    source.add_argument("--archive", type=Path, help="浏览器下载的 Actions ZIP")
    source.add_argument("--run", help="Actions 运行编号，需要已登录的 GitHub CLI")
    parser.add_argument("--sha256", help="浏览器下载 ZIP 的 GitHub Artifact SHA-256")
    args = parser.parse_args()
    if args.sha256 and not args.archive:
        parser.error("--sha256 只能和 --archive 一起使用")

    version = subprocess.check_output(
        [sys.executable, str(CLIENT / "tools/bump_version.py"), "--current"], text=True
    ).strip()
    exe = f"视频助手-{version}.exe"
    files = (exe, *SIDECARS)
    dist = CLIENT / "dist"
    dist.mkdir(exist_ok=True)
    with tempfile.TemporaryDirectory(prefix=".windows-artifact-", dir=dist) as temporary:
        stage = Path(temporary)
        if args.archive:
            if args.sha256:
                with args.archive.open("rb") as stream:
                    digest = hashlib.file_digest(stream, "sha256").hexdigest()
                if digest != args.sha256.lower():
                    raise ValueError("ZIP 的 SHA-256 与 GitHub Artifact 不一致")
            with zipfile.ZipFile(args.archive) as archive:
                for name in files:
                    with archive.open(name) as stream, (stage / name).open("wb") as target:
                        shutil.copyfileobj(stream, target)
        else:
            gh = shutil.which("gh")
            if gh is None:
                raise ValueError("找不到 GitHub CLI。可从浏览器下载 ZIP 后使用 --archive。")
            subprocess.run([gh, "run", "watch", args.run, "-R", REPOSITORY, "--exit-status"], check=True)
            subprocess.run([gh, "run", "download", args.run, "-R", REPOSITORY,
                            "-n", f"videoAssistant-windows-x64-{version}", "-D", str(stage)], check=True)

        verify_exe(stage / exe)
        if any(not (stage / name).stat().st_size for name in SIDECARS):
            raise ValueError("产物的第三方许可文件不完整")
        shutil.copyfile(stage / exe, stage / "视频助手.exe")
        for name in (*SIDECARS, exe, "视频助手.exe"):
            (stage / name).replace(dist / name)
    print(dist / exe)


if __name__ == "__main__":
    try:
        main()
    except (OSError, ValueError, KeyError, struct.error, zipfile.BadZipFile, subprocess.CalledProcessError) as exc:
        sys.exit(f"同步 Windows 产物失败：{exc}")
