"""IntradaySentinel 盘中监控 Agent（plan §5.2 / §9 Phase 6 / §15.7）。

职责：盘中实时监测，**纯规则判定，不调用 LLM**（§16.3）。

- **双维度风格变换**（plan §9 DoD：风格变换仅双维度触发；审计 B5 / C-01）
    - 结构维度：单板块 5min 内同时异动 ≥3 只（SectorAnomaly.anomaly_count / window_min）
    - 资金维度：大小盘背离持续 ≥30 分钟（**纯行情口径**，非资金流）
    - 双维度同时命中 → STYLE_SHIFT（风格切换告警）；单维度 → 单维度⚠
    - 铁律：``divergences``（资金背离）只写入 ``flow_crosscheck``，**任何情况下不触发**
- **诱多 / 诱空**：按标的 ``key_levels`` 检测；观察池 L2 + 持仓 均可触发
    - 诱多：突破关键位后长上影 + 量能萎缩；或 龙头封板但板块涨停不增 + 炸板率升
    - 诱空：跌破关键位后收回 + 放量；或 龙头弱中军稳 + 跌停未增
- **加速 / 退潮**：由 ``market_trend_inputs`` 实盘字段检测（O-26），不再原样回显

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
from kagent.contracts.market import FlowDivergence, KeyLevels, SectorAnomaly
from kagent.config import settings
from kagent.metrics.calibration import CalibrationStore


class IntradaySentinel:
    """盘中监控：双维度风格变换 + 诱多诱空 + 加速退潮。"""

    # 阈值（plan §6.2 派生；语义记忆可覆盖）
    SECTOR_ANOMALY_MIN = 3     # 单板块同时异动 ≥3 只 → 结构维度
    DIVERGENCE_MIN_MINUTES = 30  # 大小盘背离持续 ≥30 分钟 → 资金维度（纯行情）
    # Area 3：诱多/诱空的校准器输入（pre-calibration 原始置信度）。
    # calibrate("intraday", TRAP_RAW_CONFIDENCE) 的入参；影子运行据此记录原始样本。
    TRAP_RAW_CONFIDENCE = 0.7

    def __init__(self, *, sector_anomaly_min: int = SECTOR_ANOMALY_MIN,
                 divergence_min_minutes: int = DIVERGENCE_MIN_MINUTES,
                 calibrators: CalibrationStore | None = None) -> None:
        self.SECTOR_ANOMALY_MIN = sector_anomaly_min
        self.DIVERGENCE_MIN_MINUTES = divergence_min_minutes
        # Area 3：诱多/诱空置信度经校准器（样本不足时原样返回）
        self.calibrators = calibrators or CalibrationStore(settings.calibration_store_path)

    def run(
        self,
        *,
        date: str = "",
        sector_anomalies: list[SectorAnomaly] | None = None,
        size_bias_minutes: int = 0,
        divergences: list[FlowDivergence] | None = None,
        intraday: dict[str, list] | list[dict] | None = None,
        breakout_ref: float | None = None,
        key_levels: dict[str, KeyLevels] | None = None,
        watchlist: list[str] | None = None,
        holdings: list[dict] | None = None,
        market_trend_inputs: dict | None = None,
        limit_stats: dict | None = None,
        market_trend: str = "normal",
    ) -> IntradayAlerts:
        """盘中监控主流程。

        :param date: 交易日 YYYY-MM-DD。
        :param sector_anomalies: 板块异动计数（结构维度输入，含 ``window_min``）。
        :param size_bias_minutes: 大小盘背离连续分钟数（资金维度输入，纯行情）。
        :param divergences: FlowAgent 资金背离标注——**仅交叉验证**，不进入触发。
        :param intraday: 分时数据，``{code: [点]}`` 或扁平 ``[{code, ...}]``。
        :param breakout_ref: 突破参考位（向后兼容标量；新代码按标的取 ``key_levels``）。
        :param key_levels: ``{code: KeyLevels}`` 按标的关键位（突破参考位 = prev_high）。
        :param watchlist: 观察池 L2 代码（诱多诱空探测范围 = 观察池 ∪ 持仓）。
        :param holdings: 持仓 ``[{code, name}]``。
        :param market_trend_inputs: 实盘字段（封板时间/涨停家数/量能），供 ``detect_trend``。
        :param market_trend: 外部传入趋势（无 inputs 时兜底）。
        :returns: IntradayAlerts。
        """
        anomalies = sector_anomalies or []
        divergences = divergences or []
        key_levels = key_levels or {}
        alerts: list[IntradayAlert] = []

        # ---------- 双维度风格变换（B5：资金流不进触发）----------
        # 结构维度：单板块 5min 内同时异动 ≥3 只
        struct_sectors = [
            s for s in anomalies
            if s.anomaly_count >= self.SECTOR_ANOMALY_MIN
        ]
        # 资金维度：仅 size_bias_minutes ≥ 30（纯行情口径，C-01 / B5）
        flow_timer = size_bias_minutes >= self.DIVERGENCE_MIN_MINUTES
        # 资金背离只写 flow_crosscheck，绝不影响 struct_dim && flow_dim 判定
        flow_crosscheck = [self._divergence_label(d) for d in divergences]

        struct_dim = len(struct_sectors) > 0
        flow_dim = flow_timer  # ← 只含 size_bias，不含 divergences

        if struct_dim and flow_dim:
            # 双维度同时命中 → STYLE_SHIFT（§9 DoD：仅双维度触发）
            struct_counts = [s.anomaly_count for s in struct_sectors]
            confidence = self._style_shift_confidence(struct_counts, size_bias_minutes)
            alerts.append(IntradayAlert(
                kind=STYLE_SHIFT,
                conclusion=STYLE_SHIFT,
                confidence=confidence,
                evidence=[f"sector_anomaly[{s.board_symbol}]={s.anomaly_count}"
                          for s in struct_sectors[:3]]
                + [f"size_bias_minutes={size_bias_minutes}"]
                + (flow_crosscheck if flow_crosscheck else []),
                flow_crosscheck=flow_crosscheck or ["size_bias≥30min 纯行情背离"],
                suggested_action="风格切换告警：暂停观察池开仓，转人工复核新结构",
            ))
        elif struct_dim:
            # 结构维度单⚠
            top = max(struct_sectors, key=lambda s: s.anomaly_count)
            alerts.append(IntradayAlert(
                code=None, sector=top.board_name,
                kind=STRUCTURE_ALERT, conclusion=STRUCTURE_ALERT,
                confidence=round(0.5 * (0.5 + 0.5 * min(1.0, top.anomaly_count / self.SECTOR_ANOMALY_MIN)), 2),
                evidence=[f"sector_anomaly[{top.board_symbol}]={top.anomaly_count}"],
                suggested_action="结构维度异动，标记观察，暂不开新仓",
            ))
        elif flow_dim:
            # 资金维度单⚠（纯行情）
            alerts.append(IntradayAlert(
                kind=FLOW_ALERT, conclusion=FLOW_ALERT,
                confidence=round(0.5 * (0.5 + 0.5 * min(1.0, size_bias_minutes / self.DIVERGENCE_MIN_MINUTES)), 2),
                evidence=[f"size_bias_minutes={size_bias_minutes}"],
                flow_crosscheck=flow_crosscheck or ["size_bias≥30min 纯行情背离"],
                suggested_action="资金维度背离（纯行情），仅交叉验证，标记观察",
            ))

        # ---------- 诱多 / 诱空（观察池 L2 + 持仓）----------
        for trap in self._detect_traps(
            intraday, key_levels, watchlist, holdings, breakout_ref, limit_stats,
        ):
            alerts.append(trap)

        # ---------- 加速 / 退潮（实盘检测）----------
        trend = self._detect_trend(market_trend_inputs, market_trend)
        if trend in (ACCELERATE, RETREAT):
            alerts.append(IntradayAlert(
                kind=trend, conclusion=trend,
                confidence=1.0,
                evidence=[f"market_trend={trend}"],
                suggested_action=("加速行情：禁止反 T（卖出做 T）"
                                  if trend == ACCELERATE
                                  else "退潮行情：禁止正 T（买入做 T）"),
            ))

        return IntradayAlerts(
            date=date,
            alerts=alerts,
            style_shift=any(a.kind == STYLE_SHIFT for a in alerts),
            market_trend=trend,
        )

    # ---------- N-15：置信度按维度命中数/强度计算（不硬编码）----------
    def _style_shift_confidence(
        self, struct_counts: list[int], size_bias_minutes: int,
    ) -> float:
        """命中维度比例 × 维度强度均值：结构强度 = max(count)/MIN；资金强度 = sb/30。"""
        hit = len(struct_counts) and 2  # STYLE_SHIFT 必双维度，命中数恒为 2
        struct_strength = min(1.0, (max(struct_counts) / self.SECTOR_ANOMALY_MIN)
                              if struct_counts else 0.0)
        flow_strength = min(1.0, size_bias_minutes / self.DIVERGENCE_MIN_MINUTES)
        avg_strength = (struct_strength + flow_strength) / 2.0
        return round((hit / 2.0) * (0.5 + 0.5 * avg_strength), 2)

    # ---------- O-26：加速 / 退潮检测 ----------
    def _detect_trend(
        self, market_trend_inputs: dict | None, market_trend: str,
    ) -> str:
        """由实盘字段检测趋势（O-26）；无输入时回显外部传入值。

        加速 = 封板早于昨日 + 30min 板块涨停 2-3→≥5 + 30min 量能≥昨日全天 30%（≥2 项）；
        退潮 = 涨停环比降 + 炸板率升 + 高位股跌停（≥2 项）。
        """
        if not market_trend_inputs:
            return market_trend

        accel = 0
        # 封板早于昨日
        if market_trend_inputs.get("board_lock_time_earlier_than_yesterday"):
            accel += 1
        # 30min 板块涨停 2-3→≥5
        if (market_trend_inputs.get("limit_up_30m_delta", 0) >= 3
                and market_trend_inputs.get("limit_up_now", 0) >= 5):
            accel += 1
        # 30min 量能 ≥ 昨日全天 30%
        if market_trend_inputs.get("amount_yesterday_total"):
            ratio = market_trend_inputs["amount_today_30m"] / \
                market_trend_inputs["amount_yesterday_total"]
            if ratio >= 0.30:
                accel += 1
        if accel >= 2:
            return ACCELERATE

        retreat = 0
        # 涨停环比降
        if market_trend_inputs.get("limit_up_now", 0) < \
                market_trend_inputs.get("limit_up_yesterday", 0):
            retreat += 1
        # 炸板率升
        if market_trend_inputs.get("fail_rate", 0.0) > 0.25:
            retreat += 1
        # 高位股批量跌停
        if market_trend_inputs.get("high_position_limit_down", 0) >= 2:
            retreat += 1
        if retreat >= 2:
            return RETREAT

        return market_trend

    @staticmethod
    def _divergence_label(d: Any) -> str:
        """把资金背离标注归一化为证据字符串，兼容 FlowDivergence（code/type）
        与 DivergenceFlag（target/observed）两种契约（§15.7 每条 evidence 引用一个输入字段）。"""
        code = getattr(d, "code", None)
        if code:
            return f"divergence[{code}]:{getattr(d, 'type', '')}"
        return f"divergence[{getattr(d, 'target', '')}]:{getattr(d, 'observed', '')}"

    # ---------- 诱多 / 诱空（O-27 / N-14：按标的关键位 + 观察池+持仓）----------
    def _detect_traps(
        self,
        intraday: dict[str, list] | list[dict] | None,
        key_levels: dict[str, KeyLevels],
        watchlist: list[str] | None,
        holdings: list[dict] | None,
        breakout_ref: float | None,
        limit_stats: dict | None = None,
    ) -> list[IntradayAlert]:
        """按标的关键位检测诱多/诱空（N-14 逐点量比，O-27 双条件）。

        探测范围 = 观察池 L2 ∪ 持仓；无分时数据或参考位时跳过。
        """
        traps: list[IntradayAlert] = []
        held = {h.get("code") for h in (holdings or []) if h.get("code")}
        watched = set(watchlist or [])
        # 只探测“观察池或持仓”标的；二者都没给时退化为持仓（向后兼容）
        if watched or held:
            targets = watched | held
        else:
            targets = held

        by_code = self._group_intraday(intraday)
        if not by_code:
            return traps

        for code, pts in by_code.items():
            if targets and code not in targets:
                continue
            recent = pts[-5:]
            if len(recent) < 3:
                continue
            ref = self._stock_breakout_ref(code, key_levels, breakout_ref)
            if ref is None or ref <= 0:
                continue
            trap = self._check_trap(code, recent, ref, limit_stats)
            if trap:
                traps.append(trap)

        return traps

    @staticmethod
    def _group_intraday(
        intraday: dict[str, list] | list[dict] | None,
    ) -> dict[str, list[dict]]:
        """归一化 ``{code: [点]}`` 或扁平 ``[{code, ...}]``。"""
        by_code: dict[str, list[dict]] = {}
        if not intraday:
            return by_code
        if isinstance(intraday, dict):
            for code, pts in intraday.items():
                by_code[code] = [p for p in pts if p.get("price") is not None]
        else:
            for pt in intraday:
                code = pt.get("code")
                if code:
                    by_code.setdefault(code, []).append(pt)
        return by_code

    @staticmethod
    def _stock_breakout_ref(
        code: str, key_levels: dict[str, KeyLevels], breakout_ref: float | None,
    ) -> float | None:
        """标的突破参考位：优先 key_levels.prev_high，回显标量 breakout_ref。"""
        kl = key_levels.get(code)
        if kl is not None and kl.prev_high:
            return kl.prev_high
        return breakout_ref

    def _check_trap(
        self,
        code: str, recent: list[dict], ref: float,
        limit_stats: dict | None = None,
    ) -> IntradayAlert | None:
        """单标的：逐点量比判定诱多/诱空（N-14 不再总比较 recent[-2]，O-27 双条件）。

        诱多第二条件（O-27）：突破关键位但板块涨停不增（limit_up_delta<=0）且
        炸板率升（fail_rate>0.25）→ 假突破诱多。
        """
        for i in range(1, len(recent)):
            pt = recent[i]
            prev = recent[i - 1]
            price = pt.get("price")
            high = pt.get("high", price)
            low = pt.get("low", price)
            vol = pt.get("vol", 0)
            prev_vol = prev.get("vol", 0)
            if price is None or not prev_vol or vol <= 0:
                continue

            # 诱多第一条件：突破关键位后长上影 + 量能萎缩
            if price >= ref and high > price and (high - price) / price > 0.01:
                if vol < prev_vol * 0.8:
                    return IntradayAlert(
                        code=code,
                        kind=BULL_TRAP, conclusion=BULL_TRAP,
                        confidence=self.calibrators.calibrate("intraday", self.TRAP_RAW_CONFIDENCE),
                        evidence=[f"price={price}>ref={ref:.2f}",
                                  f"upper_shadow={(high - price) / price:.1%}",
                                  f"vol_ratio={vol / prev_vol:.2f}"],
                        suggested_action="诱多嫌疑：突破后量价背离，暂停跟仓",
                    )

            # 诱多第二条件（O-27）：突破关键位但板块不确认（封板不增 + 炸板率升）
            if (limit_stats and price >= ref
                    and limit_stats.get("limit_up_delta", 1) <= 0
                    and limit_stats.get("fail_rate", 0.0) > 0.25):
                return IntradayAlert(
                    code=code,
                    kind=BULL_TRAP, conclusion=BULL_TRAP,
                    confidence=self.calibrators.calibrate("intraday", self.TRAP_RAW_CONFIDENCE),
                    evidence=[f"price={price}>ref={ref:.2f}",
                              f"sector_limit_up_delta={limit_stats.get('limit_up_delta')}",
                              f"fail_rate={limit_stats.get('fail_rate')}"],
                    suggested_action="诱多嫌疑：突破但板块不确认，暂停跟仓",
                )

            # 诱空第一条件：跌破关键位后收回 + 放量
            if low < ref and price > ref and vol > prev_vol * 1.2:
                return IntradayAlert(
                    code=code,
                    kind=BEAR_TRAP, conclusion=BEAR_TRAP,
                    confidence=self.calibrators.calibrate("intraday", self.TRAP_RAW_CONFIDENCE),
                    evidence=[f"low={low}<ref={ref:.2f}",
                              f"recovered price={price}>ref",
                              f"vol_ratio={vol / prev_vol:.2f}"],
                    suggested_action="诱空嫌疑：跌破后放量收回，暂不追跌",
                )

        return None
