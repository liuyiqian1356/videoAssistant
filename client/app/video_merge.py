"""Merge consecutive source episodes into consistent, numbered episodes."""
from __future__ import annotations

import json
import os
import subprocess
import tempfile
import time
from pathlib import Path
from typing import Callable

from .dedup.processor import ProcessingCancelled, probe
from .media_tools import executable
from .process_utils import hidden_process_options


def merge_episode_group(sources, target: Path, should_stop: Callable[[], bool] = lambda: False,
                        on_progress: Callable[[str], None] = lambda _message: None) -> Path:
    """Normalize mixed input streams then concatenate without changing order."""
    sources = [Path(path) for path in sources]
    if len(sources) < 2:
        raise ValueError("合并至少需要两个视频")
    info = [probe(path) for path in sources]
    width = max(64, min(1920, max(item["width"] for item in info)))
    height = max(64, min(1920, max(item["height"] for item in info)))
    width += width % 2
    height += height % 2
    command = [executable("ffmpeg"), "-hide_banner", "-nostdin", "-loglevel", "error", "-y"]
    for source in sources:
        command.extend(("-i", str(source)))
    filters = []
    inputs = []
    for index, (source, metadata) in enumerate(zip(sources, info)):
        filters.append(
            f"[{index}:v:0]scale={width}:{height}:force_original_aspect_ratio=decrease:flags=lanczos,"
            f"pad={width}:{height}:(ow-iw)/2:(oh-ih)/2:black,setsar=1,fps=30,"
            f"format=yuv420p,setpts=PTS-STARTPTS[v{index}]"
        )
        if metadata["has_audio"]:
            filters.append(
                f"[{index}:a:0]aresample=48000,aformat=sample_fmts=fltp:channel_layouts=stereo,"
                f"apad,atrim=duration={metadata['duration']:.6f},asetpts=PTS-STARTPTS[a{index}]"
            )
        else:
            filters.append(
                f"anullsrc=r=48000:cl=stereo,atrim=duration={metadata['duration']:.6f},"
                f"asetpts=PTS-STARTPTS[a{index}]"
            )
        inputs.extend((f"[v{index}]", f"[a{index}]"))
    filters.append(f"{' '.join(inputs)}concat=n={len(sources)}:v=1:a=1[vout][aout]")
    command.extend(("-filter_complex", ";".join(filters), "-map", "[vout]", "-map", "[aout]",
                    "-c:v", "libx264", "-preset", "veryfast", "-crf", "20", "-pix_fmt", "yuv420p",
                    "-c:a", "aac", "-b:a", "192k", "-movflags", "+faststart"))
    target = Path(target)
    target.parent.mkdir(parents=True, exist_ok=True)
    with tempfile.NamedTemporaryFile(prefix=".merge-", suffix=".mp4", dir=target.parent, delete=False) as handle:
        staged = Path(handle.name)
    try:
        command.append(str(staged))
        last_progress = 0.0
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
                now = time.monotonic()
                if now - last_progress >= 1:
                    on_progress("正在合并视频并统一画面参数…")
                    last_progress = now
                time.sleep(.2)
            if process.returncode:
                errors.seek(0)
                raise RuntimeError(errors.read()[-3000:].strip() or f"FFmpeg 退出码 {process.returncode}")
        if should_stop():
            raise ProcessingCancelled()
        result = probe(staged)
        expected = sum(item["duration"] for item in info)
        if abs(result["duration"] - expected) > max(1.0, expected * .02):
            raise RuntimeError(f"合并后时长异常（预期 {expected:.1f} 秒，实际 {result['duration']:.1f} 秒）")
        if not result["has_audio"]:
            raise RuntimeError("合并结果缺少音轨")
        os.replace(staged, target)
        return target
    finally:
        staged.unlink(missing_ok=True)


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
        signature = [{"path": str(path.resolve()), "bytes": path.stat().st_size,
                      "mtime_ns": path.stat().st_mtime_ns} for path in group]
        marker = target.with_suffix(".json")
        def merge_or_reuse():
            try:
                if target.is_file() and json.loads(marker.read_text(encoding="utf-8")) == signature:
                    probe(target)
                    log("delivery", f"复用已合并的第{number}集素材：{target.name}")
                    return target
            except (OSError, ValueError):
                pass
            path = merge_episode_group(group, target, should_stop,
                lambda message: progress(f"合并第 {number}/{len(groups)} 集组 · {message}", None))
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
