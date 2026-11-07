"""Local FFmpeg video processing with atomic publication and output checks.

The reference application's Nuitka constants establish these processing
families, but do not expose a complete algorithm. These presets are a local
implementation, not a byte-for-byte reconstruction of that application.
"""
from __future__ import annotations

import dataclasses
import json
import math
import os
import subprocess
import tempfile
import time
from pathlib import Path
from typing import Callable

from ..media_tools import executable
from ..process_utils import hidden_process_options

NORMAL = "普通转码"
SMART = "智能去重"
DEEP = "深度去重"
VIDEO_MODES = (NORMAL, SMART, DEEP)


@dataclasses.dataclass(frozen=True)
class VideoSettings:
    trim_head: float = 0.0
    trim_tail: float = 0.0
    speed: float = 1.0
    crop_percent: float = 0.0
    brightness: float = 0.0
    contrast: float = 1.0
    saturation: float = 1.0
    noise: int = 0
    fps: int = 0

    def validate(self) -> None:
        values = (self.trim_head, self.trim_tail, self.speed, self.crop_percent,
                  self.brightness, self.contrast, self.saturation)
        if not all(math.isfinite(x) for x in values):
            raise ValueError("视频参数必须是有限数值")
        if not (0 <= self.trim_head <= 600 and 0 <= self.trim_tail <= 600):
            raise ValueError("片头和片尾裁剪必须在 0～600 秒之间")
        if not (1 <= self.speed <= 2):
            raise ValueError("倍速必须在 1～2 之间")
        if not (0 <= self.crop_percent <= 10):
            raise ValueError("边缘裁剪必须在 0～10% 之间")
        if not (-0.1 <= self.brightness <= 0.1):
            raise ValueError("亮度必须在 -0.1～0.1 之间")
        if not (0.8 <= self.contrast <= 1.2 and 0.8 <= self.saturation <= 1.2):
            raise ValueError("对比度和饱和度必须在 0.8～1.2 之间")
        if not (isinstance(self.noise, int) and 0 <= self.noise <= 10):
            raise ValueError("噪声强度必须在 0～10 之间")
        if self.fps != 0 and not (isinstance(self.fps, int) and 25 <= self.fps <= 30):
            raise ValueError("帧率必须为原帧率（0）或 25～30")


PRESETS = {
    NORMAL: VideoSettings(),
    SMART: VideoSettings(speed=1.02, crop_percent=0.5, contrast=1.01, saturation=1.01),
    DEEP: VideoSettings(speed=1.05, crop_percent=1.5, contrast=1.02,
                        saturation=1.03, noise=2, fps=27),
}


class ProcessingCancelled(Exception):
    pass


def probe(path: Path) -> dict:
    result = subprocess.run(
        [executable("ffprobe"), "-v", "error", "-show_entries",
         "format=duration:stream=codec_type,width,height", "-of", "json", str(path)],
        capture_output=True, text=True, encoding="utf-8", errors="replace", check=True, **hidden_process_options(),
    )
    data = json.loads(result.stdout)
    videos = [s for s in data.get("streams", []) if s.get("codec_type") == "video"]
    if not videos:
        raise ValueError(f"没有视频流：{path.name}")
    duration = float(data["format"]["duration"])
    if not math.isfinite(duration) or duration <= 0:
        raise ValueError(f"视频时长无效：{path.name}")
    return {
        "duration": duration,
        "width": int(videos[0]["width"]), "height": int(videos[0]["height"]),
        "has_audio": any(s.get("codec_type") == "audio" for s in data.get("streams", [])),
    }


def _filters(settings: VideoSettings, width: int, height: int) -> list[str]:
    filters = []
    if settings.crop_percent:
        cropped_w = max(2, int(width * (1 - settings.crop_percent / 100) / 2) * 2)
        cropped_h = max(2, int(height * (1 - settings.crop_percent / 100) / 2) * 2)
        filters += [f"crop={cropped_w}:{cropped_h}",
                    f"scale={width // 2 * 2}:{height // 2 * 2}:flags=lanczos"]
    if (settings.brightness, settings.contrast, settings.saturation) != (0, 1, 1):
        filters.append(f"eq=brightness={settings.brightness}:contrast={settings.contrast}:saturation={settings.saturation}")
    if settings.noise:
        filters.append(f"noise=alls={settings.noise}:allf=t+u")
    if settings.speed != 1:
        filters.append(f"setpts=(PTS-STARTPTS)/{settings.speed}")
    if settings.fps:
        filters.append(f"fps={settings.fps}")
    filters.append("scale=trunc(iw/2)*2:trunc(ih/2)*2")
    return filters


def output_path(directory: Path, stem: str, mode: str) -> Path:
    base = directory / f"{stem}_{mode}.mp4"
    if not base.exists():
        return base
    for index in range(2, 10000):
        candidate = directory / f"{stem}_{mode}_{index}.mp4"
        if not candidate.exists():
            return candidate
    raise RuntimeError("输出文件名已用尽")


def process_video(source: Path, directory: Path, mode: str, settings: VideoSettings,
                  should_stop: Callable[[], bool] = lambda: False, *,
                  filename: str | None = None,
                  on_progress: Callable[[int], None] | None = None) -> Path:
    if mode not in VIDEO_MODES:
        raise ValueError(f"未知视频处理模式：{mode}")
    settings.validate()
    info = probe(source)
    remaining = info["duration"] - settings.trim_head - settings.trim_tail
    if remaining < 0.5:
        raise ValueError(f"裁剪后不足 0.5 秒：{source.name}")
    if should_stop():
        raise ProcessingCancelled()
    ffmpeg = executable("ffmpeg")
    directory.mkdir(parents=True, exist_ok=True)
    destination = directory / filename if filename else output_path(directory, source.stem, mode)
    if destination.resolve() == source.resolve() or (destination.exists() and destination.samefile(source)):
        raise ValueError("输出文件与源视频相同，请另选输出目录。")
    with tempfile.NamedTemporaryFile(prefix=f".{source.stem}.", suffix=".mp4",
                                     dir=directory, delete=False) as handle:
        staged = Path(handle.name)
    filters = _filters(settings, info["width"], info["height"])
    command = [ffmpeg, "-hide_banner", "-nostdin", "-loglevel", "error",
               "-y", "-ss", f"{settings.trim_head:.3f}", "-t", f"{remaining:.3f}",
               "-i", str(source), "-map", "0:v:0", "-map", "0:a:0?",
               "-vf", ",".join(filters), "-c:v", "libx264", "-preset", "veryfast",
               "-crf", "20", "-pix_fmt", "yuv420p"]
    if info["has_audio"]:
        if settings.speed != 1:
            command += ["-af", f"atempo={settings.speed}"]
        command += ["-c:a", "aac", "-b:a", "192k"]
    progress_path = staged.with_suffix(".progress")
    if on_progress:
        command += ["-progress", str(progress_path), "-stats_period", "0.25"]
    command += ["-movflags", "+faststart", str(staged)]
    expected = remaining / settings.speed
    progress_offset = last_percent = 0
    try:
        with tempfile.TemporaryFile(mode="w+t", encoding="utf-8") as errors:
            process = subprocess.Popen(command, stdout=subprocess.DEVNULL, stderr=errors,
                                       **hidden_process_options())
            while process.poll() is None:
                if should_stop():
                    process.terminate()
                    try:
                        process.wait(timeout=5)
                    except subprocess.TimeoutExpired:
                        process.kill()
                        process.wait()
                    raise ProcessingCancelled()
                if on_progress and progress_path.exists():
                    with progress_path.open("rb") as updates:
                        updates.seek(progress_offset)
                        for line in updates:
                            if not line.endswith(b"\n"):
                                break
                            progress_offset += len(line)
                            key, _, value = line.strip().partition(b"=")
                            if key == b"out_time_us" and value.lstrip(b"-").isdigit():
                                percent = min(99, int(int(value) / (expected * 10_000)))
                                if percent > last_percent:
                                    last_percent = percent
                                    on_progress(percent)
                time.sleep(0.15)
            if process.returncode:
                errors.seek(0)
                raise RuntimeError(errors.read()[-2000:].strip() or f"FFmpeg 退出码 {process.returncode}")
        rendered = probe(staged)
        if abs(rendered["duration"] - expected) > max(0.6, expected * 0.03):
            raise RuntimeError(f"输出时长异常：预期 {expected:.2f} 秒，实际 {rendered['duration']:.2f} 秒")
        if info["has_audio"] and not rendered["has_audio"]:
            raise RuntimeError("输出缺少音轨")
        os.replace(staged, destination)
        if on_progress:
            on_progress(100)
        return destination
    finally:
        staged.unlink(missing_ok=True)
        progress_path.unlink(missing_ok=True)
