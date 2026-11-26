"""Speech-to-text via a local Whisper model (faster-whisper/CTranslate2 --
no API key, no network call, same "local-first" style as the OCR engine).
Lazy-imported so this module (and anything that imports it) still loads
without faster-whisper installed.
"""
from __future__ import annotations

import tempfile
import os
import sys
import threading
from pathlib import Path

from .ffmpeg_tools import extract_audio_wav
from .models import TranscriptSegment

_lock = threading.Lock()
_model = None
_model_size = None


def _get_model(model_size: str):
    global _model, _model_size
    if _model is None or _model_size != model_size:
        from faster_whisper import WhisperModel

        local = local_model(model_size)
        _model = WhisperModel(str(local) if local else model_size, device="cpu", compute_type="int8",
                              local_files_only=bool(local))
        _model_size = model_size
    return _model


def local_model(size):
    """Only accept complete CTranslate2 resources; never use target-app resources."""
    roots = [Path(__file__).resolve().parents[1] / 'assets/models']
    if getattr(sys, 'frozen', False):
        roots.insert(0, Path(sys.executable).parent / 'models')
    if os.environ.get('VIDEOASSISTANT_MODEL_DIR'):
        roots.insert(0, Path(os.environ['VIDEOASSISTANT_MODEL_DIR']).expanduser())
    for root in roots:
        folder = root / ('whisper-' + size)
        if all((folder / name).is_file() for name in ('model.bin', 'config.json', 'tokenizer.json')) and any(
                (folder / name).is_file() for name in ('vocabulary.txt', 'vocabulary.json')):
            return folder
    return None


def transcribe(video_path: Path, model_size: str = "small", language: str | None = None,
               on_progress=None) -> list[TranscriptSegment]:
    report = on_progress or (lambda message: None)
    local = local_model(model_size)
    report(f"Whisper {model_size}：" + ("使用本地模型" if local else "使用模型缓存，首次使用需下载"))
    # Whisper model and its lazy segment generator must share the same lock.
    # Batch tasks otherwise load several large models or mutate one concurrently.
    with _lock:
        model = _get_model(model_size)
        with tempfile.TemporaryDirectory() as td:
            wav_path = Path(td) / "audio.wav"
            extract_audio_wav(video_path, wav_path)
            segments, _info = model.transcribe(str(wav_path), language=language, vad_filter=True)
            result = [TranscriptSegment(start=s.start, end=s.end, text=s.text.strip())
                      for s in segments if s.text.strip()]
    report(f"Whisper 转写已完成：{len(result)} 条台词")
    return result
