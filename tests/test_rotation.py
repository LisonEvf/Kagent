"""B（D7-26）RotationAnalyst：矛盾发现的边界测试。

核心是三道防线：
1. ``pattern`` 必须是枚举值（不接受自由文本结论）；
2. ``evidence_refs`` 必须指向快照里真实存在的字段路径（可追溯）；
3. 文本里的数字必须在事实表中（防编造）。
"""

from __future__ import annotations

import json

import pytest

from kagent.live.rotation import (
    PATTERNS,
    RotationAnalyst,
    build_allowed_numbers,
    build_rotation_facts,
    check_evidence_refs,
)
from tests.test_live_v2 import make_snapshot


class FakeProvider:
    """假 provider：返回预设 JSON，记录调用次数。"""

    name = "fake"
    model = "fake-model"

    def __init__(self, payload: str):
        self.payload = payload
        self.calls = 0
        self.kwargs: dict = {}

    def complete(self, messages, **kwargs):
        from kagent.llm.providers import ProviderResult

        self.calls += 1
        self.kwargs = kwargs
        return ProviderResult(text=self.payload, model=self.model,
                              provider=self.name, latency_ms=1)


def _wrap(obs: list[dict]) -> str:
    return json.dumps({"observations": obs}, ensure_ascii=False)


def _good_obs(**over) -> dict:
    obs = {
        "pattern": "ROTATION",
        "text": "芯片板块主力净流入 46.20 亿元且涨停 207 家，房地产开发主力 -6.80 亿元、跌停 3 家",
        "evidence_refs": ["rotation.strong[0].main_net_yi", "rotation.strong[0].limit_up",
                          "rotation.weak[0].main_net_yi", "rotation.weak[0].limit_down"],
        "falsify": "次日芯片板块主力转为净流出且涨停家数归零",
        "confidence": 0.78,
    }
    obs.update(over)
    return obs


# --------------------------------------------------------------- 事实表

def test_facts_cover_rotation_and_core_fields():
    facts, paths = build_rotation_facts(make_snapshot())
    text = "\n".join(facts)
    assert "rotation.strong[0].chg" in paths
    assert "rotation.weak[0].chg" in paths
    assert "liquidity.ratio" in paths
    assert "structure.type" in paths
    # 事实表里应有真实数值，供 LLM 引用
    assert "534" in text


def test_facts_degrade_when_rotation_unavailable():
    snap = make_snapshot()
    snap["rotation"] = {"available": False}
    facts, paths = build_rotation_facts(snap)
    assert not any(p.startswith("rotation.") for p in paths)
    assert "liquidity.ratio" in paths     # 其他字段仍在


# --------------------------------------------------------------- 校验：三道防线

def test_rejects_non_enum_pattern():
    """防线 1：pattern 不在枚举内 → 拒绝（不允许自由文本结论）。"""
    snap = make_snapshot()
    prov = FakeProvider(_wrap([_good_obs(pattern="应当加仓芯片")]))
    res = RotationAnalyst(prov).analyze(snap)
    assert res["ok"] is False
    assert "pattern" in res["meta"]["reason"]


def test_rejects_fabricated_evidence_ref():
    """防线 2：引用不存在的字段路径 → 拒绝（可追溯）。"""
    snap = make_snapshot()
    obs = _good_obs(evidence_refs=["rotation.strong[9].main_net_yi", "made.up.path"])
    res = RotationAnalyst(FakeProvider(_wrap([obs]))).analyze(snap)
    assert res["ok"] is False
    assert "evidence" in res["meta"]["reason"]


def test_rejects_fabricated_number():
    """防线 3：文本出现事实表外的数字 → 拒绝（防编造）。"""
    snap = make_snapshot()
    obs = _good_obs(text="芯片板块主力净流入 46.20 亿元，预计明日再涨 88.88%")
    res = RotationAnalyst(FakeProvider(_wrap([obs]))).analyze(snap)
    assert res["ok"] is False
    assert "numbers" in res["meta"]["reason"]


def test_rejects_forbidden_words():
    snap = make_snapshot()
    obs = _good_obs(text="芯片板块主力净流入 46.20 亿元，建议加仓")
    res = RotationAnalyst(FakeProvider(_wrap([obs]))).analyze(snap)
    assert res["ok"] is False


def test_rejects_too_many_observations():
    snap = make_snapshot()
    res = RotationAnalyst(FakeProvider(_wrap([_good_obs()] * 5))).analyze(snap)
    assert res["ok"] is False
    assert "超过" in res["meta"]["reason"]


def test_rotation_uses_runtime_output_budget(monkeypatch):
    from types import SimpleNamespace

    from kagent.llm import settings_store

    monkeypatch.setattr(settings_store, "effective", lambda: SimpleNamespace(
        llm_max_output_tokens=4321, llm_reasoning_mode="off",
        llm_model="fake-model", llm_temperature=0.2))
    provider = FakeProvider(_wrap([_good_obs()]))
    res = RotationAnalyst(provider).analyze(make_snapshot())
    assert res["ok"] is True
    assert provider.kwargs["max_tokens"] == 4321


def test_rejects_non_json():
    res = RotationAnalyst(FakeProvider("这不是 JSON")).analyze(make_snapshot())
    assert res["ok"] is False
    assert "JSON" in res["meta"]["reason"]


# --------------------------------------------------------------- 正常路径

def test_accepts_valid_observation():
    snap = make_snapshot()
    res = RotationAnalyst(FakeProvider(_wrap([_good_obs()]))).analyze(snap)
    assert res["ok"] is True
    item = res["observations"][0]
    assert item["pattern"] == "ROTATION"
    assert item["evidence_refs"]
    assert item["falsify"]
    assert 0.0 <= item["confidence"] <= 1.0


def test_accepts_none_pattern():
    """无异常时允许输出 NONE —— 不强迫 LLM 编故事。"""
    snap = make_snapshot()
    obs = _good_obs(pattern="NONE", text="各板块涨跌停方向一致，无明显结构切换",
                    evidence_refs=["breadth.limit_up", "breadth.limit_down"],
                    falsify="次日板块间出现 2pct 以上价差")
    res = RotationAnalyst(FakeProvider(_wrap([obs]))).analyze(snap)
    assert res["ok"] is True
    assert res["observations"][0]["pattern"] == "NONE"


def test_all_patterns_are_enumerated():
    assert set(PATTERNS) == {"ROTATION", "STYLE_SHIFT", "DIVERGENCE",
                             "CONTRADICTION", "NONE"}


def test_offline_provider_is_disabled():
    class Off:
        name = "offline"
        model = ""

        def complete(self, *a, **k):  # pragma: no cover - 不应被调用
            raise AssertionError("offline 不应触网")

    res = RotationAnalyst(Off()).analyze(make_snapshot())
    assert res["ok"] is False
    assert res["meta"]["reason"] == "offline"


def test_cache_hit_avoids_second_call():
    snap = make_snapshot()
    prov = FakeProvider(_wrap([_good_obs()]))
    analyst = RotationAnalyst(prov)
    first = analyst.analyze(snap)
    second = analyst.analyze(snap)
    assert first["ok"] and second["ok"]
    assert prov.calls == 1
    assert second["meta"]["cached"] is True


# --------------------------------------------------------------- 辅助函数

def test_check_evidence_refs_allows_index_prefix():
    _, paths = build_rotation_facts(make_snapshot())
    ok, bad = check_evidence_refs(["rotation.strong"], paths)
    assert ok and not bad              # 前缀可接受
    ok, bad = check_evidence_refs(["nope.nothing"], paths)
    assert not ok and bad == ["nope.nothing"]


def test_build_allowed_numbers_includes_fact_values():
    facts, _ = build_rotation_facts(make_snapshot())
    allowed = build_allowed_numbers(facts)
    assert "534" in allowed            # 涨停家数
    assert "1.36" in allowed           # 量能倍数


# --------------------------------------------------------------- API 隔离

@pytest.fixture()
def client(monkeypatch):
    from fastapi.testclient import TestClient

    from kagent.api.app import create_app
    from kagent.api.event_bus import EventBus
    from kagent.live import api as live_api
    from kagent.memory.store import InMemoryMemoryStore

    class Stub:
        def market_snapshot(self, force: bool = False) -> dict:
            return make_snapshot()

        def stock(self, code: str) -> dict:
            from tests.test_action import make_stock
            return make_stock()

    monkeypatch.setattr(live_api, "_service", Stub())
    live_api._cache.clear()
    live_api._narrative.clear()
    return TestClient(create_app(InMemoryMemoryStore(), EventBus()))


def test_api_exposes_rotation_and_observations(client):
    body = client.get("/api/v2/bootstrap").json()
    assert "rotation" in body["market"]
    assert body["market"]["rotation"]["available"] is True
    # 观察层：无论 LLM 是否可用都不能影响判断卡；结构契约必须完整
    obs = body["observations"]
    assert {"ok", "items", "reason"} <= set(obs)
    if not obs["ok"]:
        # 离线 / 限流 / 校验失败：必须给出可读原因
        assert obs["reason"]
    for item in obs["items"]:
        assert item["pattern"] in PATTERNS
        assert item["evidence_refs"] and item["falsify"]
    assert len(body["judgements"]) == 5


def test_api_observations_are_async_and_isolated(monkeypatch):
    """观察层抛异常时：bootstrap 立刻返回（pending），判断卡完好。

    D7-27 修复：矛盾发现曾同步跑在 /bootstrap 路径上，LLM 超时会把请求挂 90s。
    现在必须**立即返回 pending**，异常只在后台线程里被吞掉。
    """
    import time

    from fastapi.testclient import TestClient

    from kagent.api.app import create_app
    from kagent.api.event_bus import EventBus
    from kagent.live import api as live_api
    from kagent.live import rotation as rotation_mod
    from kagent.memory.store import InMemoryMemoryStore

    class Stub:
        def market_snapshot(self, force: bool = False) -> dict:
            return make_snapshot()

        def stock(self, code: str) -> dict:
            from tests.test_action import make_stock
            return make_stock()

    class Boom:
        def enabled(self) -> bool:
            return True

        def analyze(self, *a, **k):
            time.sleep(0.05)          # 模拟慢调用
            raise RuntimeError("llm timeout")

    monkeypatch.setattr(live_api, "_service", Stub())
    monkeypatch.setattr(rotation_mod, "get_rotation_analyst", lambda: Boom())
    live_api._cache.clear()
    live_api._narrative.clear()
    live_api._obs_cache.clear()
    live_api._obs_inflight.clear()
    c = TestClient(create_app(InMemoryMemoryStore(), EventBus()))

    t = time.time()
    body = c.get("/api/v2/bootstrap").json()
    elapsed = time.time() - t
    # 关键：即使底层要等，首屏也必须立刻返回
    assert elapsed < 3.0
    assert body["observations"]["reason"] == "pending"
    assert len(body["judgements"]) == 5      # 主流程完好

    # 后台算完后（异常被吞），下一次请求拿到结果而不是崩。
    # 注意用 force=True：bootstrap 自身有 45s 缓存，而前端是靠 SSE 脉冲
    # 驱动的（脉冲到来时 _cache 已被清），这里直接强制刷新更贴近真实。
    for _ in range(60):
        time.sleep(0.05)
        body2 = c.get("/api/v2/bootstrap?force=true").json()
        if body2["observations"]["reason"] != "pending":
            break
    assert body2["observations"]["ok"] is False
    assert "RuntimeError" in body2["observations"]["reason"]
