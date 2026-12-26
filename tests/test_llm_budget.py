"""统一 LLM 输出预算的回归：必须跟随运行时配置，不再各写各的封顶值。"""

from __future__ import annotations

from types import SimpleNamespace

from kagent.llm.budget import resolve_output_budget


def _cfg(**over):
    base = {
        "llm_max_output_tokens": 4096,
        "llm_reasoning_mode": "off",
        "llm_model": "fake-model",
    }
    base.update(over)
    return SimpleNamespace(**base)


def test_budget_follows_runtime_and_keeps_minimum():
    assert resolve_output_budget(_cfg(llm_max_output_tokens=6000), minimum=400) == 6000
    assert resolve_output_budget(_cfg(llm_max_output_tokens=200), minimum=400) == 400


def test_budget_override_wins():
    assert resolve_output_budget(_cfg(llm_max_output_tokens=6000), override=777) == 777


def test_budget_reasoning_floor():
    auto = _cfg(llm_max_output_tokens=4000, llm_reasoning_mode="auto")
    assert resolve_output_budget(auto, model="deepseek-reasoner") == 8000
    assert resolve_output_budget(auto, model="deepseek-chat") == 4000
    forced = _cfg(llm_max_output_tokens=4000, llm_reasoning_mode="on")
    assert resolve_output_budget(forced, model="whatever") == 8000
    off = _cfg(llm_max_output_tokens=4000, llm_reasoning_mode="off")
    assert resolve_output_budget(off, model="deepseek-reasoner") == 4000


def test_llm_client_default_budget_follows_runtime_settings(tmp_path, monkeypatch):
    monkeypatch.setenv("KAGENT_LLM_SETTINGS", str(tmp_path / "llm.json"))
    from kagent.llm import settings_store
    from kagent.llm.client import LLMClient

    monkeypatch.setattr(settings_store.settings, "llm_max_output_tokens", 4321)
    monkeypatch.setattr(settings_store.settings, "llm_model", "deepseek-chat")
    monkeypatch.setattr(settings_store.settings, "llm_provider", "offline")
    client = LLMClient(gateway_url="")
    assert client.max_tokens == 4321

    seen: dict = {}

    class Adapter:
        def complete(self, model, context, options):
            seen.update(options)
            return '{"ok": true}'

    client._provider = Adapter()
    client.invoke("P_UNIT_BUDGET", "v1", [{"role": "user", "content": "hi"}])
    assert seen["max_tokens"] == 4321
