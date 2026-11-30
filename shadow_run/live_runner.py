"""真实数据影子运行（plan §1.3.1：用真实/历史行情驱动 orchestrator）。

与 ``scenarios.py`` 的合成剧本不同，本模块按交易日日期列表，逐日用 **DataAdapter
直连 fixture 真实行情** 构造 ``AgentState`` 初始输入（``market_snapshot`` /
``limit_up_pool`` / ``yesterday_limit_premium``），跑 ``invoke_orchestrator``，
收集各节点输出；再由 :mod:`shadow_run.labeler` 在**事后**（不穿越）打 ground-truth 标签。

铁律（§1.3.2）：标签只消费决策点之后的 bar——由 ``labeler._assert_no_lookahead`` 保证。
"""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any

from kagent.data.adapter import DataAdapter
from kagent.agents.orchestrator import invoke_orchestrator
from kagent.agents.sentinel import IntradaySentinel
from kagent.metrics.calibration import CalibrationStore
from shadow_run.labeler import Bar, DayLabels, label_structure
from shadow_run.scenarios import HOLDINGS

# 市场代理标的：kline 覆盖全部影子交易日，用于结构/T 标签（plan §1.3.2 结构判定用次日日线）
MARKET_PROXY_CODE = "SZ000001"


@dataclass
class LiveDayResult:
    """单交易日真实影子运行结果。"""

    date: str
    label: str = ""
    phase: str = ""
    structure: str = ""
    structure_confidence: float = 0.0
    # Area 3：校准器输入（pre-calibration），供记录样本用
    raw_structure_confidence: float = 0.0
    risk_halt: bool = False
    open30_falsified: bool = False
    risk_verdict: dict | None = None
    trade_intent: dict | None = None
    t_trade_direction: str | None = None
    trap_flags: list[dict] = field(default_factory=list)
    intraday_alerts: list[dict] = field(default_factory=list)
    degraded: list[str] = field(default_factory=list)
    error: str | None = None
    labels: DayLabels | None = None
    # Area 3：本批次共享的校准库（回传，供 LiveReport 统计 ECE）
    calibrators: CalibrationStore | None = None

    @property
    def ok(self) -> bool:
        return self.error is None

    def to_dict(self) -> dict:
        return {
            "date": self.date,
            "label": self.label,
            "phase": self.phase,
            "structure": self.structure,
            "structure_confidence": round(self.structure_confidence, 4),
            "raw_structure_confidence": round(self.raw_structure_confidence, 4),
            "risk_halt": self.risk_halt,
            "open30_falsified": self.open30_falsified,
            "risk_verdict": self.risk_verdict,
            "trade_intent": self.trade_intent,
            "t_trade_direction": self.t_trade_direction,
            "trap_flags": self.trap_flags,
            "intraday_alerts": self.intraday_alerts,
            "degraded": self.degraded,
            "labels": self.labels.to_dict() if self.labels else None,
            "error": self.error,
        }


def _build_initial_state(
    adapter: DataAdapter, date: str, holdings: list[dict] | None = None,
) -> dict[str, Any]:
    """用真实 fixture 行情构造 Phase 6 初始状态。"""
    snapshot = adapter.build_snapshot(as_of=f"{date} 15:00:00")
    limit_up_pool = adapter.get_limit_up_stocks(date)
    premium = adapter.get_yesterday_limit_premium(date)
    return {
        "phase": "IDLE",
        "trade_date": date,
        "market_snapshot": snapshot.model_dump(),
        "limit_up_pool": [s.model_dump() for s in limit_up_pool],
        "yesterday_limit_premium": premium.model_dump() if premium else None,
        "holdings": holdings or HOLDINGS,
        # 全自动闭环：预案经人工确认（plan D4 默认关闭人工中断）
        "human_confirm": True,
        "data_quality": "ok",
        "signal_events": [],
        "discussion": [],
        "risk_halt": False,
    }


def _extract(final_state: dict) -> dict:
    """从 orchestrator 终态抽取关键产出。"""
    from kagent.contracts.intraday import BEAR_TRAP, BULL_TRAP

    review = final_state.get("review_card") or {}
    hyp = final_state.get("structure_hypothesis") or {}
    risk = final_state.get("risk_verdict")
    intent = final_state.get("trade_intent")
    open30 = final_state.get("open30_verdict") or {}
    alerts = [
        a for d in final_state.get("discussion", []) for a in d.get("alerts", [])
    ]
    degraded = [
        d.get("detail") for d in final_state.get("degraded_alerts", []) if isinstance(d, dict)
    ]
    # 诱多/诱空告警 → 关键位（供事后标签）
    traps = []
    for a in alerts:
        if a.get("kind") in (BULL_TRAP, BEAR_TRAP):
            ref = None
            ev = a.get("evidence")
            if isinstance(ev, list):
                for item in ev:
                    if isinstance(item, dict) and item.get("ref"):
                        ref = item.get("ref")
                        break
            traps.append({
                "code": a.get("code") or "",
                "direction": "bull" if a.get("kind") == BULL_TRAP else "bear",
                "breakout_ref": float(ref) if ref is not None else None,
            })
    direction = None
    if intent:
        direction = "long" if intent.get("direction") in ("buy", "T_BUY") else "short"
    return {
        "structure": hyp.get("structure_type", ""),
        "structure_confidence": float(hyp.get("structure_confidence", 0.0) or 0.0),
        # Area 3：校准器输入（pre-calibration），供影子运行记录样本、量化 ECE
        "raw_structure_confidence": float(hyp.get("raw_structure_confidence", 0.0) or 0.0),
        "risk_halt": bool(final_state.get("risk_halt")),
        "open30_falsified": open30.get("result") == "falsified",
        "risk_verdict": risk,
        "trade_intent": intent,
        "t_trade_direction": direction,
        "trap_flags": traps,
        "intraday_alerts": alerts,
        "degraded": degraded,
    }


def _record_calibration_samples(res: LiveDayResult, calibrators: CalibrationStore) -> None:
    """Area 3：把当日「原始置信度 → ground-truth 标签」记为校准样本。

    两类信号（plan §3.3 DoD）：
    - ``structure``：结构判定，原始置信度 = ``res.raw_structure_confidence``（pre-calibration），
      正确性 = 结构标签是否为 ``match``。
    - ``intraday``：诱多/诱空，原始置信度 = 校准器输入 ``0.7``（sentinel.TRAP_RAW_CONFIDENCE），
      正确性 = 诱多/诱空标签是否为 ``real``。

    样本不足（< MIN_SAMPLES）时校准器保守降级，本函数仍照常记录——由报告角的
    ``status()`` 标"校准不足"而非假装高精度。
    """
    from kagent.agents.sentinel import IntradaySentinel

    labels = res.labels
    # 结构判定：仅 match/mismatch 产生方向性样本（unknown 无监督信号）
    if labels is not None and labels.structure is not None \
            and labels.structure.label in ("match", "mismatch"):
        correct = labels.structure.label == "match"
        calibrators.record("structure", res.raw_structure_confidence, correct)

    # 诱多/诱空：仅 real/false 产生样本
    if labels is not None:
        for t in labels.traps:
            if t.label in ("real", "false"):
                calibrators.record(
                    "intraday", IntradaySentinel.TRAP_RAW_CONFIDENCE, t.label == "real")


def run_live_day(
    adapter: DataAdapter,
    date: str,
    holdings: list[dict] | None = None,
    proxy_bars: list[Bar] | None = None,
    calibrators: CalibrationStore | None = None,
) -> LiveDayResult:
    """单交易日真实影子运行 + 事后标签。

    :param calibrators: Area 3 校准库；非 None 时把当日「原始置信度→ground-truth 标签」
        记为样本（结构判定 / 诱多/诱空两类），供事后量化 ECE before/after。
    """
    res = LiveDayResult(date=date)
    try:
        initial = _build_initial_state(adapter, date, holdings)
        final = invoke_orchestrator(initial)
        res.phase = final.get("phase", "")
        extracted = _extract(final)
        res.structure = extracted["structure"]
        res.structure_confidence = extracted["structure_confidence"]
        res.raw_structure_confidence = extracted["raw_structure_confidence"]
        res.risk_halt = extracted["risk_halt"]
        res.risk_verdict = extracted["risk_verdict"]
        res.trade_intent = extracted["trade_intent"]
        res.intraday_alerts = extracted["intraday_alerts"]
        res.degraded = extracted["degraded"]

        if proxy_bars is not None:
            from shadow_run.labeler import (
                label_intraday_trap, label_t_trade,
                _parse_ts, label_structure,
            )
            after = [b for b in proxy_bars if _parse_ts(b.ts) >= _parse_ts(date)]
            ref_bar = next((b for b in after if b.ts == date), None)
            structure_label = None
            if ref_bar is not None:
                structure_label = label_structure(date, res.structure, after, ref_bar.close)
            trap_labels = []
            for trap in res.trap_flags:
                ref = trap.get("breakout_ref")
                if not ref:
                    continue
                trap_labels.append(label_intraday_trap(
                    trap["code"], date, trap["direction"], ref, after))
            t_labels = []
            if res.t_trade_direction and res.trade_intent:
                code = (res.trade_intent.get("target") or {}).get("code") or res.trade_intent.get("code", "")
                t_labels.append(label_t_trade(code, date, res.t_trade_direction, after))
            res.labels = DayLabels(
                date=date, structure=structure_label, traps=trap_labels, t_trades=t_labels)

        # Area 3：把「原始置信度 → ground-truth 标签」记为校准样本（事后、不穿越）
        if calibrators is not None:
            _record_calibration_samples(res, calibrators)
    except Exception as exc:  # noqa: BLE001 - 影子运行捕获所有异常
        res.error = str(exc)
    return res


def run_live(
    dates: list[str],
    *,
    fixture_dir: str = "data/fixtures",
    holdings: list[dict] | None = None,
    proxy_code: str = MARKET_PROXY_CODE,
    proxy_bars: list[Bar] | None = None,
    calibrators: CalibrationStore | None = None,
) -> list[LiveDayResult]:
    """逐日真实影子运行。

    :param proxy_bars: 预构造的代理标的日线（避免逐日重读 fixture）；缺省内部构造。
    :param calibrators: Area 3 校准库；缺省新建**内存态**库并记录样本（不污染
        持久化 ``data/calibration.json``，保证测试隔离）。每个结果回传该库，
        供 :class:`LiveReport` 统计 ECE before/after。
    """
    adapter = DataAdapter(fixture_dir=fixture_dir)
    store = calibrators or CalibrationStore()  # 内存态：不污染持久化校准库
    if proxy_bars is None:
        raw = adapter._read_fixture_stock(proxy_code) or {}  # noqa: SLF001
        from shadow_run.labeler import bars_from_kline
        proxy_bars = bars_from_kline(raw.get("kline", []))
    try:
        days = [run_live_day(adapter, d, holdings, proxy_bars, calibrators=store) for d in dates]
    finally:
        adapter.close()
    # 把校准库回传每个结果，供 LiveReport 统计 ECE
    for d in days:
        d.calibrators = store
    return days


@dataclass
class LiveReport:
    """真实影子运行汇总（plan §1.3.3：四类命中率 + per-rule 统计）。

    四类命中率基于“结构判定对错”这一 ground-truth（labeler 事后标注，无穿越）：
    把每个有结构日的判定建模为二分类（mismatch=正例，open30_falsified=预测），
    据此算 TP/FP/FN/TN。
    """

    days: list[LiveDayResult]

    # ───────────── Area 3：置信度校准（plan §3.3 DoD）───────────────
    @property
    def _calibrators(self) -> CalibrationStore | None:
        """本批次共享的校准库（回传自 run_live）；无则 None。"""
        return self.days[0].calibrators if self.days else None

    @property
    def calibration_status(self) -> dict[str, str]:
        """各信号校准状态（UI 角标）：样本不足标"校准不足"。"""
        store = self._calibrators
        if store is None:
            return {}
        return {name: store.status(name) for name in ("structure", "intraday")}

    def calibration_ece(self, name: str) -> dict | None:
        """某信号校准前后 ECE 量化（before/after）；样本不足返回 None。"""
        store = self._calibrators
        return store.calibration_ece(name) if store is not None else None

    @property
    def calibration_ece_summary(self) -> dict:
        """两类信号（结构 / 诱多/诱空）的 ECE before/after 汇总。"""
        return {
            "structure": self.calibration_ece("structure"),
            "intraday": self.calibration_ece("intraday"),
            "status": self.calibration_status,
        }

    # ───────────── 结构判定准确率 ─────────────
    @property
    def structure_accuracy(self) -> float:
        labels = [
            d.labels.structure for d in self.days
            if d.labels and d.labels.structure
            and d.labels.structure.label in ("match", "mismatch")
        ]
        if not labels:
            return 0.0
        return sum(1 for l in labels if l.label == "match") / len(labels)

    # ───────────── 做 T 胜率 ─────────────
    @property
    def t_trade_win_rate(self) -> float:
        labels = [
            t for d in self.days
            if d.labels for t in d.labels.t_trades
            if t.label in ("win", "loss")
        ]
        if not labels:
            return 0.0
        return sum(1 for t in labels if t.label == "win") / len(labels)

    # ───────────── 证伪二分类统计 ─────────────
    def _falsify_confusion(self) -> dict[str, int]:
        """TP/FP/FN/TN：预测=open30 证伪，实际=结构标签 mismatch。"""
        tp = fp = fn = tn = 0
        for d in self.days:
            label = d.labels.structure if (d.labels and d.labels.structure) else None
            if not label or label.label not in ("match", "mismatch"):
                continue  # 无 ground-truth 的日不参与
            actual_wrong = label.label == "mismatch"
            predicted = d.open30_falsified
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
    def falsify_hit_rate(self) -> float:
        """真证伪命中率 = TP / (TP + FN)（漏报补语：召回率）。"""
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

    # ───────────── per-rule（按结构类型 = R_STRUCT 分支）统计 ─────────────
    @property
    def per_rule_stats(self) -> dict[str, dict]:
        """按结构类型（每条 R_STRUCT 分支）统计 judged/correct/wrong/accuracy。"""
        stats: dict[str, dict] = {}
        for d in self.days:
            label = d.labels.structure if (d.labels and d.labels.structure) else None
            if not label or label.label not in ("match", "mismatch"):
                continue
            st = label.decision_structure
            bucket = stats.setdefault(st, {"judged": 0, "correct": 0, "wrong": 0})
            bucket["judged"] += 1
            if label.label == "match":
                bucket["correct"] += 1
            else:
                bucket["wrong"] += 1
        for bucket in stats.values():
            bucket["accuracy"] = round(bucket["correct"] / bucket["judged"], 4) \
                if bucket["judged"] else 0.0
        return stats

    # ───────────── 汇总 ─────────────
    @property
    def no_uncaught_exceptions(self) -> bool:
        return all(d.ok for d in self.days)

    @property
    def labeled_days(self) -> list[str]:
        return [d.date for d in self.days if d.labels and d.labels.has_labels]

    def to_dict(self) -> dict:
        return {
            "days": [d.to_dict() for d in self.days],
            "summary": {
                "total_days": len(self.days),
                "no_uncaught_exceptions": self.no_uncaught_exceptions,
                "labeled_days": self.labeled_days,
                "structure_accuracy": round(self.structure_accuracy, 4),
                "falsify_hit_rate": round(self.falsify_hit_rate, 4),
                "false_positive_rate": round(self.false_positive_rate, 4),
                "false_negative_rate": round(self.false_negative_rate, 4),
                "t_trade_win_rate": round(self.t_trade_win_rate, 4),
                "confusion": self._falsify_confusion(),
                "per_rule_stats": self.per_rule_stats,
                # Area 3：置信度校准——两类信号 ECE before/after + 校准状态角标
                "calibration": self.calibration_ece_summary,
            },
        }


def run_live_report(
    dates: list[str], **kwargs,
) -> LiveReport:
    """运行真实影子运行并返回带指标汇总的 LiveReport。

    透传 ``**kwargs``（含 ``calibrators``）至 :func:`run_live`。
    """
    days = run_live(dates, **kwargs)
    return LiveReport(days=days)
