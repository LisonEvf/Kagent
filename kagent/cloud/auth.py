"""云端会话令牌：HMAC 签名的机器码 cookie（无第三方 JWT 依赖）。

激活成功后服务端下发 ``kagent_cloud=<payload>.<sig>``：

- payload = base64url(JSON ``{"mc": "KAG-...", "iat": ..., "exp": ...}``)
- sig     = HMAC-SHA256(payload, server_secret) 的 hexdigest

前端之后的 ``/api/v2/*``、``/sse`` 请求会**自动带同源 cookie**（fetch 默认
credentials 与 EventSource 都会带），因此不需要改动所有 API 的调用方式。
机器会话只证明「这台机器码的持有者」，不是密码。
"""

from __future__ import annotations

import base64
import hashlib
import hmac
import json
import time

COOKIE_NAME = "kagent_cloud"
SESSION_TTL_S = 30 * 24 * 3600  # 30 天；桌面每次启动都会重新激活刷新


def _b64e(raw: bytes) -> str:
    return base64.urlsafe_b64encode(raw).rstrip(b"=").decode("ascii")


def _b64d(text: str) -> bytes:
    return base64.urlsafe_b64decode(text + "=" * (-len(text) % 4))


def sign_session(machine_code: str, secret: str, *, ttl_s: int = SESSION_TTL_S) -> str:
    now = int(time.time())
    payload = _b64e(
        json.dumps(
            {"mc": machine_code, "iat": now, "exp": now + int(ttl_s)},
            separators=(",", ":"),
        ).encode("utf-8")
    )
    sig = hmac.new(secret.encode("utf-8"), payload.encode("ascii"), hashlib.sha256).hexdigest()
    return f"{payload}.{sig}"


def verify_session(token: str | None, secret: str) -> str | None:
    """校验会话；通过返回机器码，否则返回 ``None``（过期 / 篡改 / 杂质都不抛）。"""
    if not token or "." not in token:
        return None
    payload, _, sig = token.partition(".")
    expected = hmac.new(secret.encode("utf-8"), payload.encode("ascii"), hashlib.sha256).hexdigest()
    if not hmac.compare_digest(sig, expected):
        return None
    try:
        doc = json.loads(_b64d(payload))
    except (ValueError, json.JSONDecodeError):
        return None
    if not isinstance(doc, dict):
        return None
    mc = str(doc.get("mc") or "")
    if not mc:
        return None
    exp = int(doc.get("exp") or 0)
    if exp and exp < int(time.time()):
        return None
    return mc


def bearer_from_header(authorization: str | None) -> str | None:
    if not authorization:
        return None
    parts = authorization.strip().split(None, 1)
    if len(parts) == 2 and parts[0].lower() == "bearer":
        return parts[1].strip() or None
    return None


__all__ = ["COOKIE_NAME", "SESSION_TTL_S", "bearer_from_header", "sign_session", "verify_session"]
