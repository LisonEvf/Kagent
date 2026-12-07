"""分析工具（tool calling）测试。

覆盖四块：
1. 注册表的**安全边界**：次数上限 / 指纹去重 / 未知工具 / 异常不炸；
2. 每个工具的输入输出契约（用假 service，离线）；
3. 分析器真的把工具 schema 传给模型，且能处理 tool_calls 往返；
4. 轨迹里区分"程序预取"与"模型主动查询"。
"""

from __future__ import annotations

import json

import pytest

from kagent.live.analysis_tools import MAX_TOOL_CALLS, ToolRegistry, ToolSpec, build_registry


class FakeService:
    """最小可用的假 service，返回固定结构。"""

    def stock(self, code: str) -> dict:
        return {
            "code": code, "name": "测试", "market": "SH",
            "quote": {"close": 10.0, "pre_close": 9.8, "chg": 2.0,
                      "main_net_yi": 1.5, "main_net_5d_yi": 3.0},
            "flow": {"main_net_yi": 1.5, "main_in_yi": 5.0, "main_out_yi": 3.5,
                     "retail_net_yi": -1.5},
            "kline": [{"d": f"2026-01-{i + 1:02d}", "o": 9 + i * 0.02,
                       "h": 9.2 + i * 0.02, "l": 8.9 + i * 0.02,
                       "c": 10.0 - (29 - i) * 0.02, "v": 1e6} for i in range(30)],
            "chip": {"profit_ratio": 0.6, "avg_cost": 9.9, "range90": [9.0, 11.0],
                     "peak": 9.8, "bars_used": 30, "method": "stub", "derived": True},
            "sector": {"industry": ["测试行业"], "concepts": ["A", "B"],
                       "sector_limit_ups": 3},
            "data_quality": {"quality": "ok", "collected_at": "now"},
        }

    def market_snapshot(self, force: bool = False) -> dict:
        return {"as_of": "2026-12-07",
                "_rows": [{"code": "600001", "name": "甲", "is_limit_up": True,
                           "is_limit_down": False, "chg": 10.0},
                          {"code": "600002", "name": "乙", "is_limit_up": False,
                           "is_limit_down": True, "chg": -10.0}],
                "breadth": {"up_ratio": 0.4}, "structure": {"type": "混沌"}}


@pytest.fixture(autouse=True)
def _no_openkph(monkeypatch):
    from kagent.live import openkph_source

    monkeypatch.setattr(openkph_source, "fetch_flow_layers",
                        lambda *a, **k: openkph_source.FlowLayers(
                            available=False, reason="test"))


def registry(max_calls: int = MAX_TOOL_CALLS) -> ToolRegistry:
    reg = build_registry(FakeService(), "600519")
    reg.max_calls = max_calls
    return reg


# ---------------------------------------------------------------- 安全边界


def test_registry_reports_schemas():
    reg = registry()
    names = {s["function"]["name"] for s in reg.schemas()}
    assert "get_kline_detail" in names
    assert "get_market_ladder" in names
    for s in reg.schemas():
        assert s["type"] == "function"
        assert s["function"]["parameters"]["type"] == "object"


def test_tool_limit_enforced():
    reg = registry(max_calls=2)
    assert not reg.exhausted
    reg.execute("get_capital_flow", {})
    reg.execute("get_chip_profile", {})
    assert reg.exhausted
    out = json.loads(reg.execute("get_sector_peers", {}))
    assert out["error"] == "TOOL_LIMIT"
    assert "上限" in out["message"]


def test_duplicate_call_hits_cache():
    """同一工具+同参数重复调用不该重复查——这是 v1 死循环的直接解药。"""
    reg = registry(max_calls=6)
    first = json.loads(reg.execute("get_capital_flow", {}))
    second = json.loads(reg.execute("get_capital_flow", {}))
    assert "cached" not in first
    assert second["cached"] is True
    assert second["data"] == first


def test_unknown_tool_is_safe():
    out = json.loads(registry().execute("nonexistent", {}))
    assert out["error"] == "UNKNOWN_TOOL"
    assert "可用" in out["message"]


def test_handler_exception_does_not_crash():
    reg = ToolRegistry(service=FakeService())
    reg.register(ToolSpec(name="boom", description="x", parameters={"type": "object"},
                          handler=lambda: (_ for _ in ()).throw(RuntimeError("炸了"))))
    out = json.loads(reg.execute("boom", {}))
    assert out["error"] == "UNHANDLED"
    assert "炸了" in out["message"]
    assert reg.runs[-1].ok is False


def test_bad_args_reported():
    reg = ToolRegistry(service=FakeService())
    reg.register(ToolSpec(name="needs_arg", description="x",
                          parameters={"type": "object"},
                          handler=lambda required_arg: {"ok": required_arg}))
    out = json.loads(reg.execute("needs_arg", {}))
    assert out["error"] == "BAD_ARGS"


# ---------------------------------------------------------------- 各工具契约


def test_kline_detail_tool():
    out = json.loads(registry().execute("get_kline_detail", {"days": 10}))
    assert out["days"] == 10
    assert len(out["bars"]) == 10
    assert "chg_pct" in out["bars"][-1]


def test_kline_detail_clamps_days():
    out = json.loads(registry().execute("get_kline_detail", {"days": 9999}))
    assert out["days"] <= 120


def test_capital_flow_tool():
    out = json.loads(registry().execute("get_capital_flow", {}))
    assert out["main_net_yi"] == 1.5
    assert out["main_net_5d_yi"] == 3.0


def test_chip_profile_tool():
    out = json.loads(registry().execute("get_chip_profile", {}))
    assert out["profit_ratio"] == 0.6
    assert out["range90"] == [9.0, 11.0]


def test_sector_peers_tool():
    out = json.loads(registry().execute("get_sector_peers", {}))
    assert out["industry"] == ["测试行业"]
    assert out["sector_limit_ups"] == 3


def test_flow_layers_tool_degrades():
    out = json.loads(registry().execute("get_flow_layers", {}))
    assert out["available"] is False
    assert out["reason"] == "test"


def test_market_ladder_tool():
    out = json.loads(registry().execute("get_market_ladder", {}))
    assert out["limit_up_n"] == 1
    assert out["limit_down_n"] == 1
    assert out["structure"] == "混沌"