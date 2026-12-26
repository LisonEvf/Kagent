"""LLM 设置（UI 换模型）测试：合并校验 / 落盘 / 掩码 / 热切换 / API 路由。

全部离线：覆盖文件指到 tmp_path，provider 用 fake，不访问任何外部服务。
"""

from __future__ import annotations

import json

import pytest

from kagent.llm import settings_store
from kagent.llm.providers import ProviderResult


@pytest.fixture(autouse=True)
def temp_settings(tmp_path, monkeypatch):
    p = tmp_path / "llm.json"
    monkeypatch.setenv("KAGENT_LLM_SETTINGS", str(p))
    yield p
    if p.exists():
        p.unlink()


# --------------------------------------------------------------- 校验与落盘

def test_merge_requires_base_and_model_for_openai():
    with pytest.raises(ValueError, match="base_url"):
        settings_store.merge_payload({"provider": "openai", "model": "gpt-4o-mini"})
    with pytest.raises(ValueError, match="model"):
        settings_store.merge_payload({"provider": "openai", "base_url": "https://x/v1"})


def test_merge_rejects_bad_url_and_ranges():
    with pytest.raises(ValueError, match="http"):
        settings_store.merge_payload({"provider": "openai", "base_url": "api.x.com/v1", "model": "m"})
    with pytest.raises(ValueError, match="temperature"):
        settings_store.merge_payload({"provider": "openai", "base_url": "https://x/v1",
                                      "model": "m", "temperature": 3})
    with pytest.raises(ValueError, match="timeout_s"):
        settings_store.merge_payload({"provider": "offline", "timeout_s": 1})
    with pytest.raises(ValueError, match="provider"):
        settings_store.merge_payload({"provider": "nope"})


def test_merge_allows_default_and_high_max_tokens():
    from kagent.config import settings

    default = settings.llm_max_output_tokens
    merged = settings_store.merge_payload({"provider": "offline", "max_tokens": default})
    assert merged["llm_max_output_tokens"] == default
    assert settings_store.merge_payload(
        {"provider": "offline", "max_tokens": 65536})["llm_max_output_tokens"] == 65536
    with pytest.raises(ValueError, match="max_tokens"):
        settings_store.merge_payload({"provider": "offline", "max_tokens": 65537})


def test_apply_persists_and_masks_key(temp_settings):
    merged = settings_store.apply_payload({
        "provider": "openai", "base_url": "https://api.deepseek.com/v1",
        "api_key": "sk-abcdefgh1234", "model": "deepseek-chat",
    })
    assert merged["llm_provider"] == "openai"
    assert temp_settings.exists()
    assert json.loads(temp_settings.read_text(encoding="utf-8"))["llm_model"] == "deepseek-chat"

    pub = settings_store.public_config()
    assert pub["has_api_key"] is True
    assert pub["api_key_masked"] == "sk-****1234"
    assert "sk-abcdefgh1234" not in json.dumps(pub, ensure_ascii=False)
    assert pub["source"] == "runtime"


def test_empty_key_keeps_previous_and_clear_works():
    settings_store.apply_payload({"provider": "openai", "base_url": "https://x/v1",
                                  "api_key": "sk-keepme0001", "model": "m"})
    settings_store.apply_payload({"provider": "openai", "base_url": "https://x/v1",
                                  "api_key": "", "model": "m2"})
    assert settings_store.effective().llm_api_key == "sk-keepme0001"
    assert settings_store.effective().llm_model == "m2"

    settings_store.apply_payload({"provider": "openai", "base_url": "https://x/v1",
                                  "clear_api_key": True, "model": "m2"})
    assert settings_store.effective().llm_api_key == ""


def test_offline_clears_endpoint_and_key():
    settings_store.apply_payload({"provider": "openai", "base_url": "https://x/v1",
                                  "api_key": "sk-1", "model": "m"})
    settings_store.apply_payload({"provider": "offline"})
    eff = settings_store.effective()
    assert eff.llm_provider == "offline"
    assert eff.llm_api_key == "" and eff.llm_base_url == ""


def test_reset_to_env_removes_override(temp_settings):
    settings_store.apply_payload({"provider": "openai", "base_url": "https://x/v1",
                                  "api_key": "k", "model": "m"})
    assert temp_settings.exists()
    settings_store.reset_to_env()
    assert not temp_settings.exists()
    assert settings_store.public_config()["runtime_override"] is False


def test_effective_override_wins_over_env(monkeypatch):
    monkeypatch.setattr(settings_store.settings, "llm_model", "env-model")
    settings_store.apply_payload({"provider": "openai", "base_url": "https://x/v1",
                                  "model": "ui-model"})
    assert settings_store.effective().llm_model == "ui-model"


# --------------------------------------------------------------- API

@pytest.fixture()
def client(monkeypatch):
    from fastapi.testclient import TestClient

    from kagent.api.app import create_app
    from kagent.api.event_bus import EventBus
    from kagent.live import api as live_api
    from kagent.memory.store import InMemoryMemoryStore
    from tests.test_live_v2 import StubService

    monkeypatch.setattr(live_api, "_service", StubService())
    live_api._cache.clear()
    live_api._narrative.clear()
    live_api._narrative_fail.clear()
    return TestClient(create_app(InMemoryMemoryStore(), EventBus()))


def test_api_get_config(client):
    body = client.get("/api/v2/llm/config").json()
    assert body["config"]["provider"] == "offline"
    assert isinstance(body["presets"], list) and len(body["presets"]) >= 8
    assert {p["id"] for p in body["presets"]} >= {"deepseek", "openai", "ollama", "gateway", "offline"}
    assert "provider" in body["narrator"]


def test_api_put_config_applies_and_resets(client):
    r = client.put("/api/v2/llm/config", json={
        "provider": "openai", "base_url": "https://api.deepseek.com/v1",
        "api_key": "sk-test-9999", "model": "deepseek-chat", "temperature": 0.2,
    })
    assert r.status_code == 200
    body = r.json()
    assert body["ok"] is True
    assert body["config"]["provider"] == "openai"
    assert body["config"]["api_key_masked"] == "sk-****9999"
    assert body["effective"]["llm_model"] == "deepseek-chat"

    again = client.get("/api/v2/llm/config").json()["config"]
    assert again["provider"] == "openai" and again["runtime_override"] is True

    # 恢复默认
    reset = client.post("/api/v2/llm/reset").json()
    assert reset["ok"] is True and reset["config"]["provider"] == "offline"


def test_api_put_config_rejects_invalid(client):
    r = client.put("/api/v2/llm/config", json={"provider": "openai", "model": "m"})
    assert r.status_code == 400
    assert "base_url" in r.json()["detail"]


def test_api_llm_test_ok_and_error(client, monkeypatch):
    from kagent.llm import providers

    class Fake:
        name = "openai"
        model = "fake-model"

        def complete(self, messages, **kw):
            return ProviderResult(text="可用", model="fake-model", provider="openai", latency_ms=12)

    monkeypatch.setattr(providers, "build_provider", lambda cfg=None: Fake())
    ok = client.post("/api/v2/llm/test", json={
        "provider": "openai", "base_url": "https://x/v1", "api_key": "k", "model": "m",
    }).json()
    assert ok["ok"] is True and ok["latency_ms"] == 12 and ok["sample"] == "可用"

    class Boom:
        name = "openai"
        model = "m"

        def complete(self, *a, **kw):
            raise providers.ProviderError("401 invalid api key")

    monkeypatch.setattr(providers, "build_provider", lambda cfg=None: Boom())
    bad = client.post("/api/v2/llm/test", json={
        "provider": "openai", "base_url": "https://x/v1", "api_key": "bad", "model": "m",
    }).json()
    assert bad["ok"] is False and "401" in bad["error"]


def test_api_llm_test_offline(client):
    body = client.post("/api/v2/llm/test", json={"provider": "offline"}).json()
    assert body["ok"] is False and "offline" in body["error"]


def test_api_llm_test_reports_empty_output(client, monkeypatch):
    from kagent.llm import providers

    class Empty:
        name = "openai"
        model = "m"

        def complete(self, *a, **kw):
            return ProviderResult(text="", model="m", provider="openai",
                                  latency_ms=5, finish_reason="length")

    monkeypatch.setattr(providers, "build_provider", lambda cfg=None: Empty())
    body = client.post("/api/v2/llm/test", json={
        "provider": "openai", "base_url": "https://x/v1", "api_key": "k", "model": "m",
    }).json()
    assert body["ok"] is False
    assert body["failure"] == "TRUNCATED"


def test_llm_runtime_reset_reloads_all_singletons(monkeypatch):
    import kagent.live.api  # noqa: F401 - 先完成 api 的循环导入
    from kagent.live import api_llm, narrator, rotation, stock_analyst

    called: dict = {}
    monkeypatch.setattr(narrator, "reset_narrator",
                        lambda: called.setdefault("narrator", True))
    monkeypatch.setattr(api_llm, "get_analyst", lambda: None)

    class Stock:
        def reload_provider(self):
            called["stock"] = True

    monkeypatch.setattr(stock_analyst, "get_analyst", lambda: Stock())
    rotation._analyst = object()
    api_llm._reset_llm_runtime()
    assert called.get("narrator") is True
    assert called.get("stock") is True
    assert rotation._analyst is None


def test_api_regenerate_clears_cache(client):
    client.get("/api/v2/bootstrap")
    body = client.post("/api/v2/llm/regenerate").json()
    assert body["ok"] is True
    assert isinstance(body["scheduled"], bool)
