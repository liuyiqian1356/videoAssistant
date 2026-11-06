"""Renders a VideoAnalysis into a .docx shot list, same python-docx
approach as app.cost_report.word_export."""
from __future__ import annotations

from pathlib import Path

from docx import Document
from docx.shared import Inches

from .models import VideoAnalysis


def _fmt_time(seconds: float) -> str:
    m, s = divmod(seconds, 60)
    return f"{int(m):02d}:{s:05.2f}"


def export_docx(analysis: VideoAnalysis, out_path, title: str = "分镜分析报告") -> Path:
    doc = Document()
    doc.add_heading(title, level=1)
    doc.add_paragraph(f"视频：{analysis.video_path.name}")
    doc.add_paragraph(f"时长：{_fmt_time(analysis.duration)}")

    doc.add_heading("场景", level=2)
    for scene in analysis.scenes:
        doc.add_heading(f"场景 {scene.index + 1}（{_fmt_time(scene.start)} - {_fmt_time(scene.end)}）", level=3)
        if scene.frame_path and Path(scene.frame_path).exists():
            doc.add_picture(str(scene.frame_path), width=Inches(3))
        if scene.ocr_text:
            doc.add_paragraph(f"画面文字：{scene.ocr_text}")

    if analysis.transcript:
        doc.add_heading("字幕/台词", level=2)
        for seg in analysis.transcript:
            doc.add_paragraph(f"[{_fmt_time(seg.start)} - {_fmt_time(seg.end)}] {seg.text}")

    out_path = Path(out_path)
    out_path.parent.mkdir(parents=True, exist_ok=True)
    doc.save(str(out_path))
    return out_path
