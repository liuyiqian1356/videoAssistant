"""Offline model choices, supplemented by account-visible discovery."""
from .model_catalog_data import MODELS, UPDATED_AT,UNAVAILABLE_MODELS
from .providers import model_choices, valid_model_identifier

DEFAULTS = {
    "minimax": {"text": "MiniMax-M3.1-Flash", "vision": "MiniMax-M3.1-Flash", "image": "MiniMax-H3-Image"},
    "deepseek": {"text": "deepseek-flash", "vision":"deepseek-flash"},
    "volcengine": {"text": "doubao-seed-2-1-lite-260915",
                  "vision": "doubao-seed-2-1-lite-260915",
                  "image": "doubao-seedream-5-5-261028"},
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


def merge_choices(provider, kind, discovered, current="", *, base_url="", authoritative=False):
    """An account response replaces offline hints; it never re-adds unavailable IDs."""
    values=list(discovered) if authoritative else (([current] if current else [])+bundled_choices(provider,kind))
    if not authoritative and discovered:values=list(discovered)+values
    return [value for value in dict.fromkeys(values) if value not in UNAVAILABLE_MODELS and valid_model_identifier(provider,value,base_url)]
