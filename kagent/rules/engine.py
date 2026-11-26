"""规则引擎 R_STRUCT：结构类型判定（plan §6.1 + C2 RuleEngine v2）。

复盘时点，结构类型由规则引擎依据 MarketSnapshot + 涨停池判定，
LLM 只生成 ``guess`` / ``reasoning_chain``，不得自行判定结构类型（硬边界）。

判定优先级（从高到低，命中即返回）：
1. 撤退 reversal：炸板率>25% / 上涨<1500 / 跌停≥10（plan §6.1）
2. 情绪高章 euphoria：涨停≥80 且 连板高度≥5 且 炸板率<20%
3. 普涨 trend_continuation：上涨≥3500 且 涨停≥60 且 跌停≤5 且 大小盘同涨
4. 抱团 grouping：涨停集中（单板块≥8 家）或 主线连板≥3 且 中军稳
5. 妖股炒作 speculation：独立连板≥3 但 涨停总数<40 且 无中军
6. 混沌 chaos：无≥5 家板块 且 炸板率高 且 涨停分散
7. 默认 range_bound（震荡）

C2 v2 增强：
- :class:`RuleResult` 新增 ``confidence``（命中强度归一 ∈[0,1]）与
  ``missing_inputs``（缺数据时降低置信度）；
- 置信度按命中结构的信号强度归一，缺数据（涨停池/板块统计为空）时下降。
"""

from __future__ import annotations

from dataclasses import dataclass, field

from kagent.contracts.base import (
    ReasoningChainStep,
    RuleHit,
    STRUCTURE_TYPE,
)
from kagent.contracts.market import MarketSnapshot


@dataclass
class _PoolLike:
    """最小涨停池接口：boards(code, date) / 提供 max_boards()。"""

    def max_boards(self, date: str) -> int:  # pragma: no cover - 抽象
        raise NotImplementedError


class RuleEngine:
    """结构类型判定引擎。阈值来自 threshold_config（语义记忆），默认值见 plan §6.1。"""

    def __init__(self, thresholds: dict | None = None) -> None:
        # 默认阈值（plan §6.1）；生产环境从语义记忆读取，人工确认后生效
        self.t = {
            "puzhang_advance": 3500,   # 普涨：上涨家数
            "puzhang_limit_up": 60,    # 普涨：涨停家数
            "puzhang_limit_down": 5,   # 普涨：跌停家数
            "euphoria_limit_up": 80,   # 情绪高潮：涨停家数
            "euphoria_boards": 5,      # 情绪高潮：连板高度
            "euphoria_fail": 0.20,     # 情绪高潮：炸板率上限
            "tuicui_fail": 0.25,       # 撤退：炸板率
            "tuicui_advance": 1500,    # 撤退：上涨家数
            "tuicui_limit_down": 10,   # 撤退：跌停家数
            "grouping_sector": 8,      # 抱团：单板块涨停家数
            "grouping_boards": 3,      # 抱团：主线连板高度
            "yaogu_limit_up": 40,      # 妖股炒作：涨停总数上限
            "yaogu_boards": 3,         # 妖股炒作：独立连板高度
            "hunxao_limit_up": 40,     # 混沌：涨停上限
            "hunxao_fail": 0.20,       # 混沌：炸板率
        }
        if thresholds:
            self.t.update(thresholds)

    def evaluate_structure(
        self,
        snapshot: MarketSnapshot,
        max_boards: int = 0,
        top_sector_limit_up: int = 0,
    ) -> "RuleResult":
        """判定结构类型。

        :param snapshot: 全市场快照。
        :param max_boards: 涨停池连板高度（当日）。
        :param top_sector_limit_up: 涨停最集中板块的家数（抱团判定）。
        """
        hits: list[RuleHit] = []
        steps: list[ReasoningChainStep] = []

        def hit(rule_id: str, result: bool, detail: str, evidence: list[str]) -> None:
            hits.append(RuleHit(rule_id=rule_id, result=result, detail=detail, evidence=evidence))

        st = self._pick_structure(snapshot, max_boards, top_sector_limit_up, hit, steps)
        missing = self._missing_inputs(snapshot)
        base = self._base_confidence(st, snapshot, max_boards, top_sector_limit_up)
        confidence = max(0.0, min(1.0, base - 0.15 * len(missing)))
        return RuleResult(
            structure_type=st, confidence=confidence, missing_inputs=missing,
            rule_hits=hits, reasoning_chain=steps,
        )

    # ---------- 优先级判定（命中即返回结构类型）----------

    def _pick_structure(
        self,
        snapshot: MarketSnapshot,
        max_boards: int,
        top_sector_limit_up: int,
        hit,
        steps,
    ) -> STRUCTURE_TYPE:
        advance = snapshot.advance_count
        limit_up = snapshot.limit_up
        limit_down = snapshot.limit_down
        denom = limit_up + snapshot.fail_limit
        fail = round(snapshot.fail_limit / denom, 4) if denom > 0 else 0.0
        size_diff = abs(snapshot.large_small_diff)

        # 1. 撤退 reversal
        if fail > self.t["tuicui_fail"] or advance < self.t["tuicui_advance"] or limit_down >= self.t["tuicui_limit_down"]:
            hit("R_STRUCT_04", True,
                f"撤退：炸板率{fail:.2f}>0.25 或 上涨{advance}<1500 或 跌停{limit_down}>=10",
                ["fail_limit_ratio", "advance_count", "limit_down"])
            steps.append(ReasoningChainStep(
                step=1, input_field="fail_limit_ratio", rule="R_STRUCT_04",
                conclusion=f"证伪主线延续，结构切换为撤退(reversal)"))
            return "reversal"

        # 2. 情绪高章 euphoria
        if limit_up >= self.t["euphoria_limit_up"] and max_boards >= self.t["euphoria_boards"] and fail < self.t["euphoria_fail"]:
            hit("R_STRUCT_03", True,
                f"情绪高潮：涨停{limit_up}>=80 且 连板{max_boards}>=5 且 炸板率{fail:.2f}<0.20",
                ["limit_up", "max_boards", "fail_limit_ratio"])
            steps.append(ReasoningChainStep(
                step=1, input_field="limit_up", rule="R_STRUCT_03",
                conclusion=f"情绪高潮(euphoria)，主线加速，警惕炸板"))
            return "euphoria"

        # 3. 普涨 trend_continuation
        if (advance >= self.t["puzhang_advance"] and limit_up >= self.t["puzhang_limit_up"]
                and limit_down <= self.t["puzhang_limit_down"] and size_diff < 1.0):
            hit("R_STRUCT_01", True,
                f"普涨：上涨{advance}>=3500 且 涨停{limit_up}>=60 且 跌停{limit_down}<=5 且 大小盘同涨",
                ["advance_count", "limit_up", "limit_down", "large_small_diff"])
            steps.append(ReasoningChainStep(
                step=1, input_field="advance_count", rule="R_STRUCT_01",
                conclusion=f"普涨延续(trend_continuation)"))
            return "trend_continuation"

        # 4. 抱团 grouping（单板块集中≥8 家）
        if top_sector_limit_up >= self.t["grouping_sector"]:
            hit("R_STRUCT_02", True,
                f"抱团：单板块涨停{top_sector_limit_up}>=8",
                ["top_sector_limit_up"])
            steps.append(ReasoningChainStep(
                step=1, input_field="top_sector_limit_up", rule="R_STRUCT_02",
                conclusion=f"抱团(grouping)，主线集中，关注龙头连板"))
            return "grouping"

        # 5. 妖股炒作 speculation（独立连板但无板块集中）
        if max_boards >= self.t["yaogu_boards"] and limit_up < self.t["yaogu_limit_up"]:
            hit("R_STRUCT_05", True,
                f"妖股炒作：独立连板{max_boards}>=3 但 涨停总数{limit_up}<{self.t['yaogu_limit_up']} 且 单板块{top_sector_limit_up}<8",
                ["max_boards", "limit_up", "top_sector_limit_up"])
            steps.append(ReasoningChainStep(
                step=1, input_field="max_boards", rule="R_STRUCT_05",
                conclusion=f"妖股炒作(speculation)，无中军配合，纯情绪"))
            return "speculation"

        # 6. 混沌 chaos
        if limit_up <= self.t["hunxao_limit_up"] and fail >= self.t["hunxao_fail"]:
            hit("R_STRUCT_06", True,
                f"混沌：涨停{limit_up}分散 且 炸板率{fail:.2f}>=0.20",
                ["limit_up", "fail_limit_ratio"])
            steps.append(ReasoningChainStep(
                step=1, input_field="fail_limit_ratio", rule="R_STRUCT_06",
                conclusion=f"混沌(chaos)，轮动快，无主线"))
            return "chaos"

        # 7. 默认震荡
        hit("R_STRUCT_07", True,
            f"默认震荡：无明确结构（涨停{limit_up} 上涨{advance} 炸板{fail:.2f}）",
            ["limit_up", "advance_count", "fail_limit_ratio"])
        steps.append(ReasoningChainStep(
            step=1, input_field="limit_up", rule="R_STRUCT_07",
            conclusion=f"震荡(range_bound)，观望为主"))
        return "range_bound"

    # ---------- 置信度（命中强度归一）----------

    @staticmethod
    def _hi(value: float, threshold: float) -> float:
        """越大越好：超过阈值时按超出比例归一到 [0,1]。"""
        if threshold <= 0:
            return 1.0
        return min(1.0, value / (2.0 * threshold))

    @staticmethod
    def _lo(value: float, threshold: float) -> float:
        """越小越好（如跌停/炸板率）：达标时按余量归一；未达标给 0。"""
        if value <= threshold:
            return min(1.0, (threshold + 1 - value) / (threshold + 1))
        return 0.0

    @staticmethod
    def _mean(values: list[float]) -> float:
        return sum(values) / len(values) if values else 0.0

    def _base_confidence(self, st: str, snapshot: MarketSnapshot,
                         max_boards: int, top_sector_limit_up: int) -> float:
        """命中结构的信号强度归一（不含缺输入惩罚）。"""
        t = self.t
        fail = round(snapshot.fail_limit / (snapshot.limit_up + snapshot.fail_limit), 4) \
            if (snapshot.limit_up + snapshot.fail_limit) > 0 else 0.0
        advance = snapshot.advance_count
        limit_up = snapshot.limit_up
        limit_down = snapshot.limit_down

        if st == "reversal":
            # OR 结构：取触发信号的最大强度
            margins: list[float] = []
            if fail > t["tuicui_fail"]:
                margins.append(min(1.0, fail / t["tuicui_fail"]))
            if advance < t["tuicui_advance"]:
                margins.append(max(0.0, (t["tuicui_advance"] - advance) / t["tuicui_advance"]))
            if limit_down >= t["tuicui_limit_down"]:
                margins.append(min(1.0, (limit_down - t["tuicui_limit_down"]) / t["tuicui_limit_down"] + 0.5))
            return self._mean(margins) if margins else 0.5
        if st == "euphoria":
            return self._mean([
                self._hi(limit_up, t["euphoria_limit_up"]),
                self._hi(max_boards, t["euphoria_boards"]),
                self._lo(fail, t["euphoria_fail"]),
            ])
        if st == "trend_continuation":
            size_ok = 1.0 if (snapshot.large_cap_change > 0 and snapshot.small_cap_change > 0) else 0.4
            return self._mean([
                self._hi(advance, t["puzhang_advance"]),
                self._hi(limit_up, t["puzhang_limit_up"]),
                self._lo(limit_down, t["puzhang_limit_down"]),
                size_ok,
            ])
        if st == "grouping":
            return self._hi(top_sector_limit_up, t["grouping_sector"])
        if st == "speculation":
            return self._mean([
                self._hi(max_boards, t["yaogu_boards"]),
                max(0.0, 1.0 - self._hi(limit_up, t["yaogu_limit_up"])),
            ])
        if st == "chaos":
            return self._mean([
                max(0.0, 1.0 - self._hi(limit_up, t["hunxao_limit_up"])),
                self._lo(fail, t["hunxao_fail"]),
            ])
        # range_bound：无明确信号，中等置信
        return 0.5

    # ---------- 缺输入检测（数据源为空）----------

    def _missing_inputs(self, snapshot: MarketSnapshot) -> list[str]:
        """数据源为空时标记缺输入，调用方据此降低置信度。"""
        missing: list[str] = []
        if not snapshot.sector_stats and not snapshot.top_sectors:
            missing.append("sector_concentration")  # 无法计算板块集中/连板
        if (snapshot.limit_up == 0 and snapshot.fail_limit == 0
                and snapshot.limit_up_st == 0 and snapshot.limit_up_ex_st == 0):
            missing.append("limit_up_pool")  # 无涨停池数据
        return missing


@dataclass
class RuleResult:
    """规则引擎判定结果（C2 v2：含 confidence / missing_inputs）。"""

    structure_type: STRUCTURE_TYPE
    confidence: float = 0.0
    missing_inputs: list[str] = field(default_factory=list)
    rule_hits: list[RuleHit] = field(default_factory=list)
    reasoning_chain: list[ReasoningChainStep] = field(default_factory=list)
