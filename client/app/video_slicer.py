"""Frame-accurate, fixed-duration MP4 slicing with cancellable FFmpeg jobs."""
from __future__ import annotations

import math
import os
import subprocess
import tempfile
import time
from pathlib import Path

from typing import Callable

from .dedup.processor import ProcessingCancelled, quality_args, probe
from .media_tools import executable
from .process_utils import hidden_process_options


DEFAULT_SLICE_SECONDS = 10


def _safe_name(name: str) -> str:
    return "".join("_" if char in '\\/:*?"<>|' else char for char in name).strip() or "片段"


def _available(path: Path) -> Path:
    if not path.exists():
        return path
    for index in range(2, 10000):
        candidate = path.with_name(f"{path.stem}_{index}{path.suffix}")
        if not candidate.exists():
            return candidate
    raise RuntimeError("输出文件名已用尽")


def slice_video(source: Path, output_root: Path, seconds: float,
                prefix: str = "片段", category: str = "分镜",
                should_stop: Callable[[], bool] = lambda: False,
                on_piece: Callable[[Path], None] = lambda _path: None, *, reuse_existing=False,
                encoder_mode="auto", on_log=lambda _message: None) -> list[Path]:
    if not math.isfinite(seconds) or not 0.5 <= seconds <= 10800:
        raise ValueError("切片时长必须在 0.5～10800 秒之间")
    info = probe(source)
    target_dir = output_root / _safe_name(source.stem)
    target_dir.mkdir(parents=True, exist_ok=True)
    ffmpeg = executable("ffmpeg")
    pieces = []
    count = math.ceil(info["duration"] / seconds)
    for index in range(count):
        if should_stop():
            raise ProcessingCancelled()
        start = index * seconds
        length = min(seconds, info["duration"] - start)
        if length < 0.08:
            break
        filename = f"{_safe_name(prefix)}_{_safe_name(category)}{index + 1:03}.mp4"
        destination = target_dir / filename
        if reuse_existing and destination.is_file():
            try:
                existing = probe(destination)
                if abs(existing["duration"] - length) <= .15 and existing["width"] > 0 and existing.get("bit_rate",0)>=4_000_000:
                    pieces.append(destination)
                    on_piece(destination)
                    continue
            except Exception:
                pass
        if not reuse_existing:
            destination = _available(destination)
        with tempfile.NamedTemporaryFile(prefix=".slice-", suffix=".mp4", dir=target_dir,
                                         delete=False) as handle:
            staged = Path(handle.name)
        command = [ffmpeg, "-hide_banner", "-nostdin", "-loglevel", "error", "-y",
                   "-ss", f"{start:.3f}", "-t", f"{length:.3f}", "-i", str(source),
                   "-map", "0:v:0", "-map", "0:a:0?", "-vf",
                   "scale=trunc(iw/2)*2:trunc(ih/2)*2", "-c:v", "libx264",
                   *quality_args(max(6, info.get("bit_rate", 0) / 1_000_000)), "-pix_fmt", "yuv420p",
                   "-c:a", "aac", "-b:a", "192k", "-movflags", "+faststart", str(staged)]
        def run(command):
            with tempfile.TemporaryFile(mode="w+t", encoding="utf-8") as errors:
                process = subprocess.Popen(command, stdout=subprocess.DEVNULL, stderr=errors,
                                           **hidden_process_options())
                try:
                    while process.poll() is None:
                        if should_stop():
                            raise ProcessingCancelled()
                        time.sleep(0.15)
                finally:
                    if process.poll() is None:
                        process.terminate()
                        try:
                            process.wait(timeout=5)
                        except subprocess.TimeoutExpired:
                            process.kill()
                            process.wait()
                if process.returncode:
                    errors.seek(0)
                    raise RuntimeError(errors.read()[-2000:].strip() or f"FFmpeg 退出码 {process.returncode}")

        def validate():
            actual = probe(staged)
            if abs(actual["duration"] - length) > max(0.35, length * 0.03):
                raise RuntimeError(f"切片时长异常：{destination.name}")
            if info["has_audio"] and not actual["has_audio"]:
                raise RuntimeError(f"切片缺少音轨：{destination.name}")
            if (actual['width'],actual['height']) != (info['width']//2*2,info['height']//2*2):
                raise RuntimeError(f"素材分辨率异常：{destination.name}")
            return actual

        try:
            from .dedup.encoding import encode
            encode(command, run, validate, mode=encoder_mode,
                   size=(info["width"]//2*2,info["height"]//2*2),
                   should_stop=should_stop,log=on_log)
            os.replace(staged, destination)
            pieces.append(destination)
            on_piece(destination)
        finally:
            staged.unlink(missing_ok=True)
    return pieces
