from __future__ import annotations

from fastapi import FastAPI
from fastapi.responses import JSONResponse
from fastapi.testclient import TestClient

from kagent import market_telemetry as mt


def test_market_request_classifier():
    assert mt.is_market_request("/api/v2/market", "GET")
    assert mt.is_market_request("/api/v2/stock/000001", "get")
    assert not mt.is_market_request("/api/v2/llm/config", "GET")
    assert not mt.is_market_request("/api/v2/stock/000001", "POST")
    assert not mt.is_market_request("/api/v2/stock/000001/sse", "GET")
    assert not mt.is_market_request("/cloud/v1/me", "GET")


def test_market_telemetry_middleware_records_route_status_and_latency():
    mt._PENDING.clear()
    app = FastAPI()

    @app.get("/api/v2/stock/{code}")
    def stock(code: str):
        return {"code": code}

    @app.get("/api/v2/fail")
    def fail():
        return JSONResponse(status_code=503, content={"detail": "no data"})

    @app.get("/api/v2/llm/config")
    def llm_config():
        return {"provider": "openai"}

    mt.install_market_telemetry_middleware(app)
    client = TestClient(app)
    assert client.get("/api/v2/stock/000001?x=1").status_code == 200
    assert client.get("/api/v2/fail").status_code == 503
    assert client.get("/api/v2/llm/config").status_code == 200

    events = list(mt._PENDING)
    assert len(events) == 2
    stock_ev, fail_ev = events
    assert stock_ev["path"] == "/api/v2/stock/{code}"
    assert stock_ev["status"] == 200 and stock_ev["method"] == "GET"
    assert stock_ev["duration_ms"] >= 0 and stock_ev["ts"].endswith("Z")
    assert fail_ev["path"] == "/api/v2/fail" and fail_ev["status"] == 503
    mt._PENDING.clear()
