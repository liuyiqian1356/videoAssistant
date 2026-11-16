"""Read-only inventory of video series under a source directory."""
from __future__ import annotations

import dataclasses
import re
from pathlib import Path

VIDEO_EXTS = {".mp4", ".mov", ".mkv", ".avi", ".webm"}
POSTER_EXTS = {".jpg", ".jpeg", ".jgp", ".jfif", ".png", ".webp", ".bmp"}


def _natural_key(path: Path):
    return [int(part) if part.isdigit() else part.casefold()
            for part in re.split(r"(\d+)", path.name)]


@dataclasses.dataclass(frozen=True)
class Series:
    name: str
    folder: Path
    videos: tuple[Path, ...]
    intro: Path | None
    poster: Path | None

    def to_dict(self) -> dict:
        return {
            "name": self.name, "folder": str(self.folder),
            "video_count": len(self.videos),
            "videos": [str(path) for path in self.videos],
            "intro": str(self.intro) if self.intro else None,
            "poster": str(self.poster) if self.poster else None,
        }


def scan(root: Path) -> list[Series]:
    root = Path(root)
    if not root.is_dir():
        raise ValueError(f"不是有效目录：{root}")
    folders = [root, *(p for p in root.iterdir() if p.is_dir() and not p.name.startswith("."))]
    result = []
    for folder in sorted(folders, key=_natural_key):
        files = [p for p in folder.iterdir() if p.is_file() and not p.name.startswith(".")]
        videos = tuple(sorted((p for p in files if p.suffix.lower() in VIDEO_EXTS), key=_natural_key))
        if not videos:
            continue
        intros = sorted((p for p in files if p.suffix.lower() == ".txt"), key=_natural_key)
        posters = sorted((p for p in files if p.suffix.lower() in POSTER_EXTS), key=_natural_key)
        result.append(Series(folder.name, folder, videos,
                             intros[0] if intros else None,
                             posters[0] if posters else None))
    return result
