"""Persist per-mode video settings in the user's local config directory."""
from __future__ import annotations

import dataclasses
import json
import os
from pathlib import Path

from .processor import VIDEO_MODES, VideoSettings


def _path() -> Path:
    if os.name == "nt":
        base = Path(os.environ.get("APPDATA") or Path.home())
    else:
        base = Path(os.environ.get("XDG_CONFIG_HOME") or Path.home() / ".config")
    return base / "AppNamePlaceholder" / "video_settings.json"


def load() -> dict[str, VideoSettings]:
    try:
        data = json.loads(_path().read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return {}
    result = {}
    if not isinstance(data, dict):
        return result
    for mode, values in data.items():
        if mode not in VIDEO_MODES or not isinstance(values, dict):
            continue
        try:
            settings = VideoSettings(**values)
            settings.validate()
        except (TypeError, ValueError):
            continue
        result[mode] = settings
    return result


def save(settings: dict[str, VideoSettings]) -> None:
    path = _path()
    path.parent.mkdir(parents=True, exist_ok=True)
    temporary = path.with_suffix(".tmp")
    data = {mode: dataclasses.asdict(value) for mode, value in settings.items() if mode in VIDEO_MODES}
    try:
        temporary.write_text(json.dumps(data, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
        temporary.replace(path)
    finally:
        temporary.unlink(missing_ok=True)
