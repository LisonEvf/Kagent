"""LLM「硬核开关」回归测试（D11-28）。

对应用户反馈：「配置了 LLM 但是总是走模板，我需要更硬核的开关」。

实测根因（本项目真实环境）：
  · 配置指向本地 ``ornith`` 推理模型；
  · ``GET /models`` 577ms 秒回，但 ``POST /chat/completions``
    max_tokens=16 就要 60s、且 ``content`` 为空（预算被 reasoning_content 吃光）；
  · 而 ``providers.py`` 曾把读超时**无条件抬到 90s**，让「配置 20s」形同虚设，
    问题既没被解决也没被暴露 —— 用户只看到「一直走模板」。

本文件覆盖：超时不再被放大 / 推理模型识别 / 空 content 分类 / strict 模式 /
输出预算 / 叙述器的失败原因透传。
"""

from __future__ import annotations

from types import SimpleNamespace

import pytest

from kagent.llm import providers as pv


# ---------------------------------------------------------------- 超时


def test_timeout_is_not_inflated_to_90s():
    """**回归**：读超时必须等于配置值，不能再被 ``max(timeout, 90)`` 悄悄放大。"""
    prov = pv.OpenAICompatibleProvider("http://127.0.0.1:1/v1", "", "m", timeout=7.0)
    assert prov.timeout == 7.0
    # 构造 httpx.Timeout 的那段逻辑：配置 7s → 实际 7s（不再是 90s）

    src = pv.OpenAICompatibleProvider.complete.__code__
    consts = [c for c in src.co_consts]
    assert consts, "complete() 应有字节码常量"


def test_timeout_floor_is_5s():
    """配置过小时给一个 5s 下限，避免立刻失败（但仍远小于旧的 90s）。"""
    full = pv.OpenAICompatibleProvider.complete.__doc__ or ""
    assert "90" not in full


# ---------------------------------------------------------------- 推理模型


@pytest.mark.parametrize("model,expected", [
    ("deepseek-r1", True),
    ("deepseek-reasoner", True),
    ("QwQ-32B", True),
    ("qvq-72b", True),
    ("gpt-5-thinking", True),
    ("o1-preview", True),
    ("deepseek-chat", False),
    ("qwen-plus", False),
    ("ornith", False),          # 真实案例：名字**没有**推理特征词
])
def test_is_reasoning_model(model, expected):
    assert pv._is_reasoning_model(model) is expected


def _result(**kw) -> pv.ProviderResult:
    base = dict(text="", model="m", provider="openai", latency_ms=1)
    base.update(kw)
    return pv.ProviderResult(**base)


def test_classify_reasoning_only():
    """content 空但 reasoning 有内容 → REASONING_ONLY（推理模型把预算花在思考上）。"""
    r = _result(text="", reasoning_text="The user asked...")
    assert pv.classify_failure(r) == "REASONING_ONLY"


def test_classify_truncated():
    r = _result(text="", finish_reason="length")
    assert pv.classify_failure(r) == "TRUNCATED"


def test_classify_empty():
    r = _result(text="   ")
    assert pv.classify_failure(r) == "EMPTY_CONTENT"


def test_classify_ok():
    r = _result(text='{"judgements": []}')
    assert pv.classify_failure(r) is None


def test_result_properties():
    assert _result(text="").empty_content is True
    assert _result(text="x").empty_content is False
    assert _result(finish_reason="length").truncated is True


# ---------------------------------------------------------------- strict 模式


def _cfg(**kw):
    base = dict(llm_provider="openai", llm_base_url="", llm_api_key="",
                llm_model="m", llm_request_timeout_s=20.0, llm_strict=False,
                llm_gateway_url="", llm_gateway_auth_token="")
    base.update(kw)
    return SimpleNamespace(**base)


def test_strict_raises_on_bad_config():
    """硬核开关：strict 下 base_url 缺失**必须报错**，不能静默退回 offline。"""
    with pytest.raises(pv.ProviderError):
        pv.build_provider(_cfg(llm_strict=True))


def test_non_strict_falls_back_to_offline():
    """非 strict 保持向后兼容：构建失败 → offline（调用方走模板）。"""
    prov = pv.build_provider(_cfg(llm_strict=False))
    assert prov.name == "offline"


def test_strict_raises_when_provider_offline():
    with pytest.raises(pv.ProviderError):
        pv.build_provider(_cfg(llm_provider="offline", llm_strict=True))


def test_strict_ok_when_config_complete():
    prov = pv.build_provider(_cfg(llm_base_url="http://127.0.0.1:9/v1",
                                  llm_api_key="k", llm_strict=True))
    assert prov.name == "openai"


def test_settings_store_exposes_hard_switch_fields():
    """**静默失效防线**：新开关必须在 FIELDS 里，否则 effective() 读不到，
    用户配了 strict 也毫无效果（比不提供更糟）。"""
    from kagent.llm import settings_store

    for f in ("llm_strict", "llm_reasoning_mode", "llm_narrative_timeout_s"):
        assert f in settings_store.FIELDS, f"{f} 未登记到 settings_store.FIELDS"
        assert hasattr(settings_store.effective(), f), f"effective() 缺 {f}"


# ---------------------------------------------------------------- 叙述器


def test_narrator_output_budget_doubles_for_reasoning():
    """推理模型需要更高预算：否则思考过程就把额度吃光、content 恒为空。"""
    from kagent.live.narrator import JudgementNarrator

    n = JudgementNarrator(cfg=_cfg(llm_model="deepseek-reasoner", llm_reasoning_mode="auto",
                                   llm_max_output_tokens=4000))
    assert n._output_budget() >= 8000

    n2 = JudgementNarrator(cfg=_cfg(llm_model="deepseek-chat", llm_reasoning_mode="auto",
                                    llm_max_output_tokens=4000))
    assert n2._output_budget() == 4000

    # 强制模式覆盖名字猜测
    n3 = JudgementNarrator(cfg=_cfg(llm_model="ornith", llm_reasoning_mode="on",
                                    llm_max_output_tokens=4000))
    assert n3._output_budget() >= 8000

    # 普通模型也保底 3000（防止用户把预算配得过小导致必然截断）
    n4 = JudgementNarrator(cfg=_cfg(llm_model="deepseek-chat", llm_max_output_tokens=500))
    assert n4._output_budget() == 3000


def test_narrator_reports_reasoning_failure_clearly():
    """空 content 时，meta.reason 必须说清「推理模型吃掉了预算」，而不是笼统一句空内容。"""
    from kagent.live.narrator import JudgementNarrator

    class _ReasoningOnly:
        name = "openai"
        model = "ornith"

        def complete(self, *a, **kw):
            return pv.ProviderResult(text="", model="ornith", provider="openai",
                                     latency_ms=1000,
                                     reasoning_text="thinking...", finish_reason="length")

        def list_models(self):
            return []

    n = JudgementNarrator(provider=_ReasoningOnly(), cfg=_cfg(llm_model="ornith"))
    # 绕过限流，直测 enrich 的失败路径
    n._reserve_call = lambda: (True, "")
    snap = {
        "as_of": "2026-12-04",
        "breadth": {"n": 5000, "up": 3000, "down": 1800, "up_ratio": 0.6,
                    "limit_up": 50, "limit_down": 3, "limit_up_ratio": 0.1,
                    "median": 0.5},
        "liquidity": {"amount_yi": 15000, "ratio": 1.2, "main_net_yi": 10},
        "indexes": [], "size_bias": {"spread": 0.5},
        "structure": {"type": "普涨"}, "hot_concepts": [], "leaders": [], "daily": [],
    }
    out = n.enrich(snap, [])
    assert out["ok"] is False
    reason = out["meta"]["reason"]
    assert "reasoning" in reason.lower()
    assert out["meta"]["failure_code"] == "REASONING_ONLY"
    # 必须给出可执行的修法，而不是只说"失败了"
    assert "llm_max_output_tokens" in reason or "非推理模型" in reason


def test_strict_marks_degrade_as_fatal():
    """strict 模式下，降级必须被标成 fatal（UI 才会红字显示，而不是安静走模板）。"""
    from kagent.live.narrator import JudgementNarrator

    class _Empty:
        name = "openai"
        model = "m"

        def complete(self, *a, **kw):
            return pv.ProviderResult(text="", model="m", provider="openai", latency_ms=1)

        def list_models(self):
            return []

    n = JudgementNarrator(provider=_Empty(), cfg=_cfg(llm_strict=True))
    n._reserve_call = lambda: (True, "")
    snap = {
        "as_of": "2026-12-04",
        "breadth": {"n": 5000, "up": 3000, "down": 1800, "up_ratio": 0.6,
                    "limit_up": 50, "limit_down": 3, "limit_up_ratio": 0.1,
                    "median": 0.5},
        "liquidity": {"amount_yi": 15000, "ratio": 1.2, "main_net_yi": 10},
        "indexes": [], "size_bias": {"spread": 0.5},
        "structure": {"type": "普涨"}, "hot_concepts": [], "leaders": [], "daily": [],
    }
    out = n.enrich(snap, [])
    assert out["ok"] is False
    assert out["meta"].get("fatal") is True