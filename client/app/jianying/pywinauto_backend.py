"""Real Windows implementation of backend.UIBackend, using pywinauto's UIA
backend.

**Not runnable or tested on this dev machine (macOS, no pywinauto, no
JianYing)** -- controller.py and workflow.py were instead tested against
a fake backend (see client/tests or ask for one to be added) that doesn't
need Windows. This file is written against pywinauto's documented API but
needs a real pass on a Windows machine with JianYing installed before you
trust it: exact exception types pywinauto raises, timing, and whether
`capture_as_image()` grabs the right window are all things that can only
be confirmed there.
"""
from __future__ import annotations

import io
import sys
import time
from contextlib import redirect_stdout
from pathlib import Path
from typing import Any

from .errors import ControlNotFoundError, LaunchError, WindowNotFoundError

DEFAULT_CONTROL_WAIT = 10.0


def _require_windows() -> None:
    if sys.platform != "win32":
        raise RuntimeError(
            "PywinautoBackend only works on Windows (uses pywinauto/UI Automation). "
            "Use a fake backend implementing backend.UIBackend for testing on other platforms."
        )


class PywinautoBackend:
    def __init__(self):
        _require_windows()
        import pywinauto  # noqa: F401  -- import only reached on win32, see _require_windows

        self._app = None

    def launch(self, exe_path: str):
        from pywinauto import Application

        try:
            self._app = Application(backend="uia").start(exe_path)
        except Exception as e:
            raise LaunchError(f"could not launch {exe_path}: {e}") from e
        # Give the process a moment to get its main window up before the
        # caller's find_window(timeout=...) takes over polling for it.
        time.sleep(2)
        return None

    def find_window(self, title_contains: str, timeout: float):
        from pywinauto import Desktop

        end = time.time() + timeout
        last_err: Exception | None = None
        while time.time() < end:
            try:
                window = Desktop(backend="uia").window(title_re=f".*{title_contains}.*")
                window.wait("exists enabled visible ready", timeout=1)
                return window
            except Exception as e:  # pywinauto raises several distinct exception types here
                last_err = e
                time.sleep(0.5)
        raise WindowNotFoundError(
            f"window matching {title_contains!r} did not appear within {timeout}s: {last_err}"
        )

    def find_control(self, window, selector: dict[str, Any]):
        try:
            control = window.child_window(control_type=selector.get("control_type"), title=selector.get("name"))
            control.wait("exists enabled visible ready", timeout=DEFAULT_CONTROL_WAIT)
            return control
        except Exception as e:
            raise ControlNotFoundError(f"control {selector!r} not found: {e}") from e

    def click(self, control) -> None:
        control.click_input()

    def type_text(self, control, text: str) -> None:
        control.type_keys(text, with_spaces=True)

    def wait_until(self, predicate, timeout: float) -> bool:
        end = time.time() + timeout
        while time.time() < end:
            if predicate():
                return True
            time.sleep(1)
        return False

    def screenshot(self, window, path: Path) -> None:
        img = window.capture_as_image()
        img.save(str(path))

    def dump_tree(self, window) -> str:
        buf = io.StringIO()
        with redirect_stdout(buf):
            window.print_control_identifiers()
        return buf.getvalue()
