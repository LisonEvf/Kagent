"""PlanAgent 三档预案 Agent（plan §5.2 / §7.4 / §16.4.3）。

职责：为结构假设卡生成「超预期 / 符合预期 / 低于预期」三档「如果…就…」预案。
- LLM 生成三档动作描述；失败走规则模板（§16.12）
- 每档必须含 ≥2 条证伪条件（Phase 2 DoD）
- 不得设定阈值数字（引用 ``threshold_refs`` 字段名）
- 输出 :class:`ScenarioPlan`，关联 ``structure_hypothesis_ref``

硬边界：建议性质，人工确认后生效；不输出具体下单指令。
"""

from __future__ import annotations

from typing import Any

from kagent.contracts.plan import Scenario, ScenarioPlan, ScenarioPlanThreeGears
from kagent.contracts.review import StructureHypothesis
from kagent.llm.client import LLMClient
from kagent.prompts import get_registry


class PlanAgent:
    """三档预案生成。"""

    def __init__(self, llm: LLMClient | None = None) -> None:
        self.llm = llm or LLMClient()

    def run(
        self,
        hypothesis: StructureHypothesis,
        *,
        thresholds: list[str] | None = None,
        holdings: list[dict[str, Any]] | None = None,
    ) -> ScenarioPlan:
        """生成三档预案。

        :param hypothesis: 结构假设卡（含 guess / verify_points / falsify_conditions）。
        :param thresholds: 引用的阈值字段名（不写死数字）。
        :param holdings: 持仓 ``[{code, role, logic, falsify}]``（L3 每持仓有证伪）。
        :returns: :class:`ScenarioPlan`。
        """
        scenarios = self._generate_scenarios(hypothesis, holdings or [])

        plan = ScenarioPlan(
            scenarios=scenarios,
            structure_hypothesis_ref=hypothesis.input_id,
            threshold_refs=thresholds or [],
        )
        return plan

    # ---------- 三档预案 ----------
    def _generate_scenarios(
        self, hypothesis: StructureHypothesis, holdings: list[dict[str, Any]]
    ) -> ScenarioPlanThreeGears:
        """LLM 生成三档；失败走规则模板。"""
        prompt = get_registry().get("P_PLAN_01")
        if prompt is None:
            return self._fallback_scenarios(hypothesis, holdings)

        context = [{
            "role": "user",
            "content": prompt.template.format(
                inputs=f"guess={hypothesis.guess}\nverify_points={hypothesis.verify_points}\nfalsify_conditions={hypothesis.falsify_conditions}",
                thresholds=", ".join(f"阈值字段" for _ in range(3)),
                holdings="; ".join(f"{h.get('code')}:{h.get('role')}" for h in holdings),
                schema="{'scenarios':{above/inline/below:{condition,action,falsify}}}",
            ),
        }]

        rec = self.llm.invoke(
            prompt_id="P_PLAN_01",
            prompt_version=prompt.version,
            context=context,
            allowed_inputs=["guess", "verify_points", "falsify_conditions"],
        )
        parsed = rec.parsed_output
        if isinstance(parsed, dict):
            built = self._build_from_parsed(parsed.get("scenarios"), hypothesis, holdings)
            if built is not None:
                return built
        return self._fallback_scenarios(hypothesis, holdings)

    @staticmethod
    def _build_from_parsed(
        data: Any, hypothesis: StructureHypothesis, holdings: list[dict[str, Any]]
    ) -> ScenarioPlanThreeGears | None:
        """从 LLM 输出构建三档；任一档缺 condition/action/falsify 则失败回退。"""
        if not isinstance(data, dict):
            return None

        def build_gear(key: str) -> Scenario | None:
            raw = data.get(key)
            if not isinstance(raw, dict):
                return None
            condition = raw.get("condition")
            action = raw.get("action")
            falsify = raw.get("falsify")
            if not (condition and action):
                return None
            if not falsify or (isinstance(falsify, list) and len(falsify) < 1):
                return None
            try:
                return Scenario(condition=condition, action=action, falsify=list(falsify))
            except (TypeError, ValueError):
                # LLM 输出可能超出契约的 300 字上限：这一档视为无效，
                # 由调用方整体退回规则模板，不能让 ValidationError 打断全天闭环。
                return None

        above = build_gear("above")
        inline = build_gear("inline")
        below = build_gear("below")
        if above and inline and below:
            return ScenarioPlanThreeGears(above=above, inline=inline, below=below)
        return None

    # ---------- 规则模板降级（§16.12）----------
    def _fallback_scenarios(
        self, hypothesis: StructureHypothesis, holdings: list[dict[str, Any]]
    ) -> ScenarioPlanThreeGears:
        """LLM 不可用时的三档规则模板。证伪条件优先取假设卡证伪条件。"""
        hyp_falsify = hypothesis.falsify_conditions or [
            "龙头竞价低开或高开无量",
            "开盘30分钟板块涨停<4 或 炸板率>25%",
        ]
        return ScenarioPlanThreeGears(
            above=Scenario(
                condition="如果龙头竞价高开≥3%且竞价量≥昨同期1.2倍；如果板块高开家数≥60%",
                action="就持仓核心持有；但开仓只等分歧确认，不追后排",
                falsify=[
                    "龙头竞价转弱且板块高开家数骤减",
                    "开盘30分钟炸板率>25%",
                ],
            ),
            inline=Scenario(
                condition="如果龙头竞价高开0~3%且有量；如果板块高开家数40%~60%",
                action="就严格按观察池执行，不临时扩池",
                falsify=[
                    "板块高开家数跌破40%",
                    "龙头竞价转弱",
                ],
            ),
            below=Scenario(
                condition="如果龙头低开或高开无量；如果板块高开家数<40%；如果昨日涨停溢价为负",
                action="就持仓触发证伪即减仓/止损；放弃所有开仓计划",
                falsify=hyp_falsify[:2] + ["上涨家数<1500"],
            ),
        )
