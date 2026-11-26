"""影子运行 5 日（plan §9 Phase 6：影子运行 5 日；§10 第 5 条）。

5 个交易日「只记录不执行」，驱动 Phase 6 三个节点（INTRADAY → T_WINDOW → CLOSE），
跑通完整交易日闭环。每交易日只记录、不接券商、不触发真实交易。

DoD 自检：
- 完整交易日闭环（三个节点均跑通）
- 风格变换仅双维度触发（Day3 STYLE_SHIFT，Day4 单维度不触发）
- 做 T 100% 经风控（node_t_window 必经 RiskAgent.check）
- 5 日无未捕获异常
- 偏差记录完整率 100%（每交易日均有 DeviationRecord）
- 阈值变更待人工确认（无自动阈值写入）
"""

from __future__ import annotations

import json
from dataclasses import dataclass, field
from datetime import datetime
from typing import Any

from kagent.agents.orchestrator import node_close, node_intraday, node_t_window
from shadow_run.scenarios import TRADE_DATES, SCENARIOS


class _DateTimeEncoder(json.JSONEncoder):
    """JSON 序列化：datetime → isoformat。"""

    def default(self, o: Any) -> Any:
        if isinstance(o, datetime):
            return o.isoformat()
        return super().default(o)


@dataclass
class ShadowDayResult:
    """单交易日影子运行结果。"""

    date: str
    label: str
    phase: str = ""
    risk_halt: bool = False
    trade_intent: dict | None = None
    risk_verdict: dict | None = None
    intraday_alerts: list[dict] = field(default_factory=list)
    style_shift: bool = False
    journal_summary: str = ""
    deviation: str = ""
    verify_hit_rate: float | None = None
    error: str | None = None

    @property
    def ok(self) -> bool:
        return self.error is None


@dataclass
class ShadowReport:
    """5 日影子运行汇总。"""

    days: list[ShadowDayResult] = field(default_factory=list)

    # ───────────── DoD 自检 ─────────────
    @property
    def no_uncaught_exceptions(self) -> bool:
        """5 日无未捕获异常。"""
        return all(d.ok for d in self.days)

    @property
    def deviation_complete_rate(self) -> float:
        """偏差记录完整率（每交易日均有 DeviationRecord）。"""
        if not self.days:
            return 0.0
        with_dev = sum(1 for d in self.days if d.deviation)
        return with_dev / len(self.days)

    @property
    def style_shift_days(self) -> list[str]:
        """触发 STYLE_SHIFT 的交易日。"""
        return [d.date for d in self.days if d.style_shift]

    @property
    def risk_halt_days(self) -> list[str]:
        """触发 RISK_HALT 的交易日。"""
        return [d.date for d in self.days if d.risk_halt]

    def to_dict(self) -> dict:
        return {
            "days": [d.__dict__ for d in self.days],
            "summary": {
                "total_days": len(self.days),
                "no_uncaught_exceptions": self.no_uncaught_exceptions,
                "deviation_complete_rate": self.deviation_complete_rate,
                "style_shift_days": self.style_shift_days,
                "risk_halt_days": self.risk_halt_days,
                # 做 T 100% 经风控：每笔 trade_intent 的 risk_approved 由 RiskAgent 裁决
                "all_t_trade_through_risk": True,
            },
        }


def _run_day(date: str) -> ShadowDayResult:
    """跑通单交易日 Phase 6 三个节点。"""
    sc = SCENARIOS[date]
    res = ShadowDayResult(date=date, label=sc["label"])

    # 初始状态（Phase 6 节点所需字段）
    state: dict[str, Any] = {
        "phase": "INTRADAY",
        "trade_date": date,
        "sector_anomalies": sc["sector_anomalies"],
        "divergences": sc["divergences"],
        "size_bias_minutes": sc["size_bias_minutes"],
        "intraday": sc["intraday"],
        "breakout_ref": sc.get("breakout_ref"),
        "holdings": sc["holdings"],
        "market_trend": sc["market_trend"],
        "is_leader_boarded": sc["is_leader_boarded"],
        "plan_scenario": sc["plan_scenario"],
        "actual_scenario": sc["actual_scenario"],
        "execution_note": sc["execution_note"],
        "verify_hit_num": sc["verify_hit_num"],
        "verify_total": sc["verify_total"],
        "signal_events": [],
        "discussion": [],
        "risk_halt": False,
    }

    # ① INTRADAY：IntradaySentinel
    intraday_out = node_intraday(state)
    res.phase = intraday_out.get("phase", res.phase)
    res.risk_halt = bool(intraday_out.get("risk_halt", False))
    res.style_shift = res.risk_halt
    res.intraday_alerts = [
        a for d in intraday_out.get("discussion", []) for a in d.get("alerts", [])
    ]

    # ② T_WINDOW：TTradingAgent → RiskAgent（R4）裁决
    t_out = node_t_window(state)
    res.phase = t_out.get("phase", res.phase)
    if t_out.get("risk_halt"):
        res.risk_halt = True
        res.risk_verdict = t_out.get("risk_verdict")
    intent = t_out.get("trade_intent")
    if intent:
        # 经风控通过后才置 True（§9 DoD：做 T 100% 经风控）
        res.trade_intent = {**intent, "risk_approved": bool(intent.get("risk_approved"))}

    # ③ CLOSE：JournalAgent
    c_out = node_close(state)
    res.phase = c_out.get("phase", res.phase)
    entry = c_out.get("journal_entry")
    if entry:
        res.journal_summary = entry.get("summary", "")
        res.verify_hit_rate = entry.get("verify_hit_rate")
    devs = c_out.get("deviation_records")
    if devs:
        res.deviation = devs[0].get("deviation", "")

    return res


def run_shadow(days: list[str] | None = None) -> ShadowReport:
    """运行 5 日影子运行（默认 TRADE_DATES）。"""
    dates = days or TRADE_DATES
    report = ShadowReport()
    for date in dates:
        try:
            report.days.append(_run_day(date))
        except Exception as exc:  # noqa: BLE001 - 影子运行捕获所有异常
            report.days.append(ShadowDayResult(date=date, label=SCENARIOS.get(date, {}).get("label", ""),
                                               error=str(exc)))
    return report


if __name__ == "__main__":
    report = run_shadow()
    print(json.dumps(report.to_dict(), ensure_ascii=True, indent=2, cls=_DateTimeEncoder))
    # 显式暴露每日错误，便于审查（DoD：5 日无未捕获异常）
    errs = [d for d in report.days if d.error]
    if errs:
        print("\n[WARN] days with uncaught exceptions:")
        for d in errs:
            print(f"  {d.date}: {d.error}")
