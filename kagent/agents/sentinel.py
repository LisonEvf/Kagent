"""IntradaySentinel 盘中监控 Agent（plan §5.2 / §9 Phase 6 / §15.7）。

职责：盘中实时监测，**纯规则判定，不调用 LLM**（§16.3）。

- **双维度风格变换**（plan §9 DoD：风格变换仅双维度触发）
    - 结构维度：单板块同时异动 ≥3 只（SectorAnomaly.anomaly_count）
    - 资金维度：大小盘背离持续 ≥30 分钟 或 板块级资金背离已确认
    - 双维度同时命中 → STYLE_SHIFT（风格切换告警）；单维度 → 单维度⚠
- **诱多 / 诱空**：突破后长上影 + 量能萎缩（诱多）；跌破关键位后收回 + 放量（诱空）
- **加速 / 退潮**：由传入 market_trend 描述，不自行计算

铁律（§15.7）：只描述已触发阈值，不得添加新判断；evidence 每条引用一个输入字段；
资金流只能写入 ``flow_crosscheck`` 并标注「仅疑问」，绝不进入触发条件。
"""

from __future__ import annotations

from typing import Any

from kagent.contracts.intraday import (
    ACCELERATE,
    BEAR_TRAP,
    BULL_TRAP,
    FLOW_ALERT,
    RETREAT,
    STYLE_SHIFT,
    STRUCTURE_ALERT,
    IntradayAlert,
    IntradayAlerts,
)
from kagent.contracts.divergence import DivergenceFlag
from kagent.contracts.market import SectorAnomaly


class IntradaySentinel:
    """盘中监控：双维度风格变换 + 诱多诱空 + 加速退潮。"""

    # 阈值（plan §6.2 派生；语义记忆可覆盖）
    SECTOR_ANOMALY_MIN = 3     # 单板块同时异动 ≥3 只 → 结构维度
    DIVERGENCE_MIN_MINUTES = 30  # 大小盘背离持续 ≥30 分钟 → 资金维度

    def __init__(self, *, sector_anomaly_min: int = SECTOR_ANOMALY_MIN,
                 divergence_min_minutes: int = DIVERGENCE_MIN_MINUTES) -> None:
        self.SECTOR_ANOMALY_MIN = sector_anomaly_min
        self.DIVERGENCE_MIN_MINUTES = divergence_min_minutes

    def run(
        self,
        *,
        date: str = "",
        sector_anomalies: list[SectorAnomaly] | None = None,
        size_bias_minutes: int = 0,
        divergences: list[DivergenceFlag] | None = None,
        intraday: list[dict] | None = None,
        breakout_ref: float | None = None,
        holdings: list[dict] | None = None,
        market_trend: str = "normal",
    ) -> IntradayAlerts:
        """盘中监控主流程。

        :param date: 交易日 YYYY-MM-DD。
        :param sector_anomalies: 板块异动计数（结构维度输入）。
        :param size_bias_minutes: 大小盘背离连续分钟数（资金维度输入）。
        :param divergences: FlowAgent 资金背离标注（资金维度输入，仅交叉验证）。
        :param intraday: 分时点列表 ``[{time, price, avg, vol, high, low}]``（诱多诱空）。
        :param breakout_ref: 突破参考位（昨高 / 今开 / 分时均线）。
        :param holdings: 持仓 ``[{code, name}]``（诱多诱空限定持仓）。
        :param market_trend: 市场趋势 accelerate/normal/retreat（仅描述，不计算）。
        :returns: IntradayAlerts。
        """
        anomalies = sector_anomalies or []
        divergences = divergences or []
        alerts: list[IntradayAlert] = []

        # ---------- 双维度风格变换 ----------
        # 结构维度：单板块同时异动 ≥3 只
        struct_sectors = [
            s for s in anomalies if s.anomaly_count >= self.SECTOR_ANOMALY_MIN
        ]
        # 资金维度：大小盘背离持续 ≥30 分钟 或 板块级资金背离已确认
        flow_sectors = [
            d for d in divergences
            if getattr(d, "confirmed", False) or getattr(d, "target", "").startswith("板块")
        ]
        flow_timer = size_bias_minutes >= self.DIVERGENCE_MIN_MINUTES

        struct_dim = len(struct_sectors) > 0
        flow_dim = flow_timer or len(flow_sectors) > 0

        if struct_dim and flow_dim:
            # 双维度同时命中 → STYLE_SHIFT（§9 DoD：仅双维度触发）
            alerts.append(IntradayAlert(
                kind=STYLE_SHIFT,
                conclusion=STYLE_SHIFT,
                confidence=1.0,
                evidence=[f"sector_anomaly[{s.board_symbol}]={s.anomaly_count}"
                          for s in struct_sectors[:3]]
                + ([f"size_bias_minutes={size_bias_minutes}"] if flow_timer else [])
                + [self._divergence_label(d) for d in flow_sectors[:2]],
                suggested_action="风格切换告警：暂停观察池开仓，转人工复核新结构",
            ))
        elif struct_dim:
            # 结构维度单⚠
            top = max(struct_sectors, key=lambda s: s.anomaly_count)
            alerts.append(IntradayAlert(
                code=None, sector=top.board_name,
                kind=STRUCTURE_ALERT, conclusion=STRUCTURE_ALERT,
                confidence=0.5,
                evidence=[f"sector_anomaly[{top.board_symbol}]={top.anomaly_count}"],
                suggested_action="结构维度异动，标记观察，暂不开新仓",
            ))
        elif flow_dim:
            # 资金维度单⚠
            ref = (self._divergence_label(flow_sectors[0])
                   if flow_sectors else f"size_bias>{size_bias_minutes}min")
            alerts.append(IntradayAlert(
                kind=FLOW_ALERT, conclusion=FLOW_ALERT,
                confidence=0.5,
                evidence=[ref, f"size_bias_minutes={size_bias_minutes}"],
                flow_crosscheck=["资金背离仅交叉验证，仅疑问，不进入触发"]
                if flow_sectors else [],
                suggested_action="资金维度背离，仅交叉验证，标记观察",
            ))

        # ---------- 诱多 / 诱空（仅持仓）----------
        for trap in self._detect_traps(intraday, breakout_ref, holdings):
            alerts.append(trap)

        # ---------- 加速 / 退潮（描述性）----------
        if market_trend in (ACCELERATE, RETREAT):
            alerts.append(IntradayAlert(
                kind=market_trend, conclusion=market_trend,
                confidence=1.0,
                evidence=[f"market_trend={market_trend}"],
                suggested_action=("加速行情：禁止反 T（卖出做 T）"
                                  if market_trend == ACCELERATE
                                  else "退潮行情：禁止正 T（买入做 T）"),
            ))

        return IntradayAlerts(
            date=date,
            alerts=alerts,
            style_shift=any(a.kind == STYLE_SHIFT for a in alerts),
            market_trend=market_trend,
        )

    @staticmethod
    def _divergence_label(d: Any) -> str:
        """把资金背离标注归一化为证据字符串，兼容 FlowDivergence（code/type）
        与 DivergenceFlag（target/observed）两种契约（§15.7 每条 evidence 引用一个输入字段）。"""
        code = getattr(d, "code", None)
        if code:
            return f"divergence[{code}]:{getattr(d, 'type', '')}"
        return f"divergence[{getattr(d, 'target', '')}]:{getattr(d, 'observed', '')}"

    # ---------- 诱多 / 诱空 ----------
    def _detect_traps(
        self,
        intraday: list[dict] | None,
        breakout_ref: float | None,
        holdings: list[dict] | None,
    ) -> list[IntradayAlert]:
        """突破后长上影+量能萎缩→诱多；跌破关键位后收回+放量→诱空。

        仅对持仓标的检测（§16.3 纯规则）；无分时数据或参考位时跳过。
        """
        traps: list[IntradayAlert] = []
        if not intraday or breakout_ref is None or breakout_ref <= 0:
            return traps
        held = {h.get("code") for h in (holdings or []) if h.get("code")}

        # 按代码分组，对每个持仓标的取最近 5 个分时点做形态判定（flat list 多标的）
        by_code: dict[str, list[dict]] = {}
        for pt in intraday:
            code = pt.get("code")
            if code:
                by_code.setdefault(code, []).append(pt)

        for code, pts in by_code.items():
            if held and code not in held:
                continue
            recent = pts[-5:]
            if len(recent) < 3:
                continue
            for pt in recent:
                price = pt.get("price")
                high = pt.get("high", price)
                low = pt.get("low", price)
                vol = pt.get("vol", 0)
                if price is None:
                    continue
                prev_vol = recent[-2].get("vol", 0) if len(recent) >= 2 else 0

                # 诱多：突破参考位后收出长上影（high-price 占比大）+ 量能萎缩
                if price >= breakout_ref and high - price > 0 and (high - price) / price > 0.01:
                    if prev_vol and vol < prev_vol * 0.8:
                        traps.append(IntradayAlert(
                            code=code,
                            kind=BULL_TRAP, conclusion=BULL_TRAP,
                            confidence=0.7,
                            evidence=[f"price={price}>=breakout={breakout_ref}",
                                      f"upper_shadow={(high - price) / price:.1%}",
                                      f"vol_ratio={vol / prev_vol:.2f}"],
                            suggested_action="诱多嫌疑：突破后量价背离，暂停跟仓",
                        ))
                        break

                # 诱空：跌破关键位后收回（低收高走）+ 放量
                if low < breakout_ref and price > breakout_ref and prev_vol and vol > prev_vol * 1.2:
                    traps.append(IntradayAlert(
                        code=code,
                        kind=BEAR_TRAP, conclusion=BEAR_TRAP,
                        confidence=0.7,
                        evidence=[f"low={low}<breakout={breakout_ref}",
                                  f"recovered price={price}>breakout",
                                  f"vol_ratio={vol / prev_vol:.2f}"],
                        suggested_action="诱空嫌疑：跌破后放量收回，暂不追跌",
                    ))
                    break

        return traps
