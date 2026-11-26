"""Open30Agent 开盘 30 分钟验证（plan §6.2 / §7.3 / §16.4.5）。

职责：开盘 30 分钟对照验证点打勾并输出裁决；**判定纯规则**，LLM 仅生成
``new_structure_hint`` 说明文本（§16.3）。徽章只由验证 Agent 写入。

硬边界：
- 不调用 LLM 做判定；结构/证伪由规则引擎判定。
- 阈值（plan §6.2）：板块涨停≥6 家（抱团）；龙头封板不晚于昨日；炸板率>25% 为证伪。
"""

from __future__ import annotations

from typing import Any

from kagent.agents.auction import _verdict_result
from kagent.contracts.verification import VerificationVerdict
from kagent.llm.client import LLMClient
from kagent.prompts import get_registry

# 备选结构 → 规则模板说明（LLM 不可用时的降级文本，§16.12）
_FALLBACK_HINT = {
    "reversal": "原结构假设在开盘 30 分钟被证伪，市场转向撤退（reversal），暂停观察池开仓。",
    "chaos": "原结构假设在开盘 30 分钟不再成立，市场进入混沌（chaos），轮动快无主线，以观望为主。",
    "range_bound": "原结构假设在开盘 30 分钟未获确认，市场维持震荡（range_bound），暂不开新仓。",
    "weak": "原结构假设在开盘 30 分钟证伪，市场转弱（weak），暂停开仓。",
}


class Open30Agent:
    """开盘 30 分钟验证：板块涨停 / 龙头封板 / 炸板率。"""

    # 阈值（plan §6.2）
    SECTOR_LIMIT_UP_MIN = 6     # 板块涨停≥6 家（抱团）
    FAIL_LIMIT_MAX = 0.25       # 炸板率>25% 为证伪

    def __init__(self, llm: LLMClient | None = None) -> None:
        self.llm = llm or LLMClient()

    def run(
        self,
        *,
        sector_limit_up: int,
        leader_board_time_ok: bool,
        fail_limit_rate: float,
        structure_type: str,
        hypothesis_id: str,
        fallback_structure: str = "reversal",
    ) -> tuple[VerificationVerdict, str]:
        """开盘 30 分钟验证。

        :param sector_limit_up: 开盘 30 分钟板块涨停家数。
        :param leader_board_time_ok: 龙头封板是否不晚于昨日。
        :param fail_limit_rate: 炸板率（0~1）。
        :param structure_type: 本轮规则引擎判定的结构（回写契约）。
        :param hypothesis_id: 被验证的假设卡 id（H-YYYYMMDD）。
        :param fallback_structure: 证伪后的备选结构。
        :returns: ``(VerificationVerdict, new_structure_hint)``。
        """
        matched: list[str] = []
        failed: list[str] = []
        confirmed = 0
        falsified = 0
        pending = 0
        refs: list[str] = []

        # 1. 板块涨停≥6 家（抱团延续）
        if sector_limit_up >= self.SECTOR_LIMIT_UP_MIN:
            confirmed += 1
            matched.append(f"板块涨停{sector_limit_up}≥{self.SECTOR_LIMIT_UP_MIN}家")
            refs.append("sector_limit_up")
        else:
            falsified += 1
            failed.append(f"板块涨停{sector_limit_up}< {self.SECTOR_LIMIT_UP_MIN}家")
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

        # 3. 炸板率>25% 为证伪（证伪条件，非确认条件）
        if fail_limit_rate > self.FAIL_LIMIT_MAX:
            falsified += 1
            failed.append(f"炸板率{fail_limit_rate:.0%}>{self.FAIL_LIMIT_MAX:.0%}")
            refs.append("fail_limit_rate")

        result = _verdict_result(confirmed, falsified, pending)
        verdict = VerificationVerdict(
            stage="open30",
            hypothesis_id=hypothesis_id,
            structure_type=structure_type,
            confirmed=confirmed,
            falsified=falsified,
            pending=pending,
            result=result,
            matched_points=matched,
            failed_points=failed,
            suggested_action=(
                "仓位≤40%，持仓触发证伪即减仓，暂停观察池开仓" if result != "confirmed" else ""
            ),
            evidence_refs=refs,
        )

        # LLM 仅生成 new_structure_hint 说明文本（仅 falsified 时有意义）
        hint = self._generate_hint(verdict, fallback_structure)
        return verdict, hint

    def _generate_hint(self, verdict: VerificationVerdict, fallback_structure: str) -> str:
        """LLM 生成说明文本；失败/离线走规则模板降级（§16.12）。

        仅当 verdict.result != "confirmed" 时才需要新结构提示；confirmed 时返回空。
        """
        if verdict.result == "confirmed":
            return ""

        prompt = get_registry().get("P_OPEN30_01")
        if prompt is not None:
            context = [{
                "role": "user",
                "content": prompt.template.format(
                    rule_verdict=f"result={verdict.result} failed_points={verdict.failed_points}",
                    failed_points="、".join(verdict.failed_points) or "无",
                    sector_stats=f"板块涨停{verdict.confirmed}/{len(verdict.matched_points)} 命中",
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
            except Exception:  # noqa: BLE001 - LLM 不可用即降级
                pass

        # 规则模板降级（§16.12）
        return _FALLBACK_HINT.get(fallback_structure, "原结构假设不再成立，转向备选结构。")
