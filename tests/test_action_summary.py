"""Area 7：信号可操作化测试。

覆盖：
- 置信度三档翻译器（边界值、校准不足降级、命中率角标）
- 证据自然语言渲染器（bull_trap/bear_trap/通用模板、解析容错）
- ActionSummary 契约（序列化、envelope）
- ScenarioAction 结构化预案（向后兼容）
- 告警去重动态窗口（按类型差异化）
"""

from __future__ import annotations

import pytest


# ───────────── 7.3.1 置信度三档翻译器 ─────────────

class TestConfidenceTranslate:
    def test_high_with_sufficient_samples(self):
        from kagent.metrics.confidence_translate import translate_confidence
        result = translate_confidence(raw=0.9, calibrated=0.8, n_samples=50, hit_count=40)
        assert result.level == "HIGH"
        assert "高确信" in result.detail
        assert "命中40" in result.detail

    def test_medium_when_insufficient_samples(self):
        """校准值≥0.7 但样本不足 → MEDIUM（不显示 HIGH）。"""
        from kagent.metrics.confidence_translate import translate_confidence
        result = translate_confidence(raw=0.9, calibrated=0.8, n_samples=10)
        assert result.level == "MEDIUM"
        assert "校准中" in result.detail or "需额外确认" in result.detail

    def test_low_below_threshold(self):
        from kagent.metrics.confidence_translate import translate_confidence
        result = translate_confidence(raw=0.2, calibrated=0.3, n_samples=100)
        assert result.level == "LOW"
        assert "仅观察" in result.detail

    def test_uses_raw_when_no_calibration(self):
        """无校准值时使用原始值判定。"""
        from kagent.metrics.confidence_translate import translate_confidence
        result = translate_confidence(raw=0.8, calibrated=None, n_samples=0)
        # raw=0.8 ≥ 0.7 但 n_samples=0 < 30 → MEDIUM
        assert result.level == "MEDIUM"

    def test_boundary_high_exactly_07_with_30_samples(self):
        from kagent.metrics.confidence_translate import translate_confidence
        result = translate_confidence(raw=0.7, calibrated=0.7, n_samples=30)
        assert result.level == "HIGH"

    def test_boundary_low_exactly_04(self):
        """0.4 不算 LOW（< 0.4 才是）。"""
        from kagent.metrics.confidence_translate import translate_confidence
        result = translate_confidence(raw=0.4, calibrated=0.4, n_samples=50)
        assert result.level == "MEDIUM"

    def test_boundary_low_below_04(self):
        from kagent.metrics.confidence_translate import translate_confidence
        result = translate_confidence(raw=0.39, calibrated=0.39, n_samples=50)
        assert result.level == "LOW"

    def test_hit_count_none_no_rate_display(self):
        from kagent.metrics.confidence_translate import translate_confidence
        result = translate_confidence(raw=0.9, calibrated=0.8, n_samples=50, hit_count=None)
        assert result.level == "HIGH"
        assert "命中" not in result.detail


# ───────────── 7.3.2 证据自然语言渲染器 ─────────────

class TestEvidenceRender:
    def test_bull_trap_render(self):
        from kagent.metrics.evidence_render import render_evidence
        evidence = ["price=12.5>ref=12.30", "upper_shadow=1.5%", "vol_ratio=0.72"]
        result = render_evidence(evidence, "bull_trap")
        assert "突破12.30关键位" in result
        assert "12.5" in result
        assert "上影线1.5%" in result
        assert "量能萎缩" in result

    def test_bear_trap_render(self):
        from kagent.metrics.evidence_render import render_evidence
        evidence = ["low=9.8<ref=10.0", "vol_ratio=1.8"]
        result = render_evidence(evidence, "bear_trap")
        assert "跌破10.0关键位" in result
        assert "量能放大" in result

    def test_empty_evidence_returns_empty(self):
        from kagent.metrics.evidence_render import render_evidence
        assert render_evidence([], "bull_trap") == ""

    def test_unparseable_item_returned_as_is(self):
        from kagent.metrics.evidence_render import render_evidence
        result = render_evidence(["some random text"], "bull_trap")
        assert "some random text" in result

    def test_unknown_kind_uses_generic_templates(self):
        from kagent.metrics.evidence_render import render_evidence
        result = render_evidence(["vol_ratio=2.0"], "unknown_kind")
        assert "量比2.0" in result

    def test_vol_ratio_high_shows_amplified(self):
        from kagent.metrics.evidence_render import render_evidence
        result = render_evidence(["vol_ratio=2.5"], "bull_trap")
        assert "量能放大" in result

    def test_chinese_comma_separator(self):
        from kagent.metrics.evidence_render import render_evidence
        result = render_evidence(["price=10.0", "ref=9.5"], "bull_trap")
        assert "，" in result


# ───────────── 7.3.3 ActionSummary 契约 ─────────────

class TestActionSummary:
    def test_action_item_creation(self):
        from kagent.contracts.action import ActionItem
        item = ActionItem(
            priority="DO", category="开仓", target="SZ000001",
            instruction="龙头首封，可排板", confidence_label="HIGH", source="Sentinel",
        )
        assert item.priority == "DO"
        assert item.target == "SZ000001"

    def test_action_summary_envelope(self):
        from kagent.contracts.action import ActionItem, ActionSummary
        summary = ActionSummary(
            date="2026-12-01", phase="INTRADAY", risk_status="NORMAL",
            items=[
                ActionItem(priority="DON'T", category="风控", target="全市场",
                           instruction="退潮期禁止追高", source="RiskAgent"),
            ],
        )
        env = summary.to_envelope()
        assert env["type"] == "action_summary"
        assert env["phase"] == "INTRADAY"
        assert len(env["items"]) == 1
        assert env["items"][0]["priority"] == "DON'T"

    def test_action_summary_empty_items(self):
        from kagent.contracts.action import ActionSummary
        summary = ActionSummary(date="2026-12-01", phase="CLOSE")
        assert summary.items == []
        assert summary.risk_status == "NORMAL"


# ───────────── 7.3.4 ScenarioAction 结构化预案 ─────────────

class TestScenarioAction:
    def test_structured_action_fields(self):
        from kagent.contracts.plan import ScenarioAction
        action = ScenarioAction(
            description="加仓龙头至80%",
            action_type="ADD",
            target_codes=["SH600519"],
            size_ratio=0.8,
            stop_loss=1800.0,
        )
        assert action.action_type == "ADD"
        assert action.size_ratio == 0.8

    def test_scenario_with_structured_action(self):
        from kagent.contracts.plan import Scenario, ScenarioAction
        scenario = Scenario(
            condition="龙头高开>3%且板块涨停≥5",
            action="加大仓位关注龙头",
            structured_action=ScenarioAction(
                action_type="ADD", size_ratio=0.8, target_codes=["SH600519"],
            ),
            falsify=["龙头炸板", "板块涨停<3"],
        )
        assert scenario.structured_action is not None
        assert scenario.structured_action.action_type == "ADD"

    def test_scenario_backward_compat_no_structured(self):
        """旧格式（无 structured_action）仍然有效。"""
        from kagent.contracts.plan import Scenario
        scenario = Scenario(
            condition="大盘震荡",
            action="维持现有仓位",
            falsify=["大盘破位"],
        )
        assert scenario.structured_action is None
        assert scenario.action == "维持现有仓位"


# ───────────── 7.3.5 告警去重动态窗口 ─────────────

class TestDedupWindows:
    def test_dedup_windows_defined(self):
        from kagent.live.monitor import DEDUP_WINDOWS
        assert "HOLDING_STOP" in DEDUP_WINDOWS
        assert "bull_trap" in DEDUP_WINDOWS
        assert "style_shift" in DEDUP_WINDOWS

    def test_holding_stop_shorter_than_style_shift(self):
        from kagent.live.monitor import DEDUP_WINDOWS
        assert DEDUP_WINDOWS["HOLDING_STOP"] < DEDUP_WINDOWS["style_shift"]

    def test_bull_trap_short_window(self):
        from kagent.live.monitor import DEDUP_WINDOWS
        assert DEDUP_WINDOWS["bull_trap"] == 5 * 60

    def test_default_window_exists(self):
        from kagent.live.monitor import DEDUP_DEFAULT_S
        assert DEDUP_DEFAULT_S == 15 * 60

    def test_alert_hub_uses_dynamic_window(self):
        """AlertHub.push 使用动态窗口而非固定 DEDUP_S。"""
        import time
        from kagent.live.monitor import AlertHub, DEDUP_WINDOWS
        hub = AlertHub()
        alert = {"kind": "bull_trap", "code": "SZ000001", "level": "warn",
                 "title": "test", "subtitle": "", "why": [], "confidence": 0.7}
        # 第一次推送应成功
        fresh = hub.push([alert])
        assert len(fresh) == 1
        # 立即再推同一条应被去重
        fresh2 = hub.push([alert])
        assert len(fresh2) == 0
        # 模拟时间超过 bull_trap 窗口后应重新通过
        key = "bull_trap:SZ000001"
        hub._seen[key] = time.time() - DEDUP_WINDOWS["bull_trap"] - 1
        fresh3 = hub.push([alert])
        assert len(fresh3) == 1


# ───────────── ActionSummary Builder（Orchestrator 集成）─────────────

class TestActionBuilder:
    def test_after_hours_with_hypothesis(self):
        from kagent.metrics.action_builder import build_action_summary
        hyp = {"structure_type": "reversal", "guess": "若量能萎缩则反转延续", "confidence_label": "MEDIUM"}
        summary = build_action_summary("AFTER_HOURS", "2026-12-01", structure_hypothesis=hyp)
        assert summary.phase == "AFTER_HOURS"
        assert len(summary.items) >= 1
        assert any("reversal" in i.instruction for i in summary.items)

    def test_auction_confirmed(self):
        from kagent.metrics.action_builder import build_action_summary
        verdict = {"result": "confirmed", "stage": "auction"}
        summary = build_action_summary("AUCTION", "2026-12-01", auction_verdict=verdict)
        assert any(i.priority == "DO" and "开仓" in i.category for i in summary.items)

    def test_auction_falsified(self):
        from kagent.metrics.action_builder import build_action_summary
        verdict = {"result": "falsified", "stage": "auction"}
        summary = build_action_summary("AUCTION", "2026-12-01", auction_verdict=verdict)
        assert any(i.priority == "DON'T" for i in summary.items)

    def test_open_verify_falsified_with_holdings(self):
        from kagent.metrics.action_builder import build_action_summary
        verdict = {"result": "falsified"}
        holdings = [{"code": "SH600519"}]
        summary = build_action_summary("OPEN_VERIFY", "2026-12-01",
                                        open30_verdict=verdict, holdings=holdings)
        assert any(i.priority == "DON'T" for i in summary.items)
        assert any("减仓" in i.instruction for i in summary.items)

    def test_intraday_bull_trap(self):
        from kagent.metrics.action_builder import build_action_summary
        events = [{"conclusion": "bull_trap", "code": "SZ000001", "evidence": []}]
        summary = build_action_summary("INTRADAY", "2026-12-01", signal_events=events)
        assert any(i.priority == "DON'T" and "诱多" in i.instruction for i in summary.items)

    def test_risk_halt_forces_dont(self):
        from kagent.metrics.action_builder import build_action_summary
        summary = build_action_summary("INTRADAY", "2026-12-01", risk_halt=True)
        assert summary.risk_status == "HALT"
        assert any(i.priority == "DON'T" and i.category == "风控" for i in summary.items)

    def test_t_window_approved(self):
        from kagent.metrics.action_builder import build_action_summary
        intent = {"direction": "buy", "target": {"code": "SH600519"},
                  "size_ratio": 0.3, "risk_approved": True}
        summary = build_action_summary("T_WINDOW", "2026-12-01", trade_intent=intent)
        assert any(i.priority == "DO" and "做T" in i.category for i in summary.items)

    def test_close_empty_items(self):
        from kagent.metrics.action_builder import build_action_summary
        summary = build_action_summary("CLOSE", "2026-12-01")
        assert summary.items == []

    def test_risk_halt_phase(self):
        from kagent.metrics.action_builder import build_action_summary
        summary = build_action_summary("RISK_HALT", "2026-12-01", risk_halt=True)
        assert summary.risk_status == "HALT"
        assert len(summary.items) >= 1
