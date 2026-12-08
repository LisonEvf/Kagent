"""历史复盘的取数编排：把 memory_mirror 的原始档案变成"每日摘要"再交给复核/对比。"""

from __future__ import annotations

from typing import Any

from kagent.live import review_digest as rd


def _daily_summaries() -> dict[str, list[dict]]:
    """把 judgement_history 按交易日分组（保留 trail / eod 的区分）。"""
    from kagent.live import memory_mirror

    by_day: dict[str, list[dict]] = {}
    for row in memory_mirror._read_all(limit=None):
        d = str(row.get("as_of") or "")[:10]
        if not d:
            continue
        by_day.setdefault(d, []).append(row)
    return by_day


def _day_digest(as_of: str, rows: list[dict]) -> dict:
    """单日摘要（只取日终快照，避免把盘中瞬时值当结论）。"""
    eod = [r for r in rows if str(r.get("mode") or "eod") == "eod"] or rows
    structures = {str(r.get("structure")) for r in eod if r.get("structure")}
    confs = [float(r["confidence"]) for r in eod
             if isinstance(r.get("confidence"), (int, float))]
    lines: set[str] = set()
    for r in eod:
        for m in (r.get("main_line") or []):
            if m:
                lines.add(str(m))
    return {
        "as_of": as_of,
        "structure": next(iter(structures)) if len(structures) == 1 else "",
        "avg_confidence": (sum(confs) / len(confs)) if confs else None,
        "main_lines": sorted(lines),
        # 历史 main_line 来自 card.concepts（同花顺概念分类）；
        # 标注出来，避免与今日的「题材线」体系混为一谈。
        "main_line_source": "concept",
        "cards": len({r.get("card_id") for r in eod if r.get("card_id")}),
    }


def snapshot_digest(snap: dict, cards: list[dict] | None = None,
                    regime: str = "") -> dict:
    """今日快照 → 与历史日摘要同构的对比对象。"""
    b = snap.get("breadth") or {}
    confs = [float(c["confidence"]) for c in (cards or [])
             if isinstance(c.get("confidence"), (int, float))]
    themes = snap.get("theme_lines") or {}
    lines = [str(ln.get("name") or "") for ln in (themes.get("lines") or [])[:5]
             if ln.get("name")]
    return {
        "as_of": str(snap.get("as_of") or "")[:10],
        "structure": str((snap.get("structure") or {}).get("type") or ""),
        "regime": regime,
        "limit_up": b.get("limit_up"),
        "up_ratio": b.get("up_ratio"),
        "amount_yi": (snap.get("liquidity") or {}).get("amount_yi"),
        "main_lines": lines,
        # 今日主线来自题目线（HIST 共动聚类 + LLM 命名），与历史的 concept 分类不同体系
        "main_line_source": "theme_line" if lines else "",
        "avg_confidence": (sum(confs) / len(confs)) if confs else None,
    }


def build(snap: dict | None = None, cards: list[dict] | None = None,
          regime: str = "") -> dict[str, Any]:
    """完整的历史复盘：复核 → 对比 → 变化 → 结论。

    :param snap: 今日快照（不传则只做历史复核）
    """
    by_day = _daily_summaries()
    audits = rd.audit(by_day)

    digests = [_day_digest(d, rows) for d, rows in sorted(by_day.items())]
    # 只保留**通过复核且可比较**的日子作为对比基线（口径断层之前的排除）
    comparable = set(audits["comparable_days"])
    usable = [g for g in digests if g["as_of"] in comparable]

    today = snapshot_digest(snap, cards, regime) if snap else None

    result: dict[str, Any] = {
        "audit": audits,
        "history": digests,
        "comparable_n": len(usable),
    }
    if today is not None:
        # 排除今天自身的档案（如果已经落过盘），避免"和自己比"
        baseline = [g for g in usable if g["as_of"] != today["as_of"]]
        result["today"] = today
        result["comparison"] = rd.compare(today, baseline)
        result["structure_timeline"] = [
            {"as_of": g["as_of"], "structure": g["structure"]} for g in usable
        ]
        result["turning_points"] = rd.first_movers(usable, "structure")
    return result


__all__ = ["build", "snapshot_digest"]