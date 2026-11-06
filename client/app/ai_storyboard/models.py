"""Data shapes used by the storyboard generator."""
from __future__ import annotations

import dataclasses


@dataclasses.dataclass
class Scene:
    index: int
    narration: str
    visual_prompt: str
    image_path: str | None = None


@dataclasses.dataclass
class Storyboard:
    title: str
    scenes: list[Scene]
