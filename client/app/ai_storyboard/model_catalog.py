"""Offline model choices, supplemented by account-visible discovery."""
from .model_catalog_data import MODELS, UPDATED_AT
from .providers import model_choices, valid_model_identifier

DEFAULTS = {
    "minimax": {"text": "MiniMax-M3.1-Flash", "vision": "MiniMax-M3.1-Flash", "image": "MiniMax-H3-Image"},
    "deepseek": {"text": "deepseek-flash"},
    "volcengine": {"text": "doubao-seed-2-1-lite-260915",
                  "vision": "doubao-seed-2-1-lite-260915",
                  "image": "doubao-seedream-5-0-flash-260915"},
    "openai": {"text": "gpt-6-luna", "vision": "gpt-6-luna", "image": "gpt-image-2.6-flare"},
}


def bundled_choices(provider, kind):
    choices = model_choices(MODELS.get(provider, []), kind)
    preferred = DEFAULTS.get(provider, {}).get(kind)
    if preferred in choices:
        choices.remove(preferred)
        choices.insert(0, preferred)
    return choices


def all_choices(provider):
    return sorted({item["id"] for item in MODELS.get(provider, [])})


def merge_choices(provider, kind, discovered, current="", *, base_url=""):
    """Retain offline and custom selections even if discovery returns no models."""
    values = ([current] if current else []) + list(discovered) + bundled_choices(provider, kind)
    return [value for value in dict.fromkeys(values) if valid_model_identifier(provider, value, base_url)]
