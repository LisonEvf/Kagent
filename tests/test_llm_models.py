"""获取可用模型（OpenAI 兼容 GET /models）测试：本地假服务器 + 端点。"""

from __future__ import annotations

import json
import threading
from http.server import BaseHTTPRequestHandler, HTTPServer

import pytest

from kagent.llm.providers import OpenAICompatibleProvider, ProviderError
from kagent.llm.settings_store import merge_payload


class _Handler(BaseHTTPRequestHandler):
    payload: dict = {"data": [{"id": "m-b"}, {"id": "m-a", "owned_by": "vendor"}]}
    status = 200

    def do_GET(self):  # noqa: N802
        if not self.path.endswith("/models"):
            self.send_response(404)
            self.end_headers()
            return
        body = json.dumps(self.payload).encode()
        self.send_response(self.status)
        self.send_header("Content-Type", "application/json")
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)

    def log_message(self, *args):  # noqa: D401 - 静默
        return


@pytest.fixture()
def server():
    srv = HTTPServer(("127.0.0.1", 0), _Handler)
    t = threading.Thread(target=srv.serve_forever, daemon=True)
    t.start()
    yield f"http://127.0.0.1:{srv.server_port}/v1"
    srv.shutdown()


def test_list_models_openai_format(server):
    p = OpenAICompatibleProvider(server, "k", "m")
    models = p.list_models()
    assert [m["id"] for m in models] == ["m-a", "m-b"]   # 排序稳定
    assert models[0]["owned_by"] == "vendor"


def test_list_models_llamacpp_format(server, monkeypatch):
    monkeypatch.setattr(_Handler, "payload", {"models": [{"name": "ornith"}]})
    models = OpenAICompatibleProvider(server, "", "").list_models()
    assert models == [{"id": "ornith", "owned_by": ""}]


def test_list_models_http_error(server, monkeypatch):
    monkeypatch.setattr(_Handler, "status", 401)
    with pytest.raises(ProviderError) as exc:
        OpenAICompatibleProvider(server, "bad", "m").list_models()
    assert "401" in str(exc.value)


def test_list_models_bad_json(server, monkeypatch):
    monkeypatch.setattr(_Handler, "payload", {"weird": True})
    assert OpenAICompatibleProvider(server, "", "").list_models() == []


def test_merge_payload_allows_empty_model_when_listing(monkeypatch):
    monkeypatch.setattr(
        "kagent.llm.settings_store.effective",
        lambda: type("E", (), {"llm_provider": "openai", "llm_base_url": "http://x/v1",
                               "llm_model": "", "llm_api_key": "", "llm_request_timeout_s": 20,
                               "llm_max_output_tokens": 900, "llm_temperature": 0.2,
                               "llm_gateway_url": "", "llm_gateway_auth_token": ""})(),
    )
    merged = merge_payload({"provider": "openai", "base_url": "http://x/v1"}, require_model=False)
    assert merged["llm_model"] == ""
    with pytest.raises(ValueError):
        merge_payload({"provider": "openai", "base_url": "http://x/v1"})


# --------------------------------------------------------------- API 端点

def test_api_llm_models_ok(monkeypatch):
    from kagent.live import api as live_api

    class FakeProvider:
        name = "openai"

        def list_models(self):
            return [{"id": "ornith", "owned_by": "llamacpp"}]

        def _models_endpoint(self):
            return "http://127.0.0.1:11232/v1/models"

    monkeypatch.setattr("kagent.llm.providers.build_provider", lambda cfg: FakeProvider())
    body = live_api.llm_models(live_api.LlmModelsBody(
        provider="openai", base_url="http://127.0.0.1:11232/v1"))
    assert body["ok"] is True
    assert body["count"] == 1 and body["models"][0]["id"] == "ornith"
    assert body["endpoint"].endswith("/v1/models")


def test_api_llm_models_provider_error(monkeypatch):
    from kagent.live import api as live_api

    class BadProvider:
        name = "openai"

        def list_models(self):
            raise ProviderError("GET /models HTTP 404")

    monkeypatch.setattr("kagent.llm.providers.build_provider", lambda cfg: BadProvider())
    body = live_api.llm_models(live_api.LlmModelsBody(
        provider="openai", base_url="http://127.0.0.1:11232/v1"))
    assert body["ok"] is False and "404" in body["error"]


def test_api_llm_models_offline():
    from kagent.live import api as live_api

    body = live_api.llm_models(live_api.LlmModelsBody(provider="offline"))
    assert body["ok"] is False and "offline" in body["error"]
