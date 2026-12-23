"""W4 市场读数：四个并列维度，**不是一个综合状态分，更不是动作**。

- 宽度：全 A 上涨占比、涨停/跌停、炸板率、连板高度；
- 情绪阶段：``sentiment_cycle`` 的有证据阶段（unknown 不冒充 cooling）；
- 量能/流动性：当前收盘口径的 amount/ratio/state；
- 主线与风格：题材线是否有所依据的主线线索 + 大小盘 spread。

唯一动作入口仍是 ``kagent.strategy.playbook.build_playbook``。这里没有
``score`` 或 ``strong/weak`` 的综合评分，也没有建议仓位；调用方可以并排看四个
维度为什么互不一致，但不能把它们加权成一个“强/弱”。

W4 的旧 ``structure.type``（由 RuleEngine 生成）只作兼容参考字段，
``legacy_breadth_label`` 仅是本文件的 reference_only 旧宽度标签。
"""

from __future__ import annotations

from typing import Any

from kagent.analysis.oversold_rebound import (
    DEFAULT_CLOSE_POS_MIN,
    DEFAULT_MIN_UNIVERSE,
    DEFAULT_OVERSOLD_20D,
    DEFAULT_TOP_N,
    build_oversold_rebound_reference,
)
from kagent.rules.thresholds import threshold_config

MARKET_READ_VERSION = "market-read-v1"

RULE_STRUCTURE_LABEL = {
    "reversal": "撤退",
    "euphoria": "情绪高潮",
    "trend_continuation": "普涨",
    "grouping": "抱团",
    "speculation": "妖股炒作",
    "chaos": "混沌",
    "range_bound": "震荡",
    "weak": "弱",
    "unknown": "未知",
}

_BREADTH_LABEL = {
    "broad": "宽度偏强",
    "mixed": "宽度分化",
    "narrow": "宽度偏弱",
    "unknown": "宽度未知",
}
_SENTIMENT_LABEL = {
    "ice": "冰点",
    "warmup": "回暖",
    "hot": "火热",
    "overheat": "过热",
    "cooling": "退潮",
    "unknown": "未判定",
}
_LIQUIDITY_LABEL = {
    "EXPANDING": "量能扩张",
    "CONTRACTING": "量能收缩",
    "NEUTRAL": "量能中性",
    "UNKNOWN": "量能未知",
}
_STYLE_LABEL = {
    "SMALL_HOT": "小盘偏强",
    "LARGE_HOT": "大盘偏强",
    "BALANCED": "大小盘均衡",
    "UNKNOWN": "风格未知",
}


def _num(value: Any) -> float | None:
    try:
        x = float(value)
        return x if x == x else None
    except (TypeError, ValueError):
        return None


def _dim(state: str, label: str, *, available: bool, facts: dict,
         missing: list[str] | None = None, note: str = "", **extra: Any) -> dict:
    return {
        "available": bool(available),
        "state": state,
        "label": label,
        "facts": facts,
        "missing": list(missing or []),
        "note": note,
        **extra,
    }


def _breadth_dim(snap: dict) -> dict:
    b = snap.get("breadth") or {}
    n = _num(b.get("n")) or 0
    up_ratio = _num(b.get("up_ratio"))
    facts = {k: b.get(k) for k in (
        "n", "up", "down", "flat", "limit_up", "limit_down", "up_ratio",
        "limit_up_ratio", "fail_rate", "touched_limit", "streak_max",
    )}
    facts["streak_max"] = snap.get("streak_max")
    if n <= 0 or up_ratio is None:
        return _dim("unknown", _BREADTH_LABEL["unknown"], available=False,
                    facts=facts, missing=["breadth.n" if n <= 0 else "breadth.up_ratio"],
                    note="全A横截面未就绪，不把空数据读成弱")
    broad = float(threshold_config("market_read.breadth.broad_up_ratio", 0.70) or 0.70)
    weak = float(threshold_config("market_read.breadth.weak_up_ratio", 0.35) or 0.35)
    state = "broad" if up_ratio >= broad else "narrow" if up_ratio < weak else "mixed"
    return _dim(state, _BREADTH_LABEL[state], available=True, facts=facts,
                note="宽度只陈述涨跌家数结构，不代表方向判断")


def _sentiment_dim(snap: dict) -> dict:
    s = snap.get("sentiment") or {}
    phase = str(s.get("phase") or "unknown")
    available = bool(s.get("available")) and phase not in ("", "None", "unknown")
    facts = {
        "stage_level": s.get("stage_level"),
        "metrics": s.get("metrics"),
        "conditions": s.get("conditions") or {},
    }
    return _dim(
        phase if phase else "unknown",
        _SENTIMENT_LABEL.get(phase, phase or "未判定"),
        available=available,
        facts=facts,
        missing=list(s.get("missing") or []),
        degraded=list(s.get("degraded") or []),
        condition_states=dict(s.get("conditions") or {}),
        note=str(s.get("description") or ""),
    )


def _liquidity_dim(snap: dict) -> dict:
    liq = snap.get("liquidity") or {}
    ratio = _num(liq.get("ratio"))
    same_time = _num(liq.get("ratio_same_time") or liq.get("same_time_ratio"))
    state = str(liq.get("state") or "UNKNOWN")
    if ratio is None:
        return _dim("unknown", _LIQUIDITY_LABEL["UNKNOWN"], available=False,
                    facts={"amount_yi": liq.get("amount_yi"), "ratio": None,
                           "state": state},
                    missing=["liquidity.ratio"],
                    note="缺量能比，量能状态未知")
    facts = {"amount_yi": liq.get("amount_yi"), "ratio": ratio,
             "state": state, "ratio_basis": "same_time" if same_time is not None else "full_day_static"}
    if same_time is not None:
        # 同时点 ratio 才是盘中方向信号；旧 state 可能来自全天静态口径。
        state = ("EXPANDING" if same_time >= 1.15
                 else "CONTRACTING" if same_time <= 0.85 else "NEUTRAL")
        label = _LIQUIDITY_LABEL.get(state, _LIQUIDITY_LABEL["UNKNOWN"])
        facts["ratio_same_time"] = same_time
        facts["ratio_full_day"] = liq.get("ratio_full_day")
        facts["state"] = state
        meta = liq.get("ratio_same_time_meta") or {}
        return _dim(state.lower(), label, available=True, facts=facts,
                    note=(f"同时点口径：当前累计 / 前{meta.get('prior_days') or 'N'}日"
                          f"同一时刻（{meta.get('minute') or '—'}）累计均额；"
                          "不是全天同比"))
    # 盘中累计成交额 / 前 5 日全天均额不是同一个时点的量能比；此时只能
    # 说“待归一”，不能把 0.17x 写成“量能收缩”。收盘后（_intraday_partial=False）
    # 或拿到 ratio_same_time 时，才给出收缩/扩张状态。
    if bool(snap.get("_intraday_partial")) and same_time is None:
        return _dim("unknown", "量能待归一", available=True,
                    facts=facts,
                    note="盘中累计成交额 / 前5日全天均额，非同时点；不能据此判缩量/放量（等同时点口径或收盘）")
    label = _LIQUIDITY_LABEL.get(state, _LIQUIDITY_LABEL["UNKNOWN"])
    return _dim(state.lower(), label, available=True,
                facts=facts,
                note="收盘口径：当日成交额 / 前5个交易日全天均额（全天静态，不是同时点）")


def _mainline_style_dim(snap: dict) -> dict:
    tl = snap.get("theme_lines") or {}
    lines = tl.get("lines") or []
    tl_available = bool(tl.get("available")) and bool(lines)
    confirmed = [ln for ln in lines
                 if not ln.get("low_confidence")
                 and (int(ln.get("limit_up_n") or 0) >= 2
                      or float(ln.get("chg") or 0) >= 3.0
                      or ln.get("heat_trend") == "up")]
    if not tl_available:
        main_state, main_label = "unknown", "主线未知"
    elif confirmed:
        main_state, main_label = "observed", "有主线线索"
    elif lines:
        main_state, main_label = "unconfirmed", "主线待确认"
    else:
        main_state, main_label = "none", "无主线线索"

    top_lines = []
    for ln in sorted(lines, key=lambda x: (
            -int(x.get("limit_up_n") or 0), -float(x.get("chg") or 0)))[:5]:
        top_lines.append({
            "line_id": ln.get("line_id"),
            "name": ln.get("name"),
            "kind": ln.get("kind"),
            "chg": ln.get("chg"),
            "limit_up_n": ln.get("limit_up_n"),
            "low_confidence": bool(ln.get("low_confidence")),
            "leaders": [r.get("name") for r in (ln.get("leaders") or [])][:3],
        })

    sb = snap.get("size_bias") or {}
    spread = _num(sb.get("spread"))
    style_state = str(sb.get("state") or "UNKNOWN")
    style_ok = spread is not None and style_state != "UNKNOWN"
    style = _dim(
        style_state.lower() if style_ok else "unknown",
        _STYLE_LABEL.get(style_state, _STYLE_LABEL["UNKNOWN"]),
        available=style_ok,
        facts={"spread": spread, "small": sb.get("small"), "large": sb.get("large"),
               "state": style_state},
        missing=[] if style_ok else ["size_bias.spread"],
        note="中证1000 涨幅 − 上证50 涨幅" if style_ok else "大小盘数据不足",
    )
    main = {
        "available": tl_available,
        "state": main_state,
        "label": main_label,
        "facts": {"lines_n": len(lines), "confirmed_n": len(confirmed),
                  "low_confidence_n": sum(1 for x in lines if x.get("low_confidence")),
                  "top_lines": top_lines},
        "missing": [] if tl_available else ["theme_lines"],
        "note": "主线 = 题材线中「非低置信且至少2涨停/涨3%/热度上行」的线索；不预测延续",
    }
    return _dim(
        main_state, main_label,
        available=bool(tl_available or style_ok),
        facts={"mainline": main, "style": style},
        missing=list(main["missing"]) + list(style["missing"]),
        note="主线与风格是两件事；本维度不合成方向分",
    )


def build_market_read(snap: dict, *, structure_ref: dict | None = None,
                      legacy_ref: dict | None = None) -> dict:
    """从一份已组装的快照生成四维市场读数。

    ``structure_ref`` 是 RuleEngine 的结构标签参考（reference_only，不驱动动作）；
    ``legacy_ref`` 是旧 ``classify_structure`` 的参考输出。两者都不参与
    ``playbook`` 的仓位/动作计算，只供页面和归档追溯。
    """
    dims = {
        "breadth": _breadth_dim(snap),
        "sentiment": _sentiment_dim(snap),
        "liquidity": _liquidity_dim(snap),
        "mainline_style": _mainline_style_dim(snap),
    }
    missing: list[str] = []
    for name, d in dims.items():
        missing.extend(f"{name}.{x}" for x in d.get("missing") or [])
    # 超跌反弹参考（reference_only）：只把形态摊开，不参与上面四维、动作或评分。
    # 阈值统一走 threshold_config；缺 _rows 时 helper 自己返回 unknown，不猜 0。
    _over = threshold_config("market_read.oversold_rebound.chg_20d_max",
                             DEFAULT_OVERSOLD_20D)
    _pos = threshold_config("market_read.oversold_rebound.close_pos_min",
                            DEFAULT_CLOSE_POS_MIN)
    _minu = threshold_config("market_read.oversold_rebound.min_universe",
                             DEFAULT_MIN_UNIVERSE)
    _topn = threshold_config("market_read.oversold_rebound.top_n", DEFAULT_TOP_N)
    oversold_ref = build_oversold_rebound_reference(
        snap,
        oversold_20d=float(_over if _over is not None else DEFAULT_OVERSOLD_20D),
        close_pos_min=float(_pos if _pos is not None else DEFAULT_CLOSE_POS_MIN),
        min_universe=int(_minu if _minu is not None else DEFAULT_MIN_UNIVERSE),
        top_n=int(_topn if _topn is not None else DEFAULT_TOP_N),
    )
    return {
        "version": MARKET_READ_VERSION,
        "as_of": snap.get("as_of") or "",
        "available": any(d.get("available") for d in dims.values()),
        "complete": all(d.get("available") for d in dims.values()),
        "dimensions": dims,
        "missing": missing,
        "decision_entry": "playbook",
        "is_decision": False,
        "no_composite_score": True,
        "note": "四维并列读数，无综合总分，不产生动作；唯一动作入口是 playbook。",
        "reference_only": {
            "structure": ({**structure_ref, "reference_only": True}
                          if isinstance(structure_ref, dict) else None),
            "legacy_breadth_label": ({**legacy_ref, "reference_only": True}
                                     if isinstance(legacy_ref, dict) else None),
            "oversold_rebound": oversold_ref,
        },
    }


__all__ = ["MARKET_READ_VERSION", "RULE_STRUCTURE_LABEL", "build_market_read"]
