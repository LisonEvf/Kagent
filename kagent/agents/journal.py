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

from kagent.contracts.journal import DeviationRecord, JournalEntry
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
    ) -> tuple[JournalEntry, list[DeviationRecord]]:
        """收盘日志主流程。

        :param events: 当日事件 ``[{event_id, agent, type, conclusion, timestamp}]``。
        :param plan_scenario: 预案档 above/inline/below。
        :param actual_scenario: 实际档（None=未定）。
        :param execution_note: 执行说明。
        :param verify_hit_num: 验证点命中数。
        :param verify_total: 验证点总数。
        :param date: 交易日。
        :returns: ``(JournalEntry, [DeviationRecord])``。
        """
        events = events or []
        cited = [e.get("event_id") for e in events if e.get("event_id")]

        # ---------- 偏差记录（规则统计）----------
        actual = actual_scenario or plan_scenario
        deviation = "" if actual == plan_scenario else f"预案{plan_scenario}档 vs 实际{actual}档"
        records = [DeviationRecord(
            plan_scenario=plan_scenario,
            actual_scenario=actual,
            deviation=deviation or "符合预期",
            cause=execution_note,
            expected_verify=f"{verify_total} 个验证点",
            actual_verify=f"{verify_hit_num}/{verify_total} 命中",
        )]

        # ---------- 假设准确率（规则统计）----------
        hit_rate = round(verify_hit_num / verify_total, 4) if verify_total > 0 else None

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
        text = ""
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
                    text = parsed.get("summary") or parsed.get("deviation_narrative") or ""
            except Exception:
                text = ""

        if not text:
            # 规则模板降级（§16.12）：纯文本拼接，引用 event_id
            cited_str = "、".join(cited) or "无"
            summary = (
                f"{plan_scenario}档预案，实际{actual}；验证点命中"
                f"{('%.0f%%' % (hit_rate * 100)) if hit_rate is not None else '未统计'}；"
                f"引用事件 {cited_str}。"
            )
            deviation_narrative = (
                f"偏差：{deviation}。执行：{execution_note or '按预案执行'}。引用事件 {cited_str}。"
            )
            return summary, deviation_narrative

        return text, text
