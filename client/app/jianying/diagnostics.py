"""Captures a screenshot + control tree dump whenever a workflow step
fails, so you can figure out *which* selector broke without reproducing
the failure interactively every time. Also useful up front: run
`dump_window_tree` once against a real, running JianYing window to find
the real control names/auto_ids for selectors.json.
"""
from __future__ import annotations

import datetime
from pathlib import Path

from .backend import UIBackend, WindowHandle


def capture_failure(backend: UIBackend, window: WindowHandle, step: str, out_dir: Path) -> Path:
    stamp = datetime.datetime.now().strftime("%Y%m%d-%H%M%S")
    folder = out_dir / f"{stamp}-{step}"
    folder.mkdir(parents=True, exist_ok=True)

    try:
        backend.screenshot(window, folder / "screenshot.png")
    except Exception as e:  # diagnostics must never raise and mask the real error
        (folder / "screenshot_error.txt").write_text(str(e), encoding="utf-8")

    try:
        tree = backend.dump_tree(window)
    except Exception as e:
        tree = f"<failed to dump control tree: {e}>"
    (folder / "control_tree.txt").write_text(tree, encoding="utf-8")

    return folder
