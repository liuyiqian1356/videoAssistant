"""Turns ffmpeg's raw scene-cut timestamps into a list of Scene spans
covering the whole video (no gaps, no overlaps).

threshold's default (0.2) was picked empirically against one synthetic
test clip (two flat-color frames with a hard cut) -- see
tests/test_storyboard_pipeline.py and app/storyboard/README.md. ffmpeg's
`scene` score for that *obvious* hard cut came out to ~0.25-0.3, well
under the commonly-cited "0.4 is a typical scene-cut threshold" guidance,
which was tuned against real video (motion, texture, compression), not
flat synthetic colors. Treat 0.2 as a starting point to re-tune against
your actual target footage, not a validated constant.
"""
from __future__ import annotations

from pathlib import Path

from .ffmpeg_tools import detect_scene_cuts, probe_duration_seconds
from .models import Scene


def detect_scenes(video_path: Path, threshold: float = 0.2, min_scene_length: float = 0.5) -> list[Scene]:
    duration = probe_duration_seconds(video_path)
    cuts = sorted(detect_scene_cuts(video_path, threshold=threshold))

    boundaries = [0.0]
    for t in cuts:
        if t - boundaries[-1] >= min_scene_length:
            boundaries.append(t)
    boundaries.append(duration)

    return [
        Scene(index=i, start=boundaries[i], end=boundaries[i + 1])
        for i in range(len(boundaries) - 1)
    ]
