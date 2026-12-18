"""Kagent 本地行情请求的轻量遥测上报。

桌面端的行情接口跑在本地 FastAPI（``/api/v2/*``）。本模块用一个 ASGI HTTP
中间件记录每次「行情数据 GET」的路径、状态码与耗时，并在后台线程里批量
POST 到 Sub2API ``/v1/kagent/telemetry``；同时每隔 20 秒发一次 heartbeat，
让 Sub2API 管理前端显示「在线设备」。

- 记录失败绝不影响本地页面：队列有界、发送异常只写 debug 日志；
- 只有 ``client_cloud`` 桌面模式才安装 / 启动（源码开发不产生上报）；
- 只统计 GET，不统计 ``/api/v2/llm/*`` 与 SSE/stream（避免 LLM 配置与长连接
  混进行情延迟）。
"""

from __future__ import annotations

import logging
import socket
import threading
import time
from collections import deque
from datetime import datetime, timezone
from typing import Any

LOGGER = logging.getLogger("kagent.market_telemetry")

_PENDING: deque[dict[str, Any]] = deque(maxlen=3000)
_PENDING_LOCK = threading.Lock()
_START_LOCK = threading.Lock()
_STOP = threading.Event()
_THREAD: threading.Thread | None = None
_STARTED_SESSION: tuple[str, str] | None = None

FLUSH_INTERVAL_S = 5.0
HEARTBEAT_INTERVAL_S = 20.0
MAX_BATCH = 100


def is_market_request(path: str, method: str) -> bool:
    """Whether a local HTTP request counts as a Kagent market-data request."""
    path = str(path or "")
    if str(method or "").upper() != "GET":
        return False
    if not path.startswith("/api/v2/"):
        return False
    if path.startswith("/api/v2/llm"):
        return False
    low = path.lower()
    if "/sse" in low or "/stream" in low:
        return False
    return True


def record_market_request(
    *, method: str, path: str, status: int, duration_ms: float, error: str = ""
) -> None:
    """Queue one observed request for the next background flush."""
    if not is_market_request(path, method):
        return
    event: dict[str, Any] = {
        "path": str(path)[:300],
        "method": "GET",
        "status": max(0, int(status or 0)),
        "duration_ms": round(max(0.0, float(duration_ms or 0.0)), 2),
        "ts": datetime.now(timezone.utc).isoformat().replace("+00:00", "Z"),
    }
    if error:
        event["error"] = str(error)[:500]
    with _PENDING_LOCK:
        _PENDING.append(event)


def _endpoint(gateway_url: str, path: str) -> str:
    return f"{str(gateway_url).rstrip('/')}{path}"


def _headers(machine_code: str) -> dict[str, str]:
    return {
        "Authorization": f"Bearer {machine_code}",
        "Content-Type": "application/json",
    }


def _send_pending(client, gateway_url: str, machine_code: str) -> None:
    """POST queued events in bounded batches. Failed batches are put back."""
    while True:
        with _PENDING_LOCK:
            if not _PENDING:
                return
            batch = []
            while _PENDING and len(batch) < MAX_BATCH:
                batch.append(_PENDING.popleft())
        try:
            client.post(
                _endpoint(gateway_url, "/v1/kagent/telemetry"),
                headers=_headers(machine_code),
                json={"events": batch},
            )
        except Exception:
            # Put the batch back at the FRONT (bounded deque drops if full).
            with _PENDING_LOCK:
                _PENDING.extendleft(reversed(batch))
            raise


def _run(gateway_url: str, machine_code: str, hostname: str, app_version: str) -> None:
    import httpx

    last_hb = 0.0
    while not _STOP.is_set():
        try:
            with httpx.Client(timeout=5.0, trust_env=False) as client:
                while not _STOP.is_set():
                    now = time.monotonic()
                    if now - last_hb >= HEARTBEAT_INTERVAL_S:
                        # Set the deadline before the call: an unreachable
                        # Sub2API must not turn this into a 1 Hz retry loop.
                        last_hb = now
                        try:
                            client.post(
                                _endpoint(gateway_url, "/v1/kagent/heartbeat"),
                                headers=_headers(machine_code),
                                json={
                                    "hostname": hostname,
                                    "app_version": app_version,
                                },
                            )
                        except Exception as exc:  # noqa: BLE001 - background best-effort
                            LOGGER.debug("kagent heartbeat failed: %s", exc)
                    try:
                        _send_pending(client, gateway_url, machine_code)
                    except Exception as exc:  # noqa: BLE001
                        LOGGER.debug("kagent market telemetry flush failed: %s", exc)
                        # Do not hot-loop while Sub2API is down.
                        _STOP.wait(FLUSH_INTERVAL_S)
                    _STOP.wait(1.0)
        except Exception as exc:  # noqa: BLE001 - e.g. httpx itself unavailable
            LOGGER.debug("kagent market telemetry client loop failed: %s", exc)
            _STOP.wait(FLUSH_INTERVAL_S)


def start_market_telemetry(
    gateway_url: str, machine_code: str, *, hostname: str | None = None,
    app_version: str = "0.1.0",
) -> None:
    """Start the single background reporter (idempotent per process)."""
    global _THREAD, _STARTED_SESSION
    if not gateway_url or not machine_code:
        return
    key = (str(gateway_url).rstrip("/"), str(machine_code))
    with _START_LOCK:
        if _THREAD is not None and _THREAD.is_alive():
            return
        if _STARTED_SESSION == key:
            return
        _STOP.clear()
        _STARTED_SESSION = key
        host = (hostname or socket.gethostname() or "").strip()
        _THREAD = threading.Thread(
            target=_run,
            args=(key[0], key[1], host, str(app_version or "")),
            name="kagent-market-telemetry",
            daemon=True,
        )
        _THREAD.start()


def wait_for_idle(timeout: float = 2.0) -> None:
    """Best-effort flush for tests/smoke checks (never required for normal use)."""
    deadline = time.monotonic() + max(0.0, timeout)
    while time.monotonic() < deadline:
        with _PENDING_LOCK:
            if not _PENDING:
                return
        time.sleep(0.05)


def install_market_telemetry_middleware(app) -> None:
    """Attach the GET /api/v2/* timing middleware to a FastAPI app."""

    @app.middleware("http")
    async def _kagent_market_telemetry(request, call_next):
        if not is_market_request(request.url.path, request.method):
            return await call_next(request)
        start = time.perf_counter()
        status = 500
        error = ""
        try:
            response = await call_next(request)
            status = int(getattr(response, "status_code", 500) or 500)
            return response
        except Exception as exc:  # noqa: BLE001 - record then preserve behavior
            error = f"{type(exc).__name__}: {exc}"
            raise
        finally:
            route = request.scope.get("route")
            template = getattr(route, "path", None)
            path = template if isinstance(template, str) and template.startswith("/api/v2/") else request.url.path
            record_market_request(
                method=request.method,
                path=path,
                status=status,
                duration_ms=(time.perf_counter() - start) * 1000.0,
                error=error,
            )


__all__ = [
    "install_market_telemetry_middleware",
    "is_market_request",
    "record_market_request",
    "start_market_telemetry",
    "wait_for_idle",
]
