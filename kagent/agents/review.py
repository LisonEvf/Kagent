"""ReviewAgent 复盘 Agent（plan §5.2 / §7.3 / §16.4.2）。

职责：四维复盘（大盘/板块/个股/自我）+ 结构定性。
- **结构类型由规则引擎判定**（LLM 不得自行判定，§16.1 硬边界）
- LLM 只生成 ``guess``（可证伪陈述）+ ``reasoning_chain`` 摘要
- LLM 不可用或校验失败 → 规则模板降级（§16.12）
- 输出 :class:`ReviewCard` + :class:`StructureHypothesis`，写情景记忆（只追加）

硬边界：只读行情，写情景记忆；不输出买卖指令。
"""

from __future__ import annotations

from typing import Any

from kagent.agents.flow import FlowAgent
from kagent.config import settings
from kagent.contracts.review import ReviewCard, StructureHypothesis
from kagent.contracts.market import MarketSnapshot
from kagent.contracts.verification import VerifyPoint
from kagent.llm.client import LLMClient
from kagent.metrics.calibration import CalibrationStore
from kagent.rules.engine import RuleEngine

# Area 3：结构判定校准器（持久化到 data/calibration.json）
_calibrators = CalibrationStore(settings.calibration_store_path)

# P_REVIEW_01 允许引用的输入字段白名单（validate 与结果兜底共用，避免两处漂移）
REVIEW_INPUT_FIELDS = (
    "limit_up", "limit_down", "fail_limit", "advance_count",
    "decline_count", "large_small_diff", "limit_up_ratio",
)


class ReviewAgent:
    """盘后复盘：结构判定 + 可证伪假设卡。"""

    def __init__(
        self,
        engine: RuleEngine | None = None,
        llm: LLMClient | None = None,
        flow: FlowAgent | None = None,
        calibrators: CalibrationStore | None = None,
    ) -> None:
        self.engine = engine or RuleEngine()
        self.llm = llm or LLMClient()
        self.flow = flow or FlowAgent()
        self.calibrators = calibrators or _calibrators
        self._last_result: Any = None

    # ---------- 主入口 ----------
    def run(
        self,
        snapshot: MarketSnapshot,
        *,
        date: str = "",
        holdings: list[dict[str, Any]] | None = None,
        size_bias: dict | None = None,
        sector_flow: dict | None = None,
        self_review: dict | None = None,
    ) -> tuple[ReviewCard, StructureHypothesis]:
        """复盘主流程：规则判定结构 → LLM 生成 guess → 组装卡片。

        :returns: ``(ReviewCard, StructureHypothesis)``。
        """
        # 1. 规则引擎判定结构类型（硬边界：LLM 不判定）
        max_boards = self._max_boards(snapshot)
        result = self.engine.evaluate_structure(
            snapshot, max_boards=max_boards,
            top_sector_limit_up=self._top_sector_limit_up(snapshot),
        )
        structure_type = result.structure_type

        # 资金背离标注（FlowAgent，只标注）—— 结果写入 ReviewCard.flow_divergence（C3.4）
        divergence = self.flow.run(snapshot, sector_flows=snapshot.sector_inflow or None)

        # 2. 生成可证伪 guess（LLM 或规则模板）+ 推理链
        guess, reasoning_chain = self._generate_guess(result, snapshot, structure_type)

        # Area 3：结构置信度经校准器（样本不足时原样返回，UI 标"校准不足"）
        structure_confidence = self.calibrators.calibrate("structure", result.confidence)

        # 3. 组装 StructureHypothesis
        hyp = StructureHypothesis(
            guess=guess,
            structure_confidence=structure_confidence,
            # Area 3：校准器输入（pre-calibration），供影子运行事后记录样本
            raw_structure_confidence=result.confidence,
            structure_type=structure_type,
            fallback_structure=self._fallback_structure(structure_type),
            verify_points=self._default_verify_points(structure_type),
            falsify_conditions=self._default_falsify_conditions(structure_type),
            reasoning_chain=reasoning_chain,
        )

        # 4. 组装 ReviewCard
        card = ReviewCard(
            structure_hypothesis=hyp,
            holdings=holdings or [],
            flow_divergence=[d.model_dump() for d in divergence],
        )

        # 记录最后一次规则结果，供 to_envelope 回填 rules_hit
        self._last_result = result

        return card, hyp

    def to_envelope(self, card: ReviewCard, hyp: StructureHypothesis) -> Any:
        """组装统一信封（Phase 2 DoD：每结论含 input_refs/reasoning_chain/rules_hit）。"""
        from kagent.contracts.base import (
            InputRecord, ReasoningChainStep, RuleHit, UnifiedEnvelope,
        )
        input_refs = [InputRecord(
            input_id=f"snapshot_{hyp.input_id}",
            kind="snapshot",
            ref=f"snapshot_{hyp.input_id}",
            summary=self._evidence_summary_from_hyp(hyp),
        )]
        reasoning = [ReasoningChainStep(
            step=s.get("step", i + 1),
            input_field=s.get("input_field", "limit_up"),
            rule=s.get("rule", "R_STRUCT_01"),
            conclusion=s.get("conclusion", ""),
        ) for i, s in enumerate(hyp.reasoning_chain)]
        rules = [RuleHit(rule_id=h.rule_id, result=True, detail=h.detail)
                 for h in (self._last_result.rule_hits if self._last_result else [])]
        return UnifiedEnvelope(
            agent_id="ReviewAgent",
            input_refs=input_refs,
            reasoning_chain=reasoning,
            rules_hit=rules,
            verdict="pending",
            structure_type=hyp.structure_type,
            parsed_output={"guess": hyp.guess},
        )

    # ---------- guess 生成 ----------
    def _generate_guess(
        self, result: Any, snapshot: MarketSnapshot, structure_type: str
    ) -> tuple[str, list[dict]]:
        """LLM 生成 guess + reasoning_chain；失败/冲突走规则模板。

        :returns: ``(guess, reasoning_chain)``。
        """
        from kagent.prompts import get_registry

        prompt = get_registry().get("P_REVIEW_01")
        if prompt is None:
            return self._fallback_guess(structure_type, snapshot), []

        context = [{
            "role": "user",
            "content": prompt.template.format(
                职责="盘后复盘与结构假设卡生成",
                structure_type=structure_type,
                fallback_structure=self._fallback_structure(structure_type),
                inputs=self._evidence_summary(snapshot),
                rules_hit="; ".join(h.rule_id for h in result.rule_hits),
                schema="{'guess':'string','reasoning_chain':[{'step','input_field','rule','conclusion'}]}",
            ),
        }]

        rec = self.llm.invoke(
            prompt_id="P_REVIEW_01",
            prompt_version=prompt.version,
            context=context,
            allowed_inputs=list(REVIEW_INPUT_FIELDS),
            expected_structure=structure_type,  # Area 6：LLM 输出结构类型冲突时一致性降级
        )
        parsed = rec.parsed_output
        guess = (parsed.get("guess") if isinstance(parsed, dict) else "") or ""
        reasoning_chain = (parsed.get("reasoning_chain") if isinstance(parsed, dict) else []) or []
        if not guess or not self._is_falsifiable(guess):
            guess = self._fallback_guess(structure_type, snapshot)
        # reasoning_chain 的 input_field 必须在本次 allowed_inputs 白名单内。
        # LLMClient 的校验是主防线；这里再兜一次，防止模型输出游离字段后
        # 进入 to_envelope 的契约层（类型: list[ReasoningChainStep]）。
        allowed_fields = set(REVIEW_INPUT_FIELDS)
        reasoning_chain = [
            {**s, "step": i}
            for i, s in enumerate(
                (s for s in reasoning_chain
                 if isinstance(s, dict)
                 and str(s.get("input_field") or "") in allowed_fields),
                1,
            )
        ]
        if not reasoning_chain:
            # 规则模板降级：构造一条最小推理链
            reasoning_chain = [{
                "step": 1,
                "input_field": "limit_up",
                "rule": result.rule_hits[0].rule_id if result.rule_hits else "R_STRUCT_01",
                "conclusion": f"规则引擎判定 {structure_type}（fallback 模板）",
            }]
        return guess, reasoning_chain

    # ---------- 规则模板降级（§16.12）----------
    def _fallback_guess(self, structure_type: str, snapshot: MarketSnapshot) -> str:
        """LLM 不可用时的规则模板 guess（§16.12 降级示例）。"""
        cond = f"涨停家数维持{snapshot.limit_up}以上且龙头溢价为正"
        return f"若{cond}则{structure_type}延续，否则转向{self._fallback_structure(structure_type)}"

    @staticmethod
    def _is_falsifiable(guess: str) -> bool:
        """guess 必须是可证伪陈述：含『若…则…否则』。"""
        return "若" in guess and "否则" in guess and ("则" in guess or "就" in guess)

    # ---------- 默认验证点 / 证伪条件 ----------
    @staticmethod
    def _fallback_structure(structure_type: str) -> str:
        """备选结构映射：主线延续 → 撤退/混沌。"""
        if structure_type in ("trend_continuation", "grouping", "euphoria"):
            return "reversal"
        return "range_bound"

    @staticmethod
    def _default_verify_points(structure_type: str) -> dict[str, list[VerifyPoint]]:
        """三段结构化验证点：竞价 / 开盘30 / 盘中（C5）。

        每点含 ``metric``（白名单）+ ``comparator`` + ``threshold_ref``，
        由验证 Agent 逐条对照；``threshold_ref`` 指向 ``threshold_config`` 键。
        """
        return {
            "auction": [
                VerifyPoint(stage="auction", text=f"{structure_type} 龙头高开≥2% 且有量",
                            metric="leader_open_pct", comparator="ge",
                            threshold_ref="auction.open_pct_min"),
                VerifyPoint(stage="auction", text="竞价量≥昨同期 1.2 倍",
                            metric="auction_volume_ratio", comparator="ge",
                            threshold_ref="auction.volume_ratio_min"),
                VerifyPoint(stage="auction", text=f"{structure_type} 板块高开家数≥50%",
                            metric="sector_high_open_ratio", comparator="ge",
                            threshold_ref="auction.sector_high_open_min"),
            ],
            "open30": [
                VerifyPoint(stage="open30", text="板块涨停≥6",
                            metric="sector_limit_up", comparator="ge",
                            threshold_ref="open30.sector_limit_up"),
                VerifyPoint(stage="open30", text="龙头封板不晚于昨日",
                            metric="leader_board_time_ok", comparator="bool"),
                VerifyPoint(stage="open30", text="炸板率<25%",
                            metric="fail_limit_rate", comparator="le",
                            threshold_ref="open30.fail_limit_rate"),
            ],
            "intraday": [
                VerifyPoint(stage="intraday", text=f"{structure_type} 大小盘背离持续30分钟",
                            metric="size_bias_minutes", comparator="ge",
                            threshold_ref="intraday.size_bias_minutes", optional=True),
                VerifyPoint(stage="intraday", text="新板块≥3只异动",
                            metric="sector_anomaly_count", comparator="ge",
                            threshold_ref="intraday.sector_anomaly_count", optional=True),
            ],
        }

    @staticmethod
    def _default_falsify_conditions(structure_type: str) -> list[str]:
        """≥2 条证伪条件（Phase 2 DoD）。"""
        return [
            f"龙头竞价低开或高开无量",
            f"开盘30分钟板块涨停<4 或 炸板率>25%",
            f"跌停家数突增、上涨家数<1500",
        ]

    # ---------- 证据摘要 ----------
    @staticmethod
    def _evidence_summary(snapshot: MarketSnapshot) -> str:
        return (
            f"涨停{snapshot.limit_up} 跌停{snapshot.limit_down} "
            f"炸板率{snapshot.limit_up_ratio} 上涨{snapshot.advance_count} 下跌{snapshot.decline_count} "
            f"大小盘差{snapshot.large_small_diff}"
        )

    @staticmethod
    def _evidence_summary_from_hyp(hyp: StructureHypothesis) -> str:
        return f"结构 {hyp.structure_type}，证伪条件 {len(hyp.falsify_conditions)} 条，验证点 {len(hyp.verify_points)} 个"

    @staticmethod
    def _max_boards(snapshot: MarketSnapshot) -> int:
        # 从 sector_stats 取最高连板（SectorMember 无 boards 属性；连板高度来自板块级统计）
        return max((s.max_boards for s in snapshot.sector_stats), default=0)

    @staticmethod
    def _top_sector_limit_up(snapshot: MarketSnapshot) -> int:
        # A3：从 sector_stats 取最高板块涨停数（旧 top_sectors 兜底已删）
        return max((s.limit_up_count for s in snapshot.sector_stats), default=0)
