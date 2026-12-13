"""Thin ffmpeg/ffprobe wrappers shared by scene_detect.py, frames.py, and
transcript.py. Requires ffmpeg + ffprobe on PATH -- not a Python package
dependency, document it as a system requirement.
"""
from __future__ import annotations
from ..process_utils import managed_run

import re
import subprocess
from pathlib import Path

from ..media_tools import executable
from ..process_utils import hidden_process_options


class FFmpegNotFoundError(Exception):
    pass


def run_ffmpeg(args: list[str], *, timeout=None) -> subprocess.CompletedProcess:
    try:
        return managed_run(
            [executable("ffmpeg"), "-y", "-loglevel", "info", *args],
            check=True,
            timeout=timeout,
            capture_output=True,
            text=True,
            encoding="utf-8", errors="replace",
            **hidden_process_options(),
        )
    except subprocess.TimeoutExpired as e:
        raise RuntimeError(f'FFmpeg处理超时（{timeout}秒）：{args[-1]}') from e
    except subprocess.CalledProcessError as e:
        raise RuntimeError(f'FFmpeg退出码{e.returncode}：{(e.stderr or "无错误输出")[-1500:]}') from e
    except FileNotFoundError as e:
        raise FFmpegNotFoundError("ffmpeg not found on PATH") from e


def probe_duration_seconds(path: Path) -> float:
    try:
        out = managed_run(
            [
                executable("ffprobe"), "-v", "error",
                "-show_entries", "format=duration",
                "-of", "csv=p=0",
                str(path),
            ],
            check=True,
            timeout=30,
            capture_output=True,
            text=True,
            encoding="utf-8", errors="replace",
            **hidden_process_options(),
        )
    except FileNotFoundError as e:
        raise FFmpegNotFoundError("ffprobe not found on PATH") from e
    return float(out.stdout.strip())


def extract_frame(video_path: Path, out_image: Path, at_seconds: float) -> None:
    run_ffmpeg(["-ss", f"{at_seconds:.3f}", "-i", str(video_path), "-frames:v", "1", str(out_image)], timeout=45)


def extract_audio_wav(video_path: Path, out_wav: Path, sample_rate: int = 16000) -> None:
    """Mono 16kHz WAV is what faster-whisper/Whisper models are trained
    on -- extracting it explicitly ourselves (rather than letting
    faster-whisper decode the container) keeps the ffmpeg dependency
    explicit and in one place."""
    run_ffmpeg(
        ["-i", str(video_path), "-vn", "-ac", "1", "-ar", str(sample_rate), str(out_wav)]
    )


def cut_clip(video_path: Path, out_path: Path, start: float, end: float) -> None:
    """Frame-accurate cut. Re-encodes (x264/aac) instead of `-c copy`,
    because stream copy can only cut on keyframes, which would make clips
    start early/late and bleed into neighbouring scenes."""
    out_path.parent.mkdir(parents=True, exist_ok=True)
    run_ffmpeg(
        [
            "-ss", f"{start:.3f}", "-i", str(video_path), "-t", f"{end - start:.3f}",
            "-c:v", "libx264", "-preset", "veryfast", "-crf", "18",
            "-c:a", "aac", "-movflags", "+faststart",
            str(out_path),
        ]
    )


_PTS_TIME_RE = re.compile(r"pts_time:([\d.]+)")


def detect_scene_cuts(video_path: Path, threshold: float = 0.4) -> list[float]:
    """Returns timestamps (seconds) where ffmpeg's scene filter detected a
    frame-to-frame change above `threshold` (0-1, lower = more sensitive).
    These are the *start* of each new scene after the first."""
    result = run_ffmpeg(
        [
            "-i", str(video_path),
            "-vf", f"select='gt(scene,{threshold})',showinfo",
            "-f", "null",
            "-",
        ]
    )
    # showinfo logs to stderr at -loglevel info
    return [float(m) for m in _PTS_TIME_RE.findall(result.stderr)]
