"""Speech-to-text via a local Whisper model (faster-whisper/CTranslate2 --
no API key, no network call, same "local-first" style as the OCR engine).
Lazy-imported so this module (and anything that imports it) still loads
without faster-whisper installed.
"""
from __future__ import annotations

import tempfile
from pathlib import Path

from .ffmpeg_tools import extract_audio_wav
from .models import TranscriptSegment

_model = None
_model_size = None


def _get_model(model_size: str):
    global _model, _model_size
    if _model is None or _model_size != model_size:
        from faster_whisper import WhisperModel

        _model = WhisperModel(model_size, device="cpu", compute_type="int8")
        _model_size = model_size
    return _model


def transcribe(video_path: Path, model_size: str = "small", language: str | None = None) -> list[TranscriptSegment]:
    """model_size: tiny/base/small/medium/large-v3 -- bigger is more
    accurate and slower, and larger to download on first use. "small" is
    a reasonable default; drop to "tiny" or "base" if the onefile
    download size matters more than accuracy."""
    model = _get_model(model_size)
    with tempfile.TemporaryDirectory() as td:
        wav_path = Path(td) / "audio.wav"
        extract_audio_wav(video_path, wav_path)
        segments, _info = model.transcribe(str(wav_path), language=language)
        return [TranscriptSegment(start=s.start, end=s.end, text=s.text.strip()) for s in segments]
