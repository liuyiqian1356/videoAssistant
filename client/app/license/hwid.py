"""Stable, hashed machine identifiers for activation."""
import base64
import hashlib
import json
import platform
import re
import subprocess
import uuid

from ..process_utils import hidden_process_options

# Any fixed string works; it just needs to stay constant across releases
# so the same machine keeps producing the same id. Change it and every
# existing activation effectively re-binds to a "new" machine, so don't.
_SALT = b"change-me-app-hwid-v1"


def _read_windows_machine_guid():
    try:
        import winreg  # type: ignore
    except ImportError:
        return None
    try:
        with winreg.OpenKey(
            winreg.HKEY_LOCAL_MACHINE,
            r"SOFTWARE\Microsoft\Cryptography",
            0,
            winreg.KEY_READ | getattr(winreg, "KEY_WOW64_64KEY", 0),
        ) as key:
            value, _ = winreg.QueryValueEx(key, "MachineGuid")
            return value.strip()
    except OSError:
        return None


def _command_output(*args):
    try:
        return subprocess.check_output(args, text=True, stderr=subprocess.DEVNULL, timeout=3,
                                       **hidden_process_options())
    except (OSError, subprocess.SubprocessError):
        return ""


def _machine_id(raw, system):
    return hashlib.sha256(_SALT + f"{raw}|{system}".encode("utf-8")).hexdigest()[:32]


def _mac_platform_id():
    output = _command_output("/usr/sbin/ioreg", "-rd1", "-c", "IOPlatformExpertDevice")
    match = re.search(r'"IOPlatformUUID"\s*=\s*"([0-9a-fA-F-]+)"', output)
    if match:
        try:
            identifier = uuid.UUID(match.group(1))
            if identifier.int:
                return _machine_id(f"platform:{identifier}", "Darwin")
        except ValueError:
            pass
    return None


def token_machine_id(token):
    """Read the machine claim for local matching. The server verifies its signature."""
    try:
        payload, _ = token.rsplit(".", 1)
        claims = json.loads(base64.urlsafe_b64decode(payload + "=" * (-len(payload) % 4)))
        machine = claims.get("m") if isinstance(claims, dict) else None
    except (ValueError, TypeError, AttributeError):
        return None
    return machine if isinstance(machine, str) and re.fullmatch(r"[a-f0-9]{32}", machine) else None


def _matches_local_mac(machine_id):
    output = _command_output("/sbin/ifconfig", "-a")
    addresses = re.findall(r"\bether ((?:[0-9a-f]{2}:){5}[0-9a-f]{2})", output, re.I)
    return any(_machine_id("mac:" + address.replace(":", "").lower(), "Darwin") == machine_id
               for address in addresses)


def get_machine_id(data=None):
    system = platform.system()
    if system == "Windows":
        guid = _read_windows_machine_guid()
        if guid:
            return _machine_id(f"guid:{guid}", system)
    elif system == "Darwin":
        device = _mac_platform_id()
        if device:
            if data is None:
                from . import store
                data = store.load()
            old_id = token_machine_id(data.get("token", ""))
            # Only reuse a legacy ID when it can be tied to this Mac.
            if old_id and old_id != device:
                if data.get("device_fingerprint") == device or _matches_local_mac(old_id):
                    return old_id
            return device
    return _machine_id(f"mac:{uuid.getnode():012x}", system)


def remember_device(data):
    if platform.system() == "Darwin":
        fingerprint = _mac_platform_id()
        if fingerprint:
            data["device_fingerprint"] = fingerprint
