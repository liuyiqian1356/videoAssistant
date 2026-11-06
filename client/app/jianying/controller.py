"""High-level JianYing actions, built out of backend.UIBackend primitives
plus selectors.json. Each method is one workflow step: catches whatever
the backend raises, saves a diagnostics snapshot, and re-raises as
errors.WorkflowStepError so the caller always gets a consistent, named
failure instead of a raw pywinauto exception.
"""
from __future__ import annotations

from pathlib import Path

from . import diagnostics
from .backend import UIBackend, WindowHandle
from .errors import JianYingError, WorkflowStepError

DEFAULT_LAUNCH_TIMEOUT = 30.0
DEFAULT_CONTROL_TIMEOUT = 10.0


class JianYingController:
    def __init__(self, backend: UIBackend, selectors: dict, diagnostics_dir: Path):
        self.backend = backend
        self.selectors = selectors
        self.diagnostics_dir = diagnostics_dir
        self.window: WindowHandle | None = None

    def _run_step(self, step: str, fn):
        try:
            return fn()
        except JianYingError as e:
            if self.window is not None:
                diagnostics.capture_failure(self.backend, self.window, step, self.diagnostics_dir)
            raise WorkflowStepError(step, e) from e

    def open(self, exe_path: str) -> None:
        def do():
            self.window = self.backend.launch(exe_path)
            if self.window is None:
                self.window = self.backend.find_window(
                    self.selectors["main_window_title"], DEFAULT_LAUNCH_TIMEOUT
                )

        self._run_step("open", do)

    def new_project(self) -> None:
        def do():
            control = self.backend.find_control(self.window, self.selectors["new_project_button"])
            self.backend.click(control)

        self._run_step("new_project", do)

    def import_media(self, paths: list[Path]) -> None:
        def do():
            control = self.backend.find_control(self.window, self.selectors["import_media_button"])
            self.backend.click(control)
            # TODO once selectors.json has real values: the actual import
            # flow goes through a native file-picker dialog, not a text
            # field -- this needs its own backend method once that dialog's
            # control structure has been captured from a real machine.
            for p in paths:
                self.backend.type_text(control, str(p))

        self._run_step("import_media", do)

    def export(self, output_path: Path) -> None:
        def do():
            control = self.backend.find_control(self.window, self.selectors["export_button"])
            self.backend.click(control)
            confirm = self.backend.find_control(self.window, self.selectors["export_confirm_button"])
            self.backend.click(confirm)
            appeared = self.backend.wait_until(lambda: output_path.exists(), timeout=600.0)
            if not appeared:
                raise JianYingError(f"export timed out waiting for {output_path} to appear")

        self._run_step("export", do)
