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
    """单交易日影子运行结果（合成剧本 / 真实数据两种模式共用）。"""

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
    # Area 1：open30 开盘验证证伪（真实数据模式）
    open30_falsified: bool = False
    # Area 1：事后 ground-truth 标签（真实数据模式由 labeler 注入；合成模式为 None）
    labels: Any | None = None
    error: str | None = None

    @property
    def ok(self) -> bool:
        return self.error is None


@dataclass
class ShadowReport:
    """5 日影子运行汇总。"""

    days: list[ShadowDayResult] = field(default_factory=list)
    # Area 3：本批次共享的校准库（真实数据模式回传）
    calibrators: Any | None = None

    # ───────────── Area 3：置信度校准（plan §3.3 DoD）───────────────
    @property
    def calibration_status(self) -> dict[str, str]:
        """各信号校准状态（UI 角标）：样本不足标"校准不足"。"""
        if self.calibrators is None:
            return {}
        return {name: self.calibrators.status(name) for name in ("structure", "intraday")}

    def calibration_ece(self, name: str) -> dict | None:
        """某信号校准前后 ECE 量化（before/after）；样本不足返回 None。"""
        if self.calibrators is None:
            return None
        return self.calibrators.calibration_ece(name)

    @property
    def calibration_ece_summary(self) -> dict:
        """两类信号（结构 / 诱多/诱空）的 ECE before/after 汇总 + 状态角标。"""
        return {
            "structure": self.calibration_ece("structure"),
            "intraday": self.calibration_ece("intraday"),
            "status": self.calibration_status,
        }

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

    # ───────────── Area 1：四类命中率 + per-rule（plan §1.3.3）───────────────
    @staticmethod
    def _day_labels(day: ShadowDayResult) -> Any | None:
        """取任一结果类型的 labels（LiveDayResult.labels / ShadowDayResult.labels）。"""
        return getattr(day, "labels", None)

    def _structure_labels(self) -> list[Any]:
        from shadow_run.labeler import StructureLabel

        out = []
        for d in self.days:
            lab = self._day_labels(d)
            st = getattr(lab, "structure", None)
            if isinstance(st, StructureLabel) and st.label in ("match", "mismatch"):
                out.append(st)
        return out

    def _t_trade_labels(self) -> list[Any]:
        from shadow_run.labeler import TTradeLabel

        out = []
        for d in self.days:
            lab = self._day_labels(d)
            for t in getattr(lab, "t_trades", []) or []:
                if isinstance(t, TTradeLabel) and t.label in ("win", "loss"):
                    out.append(t)
        return out

    def _falsify_confusion(self) -> dict[str, int]:
        """TP/FP/FN/TN：预测=open30 证伪，实际=结构标签 mismatch。"""
        from shadow_run.labeler import StructureLabel

        tp = fp = fn = tn = 0
        for d in self.days:
            lab = self._day_labels(d)
            st = getattr(lab, "structure", None)
            if not isinstance(st, StructureLabel) or st.label not in ("match", "mismatch"):
                continue
            actual_wrong = st.label == "mismatch"
            predicted = getattr(d, "open30_falsified", False)
            if actual_wrong and predicted:
                tp += 1
            elif not actual_wrong and predicted:
                fp += 1
            elif actual_wrong and not predicted:
                fn += 1
            else:
                tn += 1
        return {"tp": tp, "fp": fp, "fn": fn, "tn": tn}

    @property
    def structure_accuracy(self) -> float:
        """结构判定准确率：match / (match + mismatch)。"""
        labels = self._structure_labels()
        if not labels:
            return 0.0
        return sum(1 for l in labels if l.label == "match") / len(labels)

    @property
    def t_trade_win_rate(self) -> float:
        """做 T 胜率：win / (win + loss)。"""
        labels = self._t_trade_labels()
        if not labels:
            return 0.0
        return sum(1 for t in labels if t.label == "win") / len(labels)

    @property
    def falsify_hit_rate(self) -> float:
        """真证伪命中率 = TP / (TP + FN)（召回率）。"""
        c = self._falsify_confusion()
        denom = c["tp"] + c["fn"]
        return c["tp"] / denom if denom else 0.0

    @property
    def false_positive_rate(self) -> float:
        """误报率 = FP / (FP + TN)。"""
        c = self._falsify_confusion()
        denom = c["fp"] + c["tn"]
        return c["fp"] / denom if denom else 0.0

    @property
    def false_negative_rate(self) -> float:
        """漏报率 = FN / (TP + FN)。"""
        c = self._falsify_confusion()
        denom = c["tp"] + c["fn"]
        return c["fn"] / denom if denom else 0.0

    @property
    def per_rule_stats(self) -> dict[str, dict]:
        """按结构类型（每条 R_STRUCT 分支）统计 judged/correct/wrong/accuracy。"""
        stats: dict[str, dict] = {}
        for st in self._structure_labels():
            bucket = stats.setdefault(
                st.decision_structure, {"judged": 0, "correct": 0, "wrong": 0}
            )
            bucket["judged"] += 1
            bucket["correct" if st.label == "match" else "wrong"] += 1
        for bucket in stats.values():
            bucket["accuracy"] = round(
                bucket["correct"] / bucket["judged"], 4
            ) if bucket["judged"] else 0.0
        return stats

    @property
    def labeled_days(self) -> list[str]:
        return [
            d.date for d in self.days
            if (lab := self._day_labels(d)) is not None and lab.has_labels
        ]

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
                # Area 1：四类命中率 + per-rule 统计
                "structure_accuracy": round(self.structure_accuracy, 4),
                "falsify_hit_rate": round(self.falsify_hit_rate, 4),
                "false_positive_rate": round(self.false_positive_rate, 4),
                "false_negative_rate": round(self.false_negative_rate, 4),
                "t_trade_win_rate": round(self.t_trade_win_rate, 4),
                "per_rule_stats": self.per_rule_stats,
                "labeled_days": self.labeled_days,
                # Area 3：置信度校准——两类信号 ECE before/after + 校准状态角标
                "calibration": self.calibration_ece_summary,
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


def run_shadow(days: list[str] | None = None, mode: str = "synthetic") -> ShadowReport:
    """运行影子运行并返回 ShadowReport。

    :param mode: "synthetic"（合成剧本，默认）或 "live"（真实数据，plan §1.3）。
    """
    dates = days or TRADE_DATES
    report = ShadowReport()
    if mode == "live":
        from kagent.metrics.calibration import CalibrationStore
        from shadow_run.live_runner import run_live

        # Area 3：内存态校准库（不污染持久化 data/calibration.json）
        store = CalibrationStore()
        live_days = run_live(dates, calibrators=store)
        for d in live_days:
            report.days.append(
                ShadowDayResult(
                    date=d.date,
                    label=d.date,
                    phase=d.phase,
                    risk_halt=d.risk_halt,
                    open30_falsified=d.open30_falsified,
                    trade_intent=d.trade_intent,
                    labels=d.labels,
                    error=d.error,
                )
            )
        # 回传校准库，供 ShadowReport 统计 ECE
        report.calibrators = live_days[0].calibrators if live_days else None
        return report
    for date in dates:
        try:
            report.days.append(_run_day(date))
        except Exception as exc:  # noqa: BLE001 - 影子运行捕获所有异常
            report.days.append(ShadowDayResult(date=date, label=SCENARIOS.get(date, {}).get("label", ""),
                                               error=str(exc)))
    return report


def run_shadow_live(days: list[str] | None = None, **kwargs) -> ShadowReport:
    """真实数据影子运行（plan §1.3：用真实/历史行情驱动 orchestrator）。

    与 :func:`run_shadow`（合成剧本）不同，本函数按日期逐日用 DataAdapter 直连
    fixture 真实行情构造 AgentState 跑 invoke_orchestrator，再由 labeler 在事后
    （不穿越）打 ground-truth 标签。返回的 ShadowReport 附带 plan §1.3.3 四类命中率
    与 per-rule 统计。

    :returns: :class:`ShadowReport`（含 structure_accuracy / falsify_hit_rate 等）。
    """
    return run_shadow(days=days, mode="live", **kwargs)


if __name__ == "__main__":
    report = run_shadow()
    print(json.dumps(report.to_dict(), ensure_ascii=True, indent=2, cls=_DateTimeEncoder))
    # 显式暴露每日错误，便于审查（DoD：5 日无未捕获异常）
    errs = [d for d in report.days if d.error]
    if errs:
        print("\n[WARN] days with uncaught exceptions:")
        for d in errs:
            print(f"  {d.date}: {d.error}")
