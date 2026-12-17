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
    """结构类型判定引擎。阈值来自 threshold_config（语义记忆），默认值见 plan §6.1。

    D11-04（占比化）与 D11-06（多标签）：

    - **占比优先**：给了 ``snapshot.total_count``（全市场只数）时，家数阈值
      一律换算成占比再比（``puzhang_advance_ratio`` 等）。A 股从 4000 只扩到
      5500 只后，同一个「上涨 ≥3500 家」的含义完全不同——旧口径会让阈值随
      市场扩容自动变松。缺 ``total_count`` 时退回绝对家数并标注 ``basis``；
    - **多标签**：真实市场是「多标签」的，一个撤退日往往同时满足混沌条件。
      旧实现命中即返回，导致 ``reversal`` 吸收了本应归入 ``chaos`` 的样本，
      按标签做统计时口径不均。现在 :meth:`evaluate_all` 给出**全部命中**的标签，
      ``structure_type`` 仍取优先级最高者（保持兼容），但 ``matched`` 记录了完整集合。
    """

    def __init__(self, thresholds: dict | None = None) -> None:
        # 默认阈值（plan §6.1）；W4 起走 threshold_config（可覆盖）而不是只在
        # 本类里写死。这里的 dict 是缺 key / 缺配置时的文档化兜底。
        from kagent.rules.thresholds import threshold_config

        _defaults = {
            # ---- 绝对家数额度（无 total_count 时的兜底口径）----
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
            # ---- D11-04：占比口径（有 total_count 时优先使用）----
            # 以 A 股 ≈5500 只为基准换算，避免「扩容即放松阈值」。
            # 注意：普涨的三个条件必须是**联合**的「普涨」语义——上涨面要广
            # **且**涨停也要多。只把涨停阈值换成 60/5500≈1.09% 会让
            # 「上涨 3500 家、涨停 62 家」在旧口径算普涨、新口径却因涨停达标被我
            # 们自己判成普涨，等于没改。这里按「普涨日的典型强度」取 1.4%
            # （≈77 家 / 5500），与绝对口径的 60 家相比是**更严**的一档。
            "puzhang_advance_ratio": 0.80,     # 上涨占比 ≥80%
            "puzhang_limit_up_ratio": 0.0140,  # 涨停占比 ≈ 77/5500
            "puzhang_limit_down_ratio": 0.0009,  # 跌停占比 ≈ 5/5500
            "euphoria_limit_up_ratio": 0.0145,   # ≈ 80/5500
            "tuicui_advance_ratio": 0.35,        # 上涨占比 <35%
            "tuicui_limit_down_ratio": 0.0018,   # ≈ 10/5500
            "yaogu_limit_up_ratio": 0.0073,      # ≈ 40/5500
            "hunxao_limit_up_ratio": 0.0073,     # ≈ 40/5500
        }
        self.t = {
            k: (threshold_config(f"rule.structure.{k}", v) if
                threshold_config(f"rule.structure.{k}", v) is not None else v)
            for k, v in _defaults.items()
        }
        if thresholds:
            self.t.update(thresholds)

    # ---------- 口径换算 ----------
    def _basis(self, snapshot: MarketSnapshot) -> str:
        return "ratio" if snapshot.total_count > 0 else "absolute"

    def _above(self, snapshot: MarketSnapshot, value: int, abs_key: str, ratio_key: str) -> bool:
        """``value`` 是否达标：有总数比占比，否则比绝对家数。"""
        if snapshot.total_count > 0:
            return value / snapshot.total_count >= self.t[ratio_key]
        return value >= self.t[abs_key]

    def _below(self, snapshot: MarketSnapshot, value: int, abs_key: str, ratio_key: str) -> bool:
        """``value`` 是否低于阈值（家数越少越「冷」）。"""
        if snapshot.total_count > 0:
            return value / snapshot.total_count < self.t[ratio_key]
        return value < self.t[abs_key]

    def _match(self, snapshot: MarketSnapshot, max_boards: int,
               top_sector_limit_up: int) -> list[str]:
        """返回**全部命中**的结构标签（按优先级排序，D11-06 多标签）。"""
        advance = snapshot.advance_count
        limit_up = snapshot.limit_up
        limit_down = snapshot.limit_down
        # 炸板率 = 炸板 / (涨停 + 炸板)，分母**只含触板样本**。
        #
        # ⚠️ ``fail_limit`` 曾经因为上游从未赋值而恒为 0，炸板率因此恒为 0：
        # 撤退永不命中、情绪高潮的「炸板率 < 20%」恒真。上游已由
        # ``kagent.live.seal_stats`` 补齐（2026-12-11 实测真实炸板率 33.7% 曾被
        # 记成 0）。这里额外把「无触板样本」与「真 0% 炸板」区分开：
        # 无样本时炸板率是 ``None``，**不满足**「< 20%」这类上限条件——
        # 否则一个「今天一个板都没摸到」的冷清日会被判成情绪高潮。
        denom = limit_up + snapshot.fail_limit
        fail: float | None = round(snapshot.fail_limit / denom, 4) if denom > 0 else None
        size_diff = abs(snapshot.large_small_diff)

        matched: list[str] = []
        # 1. 撤退 reversal
        if ((fail is not None and fail > self.t["tuicui_fail"])
                or self._below(snapshot, advance, "tuicui_advance", "tuicui_advance_ratio")
                or self._above(snapshot, limit_down, "tuicui_limit_down",
                               "tuicui_limit_down_ratio")):
            matched.append("reversal")
        # 2. 情绪高潮 euphoria（炸板率无样本时不给「高潮」背书）
        if (self._above(snapshot, limit_up, "euphoria_limit_up", "euphoria_limit_up_ratio")
                and max_boards >= self.t["euphoria_boards"]
                and fail is not None and fail < self.t["euphoria_fail"]):
            matched.append("euphoria")
        # 3. 普涨 trend_continuation
        if (self._above(snapshot, advance, "puzhang_advance", "puzhang_advance_ratio")
                and self._above(snapshot, limit_up, "puzhang_limit_up", "puzhang_limit_up_ratio")
                and not self._above(snapshot, limit_down, "puzhang_limit_down",
                                    "puzhang_limit_down_ratio")
                and size_diff < 1.0):
            matched.append("trend_continuation")
        # 4. 抱团 grouping
        if top_sector_limit_up >= self.t["grouping_sector"]:
            matched.append("grouping")
        # 5. 妖股炒作 speculation
        if (max_boards >= self.t["yaogu_boards"]
                and self._below(snapshot, limit_up, "yaogu_limit_up", "yaogu_limit_up_ratio")):
            matched.append("speculation")
        # 6. 混沌 chaos（同样是「高炸板率」判据，无样本不成立）
        if (not self._above(snapshot, limit_up, "hunxao_limit_up", "hunxao_limit_up_ratio")
                and fail is not None and fail >= self.t["hunxao_fail"]):
            matched.append("chaos")
        return matched

    def evaluate_all(
        self,
        snapshot: MarketSnapshot,
        max_boards: int = 0,
        top_sector_limit_up: int = 0,
    ) -> "RuleResult":
        """多标签判定：``matched`` = 全部命中标签，``structure_type`` = 优先级最高者。

        D11-06：按标签做统计（如「reversal 日次日胜率」）时，应当用 ``matched``
        而不是 ``structure_type``——否则高优先级的 OR 规则会吸走其它档的样本。
        """
        if not any((snapshot.total_count, snapshot.limit_up, snapshot.limit_down,
                    snapshot.fail_limit, snapshot.advance_count,
                    snapshot.decline_count)):
            # W4：空横截面不是「撤退」，也不是任何结构；没有数据就不可用。
            return RuleResult(
                structure_type="range_bound", evidence_strength=0.0,
                missing_inputs=["breadth"], rule_hits=[], reasoning_chain=[],
                matched=[], basis=self._basis(snapshot), reference_only=True,
                available=False,
            )
        hits: list[RuleHit] = []
        steps: list[ReasoningChainStep] = []

        def hit(rule_id: str, result: bool, detail: str, evidence: list[str]) -> None:
            hits.append(RuleHit(rule_id=rule_id, result=result, detail=detail, evidence=evidence))

        matched = self._match(snapshot, max_boards, top_sector_limit_up)
        st = self._pick_structure(snapshot, max_boards, top_sector_limit_up, hit, steps)
        missing = self._missing_inputs(snapshot)
        base = self._base_confidence(st, snapshot, max_boards, top_sector_limit_up)
        confidence = max(0.0, min(1.0, base - 0.15 * len(missing)))
        return RuleResult(
            structure_type=st, evidence_strength=confidence, missing_inputs=missing,
            rule_hits=hits, reasoning_chain=steps,
            matched=matched, basis=self._basis(snapshot),
        )

    def evaluate_structure(
        self,
        snapshot: MarketSnapshot,
        max_boards: int = 0,
        top_sector_limit_up: int = 0,
    ) -> "RuleResult":
        """判定结构类型（兼容接口，等价于 :meth:`evaluate_all`）。

        :param snapshot: 全市场快照。
        :param max_boards: 涨停池连板高度（当日）。
        :param top_sector_limit_up: 涨停最集中板块的家数（抱团判定）。
        """
        return self.evaluate_all(snapshot, max_boards, top_sector_limit_up)

    # ---------- 优先级判定（命中即返回结构类型）----------

    def _pick_structure(
        self,
        snapshot: MarketSnapshot,
        max_boards: int,
        top_sector_limit_up: int,
        hit,
        steps,
    ) -> STRUCTURE_TYPE:
        """按优先级取第一个命中标签 —— **判据与 :meth:`_match` 完全同一套**。

        D11-04：旧实现这里另写了一份绝对家数判断，与 ``_match`` 的占比口径不一致，
        导致「多标签说没命中、主标签却说命中」。现在两者共用 ``_match``，
        不存在第二套口径。
        """
        advance = snapshot.advance_count
        limit_up = snapshot.limit_up
        limit_down = snapshot.limit_down
        denom = limit_up + snapshot.fail_limit
        # 与 ``_match`` 同口径：无触板样本 → ``None``，展示为「无样本」
        fail: float | None = round(snapshot.fail_limit / denom, 4) if denom > 0 else None
        fail_txt = f"{fail:.2f}" if fail is not None else "无样本"
        matched = self._match(snapshot, max_boards, top_sector_limit_up)

        if "reversal" in matched:
            hit("R_STRUCT_04", True,
                f"撤退：炸板率{fail_txt}>0.25 或 上涨{advance}低于撤退线 或 跌停{limit_down}≥撤退线",
                ["fail_limit_ratio", "advance_count", "limit_down"])
            steps.append(ReasoningChainStep(
                step=1, input_field="fail_limit_ratio", rule="R_STRUCT_04",
                conclusion="证伪主线延续，结构切换为撤退(reversal)"))
            return "reversal"

        if "euphoria" in matched:
            hit("R_STRUCT_03", True,
                f"情绪高潮：涨停{limit_up}≥高潮线 且 连板{max_boards}≥5 且 炸板率{fail_txt}<0.20",
                ["limit_up", "max_boards", "fail_limit_ratio"])
            steps.append(ReasoningChainStep(
                step=1, input_field="limit_up", rule="R_STRUCT_03",
                conclusion="情绪高潮(euphoria)，主线加速，警惕炸板"))
            return "euphoria"

        if "trend_continuation" in matched:
            hit("R_STRUCT_01", True,
                f"普涨：上涨{advance}≥普涨线 且 涨停{limit_up}≥普涨线 且 跌停{limit_down}≤5 且 大小盘同涨",
                ["advance_count", "limit_up", "limit_down", "large_small_diff"])
            steps.append(ReasoningChainStep(
                step=1, input_field="advance_count", rule="R_STRUCT_01",
                conclusion="普涨延续(trend_continuation)"))
            return "trend_continuation"

        if "grouping" in matched:
            hit("R_STRUCT_02", True,
                f"抱团：单板块涨停{top_sector_limit_up}>=8",
                ["top_sector_limit_up"])
            steps.append(ReasoningChainStep(
                step=1, input_field="top_sector_limit_up", rule="R_STRUCT_02",
                conclusion="抱团(grouping)，主线集中，关注龙头连板"))
            return "grouping"

        if "speculation" in matched:
            hit("R_STRUCT_05", True,
                f"妖股炒作：独立连板{max_boards}>=3 但 涨停总数低于妖股上限 且 单板块{top_sector_limit_up}<8",
                ["max_boards", "limit_up", "top_sector_limit_up"])
            steps.append(ReasoningChainStep(
                step=1, input_field="max_boards", rule="R_STRUCT_05",
                conclusion="妖股炒作(speculation)，无中军配合，纯情绪"))
            return "speculation"

        if "chaos" in matched:
            hit("R_STRUCT_06", True,
                f"混沌：涨停{limit_up}分散 且 炸板率{fail_txt}>=0.20",
                ["limit_up", "fail_limit_ratio"])
            steps.append(ReasoningChainStep(
                step=1, input_field="fail_limit_ratio", rule="R_STRUCT_06",
                conclusion="混沌(chaos)，轮动快，无主线"))
            return "chaos"

        # 7. 默认震荡
        hit("R_STRUCT_07", True,
            f"默认震荡：无明确结构（涨停{limit_up} 上涨{advance} 炸板{fail_txt}）",
            ["limit_up", "advance_count", "fail_limit_ratio"])
        steps.append(ReasoningChainStep(
            step=1, input_field="limit_up", rule="R_STRUCT_07",
            conclusion="震荡(range_bound)，观望为主"))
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
        _denom = snapshot.limit_up + snapshot.fail_limit
        # 无触板样本 → ``None``（与 ``_match`` 同口径），下面按「无炸板证据」处理
        fail: float | None = round(snapshot.fail_limit / _denom, 4) if _denom > 0 else None
        advance = snapshot.advance_count
        limit_up = snapshot.limit_up
        limit_down = snapshot.limit_down

        if st == "reversal":
            # OR 结构：取触发信号的最大强度
            margins: list[float] = []
            if fail is not None and fail > t["tuicui_fail"]:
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
                # 无样本时给 0：没有炸板数据不能为「低炸板率」加分
                self._lo(fail, t["euphoria_fail"]) if fail is not None else 0.0,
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
                self._lo(fail, t["hunxao_fail"]) if fail is not None else 0.0,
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
    """规则引擎判定结果（C2 v2：含 confidence / missing_inputs）。

    D11-06：``matched`` 为**全部命中**的标签（按优先级排序），``structure_type``
    只是其中优先级最高的那个。按标签做统计时请用 ``matched``。
    """

    structure_type: STRUCTURE_TYPE
    evidence_strength: float = 0.0
    missing_inputs: list[str] = field(default_factory=list)
    rule_hits: list[RuleHit] = field(default_factory=list)
    reasoning_chain: list[ReasoningChainStep] = field(default_factory=list)
    # 全部命中标签（多标签）；为空时退化为 [structure_type]
    matched: list[str] = field(default_factory=list)
    # 阈值口径：ratio=按占比判定 / absolute=按绝对家数判定（缺 total_count）
    basis: str = "absolute"
    #: W4：结构标签是证据参考，不是动作入口；动作只由 playbook 给出。
    reference_only: bool = True
    available: bool = True

    @property
    def confidence(self) -> float:
        """已弃用旧名；语义是证据强度，不是概率。"""
        return self.evidence_strength

    def __post_init__(self) -> None:
        if not self.matched:
            self.matched = [self.structure_type]
