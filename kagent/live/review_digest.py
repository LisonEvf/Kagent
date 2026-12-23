"""历史复盘：复核旧数据 → 对比今日 → 提炼"延续还是变化、变在哪、能得出什么"。

## 为什么要先复核

用户要求"对历史复盘的数据也要复核，避免历史存档了错误的数据"。
这不是洁癖——复盘的全部价值都建立在"历史可信"上。实测就发现了三种不可比：

1. **字段缺失**：`structure` 恒为 null（落盘时没带上当日结构判定），
   于是"今天结构变没变"根本无法回答；
2. **口径漂移**：11-27 平均置信 0.83，12-03 之后稳定在 0.45~0.55 ——
   这是**评分口径变了**，不是市场更没方向了。直接跨期比较会得出错误结论；
3. **样本混入**：同一天同一卡有 5~13 条"盘中轨迹"（trail）和 1 条"日终快照"（eod），
   不分清就把盘中瞬时值当日终值，置信度漂移会被误读成市场变化。

所以本模块的第一步是**给每一天打一个可比性评分**，只有通过复核的日子才进入对比；
没通过的日子会在结论里明确标注"未采信"并说明原因，绝不静默混用。

## 三层输出

| 层 | 回答的问题 |
|---|---|
| ``audit`` | 这些历史数据可信吗？哪天不可信、为什么 |
| ``compare`` | 今天相对最近可信的一天，**延续**还是**变化** |
| ``changes`` | 具体变在哪（结构/宽度/量能/主线/置信度），方向如何 |
| ``insights`` | 从变化中能得出什么（可操作的结论，带依据） |
"""

from __future__ import annotations

import itertools
from dataclasses import dataclass, field
from typing import Any

# 单日样本 < 这个数视为样本不足（正常每天 5 张卡）
MIN_CARDS_PER_DAY = 3

# 置信度口径漂移的容忍带：同一天的日内漂移不应超过这个值
MAX_INTRADAY_DRIFT = 0.25

# 判定"延续/变化"的阈值
STRUCTURE_SAME = "延续"
STRUCTURE_CHANGED = "变化"


@dataclass
class DayAudit:
    """某一天历史档案的可信度。"""

    as_of: str
    cards: int = 0
    rows: int = 0
    structure: str = ""
    avg_confidence: float | None = None
    confidence_drift: float = 0.0
    issues: list[str] = field(default_factory=list)
    usable: bool = True
    source_mode: str = ""          # eod / trail / mixed

    def to_dict(self) -> dict[str, Any]:
        return {
            "as_of": self.as_of,
            "cards": self.cards,
            "rows": self.rows,
            "structure": self.structure,
            "avg_confidence": (round(self.avg_confidence, 3)
                               if self.avg_confidence is not None else None),
            "confidence_drift": round(self.confidence_drift, 3),
            "source_mode": self.source_mode,
            "issues": list(self.issues),
            "usable": self.usable,
        }


def audit_day(as_of: str, rows: list[dict]) -> DayAudit:
    """复核**单日**档案。返回可信度与问题清单。

    ``rows`` 是该日所有 judgement_history 行（含 trail 与 eod）。
    """
    a = DayAudit(as_of=as_of, rows=len(rows))
    if not rows:
        a.issues.append("该日没有任何档案")
        a.usable = False
        return a

    # ① 只采信**日终快照**（eod）算置信度：盘中轨迹是瞬时值，混进来会失真
    eod = [r for r in rows if str(r.get("mode") or "eod") == "eod"]
    trail = [r for r in rows if str(r.get("mode")) == "trail"]
    a.source_mode = "eod" if eod and not trail else ("trail" if trail and not eod else "mixed")

    base = eod or rows
    cards = {str(r.get("card_id")) for r in base if r.get("card_id")}
    a.cards = len(cards)
    if a.cards < MIN_CARDS_PER_DAY:
        a.issues.append(f"样本不足：当日只有 {a.cards} 张卡（正常 5 张）")

    # ② 结构字段
    structures = {str(r.get("structure")) for r in base if r.get("structure")}
    if len(structures) == 1:
        a.structure = next(iter(structures))
    elif len(structures) > 1:
        a.issues.append(f"当日结构记录不一致：{'/'.join(sorted(structures))}")
        a.structure = ""
    else:
        a.issues.append("结构字段缺失（无法回答「相对昨日结构变没变」）")

    # ③ 置信度均值与日内漂移
    confs = [float(r["confidence"]) for r in base
             if isinstance(r.get("confidence"), (int, float))]
    if confs:
        a.avg_confidence = sum(confs) / len(confs)
    per_card: dict[str, list[float]] = {}
    for r in rows:
        cid = r.get("card_id")
        if cid and isinstance(r.get("confidence"), (int, float)):
            per_card.setdefault(str(cid), []).append(float(r["confidence"]))
    drift = max((max(v) - min(v) for v in per_card.values() if len(v) > 1), default=0.0)
    a.confidence_drift = drift
    if drift > MAX_INTRADAY_DRIFT:
        a.issues.append(
            f"日内置信度漂移过大（{drift:.2f} > {MAX_INTRADAY_DRIFT}），"
            "该日结论不稳定，仅作参考")

    # 可用 = 数据复核无任何 issue：结构缺失/不一致、卡数不足、日内置信度漂移
    # >0.25 都让这天无法作为“历史可比值”。旧式 ``cards>=5 and structure`` 会把
    # 5 天 drift 全部 >0.25 的日子仍标 usable，再用它们算“可比值/准确率”。
    a.usable = len(a.issues) == 0
    return a


def audit(by_day: dict[str, list[dict]]) -> dict[str, Any]:
    """复核历史档案。

    ## 判定标准（已纠正）

    初版按"字段全不全"给「完全通过/降级可用」——用户指出这是错的：
    **「不可信是因为复盘总结没处理好，降级没有意义，要对比历史复盘和其之后的市场，
    才知道是复盘错了还是市场变了」**。

    所以现在 ``audit`` 只做两件事，且都服务于"能不能拿来检验"：

    1. **结构校验**：档案自身是否自洽（卡数够、结构一致）。这是为了**避免用坏数据
       去做结算**，不是给历史贴信任标签；
    2. **引挂结算结果**：每一天的真实可信度由 :mod:`review_settlement` 用
       **次日实际走势**给出——那才是"复盘对不对"的唯一证据。

    于是 ``audit.days[*].verdict`` 来自结算（hit/miss/changed/unknown），
    而不是字段检查结论。字段有问题只进 ``data_issues``，用来提醒"这次结算的证据
    可能不完整"，不再决定某天是否参与对比。
    """
    audits = {d: audit_day(d, rows) for d, rows in sorted(by_day.items())}

    # 引挂结算：每天的真实评价来自"次日实际 vs 当日复盘"
    try:
        from kagent.live import review_settlement as rs

        settled = rs.latest_settlements()
    except Exception:  # noqa: BLE001
        settled = {}

    days: list[dict] = []
    for d in sorted(audits):
        a = audits[d]
        item = a.to_dict()
        st = settled.get(d) or {}
        raw_verdict = str(st.get("verdict") or "unknown")
        raw_summary = str(st.get("summary") or "尚未结算（等次日实际走势）")
        if raw_verdict != "unknown" and not a.usable:
            # 有原始结算，但数据不通过复核 → 不能把它当 hit/miss/changed 使用。
            item["raw_verdict"] = raw_verdict
            item["raw_summary"] = raw_summary
            item["verdict"] = "insufficient"
            item["summary"] = "证据不足，不参与命中率：" + "；".join(a.issues[:2])
        else:
            item["verdict"] = raw_verdict
            item["summary"] = raw_summary
        item["data_issues"] = list(a.issues)     # 只作数据完好度提示
        item["next_day"] = str(st.get("next_day") or "")
        days.append(item)

    # 口径漂移：连续两天均值跳变 ≥阈值 → 提醒"评分尺子可能换了"。
    # 注意它不再排除日子——是否可信由结算说话。
    averages = [(d, audits[d].avg_confidence) for d in sorted(audits)
                if audits[d].avg_confidence is not None]
    breaks: list[dict] = []
    for (d1, v1), (d2, v2) in itertools.pairwise(averages):
        if abs(v2 - v1) >= MAX_INTRADAY_DRIFT:
            breaks.append({
                "from": d1, "to": d2,
                "from_avg": round(v1, 3), "to_avg": round(v2, 3),
                "note": "置信度均值断层，疑似评分口径变化（仅供排查，不排除该日）",
            })

    usable_days = [d["as_of"] for d in days if d["usable"]]
    unusable_days = [d["as_of"] for d in days if not d["usable"]]
    settled_days = [d for d in days if d["verdict"] in ("hit", "partly", "miss", "changed")]
    hit_days = [d["as_of"] for d in days if d["verdict"] == "hit"]
    miss_days = [d["as_of"] for d in days if d["verdict"] == "miss"]
    partly_days = [d["as_of"] for d in days if d["verdict"] == "partly"]
    changed_days = [d["as_of"] for d in days if d["verdict"] == "changed"]
    pending = [d["as_of"] for d in days if d["verdict"] == "unknown"]
    insufficient_days = [d["as_of"] for d in days if d["verdict"] == "insufficient"]
    raw_verdict_counts: dict[str, int] = {}
    for d in days:
        rv = str(d.get("raw_verdict") or d["verdict"])
        raw_verdict_counts[rv] = raw_verdict_counts.get(rv, 0) + 1
    _raw_txt = " / ".join(
        f"{label} {raw_verdict_counts.get(key, 0)}"
        for key, label in (("hit", "成立"), ("partly", "部分偏差"),
                           ("miss", "错"), ("changed", "换挡"), ("unknown", "待结算"))
        if raw_verdict_counts.get(key, 0)
    )

    return {
        "days": days,
        "all_days": sorted(d["as_of"] for d in days),
        # 只有通过复核的日子才能进入“可比基线”；旧实现把 17 天全列进来。
        "comparable_days": sorted(usable_days),
        "usable_days": sorted(usable_days),
        "unusable_days": sorted(unusable_days),
        "settled_days": settled_days,
        "hit_days": hit_days,
        "miss_days": miss_days,
        "partly_days": partly_days,
        "changed_days": changed_days,
        "pending_days": pending,
        "insufficient_days": insufficient_days,
        "raw_verdict_counts": raw_verdict_counts,
        "regime_breaks": breaks,
        "summary": (
            f"{len(days)} 个交易日有复盘档案；"
            f"通过数据复核、可参与对比 {len(usable_days)} 天；"
            f"已用次日实际走势结算 {len(settled_days)} 天"
            f"（复盘成立 {len(hit_days)} / 部分偏差 {len(partly_days)}"
            f" / 复盘错 {len(miss_days)} / 市场变了 {len(changed_days)}）"
            + (f"；证据不足、不进分母 {len(insufficient_days)} 天"
               f"（原始结算：{_raw_txt}，仅审计）" if insufficient_days else "")
            + (f"；{len(pending)} 天待结算" if pending else "")
        ),
    }


# ---------------------------------------------------------------- 今日 vs 历史


def _pct(v: Any) -> float | None:
    try:
        f = float(v)
    except (TypeError, ValueError):
        return None
    return f


def compare(today: dict, history: list[dict]) -> dict[str, Any]:
    """把今日快照与历史日序列对比，判定**延续还是变化**并定位变化点。

    :param today: 今日摘要 ``{as_of, structure, limit_up, up_ratio, amount_yi,
                  regime, main_lines, avg_confidence}``
    :param history: 历史日摘要列表（按日期升序），每项同上
    """
    if not history:
        return {
            "verdict": "无历史可比",
            "changes": [],
            "insights": ["还没有通过复核的历史档案，先积累几天再来看对比。"],
            "baseline": None,
        }

    base = history[-1]
    changes: list[dict] = []

    # ① 结构
    s_now = str(today.get("structure") or "")
    s_prev = str(base.get("structure") or "")
    if s_now and s_prev:
        same = s_now == s_prev
        changes.append({
            "dim": "structure", "label": "市场结构",
            "prev": s_prev, "now": s_now,
            "changed": not same,
            "note": "结构未变，延续" if same else f"{s_prev} → {s_now}",
        })
    elif s_now and not s_prev:
        # 历史那天没存结构（实测的普遍情况）。**不能假装没这回事**，
        # 要明确告诉用户"这一维比不了"，而不是静默跳过让结论看起来完整。
        changes.append({
            "dim": "structure", "label": "市场结构",
            "prev": "", "now": s_now,
            "changed": False,
            "incomparable": True,
            "note": f"历史 {base.get('as_of')} 未记录结构，此项无法对比（今日为 {s_now}）",
        })

    # ①b W4 四维读数：有历史才并排；unknown / 缺字段是「不可比」，不是「变了」。
    _mr_now = (today.get("market_read") or {}).get("dimensions") or {}
    _mr_prev = (base.get("market_read") or {}).get("dimensions") or {}
    for _key, _label in (("breadth", "宽度"), ("sentiment", "情绪阶段"),
                         ("liquidity", "量能"), ("mainline_style", "主线/风格")):
        _n = _mr_now.get(_key) or {}
        _p = _mr_prev.get(_key) or {}
        _ns, _ps = str(_n.get("state") or ""), str(_p.get("state") or "")
        if not _ns and not _ps:
            continue
        if not _ns or not _ps or "unknown" in (_ns, _ps):
            changes.append({
                "dim": f"market_read.{_key}", "label": f"四维·{_label}",
                "prev": _ps, "now": _ns, "changed": False, "incomparable": True,
                "note": "一方为 unknown 或缺字段，四维状态不作变化判断",
            })
        else:
            _same = _ns == _ps
            changes.append({
                "dim": f"market_read.{_key}", "label": f"四维·{_label}",
                "prev": _ps, "now": _ns, "changed": not _same,
                "note": ("四维状态未变" if _same
                         else f"{_p.get('label') or _ps} → {_n.get('label') or _ns}"),
            })

    # ② 宽度（涨停家数 / 上涨占比）
    for key, label, unit in (("limit_up", "涨停家数", ""),
                             ("up_ratio", "上涨占比", "%")):
        a, b_ = _pct(base.get(key)), _pct(today.get(key))
        if a is None or b_ is None:
            continue
        if key == "up_ratio":
            a, b_ = a * 100, b_ * 100
        delta = b_ - a
        # 涨停家数变化 ≥20% 或 ≥10 家才算"变化"；上涨占比变化 ≥5pct 才算
        thresh = (max(10.0, a * 0.2) if key == "limit_up" else 5.0)
        changes.append({
            "dim": key, "label": label,
            "prev": round(a, 1), "now": round(b_, 1), "unit": unit,
            "delta": round(delta, 1),
            "changed": abs(delta) >= thresh,
            "note": ("基本延续" if abs(delta) < thresh
                     else f"{'放大' if delta > 0 else '收缩'} {abs(delta):.1f}{unit}"),
        })

    # ③ 量能
    a, b_ = _pct(base.get("amount_yi")), _pct(today.get("amount_yi"))
    if a and b_:
        delta = (b_ / a - 1) * 100
        changes.append({
            "dim": "amount", "label": "两市成交",
            "prev": round(a, 0), "now": round(b_, 0), "unit": "亿",
            "delta": round(delta, 1),
            "changed": abs(delta) >= 15,
            "note": ("量能持平" if abs(delta) < 15
                     else f"{'放量' if delta > 0 else '缩量'} {abs(delta):.0f}%"),
        })

    # ④ 主线（题材线）进出
    #
    # ⚠️ 这里有一个**分类体系不一致**的坑，实测踩到过：
    # 历史档案的 main_line 来自 card.concepts（同花顺概念分类，如"人工智能/光刻机"），
    # 而今日的 main_lines 来自题目线（HIST 共动聚类 + LLM 命名，如"华虹宏力·华海诚科"）。
    # 两套体系名不对名，直接做集合差会得出"主线全部换人"的**假结论**。
    #
    # 处理原则：
    #   - 两套体系下,**只要没有交集**就判定"不可比"，而不是判定"全变"；
    #   - 有交集时正常比较；
    #   - 永远在 note 里写明用的是哪套口径。
    prev_lines = {str(x) for x in (base.get("main_lines") or [])}
    now_lines = {str(x) for x in (today.get("main_lines") or [])}
    prev_src = str(base.get("main_line_source") or "")
    now_src = str(today.get("main_line_source") or "")
    if prev_lines or now_lines:
        added = sorted(now_lines - prev_lines)
        dropped = sorted(prev_lines - now_lines)
        mixed_source = bool(prev_src and now_src and prev_src != now_src)
        if mixed_source and not (prev_lines & now_lines):
            changes.append({
                "dim": "main_lines", "label": "主线题材",
                "prev": sorted(prev_lines), "now": sorted(now_lines),
                "added": [], "dropped": [],
                "changed": False,
                "incomparable": True,
                "note": (f"口径不同（历史={prev_src}，今日={now_src}），"
                         "两套分类无交集，**不能判定为主线换人**"),
            })
        else:
            changes.append({
                "dim": "main_lines", "label": "主线题材",
                "prev": sorted(prev_lines), "now": sorted(now_lines),
                "added": added, "dropped": dropped,
                "changed": bool(added or dropped),
                "note": ("主线构成未变" if not (added or dropped)
                         else f"新进 {'、'.join(added) or '—'}；退出 {'、'.join(dropped) or '—'}"),
            })

    # ⑤ 置信度
    a, b_ = _pct(base.get("avg_confidence")), _pct(today.get("avg_confidence"))
    if a is not None and b_ is not None:
        delta = b_ - a
        changes.append({
            "dim": "confidence", "label": "平均置信度",
            "prev": round(a, 3), "now": round(b_, 3),
            "delta": round(delta, 3),
            "changed": abs(delta) >= 0.08,
            "note": ("判断确定性基本延续" if abs(delta) < 0.08
                     else f"确定性{'上升' if delta > 0 else '下降'} {abs(delta):.2f}"),
        })

    changed_dims = [c for c in changes if c.get("changed")]
    incomparable = [c for c in changes if c.get("incomparable")]
    if not changed_dims:
        verdict = STRUCTURE_SAME + ("（部分维度不可比）" if incomparable else "")
    elif len(changed_dims) == 1:
        verdict = f"局部变化（{changed_dims[0]['label']}）"
    else:
        verdict = STRUCTURE_CHANGED

    return {
        "verdict": verdict,
        "baseline": base,
        "changes": changes,
        "changed_count": len(changed_dims),
        "incomparable_dims": [c["dim"] for c in incomparable],
        "insights": _insight(verdict, changed_dims, base, today, incomparable,
                             changes=changes),
    }


def _insight(verdict: str, changed: list[dict], base: dict, today: dict,
             incomparable: list[dict] | None = None,
             *, changes: list[dict] | None = None) -> list[str]:
    """从变化中提炼**可操作**的结论。每条都要能指向具体依据。"""
    out: list[str] = []
    dims = {c["dim"]: c for c in changed}
    incomparable = incomparable or []

    if verdict.startswith(STRUCTURE_SAME):
        if incomparable:
            # 只要还有不可比维度，就不能把“未检验”说成“没变化”，更不能让用户
            # 按一个可能已经被门控否决的计划执行。只陈述真正可比的维度。
            inc_names = "、".join(c["label"] for c in incomparable)
            comparable = [c["label"] for c in (changes or [])
                          if not c.get("incomparable")]
            if comparable:
                out.append(
                    f"可比的 {'、'.join(comparable)} 未变，但 {inc_names} 不可比——"
                    "不能判定为“无显著变化”，也不能据此沿用旧计划。")
            else:
                out.append(
                    f"{inc_names} 不可比，本次没有足够证据判断是否延续；"
                    "不要据此调整动作。")
        else:
            out.append(
                f"今日相对 {base.get('as_of')} 结构、宽度、量能、主线均无显著变化——"
                "**按既有计划执行即可**，不需要因为盘面换了做法。")
    else:
        if "structure" in dims:
            c = dims["structure"]
            out.append(
                f"结构由「{c['prev']}」变为「{c['now']}」：这是**最需要改动作**的变化，"
                "仓位上限与开仓条件应随之调整，不要沿用昨日的执行标准。")
        if "limit_up" in dims:
            c = dims["limit_up"]
            out.append(
                f"涨停家数 {c['prev']} → {c['now']}（{c['note']}）："
                + ("赚钱效应在扩散，接力容错率提高。" if c["delta"] > 0
                   else "赚钱效应收缩，接力失败率上升，应降低预期收益率。"))
        if "up_ratio" in dims:
            c = dims["up_ratio"]
            out.append(
                f"上涨占比 {c['prev']}% → {c['now']}%："
                + ("市场宽度走强，普涨特征。" if c["delta"] > 0
                   else "宽度收窄，结构性行情特征，选错方向会跑输。"))
        if "amount" in dims:
            c = dims["amount"]
            out.append(
                f"成交额 {c['prev']:.0f} → {c['now']:.0f} 亿（{c['note']}）："
                + ("增量资金入场，行情有延续基础。" if c["delta"] > 0
                   else "存量博弈，普涨难持续，优先做强势主线。"))
        if "main_lines" in dims:
            c = dims["main_lines"]
            parts = []
            if c.get("added"):
                parts.append(f"新进「{'、'.join(c['added'])}」")
            if c.get("dropped"):
                parts.append(f"退出「{'、'.join(c['dropped'])}」")
            out.append(
                "主线换人：" + "；".join(parts)
                + "。新进方向需要重新确认梯队，退出的方向只做持仓处理、不加新仓。")
        if "confidence" in dims:
            c = dims["confidence"]
            out.append(
                f"判断平均置信度 {c['prev']:.2f} → {c['now']:.2f}："
                + ("信号更一致，可以按计划仓位执行。" if c["delta"] > 0
                   else "信号分歧加大，应降低单笔仓位、提高确认门槛。"))

    if not out:
        out.append("历史样本还不足，先按当前判断执行，积累几天后再做对比。")
    # 不可比维度单独提示：**宁可承认比不了，也不要给一个看起来完整的假结论**
    if incomparable:
        names = "、".join(c["label"] for c in incomparable)
        out.append(
            f"注意：{names} 不可比（历史缺失、今日字段缺失或分类体系不同），"
            "本次对比没有覆盖这些维度；不能把“未检验”当作“没变化”。")
    return out


def first_movers(history: list[dict], dim: str = "structure") -> list[str]:
    """变化**首次出现**的日期（用于回看"这个变化是从哪天开始的"）。"""
    out: list[str] = []
    prev = None
    for h in history:
        cur = h.get(dim)
        if prev is not None and cur != prev:
            out.append(str(h.get("as_of")))
        prev = cur
    return out


__all__ = [
    "MAX_INTRADAY_DRIFT",
    "MIN_CARDS_PER_DAY",
    "DayAudit",
    "audit",
    "audit_day",
    "compare",
    "first_movers",
]
