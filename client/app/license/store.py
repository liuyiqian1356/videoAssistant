"""Persistent activation state, stored outside the install directory.

The location is independent of the executable path and version so Windows
updates keep the existing token. Older ``AppNamePlaceholder`` locations are
checked and migrated on first launch after this change.
"""
import json
import os
import pathlib


_PRODUCT_DIR = "VideoAssistant"
_LEGACY_DIR = "AppNamePlaceholder"
_REGISTRY_KEY = r"Software\VideoAssistant"


def _state_dir():
    if os.name == "nt":
        # LOCALAPPDATA is the normal per-user location and remains stable when
        # the executable is replaced or moved. APPDATA/home were used by older
        # builds and are covered by _legacy_state_paths().
        base = os.environ.get("LOCALAPPDATA") or os.environ.get("APPDATA")
        if not base:
            base = str(pathlib.Path.home() / "AppData" / "Local")
    else:
        base = os.environ.get("XDG_CONFIG_HOME") or str(pathlib.Path.home() / ".config")
    return pathlib.Path(base) / _PRODUCT_DIR


def _state_path():
    return _state_dir() / "license.json"


def _legacy_state_paths():
    """Return prior per-user paths in deterministic preference order."""
    if os.name == "nt":
        bases = [os.environ.get("APPDATA"), os.environ.get("LOCALAPPDATA")]
        # The old code fell back to the home directory when APPDATA was not
        # present (for example, when launched from a stripped-down environment).
        bases.append(str(pathlib.Path.home()))
    else:
        bases = [os.environ.get("XDG_CONFIG_HOME"), str(pathlib.Path.home() / ".config")]

    paths = []
    for base in bases:
        if not base:
            continue
        for dirname in (_PRODUCT_DIR, _LEGACY_DIR):
            candidate = pathlib.Path(base) / dirname / "license.json"
            if candidate != _state_path() and candidate not in paths:
                paths.append(candidate)
    return paths


def _registry_load():
    if os.name != "nt":
        return None
    try:
        import winreg

        with winreg.OpenKey(winreg.HKEY_CURRENT_USER, _REGISTRY_KEY) as key:
            raw, _ = winreg.QueryValueEx(key, "LicenseJSON")
        data = json.loads(raw)
        return data if isinstance(data, dict) and data.get("token") else None
    except (ImportError, OSError, ValueError, TypeError):
        return None


def _registry_save(data):
    if os.name != "nt":
        return
    try:
        import winreg

        with winreg.CreateKeyEx(winreg.HKEY_CURRENT_USER, _REGISTRY_KEY, 0, winreg.KEY_SET_VALUE) as key:
            winreg.SetValueEx(key, "LicenseJSON", 0, winreg.REG_SZ,
                              json.dumps(data, ensure_ascii=False))
    except (ImportError, OSError):
        # The JSON file remains the primary store; registry backup is best effort.
        pass


def _read_json(path):
    try:
        with open(path, "r", encoding="utf-8") as f:
            data = json.load(f)
        return data if isinstance(data, dict) else None
    except (FileNotFoundError, json.JSONDecodeError, OSError):
        return None


def load():
    """Load the signed token, recovering/migrating older per-user copies."""
    data = _read_json(_state_path())
    if data and data.get("token"):
        return data

    # Windows keeps a second copy outside the install folder. This survives
    # replacement or removal of the portable EXE and most reinstall flows.
    backup = _registry_load()
    if backup:
        try:
            save(backup)
        except OSError:
            pass
        return backup

    for old_path in _legacy_state_paths():
        old_data = _read_json(old_path)
        if old_data and old_data.get("token"):
            # Keep the signed token and cached card exactly during migration.
            try:
                save(old_data)
            except OSError:
                pass
            return old_data
    return data or {}


def save(data):
    directory = _state_dir()
    directory.mkdir(parents=True, exist_ok=True)
    path = _state_path()
    tmp = path.with_suffix(".tmp")
    with open(tmp, "w", encoding="utf-8") as f:
        json.dump(data, f, ensure_ascii=False, indent=2)
    tmp.replace(path)
    _registry_save(data)


def clear():
    for path in [_state_path(), *_legacy_state_paths()]:
        try:
            path.unlink()
        except FileNotFoundError:
            pass
    if os.name == "nt":
        try:
            import winreg

            with winreg.OpenKey(winreg.HKEY_CURRENT_USER, _REGISTRY_KEY, 0,
                                winreg.KEY_SET_VALUE) as key:
                winreg.DeleteValue(key, "LicenseJSON")
        except (ImportError, OSError):
            pass
