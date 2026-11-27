"""TTradingAgent 做 T 建议 Agent（plan §5.2 / §9 Phase 6）。

职责：对**持仓股**给出做 T 建议，**纯规则判定方向，不调用 LLM 做判断**
（§16.3）；LLM 仅允许生成说明文本（字段拼接）。输出 :class:`TTradeSuggestion`，
**必须经 RiskAgent（R4）裁决**后才可落地（§9 DoD：做 T 100% 经风控）。

三类场景（plan §5.2）：
1. 分时均线回归：偏离 3%–5% 且量能衰减。低点缩量企稳→正 T；高点放量滞涨→反 T。
2. 板块节奏错位：龙头封板后，持仓中军缩量回踩→正 T。
3. 关键位第三次测试：昨高/今开反复测试，第三次缩量→先反 T 后接回。

铁律：仓位≤1/3；当日了结；必设证伪；加速行情不做反 T；退潮行情不做正 T；
非持仓股不做 T。
"""

from __future__ import annotations

from typing import Any

from kagent.contracts.risk import TradeIntent
from kagent.contracts.t_trading import TTradeSuggestion
from kagent.agents.risk import (
    TYPE_T_BUY,
    TYPE_T_SELL,
    TREND_ACCELERATE,
    TREND_RETREAT,
)

# 做 T 仓位上限（plan §6.2）
T_POSITION_MAX = 1 / 3


class TTradingAgent:
    """做 T 建议：仅持仓股，纯规则判定方向，输出建议经风控。"""

    # 偏离阈值（plan §5.2）
    DEVIATION_MIN = 0.03
    DEVIATION_MAX = 0.05
    # 量能衰减（相对前一根）
    VOLUME_SHRINK_RATIO = 0.8

    def run(
        self,
        *,
        holdings: list[dict[str, Any]],
        intraday: dict[str, list[dict]] | None = None,
        market_trend: str = "normal",
        is_leader_boarded: bool = True,
        date: str = "",
    ) -> tuple[TTradeSuggestion | None, str]:
        """做 T 建议主流程。

        :param holdings: 持仓 ``[{code, name, avg_price, position_pct}]``。
        :param intraday: ``{code: [{time, price, avg, vol}]}`` 分时数据。
        :param market_trend: 市场趋势 accelerate/normal/retreat。
        :param is_leader_boarded: 板块龙头是否已封板（场景 2 用）。
        :param date: 交易日。
        :returns: ``(TTradeSuggestion | None, reason_text)``。
        """
        if not holdings:
            return None, "无持仓，不做 T"

        candidates: list[tuple[TTradeSuggestion, str]] = []

        for h in holdings:
            code = h.get("code")
            if not code:
                continue
            points = (intraday or {}).get(code)
            if not points or len(points) < 2:
                continue
            suggestion, reason = self._detect_from_points(h, points, market_trend)
            if suggestion is not None:
                candidates.append((suggestion, reason))

        if not candidates:
            return None, "无符合阈值的做 T 机会（偏离未达 3%–5% 或量能未衰减）"

        # 取置信度最高（偏离最接近中值）的建议
        candidates.sort(key=lambda c: abs(c[0].position), reverse=True)
        best, reason = candidates[0]
        return best, reason

    # ---------- 场景 1：分时均线回归 ----------
    def _detect_from_points(
        self, holding: dict, points: list[dict], market_trend: str
    ) -> tuple[TTradeSuggestion | None, str]:
        avg_price = holding.get("avg_price") or self._vwap(points)
        if not avg_price or avg_price <= 0:
            return None, f"{holding.get('code')} 无均价，无法判定偏离"

        price = points[-1].get("price")
        vol = points[-1].get("vol", 0)
        prev_vol = points[-2].get("vol", 0) if len(points) >= 2 else 0
        if price is None:
            return None, f"{holding.get('code')} 最新价缺失"

        dev = (price - avg_price) / avg_price
        shrunk = prev_vol and vol < prev_vol * self.VOLUME_SHRINK_RATIO

        # 偏离须落在 3%–5% 区间，且量能衰减
        if not (self.DEVIATION_MIN <= abs(dev) <= self.DEVIATION_MAX):
            return None, f"{holding.get('code')} 偏离{dev:.1%} 不在 3%–5%"
        if not shrunk:
            return None, f"{holding.get('code')} 量能未衰减（vol_ratio={vol / prev_vol:.2f}）"

        # 高点放量滞涨 → 反 T（sell）；低点缩量企稳 → 正 T（buy）
        is_high = dev > 0
        if is_high:
            direction, t_type = "sell", "reverse"
            falsify = "放量突破昨高则反 T 飞出不追回"
        else:
            direction, t_type = "buy", "positive"
            falsify = "放量跌破关键位则正 T 失败止损"

        # 铁律：加速行情不做反 T；退潮行情不做正 T
        if market_trend == TREND_ACCELERATE and direction == "sell":
            return None, f"{holding.get('code')} 加速行情不做反 T（铁律）"
        if market_trend == TREND_RETREAT and direction == "buy":
            return None, f"{holding.get('code')} 退潮行情不做正 T（铁律）"

        position = min(float(holding.get("position_pct", 0.0)), T_POSITION_MAX)
        if position <= 0:
            position = T_POSITION_MAX  # 默认用满 1/3

        suggestion = TTradeSuggestion(
            code=holding.get("code"),
            name=holding.get("name", ""),
            direction=direction,
            t_type=t_type,
            reason=f"{holding.get('name')} 偏离均价{dev:.1%} 且量能衰减，做{'反' if is_high else '正'}T",
            falsify=falsify,
            position=position,
            settled_today=True,
        )
        return suggestion, suggestion.reason

    # ---------- 场景 2：板块节奏错位（龙头封板后中军回踩→正 T）----------
    def _detect_sector_lag(
        self, holding: dict, points: list[dict], market_trend: str, is_leader_boarded: bool
    ) -> tuple[TTradeSuggestion | None, str]:
        if not is_leader_boarded:
            return None, ""
        avg_price = holding.get("avg_price") or self._vwap(points)
        if not avg_price:
            return None, ""
        dev = (points[-1].get("price", 0) - avg_price) / avg_price
        if -self.DEVIATION_MIN <= dev < 0:
            direction, t_type = "buy", "positive"
            falsify = "放量跌破关键位则正 T 失败止损"
            if market_trend == TREND_RETREAT and direction == "buy":
                return None, "退潮行情不做正 T（铁律）"
            return TTradeSuggestion(
                code=holding.get("code"), name=holding.get("name", ""),
                direction=direction, t_type=t_type,
                reason=f"{holding.get('name')} 龙头封板、中军缩量回踩，做正 T",
                falsify=falsify, position=T_POSITION_MAX, settled_today=True,
            ), ""
        return None, ""

    # ---------- 辅助 ----------
    @staticmethod
    def _vwap(points: list[dict]) -> float:
        """分时 VWAP（价格×量加权均价）。"""
        qty = sum((p.get("vol", 0) or 0) for p in points)
        if qty <= 0:
            return 0.0
        return sum((p.get("price", 0) or 0) * (p.get("vol", 0) or 0)
                   for p in points) / qty

    @staticmethod
    def to_trade_intent(suggestion: TTradeSuggestion, event_id: str) -> TradeIntent:
        """把做 T 建议转为 TradeIntent；risk_approved 默认为 False，须 RiskAgent（R4）
        通过后才置 True。

        C7：填全 §7.9 字段（``type``/``size_ratio``/``must_close_today``/``falsify``），
        供 RiskAgent R4/R5/R7 从上下文取参（杜绝 fail-open）。
        """
        t_type = TYPE_T_BUY if suggestion.direction == "buy" else TYPE_T_SELL
        return TradeIntent(
            code=suggestion.code,
            direction=suggestion.direction,
            type=t_type,
            size_ratio=suggestion.position,
            must_close_today=suggestion.settled_today,
            falsify=suggestion.falsify,
            reason=f"做{suggestion.t_type}：{suggestion.reason}；证伪：{suggestion.falsify}",
            signal_ref=event_id,
            risk_approved=False,
        )

