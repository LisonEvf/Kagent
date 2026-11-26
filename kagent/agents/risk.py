"""RiskAgent 风控 Agent（plan §6.3 / §7.7 / §16.4.6）。

职责：对 :class:`TradeIntent` 执行 R1–R9 风控规则，**纯规则判定，不调用 LLM**
（§16.3）。拥有**否决权**：``RiskVerdict.passed=False`` 时 TradingAgent 不得生成
TradeIntent。BLOCK 不可被其他 Agent 覆盖（§0 硬边界）。

规则（plan §6.3）：
    R1 预案外标的开仓 · R2 追后排（非 L2 观察池） · R3 仓位超上限 ·
    R4 做 T 仓位>1/3 或未设当日了结 · R5 无证伪条件的交易意图 ·
    R6 低于预期情景下开新仓 · R7 加速行情反 T / 退潮行情正 T ·
    R8 假设卡被开盘验证 falsified 后禁止新开仓 · R9 新结构未达“≥3 只异动+人工确认”
    禁止入池开仓 · R10 数据质量闸门（data_quality!="ok" 且有 is_buy）
"""

from __future__ import annotations

from kagent.contracts.risk import RiskCheckResult, RiskVerdict, TradeIntent
from kagent.rules.quality_gate import guard

# 市场趋势（R7 用）
TREND_ACCELERATE = "accelerate"   # 加速行情
TREND_RETREAT = "retreat"         # 退潮行情
TREND_NORMAL = "normal"           # 正常


class RiskAgent:
    """R1–R9 风控：否决制。passed=False = 拦截。"""

    # 做 T 仓位上限（plan §6.2）
    T_POSITION_MAX = 1 / 3

    def check(
        self,
        intent: TradeIntent,
        *,
        allowed_pool: list[str] | None = None,
        l2_pool: list[str] | None = None,
        position_limit: float = 1.0,
        current_position: float = 0.0,
        intent_position: float = 0.0,
        is_t_trade: bool = False,
        t_position: float = 0.0,
        t_settled_today: bool = False,
        has_falsify_condition: bool = True,
        scenario: str = "inline",
        open30_result: str = "pending",
        market_trend: str = TREND_NORMAL,
        new_structure_anomaly_count: int = 0,
        human_confirmed_new: bool = False,
        is_new_structure: bool = False,
        data_quality: str = "ok",
    ) -> RiskVerdict:
        """对交易意图执行 R1–R9。

        :param intent: 交易意图（唯一输出，不含下单执行）。
        :param allowed_pool: 预案内观察池标的代码（R1）。
        :param l2_pool: L2 观察池代码（R2 追后排）。
        :param position_limit: 总仓位上限（R3）。
        :param current_position: 当前已用仓位（R3）。
        :param intent_position: 本意图拟用仓位（R3）。
        :param is_t_trade: 是否为做 T 意图（R4）。
        :param t_position: 做 T 仓位占比（R4）。
        :param t_settled_today: 是否设当日了结（R4）。
        :param has_falsify_condition: 意图是否带证伪条件（R5）。
        :param scenario: 当前档位 above/inline/below（R6）。
        :param open30_result: 开盘验证结果 confirmed/falsified/pending（R8）。
        :param market_trend: 市场趋势 accelerate/retreat/normal（R7）。
        :param new_structure_anomaly_count: 新结构同时异动只数（R9）。
        :param human_confirmed_new: 新结构是否已人工确认（R9）。
        :param data_quality: 数据质量标记（R10：``ok`` 才允许买）。
        :returns: RiskVerdict（否决制）。
        """
        pool = allowed_pool or []
        l2 = l2_pool or []
        is_buy = intent.direction == "buy"
        blocks: list[RiskCheckResult] = []

        def _block(rule_id: str, detail: str) -> None:
            blocks.append(RiskCheckResult(rule_id=rule_id, passed=False, detail=detail[:200]))

        # R1 预案外标的开仓
        if is_buy and pool and intent.code not in pool:
            _block("R1", f"预案外标的开仓：{intent.code} 不在观察池 {pool}")

        # R2 追后排（非 L2 观察池）
        if is_buy and l2 and intent.code not in l2:
            _block("R2", f"追后排：{intent.code} 不在 L2 观察池 {l2}")

        # R3 仓位超上限
        projected = current_position + intent_position
        if projected > position_limit:
            _block("R3", f"仓位超上限：{projected:.0%} > {position_limit:.0%}（当前{current_position:.0%}+本意图{intent_position:.0%}")

        # R4 做 T 仓位>1/3 或未设当日了结
        if is_t_trade:
            if t_position > self.T_POSITION_MAX:
                _block("R4", f"做 T 仓位{t_position:.0%}>1/3")
            if not t_settled_today:
                _block("R4", "做 T 未设当日了结")

        # R5 无证伪条件的交易意图
        if not has_falsify_condition:
            _block("R5", f"意图无证伪条件：{intent.reason}")

        # R6 低于预期情景下开新仓
        if is_buy and scenario == "below":
            _block("R6", f"低于预期情景(below)下开新仓：{intent.code}")

        # R7 加速行情反 T / 退潮行情正 T
        if is_t_trade:
            if market_trend == TREND_ACCELERATE and intent.direction == "sell":
                _block("R7", "加速行情反 T：加速市中卖出做 T 逆势")
            if market_trend == TREND_RETREAT and intent.direction == "buy":
                _block("R7", "退潮行情正 T：退潮市中买入做 T 逆势")

        # R8 假设卡被开盘验证 falsified 后禁止新开仓
        if is_buy and open30_result == "falsified":
            _block("R8", f"开盘验证 falsified 后禁止新开仓：{intent.code}")

        # R9 新结构未达「≥3 只异动+人工确认」禁止入池开仓
        # 仅新结构（旧卡已证伪、emergence 出的新主线）适用 R9；延续性开仓不触发。
        if is_new_structure and is_buy and (
            new_structure_anomaly_count < 3 or not human_confirmed_new
        ):
            _block(
                "R9",
                f"新结构未达入池门槛：异动{new_structure_anomaly_count}<3 或 未人工确认"
                f"（异动{new_structure_anomaly_count}，确认{human_confirmed_new}）",
            )

        # R10 数据质量闸门（plan §12.6 / A6）：不可信数据拦截买盘
        if is_buy and data_quality != "ok":
            _block("R10", f"数据质量 {data_quality}：拦截买盘（硬门禁）")

        passed = len(blocks) == 0
        reasons = [b.detail for b in blocks]
        return RiskVerdict(passed=passed, blocks=blocks, reasons=reasons)
