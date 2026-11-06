from __future__ import annotations

import dataclasses
from pathlib import Path


@dataclasses.dataclass
class ProjectSpec:
    title: str
    media_paths: list[Path]
    output_path: Path
    subtitle_path: Path | None = None

    def validate(self) -> None:
        if not self.title.strip():
            raise ValueError("title is empty")
        if not self.media_paths:
            raise ValueError("media_paths is empty")
        missing = [p for p in self.media_paths if not p.exists()]
        if missing:
            raise ValueError(f"media file(s) not found: {missing}")
        if self.subtitle_path is not None and not self.subtitle_path.exists():
            raise ValueError(f"subtitle file not found: {self.subtitle_path}")


@dataclasses.dataclass
class StepResult:
    step: str
    ok: bool
    message: str = ""


@dataclasses.dataclass
class WorkflowResult:
    ok: bool
    steps: list[StepResult]
    output_path: Path | None = None

    @property
    def failed_step(self) -> StepResult | None:
        for s in self.steps:
            if not s.ok:
                return s
        return None
