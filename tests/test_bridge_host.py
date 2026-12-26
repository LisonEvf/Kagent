"""Electron IPC / stdio bridge 宿主：JSON-RPC、过渡路由调度与事件轮询（不启动任何端口）。"""

from __future__ import annotations

import asyncio
import time
from contextlib import asynccontextmanager

from kagent.api.app import create_app
from kagent.api.event_bus import EventBus
from kagent.bridge_host import BridgeHost
from kagent.memory.store import InMemoryMemoryStore


def _host(**kwargs) -> BridgeHost:
    app = create_app(InMemoryMemoryStore(), EventBus(), serve_frontend=False)
    return BridgeHost(app, start_runtime=False, **kwargs)


def test_bridge_rpc_operation_and_route_fallback():
    host = _host()
    host.start()
    try:
        ping = host.rpc({"jsonrpc": "2.0", "id": "p1", "method": "ping", "params": {}})
        assert ping["id"] == "p1"
        assert ping["result"]["ok"] is True

        mode = host.rpc({"jsonrpc": "2.0", "id": 2, "method": "app.get_mode", "params": {}})
        assert mode["result"] == {
            "edition": "local", "local_llm": True, "cloud_account": False,
        }

        # 旧端点经同进程 ASGI 过渡，不经过 HTTP socket。
        health = host.rpc({
            "jsonrpc": "2.0", "id": "h", "method": "route.call",
            "params": {"method": "GET", "path": "/health"},
        })
        assert health["result"]["store"]["ok"] is True

        mode2 = host.rpc({
            "jsonrpc": "2.0", "id": "m2", "method": "route.call",
            "params": {"method": "GET", "path": "/api/v2/app/mode"},
        })
        assert mode2["result"] == mode["result"]

        reset = host.rpc({
            "jsonrpc": "2.0", "id": "reset", "method": "route.call",
            "params": {
                "method": "POST", "path": "/api/v2/paper/reset",
                "query": {"initial_cash": "123456"},
            },
        })
        assert reset["result"]["ok"] is True
        assert reset["result"]["account"]["initial_cash"] == 123456
    finally:
        host.close()


def test_bridge_cloud_mode_matches_http_route():
    """cloud 桌面的 IPC 与 HTTP 模式必须同源；刷新后不能把 cloud 误判成 local。"""
    app = create_app(
        InMemoryMemoryStore(), EventBus(), serve_frontend=False, client_cloud=True
    )
    host = BridgeHost(app, start_runtime=False)
    host.start()
    try:
        mode = host.rpc({
            "jsonrpc": "2.0", "id": "cloud-mode",
            "method": "app.get_mode", "params": {},
        })
        assert mode["result"] == {
            "edition": "cloud", "local_llm": False, "cloud_account": True,
        }
        route_mode = host.rpc({
            "jsonrpc": "2.0", "id": "cloud-route",
            "method": "route.call",
            "params": {"method": "GET", "path": "/api/v2/app/mode"},
        })
        assert route_mode["result"] == mode["result"]
    finally:
        host.close()


def test_bridge_rpc_errors_are_structured():
    host = _host()
    host.start()
    try:
        unknown = host.rpc({"jsonrpc": "2.0", "id": 1, "method": "nope", "params": {}})
        assert unknown["error"]["data"]["code"] == "method_not_found"
        assert "nope" in unknown["error"]["message"]

        forbidden = host.rpc({
            "jsonrpc": "2.0", "id": 2, "method": "route.call",
            "params": {"method": "GET", "path": "/etc/passwd"},
        })
        assert forbidden["error"]["data"]["code"] == "forbidden_path"

        bad = host.rpc({"jsonrpc": "2.0", "id": 3, "method": "stock.get", "params": {}})
        assert bad["error"]["data"]["code"] == "invalid_params"

        missing = host.rpc({
            "jsonrpc": "2.0", "id": 4, "method": "route.call",
            "params": {"method": "GET", "path": "/api/v2/not-exists"},
        })
        assert missing["error"]["data"]["code"] == "http_404"
    finally:
        host.close()


def test_bridge_stream_poll_uses_shared_event_generator(monkeypatch):
    import kagent.live.api as live_api

    async def fake_events(since: int = 0, topics: str = ""):
        yield "tick.snapshot", {"seq": 7, "quality": "ok"}
        await asyncio.sleep(3600)

    monkeypatch.setattr(live_api, "stream_events", fake_events)
    host = _host()
    host.start()
    try:
        first = host.rpc({"jsonrpc": "2.0", "id": 1, "method": "stream.poll", "params": {}})
        assert first["result"]["events"] == []
        deadline = time.time() + 3
        events = []
        while time.time() < deadline:
            polled = host.rpc({
                "jsonrpc": "2.0", "id": 2, "method": "stream.poll",
                "params": {"after": 0},
            })
            events = polled["result"]["events"]
            if events:
                break
            time.sleep(0.02)
        assert events
        assert events[0]["event"] == "tick.snapshot"
        assert events[0]["data"]["seq"] == 7
        assert events[0]["seq"] >= 1
    finally:
        host.close()


def test_bridge_owns_app_lifespan_without_uvicorn():
    from fastapi import FastAPI

    calls = []

    @asynccontextmanager
    async def lifespan(_app):
        calls.append("enter")
        yield
        calls.append("exit")

    app = FastAPI(lifespan=lifespan)
    host = BridgeHost(app, start_runtime=True)
    host.start()
    try:
        assert calls == ["enter"]
    finally:
        host.close()
    assert calls == ["enter", "exit"]
