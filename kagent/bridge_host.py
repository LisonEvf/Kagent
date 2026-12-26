"""WebView bridge 宿主：JSON-RPC 2.0（同进程，无本地监听端口）。

职责边界：
- 前端只调用 ``kagent_rpc({jsonrpc, id, method, params})``；
- 已抽出的高频 operation 直接走 :class:`OperationRegistry` → AppServices；
- 尚未迁出的旧端点走 ``route.call``：在本进程内用 ASGI 调同一个 FastAPI app，
  不经过 socket，作为迁移期的过渡层（后续逐个换成正式 AppService）；
- 实时事件由 ``stream.poll`` 从 ``stream_events`` 生成器拉取，前端每 250ms 轮询。
"""

from __future__ import annotations

import asyncio
import json
import logging
import threading
from collections import deque
from concurrent.futures import CancelledError as FutureCancelledError
from typing import Any
from urllib.parse import urlencode

import httpx
from pydantic import ValidationError

from kagent.application.errors import AppError
from kagent.application.registry import OperationRegistry
from kagent.application.services import AppServices

LOGGER = logging.getLogger("kagent.bridge")
_ALLOWED_ROUTE_PREFIXES = ("/api/", "/health", "/status", "/cloud/")


def _detail_message(payload: Any, fallback: str) -> str:
    if isinstance(payload, dict):
        detail = payload.get("detail")
        if isinstance(detail, str):
            return detail
        if detail is not None:
            try:
                return json.dumps(detail, ensure_ascii=False)
            except (TypeError, ValueError):
                return str(detail)
    return fallback


class BridgeHost:
    def __init__(
        self,
        app: Any,
        *,
        services: AppServices | None = None,
        start_runtime: bool = True,
        max_events: int = 1000,
    ) -> None:
        self.app = app
        if services is None:
            # AppServices 的 edition/local_llm/cloud_account 必须与 FastAPI 的
            # /api/v2/app/mode 同源；否则 cloud 桌面经 IPC 调 app.get_mode 会
            # 读回 local，前端的 syncAppMode() 会把 cloud 会话标记清掉。
            mode = getattr(getattr(app, "state", None), "app_mode", None) or {}
            services = AppServices(**mode)
        self.services = services
        self.registry = OperationRegistry(self.services)
        self._start_runtime = bool(start_runtime)
        self._events: deque[dict] = deque(maxlen=max(10, int(max_events)))
        self._seq = 0
        self._pump_task: asyncio.Task | None = None
        self._lifespan = None
        self._client: httpx.AsyncClient | None = None
        self._loop: asyncio.AbstractEventLoop | None = None
        self._thread: threading.Thread | None = None
        self._start_lock = threading.Lock()
        self._start_error: BaseException | None = None
        self._closed = False

    # ------------------------------------------------------------ 生命周期
    def start(self, timeout: float = 30.0) -> None:
        with self._start_lock:
            if self._thread is not None and self._thread.is_alive():
                return
            if self._closed:
                raise AppError("bridge_closed", "bridge host 已关闭", status=503)
            ready = threading.Event()
            self._start_error = None
            self._thread = threading.Thread(
                target=self._run_loop, args=(ready,), name="kagent-bridge", daemon=True
            )
            self._thread.start()
        if not ready.wait(timeout):
            raise AppError("bridge_start_timeout", "bridge 启动超时", status=503, retryable=True)
        if self._start_error is not None:
            raise AppError(
                "bridge_start_failed",
                f"bridge 启动失败：{type(self._start_error).__name__}: {self._start_error}",
                status=503,
            )

    def _run_loop(self, ready: threading.Event) -> None:
        loop = asyncio.new_event_loop()
        self._loop = loop
        asyncio.set_event_loop(loop)
        try:
            loop.run_until_complete(self._prepare())
        except BaseException as exc:  # noqa: BLE001 - 启动失败交给调用方
            self._start_error = exc
            ready.set()
            try:
                loop.close()
            finally:
                self._loop = None
            return
        ready.set()
        try:
            loop.run_forever()
        finally:
            pending = [t for t in asyncio.all_tasks(loop) if not t.done()]
            for task in pending:
                task.cancel()
            if pending:
                loop.run_until_complete(asyncio.gather(*pending, return_exceptions=True))
            loop.close()
            self._loop = None

    async def _prepare(self) -> None:
        # ASGITransport 不建 socket；所有路由在 bridge 事件循环内执行。
        self._client = httpx.AsyncClient(
            transport=httpx.ASGITransport(app=self.app, raise_app_exceptions=False),
            base_url="http://bridge.local",
            timeout=httpx.Timeout(360.0, connect=5.0),
        )
        if self._start_runtime:
            self._lifespan = self.app.router.lifespan_context(self.app)
            await self._lifespan.__aenter__()

    def close(self, timeout: float = 30.0) -> None:
        with self._start_lock:
            if self._closed:
                return
            self._closed = True
            loop = self._loop
            thread = self._thread
        if loop is None or thread is None:
            return

        async def _shutdown() -> None:
            if self._pump_task is not None and not self._pump_task.done():
                self._pump_task.cancel()
                await asyncio.gather(self._pump_task, return_exceptions=True)
            if self._lifespan is not None:
                try:
                    await self._lifespan.__aexit__(None, None, None)
                except Exception:  # noqa: BLE001 - 收尾尽力而为
                    LOGGER.warning("bridge lifespan shutdown failed", exc_info=True)
                self._lifespan = None
            if self._client is not None:
                await self._client.aclose()
                self._client = None

        try:
            asyncio.run_coroutine_threadsafe(_shutdown(), loop).result(timeout=timeout)
        except Exception:  # noqa: BLE001
            LOGGER.warning("bridge host shutdown failed", exc_info=True)
        finally:
            loop.call_soon_threadsafe(loop.stop)
            thread.join(timeout=5.0)

    def _submit(self, coro: Any, timeout_s: float) -> Any:
        loop = self._loop
        if loop is None or not loop.is_running():
            raise AppError("bridge_not_running", "bridge 事件循环未运行", status=503)
        fut = asyncio.run_coroutine_threadsafe(coro, loop)
        try:
            return fut.result(timeout=timeout_s)
        except TimeoutError as exc:
            fut.cancel()
            raise AppError("timeout", "操作超时", status=504, retryable=True) from exc
        except FutureCancelledError as exc:
            raise AppError("cancelled", "bridge 已关闭，调用被取消", status=503, retryable=True) from exc

    # ------------------------------------------------------------ JSON-RPC
    @staticmethod
    def _error(req_id: Any, code: int, message: str, data: dict | None = None) -> dict:
        err: dict[str, Any] = {"code": code, "message": message}
        if data:
            err["data"] = data
        return {"jsonrpc": "2.0", "id": req_id, "error": err}

    def rpc(self, payload: Any) -> dict:
        if isinstance(payload, str):
            try:
                payload = json.loads(payload)
            except ValueError:
                return self._error(None, -32700, "JSON 解析失败")
        if not isinstance(payload, dict):
            return self._error(None, -32600, "JSON-RPC 请求必须是对象")
        req_id = payload.get("id")
        method = payload.get("method")
        params = payload.get("params")
        if not isinstance(method, str) or not method:
            return self._error(req_id, -32600, "缺少 method")
        if params is None:
            params = {}
        if not isinstance(params, dict):
            return self._error(req_id, -32602, "params 必须是对象")
        try:
            self.start()
            if method == "route.call":
                timeout_ms = int(params.get("timeout_ms") or 30_000)
                result = self._submit(
                    self._route_call(params), timeout_s=max(1.0, min(timeout_ms / 1000 + 2, 360.0))
                )
            elif method == "stream.poll":
                result = self._submit(self._stream_poll(params), timeout_s=10.0)
            else:
                result = self.registry.invoke(method, params)
            return {"jsonrpc": "2.0", "id": req_id, "result": result}
        except ValidationError as exc:
            return self._error(req_id, -32602, str(exc), {"code": "invalid_params"})
        except AppError as exc:
            return self._error(
                req_id, -32000, exc.message,
                {"code": exc.code, "status": exc.status, "retryable": exc.retryable},
            )
        except Exception as exc:  # noqa: BLE001 - bridge 不能把异常对象丢给 JS
            LOGGER.exception("bridge rpc %s failed", method)
            return self._error(
                req_id, -32603, f"内部错误：{type(exc).__name__}: {exc}",
                {"code": "internal_error", "retryable": False},
            )

    async def _route_call(self, params: dict) -> Any:
        """迁移期过渡：在同进程 ASGI 上调用旧 FastAPI 端点，不经过 HTTP socket。"""
        method = str(params.get("method") or "GET").upper()
        path = str(params.get("path") or "/")
        if not path.startswith("/") or ".." in path.split("/") or not path.startswith(_ALLOWED_ROUTE_PREFIXES):
            raise AppError("forbidden_path", f"不允许的路径：{path}", status=403)
        query = params.get("query")
        if query is not None and not isinstance(query, dict):
            raise AppError("invalid_params", "query 必须是对象", status=400)
        url = path
        if query:
            url += "?" + urlencode(
                {k: v for k, v in query.items() if v is not None}, doseq=True
            )
        body = params.get("body")
        if self._client is None:
            raise AppError("bridge_not_ready", "bridge 尚未就绪", status=503, retryable=True)
        try:
            resp = await self._client.request(
                method, url, json=body if "body" in params and body is not None else None
            )
        except httpx.HTTPError as exc:
            raise AppError("route_failed", f"路由调用失败：{exc}", status=502, retryable=True) from exc
        raw: Any = None
        try:
            raw = resp.json()
        except ValueError:
            raw = None
        if resp.status_code >= 400:
            raise AppError(
                f"http_{resp.status_code}",
                _detail_message(raw, resp.text[:500] or f"HTTP {resp.status_code}"),
                status=resp.status_code,
                retryable=resp.status_code >= 500,
            )
        if raw is None:
            return {"ok": True}
        return raw

    # ------------------------------------------------------------ 事件流
    async def _stream_poll(self, params: dict) -> dict:
        self._ensure_pump()
        after = params.get("after")
        if after is None:
            return {"seq": self._seq, "events": []}
        try:
            cursor = int(after)
        except (TypeError, ValueError) as exc:
            raise AppError("invalid_params", "after 必须是整数", status=400) from exc
        events = [ev for ev in list(self._events) if ev["seq"] > cursor]
        return {"seq": self._seq, "events": events}

    def _ensure_pump(self) -> None:
        if self._pump_task is not None and not self._pump_task.done():
            return
        self._pump_task = asyncio.create_task(
            self._pump_events(), name="kagent-bridge-stream"
        )

    async def _pump_events(self) -> None:
        from kagent.live.api import stream_events

        while True:
            try:
                async for name, data in stream_events(since=0, topics="tick,market"):
                    self._seq += 1
                    self._events.append({
                        "seq": self._seq,
                        "event": name or "message",
                        "data": data,
                    })
            except asyncio.CancelledError:
                raise
            except Exception:  # noqa: BLE001 - 事件生成器失败后重启，不影响 RPC
                LOGGER.exception("bridge stream pump failed; retrying")
                await asyncio.sleep(2.0)


__all__ = ["BridgeHost"]
