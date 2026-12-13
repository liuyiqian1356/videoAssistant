"""Frame-accurate, fixed-duration MP4 slicing with cancellable FFmpeg jobs."""
from __future__ import annotations
from .process_utils import managed_popen

import math
import os
import subprocess
import tempfile
import time
from pathlib import Path

from typing import Callable

from .dedup.processor import ProcessingCancelled, quality_args, probe, validate_av_timeline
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



def plan_segments(duration, seconds, min_tail_seconds=0):
    """Keep contiguous ranges; fold only a short final tail into its predecessor."""
    if not all(math.isfinite(v) for v in (duration, seconds, min_tail_seconds)) or duration<=0 or seconds<=0:
        raise ValueError('视频与分段时长必须为有限正数')
    if not 0<=min_tail_seconds<=seconds:
        raise ValueError('末集最低时长不能超过每段时长')
    ranges=[]
    start=0.0
    while start<duration-1e-7:
        length=min(seconds,duration-start)
        ranges.append((start,length));start+=length
    if len(ranges)>1 and ranges[-1][1]<min_tail_seconds-1e-7:
        previous=ranges[-2][0]
        ranges[-2:]=[(previous,duration-previous)]
    return ranges


def slice_video(source: Path, output_root: Path, seconds: float,
                prefix: str = "片段", category: str = "分镜",
                should_stop: Callable[[], bool] = lambda: False,
                on_piece: Callable[[Path], None] = lambda _path: None, *, reuse_existing=False,
                encoder_mode="auto", on_log=lambda _message: None, min_tail_seconds=0, expected_hashes=None,episode_title=None) -> list[Path]:
    if not math.isfinite(seconds) or not 0.5 <= seconds <= 10800:
        raise ValueError("切片时长必须在 0.5～10800 秒之间")
    info = probe(source)
    info["duration"] = info.get("video_duration") or info["duration"]
    target_dir = output_root / _safe_name(source.stem)
    target_dir.mkdir(parents=True, exist_ok=True)
    ffmpeg = executable("ffmpeg")
    pieces = []
    ranges = plan_segments(info["duration"], seconds, min_tail_seconds)
    for index, (start, length) in enumerate(ranges):
        if should_stop():
            raise ProcessingCancelled()
        if length < 0.08:
            break
        from .video_requirements import episode_stem
        filename = (episode_stem(episode_title,index+1)+".mp4" if episode_title is not None else
                    f"{_safe_name(prefix)}_{_safe_name(category)}{index + 1:03}.mp4")
        destination = target_dir / filename
        if reuse_existing and destination.is_file():
            try:
                if expected_hashes is not None:
                    import hashlib
                    expected = expected_hashes.get(str(destination.resolve()))
                    if not expected:raise ValueError('此分段没有完成校验记录，重新生成')
                    digest=hashlib.sha256()
                    with destination.open('rb') as stream:
                        while block:=stream.read(1024*1024):
                            if should_stop():raise ProcessingCancelled()
                            digest.update(block)
                    if digest.hexdigest()!=expected:raise ValueError('分段摘要变化，重新生成')
                existing = probe(destination)
                if abs(existing["duration"] - length) <= .15 and existing["width"] > 0 and existing.get("bit_rate",0)>=4_000_000:
                    pieces.append(destination)
                    on_piece(destination)
                    continue
            except ProcessingCancelled:
                raise
            except Exception:
                pass
        if not reuse_existing:
            if episode_title is not None and destination.exists():
                raise FileExistsError(f"规范剧集文件已存在：{destination.name}；请使用继续任务或清理同名旧成片，未自动增加后缀")
            destination = _available(destination)
        with tempfile.NamedTemporaryFile(prefix=".slice-", suffix=".mp4", dir=target_dir,
                                         delete=False) as handle:
            staged = Path(handle.name)
        command = [ffmpeg, "-hide_banner", "-nostdin", "-loglevel", "error", "-y",
                   "-ss", f"{start:.3f}", "-t", f"{length:.3f}", "-i", str(source),
                   "-map", "0:v:0", "-map", "0:a:0?", "-vf",
                   "setpts=PTS-STARTPTS,scale=trunc(iw/2)*2:trunc(ih/2)*2", "-c:v", "libx264",
                   *quality_args(max(6, info.get("bit_rate", 0) / 1_000_000)), "-pix_fmt", "yuv420p",
                   "-af", f"asetpts=PTS-STARTPTS,aresample=48000:async=1000:first_pts=0,apad,atrim=duration={length:.9f}",
                   "-c:a", "aac", "-b:a", "192k", "-movflags", "+faststart", str(staged)]
        def run(command):
            with tempfile.TemporaryFile(mode="w+t", encoding="utf-8", errors="replace") as errors:
                process = managed_popen(command, stdout=subprocess.DEVNULL, stderr=errors,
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
            validate_av_timeline(actual, destination.name)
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
