"""Named UI selectors, loaded from JSON rather than hardcoded in
controller.py -- JianYing's UI control names/structure can change between
versions, and this way a UI update only means editing a data file, not
redeploying code. See selectors.template.json for the schema and
diagnostics.py for how to capture real values from a running JianYing.
"""
from __future__ import annotations

import json
from pathlib import Path
from typing import Any

REQUIRED_KEYS = {
    "main_window_title",
    "new_project_button",
    "import_media_button",
    "export_button",
    "export_confirm_button",
}


class SelectorConfigError(Exception):
    pass


def load(path: Path) -> dict[str, Any]:
    try:
        with open(path, "r", encoding="utf-8") as f:
            data = json.load(f)
    except FileNotFoundError:
        raise SelectorConfigError(
            f"selector config not found at {path} -- copy selectors.template.json, "
            "fill in real values captured from a running JianYing (see diagnostics.py), "
            "and point to it."
        )
    except json.JSONDecodeError as e:
        raise SelectorConfigError(f"selector config at {path} is not valid JSON: {e}")

    missing = REQUIRED_KEYS - data.keys()
    if missing:
        raise SelectorConfigError(f"selector config at {path} is missing keys: {sorted(missing)}")
    return data
