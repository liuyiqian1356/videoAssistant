"""A UIBackend that needs no Windows/pywinauto/JianYing, for exercising
controller.py's and workflow.py's step-sequencing and error-handling on
any OS. Not a stand-in for real UI automation -- it proves the plumbing
works, not that the real selectors do.
"""
from __future__ import annotations

from pathlib import Path

from app.jianying.errors import ControlNotFoundError, WindowNotFoundError

WINDOW = "FAKE_WINDOW"


class FakeBackend:
    def __init__(self, fail_on: set[str] | None = None):
        """fail_on: names of controls/windows that should raise, to
        exercise the failure path (e.g. {"export_button"})."""
        self.fail_on = fail_on or set()
        self.calls: list[tuple] = []

    def launch(self, exe_path: str):
        self.calls.append(("launch", exe_path))
        return WINDOW

    def find_window(self, title_contains: str, timeout: float):
        self.calls.append(("find_window", title_contains))
        if title_contains in self.fail_on:
            raise WindowNotFoundError(f"fake: window {title_contains!r} never appeared")
        return WINDOW

    def find_control(self, window, selector: dict):
        name = selector.get("name")
        self.calls.append(("find_control", name))
        if name in self.fail_on:
            raise ControlNotFoundError(f"fake: control {name!r} not found")
        return f"CONTROL[{name}]"

    def click(self, control) -> None:
        self.calls.append(("click", control))

    def type_text(self, control, text: str) -> None:
        self.calls.append(("type_text", control, text))

    def wait_until(self, predicate, timeout: float) -> bool:
        self.calls.append(("wait_until", timeout))
        return predicate()

    def screenshot(self, window, path: Path) -> None:
        self.calls.append(("screenshot", path))
        path.write_text("fake screenshot", encoding="utf-8")

    def dump_tree(self, window) -> str:
        self.calls.append(("dump_tree",))
        return "fake control tree"
