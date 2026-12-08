"""分析轨迹测试：确保"发送了什么、回了什么、为什么失败"都可追溯。

背景：用户报「点了一键分析，没看到分析文本」。排查发现根因是
**校验失败时模型原文被丢弃**——只剩一句 `failed_checks`，
永远查不到它到底写了什么。这些用例锁定"失败也必须留痕"。
"""

from __future__ import annotations

import json

import pytest

from kagent.contracts.analysis_trace import AnalysisTrace, ToolCallRecord
from kagent.live import trace_memory
from kagent.live.stock_analyst import StockAnalyst, _classify_failure
from kagent.llm.providers import ProviderResult

from tests.test_live_v2 import STOCK, make_snapshot


@pytest.fixture(autouse=True)
def _isolate(tmp_path, monkeypatch):
    monkeypatch.setenv("KAGENT_ANALYSIS_TRACE_PATH", str(tmp_path / "trace.jsonl"))
    monkeypatch.setenv("KAGENT_STOCK_ANALYSIS_PATH", str(tmp_path / "sa.jsonl"))
    from kagent.live import openkph_source
    from kagent.rules.thresholds import reset_threshold_config

    monkeypatch.setattr(openkph_source, "fetch_flow_layers",
                        lambda *a, **k: openkph_source.FlowLayers(
                            available=False, reason="test"))
    reset_threshold_config()
    trace_memory.clear()
    yield
    trace_memory.clear()


class StubService:
    def market_snapshot(self, force: bool = False) -> dict:
        return make_snapshot()

    def stock(self, code: str) -> dict:
        return STOCK


class FakeProvider:
    name = "fake"
    model = "fake-model"

    def __init__(self, text: str):
        self.text = text

    def complete(self, messages, **kw):
        return ProviderResult(text=self.text, model="fake-model", provider="fake",
                              latency_ms=42, finish_reason="stop",
                              prompt_tokens=1234, completion_tokens=567)


GOOD = json.dumps({
    "action": "watch", "confidence": 0.62, "p_bull": 0.58,
    "verdict": "位置偏高，暂不介入", "structure": "区间高位",
    "divergence": "无背驰", "buy_sell_point": "三类买点区域",
    "sentiment": "情绪高潮", "money": "主力净流入 +39.63 亿",
    "pattern": "高位放量", "bull_factors": ["主力净流入 +39.63 亿"],
    "bear_factors": ["位于区间高位"], "judgement": "等回踩确认",
    "plan": {"entry": "回踩 MA20", "target_price": 560.0, "stop_loss": 470.0,
             "rrr": 0.95, "kelly_pct": 5.0, "size_reason": "小仓试探"},
    "dont_do": ["不追高"], "reason": "等确认", "falsify": ["跌破 MA20", "主力转负"],
}, ensure_ascii=False)


def make(text: str) -> StockAnalyst:
    return StockAnalyst(service=StubService(), provider=FakeProvider(text))


# ---------------------------------------------------------------- 成功路径


def test_trace_recorded_on_success():
    a = make(GOOD)
    r = a.analyze("300308")
    assert r.source == "llm"
    assert r.trace_id, "成功分析必须带 trace_id"

    tr = trace_memory.get(r.trace_id)
    assert tr is not None
    assert tr["parsed_ok"] is True
    assert tr["final_source"] == "llm"
    assert tr["failure_kind"] == ""


def test_trace_contains_prompt_and_response():
    """核心需求：能看到发送的提示词与模型原文。"""
    a = make(GOOD)
    r = a.analyze("300308")
    tr = trace_memory.get(r.trace_id)

    assert tr["system_prompt"], "必须保存 system prompt"
    assert "四套融合" in tr["system_prompt"]  # 确认是真提示词而非占位
    assert tr["user_prompt"], "必须保存 user prompt"
    assert "300308" in tr["user_prompt"]
    assert "516.15" in tr["user_prompt"], "事实表内容应体现在 user prompt 里"
    assert tr["raw_response"] == GOOD
    assert tr["prompt_tokens"] == 1234
    assert tr["completion_tokens"] == 567


def test_trace_records_tool_calls():
    """轨迹要区分两类调用：程序预取（prefetch.*）与模型主动查询（llm.*）。"""
    a = make(GOOD)
    r = a.analyze("300308")
    tr = trace_memory.get(r.trace_id)
    names = [t["name"] for t in tr["tool_calls"]]
    # ① 程序预取：行情、三层资金、历史、派生计算
    assert any(n.startswith("prefetch.stock") for n in names)
    assert any("flow_layers" in n for n in names)
    assert any("history" in n for n in names)
    # this 用例里模型没调工具，所以不应有 llm.* —— 主动调用的验证见下一条
    assert not any(n.startswith("llm.") for n in names)


def test_trace_records_llm_initiated_tools():
    """模型主动发起的工具调用必须出现在轨迹里（用户要看"调用了什么"）。"""
    from kagent.live.analysis_tools import build_registry

    reg = build_registry(StubService(), "300308")
    reg.execute("get_capital_flow", {})
    reg.execute("get_capital_flow", {})       # 重复 → 命中缓存
    reg.execute("get_chip_profile", {})
    reg.execute("get_sector_peers", {})       # 超上限 → 拒绝

    assert reg.runs[0].ok and not reg.runs[0].cached
    assert reg.runs[1].cached, "重复调用应命中缓存"
    assert not reg.runs[3].ok and reg.runs[3].error == "exceeded_max_calls"
    assert reg.exhausted


# ---------------------------------------------------------------- 失败路径（关键）


def test_trace_kept_when_validation_fails():
    """**最重要的一条**：校验失败时模型原文必须保留。

    否则「为什么被判编造」永远查不到——这正是用户报的"看不到分析文本"。
    """
    bad = GOOD.replace("主力净流入 +39.63 亿", "主力净流入 88.88 亿")
    a = make(bad)
    r = a.analyze("300308")

    assert r.source == "rules"
    assert r.trace_id
    tr = trace_memory.get(r.trace_id)
    assert tr is not None, "失败也必须留轨迹"
    assert tr["final_source"] == "rules"
    assert tr["parsed_ok"] is False
    assert tr["failure_kind"] == "numeric"
    assert "88.88" in tr["raw_response"], "模型原文必须保留，否则无法排查"
    assert tr["response_chars"] > 0


def test_trace_records_all_attempts():
    bad = GOOD.replace("主力净流入 +39.63 亿", "主力净流入 88.88 亿")
    a = make(bad)
    r = a.analyze("300308")
    tr = trace_memory.get(r.trace_id)
    # 现在每次 attempt 内部会"驳回→回灌→再问一次"，所以一次失败分析留下
    # 多条轨迹（≥2：至少每个 attempt 一条 validate 失败）。这里只钉住**可观测性**：
    # 每次失败都留痕、都能读出原因，而不是死抠条数。
    assert len(tr["attempts"]) >= 2, "失败必须留痕（每次驳回/重试各一条）"
    assert all(a_["ok"] is False for a_ in tr["attempts"])
    assert "88.88" in tr["attempts"][0]["detail"]


def test_trace_on_empty_content():
    a = make("")
    r = a.analyze("300308")
    tr = trace_memory.get(r.trace_id)
    assert tr["failure_kind"] == "empty"
    assert tr["final_source"] == "rules"


def test_trace_on_truncated_output():
    a = make('{"action":"watch","confidence":0.6,"struct')
    r = a.analyze("300308")
    tr = trace_memory.get(r.trace_id)
    assert tr["failure_kind"] == "truncated"


# ---------------------------------------------------------------- 失败分类


@pytest.mark.parametrize("errs,kind", [
    (["数字不在事实表内（疑似编造）：88.88"], "numeric"),
    (["含禁止词：必涨"], "forbidden"),
    # 「输出不是 JSON」不再由错误文本判定：它是**格式问题**的一个子集，
    # 到底是截断/拒答/工具循环，要看原始输出与 finish_reason。
    # 这两条现在归 analysis_failures.classify_failure 管（见 test_analysis_failures.py）。
    (["输出不是 JSON：xxx"], "other"),
    (["输出被 max_tokens 截断：调大"], "truncated"),
    (["模型返回空内容（推理模型…"], "empty"),
    (["LLM 调用失败：超时"], "provider"),
    (["action 非法：buy_now"], "action"),
    (["falsify 为空（证伪条件必填）"], "falsify"),
    (["目标位 400.00 不高于现价 516.15"], "consistency"),
    (["judgement 为空"], "schema"),
])
def test_failure_classification(errs, kind):
    """校验类失败要能细分：'模型胡编' 与 '白名单太严' 的处置完全不同。"""
    assert _classify_failure(errs) == kind


# ---------------------------------------------------------------- 存储层


def test_trace_get_by_id_and_latest():
    a = make(GOOD)
    r1 = a.analyze("300308")
    assert trace_memory.get(r1.trace_id) is not None
    assert trace_memory.latest_for("300308")["id"] == r1.trace_id
    assert trace_memory.get("不存在") is None
    assert trace_memory.latest_for("000000") is None


def test_trace_truncation_marks_flag():
    """超长内容要截断并标记，而不是丢弃。"""
    long_text = "x" * 20000
    tr = AnalysisTrace.build(
        trace_id="SA-1", code="300308",
        system_prompt="sys", user_prompt=long_text,
        raw_response=long_text, final_source="llm",
    )
    assert tr.prompt_truncated is True
    assert tr.response_truncated is True
    assert tr.user_prompt, "截断后仍应有内容"
    assert "已截断" in tr.user_prompt


def test_trace_survives_corrupt_line(tmp_path, monkeypatch):
    p = tmp_path / "bad.jsonl"
    p.write_text('{"id":"SA-1","code":"600519"}\n{坏行\n', encoding="utf-8")
    monkeypatch.setenv("KAGENT_ANALYSIS_TRACE_PATH", str(p))
    assert trace_memory.get("SA-1")["code"] == "600519"


def test_trace_failure_does_not_break_analysis():
    """轨迹落盘失败不能影响分析结果返回。"""
    a = make(GOOD)
    import kagent.live.trace_memory as tm

    orig = tm.append
    tm.append = lambda trace: (_ for _ in ()).throw(OSError("disk full"))
    try:
        r = a.analyze("300308")
    finally:
        tm.append = orig
    assert r.source == "llm", "轨迹写失败不该导致分析降级"