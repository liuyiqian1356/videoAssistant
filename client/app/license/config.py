"""License server configuration.

Override via environment variable for testing/staging without rebuilding
the exe. The default matches the production URL used by both build scripts.
"""
import os
import sys
from pathlib import Path

DEFAULT_SERVER_URL = "https://120.27.187.66"


def _bundled_server_url():
    """A build can ship a one-line server_url.txt (see build_mac.sh,
    LICENSE_SERVER_URL=...) so a double-clicked app knows where to
    activate without needing an environment variable."""
    base = Path(getattr(sys, "_MEIPASS", Path(__file__).resolve().parent.parent.parent))
    try:
        return (base / "server_url.txt").read_text(encoding="utf-8").strip()
    except OSError:
        return ""


# Precedence: env var (testing/staging) > bundled server_url.txt > default.
SERVER_URL = (
    os.environ.get("APP_LICENSE_SERVER_URL") or _bundled_server_url() or DEFAULT_SERVER_URL
).rstrip("/")

REDEEM_TIMEOUT_SECONDS = 10
VERIFY_TIMEOUT_SECONDS = 5

# How often the client is allowed to bother the server for a background
# verify, in seconds. Keeps verify() cheap to call liberally (e.g. on every
# app start) without hammering the server.
MIN_VERIFY_INTERVAL_SECONDS = 6 * 60 * 60
