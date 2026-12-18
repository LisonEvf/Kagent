"""云端管理台：overview / 连接与负载指标 / 并发上限 / 上游配置 / 充值流水."""

from __future__ import annotations

from types import SimpleNamespace

import pytest
from fastapi import FastAPI, Request
from fastapi.testclient import TestClient

from kagent.cloud import metering, metrics
from kagent.cloud.gateway import install_cloud
from kagent.cloud.store import CloudStore

MC = "KAG-AAAA-BBBB-CCCC-DDDD"
ADMIN = {"X-Kagent-Admin-Key": "test-admin-key"}


@pytest.fixture(autouse=True)
def fresh_metrics():
    metrics.reset_metrics()
    yield
    metrics.reset_metrics()


def _make_app(tmp_path):
    store = CloudStore(tmp_path / "cloud.db")
    app = FastAPI()

    @app.get("/health")
    def health() -> dict:
        return {"ok": True}

    @app.get("/api/ping")
    def ping(request: Request) -> dict:
        return {"machine": request.state.cloud_machine}

    install_cloud(app, store=store)
    return app, store


def test_admin_page_served_and_overview_requires_key(tmp_path, monkeypatch):
    monkeypatch.setenv("KAGENT_CLOUD_ADMIN_KEY", "test-admin-key")
    app, _ = _make_app(tmp_path)
    with TestClient(app) as c:
        page = c.get("/admin")
        assert page.status_code == 200
        assert "管理后台" in page.text and "/admin/assets/admin.js" in page.text
        assert c.get("/admin/assets/admin.js").status_code == 200
        assert c.get("/admin/assets/admin.css").status_code == 200
        assert c.get("/admin/assets/nope.js").status_code == 404

        assert c.get("/cloud/v1/admin/overview").status_code == 403
        r = c.get("/cloud/v1/admin/overview", headers=ADMIN)
        assert r.status_code == 200
        data = r.json()
        assert data["ok"] is True
        for key in ("connections", "requests", "system", "llm", "series", "summary", "server", "upstream"):
            assert key in data
        assert len(data["series"]) == 30
        assert data["llm"]["max_concurrency"] == 0
        # 管理台自己的这次 overview 请求不应显示成"在途 1"
        assert data["connections"]["active_requests"] == 0


def test_overview_metrics_count_requests_connections_and_sse(tmp_path, monkeypatch):
    monkeypatch.setenv("KAGENT_CLOUD_ADMIN_KEY", "test-admin-key")
    app, store = _make_app(tmp_path)
    with TestClient(app) as c:
        r = c.post("/cloud/v1/activate", json={"machine_code": MC, "hostname": "desk"})
        assert r.status_code == 200
        token = r.json()["token"]
        c.get("/api/ping")
        c.get("/api/ping")

        # 让指标看到一次 SSE 长连接（用一个会一直挂着的 /api/v2/stream 路由模拟）
        from fastapi.responses import StreamingResponse
        import threading, time

        @app.get("/api/v2/stream")
        async def stream():
            async def gen():
                yield b"data: ping\n\n"
                await __import__("asyncio").sleep(0.4)
            return StreamingResponse(gen(), media_type="text/event-stream")

        results = {}

        def call():
            with TestClient(app) as cl:
                results["status"] = cl.get(
                    "/api/v2/stream", headers={"Authorization": f"Bearer {token}"}
                ).status_code

        th = threading.Thread(target=call)
        th.start()
        time.sleep(0.15)
        mid = c.get("/cloud/v1/admin/overview", headers=ADMIN).json()
        th.join(timeout=5)

        assert results.get("status") == 200
        assert mid["connections"]["active_sse"] >= 1
        assert mid["connections"]["online_machines"] >= 1
        assert any(x["machine_code"] == MC for x in mid["connections"]["online"])
        # 在途的 SSE 还没 http_end → 此时只算已经结束的 3 个请求
        assert mid["requests"]["total"] >= 3
        assert mid["connections"]["total_requests"] >= 3
        final = c.get("/cloud/v1/admin/overview", headers=ADMIN).json()
        assert final["requests"]["total"] >= 4
        assert final["connections"]["active_sse"] == 0


def test_admin_concurrency_limit_is_saved_and_enforced(tmp_path, monkeypatch):
    monkeypatch.setenv("KAGENT_CLOUD_ADMIN_KEY", "test-admin-key")
    from kagent.llm.providers import ProviderResult

    class Stub:
        name = "stub"
        model = "stub-model"
        calls = 0

        def complete(self, *a, **k):
            self.calls += 1
            return ProviderResult(text="{}", model=self.model, provider=self.name, latency_ms=1,
                                  prompt_tokens=10, completion_tokens=5)

    app, store = _make_app(tmp_path)
    store.ensure_machine(MC)
    store.add_credits(MC, 100)
    inner = Stub()
    metering.configure(store)
    token = metering.set_current_machine(MC)
    try:
        wrapped = metering.wrap_provider(inner)
        m = metrics.get_metrics()
        # 手动占掉唯一一个并发槽 → 新调用必须直接拒绝，不触达底层 provider
        lease = m.llm_begin("other", "busy")
        with TestClient(app) as c:
            r = c.post("/cloud/v1/admin/llm/concurrency", headers=ADMIN, json={"max_concurrency": 1})
            assert r.status_code == 200 and r.json()["max_concurrency"] == 1
            assert c.get("/cloud/v1/admin/overview", headers=ADMIN).json()["llm"]["max_concurrency"] == 1
            with pytest.raises(Exception) as exc:
                wrapped.complete([])
            assert "并发" in str(exc.value)
            assert inner.calls == 0
        m.llm_end(lease, ok=True)
        # 槽释放后可通过；并应记入 LLM 指标
        wrapped.complete([])
        snap = metrics.get_metrics().snapshot()
        assert snap["llm"]["calls"] >= 2  # 手动 lease 的 begin + 这次
        assert snap["llm"]["active"] == 0
        assert snap["llm"]["total_tokens"] == 15
        row = [x for x in snap["llm"]["by_key"] if x["provider"] == "stub"][0]
        assert row["total_tokens"] == 15 and row["success"] == 1
        assert row["avg_latency_ms"] >= 0
    finally:
        metering.reset_current_machine(token)
        metering.configure(None)


def test_admin_ledger_and_llm_config_update(tmp_path, monkeypatch):
    monkeypatch.setenv("KAGENT_CLOUD_ADMIN_KEY", "test-admin-key")
    monkeypatch.setenv("KAGENT_LLM_SETTINGS", str(tmp_path / "llm.json"))

    app, store = _make_app(tmp_path)
    store.ensure_machine(MC)
    store.add_credits(MC, 500, kind="admin_topup", note="test-topup")

    with TestClient(app) as c:
        led = c.get("/cloud/v1/admin/ledger", headers=ADMIN, params={"machine_code": MC}).json()
        assert led["ok"] is True and any(x["delta"] == 500 for x in led["items"])
        all_led = c.get("/cloud/v1/admin/ledger", headers=ADMIN).json()
        assert all_led["ok"] is True and len(all_led["items"]) >= 1
        assert c.get("/cloud/v1/admin/ledger", headers=ADMIN, params={"machine_code": "bad"}).status_code == 400

        r = c.put("/cloud/v1/admin/llm/config", headers=ADMIN, json={
            "provider": "openai", "base_url": "https://api.example.test/v1",
            "model": "demo-model", "api_key": "sk-secret-test", "clear_api_key": False,
            "gateway_url": "", "gateway_token": "",
        })
        assert r.status_code == 200, r.text
        body = r.json()
        assert body["ok"] is True
        assert body["config"]["provider"] == "openai"
        assert body["config"]["model"] == "demo-model"
        assert "sk-secret-test" not in r.text and body["config"]["api_key_masked"]
        override = __import__("json").loads((tmp_path / "llm.json").read_text("utf-8"))
        assert override["llm_provider"] == "openai"
        assert override["llm_base_url"] == "https://api.example.test/v1"
        assert override["llm_model"] == "demo-model"
        assert override["llm_api_key"] == "sk-secret-test"

        bad = c.put("/cloud/v1/admin/llm/config", headers=ADMIN, json={
            "provider": "openai", "base_url": "", "model": "x", "api_key": "",
        })
        assert bad.status_code == 400


# ---------------------------------------------------------------- metrics class


def test_cloud_metrics_http_llm_and_buckets():
    m = metrics.CloudMetrics()
    lease = m.http_start("/api/v2/bootstrap")
    m.http_end(lease, method="GET", path="/api/v2/bootstrap", status=200, machine_code=MC)
    lease = m.http_start("/api/v2/boom")
    m.http_end(lease, method="GET", path="/api/v2/boom", status=500, machine_code=MC)
    snap = m.snapshot()
    assert snap["connections"]["total_requests"] == 2
    assert snap["connections"]["active_requests"] == 0
    assert snap["connections"]["online_machines"] == 1
    assert snap["requests"]["by_status"]["2xx"] == 1
    assert snap["requests"]["by_status"]["5xx"] == 1
    assert snap["requests"]["by_category"]["api"]["total"] == 2
    assert snap["series"][-1]["requests"] == 2
    assert snap["series"][-1]["errors"] == 1

    ll = m.llm_begin("openai", "model-a")
    m.llm_end(ll, ok=True, prompt_tokens=100, completion_tokens=50)
    ll = m.llm_begin("openai", "model-a")
    m.llm_end(ll, ok=False, error="boom")
    snap = m.snapshot()
    llm = snap["llm"]
    assert llm["active"] == 0 and llm["calls"] == 2 and llm["success"] == 1 and llm["errors"] == 1
    assert llm["total_tokens"] == 150
    row = llm["by_key"][0]
    assert row["provider"] == "openai" and row["model"] == "model-a"
    assert row["last_error"] == "boom" and row["total_tokens"] == 150
    assert llm["last_error"]["message"] == "boom"

    m.sse_open(MC)
    assert m.snapshot()["connections"]["active_sse"] == 1
    m.sse_close(MC)
    assert m.snapshot()["connections"]["active_sse"] == 0


def test_sse_disconnect_listener_forces_asgi_23_branch():
    """uvicorn 0.29 + Starlette 0.46 的 2.4 分支不会发现 SSE 断开；必须降到 2.3。"""
    from kagent.api.sse import enable_sse_disconnect_listener

    scope = {"asgi": {"version": "3.0", "spec_version": "2.4"}}
    enable_sse_disconnect_listener(scope)
    assert scope["asgi"]["spec_version"] == "2.3"
    assert scope["asgi"]["version"] == "3.0"


def test_metered_provider_records_llm_metrics(tmp_path):
    from kagent.llm.providers import ProviderResult

    class Stub:
        name = "stub"
        model = "m"
        def complete(self, *a, **k):
            return ProviderResult(text="{}", model="m", provider="stub", latency_ms=1,
                                  prompt_tokens=20, completion_tokens=30)

    store = CloudStore(tmp_path / "cloud.db")
    store.ensure_machine(MC)
    store.add_credits(MC, 100)
    metering.configure(store)
    token = metering.set_current_machine(MC)
    try:
        metering.wrap_provider(Stub()).complete([])
    finally:
        metering.reset_current_machine(token)
        metering.configure(None)
    snap = metrics.get_metrics().snapshot()
    assert snap["llm"]["calls"] == 1 and snap["llm"]["total_tokens"] == 50
    assert snap["llm"]["by_key"][0]["success"] == 1
    assert snap["llm"]["by_key"][0]["active"] == 0
