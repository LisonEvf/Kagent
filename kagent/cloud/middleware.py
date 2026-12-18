"""云端网关鉴权中间件：机器会话 cookie → ``request.state.cloud_machine`` + ContextVar。"""

from __future__ import annotations

from http.cookies import SimpleCookie
from typing import Any

from starlette.datastructures import Headers
from starlette.responses import JSONResponse

from . import metering
from .auth import COOKIE_NAME, bearer_from_header, verify_session

#: 不需要机器会话的云接口（激活、价格说明、管理端——管理员自己校验 Admin Key）
_OPEN_EXACT = {"/cloud/v1/activate", "/cloud/v1/pricing"}


def needs_machine_auth(path: str) -> bool:
    """哪些路径必须带机器会话。页面骨架 / static assets / health 不需要。"""
    if path.startswith("/api/"):
        return True
    if path == "/sse":
        return True
    if path.startswith("/cloud/v1/"):
        if path in _OPEN_EXACT:
            return False
        if path.startswith("/cloud/v1/admin/"):
            return False
        return True
    return False


def _token_from_scope(scope: dict[str, Any]) -> str | None:
    headers = Headers(scope=scope)
    token = bearer_from_header(headers.get("authorization"))
    if token:
        return token
    raw_cookie = headers.get("cookie")
    if raw_cookie:
        jar = SimpleCookie()
        try:
            jar.load(raw_cookie)
        except Exception:  # noqa: BLE001
            return None
        morsel = jar.get(COOKIE_NAME)
        if morsel is not None and morsel.value:
            return str(morsel.value)
    return None


class CloudAuthMiddleware:
    """纯 ASGI 中间件（不用 BaseHTTPMiddleware，避免 SSE 流式响应被缓冲）。"""

    def __init__(self, app: Any, *, store: Any, secret: str) -> None:
        self.app = app
        self.store = store
        self.secret = secret

    async def __call__(self, scope: dict, receive: Any, send: Any) -> None:
        if scope.get("type") != "http":
            await self.app(scope, receive, send)
            return

        path = scope.get("path", "")
        if not needs_machine_auth(path):
            await self.app(scope, receive, send)
            return

        token = _token_from_scope(scope)
        machine_code = verify_session(token, self.secret) if token else None
        if not machine_code or self.store.get_machine(machine_code) is None:
            resp = JSONResponse(
                status_code=401,
                content={
                    "detail": "未授权：缺少或无效的机器会话，请从 Kagent 桌面端启动"
                },
            )
            await resp(scope, receive, send)
            return

        state = scope.setdefault("state", {})
        state["cloud_machine"] = machine_code
        token_ctx = metering.set_current_machine(machine_code)
        try:
            await self.app(scope, receive, send)
        finally:
            metering.reset_current_machine(token_ctx)


__all__ = ["CloudAuthMiddleware", "needs_machine_auth"]
