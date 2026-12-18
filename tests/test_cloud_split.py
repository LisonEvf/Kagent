"""前后端第二轮拆分：云端只有行情 + LLM 转发 + 控制面；客户端拿 token 调代理。"""

from __future__ import annotations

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


def test_client_cloud_activation_and_local_llm_pointer(tmp_path, monkeypatch):
    import httpx

    import kagent.client_cloud as cc

    captured = {}

    class Resp:
        status_code = 200
        def json(self):
            return {"ok": True, "machine_code": MC, "token": "tok-abc",
                    "llm_model": "server-model", "llm_provider": "openai",
                    "balance_tokens": 7, "used_tokens": 3}

    def fake_post(url, json, timeout):
        captured["url"] = url
        captured["json"] = json
        return Resp()

    monkeypatch.setattr(httpx, "post", fake_post)
    monkeypatch.setenv("KAGENT_LLM_SETTINGS", str(tmp_path / "llm.json"))
    try:
        sess = cc.activate_session("http://gw.example/", MC, app_version="0.1")
        assert captured["url"] == "http://gw.example/cloud/v1/activate"
        assert captured["json"]["machine_code"] == MC
        assert sess.token == "tok-abc" and sess.llm_model == "server-model"
        cc.apply_session_llm_settings(sess)
        from kagent.llm import settings_store

        ov = settings_store.load_override()
        assert ov["llm_provider"] == "openai"
        assert ov["llm_base_url"] == "http://gw.example/api/llm/v1"
        assert ov["llm_api_key"] == "tok-abc"
        assert ov["llm_model"] == "server-model"
        assert ov["llm_gateway_url"] == "http://gw.example"
        assert ov["llm_gateway_auth_token"] == "tok-abc"
        # 旧 LLMClient 也必须读运行时覆盖（否则仍打默认 localhost:8000）
        import kagent.llm.client as lc

        monkeypatch.setattr(lc, "build_provider", lambda *a, **k: object())
        client = lc.LLMClient()
        assert client.gateway_url == "http://gw.example"
        assert client.auth_token == "tok-abc"
        assert client.default_model == "server-model"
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
