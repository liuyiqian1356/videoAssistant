"""Talks to the license server over HTTPS using only the stdlib (urllib).

Two calls: redeem() for first-time activation, verify() for the
opportunistic background re-check. Network problems never raise to the
caller -- they surface as a friendly message (redeem) or a
{"status": "offline"} sentinel (verify), so offline users who already
activated are never blocked just because they're offline right now.
"""
import json
import socket
import ssl
import urllib.error
import urllib.request

from . import config


class RedeemOutcome:
    def __init__(self, ok, token=None, message=""):
        self.ok = ok
        self.token = token
        self.message = message


def _connection_error(reason):
    """Turn common HTTPS failures into actionable activation messages."""
    if isinstance(reason, ssl.SSLCertVerificationError):
        return "Windows 无法验证服务器证书，请检查系统日期并安装系统更新"
    if isinstance(reason, socket.gaierror):
        return "无法解析服务器地址，请检查 DNS 设置"
    if isinstance(reason, (TimeoutError, socket.timeout)):
        return "连接超时，请检查网络、防火墙或代理设置"
    if isinstance(reason, ConnectionRefusedError):
        return "服务器拒绝连接，请检查网络或防火墙设置"
    detail = str(reason).strip().splitlines()[0] if reason else "网络连接失败"
    return detail[:120]


def _post(path, body, timeout):
    data = json.dumps(body).encode("utf-8")
    req = urllib.request.Request(
        config.SERVER_URL + path,
        data=data,
        headers={"Content-Type": "application/json"},
        method="POST",
    )
    with urllib.request.urlopen(req, timeout=timeout) as resp:
        return json.loads(resp.read().decode("utf-8"))


def redeem(card, machine_id):
    """Returns a RedeemOutcome. ok=False covers both "server said no"
    (bad/used/revoked card) and "couldn't reach the server" -- the message
    is always safe to show the user as-is."""
    try:
        payload = _post(
            "/api/redeem",
            {"card": card, "machine_id": machine_id},
            config.REDEEM_TIMEOUT_SECONDS,
        )
    except urllib.error.HTTPError as e:
        try:
            body = json.loads(e.read().decode("utf-8"))
            return RedeemOutcome(False, message=body.get("message", f"服务器错误（{e.code}）"))
        except (ValueError, UnicodeDecodeError):
            return RedeemOutcome(False, message=f"服务器错误（{e.code}）")
    except urllib.error.URLError as e:
        return RedeemOutcome(
            False,
            message=f"无法连接激活服务器（{config.SERVER_URL}）：{_connection_error(e.reason)}",
        )
    except (TimeoutError, OSError) as e:
        return RedeemOutcome(
            False,
            message=f"无法连接激活服务器（{config.SERVER_URL}）：{_connection_error(e)}",
        )
    except ValueError:
        return RedeemOutcome(False, message="服务器响应异常")

    return RedeemOutcome(payload.get("ok", False), payload.get("token"), payload.get("message", ""))


def verify(machine_id, token):
    """Returns {"status": "ok"|"revoked"|"expired"|"invalid"|"offline", "token"?: str}.

    "offline" is synthesized locally on any network failure -- the server
    never sends it. Callers should treat "offline" as "assume the last
    known local state is still good", not as a hard failure.
    """
    try:
        payload = _post(
            "/api/verify",
            {"machine_id": machine_id, "token": token},
            config.VERIFY_TIMEOUT_SECONDS,
        )
    except (urllib.error.URLError, TimeoutError, OSError, ValueError):
        return {"status": "offline"}
    return payload
