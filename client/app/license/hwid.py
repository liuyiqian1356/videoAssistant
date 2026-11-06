"""Stable per-machine identifier.

Primary source on Windows is the registry MachineGuid
(HKLM\\SOFTWARE\\Microsoft\\Cryptography), which Windows sets at install
time and only changes on an OS reinstall -- it survives reboots, user
account changes, and software reinstalls, which is exactly the stability
we want for "one license per machine". Falls back to the MAC-derived node
id (uuid.getnode()) on non-Windows or if the registry read fails.

The raw value is salted and hashed so the server never sees (and the
license token never carries) the real MachineGuid or MAC address -- just
an opaque, stable-per-machine fingerprint.
"""
import hashlib
import platform
import uuid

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


def _raw_fingerprint():
    guid = _read_windows_machine_guid()
    if guid:
        return f"guid:{guid}"
    return f"mac:{uuid.getnode():012x}"


def get_machine_id():
    """Return a 32-hex-char machine id, stable across runs on the same
    machine, and matching the server's ^[a-f0-9]{16,64}$ validation."""
    raw = _raw_fingerprint().encode("utf-8") + b"|" + platform.system().encode("utf-8")
    digest = hashlib.sha256(_SALT + raw).hexdigest()
    return digest[:32]
