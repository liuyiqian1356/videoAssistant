"""Neural shot detection with a logged FFmpeg fallback.

The legacy threshold is used only by the fallback. Neural probabilities use
TransNetV2's 0.5 threshold and overlapping temporal windows.
"""
from __future__ import annotations

from pathlib import Path

from .ffmpeg_tools import detect_scene_cuts, probe_duration_seconds
from .models import Scene


def detect_scenes(video_path: Path, threshold: float = 0.2, min_scene_length: float = 0.5, *, on_progress=None) -> list[Scene]:
    duration = probe_duration_seconds(video_path)
    report = on_progress or (lambda message: None)
    try:
        from .neural_scenes import detect
        cuts = sorted(detect(video_path, report))
        report("TransNetV2 场景检测已完成")
    except Exception as error:
        report(f"神经网络场景检测不可用，改用 FFmpeg：{error}")
        cuts = sorted(detect_scene_cuts(video_path, threshold=threshold))

    boundaries = [0.0]
    for t in cuts:
        if min_scene_length <= t - boundaries[-1] and duration - t >= min_scene_length:
            boundaries.append(t)
    boundaries.append(duration)

    return [
        Scene(index=i, start=boundaries[i], end=boundaries[i + 1])
        for i in range(len(boundaries) - 1)
    ]
