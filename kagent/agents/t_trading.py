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
from kagent.contracts.market import KeyLevels

# 做 T 仓位上限（plan §6.2）
T_POSITION_MAX = 1 / 3


class TTradingAgent:
    """做 T 建议：仅持仓股，纯规则判定方向，输出建议经风控。"""

    # 偏离阈值（plan §5.2）
    DEVIATION_MIN = 0.03
    DEVIATION_MAX = 0.05
    # 量能衰减（相对前一根）
    VOLUME_SHRINK_RATIO = 0.8
    # 关键位第三次测试（O-29）
    KEY_LEVEL_TEST_MIN = 3

    def run(
        self,
        *,
        holdings: list[dict[str, Any]],
        intraday: dict[str, list[dict]] | None = None,
        market_trend: str = "normal",
        is_leader_boarded: bool = True,
        key_levels: dict[str, KeyLevels] | None = None,
        date: str = "",
    ) -> tuple[TTradeSuggestion | None, str]:
        """做 T 建议主流程（三场景，plan §5.2）。

        :param holdings: 持仓 ``[{code, name, avg_price, position_pct}]``。
        :param intraday: ``{code: [{time, price, avg, vol}]}`` 分时数据。
        :param market_trend: 市场趋势 accelerate/normal/retreat。
        :param is_leader_boarded: 板块龙头是否已封板（场景 2 用）。
        :param key_levels: ``{code: KeyLevels}``，场景 3 关键位第三次测试。
        :param date: 交易日。
        :returns: ``(TTradeSuggestion | None, reason_text)``。
        """
        if not holdings:
            return None, "无持仓，不做 T"

        candidates: list[tuple[TTradeSuggestion, float, str]] = []
        key_levels = key_levels or {}

        for h in holdings:
            code = h.get("code")
            if not code:
                continue
            points = (intraday or {}).get(code)
            if not points or len(points) < 2:
                continue
            # 三场景：优先级 ① > ② > ③，单标只取首个命中
            suggestion, confidence, reason = self._detect_from_points(
                h, points, market_trend)
            if suggestion is None:
                suggestion, confidence, reason = self._detect_sector_lag(
                    h, points, market_trend, is_leader_boarded)
            if suggestion is None:
                suggestion, confidence, reason = self._detect_key_level_test(
                    h, points, key_levels.get(code), market_trend)
            if suggestion is not None:
                candidates.append((suggestion, confidence, reason))

        if not candidates:
            return None, "无符合阈值的做 T 机会（偏离未达 3%–5% 或量能未衰减）"

        # 取置信度最高者（N-12：偏离中值接近度 × 量能衰减度，非按 position）
        candidates.sort(key=lambda c: c[1], reverse=True)
        best, confidence, reason = candidates[0]
        best.confidence = confidence
        return best, reason

    # ---------- 场景 1：分时均线回归 ----------
    def _detect_from_points(
        self, holding: dict, points: list[dict], market_trend: str
    ) -> tuple[TTradeSuggestion | None, float, str]:
        avg_price = holding.get("avg_price") or self._vwap(points)
        if not avg_price or avg_price <= 0:
            return None, 0.0, f"{holding.get('code')} 无均价，无法判定偏离"

        price = points[-1].get("price")
        vol = points[-1].get("vol", 0)
        prev_vol = points[-2].get("vol", 0) if len(points) >= 2 else 0
        if price is None:
            return None, 0.0, f"{holding.get('code')} 最新价缺失"

        dev = (price - avg_price) / avg_price
        vol_ratio = vol / prev_vol if prev_vol else 0.0
        shrunk = prev_vol and vol < prev_vol * self.VOLUME_SHRINK_RATIO

        # 偏离须落在 3%–5% 区间，且量能衰减
        if not (self.DEVIATION_MIN <= abs(dev) <= self.DEVIATION_MAX):
            return None, 0.0, f"{holding.get('code')} 偏离{dev:.1%} 不在 3%–5%"
        if not shrunk:
            return None, 0.0, f"{holding.get('code')} 量能未衰减（vol_ratio={vol_ratio:.2f}）"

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
            return None, 0.0, f"{holding.get('code')} 加速行情不做反 T（铁律）"
        if market_trend == TREND_RETREAT and direction == "buy":
            return None, 0.0, f"{holding.get('code')} 退潮行情不做正 T（铁律）"

        # N-13：position_pct 缺失 → 不生成建议（不默认 1/3）
        position_pct = holding.get("position_pct")
        if not position_pct or position_pct <= 0:
            return None, 0.0, f"{holding.get('code')} position_pct 缺失，不生成建议（N-13）"
        position = min(float(position_pct), T_POSITION_MAX)

        confidence = self._confidence(dev, vol_ratio)
        suggestion = TTradeSuggestion(
            code=holding.get("code"),
            name=holding.get("name", ""),
            direction=direction,
            t_type=t_type,
            reason=f"{holding.get('name')} 偏离均价{dev:.1%} 且量能衰减，做{'反' if is_high else '正'}T",
            falsify=falsify,
            position=position,
            settled_today=True,
            confidence=confidence,
        )
        return suggestion, confidence, suggestion.reason

    # ---------- 场景 2：板块节奏错位（龙头封板后中军回踩→正 T）----------
    def _detect_sector_lag(
        self, holding: dict, points: list[dict], market_trend: str, is_leader_boarded: bool
    ) -> tuple[TTradeSuggestion | None, float, str]:
        if not is_leader_boarded:
            return None, 0.0, ""
        code = holding.get("code")
        avg_price = holding.get("avg_price") or self._vwap(points)
        if not avg_price:
            return None, 0.0, ""
        price = points[-1].get("price", 0)
        dev = (price - avg_price) / avg_price
        vol = points[-1].get("vol", 0)
        prev_vol = points[-2].get("vol", 0) if len(points) >= 2 else 0
        vol_ratio = vol / prev_vol if prev_vol else 0.0
        # 中军缩量回踩：价格在均价下方（回踩）且量能衰减
        if not (-self.DEVIATION_MIN <= dev < 0):
            return None, 0.0, ""
        if not (vol and vol < prev_vol * self.VOLUME_SHRINK_RATIO):
            return None, 0.0, ""
        # 铁律：退潮行情不做正 T
        if market_trend == TREND_RETREAT:
            return None, 0.0, f"{code} 退潮行情不做正 T（铁律）"
        # N-13：position_pct 缺失 → 不生成建议
        position_pct = holding.get("position_pct")
        if not position_pct or position_pct <= 0:
            return None, 0.0, f"{code} position_pct 缺失，不生成建议（N-13）"
        position = min(float(position_pct), T_POSITION_MAX)

        confidence = self._confidence(dev, vol_ratio)
        suggestion = TTradeSuggestion(
            code=code, name=holding.get("name", ""),
            direction="buy", t_type="positive",
            reason=f"{holding.get('name')} 龙头封板、中军缩量回踩，做正 T",
            falsify="放量跌破关键位则正 T 失败止损",
            position=position, settled_today=True, confidence=confidence,
        )
        return suggestion, confidence, ""

    # ---------- 场景 3：关键位第三次测试（O-29）----------
    def _detect_key_level_test(
        self, holding: dict, points: list[dict], key_level: KeyLevels | None, market_trend: str
    ) -> tuple[TTradeSuggestion | None, float, str]:
        code = holding.get("code")
        if not key_level or key_level.tests_count < self.KEY_LEVEL_TEST_MIN:
            return None, 0.0, ""
        price = points[-1].get("price")
        ref = key_level.prev_high or key_level.open
        if not ref or ref <= 0 or price is None:
            return None, 0.0, ""
        vol = points[-1].get("vol", 0)
        prev_vol = points[-2].get("vol", 0) if len(points) >= 2 else 0
        vol_ratio = vol / prev_vol if prev_vol else 0.0
        # 第三次测试且缩量
        if not (vol and vol < prev_vol * self.VOLUME_SHRINK_RATIO):
            return None, 0.0, ""
        # 测试的是前高（压力）→ 反 T；测试的是今开（支撑）→ 正 T
        if key_level.prev_high and price >= key_level.prev_high:
            direction, t_type = "sell", "reverse"
            falsify = "放量突破昨高则反 T 飞出不追回"
            if market_trend == TREND_ACCELERATE:
                return None, 0.0, f"{code} 加速行情不做反 T（铁律）"
        else:
            direction, t_type = "buy", "positive"
            falsify = "放量跌破关键位则正 T 失败止损"
            if market_trend == TREND_RETREAT:
                return None, 0.0, f"{code} 退潮行情不做正 T（铁律）"
        # N-13：position_pct 缺失 → 不生成建议
        position_pct = holding.get("position_pct")
        if not position_pct or position_pct <= 0:
            return None, 0.0, f"{code} position_pct 缺失，不生成建议（N-13）"
        position = min(float(position_pct), T_POSITION_MAX)

        # 场景 3 置信度：量能衰减度 × 测试次数加成（第 3 次=1.0）
        confidence = round(
            max(0.0, 1.0 - vol_ratio) * (min(key_level.tests_count, 5) / 5.0), 4)
        suggestion = TTradeSuggestion(
            code=code, name=holding.get("name", ""),
            direction=direction, t_type=t_type,
            reason=f"{holding.get('name')} 关键位第{key_level.tests_count}次测试缩量，做{'反' if direction == 'sell' else '正'}T",
            falsify=falsify, position=position, settled_today=True, confidence=confidence,
        )
        return suggestion, confidence, suggestion.reason

    # ---------- 辅助 ----------
    @staticmethod
    def _confidence(dev: float, vol_ratio: float) -> float:
        """置信度 = 偏离中值接近度 × 量能衰减度（plan §5.2，N-12）。

        偏离中值（4%）越近越高（三角，0.03/0.05 处为 0）；量能萎缩越多越高。
        """
        deviation_proximity = max(0.0, 1.0 - abs(abs(dev) - 0.04) / 0.01)
        volume_shrink = max(0.0, 1.0 - vol_ratio)
        return round(deviation_proximity * volume_shrink, 4)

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

        C7/C9：填全 §7.9 字段（``type``/``size_ratio``/``must_close_today``/
        ``falsify``/``target``/``event_id``），供 RiskAgent R4/R5/R7 从上下文取参
        （杜绝 fail-open）。
        """
        t_type = TYPE_T_BUY if suggestion.direction == "buy" else TYPE_T_SELL
        return TradeIntent(
            code=suggestion.code,
            direction=suggestion.direction,
            type=t_type,
            target={"code": suggestion.code, "name": suggestion.name},
            size_ratio=suggestion.position,
            must_close_today=suggestion.settled_today,
            falsify=suggestion.falsify,
            reason=f"做{suggestion.t_type}：{suggestion.reason}；证伪：{suggestion.falsify}",
            event_id=event_id,
            signal_ref=event_id,
            risk_approved=False,
        )
