"""Grabs one representative frame per scene and OCRs it -- reuses
app.ocr_rename.engine.extract_text rather than a second OCR setup, same
RapidOCR models, same lazy import so this module costs nothing to import
without the OCR deps installed.
"""
from __future__ import annotations

from pathlib import Path

from ..ocr_rename.engine import extract_text
from .ffmpeg_tools import extract_frame
from .models import Scene


def fill_frames_and_ocr(video_path: Path, scenes: list[Scene], out_dir: Path) -> None:
    out_dir.mkdir(parents=True, exist_ok=True)
    for scene in scenes:
        midpoint = (scene.start + scene.end) / 2
        frame_path = out_dir / f"scene_{scene.index:03d}.png"
        extract_frame(video_path, frame_path, at_seconds=midpoint)
        scene.frame_path = frame_path
        try:
            scene.ocr_text = extract_text(frame_path)
        except Exception as e:  # OCR failures on one frame shouldn't abort the whole analysis
            scene.ocr_text = f"<OCR failed: {e}>"
