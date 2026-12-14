"""第 0 档性能卫生的回归测试（P-1 / P-2）。

## 这两条防的是什么

迁移前的实测：一次 ``invoke_orchestrator`` 要 **17.7 s**，其中 4 次
``build_provider`` → ``GET /health`` 各等 3 s 超时，占掉 16.2 s；图本身只有约 1.1 s。
修完之后同一个用例 5 ms。

失效模式是**静默的**：功能全对、测试全绿，只是每次调用都白等几秒。所以这里
同时守住「不会退回去探测」与「探测失败之后还能自愈」两件事。
"""

from __future__ import annotations

import time

import pytest


# ---------------------------------------------------------------- P-2 探测缓存


def test_probe_is_cached_after_first_call(monkeypatch):
    """同一网关地址只探测一次：第 2 次起必须是 0 网络调用。"""
    from kagent.llm import gateway

    gateway.reset_probe_cache()
    calls = {"n": 0}

    class _FakeResp:
        pass

    class _FakeClient:
        def __init__(self, *a, **kw):
            pass

        def __enter__(self):
            return self

        def __exit__(self, *a):
            return False

        def get(self, url):
            calls["n"] += 1
            raise RuntimeError("connection refused")

    monkeypatch.setattr("httpx.Client", _FakeClient)

    assert not gateway._probe_gateway("http://127.0.0.1:9")
    assert not gateway._probe_gateway("http://127.0.0.1:9")
    assert not gateway._probe_gateway("http://127.0.0.1:9")
    assert calls["n"] == 1, "探测失败也必须缓存，否则每个节点都再等一次超时"
    gateway.reset_probe_cache()


def test_probe_cache_keyed_by_url(monkeypatch):
    """换网关地址不能命中上一个地址的结论。"""
    from kagent.llm import gateway

    gateway.reset_probe_cache()
    seen: list[str] = []

    class _FakeClient:
        def __init__(self, *a, **kw):
            pass

        def __enter__(self):
            return self

        def __exit__(self, *a):
            return False

        def get(self, url):
            seen.append(url)
            raise RuntimeError("down")

    monkeypatch.setattr("httpx.Client", _FakeClient)
    gateway._probe_gateway("http://a:1")
    gateway._probe_gateway("http://b:2")
    assert len(seen) == 2, "不同 base_url 必须各自探测"
    gateway.reset_probe_cache()


def test_probe_failure_expires_so_gateway_can_recover(monkeypatch):
    """失败结论必须按 TTL 过期——否则网关后启动就再也接不上。"""
    from kagent.llm import gateway

    gateway.reset_probe_cache()
    state = {"up": False, "n": 0}

    class _FakeClient:
        def __init__(self, *a, **kw):
            pass

        def __enter__(self):
            return self

        def __exit__(self, *a):
            return False

        def get(self, url):
            state["n"] += 1
            if not state["up"]:
                raise RuntimeError("down")

    monkeypatch.setattr("httpx.Client", _FakeClient)
    monkeypatch.setattr(gateway, "PROBE_FAIL_TTL", 0.0)

    assert not gateway._probe_gateway("http://recover:1")
    state["up"] = True          # 网关起来了
    assert gateway._probe_gateway("http://recover:1") is True
    assert state["n"] == 2
    gateway.reset_probe_cache()


def test_build_provider_makes_no_network_call_when_base_url_empty():
    """base_url 为空时不建 httpx 客户端（离线路径必须零网络）。"""
    from kagent.llm import gateway

    gateway.reset_probe_cache()
    p = gateway.build_provider("", "")
    assert type(p).__name__ == "FallbackLLMProvider"
    assert gateway._probe_cache == {}, "空 base_url 不该产生探测记录"


# ---------------------------------------------------------------- P-1 惰性 LLM


def test_premarket_agent_does_not_build_llm_in_constructor(monkeypatch):
    """构造 PreMarketAgent 不许联网——这是 invoke 慢的元凶之一。"""
    from kagent.agents import premarket as pm

    calls = {"n": 0}

    class _Boom:
        def __init__(self, *a, **kw):
            calls["n"] += 1
            raise AssertionError("构造函数里不该创建 LLMClient")

    monkeypatch.setattr(pm, "LLMClient", _Boom)
    agent = pm.PreMarketAgent()          # 不访问 .llm → 不构建
    assert calls["n"] == 0
    assert agent._llm is None


def test_premarket_agent_builds_llm_lazily_on_first_use(monkeypatch):
    """首次访问 .llm 才构建，且只构建一次。"""
    from kagent.agents import premarket as pm

    calls = {"n": 0}

    class _FakeLLM:
        def __init__(self, *a, **kw):
            calls["n"] += 1

    monkeypatch.setattr(pm, "LLMClient", _FakeLLM)
    agent = pm.PreMarketAgent()
    _ = agent.llm
    _ = agent.llm
    assert calls["n"] == 1


def test_premarket_agent_accepts_injected_llm():
    """注入的实例原样返回（测试替身路径不受惰性化影响）。"""

    class _Injected:
        pass

    from kagent.agents.premarket import PreMarketAgent

    inst = _Injected()
    assert PreMarketAgent(llm=inst).llm is inst


def test_invoke_orchestrator_does_not_block_on_gateway(monkeypatch):
    """端到端守护：网关探测被拦死时，一次 invoke 仍应在秒级内完成。

    回归意义：修之前这一条会跑 17 s+（4 次 × 3s 超时）。现在第一次探测会被
    缓存，后续节点不再重复等待。
    """
    from kagent.llm import gateway

    gateway.reset_probe_cache()
    n = {"n": 0}

    class _FakeClient:
        def __init__(self, *a, **kw):
            pass

        def __enter__(self):
            return self

        def __exit__(self, *a):
            return False

        def get(self, url):
            n["n"] += 1
            raise RuntimeError("refused")

    monkeypatch.setattr("httpx.Client", _FakeClient)

    from kagent.agents.orchestrator import invoke_orchestrator
    from scripts.bench_graph_vs_live import make_snap

    state = {
        "trade_date": "2026-12-11", "phase": "IDLE",
        "market_snapshot": make_snap(), "holdings": [], "data_quality": "ok",
        "sector_limit_up": 8, "leader_board_time_ok": True,
        "fail_limit_rate": 0.26, "advance_non_main": 1800,
        "auction_leader_open_pct": 3.2, "auction_volume_ratio": 1.1,
        "sector_high_open_ratio": 0.6, "market_trend": "normal",
        "plan_scenario": "inline", "human_confirm": True,
    }
    t0 = time.perf_counter()
    out = invoke_orchestrator(state)
    dt = time.perf_counter() - t0
    gateway.reset_probe_cache()

    assert out.get("journal_entry"), "闭环必须照常跑完"
    assert n["n"] <= 1, f"一次 invoke 里探测了 {n['n']} 次（应 ≤1，缓存失效）"
    assert dt < 10.0, f"一次 invoke 用了 {dt:.1f}s（网关探测没被缓存）"


@pytest.fixture(autouse=True)
def _reset_gateway_probe():
    """每个用例前后清缓存，避免用例间互相污染。"""
    from kagent.llm import gateway

    gateway.reset_probe_cache()
    yield
    gateway.reset_probe_cache()