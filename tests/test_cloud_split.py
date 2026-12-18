"""前后端第二轮拆分：云端只有行情 + LLM 转发 + 控制面；客户端拿 token 调代理。"""

from __future__ import annotations

import asyncio
import json
import os
from types import SimpleNamespace

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient

from kagent.cloud import metering, metrics
from kagent.cloud.gateway import install_cloud
from kagent.cloud.store import CloudStore

MC = "KAG-AAAA-BBBB-CCCC-DDDD"


@pytest.fixture(autouse=True)
def _clean_cloud_globals():
    metrics.reset_metrics()
    yield
    metrics.reset_metrics()
    metering.configure(None)
    try:
        from kagent.cloud import cliproxy

        cliproxy.close_shared_client()
        cliproxy.reset_discovered_model()
    except Exception:  # noqa: BLE001
        pass


def _proxy_app(tmp_path):
    store = CloudStore(tmp_path / "cloud.db")
    app = FastAPI()
    install_cloud(app, store=store)
    from kagent.cloud.llm_proxy import router as llm_proxy_router

    app.include_router(llm_proxy_router)
    return app, store


def _stub_upstream(monkeypatch):
    """把上游 HTTP 换成内存 fake：不联网，记下客户端收到的 prompt/model。"""
    from kagent.llm import providers, settings_store

    eff = SimpleNamespace(
        llm_provider="openai", llm_base_url="https://upstream.example/v1",
        llm_api_key="upstream-secret", llm_model="server-model",
        llm_request_timeout_s=30.0, llm_strict=False,
        llm_max_output_tokens=4096, llm_temperature=0.2,
    )
    monkeypatch.setattr(settings_store, "effective", lambda: eff)
    calls: list[dict] = []

    def fake_complete(self, messages, *, model=None, temperature=0.2, max_tokens=900,
                      json_mode=True, tools=None, tool_choice=None):
        calls.append({
            "messages": messages, "model": model, "temperature": temperature,
            "max_tokens": max_tokens, "json_mode": json_mode,
            "tools": tools, "base_url": self.base_url, "api_key": self.api_key,
        })
        return providers.ProviderResult(
            text='{"ok": true}', model=self.model, provider=self.name, latency_ms=5,
            prompt_tokens=11, completion_tokens=7, finish_reason="stop",
        )

    monkeypatch.setattr(providers.OpenAICompatibleProvider, "complete", fake_complete)
    return calls


def test_cloud_app_is_market_llm_and_control_only(tmp_path, monkeypatch):
    monkeypatch.setenv("KAGENT_CLOUD_DB", str(tmp_path / "c.db"))
    from kagent.cloud.gateway import create_cloud_app

    app = create_cloud_app()
    paths = {getattr(r, "path", "") for r in app.routes}
    assert "/api/v2/market" in paths
    assert "/api/v2/stock/{code}" in paths
    assert "/api/v2/iv/status" in paths
    assert "/api/llm/v1/chat/completions" in paths
    assert "/api/llm/v1/models" in paths
    assert "/api/opentdx/{subpath:path}" in paths
    assert "/cloud/v1/activate" in paths and "/admin" in paths

    # 个人 / agent 路由必须从云端消失（它们现在只在本地客户端 app 中）
    personal = [
        "/api/v2/action", "/api/v2/holdings", "/api/v2/watch/{code}",
        "/api/v2/decisions", "/api/v2/decision", "/api/v2/bootstrap",
        "/api/v2/narrative", "/api/v2/llm/config", "/api/v2/llm/test",
        "/api/v2/stream", "/api/v2/review", "/api/v2/weights", "/api/v2/advisors",
        "/api/v2/history", "/api/v2/paper", "/api/v2/judgements",
    ]
    assert not [p for p in personal if p in paths]
    c = TestClient(app)  # 不进 lifespan：不触发行情预热
    # 行情 / LLM 需要机器会话；没有 cookie 先 401，而不是回到 SPA/404
    assert c.get("/api/v2/market").status_code == 401
    assert c.post("/api/llm/v1/chat/completions", json={"messages": []}).status_code == 401
    # 激活后也不存在个人 / agent 接口 —— 它们只属于本地客户端 app
    assert c.post("/cloud/v1/activate", json={"machine_code": MC}).status_code == 200
    assert c.get("/api/v2/holdings").status_code == 404
    assert c.get("/api/v2/action").status_code == 404


def test_llm_proxy_charges_tokens_and_returns_openai_shape(tmp_path, monkeypatch):
    calls = _stub_upstream(monkeypatch)
    app, store = _proxy_app(tmp_path)
    store.ensure_machine(MC)
    store.add_credits(MC, 1000)

    with TestClient(app) as c:
        token = c.post("/cloud/v1/activate", json={"machine_code": MC}).json()["token"]
        h = {"Authorization": f"Bearer {token}"}
        r = c.post(
            "/api/llm/v1/chat/completions", headers=h,
            json={
                "model": "client-should-not-control",
                "messages": [{"role": "user", "content": "hello"}],
                "temperature": 0.1, "max_tokens": 32,
                "response_format": {"type": "json_object"},
            },
        )
        assert r.status_code == 200, r.text
        body = r.json()
        assert body["choices"][0]["message"]["content"] == '{"ok": true}'
        assert body["choices"][0]["message"]["role"] == "assistant"
        assert body["usage"] == {"prompt_tokens": 11, "completion_tokens": 7, "total_tokens": 18}
        assert body["model"] == "server-model"
        assert "upstream-secret" not in r.text

        # 客户端传来的 model 不生效 —— 用服务器配置的服务端 model
        assert calls[0]["model"] is None
        assert calls[0]["base_url"] == "https://upstream.example/v1"
        assert calls[0]["api_key"] == "upstream-secret"
        assert calls[0]["temperature"] == 0.1 and calls[0]["max_tokens"] == 32
        assert calls[0]["json_mode"] is True
        assert store.get_machine(MC)["balance_tokens"] == 982
        assert store.get_machine(MC)["used_tokens"] == 18

        # /models 走服务器上游
        monkeypatch.setattr(
            "kagent.llm.providers.OpenAICompatibleProvider.list_models",
            lambda self: [{"id": "server-model", "owned_by": "up"}],
        )
        ml = c.get("/api/llm/v1/models", headers=h)
        assert ml.status_code == 200
        assert ml.json()["data"][0]["id"] == "server-model"

        # 余额耗尽 → 402，不触达上游
        store.charge_llm(MC, 982, 0, model="drain")
        before = len(calls)
        r2 = c.post("/api/llm/v1/chat/completions", headers=h,
                    json={"messages": [{"role": "user", "content": "hi"}]})
        assert r2.status_code == 402
        assert len(calls) == before


def test_llm_proxy_concurrency_limit_returns_429(tmp_path, monkeypatch):
    calls = _stub_upstream(monkeypatch)
    app, store = _proxy_app(tmp_path)
    store.ensure_machine(MC)
    store.add_credits(MC, 1000)
    store.set_meta("llm_max_concurrency", "1")

    with TestClient(app) as c:
        token = c.post("/cloud/v1/activate", json={"machine_code": MC}).json()["token"]
        h = {"Authorization": f"Bearer {token}"}
        m = metrics.get_metrics()
        lease = m.llm_begin("other", "busy")
        try:
            r = c.post("/api/llm/v1/chat/completions", headers=h,
                       json={"messages": [{"role": "user", "content": "hi"}]})
            assert r.status_code == 429
            assert "并发" in r.text
            assert len(calls) == 0
        finally:
            m.llm_end(lease, ok=True)
        ok = c.post("/api/llm/v1/chat/completions", headers=h,
                    json={"messages": [{"role": "user", "content": "hi"}]})
        assert ok.status_code == 200 and len(calls) == 1


def test_legacy_llmclient_stream_proxy_uses_same_upstream(tmp_path, monkeypatch):
    """旧 LLMClient / StreamProxyClient 的 pi-ai SSE 契约也由云端同一计费出口转发。"""
    calls = _stub_upstream(monkeypatch)
    app, store = _proxy_app(tmp_path)
    store.ensure_machine(MC)
    store.add_credits(MC, 100)
    from kagent.cloud.llm_proxy import legacy_router

    app.include_router(legacy_router)
    with TestClient(app) as c:
        token = c.post("/cloud/v1/activate", json={"machine_code": MC}).json()["token"]
        r = c.post(
            "/api/stream", headers={"Authorization": f"Bearer {token}"},
            json={
                "model": "whatever",
                "context": [{"role": "user", "content": "hi"}],
                "options": {"temperature": 0.3, "max_tokens": 77,
                            "response_format": {"type": "json_object"}},
            },
        )
        assert r.status_code == 200
        assert r.headers["content-type"].startswith("text/event-stream")
        data_lines = [
            ln[6:] for ln in r.text.splitlines()
            if ln.startswith("data: ") and ln[6:] != "[DONE]"
        ]
        assert len(data_lines) == 1
        tdoc = json.loads(data_lines[0])
        assert tdoc["event"] == "assistant"
        assert tdoc["data"]["content"] == '{"ok": true}'
        assert calls[0]["max_tokens"] == 77 and calls[0]["temperature"] == 0.3
        assert calls[0]["json_mode"] is True
        assert calls[0]["model"] is None
        assert store.get_machine(MC)["balance_tokens"] == 82


def test_client_cloud_direct_machine_auth_and_local_llm_pointer(tmp_path, monkeypatch):
    import kagent.client_cloud as cc
    from kagent.llm import providers, settings_store

    monkeypatch.setenv("KAGENT_LLM_SETTINGS", str(tmp_path / "llm.json"))
    # 预置一份旧的 Kagent 云网关配置，确认直连化后会清掉 gateway token。
    settings_store.save_override({
        "llm_provider": "openai", "llm_base_url": "http://old/api/llm/v1",
        "llm_api_key": "old", "llm_model": "old",
        "llm_gateway_url": "http://old", "llm_gateway_auth_token": "old",
    })
    try:
        # 不再发激活/交换请求：begin_session 是纯本地函数。
        sess = cc.begin_session("http://gw.example/", MC.lower())
        assert sess.gateway_url == "http://gw.example"
        assert sess.machine_code == MC and sess.token == MC

        cc.apply_session_llm_settings(sess)
        ov = settings_store.load_override()
        assert ov["llm_provider"] == "openai"
        assert ov["llm_base_url"] == "http://gw.example/v1"
        assert ov["llm_api_key"] == MC
        assert ov["llm_model"] == cc.KAGENT_SERVER_MODEL_SENTINEL
        assert ov["llm_gateway_url"] == ""
        assert ov["llm_gateway_auth_token"] == ""

        # 旧 LLMClient 走新版 OpenAI 兼容 provider，不再调 /api/stream。
        import kagent.llm.client as lc

        calls = []

        class FakeProvider:
            def complete(self, messages, **kwargs):
                calls.append((messages, kwargs))
                return providers.ProviderResult(
                    text='{"ok": true}', model="backend-model", provider="openai",
                    latency_ms=1, prompt_tokens=1, completion_tokens=1,
                )

        monkeypatch.setattr(providers, "build_provider", lambda cfg: FakeProvider())
        client = lc.LLMClient()
        assert client.default_model == cc.KAGENT_SERVER_MODEL_SENTINEL
        out = client._provider.complete(
            "ignored", [{"role": "user", "content": "hi"}],
            {"temperature": 0.1, "max_tokens": 42, "response_format": {"type": "json_object"}},
        )
        assert out == '{"ok": true}'
        assert calls[0][1]["json_mode"] is True
        assert calls[0][1]["max_tokens"] == 42
    finally:
        cc.set_session(None)


def test_client_cloud_me_bridge_maps_sub2api_usage(monkeypatch):
    import httpx
    from fastapi import FastAPI
    from fastapi.testclient import TestClient

    import kagent.client_cloud as cc

    cc.begin_session("http://gw.example/", MC)
    seen = {}

    class Resp:
        status_code = 200
        content = b"{}"
        headers = {"content-type": "application/json"}
        def json(self):
            return {"balance": 12.5, "mode": "unrestricted",
                    "usage": {"total": {"total_tokens": 321}}}

    class FakeAsyncClient:
        def __init__(self, timeout):
            pass
        async def __aenter__(self):
            return self
        async def __aexit__(self, *args):
            return False
        async def get(self, url, headers=None):
            seen["url"] = url
            seen["auth"] = (headers or {}).get("Authorization")
            return Resp()

    monkeypatch.setattr(httpx, "AsyncClient", FakeAsyncClient)
    app = FastAPI()
    cc.install_client_cloud_bridge(app)
    try:
        r = TestClient(app).get("/cloud/v1/me")
        assert r.status_code == 200
        body = r.json()
        assert body["machine_code"] == MC
        assert body["balance_usd"] == 12.5
        assert body["used_tokens"] == 321
        assert seen["url"] == "http://gw.example/v1/usage"
        assert seen["auth"] == f"Bearer {MC}"
    finally:
        cc.set_session(None)


def test_client_cloud_redeem_bridge_uses_sub2api_machine_endpoint(monkeypatch):
    import httpx
    from fastapi import FastAPI
    from fastapi.testclient import TestClient

    import kagent.client_cloud as cc

    cc.begin_session("http://gw.example/", MC)
    seen = {}
    response_box = {"status": 200, "body": {
        "code": 0, "message": "success",
        "data": {"type": "balance", "value": 10, "status": "used"},
    }}

    class Resp:
        def __init__(self):
            self.status_code = response_box["status"]
            self._body = response_box["body"]
            self.content = b"{}"
            self.headers = {"content-type": "application/json"}
        def json(self):
            return self._body

    class FakeAsyncClient:
        def __init__(self, timeout):
            pass
        async def __aenter__(self):
            return self
        async def __aexit__(self, *args):
            return False
        async def post(self, url, headers=None, json=None):
            seen.update(url=url, auth=(headers or {}).get("Authorization"), json=json)
            return Resp()

    monkeypatch.setattr(httpx, "AsyncClient", FakeAsyncClient)
    app = FastAPI()
    cc.install_client_cloud_bridge(app)
    client = TestClient(app)
    try:
        r = client.post("/cloud/v1/redeem", json={"code": "RCH-AAAA-BBBB-CCCC-DDDD"})
        assert r.status_code == 200
        assert r.json() == {"ok": True, "type": "balance", "value": 10.0, "message": "success"}
        assert seen == {
            "url": "http://gw.example/v1/kagent/redeem",
            "auth": f"Bearer {MC}",
            "json": {"code": "RCH-AAAA-BBBB-CCCC-DDDD"},
        }

        response_box.update(status=404, body={"code": "REDEEM_CODE_NOT_FOUND", "message": "兑换码不存在"})
        bad = client.post("/cloud/v1/redeem", json={"code": "bad-code"})
        assert bad.status_code == 404
        assert bad.json()["detail"] == "兑换码不存在"
    finally:
        cc.set_session(None)


def test_cloud_main_autogenerates_and_prints_admin_key(monkeypatch, capsys, tmp_path):
    from kagent.cloud.__main__ import ensure_admin_key, main

    monkeypatch.delenv("KAGENT_CLOUD_ADMIN_KEY", raising=False)
    monkeypatch.setenv("KAGENT_CLOUD_DB", str(tmp_path / "auto-admin.db"))
    import uvicorn

    monkeypatch.setattr(uvicorn, "run", lambda *a, **k: None)
    import kagent.cloud.gateway as gateway

    monkeypatch.setattr(gateway, "create_cloud_app", lambda **kw: object())
    assert main(["--host", "127.0.0.1", "--port", "9876"]) == 0
    out = capsys.readouterr().out
    key = os.environ["KAGENT_CLOUD_ADMIN_KEY"]
    assert len(key) >= 32
    assert f"[cloud] 管理员密钥: {key}" in out
    # 已生成后再次调不会换新密钥
    assert ensure_admin_key() == (key, False)


def test_cloud_main_keeps_explicit_admin_key_private(monkeypatch, capsys, tmp_path):
    from kagent.cloud.__main__ import main

    monkeypatch.setenv("KAGENT_CLOUD_ADMIN_KEY", "my-fixed-admin-key")
    monkeypatch.setenv("KAGENT_CLOUD_DB", str(tmp_path / "fixed-admin.db"))
    import uvicorn

    monkeypatch.setattr(uvicorn, "run", lambda *a, **k: None)
    import kagent.cloud.gateway as gateway

    monkeypatch.setattr(gateway, "create_cloud_app", lambda **kw: object())
    assert main(["--host", "127.0.0.1", "--port", "9877"]) == 0
    out = capsys.readouterr().out
    assert "my-fixed-admin-key" not in out
    assert "KAGENT_CLOUD_ADMIN_KEY" in out


# ---------------------------------------------------- 多源上游 LLM（中转站）


def test_multi_source_crud_masks_keys_and_validates(tmp_path, monkeypatch):
    monkeypatch.setenv("KAGENT_CLOUD_ADMIN_KEY", "admin-test-key")
    admin = {"X-Kagent-Admin-Key": "admin-test-key"}
    app, store = _proxy_app(tmp_path)
    with TestClient(app) as c:
        r = c.post("/cloud/v1/admin/llm/sources", headers=admin, json={
            "name": "DeepSeek 官方", "provider": "openai",
            "base_url": "https://api.deepseek.com/v1", "api_key": "sk-super-secret-1234",
            "model": "deepseek-chat", "priority": 10,
        })
        assert r.status_code == 200, r.text
        src = r.json()["source"]
        sid = src["id"]
        assert "sk-super-secret-1234" not in r.text
        assert src["api_key_masked"].startswith("sk-") and src["api_key_masked"].endswith("1234")
        assert src["enabled"] is True and src["priority"] == 10

        # 编辑留空 api_key → 保持旧 key
        upd = c.put(f"/cloud/v1/admin/llm/sources/{sid}", headers=admin, json={
            "name": "DeepSeek 官方", "provider": "openai",
            "base_url": "https://api.deepseek.com/v1", "api_key": "",
            "model": "deepseek-reasoner", "enabled": True, "priority": 5,
        })
        assert upd.status_code == 200 and upd.json()["source"]["model"] == "deepseek-reasoner"
        assert store.get_llm_source(sid)["api_key"] == "sk-super-secret-1234"

        listed = c.get("/cloud/v1/admin/llm/sources", headers=admin).json()
        assert listed["routing"] == "priority_failover"
        assert [s["name"] for s in listed["sources"]] == ["DeepSeek 官方"]
        # overview 也带上来源列表
        ov = c.get("/cloud/v1/admin/overview", headers=admin).json()
        assert ov["llm"]["sources"][0]["name"] == "DeepSeek 官方"

        bad = c.post("/cloud/v1/admin/llm/sources", headers=admin, json={
            "name": "坏配置", "provider": "openai", "base_url": "not-a-url",
            "model": "x",
        })
        assert bad.status_code == 400
        dup = c.post("/cloud/v1/admin/llm/sources", headers=admin, json={
            "name": "DeepSeek 官方", "provider": "openai",
            "base_url": "https://api.deepseek.com/v1", "model": "deepseek-chat",
        })
        assert dup.status_code == 400
        assert c.delete(f"/cloud/v1/admin/llm/sources/{sid}", headers=admin).status_code == 200
        assert c.delete(f"/cloud/v1/admin/llm/sources/{sid}", headers=admin).status_code == 404


def test_multi_source_priority_failover_and_usage_source(tmp_path, monkeypatch):
    from kagent.llm import providers

    app, store = _proxy_app(tmp_path)
    store.ensure_machine(MC)
    store.add_credits(MC, 100)
    bad = store.create_llm_source(
        name="坏源-A", provider="openai", base_url="https://bad.example/v1",
        api_key="bad-key", model="bad-model", timeout_s=5, priority=10,
    )
    good = store.create_llm_source(
        name="好源-B", provider="openai", base_url="https://good.example/v1",
        api_key="good-key", model="good-model", timeout_s=5, priority=20,
    )
    calls: list[tuple[str, str | None]] = []

    def fake_complete(self, messages, *, model=None, temperature=0.2, max_tokens=900,
                      json_mode=True, tools=None, tool_choice=None):
        calls.append((self.base_url, model))
        if self.base_url.startswith("https://bad."):
            raise providers.ProviderError("HTTP 503 circuit open")
        return providers.ProviderResult(
            text="来自好源", model=self.model, provider=self.name, latency_ms=3,
            prompt_tokens=3, completion_tokens=4,
        )

    monkeypatch.setattr(providers.OpenAICompatibleProvider, "complete", fake_complete)
    with TestClient(app) as c:
        token = c.post("/cloud/v1/activate", json={"machine_code": MC}).json()["token"]
        h = {"Authorization": f"Bearer {token}"}
        r = c.post("/api/llm/v1/chat/completions", headers=h,
                   json={"messages": [{"role": "user", "content": "hi"}]})
        assert r.status_code == 200, r.text
        body = r.json()
        assert body["x_kagent_source"] == "好源-B"
        assert body["choices"][0]["message"]["content"] == "来自好源"
        assert calls == [("https://bad.example/v1", None), ("https://good.example/v1", None)]
        assert store.get_machine(MC)["balance_tokens"] == 93
        usage = store.usage(MC, 1)[0]
        assert usage["source"] == "好源-B" and usage["total_tokens"] == 7
        # metrics 按来源分开：失败一次、成功一次
        rows = metrics.get_metrics().snapshot()["llm"]["by_key"]
        assert {x["source"] for x in rows} == {"坏源-A", "好源-B"}
        bad_row = next(x for x in rows if x["source"] == "坏源-A")
        assert bad_row["errors"] == 1 and "circuit open" in bad_row["last_error"]

        # 停用坏源，只留好源 → 只调好源
        store.update_llm_source(bad["id"], enabled=False)
        calls.clear()
        r2 = c.post("/api/llm/v1/chat/completions", headers=h,
                    json={"messages": [{"role": "user", "content": "again"}]})
        assert r2.status_code == 200 and calls == [("https://good.example/v1", None)]

        # 全部停用 → 503，不触达上游
        store.update_llm_source(good["id"], enabled=False)
        calls.clear()
        r3 = c.post("/api/llm/v1/chat/completions", headers=h,
                    json={"messages": [{"role": "user", "content": "none"}]})
        assert r3.status_code == 503 and calls == []


def test_multi_source_all_fail_returns_502_with_each_error(tmp_path, monkeypatch):
    from kagent.llm import providers

    app, store = _proxy_app(tmp_path)
    store.ensure_machine(MC)
    store.add_credits(MC, 100)
    store.create_llm_source(
        name="第一源", provider="openai", base_url="https://one.example/v1",
        model="m1", timeout_s=5, priority=1,
    )
    store.create_llm_source(
        name="第二源", provider="openai", base_url="https://two.example/v1",
        model="m2", timeout_s=5, priority=2,
    )

    def fake_complete(self, *a, **k):
        raise providers.ProviderError(f"{self.base_url} 挂了")

    monkeypatch.setattr(providers.OpenAICompatibleProvider, "complete", fake_complete)
    with TestClient(app) as c:
        token = c.post("/cloud/v1/activate", json={"machine_code": MC}).json()["token"]
        r = c.post("/api/llm/v1/chat/completions",
                   headers={"Authorization": f"Bearer {token}"},
                   json={"messages": [{"role": "user", "content": "hi"}]})
        assert r.status_code == 502
        detail = r.json()["detail"]
        assert "所有上游 LLM 来源均失败" in detail
        assert "第一源" in detail and "第二源" in detail
        assert store.get_machine(MC)["balance_tokens"] == 100


def test_seed_sources_from_legacy_single_config(tmp_path, monkeypatch):
    monkeypatch.setenv("KAGENT_LLM_SETTINGS", str(tmp_path / "legacy-llm.json"))
    from kagent.llm import settings_store
    from kagent.cloud.llm_sources import seed_sources_from_legacy

    settings_store.apply_payload({
        "provider": "openai", "base_url": "https://legacy.example/v1",
        "model": "legacy-model", "api_key": "sk-legacy-123456",
    })
    store = CloudStore(tmp_path / "legacy.db")
    assert seed_sources_from_legacy(store) is True
    rows = store.list_llm_sources()
    assert len(rows) == 1 and rows[0]["name"] == "默认上游（旧配置迁移）"
    assert rows[0]["base_url"] == "https://legacy.example/v1"
    assert rows[0]["api_key"] == "sk-legacy-123456"
    assert seed_sources_from_legacy(store) is False  # 幂等，不重复迁移


# ------------------------------------------------- CLIProxyAPI 适配 + 机器码计费边车


def test_cliproxy_mode_routes_to_cliproxy_and_still_bills(tmp_path, monkeypatch):
    monkeypatch.setenv("KAGENT_CLIPROXY_URL", "http://cliproxy.local:8331")
    monkeypatch.setenv("KAGENT_CLIPROXY_KEY", "internal-key")
    monkeypatch.setenv("KAGENT_CLIPROXY_MODEL", "kagent-chat")
    monkeypatch.setenv("KAGENT_CLIPROXY_TIMEOUT_S", "30")
    monkeypatch.setenv("KAGENT_CLOUD_ADMIN_KEY", "admin-test-key")
    admin = {"X-Kagent-Admin-Key": "admin-test-key"}
    from kagent.cloud import cliproxy
    from kagent.llm import providers

    app, store = _proxy_app(tmp_path)
    store.ensure_machine(MC)
    store.add_credits(MC, 100)
    # native 表里放一条不应被使用的脏来源，证明 CLIProxy 模式确实覆盖它
    store.create_llm_source(
        name="native-should-not-run", provider="openai",
        base_url="http://native.example/v1", model="native-model", timeout_s=5,
    )
    calls: list[dict] = []

    def fake_complete(self, messages, *, model=None, temperature=0.2, max_tokens=900,
                      json_mode=True, tools=None, tool_choice=None):
        calls.append({
            "base_url": self.base_url, "api_key": self.api_key, "model": self.model,
            "http_client_shared": self._http_client is cliproxy.shared_client(),
        })
        return providers.ProviderResult(
            text="CLIProxy 回答", model=self.model, provider=self.name, latency_ms=3,
            prompt_tokens=4, completion_tokens=6,
        )

    monkeypatch.setattr(providers.OpenAICompatibleProvider, "complete", fake_complete)
    monkeypatch.setattr(
        providers.OpenAICompatibleProvider, "list_models",
        lambda self: [{"id": "kagent-chat", "owned_by": "cliproxyapi"}],
    )
    with TestClient(app) as c:
        act = c.post("/cloud/v1/activate", json={"machine_code": MC}).json()
        assert act["llm_provider"] == "cliproxy"
        assert act["llm_model"] == "kagent-chat"
        h = {"Authorization": f"Bearer {act['token']}"}

        r = c.post("/api/llm/v1/chat/completions", headers=h,
                   json={"model": "client-ignored", "messages": [{"role": "user", "content": "hi"}]})
        assert r.status_code == 200, r.text
        assert r.json()["x_kagent_source"] == "CLIProxyAPI"
        assert calls == [{
            "base_url": "http://cliproxy.local:8331/v1",
            "api_key": "internal-key",
            "model": "kagent-chat",
            "http_client_shared": True,
        }]
        assert store.get_machine(MC)["balance_tokens"] == 90
        usage = store.usage(MC, 1)[0]
        assert usage["source"] == "CLIProxyAPI"
        assert usage["model"] == "kagent-chat" and usage["total_tokens"] == 10

        ml = c.get("/api/llm/v1/models", headers=h)
        assert ml.status_code == 200 and ml.json()["data"][0]["id"] == "kagent-chat"

        ov = c.get("/cloud/v1/admin/overview", headers=admin).json()
        assert ov["llm"]["relay_mode"] == "cliproxy"
        assert ov["llm"]["cliproxy"]["base_url"] == "http://cliproxy.local:8331/v1"
        assert ov["llm"]["cliproxy"]["model"] == "kagent-chat"
        assert "internal-key" not in json.dumps(ov)
        assert "CLIProxyAPI" in r.text and "internal-key" not in r.text


def test_openai_provider_can_reuse_supplied_http_client():
    import httpx

    from kagent.llm.providers import OpenAICompatibleProvider

    seen: dict = {}

    def handler(request: httpx.Request) -> httpx.Response:
        seen["url"] = str(request.url)
        seen["auth"] = request.headers.get("authorization")
        return httpx.Response(200, json={
            "choices": [{"message": {"role": "assistant", "content": "ok"},
                         "finish_reason": "stop"}],
            "usage": {"prompt_tokens": 2, "completion_tokens": 3},
            "model": "m",
        })

    with httpx.Client(transport=httpx.MockTransport(handler)) as client:
        provider = OpenAICompatibleProvider(
            "https://upstream.test/v1", "sk-shared", "m", timeout=10,
            http_client=client,
        )
        result = provider.complete(
            [{"role": "user", "content": "hi"}], json_mode=False, max_tokens=12,
        )
    assert result.text == "ok" and result.prompt_tokens == 2 and result.completion_tokens == 3
    assert seen["url"] == "https://upstream.test/v1/chat/completions"
    assert seen["auth"] == "Bearer sk-shared"


def test_cliproxy_admin_crud_import_export_over_v8_config(monkeypatch):
    """管理台直接读写 CLIProxyAPI v8 config，且有 ETag 冲突重试。"""
    import httpx

    from kagent.cloud import cliproxy
    from kagent.cloud import cliproxy_admin as ca

    monkeypatch.setenv("KAGENT_CLIPROXY_URL", "http://cp.local:8331")
    monkeypatch.setenv("KAGENT_CLIPROXY_KEY", "client-access-key")
    monkeypatch.setenv("KAGENT_CLIPROXY_MODEL", "kagent-chat")
    monkeypatch.setenv("KAGENT_CLIPROXY_MANAGEMENT_KEY", "management-key")
    state = {
        "entries": [{
            "name": "a", "base-url": "https://a.example/v1",
            "keys": [{"api-key": "sk-aaaa1111"}, {"api-key": "sk-bbbb2222", "weight": 2}],
            "models": [{"name": "a-model", "alias": "kagent-chat"}],
        }],
        "etag_n": 1, "puts": 0, "rejected": 0, "bump_on_next_put": False,
    }

    def handler(request: httpx.Request) -> httpx.Response:
        assert request.headers.get("authorization") == "Bearer management-key"
        path = request.url.path
        if path == "/v8/management/config" and request.method == "GET":
            return httpx.Response(200, headers={"etag": f'"{state["etag_n"]}"'}, json={
                "config-version": 8,
                "api-keys": {"openai-compatibility": state["entries"]},
            })
        if path == "/v8/management/config/api-keys/openai-compatibility" and request.method == "PUT":
            assert request.headers.get("if-match") == f'"{state["etag_n"]}"'
            if state["bump_on_next_put"]:
                state["bump_on_next_put"] = False
                state["etag_n"] += 1
                state["rejected"] += 1
                return httpx.Response(412, json={"error": "precondition_failed"})
            state["entries"] = json.loads(request.content)
            state["puts"] += 1
            state["etag_n"] += 1
            return httpx.Response(200, headers={"etag": f'"{state["etag_n"]}"'},
                                  json={"status": "ok"})
        raise AssertionError(f"unexpected {request.method} {path}")

    with httpx.Client(transport=httpx.MockTransport(handler)) as client:
        monkeypatch.setattr(cliproxy, "shared_client", lambda: client)

        listed = ca.list_upstreams()
        assert [s["name"] for s in listed["sources"]] == ["a"]
        assert listed["sources"][0]["key_count"] == 2
        assert listed["sources"][0]["api_key_masked"] == "sk-****1111"
        assert "sk-aaaa1111" not in json.dumps(listed)

        detail = ca.get_upstream(0)
        assert detail["source"]["keys"][0]["api-key"] == "sk-aaaa1111"

        added = ca.add_upstream({
            "name": "b", "base-url": "https://b.example/v1",
            "keys": [{"api-key": "sk-bbbb3333", "auth_index": "should-drop"}],
            "models": [{"name": "b-model", "alias": "kagent-chat"}],
        })
        assert added["index"] == 1
        assert state["entries"][1]["keys"][0] == {"api-key": "sk-bbbb3333"}

        # 名字冲突在本地检查，不触发写
        before_puts = state["puts"]
        with pytest.raises(ca.ManagementError) as ei:
            ca.add_upstream({
                "name": "a", "base-url": "https://x/v1",
                "keys": [{"api-key": "x"}], "models": [],
            })
        assert ei.value.status_code == 400 and state["puts"] == before_puts

        # 模拟另一写入者刚改了配置文件：第一次 412 → 重读 ETag → 重试成功
        state["bump_on_next_put"] = True
        updated = ca.update_upstream(1, {
            "name": "b", "base-url": "https://b.example/v2", "disabled": True,
            "keys": [{"api-key": "sk-bbbb3333"}],
            "models": [{"name": "b-model", "alias": "kagent-chat"}],
        })
        assert state["rejected"] == 1
        assert updated["source"]["base_url"] == "https://b.example/v2"
        assert updated["source"]["enabled"] is False

        masked = ca.export_upstreams(include_secrets=False)
        assert masked["secrets_included"] is False
        assert masked["sources"][0]["keys"][0]["api-key"] == "sk-****1111"
        assert "sk-aaaa1111" not in json.dumps(masked)
        exported = ca.export_upstreams(include_secrets=True)
        assert exported["sources"][0]["keys"][0]["api-key"] == "sk-aaaa1111"
        assert "auth_index" not in exported["sources"][0]["keys"][0]

        merged = ca.import_upstreams({
            "version": 1, "sources": [
                {"name": "b", "base-url": "https://b.example/v3",
                 "keys": [{"api-key": "sk-bbbb4444"}], "models": []},
                {"name": "c", "base-url": "https://c.example/v1",
                 "keys": [{"api-key": "sk-cccc5555"}],
                 "models": [{"name": "c-model", "alias": "kagent-chat"}]},
            ],
        }, mode="merge")
        assert merged["imported"] == 2 and merged["total"] == 3
        assert [s["name"] for s in merged["sources"]] == ["a", "b", "c"]
        assert merged["sources"][1]["base_url"] == "https://b.example/v3"

        deleted = ca.delete_upstream(0)
        assert deleted["deleted"] == 0
        assert [e["name"] for e in state["entries"]] == ["b", "c"]
        with pytest.raises(ca.ManagementError) as ei:
            ca.get_upstream(99)
        assert ei.value.status_code == 404

        replaced = ca.import_upstreams([{
            "name": "only", "base-url": "https://only/v1",
            "keys": [{"api-key": "sk-only"}], "models": [],
        }], mode="replace")
        assert replaced["total"] == 1 and [s["name"] for s in replaced["sources"]] == ["only"]


def test_cliproxy_admin_endpoint_is_admin_only_and_missing_key_is_502(tmp_path, monkeypatch):
    monkeypatch.setenv("KAGENT_CLOUD_ADMIN_KEY", "admin-test-key")
    monkeypatch.setenv("KAGENT_CLIPROXY_URL", "http://cp.local:8331")
    app, _store = _proxy_app(tmp_path)
    with TestClient(app) as c:
        assert c.get("/cloud/v1/admin/cliproxy/upstreams").status_code == 403
        r = c.get("/cloud/v1/admin/cliproxy/upstreams",
                  headers={"X-Kagent-Admin-Key": "admin-test-key"})
        assert r.status_code == 502
        assert "KAGENT_CLIPROXY_MANAGEMENT_KEY" in r.json()["detail"]


def test_opentdx_proxy_forwards_get_query_and_key_and_blocks_sql(monkeypatch):
    import httpx

    from kagent.cloud import opentdx_proxy as ox

    monkeypatch.setenv("KAGENT_OPENTDX_URL", "http://opentdx.test")
    monkeypatch.setenv("KAGENT_OPENTDX_KEY", "tdx-internal-key")
    monkeypatch.delenv("KAGENT_OPENTDX_ALLOW_SQL", raising=False)
    seen: list[dict] = []

    def handler(request: httpx.Request) -> httpx.Response:
        seen.append({"url": str(request.url), "key": request.headers.get("x-api-key")})
        if request.url.path.endswith("/kline/stream"):
            return httpx.Response(200, headers={"content-type": "text/event-stream"},
                                  content=b"data: hi\n\n")
        return httpx.Response(200, json={"ok": True, "echo": request.url.path})

    async def run():
        mock = httpx.AsyncClient(transport=httpx.MockTransport(handler))
        monkeypatch.setattr(ox, "get_client", lambda: mock)
        app = FastAPI()
        app.include_router(ox.router)
        try:
            async with httpx.AsyncClient(
                transport=httpx.ASGITransport(app=app), base_url="http://test",
            ) as c:
                r = await c.get("/api/opentdx/quotes", params={"code": "SZ 000001", "fields": "HANDICAP"})
                assert r.status_code == 200 and r.json() == {"ok": True, "echo": "/quotes"}
                assert seen[0] == {
                    "url": "http://opentdx.test/quotes?code=SZ+000001&fields=HANDICAP",
                    "key": "tdx-internal-key",
                }
                blocked = await c.get("/api/opentdx/sql", params={"q": "select 1"})
                assert blocked.status_code == 403 and len(seen) == 1
                streamed = await c.get("/api/opentdx/kline/stream?market=SZ&code=000001")
                assert streamed.status_code == 200
                assert streamed.headers["content-type"].startswith("text/event-stream")
                assert "data: hi" in streamed.text
        finally:
            await mock.aclose()

    asyncio.run(run())


def test_opentdx_proxy_disabled_returns_503(monkeypatch):
    import httpx

    from kagent.cloud import opentdx_proxy as ox

    monkeypatch.delenv("KAGENT_OPENTDX_URL", raising=False)
    app = FastAPI()
    app.include_router(ox.router)

    async def run():
        async with httpx.AsyncClient(
            transport=httpx.ASGITransport(app=app), base_url="http://test",
        ) as c:
            r = await c.get("/api/opentdx/health")
            assert r.status_code == 503
            assert "KAGENT_OPENTDX_URL" in r.json()["detail"]

    asyncio.run(run())
