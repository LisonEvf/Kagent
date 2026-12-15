"""结果追踪器（RSI Phase 0 核心：把「预测」变成「可证伪的回填」）。

OutcomeTracker 是 RSI 反馈闭环的引擎：分析发出时只记录 ``hypothesis``，
此后按预设偏移（默认 T+1 / T+3 / T+5 交易日）向 :class:`QuoteProvider` 拉取
标的实际收益率，判定方向是否正确、回填 ``outcome``，并生成 LLM 逻辑解释。

设计要点（plan §0 协议）：
- **数据决定方向，LLM 只解释**：``direction_correct`` 由实际收益率与预测方向
  比较得出，LLM 不介入；``logic_validation`` 才交给 LLM（无网关则模板降级）。
- **幂等**：已回填的偏移（``checked_offsets``）不重复计算；重跑安全。
- **只追加**：目标结果按 code upsert，不删除；状态只 ``pending→verified``。

离线：测试注入 :class:`StaticQuoteProvider`（返回合成收益）即可跑通。
"""

from __future__ import annotations

from dataclasses import dataclass
from datetime import datetime, timedelta
from typing import Protocol, runtime_checkable

from .contracts import (
    ANALYSIS_TYPE,
    AnalysisRecord,
    TargetPrediction,
)
from .store import FeedbackStore


@dataclass
class TargetReturn:
    """QuoteProvider 返回的单标的区间结果。"""

    return_pct: float
    benchmark_return_pct: float | None = None  # 基准收益（用于 outperform 校验）


@runtime_checkable
class QuoteProvider(Protocol):
    """行情接口抽象：生产环境封装 DataAdapter / opentdx；测试返回合成数据。"""

    def get_target_return(
        self, code: str, from_date: str, to_date: str
    ) -> TargetReturn: ...


# 方向判定死区（%）：小于该幅度的波动视为「未兑现」，避免噪声误判
UP_THRESHOLD = 0.3


class OutcomeTracker:
    """按 T+N 偏移回填分析结果。"""

    def __init__(
        self,
        store: FeedbackStore,
        quote_provider: QuoteProvider,
        offsets: tuple[int, ...] = (1, 3, 5),
        deadband: float = UP_THRESHOLD,
        llm_provider: object | None = None,
    ) -> None:
        self.store = store
        self.quote = quote_provider
        self.offsets = tuple(sorted(set(offsets)))
        self.deadband = deadband
        # 兼容 StreamProxyClient / FallbackLLMProvider 的 .complete 签名
        self.llm = getattr(llm_provider, "complete", None) if llm_provider else None

    # ── 日期映射（P0 用自然日；生产可替换为交易日历）──
    def _offset_date(self, base_iso: str, offset: int) -> str:
        base = datetime.fromisoformat(base_iso[:19])
        return (base + timedelta(days=offset)).strftime("%Y-%m-%d")

    # ── 方向判定（纯数据，非 LLM）──
    def _classify(
        self,
        target: TargetPrediction,
        return_pct: float,
        benchmark: float | None,
    ) -> tuple[str | None, bool | None]:
        """返回 (observed_direction, direction_correct)。

        up/down/sideways 按收益符号判定；outperform/underperform 相对基准。
        无法判定时返回 (None, None)。
        """
        if target.direction is None:
            return None, None
        up = self.deadband
        if target.direction in ("up", "down", "sideways"):
            observed = "up" if return_pct > up else ("down" if return_pct < -up else "sideways")
            correct = {
                "up": return_pct > up,
                "down": return_pct < -up,
                "sideways": -up <= return_pct <= up,
            }[target.direction]
            return observed, correct
        # outperform / underperform 相对基准
        rel = (return_pct - benchmark) if benchmark is not None else return_pct
        if rel > up:
            observed = "up"
        elif rel < -up:
            observed = "down"
        else:
            observed = "sideways"
        correct = (rel > up) if target.direction == "outperform" else (rel < -up)
        return observed, correct

    # ── 单条记录回填（到达验证时点）──
    def _verify_record(self, record: AnalysisRecord, offset: int) -> bool:
        """在 offset 偏移处回填该记录所有目标并 finalize。返回是否处理。

        幂等：已回填的偏移（``checked_offsets``）不重复。
        """
        if offset in record.outcome.checked_offsets:
            return False
        from_date = record.timestamp.strftime("%Y-%m-%d")
        to_date = self._offset_date(record.timestamp.isoformat(), offset)
        now = datetime.now().isoformat()
        returns: list[float] = []
        correct_count = 0
        total_signed = 0
        for target in record.outcome.targets:
            ret = self.quote.get_target_return(target.code, from_date, to_date)
            observed, correct = self._classify(target, ret.return_pct, ret.benchmark_return_pct)
            payload = target.model_dump()
            payload.update({
                "actual_return_pct": round(ret.return_pct, 4),
                "observed_direction": observed,
                "direction_correct": correct,
                "checked_at": now,
            })
            self.store.update_target(record.id, TargetPrediction(**payload))
            returns.append(ret.return_pct)
            if correct is not None:
                correct_count += 1 if correct else 0
                total_signed += 1
        updated_offsets = sorted(set(record.outcome.checked_offsets) | {offset})
        self._recompute(record, returns, correct_count, total_signed, updated_offsets)
        return True

    def _recompute(
        self,
        record: AnalysisRecord,
        returns: list[float],
        correct_count: int,
        total_signed: int,
        offsets: list[int],
    ) -> None:
        """回填后重算聚合收益与方向命中率，并更新 checked_offsets。"""
        current = self.store.get_record(record.id)
        if current is None:
            return
        outcome = current.outcome
        outcome.checked_offsets = offsets
        outcome.aggregate_return_pct = round(sum(returns) / len(returns), 4) if returns else None
        outcome.direction_accuracy = (
            round(correct_count / total_signed, 4) if total_signed else None
        )
        # 到达验证偏移即最终验证（无目标记录仅校验逻辑，direction_accuracy 为 None）
        if offsets:
            self.store.finalize_record(
                record.id,
                status="verified",
                direction_accuracy=outcome.direction_accuracy,
                aggregate_return_pct=outcome.aggregate_return_pct,
            )
            # 生成逻辑解释（LLM 或模板降级）
            self._validate_logic(self.store.get_record(record.id))

    def _validate_logic(self, record: AnalysisRecord) -> None:
        """LLM 解释逻辑是否与结果一致；无网关走模板。"""
        text = self._template_logic(record)
        if not self.llm:
            self.store.set_logic_validation(record.id, text)
            return
        context = [{
            "role": "user",
            "content": (
                f"分析类型：{record.analysis_type}\n核心逻辑：{record.core_logic}\n"
                f"方向命中率：{record.outcome.direction_accuracy}，"
                f"组合收益：{record.outcome.aggregate_return_pct}%\n"
                f"用一句话判断该逻辑是否被结果支持。"
            ),
        }]
        try:
            raw = self.llm("rsi-logic", context, {"temperature": 0.2})
            text = str(raw)[:500]
        except Exception as exc:  # noqa: BLE001 - 模板降级
            from kagent.runtime import faults as _faults
            _faults.record('silent.rsi.outcome_tracker:188', exc, kind="degraded")
        self.store.set_logic_validation(record.id, text)

    def _template_logic(self, record: AnalysisRecord) -> str:
        acc = record.outcome.direction_accuracy
        agg = record.outcome.aggregate_return_pct
        if acc is None:
            return "方向数据不足，暂无法评估逻辑。"
        if acc >= 0.7:
            verdict = "结果支持该逻辑。"
        elif acc <= 0.3:
            verdict = "结果与该逻辑相悖，逻辑大概率证伪。"
        else:
            verdict = "结果与逻辑方向基本中性，证据不足。"
        return (
            f"该分析方向命中率 {acc:.0%}（{record.direction_correct_count}/"
            f"{record.direction_total}），组合收益 {agg}%。{verdict}"
        )

    # ── 批量待回填 ──
    def run_checks(
        self,
        analysis_type: ANALYSIS_TYPE | None = None,
        verified: bool = False,
        offsets: tuple[int, ...] | None = None,
    ) -> int:
        """扫描所有未验证记录，对每个未检查偏移回填。返回本次处理的记录数。

        供定时任务（如每日收盘后）调用。
        """
        offsets = self.offsets if offsets is None else tuple(sorted(set(offsets)))
        # verified=False（默认）→ 只处理 pending；verified=True → 已验证的
        records = self.store.list_records(
            analysis_type=analysis_type, verified=verified
        )
        processed = 0
        for record in records:
            if record.outcome.status != "pending":
                continue
            # 选验证偏移：第一个 >= 预期周期的；缺省取末偏移
            target_offset = next(
                (o for o in offsets if o >= record.expected_horizon_days),
                offsets[-1],
            )
            if self._verify_record(record, target_offset):
                processed += 1
        return processed
