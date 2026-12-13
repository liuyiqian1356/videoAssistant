"""Merge consecutive source episodes into consistent, numbered episodes."""
from __future__ import annotations
from .process_utils import managed_run
from .process_utils import managed_popen

import json
from fractions import Fraction
import math
import os
import shutil
import subprocess
import tempfile
import time
from pathlib import Path
from typing import Callable

import numpy as np
from PIL import Image

from .dedup.processor import ProcessingCancelled, probe
from .media_tools import executable
from .dedup.processor import quality_args, validate_av_timeline
from .process_utils import hidden_process_options

OVERLAP_ALGORITHM_VERSION = 3
OVERLAP_SAMPLE_FPS = 4
OVERLAP_WINDOW_SECONDS = 8
OVERLAP_MIN_SECONDS = 1.5


def _frame_hashes(path: Path, *, tail: bool, seconds: float = OVERLAP_WINDOW_SECONDS) -> list[int]:
    command = [executable("ffmpeg"), "-hide_banner", "-nostdin", "-loglevel", "error"]
    if tail:
        command.extend(("-sseof", f"-{seconds:.3f}"))
    else:
        command.extend(("-ss", "0"))
    command.extend(("-i", str(path), "-t", f"{seconds:.3f}", "-vf",
                    f"fps={OVERLAP_SAMPLE_FPS},scale=64:64:flags=lanczos,format=gray",
                    "-f", "rawvideo", "-pix_fmt", "gray", "pipe:1"))
    result = managed_run(command, check=True, capture_output=True, timeout=60,
                            **hidden_process_options())
    frame_size = 64 * 64
    frame_count = len(result.stdout) // frame_size
    if frame_count == 0:
        return []
    frames = np.frombuffer(result.stdout[:frame_count * frame_size], dtype=np.uint8).reshape((-1, 64, 64))
    n = 32
    coordinate = np.arange(n)
    matrix = np.cos(np.pi / n * (coordinate + 0.5) * coordinate[:, None])
    hashes = []
    for frame in frames:
        pixels = np.asarray(Image.fromarray(frame).resize((n, n), Image.Resampling.LANCZOS), dtype=float)
        low_freq = (matrix @ pixels @ matrix.T)[:8, :8]
        median = np.median(low_freq)
        hashes.append(sum((int(value > median) << bit) for bit, value in enumerate(low_freq.flat)))
    return hashes


def detect_repeated_tail(previous: Path, current: Path, *, should_stop: Callable[[], bool] = lambda: False,
                         previous_duration: float | None = None) -> float:
    """Find a repeated, possibly slow-motion tail and return how much of it to cut.

    The earlier episode keeps its unique ending before the repeated segment; the
    repeated segment and anything after it are removed from that episode's tail.
    Uncertain matches return zero so no source footage is removed.
    """
    if should_stop():
        raise ProcessingCancelled()
    if previous_duration is None:
        previous_duration = probe(previous)["duration"]
    window = min(OVERLAP_WINDOW_SECONDS, previous_duration)
    max_trim = min(OVERLAP_WINDOW_SECONDS, previous_duration * 0.2)
    min_frames = int(np.ceil(OVERLAP_MIN_SECONDS * OVERLAP_SAMPLE_FPS))
    max_frames = int(np.floor(max_trim * OVERLAP_SAMPLE_FPS))
    if max_frames < min_frames:
        return 0.0
    prior_hashes = _frame_hashes(previous, tail=True, seconds=window)
    intro_hashes = _frame_hashes(current, tail=False, seconds=OVERLAP_WINDOW_SECONDS)
    if should_stop():
        raise ProcessingCancelled()
    from . import native_core
    if native_core.executable() is not None:
        result=native_core.call('overlap',a=[str(h) for h in prior_hashes],b=[str(h) for h in intro_hashes],min=min_frames,max=max_frames)
        return round(window-result['start']/OVERLAP_SAMPLE_FPS,3) if result is not None else 0.0
    return _match_tail_reference(prior_hashes,intro_hashes,min_frames,max_frames,window)


def _match_tail_reference(prior_hashes, intro_hashes, min_frames, max_frames, window):
    candidates = []
    for start in range(len(prior_hashes)):
        available = min(len(prior_hashes) - start, max_frames)
        if available < min_frames:
            continue
        for rate_tenths in range(4, 26):
            rate = rate_tenths / 10
            distances = []
            covered_intro = 0
            for offset in range(available):
                intro_index = int(round(offset * rate))
                if intro_index >= len(intro_hashes):
                    break
                distances.append((prior_hashes[start + offset] ^ intro_hashes[intro_index]).bit_count())
                covered_intro = intro_index + 1
                length = len(distances)
                intro_span = covered_intro / OVERLAP_SAMPLE_FPS
                if length < min_frames or intro_span < OVERLAP_MIN_SECONDS:
                    continue
                mean_distance = sum(distances) / length
                close_fraction = sum(distance <= 8 for distance in distances) / length
                if mean_distance <= 5.5 and close_fraction >= 0.9 and max(distances) <= 12:
                    candidates.append((length, mean_distance, start))
    if not candidates:
        return 0.0
    # Prefer the longest reliable speed-adjusted match; ties use the closest
    # visual match, then the occurrence nearest the end (smallest safe cut).
    length, _distance, _start = max(candidates, key=lambda item: (item[0], -item[1], item[2]))
    return round(window - _start / OVERLAP_SAMPLE_FPS, 3)


def merge_episode_group(sources, target: Path, should_stop: Callable[[], bool] = lambda: False,
                        on_progress: Callable[[str], None] = lambda _message: None,
                        tail_trims: list[float] | None = None) -> Path:
    """Normalize mixed input streams then concatenate without changing order."""
    sources = [Path(path) for path in sources]
    if len(sources) < 2:
        raise ValueError("合并至少需要两个视频")
    tail_trims = list(tail_trims or [0.0] * len(sources))
    if len(tail_trims) != len(sources):
        raise ValueError("合并裁剪时长与视频数量不匹配")
    info = []
    for index, path in enumerate(sources, 1):
        if should_stop():
            raise ProcessingCancelled()
        try:
            metadata=probe(path)
            metadata["duration"]=metadata.get("video_duration") or metadata["duration"]
            info.append(metadata)
        except Exception as exc:
            raise RuntimeError(f"读取合并素材 {index}/{len(sources)} 失败：{path}；{exc}") from exc
    for index, (trim, metadata) in enumerate(zip(tail_trims, info)):
        if trim < 0 or trim >= metadata["duration"]:
            raise ValueError(f"第{index + 1}段的片尾裁剪时长无效")
    width = max(64, max(item["width"] for item in info))
    height = max(64, max(item["height"] for item in info))
    width += width % 2
    height += height % 2
    frame_rate = info[0].get("frame_rate", "30/1")
    if frame_rate in {"0/0", "0/1", "0"}:
        frame_rate = "30/1"
    target = Path(target).resolve()
    target.parent.mkdir(parents=True, exist_ok=True)
    rate = Fraction(frame_rate)
    durations = [max(1, int(math.floor((item["duration"]-trim)*float(rate)+.5)))/float(rate)
                 for item,trim in zip(info,tail_trims)]
    expected = sum(durations)
    on_progress("音画同步策略：统一帧时间轴与48 kHz采样；中间音轨无损，整剧只编码一次AAC，避免逐集累积延迟")
    bitrate = max(6, *(item.get("bit_rate", 0) / 1_000_000 for item in info))
    estimate = expected * (bitrate * 1_000_000 + 192000) / 8
    free = shutil.disk_usage(target.parent).free
    on_progress(f"共 {len(sources)} 集，合并后约 {expected / 60:.1f} 分钟；"
                f"临时素材与母片预计需要约 {estimate * 2 / 1024**3:.1f} GB，"
                f"磁盘可用 {free / 1024**3:.1f} GB（实际大小取决于编码结果）")
    if free < 64 * 1024**2:
        raise RuntimeError(f"合并准备失败：输出磁盘剩余空间不足 64 MB；目录：{target.parent}")

    def run(command, stage, folder):
        if should_stop():
            raise ProcessingCancelled()
        with tempfile.TemporaryFile(mode="w+t", encoding="utf-8", errors="replace") as errors:
            try:
                process = managed_popen(command, cwd=folder, stdout=subprocess.DEVNULL,
                                           stderr=errors, **hidden_process_options())
            except OSError as exc:
                reason = ("Windows 命令或文件路径超过系统长度限制" if getattr(exc, "winerror", None) == 206
                          else str(exc))
                raise RuntimeError(f"{stage}无法启动：{reason}；输出目录：{target.parent}") from exc
            try:
                last_progress = 0.0
                while process.poll() is None:
                    if should_stop():
                        raise ProcessingCancelled()
                    now = time.monotonic()
                    if now - last_progress >= 1:
                        on_progress(stage)
                        last_progress = now
                    time.sleep(.2)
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
                detail = errors.read()[-6000:].strip()
                lower = detail.lower()
                reason = "请查看下方 FFmpeg 具体错误"
                if "no space left" in lower or "disk full" in lower:
                    reason = "输出磁盘空间不足"
                elif "file too large" in lower:
                    reason = "输出文件超过文件系统大小限制（FAT32 单文件上限约 4 GB）"
                elif "cannot allocate memory" in lower or "out of memory" in lower:
                    reason = "内存不足"
                elif "permission denied" in lower or "access is denied" in lower:
                    reason = "目录无写入权限或文件被占用"
                elif "invalid data" in lower or "error while decoding" in lower:
                    reason = "输入视频损坏或无法解码"
                remaining = shutil.disk_usage(target.parent).free / 1024**3
                raise RuntimeError(f"{stage}失败：{reason}；退出码 {process.returncode}；"
                                   f"总时长 {expected / 60:.1f} 分钟；磁盘剩余 {remaining:.2f} GB；"
                                   f"FFmpeg：{detail or '没有返回错误文本'}")

    # One decoder at a time bounds memory and command length regardless of episode count.
    # Relative ASCII names keep the concat manifest independent of long source paths.
    with tempfile.TemporaryDirectory(prefix=".merge-", dir=target.parent) as temporary:
        folder = Path(temporary)
        base = [executable("ffmpeg"), "-hide_banner", "-nostdin", "-loglevel", "error", "-y"]
        parts = []
        for index, (source, metadata, trim) in enumerate(zip(sources, info, tail_trims)):
            duration = durations[index]
            name = f"part-{index:05d}.mov"
            command = [*base, "-i", str(source.resolve())]
            if not metadata["has_audio"]:
                command.extend(("-f", "lavfi", "-i", "anullsrc=r=48000:cl=stereo"))
            vf = (f"setpts=PTS-STARTPTS,scale={width}:{height}:force_original_aspect_ratio=decrease:flags=lanczos,"
                  f"pad={width}:{height}:(ow-iw)/2:(oh-ih)/2:black,setsar=1,fps={frame_rate},format=yuv420p")
            command.extend(("-map", "0:v:0", "-map", "0:a:0" if metadata["has_audio"] else "1:a:0",
                            "-vf", vf, "-af", f"asetpts=PTS-STARTPTS,aresample=48000:async=1000:first_pts=0,apad,atrim=end_sample={round(duration*48000)},asetpts=N/SR/TB",
                            "-t", f"{duration:.6f}", "-c:v", "libx264", *quality_args(bitrate),
                            "-pix_fmt", "yuv420p", "-video_track_timescale", str(rate.numerator),
                            "-c:a", "pcm_s16le", "-ar", "48000", "-ac", "2", name))
            run(command, f"统一素材 {index + 1}/{len(sources)}：{source.name}", folder)
            validate_av_timeline(probe(folder/name), f"第{index+1}段规范化素材")
            parts.append(name)
        manifest = folder / "inputs.txt"
        manifest.write_text("".join(f"file '{name}'\nduration {duration:.9f}\n" for name,duration in zip(parts,durations)), encoding="utf-8")
        staged = folder / "merged.mp4"
        run([*base, "-f", "concat", "-safe", "1", "-i", "inputs.txt", "-map", "0:v:0", "-map", "0:a:0",
             "-c:v", "copy", "-af", "aresample=48000:async=1000:first_pts=0",
             "-c:a", "aac", "-b:a", "192k", "-movflags", "+faststart", str(staged)], "拼接整剧母片", folder)
        if should_stop():
            raise ProcessingCancelled()
        result = probe(staged)
        if abs(result["duration"] - expected) > max(1.0, expected * .02):
            raise RuntimeError(f"合并结果校验失败：预期 {expected:.1f} 秒，实际 {result['duration']:.1f} 秒")
        if not result["has_audio"]:
            raise RuntimeError("合并结果校验失败：缺少音轨")
        validate_av_timeline(result, "整剧母片")
        on_progress(f"音画时间轴校验通过：画面 {result.get("video_duration",0):.3f} 秒，音轨 {result.get("audio_duration",0):.3f} 秒")
        os.replace(staged, target)
        return target


def prepare_episode_groups(videos, root: Path, group_size: int, journal, log,
                           should_stop=lambda: False, progress=lambda *_: None):
    """Return source videos unchanged for size 1, otherwise cached merged files."""
    videos = list(videos)
    if group_size <= 1:
        return videos
    groups = [videos[index:index + group_size] for index in range(0, len(videos), group_size)]
    merged = []
    for number, group in enumerate(groups, 1):
        if should_stop():
            raise ProcessingCancelled()
        if len(group) == 1:
            journal.record(f"merge:{number}", "merge", f"第{number}集保持单集", number=number,
                           sources=group, group_size=1)
            merged.append(group[0])
            log("delivery", f"最后剩余1集，保留为新第{number}集")
            continue
        target = Path(root) / ".delivery-cache" / "merged-inputs" / f"episode-{number:04d}.mp4"
        if journal.reusable(f"merge:{number}"):
            merged.append(target)
            log('delivery', f'第{number}集合并素材已校验，跳过重复检测与编码')
            continue
        tail_trims = [0.0] * len(group)
        for index, (previous, current) in enumerate(zip(group, group[1:])):
            try:
                overlap = detect_repeated_tail(previous, current, should_stop=should_stop)
            except ProcessingCancelled:
                raise
            except Exception as exc:
                overlap = 0.0
                log("delivery", f"{previous.name} 片尾重复检测未完成，保留原素材：{exc}")
            tail_trims[index] = overlap
            if overlap:
                log("delivery", f"检测到 {previous.name} 片尾与下一集片头重复，合并时裁掉本集片尾 {overlap:.1f} 秒")
        signature = {
            "algorithm_version": OVERLAP_ALGORITHM_VERSION,
            "sources": [{"path": str(path.resolve()), "bytes": path.stat().st_size,
                         "mtime_ns": path.stat().st_mtime_ns} for path in group],
            "tail_trims": tail_trims,
        }
        marker = target.with_suffix(".json")
        reuse_allowed = not (journal.resume and journal.data['steps'].get(f'merge:{number}', {}).get('artifacts'))
        def merge_or_reuse():
            try:
                if reuse_allowed and target.is_file() and json.loads(marker.read_text(encoding="utf-8")) == signature:
                    probe(target)
                    log("delivery", f"复用已合并的第{number}集素材：{target.name}")
                    return target
            except (OSError, ValueError):
                pass
            path = merge_episode_group(group, target, should_stop,
                lambda message: progress(f"合并第 {number}/{len(groups)} 集组 · {message}", None),
                tail_trims=tail_trims)
            marker.write_text(json.dumps(signature, ensure_ascii=False, indent=2), encoding="utf-8")
            return path
        try:
            merged_path = journal.call(f"merge:{number}", "merge", f"第{number}集（合并{len(group)}集）",
                                       merge_or_reuse, number=number, target=target,
                                       sources=group, group_size=len(group))
        except ProcessingCancelled:
            journal.data["steps"].pop(f"merge:{number}", None)
            journal.save()
            raise
        except Exception as exc:
            log("delivery", f"第{number}集合并失败 — {exc}")
            raise
        merged.append(merged_path)
        log("delivery", f"{len(group)} 集已合并为新第{number}集：{merged_path.name}")
    return merged


def prepare_full_series(videos, root: Path, journal, log, should_stop=lambda: False, progress=lambda *_: None):
    """Merge all episodes once, trimming only confident repeated tail overlaps."""
    videos = list(videos)
    if len(videos) < 2:
        return videos
    if journal.reusable('merge:full-series'):
        target = Path(journal.data['steps']['merge:full-series']['target'])
        log('delivery', '整剧母片已校验，跳过重复检测与合并编码')
        return [target]
    trims = [0.0] * len(videos)
    for index, (previous, current) in enumerate(zip(videos, videos[1:])):
        if should_stop():
            raise ProcessingCancelled()
        try:
            trims[index] = detect_repeated_tail(previous, current, should_stop=should_stop)
        except ProcessingCancelled:
            raise
        except Exception as exc:
            log("delivery", f"{previous.name} 重复片尾检测失败，保留原片尾：{exc}")
        if trims[index]:
            log("delivery", f"{previous.name} 与下一集有约 {trims[index]:.1f} 秒重复慢放，合并时裁除")
    target = Path(root) / ".delivery-cache" / "merged-inputs" / "full-series.mp4"
    signature = {"algorithm_version": OVERLAP_ALGORITHM_VERSION,
                 "sources": [{"path": str(p.resolve()), "bytes": p.stat().st_size,
                              "mtime_ns": p.stat().st_mtime_ns} for p in videos],
                 "tail_trims": trims}
    marker = target.with_suffix(".json")
    reuse_allowed = not (journal.resume and journal.data['steps'].get('merge:full-series', {}).get('artifacts'))
    def render():
        try:
            if reuse_allowed and target.is_file() and json.loads(marker.read_text(encoding="utf-8")) == signature:
                probe(target)
                log("delivery", "复用已生成的整剧合并母片")
                return target
        except (OSError, ValueError):
            pass
        last_stage = None
        def report(message):
            nonlocal last_stage
            if message != last_stage:
                log("delivery", f"整剧合并：{message}")
                last_stage = message
            progress(f"整部剧合并 · {message}", None)
        result = merge_episode_group(videos, target, should_stop, report, trims)
        marker.write_text(json.dumps(signature, ensure_ascii=False, indent=2), encoding="utf-8")
        return result
    result = journal.call("merge:full-series", "merge", "整部剧合并", render,
                          target=target, sources=videos, group_size=len(videos))
    log("delivery", f"整剧母片已合并：{result.name}")
    return [result]
