"""Orchestrates the full analysis: scene detect -> per-scene frame + OCR
-> audio transcript -> assemble. `on_progress(message)` is called at each
stage so a UI can show status without this module knowing anything about
tkinter.
"""
from __future__ import annotations

from pathlib import Path
from typing import Callable

from . import transcript as transcript_mod
from .ffmpeg_tools import probe_duration_seconds
from .frames import fill_frames_and_ocr
from .models import VideoAnalysis
from .scene_detect import detect_scenes


def analyze_video(
    video_path: Path,
    frames_dir: Path,
    scene_threshold: float = 0.2,
    whisper_model_size: str = "small",
    include_transcript: bool = True,
    on_progress: Callable[[str], None] | None = None,
) -> VideoAnalysis:
    def report(msg: str) -> None:
        if on_progress:
            on_progress(msg)

    report("检测场景切换…")
    scenes = detect_scenes(video_path, threshold=scene_threshold, on_progress=report)

    report(f"抓取关键帧并做 OCR（{len(scenes)} 个场景）…")
    fill_frames_and_ocr(video_path, scenes, frames_dir, on_progress=report)

    transcript = []
    if include_transcript:
        report("转写音频字幕（优先使用本地 Whisper 模型）…")
        transcript = transcript_mod.transcribe(video_path, model_size=whisper_model_size, on_progress=report)

    report("完成")
    duration = probe_duration_seconds(video_path)
    return VideoAnalysis(video_path=video_path, duration=duration, scenes=scenes, transcript=transcript)
