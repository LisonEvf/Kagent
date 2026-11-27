"""RiskAgent 风控 Agent（plan §6.3 / §7.7 / §16.4.6）。

职责：对 :class:`TradeIntent` 执行 R1–R10 风控规则，**纯规则判定，不调用 LLM**
（§16.3）。拥有**否决权**：``RiskVerdict.passed=False`` 时 TradingAgent 不得生成
TradeIntent。BLOCK 不可被其他 Agent 覆盖（§0 硬边界）。

C7（审计 A-03 / M-13 / N-18）：签名改为“从上下文取参”，**杜绝 fail-open**。
不再接受``allowed_pool / scenario / market_trend`` 等可默认可空的老参数（老默认
值 = 空池不拦截、scenario 默认 inline = 永不拦 R6），改为强制从 ``plan`` / ``market``
/ ``data_quality`` 取：

    check(intent, *, plan, market, data_quality,
          is_t_trade=False, open30_result="pending",
          new_structure=False, new_structure_anomaly_count=0, human_confirmed_new=False)

规则（plan §6.3）：
    R1 预案外标的开仓 · R2 追后排（非 L2 观察池）· R3 仓位超上限 ·
    R4 做 T 仓位>1/3 或未设当日了结 · R5 无证伪条件的交易意图 ·
    R6 低于预期情景下开新仓 · R7 加速行情反 T / 退潮行情正 T ·
    R8 假设卡被开盘验证 falsified 后禁止新开仓 · R9 新结构未达“≥3 只异动+人工确认”
    禁止入池开仓 · R10 数据质量闸门（data_quality!="ok" 且有 is_buy）
"""

from __future__ import annotations

from kagent.contracts.market import MarketState
from kagent.contracts.plan import ScenarioPlan
from kagent.contracts.risk import RiskCheckResult, RiskVerdict, TradeIntent
from kagent.rules.thresholds import threshold_config

# 市场趋势（R7 用）
TREND_ACCELERATE = "accelerate"   # 加速行情
TREND_RETREAT = "retreat"         # 退潮行情
TREND_NORMAL = "normal"           # 正常

# 意图类型（R7 用）
TYPE_T_SELL = "T_SELL"
TYPE_T_BUY = "T_BUY"


class RiskAgent:
    """R1–R10 风控：否决制。passed=False = 拦截（从上下文取参，杜绝 fail-open）。"""

    def check(
        self,
        intent: TradeIntent,
        *,
        plan: ScenarioPlan,
        market: MarketState,
        data_quality: str,
        is_t_trade: bool = False,
        open30_result: str = "pending",
        new_structure: bool = False,
        new_structure_anomaly_count: int = 0,
        human_confirmed_new: bool = False,
    ) -> RiskVerdict:
        """对交易意图执行 R1–R10（C7：plan/market/data_quality 强制入参）。

        :param intent: 交易意图（唯一输出，不含下单执行）。
        :param plan: 预案卡（R1/R2 取观察池，R3 取 base_position_cap）。
        :param market: 运行时市场状态（R3 current_position / R6 scenario / R7 trend）。
        :param data_quality: 数据质量标记（R10：``ok`` 才允许买）。
        :param is_t_trade: 是否为做 T 意图（R4/R7）。
        :param open30_result: 开盘验证结果 confirmed/falsified/pending（R8）。
        :param new_structure: 是否新结构（R9）。
        :param new_structure_anomaly_count: 新结构同时异动只数（R9）。
        :param human_confirmed_new: 新结构是否已人工确认（R9）。
        :returns: RiskVerdict（否决制）。
        """
        pool = plan.watchlist.get("L1_market", []) or []
        l2 = plan.watchlist.get("L2_sector_core", []) or []
        r1_pool = list(set(pool) | set(l2))
        is_buy = intent.direction == "buy"
        # 开新仓规则（R1/R2/R3/R6/R8/R9）对做 T 意图不适用（T 调整已有持仓，R4/R7 覆盖）
        is_new_buy = is_buy and not is_t_trade
        blocks: list[RiskCheckResult] = []

        def _block(rule_id: str, detail: str) -> None:
            blocks.append(RiskCheckResult(rule_id=rule_id, passed=False, detail=detail[:200]))

        # R1 预案外标的开仓（L1_market ∪ L2_sector_core）
        if is_new_buy and r1_pool and intent.code not in r1_pool:
            _block("R1", f"预案外标的开仓：{intent.code} 不在观察池 {r1_pool}")

        # R2 追后排（非 L2 观察池）
        if is_new_buy and l2 and intent.code not in l2:
            _block("R2", f"追后排：{intent.code} 不在 L2 观察池 {l2}")

        # R3 仓位超上限（plan.base_position_cap = current_position + intent.size_ratio）
        if is_new_buy:
            projected = market.current_position + intent.size_ratio
            if projected > plan.base_position_cap:
                _block(
                    "R3",
                    f"仓位超上限：{projected:.0%} > {plan.base_position_cap:.0%}"
                    f"（当前{market.current_position:.0%}+本意图{intent.size_ratio:.0%})",
                )

        # R4 做 T 仓位>1/3 或未设当日了结（读 intent.size_ratio / intent.must_close_today）
        if is_t_trade:
            t_max = threshold_config("risk.t_position_max", 1 / 3)
            if intent.size_ratio > t_max:
                _block("R4", f"做 T 仓位{intent.size_ratio:.0%}>{t_max:.0%}")
            if not intent.must_close_today:
                _block("R4", "做 T 未设当日了结")

        # R5 无证伪条件的交易意图（开新仓 / 做 T 必设证伪）
        if is_buy and not intent.falsify:
            _block("R5", f"意图无证伪条件：{intent.reason}")

        # R6 低于预期情景下开新仓
        if is_new_buy and market.scenario == "below":
            _block("R6", f"低于预期情景(below)下开新仓：{intent.code}")

        # R7 加速行情反 T（T_SELL）/ 退潮行情正 T（T_BUY）
        if is_t_trade:
            if market.trend == TREND_ACCELERATE and intent.type == TYPE_T_SELL:
                _block("R7", "加速行情反 T：加速市中卖出做 T 逆势")
            if market.trend == TREND_RETREAT and intent.type == TYPE_T_BUY:
                _block("R7", "退潮行情正 T：退潮市中买入做 T 逆势")

        # R8 假设卡被开盘验证 falsified 后禁止新开仓
        if is_new_buy and open30_result == "falsified":
            _block("R8", f"开盘验证 falsified 后禁止新开仓：{intent.code}")

        # R9 新结构未达「≥3 只异动+人工确认」禁止入池开仓
        # 仅新结构（旧卡已证伪、emergence 出的新主线）适用 R9；延续性开仓不触发。
        if is_new_buy and new_structure and (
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
