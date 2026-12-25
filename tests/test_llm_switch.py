"""LLM 接口可插拔测试：provider 选择 / OpenAI 兼容请求形状 / 叙述校验与降级。

全部离线：
- provider 选择与请求形状用 fake httpx；
- 叙述校验用 FakeProvider（不发网络请求）；
- 只校验「换接口」这一层，不测具体模型能力。
"""

from __future__ import annotations

import json
from types import SimpleNamespace

import pytest

from kagent.live.judgements import build_judgements
from kagent.live.narrator import (
    JudgementNarrator,
    build_allowed_numbers,
    build_facts,
    check_numbers,
)
from kagent.llm.providers import (
    GatewayProvider,
    OfflineProvider,
    OpenAICompatibleProvider,
    ProviderError,
    ProviderResult,
    build_provider,
    strip_code_fence,
)
from tests.test_live_v2 import make_snapshot


# --------------------------------------------------------------- provider 选择

def cfg(**kw):
    base = dict(llm_provider="offline", llm_base_url="", llm_api_key="", llm_model="deepseek-chat",
                llm_gateway_url="http://localhost:8000", llm_gateway_auth_token="",
                llm_request_timeout_s=20.0, llm_default_model="deepseek-chat")
    base.update(kw)
    return SimpleNamespace(**base)


def test_provider_modes():
    assert build_provider(cfg()).name == "offline"
    assert build_provider(cfg(llm_provider="offline")).name == "offline"

    p = build_provider(cfg(llm_provider="openai", llm_base_url="https://api.deepseek.com/v1",
                           llm_api_key="sk-test", llm_model="deepseek-chat"))
    assert isinstance(p, OpenAICompatibleProvider) and p.name == "openai"

    # openai 但没 base_url → 安全降级
    assert build_provider(cfg(llm_provider="openai", llm_api_key="sk-test")).name == "offline"

    g = build_provider(cfg(llm_provider="gateway"))
    assert isinstance(g, GatewayProvider) and g.name == "gateway"


def test_provider_auto_prefers_key_then_gateway():
    assert build_provider(cfg(llm_provider="auto", llm_base_url="https://x/v1",
                              llm_api_key="sk")).name == "openai"
    assert build_provider(cfg(llm_provider="auto")).name == "gateway"
    no_gateway = cfg(llm_provider="auto", llm_gateway_url="")
    assert build_provider(no_gateway).name == "offline"


def test_offline_provider_raises_instead_of_faking():
    with pytest.raises(ProviderError):
        OfflineProvider().complete([{"role": "user", "content": "hi"}])


# --------------------------------------------------------------- OpenAI 兼容请求

class _FakeResponse:
    def __init__(self, status_code: int, payload: dict | str):
        self.status_code = status_code
        self._payload = payload
        self.text = json.dumps(payload, ensure_ascii=False) if isinstance(payload, dict) else payload

    def json(self):
        if isinstance(self._payload, str):
            raise ValueError("not json")
        return self._payload

    def raise_for_status(self):
        if self.status_code >= 400:
            import httpx

            req = httpx.Request("POST", "http://x/chat/completions")
            raise httpx.HTTPStatusError("bad", request=req,
                                        response=httpx.Response(self.status_code, request=req,
                                                                text=self.text))


class _FakeClient:
    calls: list[dict] = []
    response: _FakeResponse | None = None

    def __init__(self, *a, **kw):
        pass

    def __enter__(self):
        return self

    def __exit__(self, *exc):
        return False

    def post(self, url, json=None, headers=None):
        _FakeClient.calls.append({"url": url, "json": json, "headers": headers})
        assert _FakeClient.response is not None
        return _FakeClient.response


def test_openai_compatible_request_shape(monkeypatch):
    import httpx

    monkeypatch.setattr(httpx, "Client", _FakeClient)
    _FakeClient.calls = []
    _FakeClient.response = _FakeResponse(200, {
        "model": "deepseek-chat",
        "choices": [{"message": {"content": '```json\n{"a":1}\n```'}}],
        "usage": {"total_tokens": 12},
    })

    p = OpenAICompatibleProvider("https://api.deepseek.com/v1", "sk-abc", "deepseek-chat", 10)
    res = p.complete([{"role": "user", "content": "hi"}], temperature=0.2, max_tokens=50)
    assert res.text == '{"a":1}'          # 去掉了 code fence
    assert res.provider == "openai" and res.model == "deepseek-chat"

    call = _FakeClient.calls[0]
    assert call["url"] == "https://api.deepseek.com/v1/chat/completions"
    assert call["headers"]["Authorization"] == "Bearer sk-abc"
    assert call["json"]["model"] == "deepseek-chat"
    assert call["json"]["temperature"] == 0.2
    assert call["json"]["max_tokens"] == 50
    assert call["json"]["response_format"] == {"type": "json_object"}


def test_openai_provider_http_error_becomes_provider_error(monkeypatch):
    import httpx

    monkeypatch.setattr(httpx, "Client", _FakeClient)
    _FakeClient.calls = []
    _FakeClient.response = _FakeResponse(401, {"error": "invalid api key"})
    p = OpenAICompatibleProvider("https://x/v1", "bad", "m")
    with pytest.raises(ProviderError) as ei:
        p.complete([{"role": "user", "content": "hi"}])
    assert "401" in str(ei.value)


def test_strip_code_fence():
    assert strip_code_fence('```json\n{"a":1}\n```') == '{"a":1}'
    assert strip_code_fence('{"a":1}') == '{"a":1}'


# --------------------------------------------------------------- 叙述器

class FakeProvider:
    """可控的 provider：返回预设文本。"""

    def __init__(self, text: str):
        self.text = text
        self.calls = 0
        self.name = "fake"
        self.model = "fake-model"

    def complete(self, messages, *, model=None, temperature=0.2, max_tokens=900, json_mode=True):
        self.calls += 1
        return ProviderResult(text=self.text, model=self.model, provider=self.name, latency_ms=1)


def valid_payload(cards, overrides: dict | None = None) -> str:
    items = []
    for c in cards:
        items.append({
            "id": c["id"],
            # 叙述器只能改措辞/语气，不能把模板的方向改反。用同一份模板
            # 方向词做标题，避免测试自己构造“所有卡都是抱团”的旧幻觉输入。
            "title": c["title"][:40],
            "claim": "涨停 534 家、成交 20,173 亿元，科创50 +15.07%，判断挂起待验证。",
            "when_trigger": "09:45 科创50 放量 +15.07%，量能 1.36 倍。",
            "why": "① 涨停 534 家；② 成交 20,173 亿元；③ 科创50 +15.07%。",
            "how": "下一交易日 09:15 看高开家数，若低于四成则证伪。",
        })
    if overrides:
        for it in items:
            it.update(overrides)
    return json.dumps({"judgements": items}, ensure_ascii=False)


def test_number_guard():
    facts = build_facts(make_snapshot())
    allowed = build_allowed_numbers(facts)
    ok, bad = check_numbers(["涨停 534 家，成交 20,173 亿，科创50 +15.07%"], allowed)
    assert ok, bad
    ok, bad = check_numbers(["涨停 9999 家"], allowed)
    assert not ok and "9999" in bad


def test_narrator_applies_valid_output():
    snap = make_snapshot()
    cards = build_judgements(snap)
    narrator = JudgementNarrator(FakeProvider(valid_payload(cards)))
    res = narrator.enrich(snap, cards)
    assert res["ok"] is True
    assert len(res["cards"]) == 5   # A3 起含轮动卡（J-05），随 cards 数量走
    assert res["meta"]["provider"] == "fake"
    # 只改文本，不改判定相关字段
    assert cards[0]["status"] == "SUSPENDED"
    assert cards[0]["rules"]


def test_narrator_rejects_fabricated_number():
    snap = make_snapshot()
    cards = build_judgements(snap)
    payload = valid_payload(cards, {"claim": "涨停 9999 家，主线确立。"})
    res = JudgementNarrator(FakeProvider(payload)).enrich(snap, cards)
    assert res["ok"] is False
    assert res["meta"]["reason"].startswith("numbers:")


def test_narrator_rejects_forbidden_words():
    snap = make_snapshot()
    cards = build_judgements(snap)
    payload = valid_payload(cards, {"how": "下一交易日直接买入，满仓。"})
    res = JudgementNarrator(FakeProvider(payload)).enrich(snap, cards)
    assert res["ok"] is False
    assert "禁止词" in res["meta"]["reason"]


def test_narrator_rejects_bad_schema():
    snap = make_snapshot()
    cards = build_judgements(snap)
    res = JudgementNarrator(FakeProvider('{"judgements": [{"id": "J-20260101-99"}]}')).enrich(snap, cards)
    assert res["ok"] is False
    assert res["meta"]["reason"].startswith("schema:")

    res = JudgementNarrator(FakeProvider("not json")).enrich(snap, cards)
    assert res["ok"] is False
    assert "不是 JSON" in res["meta"]["reason"]


def test_narrator_offline_and_provider_error_are_safe():
    snap = make_snapshot()
    cards = build_judgements(snap)

    res = JudgementNarrator(OfflineProvider()).enrich(snap, cards)
    assert res["ok"] is False and res["meta"]["reason"] == "offline"

    class Boom:
        name = "boom"
        model = "m"

        def complete(self, *a, **kw):
            raise ProviderError("connection refused")

    res = JudgementNarrator(Boom()).enrich(snap, cards)
    assert res["ok"] is False
    assert res["meta"]["reason"].startswith("provider_error")


def test_build_judgements_keeps_verdict_fields_when_llm_applied():
    snap = make_snapshot()
    template = build_judgements(snap)
    narrator = JudgementNarrator(FakeProvider(valid_payload(template)))
    cards = build_judgements(snap, narrator)

    assert cards[0]["narrative_source"] == "llm"
    assert cards[0]["fallback_used"] is False
    assert cards[0]["llm"]["provider"] == "fake"
    # 数值与判定不受 LLM 影响
    assert cards[0]["confidence"] == template[0]["confidence"]
    assert cards[0]["rules"] == template[0]["rules"]
    assert cards[0]["falsify"] == template[0]["falsify"]
    assert cards[0]["metrics"] == template[0]["metrics"]
    # 文本被替换（但方向仍与模板一致，见 valid_payload）
    assert cards[0]["title"] == template[0]["title"]
    assert cards[0]["claim"].startswith("涨停 534 家")


def test_build_judgements_falls_back_when_narrator_fails():
    snap = make_snapshot()
    template = build_judgements(snap)
    narrator = JudgementNarrator(FakeProvider("not json"))
    cards = build_judgements(snap, narrator)
    assert cards[0]["narrative_source"] == "template"
    assert cards[0]["fallback_used"] is True
    assert cards[0]["title"] == template[0]["title"]
    assert cards[0]["llm"]["reason"].startswith("schema:")


def test_narrator_cache_by_day():
    snap = make_snapshot()
    cards = build_judgements(snap)
    provider = FakeProvider(valid_payload(cards))
    narrator = JudgementNarrator(provider)
    first = narrator.enrich(snap, cards)
    second = narrator.enrich(snap, cards)
    assert provider.calls == 1          # 第二次命中缓存
    assert second["ok"] and second["meta"]["cached"] is True
    assert second["cards"]["J-20261127-01"]["title"] == first["cards"]["J-20261127-01"]["title"]


# --------------------------------------------------------------- API 接线

def test_api_narrative_endpoint(monkeypatch):
    from fastapi.testclient import TestClient

    from kagent.api.app import create_app
    from kagent.api.event_bus import EventBus
    from kagent.live import api as live_api
    from kagent.memory.store import InMemoryMemoryStore
    from tests.test_live_v2 import StubService

    fake = JudgementNarrator(FakeProvider("{}"))
    monkeypatch.setattr(live_api, "_service", StubService())
    monkeypatch.setattr(live_api, "get_narrator", lambda: fake)
    live_api._cache.clear()
    live_api._narrative.clear()
    live_api._narrative_fail.clear()

    client = TestClient(create_app(InMemoryMemoryStore(), EventBus()))
    body = client.get("/api/v2/bootstrap").json()
    assert body["meta"]["narrative"]["source"] == "template"
    assert body["meta"]["narrative"]["enabled"] is True

    info = client.get("/api/v2/narrative").json()
    assert info["provider"]["provider"] == "fake"
    assert info["enabled"] is True
