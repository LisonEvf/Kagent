"""Open30Agent 开盘 30 分钟验证（plan §6.2 / §7.3 / §16.4.5 / C6）。

职责：开盘 30 分钟对照 ``hypothesis.verify_points.open30`` 逐条打勾并输出裁决；
**判定纯规则**，LLM 仅生成 ``hint_text`` 说明文本（§16.3）。徽章只由验证 Agent 写入。

C6（审计 N-11 / M-12）：
- 阈值按 ``structure_type`` 从 ``threshold_config("open30.sector_limit_up.{s}")`` 读
  （抱团 6、普涨放宽、妖股不适用）；
- 新增确认点「非主线上涨家数不继续恶化」（metric ``advance_non_main``）；
- ``verdict.new_structure_hint``（结构枚举，规则写）与 ``verdict.hint_text``（LLM 写）拆分。

硬边界：
- 不调用 LLM 做判定；结构/证伪由规则引擎判定。
- 返回仅 :class:`VerificationVerdict`（``hint_text`` 在其上）。
"""

from __future__ import annotations

from typing import Any

from kagent.agents.auction import _verdict_result
from kagent.contracts.base import ChartMark
from kagent.contracts.verification import VerificationVerdict
from kagent.llm.client import LLMClient
from kagent.prompts import get_registry
from kagent.runtime.ids import next_event_id
from kagent.rules.thresholds import threshold_config

# 备选结构 → 规则模板说明（LLM 不可用时的降级文本，§16.12）
_FALLBACK_HINT = {
    "reversal": "原结构假设在开盘 30 分钟被证伪，市场转向撤退（reversal），暂停观察池开仓。",
    "chaos": "原结构假设在开盘 30 分钟不再成立，市场进入混沌（chaos），轮动快无主线，以观望为主。",
    "range_bound": "原结构假设在开盘 30 分钟未获确认，市场维持震荡（range_bound），暂不开新仓。",
    "weak": "原结构假设在开盘 30 分钟证伪，市场转弱（weak），暂停开仓。",
}


class Open30Agent:
    """开盘 30 分钟验证：板块涨停（按结构阈值）/ 龙头封板 / 非主线 / 炸板率。"""

    def __init__(self, llm: LLMClient | None = None) -> None:
        self.llm = llm or LLMClient()

    def run(
        self,
        *,
        sector_limit_up: int,
        leader_board_time_ok: bool,
        fail_limit_rate: float,
        advance_non_main: float | None,
        structure_type: str,
        hypothesis_id: str,
        fallback_structure: str = "reversal",
        event_time: str = "",
    ) -> VerificationVerdict:
        """开盘 30 分钟验证（C6）。

        :param sector_limit_up: 开盘 30 分钟板块涨停家数。
        :param leader_board_time_ok: 龙头封板是否不晚于昨日。
        :param fail_limit_rate: 炸板率（0~1）。
        :param advance_non_main: 非主线上涨家数（相对前日）；None=缺失。
        :param structure_type: 本轮规则引擎判定的结构（决定阈值）。
        :param hypothesis_id: 被验证的假设卡 id（H-YYYYMMDD）。
        :param fallback_structure: 证伪后的备选结构。
        :param event_time: 事件时间 HH:MM（供 chart_marks）。
        :returns: ``VerificationVerdict``（``hint_text`` 在其上）。
        """
        matched: list[str] = []
        failed: list[str] = []
        refs: list[str] = []
        confirmed = 0
        falsified = 0
        pending = 0

        # 1. 板块涨停家数（阈值按结构类型，N-11）
        if structure_type == "speculation":
            # 妖股不适用板块涨停确认点（N-11）
            pass
        elif sector_limit_up is None:
            pending += 1
            refs.append("sector_limit_up")
        else:
            limit_threshold = threshold_config(
                f"open30.sector_limit_up.{structure_type}", default=6
            )
            if sector_limit_up >= limit_threshold:
                confirmed += 1
                matched.append(f"板块涨停{sector_limit_up}≥{limit_threshold}家（{structure_type}）")
                refs.append("sector_limit_up")
            else:
                falsified += 1
                failed.append(f"板块涨停{sector_limit_up}< {limit_threshold}家（{structure_type}）")
                refs.append("sector_limit_up")

        # 2. 龙头封板不晚于昨日
        if leader_board_time_ok:
            confirmed += 1
            matched.append("龙头封板不晚于昨日")
            refs.append("leader_board_time")
        else:
            falsified += 1
            failed.append("龙头封板晚于昨日")
            refs.append("leader_board_time")

        # 3. 非主线上涨家数不继续恶化（N-11 新增确认点）
        if advance_non_main is None:
            pending += 1
            refs.append("advance_non_main")
        else:
            am_threshold = threshold_config(
                f"open30.advance_non_main.{structure_type}", default=0.0
            )
            if advance_non_main >= am_threshold:
                confirmed += 1
                matched.append(f"非主线上涨家数{advance_non_main}≥{am_threshold}")
                refs.append("advance_non_main")
            else:
                falsified += 1
                failed.append(f"非主线上涨家数{advance_non_main}< {am_threshold}")
                refs.append("advance_non_main")

        # 4. 炸板率>25% 为证伪（证伪条件，非确认条件）
        fail_threshold = threshold_config("open30.fail_limit_max", default=0.25)
        if fail_limit_rate > fail_threshold:
            falsified += 1
            failed.append(f"炸板率{fail_limit_rate:.0%}>{fail_threshold:.0%}")
            refs.append("fail_limit_rate")

        result = _verdict_result(confirmed, falsified, pending)
        new_structure_hint = fallback_structure if result != "confirmed" else None
        hint_text = self._generate_hint(result, fallback_structure, matched, failed)

        # C6：图表标记（供 E 阶段核验面板回溯）
        _date_part = hypothesis_id.split("-")[1] if "-" in hypothesis_id else "day"
        event_id = next_event_id(_date_part, "open30")
        chart_marks = [
            ChartMark(
                time=event_time or "09:45",
                type=result,
                stage="open30",
                result=result,
                event_id=event_id,
            )
        ]

        return VerificationVerdict(
            stage="open30",
            hypothesis_id=hypothesis_id,
            structure_type=structure_type,
            confirmed=confirmed,
            falsified=falsified,
            pending=pending,
            result=result,
            matched_points=matched,
            failed_points=failed,
            new_structure_hint=new_structure_hint,
            hint_text=hint_text,
            suggested_action=(
                "仓位≤40%，持仓触发证伪即减仓，暂停观察池开仓" if result != "confirmed" else ""
            ),
            evidence_refs=refs,
            event_id=event_id,
            chart_marks=chart_marks,
            written_by="Open30Agent",
        )

    def _generate_hint(
        self, result: str, fallback_structure: str, matched: list[str], failed: list[str]
    ) -> str:
        """LLM 生成说明文本；失败/离线走规则模板降级（§16.12）。

        仅当 ``result != "confirmed"`` 时才需要新结构提示；confirmed 时返回空。
        """
        if result == "confirmed":
            return ""

        prompt = get_registry().get("P_OPEN30_01")
        if prompt is not None:
            context = [{
                "role": "user",
                "content": prompt.template.format(
                    rule_verdict=f"result={result} failed_points={failed}",
                    failed_points="、".join(failed) or "无",
                    sector_stats=f"板块涨停{len(matched)} 命中",
                    fallback_structure=fallback_structure,
                ),
            }]
            rec: Any = None
            try:
                rec = self.llm.invoke(
                    prompt_id="P_OPEN30_01",
                    prompt_version=prompt.version,
                    context=context,
                    allowed_inputs=["rule_verdict", "failed_points", "sector_stats"],
                )
                parsed = rec.parsed_output
                if isinstance(parsed, dict) and parsed.get("new_structure_hint_text"):
                    return str(parsed["new_structure_hint_text"])
            except Exception as exc:  # noqa: BLE001 - LLM 不可用即降级
                from kagent.runtime import faults as _faults
                _faults.record('silent.agents.open30:199', exc, kind="degraded")

        # 规则模板降级（§16.12）
        return _FALLBACK_HINT.get(fallback_structure, "原结构假设不再成立，转向备选结构。")
