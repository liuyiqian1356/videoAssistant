"""Local-only storage for AI provider settings (provider, model, API key).

Same pattern as app.license.store: a JSON file under the user's config
dir, nothing sent anywhere except the one provider API call that uses it.
"""
import json
import os
import pathlib


def _path():
    if os.name == "nt":
        base = os.environ.get("APPDATA") or str(pathlib.Path.home())
    else:
        base = os.environ.get("XDG_CONFIG_HOME") or str(pathlib.Path.home() / ".config")
    return pathlib.Path(base) / "AppNamePlaceholder" / "ai_config.json"


def load() -> dict:
    """Returns {"provider": "volcengine"|"deepseek", "model": str, "api_key": str,
    "image_model": str} or {} if never configured."""
    try:
        with open(_path(), "r", encoding="utf-8") as f:
            return json.load(f)
    except (FileNotFoundError, json.JSONDecodeError):
        return {}


def save(data: dict) -> None:
    p = _path()
    p.parent.mkdir(parents=True, exist_ok=True)
    tmp = p.with_suffix(".tmp")
    with open(tmp, "w", encoding="utf-8") as f:
        json.dump(data, f, ensure_ascii=False, indent=2)
    tmp.chmod(0o600)
    tmp.replace(p)
