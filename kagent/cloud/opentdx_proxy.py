"""可选行情接口：把 opentdx-server 的 HTTP 行情网关挂到 Kagent 云网关下。

这样桌面端仍然只连 Kagent 的一个 base URL + 机器会话；Kagent 负责机器鉴权，
opentdx-server 负责行情协议/缓存/回源。原有 Kagent 自己的 ``/api/v2/*`` 行情
接口完全不变。

部署::

    # 另一个进程（opentdx-server 仓库内）
    python -m tdx_gateway --host 127.0.0.1 --port 8709
    # Kagent 云网关进程
    KAGENT_OPENTDX_URL=http://127.0.0.1:8709
    KAGENT_OPENTDX_KEY=...        # 可选；有的话作为 X-API-Key 发给 opentdx-server

调用::

    GET /api/opentdx/health
    GET /api/opentdx/quotes?code=SZ%20000001
    GET /api/opentdx/kline?market=SZ&code=000001&period=DAILY&count=20
    GET /api/opentdx/kline/stream?...   # SSE / NDJSON 原样流式转发

未配置 ``KAGENT_OPENTDX_URL`` 时路由返回 503，不自动拉起任何进程。
默认屏蔽可读 SQL（``KAGENT_OPENTDX_ALLOW_SQL=1`` 才放行）——不要通过机器 token
把数据库查询暴露给每个终端。
"""

from __future__ import annotations

import os
from typing import Any

import httpx
from fastapi import APIRouter, HTTPException, Request
from fastapi.responses import Response, StreamingResponse

router = APIRouter(prefix="/api/opentdx", tags=["opentdx"])

_client: httpx.AsyncClient | None = None
_ALLOWED_HEADERS = {"content-type", "cache-control", "retry-after", "etag"}


def base_url() -> str:
    return os.environ.get("KAGENT_OPENTDX_URL", "").strip().rstrip("/")


def api_key() -> str:
    return os.environ.get("KAGENT_OPENTDX_KEY", "").strip()


def allow_sql() -> bool:
    return os.environ.get("KAGENT_OPENTDX_ALLOW_SQL", "").strip().lower() in ("1", "true", "yes", "on")


def public_info() -> dict:
    return {"enabled": bool(base_url()), "url": base_url(), "key_set": bool(api_key())}


def get_client() -> httpx.AsyncClient:
    global _client
    if _client is None or _client.is_closed:
        max_conn = int(os.environ.get("KAGENT_OPENTDX_MAX_CONNECTIONS", "100") or 100)
        _client = httpx.AsyncClient(
            timeout=httpx.Timeout(300.0, connect=5.0),
            limits=httpx.Limits(max_connections=max(10, max_conn), max_keepalive_connections=20),
            follow_redirects=False,
        )
    return _client


async def close_client() -> None:
    global _client
    if _client is not None:
        try:
            await _client.aclose()
        except Exception as exc:  # noqa: BLE001
            from kagent.runtime import faults as _faults

            _faults.record("silent.cloud.opentdx_proxy.close", exc, kind="degraded")
        _client = None


def _blocked(subpath: str) -> bool:
    parts = [p for p in subpath.split("/") if p]
    if not parts:
        return False
    if parts[0] == "sql" and not allow_sql():
        return True
    if "collect" in parts:
        return True
    return False


async def _raw_stream(resp: httpx.Response):
    try:
        async for chunk in resp.aiter_raw():
            if chunk:
                yield chunk
    finally:
        await resp.aclose()


@router.api_route("/{subpath:path}", methods=["GET"])
async def proxy_opentdx(subpath: str, request: Request):
    target = base_url()
    if not target:
        raise HTTPException(
            status_code=503,
            detail="行情接口未配置：请设置 KAGENT_OPENTDX_URL（例如 http://127.0.0.1:8709）",
        )
    subpath = subpath.lstrip("/")
    if ".." in subpath.split("/") or _blocked(subpath):
        raise HTTPException(status_code=403, detail="该 opentdx 接口未开放")

    headers: dict[str, str] = {}
    key = api_key()
    if key:
        headers["X-API-Key"] = key
    client = get_client()
    url = f"{target}/{subpath}"
    try:
        upstream_req = client.build_request("GET", url, params=request.query_params, headers=headers)
        upstream = await client.send(upstream_req, stream=True)
    except httpx.TimeoutException as exc:
        raise HTTPException(status_code=504, detail=f"opentdx-server 超时：{exc}") from exc
    except httpx.HTTPError as exc:
        raise HTTPException(status_code=502, detail=f"opentdx-server 连接失败：{exc}") from exc

    resp_headers = {
        k: v for k, v in upstream.headers.items()
        if k.lower() in _ALLOWED_HEADERS
    }
    content_type = (upstream.headers.get("content-type") or "").lower()
    is_stream = ("text/event-stream" in content_type) or ("ndjson" in content_type)
    if is_stream and not upstream.is_stream_consumed:
        return StreamingResponse(
            _raw_stream(upstream), status_code=upstream.status_code, headers=resp_headers
        )
    try:
        body = await upstream.aread()
    finally:
        await upstream.aclose()
    return Response(
        content=body,
        status_code=upstream.status_code,
        headers=resp_headers,
        media_type=upstream.headers.get("content-type") or None,
    )


__all__ = ["close_client", "get_client", "public_info", "router"]
