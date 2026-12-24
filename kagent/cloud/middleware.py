"""云端网关鉴权中间件：机器会话 cookie → ``request.state.cloud_machine`` + ContextVar。"""

from __future__ import annotations

from http.cookies import SimpleCookie
from typing import Any

from starlette.datastructures import Headers
from starlette.responses import JSONResponse

from . import metering
from . import metrics as cloud_metrics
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
        m = cloud_metrics.get_metrics()
        try:
            if m.note_machine(machine_code):
                self.store.touch_machine(machine_code)
        except Exception as exc:  # noqa: BLE001 - 刷新 last_seen 失败不影响请求
            from kagent.runtime import faults as _faults

            _faults.record("silent.cloud.middleware.touch_machine", exc, kind="degraded")
        # 精简云网关不再托管个人 SSE；旧 LLMClient 的 /api/stream 是普通转发，不算长连接。
        is_sse = path == "/api/v2/stream" or path == "/sse"
        if is_sse:
            m.sse_open(machine_code)
        token_ctx = metering.set_current_machine(machine_code)
        try:
            await self.app(scope, receive, send)
        finally:
            if is_sse:
                m.sse_close(machine_code)
            metering.reset_current_machine(token_ctx)


class MetricsMiddleware:
    """纯 ASGI 计数：在途 HTTP、分类、状态、时延、近期请求。

    放在 ``CloudAuthMiddleware`` 外面（install_cloud 里后加），因此 401 也会
    计入请求总数；机器码从 scope['state'] 取（鉴权成功后由 CloudAuthMiddleware 写入）。
    """

    def __init__(self, app: Any) -> None:
        self.app = app

    async def __call__(self, scope: dict, receive: Any, send: Any) -> None:
        if scope.get("type") != "http":
            await self.app(scope, receive, send)
            return

        method = str(scope.get("method") or "GET")
        path = str(scope.get("path") or "/")
        m = cloud_metrics.get_metrics()
        lease = m.http_start(path)
        status = 500

        async def send_wrapper(message: dict) -> None:
            nonlocal status
            if message.get("type") == "http.response.start":
                status = int(message.get("status") or 0)
            await send(message)

        try:
            await self.app(scope, receive, send_wrapper)
        finally:
            state = scope.get("state") or {}
            m.http_end(
                lease,
                method=method,
                path=path,
                status=status,
                machine_code=state.get("cloud_machine"),
            )


__all__ = ["CloudAuthMiddleware", "MetricsMiddleware", "needs_machine_auth"]
