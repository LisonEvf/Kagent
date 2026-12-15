"""自持上下文（D15-20）：不预测，只把「此刻的牌面 + 之前的经验」摆清楚。

## 为什么叫「自持」

不再找 alpha（D15-19 Stop & Re-scope = 停）之后，项目的用途回到 **研究 / 复盘 /
纪律工具**：它要能用自己的能力、自己的历史，说清此刻的状态。四块全部来自
**项目里已有的东西**，本模块只做**聚合**，不发明新指标、不产出买卖信号：

| 块 | 用什么 | 回答 |
|---|---|---|
| ``sentiment`` | ``snapshot.sentiment``（``analysis/sentiment_cycle`` + ``sentiment_wiring``）+ ``breadth`` + ``structure`` | 现在的情绪在什么阶段？ |
| ``probability`` | ``live.iv_evidence``（``scanner_core`` 的区间规则命中汇总） | 规则给的方向分是多少？（**未校准**） |
| ``strength`` | ``service.stock(code)["intraday"]``（分时 p/avg/v） | 日内是在走强还是走弱？ |
| ``game`` | ``ivchannel.infer``（多日规则迁移 + 位置 → 博弈点） | 多日结构在博弈什么价位？ |
| ``experience`` | ``memory_mirror`` / ``verdict_ledger`` / ``judgement_flips`` / ``stock_memory`` | 以前这么判对不对？有什么教训？ |

## 三条硬边界（继承项目自己的纪律）

1. **不预测、不给买卖**：拼出来的是一张「状态卡」；所有块的 ``source`` 可追溯。
2. **没数据就说没有**：每块都有 ``available``；缺的进 ``missing``，不用 0 伪装。
3. **未校准的就标未校准**：``probability.p_bull`` 只是把规则分压到 0..1 的
   映射（``0.5 + 0.5*tanh(score)``）—— H-004/H-005 已经证明这些规则的方向语义
   没被样本外验证过。**不能当胜率读**。
"""

from __future__ import annotations

import math
from datetime import datetime

__all__ = [
    "build_market_context",
    "build_stock_context",
    "sentiment_block",
    "probability_block",
    "strength_block",
    "game_block",
    "experience_block",
]

_PHASE_CN = {
    "ice": "冰点",
    "warmup": "预热",
    "hot": "高潮",
    "overheat": "过热",
    "cooling": "退潮",
}


def _num(v, default=None):
    try:
        if v is None:
            return default
        return float(v)
    except (TypeError, ValueError):
        return default


def _now() -> str:
    return datetime.now().isoformat(timespec="seconds")


# ---------------------------------------------------------------- 情绪

def sentiment_block(snap: dict) -> dict:
    """情绪块：snapshot.sentiment（sentiment_cycle）+ breadth + structure。

    snapshot 里 ``sentiment`` 由 ``sentiment_wiring.build_sentiment`` 生成；
    如果快照没带（旧缓存），这里尝试现算一次；仍不行就 ``available=False``。
    """
    snap = snap or {}
    sent = snap.get("sentiment") or {}
    if not isinstance(sent, dict) or not sent:
        try:
            from kagent.live import sentiment_wiring

            sent = sentiment_wiring.build_sentiment(snap)
        except Exception as exc:  # noqa: BLE001 - 情绪不可用不影响别的块
            sent = {"available": False, "error": f"{type(exc).__name__}: {exc}"}
    breadth = snap.get("breadth") or {}
    structure = snap.get("structure") or {}
    if isinstance(structure, dict):
        stype = structure.get("type") or ""
        reasons = list(structure.get("reasons") or [])[:3]
    else:
        stype, reasons = str(structure), []
    phase = sent.get("phase")
    return {
        "available": bool(sent.get("available")),
        "phase": phase,
        "phase_cn": _PHASE_CN.get(str(phase), phase),
        "score": sent.get("score"),
        "description": sent.get("description") or "",
        "structure": stype,
        "structure_reasons": reasons,
        "breadth": {
            "up_ratio": breadth.get("up_ratio"),
            "limit_up": breadth.get("limit_up"),
            "limit_down": breadth.get("limit_down"),
            "fail_rate": breadth.get("fail_rate"),
            "promotion_rate": breadth.get("promotion_rate"),
            "loss_effect": breadth.get("loss_effect"),
            "streak_max": snap.get("streak_max"),
        },
        "missing": list(sent.get("missing") or []),
        "degraded": list(sent.get("degraded") or []),
        "source": "snapshot.sentiment ← analysis/sentiment_cycle + sentiment_wiring；breadth/structure 来自同一快照",
    }


# ---------------------------------------------------------------- 规则概率

def probability_block(code: str, hday: str) -> dict:
    """规则概率块：``live.iv_evidence`` 的当日证据（scanner_core 规则汇总）。

    ``p_bull`` 是 ``0.5 + 0.5*tanh(rule_score)`` —— **未校准的映射**，
    只为把方向分压进 0..1；**不是胜率**（H-004/H-005 未通过）。
    """
    code = str(code or "").strip()
    if not code or not hday:
        return {"available": False, "note": "缺 code 或 hday", "hday": hday,
                "source": "live.iv_evidence.evidence_for_codes"}
    try:
        from kagent.live import iv_evidence
    except Exception as exc:  # noqa: BLE001
        return {"available": False, "note": f"iv_evidence 不可用：{exc}", "hday": hday}

    base = {"hday": hday, "source": "live.iv_evidence.evidence_for_codes "
                                  "← var/iv/{hday}.parquet ← scanner_core rules"}
    try:
        ev = iv_evidence.evidence_for_codes([code], hday).get(code)
    except Exception as exc:  # noqa: BLE001
        return {**base, "available": False,
                "note": f"读区间证据失败：{type(exc).__name__}: {exc}"}
    if not ev:
        return {**base, "available": False,
                "note": "当日没有入证据的区间命中（没扫描 / no_data / 未达证据门槛）"}
    score = _num(ev.get("score"), 0.0) or 0.0
    p_bull = round(0.5 + 0.5 * math.tanh(score), 3)
    hits = list(ev.get("hits") or [])
    return {
        **base,
        "available": True,
        "rule_score": score,
        "verdict": ev.get("verdict"),
        "p_bull": p_bull,
        "calibrated": False,
        "considered": ev.get("considered"),
        "entered": bool(ev.get("entered")),
        "hits": [
            {"rule_id": h.get("rule_id"), "rule_name": h.get("rule_name"),
             "iv_code": h.get("iv_code"), "level": h.get("level")}
            for h in hits[:3]
        ],
        "note": ("p_bull = 0.5 + 0.5*tanh(rule_score)，**未校准** —— 只是把规则方向分"
                 "压到 0..1 的映射，不是胜率（H-004/H-005 未过，不能当概率读）"),
    }


# ---------------------------------------------------------------- 分时强弱

def strength_block(stock: dict) -> dict:
    """日内分时强弱块：只用 ``service.stock(code)["intraday"]`` 的 p/avg/v。

    口径（先写死，避免事后解释）：
      - ``chg_pct``：现价相对昨收；
      - ``above_avg``：现价 vs 当日均价（``avg``）；
      - ``above_avg_ratio``：有多少分钟 p ≥ avg；
      - ``range_pos``：现价在当日分时高低点之间的位置（0..1）；
      - ``label``：强 = 现价≥均价 且 涨 且 range_pos≥0.6；
                弱 = 现价<均价 且 跌；其余 = 中性/分歧。
    """
    stock = stock or {}
    quote = stock.get("quote") or {}
    rows = [r for r in (stock.get("intraday") or [])
            if _num(r.get("p")) is not None]
    if not rows:
        return {"available": False, "note": "无当日分时（盘前/停牌/取数失败）",
                "source": "service.stock(code).intraday"}
    prices = [float(r["p"]) for r in rows]
    last = rows[-1]
    p = float(last.get("p") or 0.0)
    avg = _num(last.get("avg"), 0.0) or 0.0
    pre = _num(quote.get("pre_close"), 0.0) or 0.0
    if not pre and prices[0] > 0:
        pre = prices[0]
    chg = round((p / pre - 1) * 100, 2) if pre else None
    hi, lo = max(prices), min(prices)
    range_pos = round((p - lo) / (hi - lo), 3) if hi > lo else None
    above = bool(avg and p >= avg)
    ratio = round(sum(1 for r in rows if float(r["p"]) >= float(r.get("avg") or 0))
                  / len(rows), 3) if avg else None
    if above and chg is not None and chg > 0 and (range_pos or 0) >= 0.6:
        label = "强"
    elif (not above) and chg is not None and chg < 0:
        label = "弱"
    else:
        label = "中性/分歧"
    return {
        "available": True,
        "label": label,
        "p": p,
        "avg": avg,
        "chg_pct": chg,
        "above_avg": above,
        "above_avg_ratio": ratio,
        "range_pos": range_pos,
        "day_high": hi,
        "day_low": lo,
        "n_minutes": len(rows),
        "as_of_time": str(last.get("t") or ""),
        "source": "service.stock(code).intraday（p/avg/v 分时）",
        "basis": ["现价 vs 均价", "涨跌幅", "分时区间位置"],
    }


# ---------------------------------------------------------------- 多日博弈

def game_block(code: str, *, days: int = 10) -> dict:
    """多日博弈块：``ivchannel.infer.infer``（多日规则迁移 + 位置 → 博弈点）。

    只把它的结论**搬**过来；不给买卖建议（它的 disclaimer 也带上）。
    """
    try:
        from kagent.ivchannel import infer as _infer
        from kagent.ivchannel import store as _store
        from kagent.live.api_iv import _load_kline_ctx
    except Exception as exc:  # noqa: BLE001
        return {"available": False, "note": f"infer 模块不可用：{exc}"}
    try:
        hits = _store.read_stock(code, days=days + 10, end=None)
        kline, ctx = _load_kline_ctx(code)
        res = _infer.infer(hits, kline=kline, ctx=ctx, days=days)
    except Exception as exc:  # noqa: BLE001
        return {"available": False, "note": f"多日推演失败：{type(exc).__name__}: {exc}",
                "source": "ivchannel.infer"}
    if res.get("status") != "ok":
        return {"available": False, "note": res.get("note") or res.get("status"),
                "source": "ivchannel.infer", "window": res.get("window")}
    intent = res.get("intent") or {}
    return {
        "available": True,
        "window": res.get("window"),
        "n_days": res.get("n_days"),
        "position": res.get("position"),
        "intent": {k: intent.get(k) for k in
                   ("label", "direction", "summary", "dominant_group",
                    "group_intent", "evidence", "falsify", "source")},
        "battle": res.get("battle"),
        "transition": res.get("transition"),
        "falsify": res.get("falsify"),
        "disclaimer": res.get("disclaimer"),
        "source": "ivchannel.infer（多日规则迁移 + 位置 → 博弈点）",
    }


# ---------------------------------------------------------------- 经验

def experience_block(code: str = "") -> dict:
    """历史分析记录 + 反馈 → 上下文经验。

    - 判断卡：``memory_mirror.accuracy()`` 的按主题确认/证伪统计（样本数 <30 标不足）；
    - 证伪档案：``verdict_ledger.stats()`` 的 outcome / 命中率；
    - 盘中翻转：``judgement_flips`` 的最近教训（lesson_for）；
    - 复盘结算：``review_settlement.latest_settlements()`` 的 hit/miss/changed 计数；
    - 单票分析：``stock_memory.for_code(code)`` 的最近几条（action/confidence）。

    **只做上下文提示，不改任何阈值/置信度**（plan §0）。
    """
    out: dict = {"available": True}
    missing: list[str] = []

    try:
        from kagent.live import memory_mirror
        acc = memory_mirror.accuracy()
        themes = []
        confirmed = falsified = 0
        for seq, s in acc.items():
            confirmed += int(s.get("confirmed") or 0)
            falsified += int(s.get("falsified") or 0)
            if (s.get("decided") or 0) > 0:
                themes.append({
                    "seq": seq, "theme": s.get("theme"),
                    "decided": s.get("decided"),
                    "confirmed": s.get("confirmed"),
                    "falsified": s.get("falsified"),
                    "confirmed_rate": s.get("confirmed_rate"),
                    "avg_confidence": s.get("avg_confidence"),
                    "calibration": s.get("calibration"),
                    "sufficient": s.get("sufficient"),
                })
        themes.sort(key=lambda x: -(x.get("decided") or 0))
        out["judgement"] = {
            "confirmed": confirmed, "falsified": falsified,
            "decided": confirmed + falsified,
            "confirmed_rate": round(confirmed / (confirmed + falsified), 3)
                             if (confirmed + falsified) else None,
            "themes": themes[:5],
        }
    except Exception as exc:  # noqa: BLE001
        missing.append("judgement")
        out["judgement"] = {"error": f"{type(exc).__name__}: {exc}"}

    try:
        from kagent.live import verdict_ledger
        st = verdict_ledger.stats()
        out["verdict_ledger"] = {"settled": st.get("settled"),
                                 "hit_rate": st.get("hit_rate"),
                                 "by_outcome": st.get("by_outcome"),
                                 "total": st.get("total")}
    except Exception as exc:  # noqa: BLE001
        missing.append("verdict_ledger")
        out["verdict_ledger"] = {"error": f"{type(exc).__name__}: {exc}"}

    try:
        from kagent.live import judgement_flips as jf
        flips = jf.history(limit=200)[-3:]
        out["lessons"] = [{"title": f.get("title"), "cause": f.get("cause"),
                           "lesson": f.get("lesson"), "at": f.get("falsified_at")}
                          for f in flips]
        out["flips_total"] = len(jf.history(limit=500))
    except Exception as exc:  # noqa: BLE001
        missing.append("lessons")
        out["lessons"] = []
        out["lessons_error"] = f"{type(exc).__name__}: {exc}"

    try:
        from kagent.live import review_settlement as rs
        settle = rs.latest_settlements()
        counts: dict[str, int] = {}
        for row in settle.values():
            v = str(row.get("verdict") or "")
            if v:
                counts[v] = counts.get(v, 0) + 1
        out["review"] = {"days": len(settle), **counts}
    except Exception as exc:  # noqa: BLE001
        missing.append("review")
        out["review"] = {"error": f"{type(exc).__name__}: {exc}"}

    if code:
        try:
            from kagent.live import stock_memory
            rows = stock_memory.for_code(code, 5)
            out["stock"] = {
                "n": len(rows),
                "recent": [{"at": r.get("at"), "action": r.get("action"),
                            "confidence": r.get("confidence"),
                            "source": r.get("source")} for r in rows[-3:]],
            }
        except Exception as exc:  # noqa: BLE001
            missing.append("stock_memory")
            out["stock"] = {"error": f"{type(exc).__name__}: {exc}"}

    out["missing"] = missing
    out["note"] = ("只做上下文：历史确认率/教训/上一次怎么做。**不改阈值，不改置信度**；"
                   "decided < 30 的统计只是轶事，不是概率先验。")
    return out


# ---------------------------------------------------------------- 组装

def _snapshot_note() -> str:
    return ""


def build_market_context(snap: dict | None = None) -> dict:
    """市场级的自持上下文：情绪 + 经验（+ 宽度）。不需要 code。"""
    if snap is None:
        try:
            from kagent.live.api import get_service
            snap = get_service().market_snapshot() or {}
        except Exception as exc:  # noqa: BLE001
            return {"available": False, "as_of": "", "built_at": _now(),
                    "note": f"快照不可用：{type(exc).__name__}: {exc}",
                    "missing": ["sentiment", "experience"]}
    return {
        "available": True,
        "as_of": snap.get("as_of") or "",
        "built_at": _now(),
        "code": None,
        "sentiment": sentiment_block(snap),
        "experience": experience_block(),
        "missing": [],
    }


def build_stock_context(code: str, *, snap: dict | None = None,
                        stock: dict | None = None, hday: str = "",
                        days: int = 10) -> dict:
    """个股级的自持上下文：情绪 / 规则概率 / 分时强弱 / 多日博弈 / 经验。

    ``snap`` / ``stock`` 可注入（测试用）；缺省走 ``get_service()``。
    ``hday`` 缺省取 snapshot 的 ``as_of``。
    """
    code = str(code or "").strip()
    missing: list[str] = []

    if snap is None:
        try:
            from kagent.live.api import get_service
            snap = get_service().market_snapshot() or {}
        except Exception as exc:  # noqa: BLE001
            snap = {}
            missing.append("snapshot")
    hday = hday or str(snap.get("as_of") or "")

    sent = sentiment_block(snap)

    if stock is None:
        try:
            from kagent.live.api import get_service
            stock = get_service().stock(code) or {}
        except Exception as exc:  # noqa: BLE001
            stock = {}
            missing.append("stock")

    strength = strength_block(stock)
    probability = probability_block(code, hday)
    game = game_block(code, days=days)
    experience = experience_block(code)

    for name, blk in (("probability", probability), ("strength", strength),
                      ("game", game), ("sentiment", sent)):
        if not blk.get("available"):
            missing.append(name)

    return {
        "available": bool(code),
        "as_of": hday,
        "built_at": _now(),
        "code": code,
        "sentiment": sent,
        "probability": probability,
        "strength": strength,
        "game": game,
        "experience": experience,
        "missing": sorted(set(missing)),
        "note": ("自持上下文：只用项目现有能力聚合状态，不预测、不给买卖。"
                 "probability.p_bull 未校准，不能当胜率读。"),
    }
