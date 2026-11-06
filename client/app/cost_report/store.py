"""Local-only storage for cost entries. Same JSON-file-under-config-dir
pattern as app.license.store and app.ai_storyboard.config.
"""
import json
import os
import pathlib


def _path():
    if os.name == "nt":
        base = os.environ.get("APPDATA") or str(pathlib.Path.home())
    else:
        base = os.environ.get("XDG_CONFIG_HOME") or str(pathlib.Path.home() / ".config")
    return pathlib.Path(base) / "AppNamePlaceholder" / "cost_entries.json"


def load_all() -> list:
    try:
        with open(_path(), "r", encoding="utf-8") as f:
            return json.load(f)
    except (FileNotFoundError, json.JSONDecodeError):
        return []


def save_all(entries: list) -> None:
    p = _path()
    p.parent.mkdir(parents=True, exist_ok=True)
    tmp = p.with_suffix(".tmp")
    with open(tmp, "w", encoding="utf-8") as f:
        json.dump(entries, f, ensure_ascii=False, indent=2)
    tmp.replace(p)
