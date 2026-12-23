"""时段结论（Slot Conclusion）：把「现在做什么 / 不做什么」从规则清单变成当下结论，并按时间段存档。

用户原话：
    「目前项目各个时间段的现在做什么不做什么还是太规则化了，可以结合当下市场情况和
      判断进一步结论化提示，而且要存档，过后回到这个时间段可以看到当时的结论」

原有 ``action.windows[].do/avoid`` 是**通用规则清单**（"高开 ≥50% → 开首笔 …"），
不回答「此刻这个市场该干什么」。本模块做两件事：

1. **结论化**：取同一份 ``action``（playbook / plans / holdings / allocations）+
   ``bootstrap`` 的 market（结构 / 情绪 / 宽度 / 量能 / 大小盘）+ 判断门控，
   合成一句结论：``verdict``（只做确认 / 小仓试错 / 不开新仓 …）+ ``headline`` +
   ``do``（现在做）+ ``avoid``（现在不做）+ ``basis``（依据，全部可追溯到字段）。
2. **存档并冻结**：按 6 个时段（与 ``watch_archive`` 同一套 id）存
   ``<date>.json``；时段切换或过期时冻结，**冻结后不再改写**。
   ``day(date)`` → ``slots[slot].conclusion`` 就是当时那份结论。

边界 / 不做什么：
- 只读派生 + 只追加记录：不参与评分 / 徽章 / 风控 / 纸面账户 / 下单；
- 不改任何阈值，不新增规则引擎判断：结论是把**已有的** playbook、门控、状态、
  宽度 / 量能事实翻译成人话（措辞由 ``_headline`` / ``_actions`` / ``_basis`` 决定）；
- 没数据就说没数据：``playbook`` 缺失时给「数据不足」结论，不编造；
- 没跑过的时段是 ``unobserved``（不是「当时结论是空仓」）。
"""

from __future__ import annotations

import copy
import json
import math
import os
import threading
from datetime import datetime
from pathlib import Path
from typing import Any

from kagent.live.watch_archive import SLOT_IDS, SLOTS, slot_of

_LOCK = threading.RLock()

_BY_ID: dict[str, dict] = {s["id"]: s for s in SLOTS}

_SENT_CN = {
    "ice": "冰点",
    "warmup": "预热",
    "hot": "高潮",
    "overheat": "过热",
    "cooling": "退潮",
}

_SIZE_CN = {
    "SMALL_HOT": "小盘强",
    "LARGE_HOT": "大盘强",
    "BALANCED": "大小盘均衡",
    "UNKNOWN": "风格未知",
}

#: playbook.action → 结论语气（前端配色 / 排序用，不是新判定）
_TONE = {
    "OPEN": "attack",
    "SMALL": "probe",
    "CONFIRM_ONLY": "confirm",
    "HOLD_ONLY": "hold",
    "NO_TRADE": "none",
}

_ACTION_FALLBACK = {
    "OPEN": "开仓",
    "SMALL": "小仓试错",
    "CONFIRM_ONLY": "只做确认",
    "HOLD_ONLY": "只处理持仓",
    "NO_TRADE": "不开新仓",
}

_REV_MAX = 40            # 单时段结论修订历史上限（只留 verdict/headline 摘要）
_NUMBER_KEEP = 40


# ------------------------------------------------------------------ 小工具


def _num(v: Any) -> float | None:
    """安全 float；None / 非数字 / NaN → None（不把缺失当 0）。"""
    try:
        if v is None or isinstance(v, bool):
            return None
        x = float(v)
        if not math.isfinite(x):
            return None
        return x
    except (TypeError, ValueError):
        return None


def _dict(v: Any) -> dict:
    return v if isinstance(v, dict) else {}


def _list(v: Any) -> list:
    return v if isinstance(v, list) else []


def _iso(now: datetime | None = None) -> str:
    return (now or datetime.now()).isoformat(timespec="seconds")


def _today() -> str:
    return datetime.now().strftime("%Y-%m-%d")


def _fmt_pct(x: float | None, digits: int = 0) -> str:
    return "—" if x is None else f"{x * 100:.{digits}f}%"


def _fmt_num(x: float | None, digits: int = 2) -> str:
    return "—" if x is None else f"{x:.{digits}f}"


def _dedupe(items: list[str]) -> list[str]:
    out: list[str] = []
    for x in items:
        s = str(x or "").strip()
        if s and s not in out:
            out.append(s)
    return out


# ------------------------------------------------------------------ 结论文本


def _market_tone(market: dict, slot: str | None = None) -> tuple[str, str]:
    """返回 (market_brief, structure_type)。只读事实，不判新结论。"""
    structure = market.get("structure") or {}
    if isinstance(structure, str):
        structure = {"type": structure}
    stype = str(structure.get("type") or "").strip()
    sent = _dict(market.get("sentiment"))
    sent_cn = _SENT_CN.get(str(sent.get("phase") or ""), "")
    liq = _dict(market.get("liquidity"))
    same_time = _num(liq.get("ratio_same_time") or liq.get("same_time_ratio"))
    ratio = same_time if same_time is not None else _num(liq.get("ratio"))
    parts = [x for x in (stype, sent_cn) if x]
    # 只有同时点量能比（或收盘后的全天量能）才能用“缩量/放量”；
    # 盘中拿“累计/前5日全天均”叫缩量会把 0.17x 的算术必然当结论。
    if ratio is not None and (same_time is not None or slot == "close"):
        if ratio < 0.85:
            parts.append(f"缩量 {ratio:.2f}x")
        elif ratio >= 1.15:
            parts.append(f"放量 {ratio:.2f}x")
        else:
            parts.append(f"量能 {ratio:.2f}x")
    elif ratio is not None:
        parts.append(f"量能累计/全天均 {ratio:.2f}x")
    return " · ".join(parts), stype


def _headline(pb: dict, market_brief: str, *, tradable_n: int,
              allocation_n: int) -> str:
    """一句话结论。措辞只依赖 playbook / 市场事实，不自己造判定。"""
    action = str(pb.get("action") or "")
    mt = _num(pb.get("max_total")) or 0.0
    np = _dict(pb.get("new_positions"))
    count = int(_num(np.get("count")) or 0)
    single = _num(np.get("single_pct"))
    prefix = f"{market_brief} → " if market_brief else ""

    if not pb:
        return "数据不足：此刻还没有剧本（playbook）与行动计划，先看快照，不急着下单"

    if action == "OPEN":
        tail = f"总仓 ≤{mt:.0%}，最多 {count} 只" + (
            f"，单票 ≤{single:.1%}" if single else "")
        return f"{prefix}可开仓：{tail}"
    if action == "SMALL":
        tail = f"总仓 ≤{mt:.0%}，最多 {count} 只" + (
            f"，单票 ≤{single:.1%}" if single else "")
        return f"{prefix}小仓试错：{tail}"
    if action == "CONFIRM_ONLY":
        if tradable_n > 0:
            tail = f"总仓 ≤{mt:.0%}，最多 {count} 只" + (
                f"（≤{single:.1%}/只）" if single else "")
            if allocation_n > 0:
                return f"{prefix}只做确认：{tail}，不到买点不动手"
            return f"{prefix}只做确认：{tail}，等确认信号"
        return f"{prefix}只做确认：计划标的此刻都买不到 → 不追，等回踩 / 等新主线"
    if action == "HOLD_ONLY":
        return f"{prefix}不开新仓，只处理持仓"
    if action == "NO_TRADE":
        return f"{prefix}不开新仓，空仓等待"
    return f"{prefix}结论待生成（未知动作：{action or '无'}）"


def _holdings_lines(holdings: list[dict]) -> list[str]:
    """持仓：结论化的卖出侧动作（来自 action.holdings 的 action / reason）。"""
    if not holdings:
        return ["当前空仓：没有要卖的持仓，也不为做 T 而交易"]
    stop_h = [h for h in holdings if "止损" in str(h.get("action") or "")]
    reduce_h = [h for h in holdings
                if "减" in str(h.get("action") or "")
                and "止损" not in str(h.get("action") or "")]
    out: list[str] = []
    if stop_h:
        bits = []
        for h in stop_h[:3]:
            bits.append(f"{h.get('name') or h.get('code')}"
                        f"（{h.get('action')}：{h.get('reason') or ''}）")
        out.append("持仓先处理：" + "；".join(bits))
    if reduce_h:
        bits = []
        for h in reduce_h[:3]:
            bits.append(f"{h.get('name') or h.get('code')}"
                        f"（{h.get('action')}：{h.get('reason') or ''}）")
        out.append("仍在场的减半观察：" + "；".join(bits))
    rest = [h for h in holdings if h not in stop_h and h not in reduce_h]
    if rest:
        bits = []
        for h in rest[:3]:
            stop = _num(h.get("stop"))
            bits.append(f"{h.get('name') or h.get('code')} 止损 {stop:g}"
                        if stop is not None else f"{h.get('name') or h.get('code')}")
        out.append(f"其余持仓按位管理：{'；'.join(bits)}")
    return out


def _allocation_line(p: dict, a: dict) -> str:
    name = str(a.get("name") or p.get("name") or a.get("code") or p.get("code") or "")
    entry = _dict(p.get("entry"))
    zone = entry.get("zone") if isinstance(entry.get("zone"), (list, tuple)) else []
    stop = _num(_dict(p.get("stop")).get("price"))
    weight = _num(a.get("weight"))
    bits: list[str] = []
    if len(zone) == 2 and _num(zone[0]) is not None and _num(zone[1]) is not None:
        bits.append(f"{_num(zone[0]):g}–{_num(zone[1]):g} 才买")
    if stop is not None:
        bits.append(f"止损 {stop:g}")
    if weight is not None:
        bits.append(f"仓位 ≤{weight * 100:.1f}%")
    return f"首笔只给 {name}：" + "，".join(bits)


def _new_position_lines(pb: dict, plans: list[dict], allocations: list[dict],
                        *, can_open: bool, tradable_n: int) -> list[str]:
    """新仓侧结论。"""
    action = str(pb.get("action") or "")
    np = _dict(pb.get("new_positions"))
    count = int(_num(np.get("count")) or 0)
    single = _num(np.get("single_pct"))
    by_code = {str(p.get("code") or ""): p for p in plans}
    out: list[str] = []

    if can_open and allocations:
        for a in allocations[:2]:
            p = by_code.get(str(a.get("code") or "")) or {}
            out.append(_allocation_line(p, a))
        if count > len(allocations):
            out.append(f"最多 {count} 只：余下名额不摊给后排，不到买点就不做")
        if action == "CONFIRM_ONLY":
            out.append("先确认再动手：只在买点区间内、确认信号成立后做首笔；不提前挂单")
        return out

    if can_open and tradable_n > 0:
        # 理论上有可买 plan 但没 allocations（例如 playbook 被外部裁剪）→ 保守提示等确认
        out.append(f"有 {tradable_n} 只可买计划，但剧本未分配权重 → 先确认，不抢首笔"
                   + (f"（单票 ≤{single:.1%}）" if single else ""))
        return out

    if action == "CONFIRM_ONLY":
        out.append("只做确认：计划标的此刻都买不到 → 不追一字，等开板回踩或缺位后的新主线")
        return out

    if action in ("HOLD_ONLY", "NO_TRADE") or pb and not can_open:
        gate_reason = str(_dict(pb.get("gate")).get("reason") or "")
        out.append("不挂新单：剧本不允许开新仓"
                   + (f"（{gate_reason}）" if gate_reason else "")
                   + " → 只观察、只处理持仓")
        return out

    if not pb:
        out.append("先等 /api/v2/action 给出剧本与计划，再决定今天做不做")
        return out

    out.append("等确认信号再谈首笔：没有明确买点就不开仓")
    return out


def _slot_line(slot: str | None, market: dict, pb: dict, holdings: list[dict]) -> str | None:
    """该时间段专属的「此刻该做什么」。只用当时能观测到的字段。"""
    if slot == "premarket":
        return "盘前：这份结论先当预案，09:15 竞价验证前不提前挂单"
    if slot == "auction":
        breadth = _dict(market.get("breadth"))
        ratio = _num(breadth.get("open_ratio"))
        if ratio is None:
            return "竞价：只认竞价验证结果，未验证前不动首笔"
        if ratio >= 0.5:
            return f"竞价：全市场高开 {ratio:.0%}（过半）→ 仍按剧本确认，不因高开抢跑"
        return f"竞价：全市场高开 {ratio:.0%}（不足一半）→ 首笔条件不成立，等开盘 30 分钟"
    if slot == "open30":
        breadth = _dict(market.get("breadth"))
        fr = _num(breadth.get("fail_rate"))
        if fr is None:
            return "开盘 30 分钟：先看炸板率与主线是否延续，再决定加不加"
        if fr > 0.25:
            if not holdings:
                # 空仓没有“先减仓”可言；否则用户会在“当前空仓”同屏读到
                # “停止加仓，先减仓”，这是实际线上发生的自相矛盾。
                return f"开盘 30 分钟：炸板率 {fr:.0%} 已超 25% → 当前空仓：停止开新仓，空仓等待"
            return f"开盘 30 分钟：炸板率 {fr:.0%} 已超 25% → 停止加仓，先减仓"
        if fr > 0.20:
            return f"开盘 30 分钟：炸板率 {fr:.0%} 偏高 → 不加仓，只按计划确认"
        return f"开盘 30 分钟：炸板率 {fr:.0%} 可控 → 只按计划确认买点，不追高"
    if slot == "intraday":
        sb = _dict(market.get("size_bias"))
        spread = _num(sb.get("spread"))
        state = _SIZE_CN.get(str(sb.get("state") or ""), "")
        liq = _dict(market.get("liquidity"))
        ratio = _num(liq.get("ratio"))
        bits = []
        if spread is not None:
            bits.append(f"中证1000−上证50 {spread:+.2f}pct" + (f"（{state}）" if state else ""))
        if ratio is not None:
            bits.append(f"量能 {ratio:.2f}x")
        if bits:
            return "盘中：" + " · ".join(bits) + " → 不押风格切换，只按结论做"
        return "盘中：盯风格切换与诱多诱空，不押单一方向"
    if slot == "t_window":
        return "尾盘：不留新仓过夜，未了结的 T 仓 14:57 前必须平掉"
    if slot == "close":
        return "收盘：现在不能下单——上面是给下一交易日的计划，不是「现在还能买」"
    return None


def _avoid_lines(pb: dict, market: dict, holdings: list[dict], blocked: list[dict],
                 *, slot: str | None, can_open: bool) -> list[str]:
    out: list[str] = []
    mt = _num(pb.get("max_total"))
    np = _dict(pb.get("new_positions"))
    single = _num(np.get("single_pct"))
    if mt is not None and mt < 1:
        cap = f"总仓不超过 {mt:.0%}"
        if single is not None and single > 0:
            cap += f"、单票不超过 {single:.1%}"
        out.append(cap)

    names = [str(b.get("name") or b.get("code") or "") for b in blocked if isinstance(b, dict)]
    names = [n for n in names if n]
    if names:
        out.append("不接封死涨停：" + "、".join(names[:3]) + "（高开/一字也不追，等开板回踩）")

    gate = _dict(pb.get("gate"))
    verdict = str(gate.get("verdict") or "")
    if verdict == "HOLD_ONLY" or (pb and not can_open and mt is not None and mt <= 0):
        out.append("不开新仓" + (f"（门控：{gate.get('label')}）" if gate.get("label") else ""))
    elif verdict == "CONFIRM_ONLY" and can_open:
        out.append("不在确认前先手开仓（门控：只做确认）")

    sent = _dict(market.get("sentiment"))
    phase = str(sent.get("phase") or "")
    if phase in ("cooling", "ice"):
        out.append(f"不追高、不打板、不补仓（情绪{_SENT_CN.get(phase, phase)}）")

    if not holdings and slot in ("intraday", "t_window"):
        out.append("不做 T：没有持仓")

    if slot == "premarket":
        out.append("竞价前不提前挂单")
    elif slot == "auction":
        out.append("不追高开（溢价被吃线）")
    elif slot == "t_window":
        out.append("不在尾盘 5 分钟新开仓")
    elif slot == "close":
        out.append("不因今天赚或亏就临时改明天的计划")

    out.append("不到买点不动手，不把计划买点当必然成交")
    return out


def _basis(market: dict, pb: dict, plans: list[dict], holdings: list[dict],
           blocked: list[dict], allocations: list[dict],
           slot: str | None = None) -> list[dict]:
    """依据（k = 维度 / v = 读数 / note = 说明）。全部来自入参，不新算判断。"""
    out: list[dict] = []

    def add(k: str, v: str, note: str = "") -> None:
        if not v:
            return
        row = {"k": k, "v": v}
        if note:
            row["note"] = note
        out.append(row)

    structure = _dict(market.get("structure"))
    stype = str(structure.get("type") or "").strip()
    if stype:
        reasons = _list(structure.get("reasons"))
        add("结构参考", stype, str(reasons[0]) if reasons else "")

    sent = _dict(market.get("sentiment"))
    if sent.get("available"):
        phase = str(sent.get("phase") or "")
        cn = _SENT_CN.get(phase, phase)
        stage_level = _num(sent.get("stage_level"))
        metrics = _dict(sent.get("metrics"))
        mbits = []
        promo = _num(metrics.get("promotion_rate"))
        loss = _num(metrics.get("loss_effect"))
        if promo is not None:
            mbits.append(f"晋级率 {promo:.1f}%")
        if loss is not None:
            mbits.append(f"亏损效应 {loss:+.2f}")
        add("情绪", (f"{cn} · 阶段序码 {stage_level:.0f}"
                     if stage_level is not None else cn),
            " · ".join(mbits))

    liq = _dict(market.get("liquidity"))
    same_time = _num(liq.get("ratio_same_time") or liq.get("same_time_ratio"))
    ratio = same_time if same_time is not None else _num(liq.get("ratio"))
    amount = _num(liq.get("amount_yi"))
    if ratio is not None:
        if same_time is not None or slot == "close":
            state = "缩量" if ratio < 0.85 else ("放量" if ratio >= 1.15 else "平量")
            note = state + (f" · 成交 {amount:,.0f} 亿" if amount is not None else "")
        else:
            note = ("累计/前5日全天均，非同时点，仅收盘可比"
                    + (f" · 成交 {amount:,.0f} 亿" if amount is not None else ""))
        add("量能", f"{ratio:.2f}x", note)

    breadth = _dict(market.get("breadth"))
    up_ratio = _num(breadth.get("up_ratio"))
    lu = _num(breadth.get("limit_up"))
    ld = _num(breadth.get("limit_down"))
    fr = _num(breadth.get("fail_rate"))
    if up_ratio is not None or lu is not None:
        v = "上涨 " + _fmt_pct(up_ratio)
        if lu is not None or ld is not None:
            v += f" · 涨停 {int(lu or 0)} / 跌停 {int(ld or 0)}"
        note = f"炸板率 {_fmt_pct(fr)}" if fr is not None else ""
        add("宽度", v, note)

    regime = _dict(pb.get("regime"))
    if regime.get("label"):
        conf = _num(regime.get("confidence"))
        add("状态", str(regime["label"]),
            f"置信度 {conf:.2f}" if conf is not None else "")

    gate = _dict(pb.get("gate"))
    if gate.get("label"):
        add("门控", str(gate["label"]), str(gate.get("reason") or ""))

    mt = _num(pb.get("max_total"))
    if mt is not None:
        np = _dict(pb.get("new_positions"))
        count = int(_num(np.get("count")) or 0)
        single = _num(np.get("single_pct"))
        v = f"总仓 ≤{mt:.0%} · 最多 {count} 只"
        bits = []
        rb = _num(regime.get("max_total"))
        gf = _num(gate.get("factor"))
        if rb is not None and gf is not None:
            bits.append(f"状态预算 {rb:.0%} × 门控系数 {gf:.2f}")
        if single is not None and single > 0:
            bits.append(f"单票 ≤{single:.1%}")
        add("仓位", v, " · ".join(bits))

    if plans:
        tradable_n = sum(1 for p in plans if (p.get("actionability") or {}).get("tradable")
                         and not (p.get("actionability") or {}).get("entry_unreachable"))
        v = f"计划 {len(plans)} 只 · 可买 {tradable_n} 只"
        bits = []
        if blocked:
            bits.append("买不到：" + "、".join(
                str(b.get("name") or b.get("code") or "") for b in blocked[:3]))
        if allocations:
            w = sum(_num(a.get("weight")) or 0.0 for a in allocations)
            bits.append(f"已分配 {len(allocations)} 只 · 合计 {w * 100:.1f}%")
        add("计划", v, "；".join(bits))

    if holdings:
        stops = sum(1 for h in holdings if "止损" in str(h.get("action") or ""))
        add("持仓", f"{len(holdings)} 笔",
            f"{stops} 笔触发止损条件" if stops else "全部未触发止损")

    return out


def _numbers(market: dict, pb: dict, plans: list[dict], holdings: list[dict],
             allocations: list[dict]) -> dict:
    """可复核的原始读数（给测试 / 审计，不用于展示文案）。"""
    out: dict[str, Any] = {}
    st = _dict(market.get("structure")).get("type")
    if st:
        out["structure"] = st
    sent = _dict(market.get("sentiment"))
    if sent.get("phase"):
        out["sentiment_phase"] = sent.get("phase")
    if _num(sent.get("stage_level")) is not None:
        out["sentiment_stage_level"] = _num(sent.get("stage_level"))
    b = _dict(market.get("breadth"))
    for k in ("up", "down", "up_ratio", "limit_up", "limit_down", "fail_rate",
              "promotion_rate", "loss_effect", "touched_limit"):
        v = _num(b.get(k))
        if v is not None:
            out[k] = v
    liq = _dict(market.get("liquidity"))
    for k in ("ratio", "amount_yi"):
        v = _num(liq.get(k))
        if v is not None:
            out[f"liquidity_{k}"] = v
    regime = _dict(pb.get("regime"))
    if regime.get("state"):
        out["regime"] = regime.get("state")
    gate = _dict(pb.get("gate"))
    if gate.get("verdict"):
        out["gate"] = gate.get("verdict")
    if _num(gate.get("factor")) is not None:
        out["gate_factor"] = _num(gate.get("factor"))
    if pb.get("action"):
        out["action"] = pb.get("action")
    for k in ("max_total",):
        v = _num(pb.get(k))
        if v is not None:
            out[k] = v
    np = _dict(pb.get("new_positions"))
    for k in ("count", "single_pct"):
        v = _num(np.get(k))
        if v is not None:
            out["max_new" if k == "count" else "single_pct"] = v
    out["n_plans"] = len(plans)
    out["n_tradable"] = sum(
        1 for p in plans
        if (p.get("actionability") or {}).get("tradable")
        and not (p.get("actionability") or {}).get("entry_unreachable"))
    out["n_blocked"] = len(_list(pb.get("blocked")))
    out["n_holdings"] = len(holdings)
    out["n_allocations"] = len(allocations)
    if allocations:
        out["allocated_weight"] = round(
            sum(_num(a.get("weight")) or 0.0 for a in allocations), 4)
    return out


# ------------------------------------------------------------------ 结论构造入口


def build(payload: dict | None, bootstrap: dict | None = None, *,
          slot: str | None = None, now: datetime | None = None) -> dict:
    """从 action payload + bootstrap 合成**当前时段结论**（纯函数，不写盘）。

    :param payload: ``/api/v2/action`` 的同形 dict（playbook / plans / holdings / windows …）
    :param bootstrap: ``/api/v2/bootstrap`` 的同形 dict（market / focus …）
    :param slot: 6 个时段 id 之一；缺省取 ``slot_of(now)``
    :param now: 注入时间（测试）
    """
    payload = payload if isinstance(payload, dict) else {}
    bootstrap = bootstrap if isinstance(bootstrap, dict) else {}
    now = now or datetime.now()
    slot = slot or slot_of(now)
    meta = _BY_ID.get(str(slot or ""), {})
    date = str(payload.get("as_of") or bootstrap.get("as_of") or _today())

    market = _dict(bootstrap.get("market")) or _dict(payload.get("market"))
    pb = _dict(payload.get("playbook"))
    plans = [p for p in _list(payload.get("plans")) if isinstance(p, dict)]
    holdings = [h for h in _list(payload.get("holdings")) if isinstance(h, dict)]
    allocations = [a for a in _list(pb.get("allocations")) if isinstance(a, dict)]
    blocked = [b for b in _list(pb.get("blocked")) if isinstance(b, dict)]

    max_total = _num(pb.get("max_total")) or 0.0
    action = str(pb.get("action") or "")
    tradable_n = sum(
        1 for p in plans
        if (p.get("actionability") or {}).get("tradable")
        and not (p.get("actionability") or {}).get("entry_unreachable"))
    can_open = bool(pb.get("can_open_new")) and max_total > 0 and action in (
        "OPEN", "SMALL", "CONFIRM_ONLY")

    market_brief, _stype = _market_tone(market, slot=slot)
    headline = _headline(pb, market_brief, tradable_n=tradable_n,
                         allocation_n=len(allocations))
    verdict = str(pb.get("action_label") or _ACTION_FALLBACK.get(action) or "数据不足")
    tone = _TONE.get(action, "unknown")

    do: list[str] = []
    do.extend(_holdings_lines(holdings))
    do.extend(_new_position_lines(pb, plans, allocations,
                                  can_open=can_open, tradable_n=tradable_n))
    line = _slot_line(slot, market, pb, holdings)
    if line:
        do.append(line)
    focus = _dict(bootstrap.get("focus"))
    fitems = [f for f in _list(focus.get("items")) if isinstance(f, dict)]
    if fitems:
        names = "、".join(str(f.get("name") or f.get("code") or "") for f in fitems[:3])
        do.append(f"盯聚焦 {len(fitems)} 只：{names} 等（加速 / 题材线引领，只是观察优先级）")

    avoid = _avoid_lines(pb, market, holdings, blocked, slot=slot, can_open=can_open)
    basis = _basis(market, pb, plans, holdings, blocked, allocations, slot=slot)
    if not pb:
        basis = basis or [{"k": "数据", "v": "缺 playbook", "note": "等 action() 就绪后再看"}]

    trading = payload.get("trading")
    if trading is False:
        nxt = str(payload.get("next_trading_day") or "")
        scope = f"下一交易日（{nxt}）执行" if nxt else "下一交易日执行"
    elif trading is True:
        scope = "此刻（盘中）可执行"
    else:
        scope = "以实际时段为准"

    return {
        "version": 1,
        "slot": str(slot or ""),
        "slot_label": str(meta.get("label") or ""),
        "time": str(meta.get("time") or ""),
        "date": date,
        "at": _iso(now),
        "scope": scope,
        "trading": trading,
        "verdict": verdict,
        "tone": tone,
        "headline": headline,
        "do": _dedupe(do),
        "avoid": _dedupe(avoid),
        "basis": basis,
        "numbers": _numbers(market, pb, plans, holdings, allocations),
        "note": "只读派生：把已有的 playbook / 门控 / 市场事实写成当下结论，不改任何判定。",
    }


# ------------------------------------------------------------------ 存档路径


def _dir() -> Path:
    env = os.environ.get("KAGENT_SLOT_CONCLUSION_DIR")
    if env:
        return Path(env)
    from kagent.paths import data_root

    return data_root() / "memory" / "slot_conclusion"


def _path(date: str) -> Path:
    return _dir() / f"{date}.json"


def _slot_end_dt(date: str, slot_id: str) -> datetime | None:
    meta = _BY_ID.get(slot_id)
    if not meta:
        return None
    try:
        y, m, d = (int(x) for x in str(date).split("-"))
        return datetime(y, m, d, meta["end"] // 60, meta["end"] % 60)
    except (ValueError, TypeError):
        return None


# ------------------------------------------------------------------ 文档读写


def _new_doc(date: str, now: datetime) -> dict:
    return {
        "date": date,
        "created_at": _iso(now),
        "updated_at": _iso(now),
        "current_slot": None,
        "last_slot": None,
        "slots": {},
        "observations": 0,
    }


def _read_doc(date: str) -> dict | None:
    p = _path(date)
    if not p.exists():
        return None
    try:
        doc = json.loads(p.read_text(encoding="utf-8"))
        if isinstance(doc, dict) and isinstance(doc.get("slots"), dict):
            return doc
    except (OSError, json.JSONDecodeError):
        return None
    return None


def _save_doc(doc: dict) -> None:
    d = _dir()
    d.mkdir(parents=True, exist_ok=True)
    p = _path(str(doc.get("date") or ""))
    tmp = p.with_suffix(".tmp")
    tmp.write_text(json.dumps(doc, ensure_ascii=False), encoding="utf-8")
    tmp.replace(p)


def _summary(doc: dict) -> dict:
    slots = doc.get("slots") or {}
    return {
        "n_slots_observed": sum(1 for r in slots.values()
                                if r.get("state") in ("live", "frozen")),
        "n_slots_frozen": sum(1 for r in slots.values() if r.get("state") == "frozen"),
        "n_slots_live": sum(1 for r in slots.values() if r.get("state") == "live"),
        "by_slot": {sid: (rec.get("conclusion") or {}).get("verdict")
                    for sid, rec in slots.items()},
    }


def _freeze_slot(doc: dict, slot_id: str, *, now: datetime, reason: str) -> bool:
    rec = (doc.get("slots") or {}).get(slot_id)
    if not rec or rec.get("state") == "frozen":
        return False
    rec["state"] = "frozen"
    rec["frozen_at"] = _iso(now)
    rec["frozen_reason"] = reason
    return True


def _expire_doc(doc: dict, now: datetime | None = None) -> bool:
    """把已过期但仍 live 的时段补冻结（读时自愈）。"""
    now = now or datetime.now()
    changed = False
    for sid in list((doc.get("slots") or {}).keys()):
        rec = doc["slots"][sid]
        if rec.get("state") != "live":
            continue
        end = _slot_end_dt(str(doc.get("date") or ""), sid)
        if end is not None and now >= end and _freeze_slot(
                doc, sid, now=now, reason="slot_expired"):
            changed = True
    if changed and doc.get("current_slot"):
        cur = doc["slots"].get(doc["current_slot"])
        if cur and cur.get("state") == "frozen":
            doc["current_slot"] = None
    return changed


# ------------------------------------------------------------------ 观察 / 冻结


def observe(date: str, slot: str, conclusion: dict, *, now: datetime | None = None) -> dict:
    """记录一次时段结论：更新 live 时段；冻结过的时段**不再改写**。

    :returns: ``{"slot":..., "changed": bool, "frozen": [...], "ignored": bool}``
    """
    now = now or datetime.now()
    date = str(date or _today())
    if slot not in _BY_ID:
        return {"slot": slot, "changed": False, "frozen": [], "ignored": True,
                "note": "未知时段"}
    with _LOCK:
        doc = _read_doc(date) or _new_doc(date, now)
        frozen_now: list[str] = []
        before_live = {sid for sid, rec in (doc.get("slots") or {}).items()
                       if rec.get("state") == "live"}
        if _expire_doc(doc, now):
            frozen_now = [sid for sid in before_live
                          if (doc["slots"].get(sid) or {}).get("state") == "frozen"]

        existing = (doc.get("slots") or {}).get(slot)
        if existing and existing.get("state") == "frozen":
            # 已冻结时段不许再改；迟到的旧时段观察也不能把当前 live 时段误冻掉。
            return {"slot": slot, "changed": False, "frozen": frozen_now,
                    "ignored": True, "note": "时段已冻结，观察被忽略"}

        cur = doc.get("current_slot")
        if cur and cur != slot:
            if _freeze_slot(doc, cur, now=now, reason="slot_changed"):
                frozen_now.append(cur)
            doc["current_slot"] = None

        if existing is None:
            meta = _BY_ID[slot]
            existing = {
                "id": slot, "label": meta["label"], "time": meta["time"],
                "state": "live", "opened_at": _iso(now),
                "first_observed_at": _iso(now), "last_observed_at": _iso(now),
                "frozen_at": None, "frozen_reason": None,
                "observations": 0, "conclusion": None, "revisions": [],
            }
            doc.setdefault("slots", {})[slot] = existing

        prev = existing.get("conclusion") or {}
        new = copy.deepcopy(conclusion or {})
        changed = bool(prev) and (
            prev.get("verdict") != new.get("verdict")
            or prev.get("headline") != new.get("headline")
            or prev.get("tone") != new.get("tone"))
        revs = list(existing.get("revisions") or [])
        if not prev or changed:
            revs.append({"at": _iso(now), "verdict": new.get("verdict") or "",
                         "tone": new.get("tone") or "",
                         "headline": new.get("headline") or ""})
            existing["revisions"] = revs[-_REV_MAX:]

        existing["conclusion"] = new
        existing["state"] = "live"
        existing["last_observed_at"] = _iso(now)
        existing["observations"] = int(existing.get("observations") or 0) + 1

        doc["current_slot"] = slot
        doc["last_slot"] = slot
        doc["observations"] = int(doc.get("observations") or 0) + 1
        doc["updated_at"] = _iso(now)
        _save_doc(doc)
        return {"slot": slot, "changed": changed, "frozen": frozen_now,
                "ignored": False}


def observe_from_action(
    payload: dict | None,
    bootstrap: dict | None = None,
    *,
    date: str | None = None,
    slot: str | None = None,
    now: datetime | None = None,
) -> dict:
    """从 action payload（+ bootstrap）现算结论并观察一次。

    ``slot`` 缺省用 ``slot_of(now)``；取不到（盘后空闲 / 周末）则什么都不做。
    """
    now = now or datetime.now()
    payload = payload if isinstance(payload, dict) else {}
    slot = slot or slot_of(now)
    if not slot:
        return {"slot": None, "changed": False, "frozen": [], "ignored": True,
                "note": "当前不在任何时段内"}
    date = str(date or payload.get("as_of") or _today())
    conclusion = build(payload, bootstrap, slot=slot, now=now)
    return observe(date, slot, conclusion, now=now)


def freeze(date: str | None = None, slot: str | None = None, *,
           reason: str = "manual", now: datetime | None = None) -> dict:
    """显式冻结：``slot`` 给定 → 只冻该时段；缺省 → 冻结当日所有 live 时段。"""
    now = now or datetime.now()
    date = str(date or _today())
    with _LOCK:
        doc = _read_doc(date)
        if doc is None:
            return {"date": date, "frozen": []}
        targets = [slot] if slot else [
            sid for sid, rec in (doc.get("slots") or {}).items()
            if rec.get("state") == "live"]
        frozen = [sid for sid in targets
                  if _freeze_slot(doc, sid, now=now, reason=reason)]
        if frozen:
            if doc.get("current_slot") in frozen:
                doc["current_slot"] = None
            doc["updated_at"] = _iso(now)
            _save_doc(doc)
        return {"date": date, "frozen": frozen}


# ------------------------------------------------------------------ 读接口


def _public_doc(doc: dict) -> dict:
    out = copy.deepcopy(doc)
    slots = out.get("slots") or {}
    slot_list = [slots[sid] for sid in SLOT_IDS if sid in slots]
    out["slot_list"] = slot_list
    out["slot_status"] = [
        {"id": s["id"], "label": s["label"], "time": s["time"],
         "state": (slots.get(s["id"]) or {}).get("state") or "unobserved",
         "verdict": (slots.get(s["id"]) or {}).get("conclusion") is not None
                    and ((slots.get(s["id"]) or {}).get("conclusion") or {}).get("verdict") or None,
         "headline": ((slots.get(s["id"]) or {}).get("conclusion") or {}).get("headline") or None,
         "frozen_at": (slots.get(s["id"]) or {}).get("frozen_at"),
         "_observations": (slots.get(s["id"]) or {}).get("observations")}
        for s in SLOTS
    ]
    # 空时段（没被观察过）在 slots 里不存在 → 只有 slot_status 的 unobserved；
    # 不为「没跑过」伪造一份空结论。
    out["summary"] = _summary(doc)
    return out


def day(date: str | None = None, *, now: datetime | None = None) -> dict:
    """某日的时段结论档案（默认今天）。没有档案 → exists=False 的空结构。"""
    now = now or datetime.now()
    date = str(date or _today())
    with _LOCK:
        doc = _read_doc(date)
        if doc is None:
            return {
                "date": date, "exists": False, "slots": {}, "slot_list": [],
                "slot_status": [
                    {"id": s["id"], "label": s["label"], "time": s["time"],
                     "state": "unobserved", "verdict": None, "headline": None,
                     "frozen_at": None, "_observations": 0}
                    for s in SLOTS
                ],
                "summary": _summary({}),
            }
        if _expire_doc(doc, now):
            _save_doc(doc)
        out = _public_doc(doc)
        out["exists"] = True
        return out


def dates(limit: int = 60) -> list[str]:
    """有档案的日期（最近优先）。"""
    d = _dir()
    if not d.exists():
        return []
    out: list[str] = []
    for p in d.glob("*.json"):
        stem = p.stem
        if len(stem) == 10 and stem[4] == "-" and stem[7] == "-":
            out.append(stem)
    out.sort(reverse=True)
    return out[:limit]


def latest_date() -> str | None:
    ds = dates(limit=1)
    return ds[0] if ds else None


def reset_for_tests() -> None:
    """清空本模块所有日期档案（**仅测试调用**；生产绝不调用）。"""
    import shutil

    d = _dir()
    if d.exists():
        shutil.rmtree(d, ignore_errors=True)


__all__ = [
    "SLOTS",
    "SLOT_IDS",
    "build",
    "dates",
    "day",
    "freeze",
    "latest_date",
    "observe",
    "observe_from_action",
    "reset_for_tests",
    "slot_of",
]
