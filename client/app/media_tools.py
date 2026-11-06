"""Locate packaged FFmpeg tools or the system installation."""
from __future__ import annotations

import shutil
import sys
from pathlib import Path


def executable(name: str) -> str:
    if sys.platform == "win32":
        filename = name if name.lower().endswith(".exe") else f"{name}.exe"
        bases = []
        if getattr(sys, "_MEIPASS", None):
            bases.append(Path(sys._MEIPASS) / "ffmpeg")
        bases.append(Path(__file__).resolve().parents[1] / "vendor" / "ffmpeg" / "bin")
        for base in bases:
            candidate = base / filename
            if candidate.is_file():
                return str(candidate)

    found = shutil.which(name)
    if found:
        return found
    for directory in ("/opt/homebrew/bin", "/usr/local/bin", "/usr/bin"):
        candidate = Path(directory) / name
        if candidate.is_file():
            return str(candidate)
    raise FileNotFoundError(f"没有找到 {name}；请安装 FFmpeg")
