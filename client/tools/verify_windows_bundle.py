"""Verify that the Windows onefile archive contains its runtime resources."""
from __future__ import annotations

import sys
import subprocess
import tempfile
from pathlib import Path

from PyInstaller.archive.readers import CArchiveReader


def main() -> int:
    if len(sys.argv) != 2:
        print("usage: verify_windows_bundle.py <exe>", file=sys.stderr)
        return 2

    exe = Path(sys.argv[1])
    reader = CArchiveReader(str(exe))
    entries = list(reader.toc)
    normalized = {entry: entry.replace("\\", "/").lower() for entry in entries}

    def find_entry(filename: str, under: str | None = None) -> str | None:
        suffix = filename.lower()
        for entry, name in normalized.items():
            if name.endswith("/" + suffix) or name == suffix:
                if under is None or f"/{under.lower()}/" in f"/{name}/":
                    return entry
        return None

    required = {
        "server_url.txt": find_entry("server_url.txt"),
        "ffmpeg/ffmpeg.exe": find_entry("ffmpeg.exe", "ffmpeg"),
        "ffmpeg/ffprobe.exe": find_entry("ffprobe.exe", "ffmpeg"),
        "THIRD_PARTY_NOTICES.txt": find_entry("third_party_notices.txt", "licenses"),
        "ffmpeg-build-info.txt": find_entry("ffmpeg-build-info.txt", "licenses"),
        "GPLv3 LICENSE.txt": find_entry("license.txt", "licenses"),
    }
    missing = [label for label, entry in required.items() if entry is None]
    if missing:
        print("Missing bundled resources: " + ", ".join(missing), file=sys.stderr)
        print("Archive entries: " + ", ".join(entries[:80]), file=sys.stderr)
        return 1

    server_url = reader.extract(required["server_url.txt"]).decode("utf-8-sig").strip()
    if not server_url.startswith("https://"):
        print(f"Unexpected authorization server URL: {server_url!r}", file=sys.stderr)
        return 1

    print(f"Authorization server: {server_url}")
    for label in required:
        print(f"Bundled: {label}")

    # Windows Defender may briefly hold extracted executable files after a
    # smoke run, so tolerate delayed cleanup of this temporary verification copy.
    with tempfile.TemporaryDirectory(
        prefix="video-assistant-ffmpeg-check-", ignore_cleanup_errors=True
    ) as temp:
        ffmpeg_dir = Path(temp) / "ffmpeg"
        ffmpeg_dir.mkdir()
        for label in ("ffmpeg/ffmpeg.exe", "ffmpeg/ffprobe.exe"):
            destination = ffmpeg_dir / label.rsplit("/", 1)[-1]
            destination.write_bytes(reader.extract(required[label]))
            check = subprocess.run(
                [str(destination), "-version"], capture_output=True, text=True, timeout=30
            )
            expected_prefix = destination.stem.lower()
            if check.returncode != 0 or not check.stdout.startswith(expected_prefix):
                print(f"Bundled tool failed to start: {label}\n{check.stderr[-1000:]}", file=sys.stderr)
                return 1
        sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
        import app.media_tools as media_tools
        sys._MEIPASS = temp
        for tool_name in ("ffmpeg", "ffprobe"):
            selected = Path(media_tools.executable(tool_name)).resolve()
            expected = (ffmpeg_dir / f"{tool_name}.exe").resolve()
            if selected != expected:
                print(f"{tool_name} resolved outside the bundled runtime: {selected}", file=sys.stderr)
                return 1
        encoders = subprocess.run(
            [str(ffmpeg_dir / "ffmpeg.exe"), "-hide_banner", "-encoders"],
            capture_output=True, text=True, timeout=30,
        )
        if encoders.returncode != 0 or "libx264" not in encoders.stdout:
            print("Bundled ffmpeg.exe is missing the required libx264 encoder.", file=sys.stderr)
            return 1
        sample = Path(temp) / "ffmpeg-smoke.mp4"
        transcode = subprocess.run(
            [
                str(ffmpeg_dir / "ffmpeg.exe"), "-hide_banner", "-loglevel", "error", "-y",
                "-f", "lavfi", "-i", "color=c=black:s=64x64:d=0.4",
                "-f", "lavfi", "-i", "sine=frequency=1000:duration=0.4", "-shortest",
                "-c:v", "libx264", "-c:a", "aac", str(sample),
            ],
            capture_output=True, text=True, timeout=60,
        )
        if transcode.returncode != 0 or not sample.is_file() or sample.stat().st_size == 0:
            print(f"Bundled FFmpeg transcode smoke check failed:\n{transcode.stderr[-1000:]}", file=sys.stderr)
            return 1
        probe = subprocess.run(
            [
                str(ffmpeg_dir / "ffprobe.exe"), "-v", "error", "-show_entries",
                "format=duration", "-of", "default=noprint_wrappers=1:nokey=1", str(sample),
            ],
            capture_output=True, text=True, timeout=30,
        )
        if probe.returncode != 0 or float(probe.stdout.strip() or "0") <= 0:
            print(f"Bundled ffprobe failed to read the smoke video:\n{probe.stderr[-1000:]}", file=sys.stderr)
            return 1
    print("FFmpeg/ffprobe launch and libx264 encoder check passed")
    print(f"Verified onefile EXE: {exe} ({exe.stat().st_size:,} bytes)")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
