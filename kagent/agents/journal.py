"""JournalAgent 收盘日志 Agent（plan §5.2 / §9 Phase 6 / §16.4.6）。

职责：收盘后生成讨论摘要 + 计划 vs 实际偏差记录 + 假设准确率。
- **偏差记录、准确率由规则统计**（§16.3，LLM 不计算）
- LLM 仅生成 ``summary`` / ``deviation_narrative`` 叙述文本（每条引用 event_id）
- 不生成阈值建议（阈值建议由规则统计生成）
- 只写「待确认」偏差建议（§7.9 只追加，人工确认后落库）

铁律（§16.4.6）：每条叙述必须引用 event_id；不得生成阈值建议。
"""

from __future__ import annotations

from typing import Any

from kagent.contracts.journal import DeviationRecord, JournalEntry, ThresholdProposal
from kagent.llm.client import LLMClient
from kagent.prompts import get_registry


class JournalAgent:
    """收盘日志：偏差记录 + 假设准确率 + 讨论摘要。"""

    def __init__(self, llm: LLMClient | None = None) -> None:
        self.llm = llm

    def run(
        self,
        *,
        events: list[dict] | None = None,
        plan_scenario: str = "inline",
        actual_scenario: str | None = None,
        execution_note: str = "",
        verify_hit_num: int = 0,
        verify_total: int = 0,
        date: str = "",
        fail_rate_history: list[float] | None = None,   # O-06：炸板率最近 N 日序列
        fail_rate_threshold: float | None = None,       # O-06：炸板率阈值
        structure_actual: str | None = None,            # hypothesis_accuracy：规则判定的实际结构
        structure_guess: str | None = None,             # hypothesis_accuracy：LLM 判定的结构
    ) -> tuple[JournalEntry, list[DeviationRecord]]:
        """收盘日志主流程。

        :param events: 当日事件 ``[{event_id, agent, type, conclusion, timestamp}]``。
        :param plan_scenario: 预案档 above/inline/below。
        :param actual_scenario: 实际档（None=未定）。
        :param execution_note: 执行说明。
        :param verify_hit_num: 验证点命中数。
        :param verify_total: 验证点总数。
        :param date: 交易日。
        :param fail_rate_history: 炸板率最近 N 日序列（O-06 阈值提案用）。
        :param fail_rate_threshold: 炸板率阈值（O-06 阈值提案用）。
        :param structure_actual: 收盘快照重跑 RuleEngine 判定的实际结构（N-16 假设准确率）。
        :param structure_guess: LLM 在预案阶段判定的结构（用于比对 structure_correct）。
        :returns: ``(JournalEntry, [DeviationRecord])``。
        """
        events = events or []
        cited = [e.get("event_id") for e in events if e.get("event_id")]

        # ---------- 偏差记录（规则统计，N-16：实际档未知标未定）----------
        if actual_scenario is None:
            actual = None
            deviation = "未定（数据缺失）"
            degraded = True
        else:
            actual = actual_scenario
            degraded = False
            if actual == plan_scenario:
                deviation = "符合预期"
            else:
                deviation = f"预案{plan_scenario}档 vs 实际{actual}档"

        # ---------- 假设准确率（规则统计，N-16）----------
        hit_rate = round(verify_hit_num / verify_total, 4) if verify_total > 0 else None
        if structure_actual and structure_guess:
            structure_correct = (structure_actual == structure_guess)
        else:
            structure_correct = None
        hypothesis_accuracy = {
            "structure_correct": structure_correct,
            "verify_point_hit_rate": hit_rate,
        }

        # ---------- 阈值提案（O-06：规则统计，LLM 不生成）----------
        proposal = self._generate_threshold_proposal(
            fail_rate_history, fail_rate_threshold, date)
        threshold_suggestion = proposal.reason if proposal else ""

        records = [DeviationRecord(
            date=date,
            plan_scenario=plan_scenario,
            actual_scenario=actual,
            deviation=deviation,
            cause=execution_note,
            expected_verify=f"{verify_total} 个验证点",
            actual_verify=f"{verify_hit_num}/{verify_total} 命中",
            hypothesis_accuracy=hypothesis_accuracy,
            threshold_suggestion=threshold_suggestion,
            degraded=degraded,
        )]

        # ---------- 讨论摘要（LLM 文本 / 规则降级）----------
        summary, deviation_narrative = self._generate_summary(
            events, plan_scenario, actual, deviation, execution_note, cited, hit_rate
        )

        entry = JournalEntry(
            session_id=f"J-{date or 'day'}",
            summary=summary,
            deviation_narrative=deviation_narrative,
            cited_event_ids=cited[:20],  # 引用 event_id（§16.4.6）
            verify_hit_rate=hit_rate,
        )
        return entry, records

    # ---------- 摘要生成 ----------
    def _generate_summary(
        self, events: list[dict], plan_scenario: str, actual: str,
        deviation: str, execution_note: str, cited: list[str], hit_rate: float | None,
    ) -> tuple[str, str]:
        prompt = get_registry().get("P_JOURNAL_01")
        summary = deviation_narrative = ""
        if prompt is not None and self.llm is not None:
            try:
                rec = self.llm.invoke(
                    prompt_id="P_JOURNAL_01",
                    prompt_version=prompt.version,
                    context=[{
                        "role": "user",
                        "content": prompt.template.format(
                            events="; ".join(
                                f"{e.get('agent')}[{e.get('type')}]={e.get('conclusion')}"
                                for e in events[-10:]
                            ),
                            plan_scenario=plan_scenario,
                            actual=actual,
                            deviation=deviation,
                            execution=execution_note,
                            hit_rate=f"{(hit_rate * 100):.0f}%" if hit_rate is not None else "未统计",
                            cited="、".join(cited) or "无",
                        ),
                    }],
                    allowed_inputs=["events", "plan_scenario", "actual", "deviation", "cited"],
                )
                parsed = rec.parsed_output
                if isinstance(parsed, dict):
                    # N-17：summary 与 deviation_narrative 分别取，不得返回同一段文本
                    summary = parsed.get("summary") or parsed.get("deviation_narrative") or ""
                    deviation_narrative = parsed.get("deviation_narrative") \
                        or parsed.get("summary") or ""
            except Exception:
                summary = deviation_narrative = ""

        if not summary and not deviation_narrative:
            # 规则模板降级（§16.12）：纯文本拼接，引用 event_id
            # N-16：无事件时用"当日无信号事件"，不得写"无"
            cited_str = "、".join(cited) if cited else "当日无信号事件"
            summary = (
                f"{plan_scenario}档预案，实际{actual or '未定'}；验证点命中"
                f"{('%.0f%%' % (hit_rate * 100)) if hit_rate is not None else '未统计'}；"
                f"引用事件 {cited_str}。"
            )
            deviation_narrative = (
                f"偏差：{deviation}。执行：{execution_note or '按预案执行'}。引用事件 {cited_str}。"
            )

        return summary, deviation_narrative

    # ---------- O-06：阈值提案（规则统计，LLM 不生成）----------
    @staticmethod
    def _generate_threshold_proposal(
        fail_rate_history: list[float] | None, fail_rate_threshold: float | None, date: str,
    ) -> ThresholdProposal | None:
        """炸板率连续 N 日（≥3）偏离阈值 → 生成 ThresholdProposal。

        仅提案（``approved_by=None``），不写入语义记忆、不改变生效阈值（O-06：
        提案进 pending 表但人工采纳前不生效）。LLM 只写 reason，此处由规则统计生成。
        """
        if not fail_rate_history or fail_rate_threshold is None or len(fail_rate_history) < 3:
            return None
        recent = fail_rate_history[-3:]
        # 连续 N 日高于阈值 → 提高阈值；连续 N 日低于下限 → 降低阈值
        if all(v > fail_rate_threshold for v in recent):
            mean = round(sum(recent) / len(recent), 4)
            return ThresholdProposal(
                date=date,
                metric="fail_rate",
                current_value=mean,
                threshold=fail_rate_threshold,
                direction="raise",
                reason=f"炸板率连续{len(recent)}日>{fail_rate_threshold}（均值{mean:.2f}），建议上调阈值",
            )
        return None
