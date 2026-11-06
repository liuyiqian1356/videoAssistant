"""High-level licensing gate the rest of the app calls into.

Call `check_on_startup()` once when the app launches. It returns a
LicenseState telling the caller whether to proceed, show the activation
dialog, or show a blocking "your license was revoked/expired" message.
Activating from the dialog goes through `activate(card)`.
"""
import base64
import datetime
import json
import time

from . import client, hwid, store

LOCKED_OUT = "locked_out"      # revoked/expired confirmed by server -- block the app
NEEDS_ACTIVATION = "needs_activation"  # never activated on this machine
OK = "ok"                      # good to go (possibly stale/offline, see detail)


class LicenseState:
    def __init__(self, status, detail=""):
        self.status = status
        self.detail = detail


def _now():
    return time.time()


def check_on_startup():
    data = store.load()
    token = data.get("token")
    if not token:
        return LicenseState(NEEDS_ACTIVATION)

    machine_id = hwid.get_machine_id(data)
    matches_token = hwid.token_machine_id(token) == machine_id
    last_verify = data.get("last_verify_at", 0)
    from . import config

    if matches_token and _now() - last_verify < config.MIN_VERIFY_INTERVAL_SECONDS:
        if not data.get("device_fingerprint"):
            hwid.remember_device(data)
            if data.get("device_fingerprint"):
                store.save(data)
        # Checked recently enough; trust the cached local state and skip
        # the network round trip on this launch.
        return LicenseState(OK, detail="cached")

    result = client.verify(machine_id, token) if matches_token else {"status": "invalid"}
    status = result.get("status")

    if status == "ok":
        data["token"] = result.get("token", token)
        data["last_verify_at"] = _now()
        hwid.remember_device(data)
        store.save(data)
        return LicenseState(OK, detail="verified")

    if status in ("revoked", "expired"):
        data["status"] = status
        store.save(data)
        return LicenseState(LOCKED_OUT, detail=status)

    if status == "offline":
        # Couldn't reach the server right now. Don't punish an already-
        # activated user for being offline -- just don't refresh the
        # verify timestamp, so we try again next launch.
        return LicenseState(OK, detail="offline")

    if status == "invalid" and data.get("card"):
        # A repack/reinstall should not put the user back through activation.
        # The server permits the same card to redeem again on its bound
        # machine, so refresh an invalidated local token using the saved card.
        renewed = client.redeem(data["card"], machine_id)
        if renewed.ok:
            data["token"] = renewed.token
            data["last_verify_at"] = _now()
            data["status"] = "ok"
            hwid.remember_device(data)
            store.save(data)
            return LicenseState(OK, detail="renewed")

    # "invalid" or anything unrecognized: local token no longer trusted,
    # fall back to asking the user to re-activate.
    return LicenseState(NEEDS_ACTIVATION, detail=status or "invalid")


def activate(card):
    """Returns (ok: bool, message: str)."""
    machine_id = hwid.get_machine_id()
    outcome = client.redeem(card.strip(), machine_id)
    if not outcome.ok:
        return False, outcome.message
    data = {"card": card.strip().upper(), "token": outcome.token, "last_verify_at": _now(), "status": "ok"}
    hwid.remember_device(data)
    store.save(data)
    return True, outcome.message


def expiry_text():
    """Sidebar text. Reads the expiry claim straight out of the stored
    token payload for DISPLAY ONLY -- the signature is not checked here
    (the client has no secret); the server remains the authority via
    verify()."""
    token = store.load().get("token", "")
    try:
        payload = token.rsplit(".", 1)[0]
        claims = json.loads(base64.urlsafe_b64decode(payload + "=" * (-len(payload) % 4)))
    except (ValueError, IndexError):
        return "卡密：未激活"
    exp = claims.get("e")
    if not exp:
        return "卡密到期时间：永久"
    try:
        when = datetime.datetime.fromisoformat(exp.replace("Z", "+00:00")).astimezone()
    except ValueError:
        return "卡密：状态未知"
    return f"卡密到期时间：{when:%Y-%m-%d %H:%M}"
