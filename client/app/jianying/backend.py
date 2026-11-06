"""The UI-automation backend interface controller.py drives.

Kept as a narrow Protocol (not a concrete pywinauto wrapper) so
controller.py's step-sequencing/error-handling logic can be unit tested
with a fake backend on any OS, and the real Windows implementation
(pywinauto_backend.py) can be swapped in without touching controller.py.
"""
from __future__ import annotations

from pathlib import Path
from typing import Any, Protocol


class WindowHandle(Protocol):
    """Opaque handle to a top-level window. Real type is whatever
    pywinauto.Application.window(...) returns; fakes can use anything."""


class ControlHandle(Protocol):
    """Opaque handle to a control inside a window (button, field, ...)."""


class UIBackend(Protocol):
    def launch(self, exe_path: str) -> WindowHandle:
        """Start the process (or attach to an already-running instance)
        and return its main window handle once it's ready for input."""

    def find_window(self, title_contains: str, timeout: float) -> WindowHandle:
        ...

    def find_control(self, window: WindowHandle, selector: dict[str, Any]) -> ControlHandle:
        """selector is one entry from selectors.json, e.g.
        {"control_type": "Button", "name": "导出"}."""

    def click(self, control: ControlHandle) -> None:
        ...

    def type_text(self, control: ControlHandle, text: str) -> None:
        ...

    def wait_until(self, predicate, timeout: float) -> bool:
        ...

    def screenshot(self, window: WindowHandle, path: Path) -> None:
        ...

    def dump_tree(self, window: WindowHandle) -> str:
        """Human-readable control tree, for diagnostics.py to save
        alongside a screenshot when a step fails."""
