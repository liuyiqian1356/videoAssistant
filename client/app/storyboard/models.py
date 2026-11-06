from __future__ import annotations

import dataclasses
from pathlib import Path


@dataclasses.dataclass
class Scene:
    index: int
    start: float
    end: float
    frame_path: Path | None = None
    ocr_text: str = ""


@dataclasses.dataclass
class TranscriptSegment:
    start: float
    end: float
    text: str


@dataclasses.dataclass
class VideoAnalysis:
    video_path: Path
    duration: float
    scenes: list[Scene]
    transcript: list[TranscriptSegment]
