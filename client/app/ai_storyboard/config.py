"""Local-only storage for AI provider settings (provider, model, API key).

Same pattern as app.license.store: a JSON file under the user's config
dir, nothing sent anywhere except the one provider API call that uses it.
"""
import json
import os
import pathlib

RUNTIME_DEFAULTS = dict(timeout=120, attempts=3, image_timeout=300,
                        download_timeout=300, vision_timeout=180)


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
            data = json.load(f)
            return data if isinstance(data, dict) else {}
    except (OSError, json.JSONDecodeError):
        return {}


def save(data: dict) -> None:
    p = _path()
    p.parent.mkdir(parents=True, exist_ok=True)
    import tempfile
    with tempfile.NamedTemporaryFile(mode="w", encoding="utf-8", dir=p.parent, delete=False) as f:
        tmp = pathlib.Path(f.name)
        try:
            json.dump(data, f, ensure_ascii=False, indent=2)
        except Exception:
            tmp.unlink(missing_ok=True)
            raise
    try:
        tmp.chmod(0o600)
        tmp.replace(p)
    finally:
        tmp.unlink(missing_ok=True)


def settings(data=None):
    """Normalize v1 flat settings without discarding credentials for other providers."""
    import copy
    from .providers import PROVIDER_BASE_URLS

    data = load() if data is None else data
    result = copy.deepcopy(data)
    profiles = result.setdefault("providers", {})
    for provider, base in PROVIDER_BASE_URLS.items():
        profile = profiles.setdefault(provider, {})
        defaults = dict(api_key="", model="", vision_model="", image_model="", base_url=base,
                        protocol="responses" if provider == "openai" else "chat",
                        disable_thinking=provider == "volcengine",
                        poster_response_model="")
        for key, value in defaults.items():
            profile.setdefault(key, value)
        profile.update(RUNTIME_DEFAULTS)
    if data.get("schema_version") != 2:
        provider = data.get("provider", "deepseek")
        if provider not in profiles:
            provider = "deepseek"
        profiles[provider].update(api_key=data.get("api_key", ""), model=data.get("model", ""))
        image_provider = data.get("image_provider", "volcengine")
        if image_provider not in ("volcengine", "openai"):
            image_provider = "volcengine"
        image_key = data.get("image_api_key", data.get("api_key", "") if provider == "volcengine" else "")
        profiles[image_provider].update(image_model=data.get("image_model", ""), image_api_key=image_key)
        result["text_provider"] = provider
        result["image_provider"] = image_provider
        result["vision_provider"] = "volcengine"
    result["vision_concurrency"] = 3
    result["schema_version"] = 2
    return result
