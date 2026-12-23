"""历史复盘的取数编排：把 memory_mirror 的原始档案变成"每日摘要"再交给复核/对比。"""

from __future__ import annotations

from datetime import datetime
from typing import Any

from kagent.live import archive as _archive
from kagent.live import review_digest as rd


def _log_degraded(where: str, exc: Exception) -> None:
    """记录降级原因（不抛）。

    复盘是**增强能力**：结算失败不该拖垮快照/复盘查看，
    但也不能静默吞掉——留痕才能在"复盘没更新"时查到原因。
    """
    try:
        from kagent.runtime import faults

        faults.record(where, exc, kind="degraded")
    except Exception as exc:  # noqa: BLE001, S110 - 连记录日志都失败时只能放弃，不能再抛
        from kagent.runtime import faults as _faults
        _faults.record('silent.live.review_source:21', exc, kind="degraded")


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


def _eod_structures() -> dict[str, str]:
    """每天 eod 行里**唯一**的 structure（多值/缺 → 不填）。

    D15-25：重建的 actual（来自日线）没有 structure。但 judgement_history
    的 eod 行里记了当天结构（12-09 起）：唯一时拿它补 actual.structure，
    多值（口径打架）就不填 —— 宁 unknown 不编造。
    """
    by: dict[str, set[str]] = {}
    try:
        from kagent.live import memory_mirror

        for r in memory_mirror._read_all(limit=None):
            if str(r.get("mode") or "eod") != "eod":
                continue
            st = str(r.get("structure") or "")
            if st:
                by.setdefault(str(r.get("as_of") or ""), set()).add(st)
    except Exception as exc:  # noqa: BLE001
        _log_degraded("review.settle.eod_structures", exc)
        return {}
    return {d: next(iter(v)) for d, v in by.items() if len(v) == 1}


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
        # 结算需要的四项（档案里通常没有，由 _review_digest_merged 用当日快照补）
        "limit_up": None,
        "up_ratio": None,
        "amount_yi": None,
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
        "market_read": snap.get("market_read") or {},
    }


# 合理范围：A 股正常交易日成交额 6000~30000 亿。
# 超出这个范围说明那次快照**采集失败**（实测 12-03 存成了"成交 0 亿 / 涨停 0 家"、
# 12-04 存成"成交 184 亿"，那是空壳数据）。用这种数据当"次日实际"去判定
# 前一日复盘对错，会得出"复盘全错"的假结论——比不结算更糟。
AMOUNT_MIN = 3000.0
AMOUNT_MAX = 60000.0


def _actual_for(date: str, client=None, snapshots=None) -> dict | None:
    """取某个交易日的**实际收盘数据**（用于检验前一日的复盘）。

    返回 ``None`` 表示"这天没有可信的实际数据"——宁可标 unknown 待补，
    也不用空壳快照去做结算。
    """
    d = str(date or "")[:10]
    if not d or not snapshots:
        return None
    snap = snapshots.get(d)
    if not snap:
        return None
    # D15-25：只有**收盘后**写的快照才算「实际收盘」。
    # archive 历史上存的多是 08:53/10:41/11:26 的盘前盘中快照 —— 拿它当
    # 「次日实际」会把盘中当收盘（12-07→12-08 那条结算就是这么错的）。
    if not _archive.is_eod_snapshot(snap):
        return None
    b = snap.get("breadth") or {}
    amount = (snap.get("liquidity") or {}).get("amount_yi")

    # 数据完好性校验（不合格 → 视为无数据，留待后续用日 K 补取）
    try:
        amt = float(amount)
    except (TypeError, ValueError):
        return None
    if not (AMOUNT_MIN <= amt <= AMOUNT_MAX):
        return None
    up_ratio = b.get("up_ratio")
    limit_up = b.get("limit_up")
    if up_ratio is None or limit_up is None:
        return None
    try:
        if not (0.0 <= float(up_ratio) <= 1.0):
            return None
        if int(limit_up) < 0:
            return None
    except (TypeError, ValueError):
        return None

    return {
        "as_of": d,
        "structure": str((snap.get("structure") or {}).get("type") or ""),
        "limit_up": limit_up,
        "up_ratio": up_ratio,
        "amount_yi": amount,
    }


def _review_digest_merged(as_of: str, rows: list[dict], snapshots: dict,
                          rebuilt: dict | None = None) -> dict:
    """复盘日的**可检验命题**：档案优先，档案缺的用当日快照补。

    为什么可以补：复盘日的"预期"本质上就是"当时收盘看到的市场状态"
    （结构/涨停/上涨占比/成交），而当日快照正是那一刻的原始记录，
    比事后从判断卡反推更准。档案里没有结构字段时，用快照的结构是**补全而非编造**。
    """
    d = _day_digest(as_of, rows)
    snap = (snapshots or {}).get(as_of) or {}
    if snap and _archive.is_eod_snapshot(snap):
        b = snap.get("breadth") or {}
        if snap.get("market_read"):
            d["market_read"] = snap.get("market_read")
        if not d.get("structure"):
            d["structure"] = str((snap.get("structure") or {}).get("type") or "")
        if d.get("limit_up") is None:
            d["limit_up"] = b.get("limit_up")
        if d.get("up_ratio") is None:
            d["up_ratio"] = b.get("up_ratio")
        if d.get("amount_yi") is None:
            d["amount_yi"] = (snap.get("liquidity") or {}).get("amount_yi")
    # D15-25：用 history kline 重建的**收盘**宽度（up_ratio/amount/limit_up）。
    # 它比盘中快照可信（12-02 对过：.682 vs .6815、amount 18331 vs 18348.7），
    # 有则覆盖。structure 不从日线编造，仍按上面的来源（缺就是 unknown）。
    rb = (rebuilt or {}).get(as_of)
    if rb:
        for k in ("limit_up", "up_ratio", "amount_yi"):
            if rb.get(k) is not None:
                d[k] = rb[k]
    return d


def settle_all() -> dict[str, Any]:
    """结算所有"有复盘、有次日实际、但还没结算"的日子（**不依赖当时是否运行**）。

    这是用户要求的"收盘后专门处理 + 过期补上"：
    只要数据齐了，无论当时系统开没开，下次启动就会补算。
    """
    by_day = _daily_summaries()
    if not by_day:
        return {"ok": True, "settled": [], "pending": 0, "skipped": []}

    try:
        from kagent.live import archive

        snapshots = archive.load_all()
    except Exception:  # noqa: BLE001
        snapshots = {}

    # D15-25：从 history kline 重建的收盘实际（优先于 archive 快照）。
    try:
        from kagent.live import actuals_rebuild

        rebuilt = actuals_rebuild.load()
    except Exception as exc:  # noqa: BLE001 - 重建缺失就退回旧路径
        rebuilt = {}
        _log_degraded("review.settle.rebuilt_actuals", exc)
    structures = _eod_structures()

    done = set()
    try:
        from kagent.live import review_settlement as rs

        done = rs.settled_days()
    except Exception as exc:  # noqa: BLE001, S110 - 结算模块不可用时按"未结算"继续，主流程不能挂
        from kagent.runtime import faults as _faults
        _faults.record('silent.live.review_source:185', exc, kind="degraded")

    newly: list[dict] = []
    skipped: list[str] = []
    for d in sorted(by_day):
        if not d or d in done:
            continue
        from kagent.live import review_settlement as rs2

        nxt = rs2._next_trading_day(d)
        act = rebuilt.get(nxt) or _actual_for(nxt, snapshots=snapshots)
        if not act:
            skipped.append(d)
            continue
        if not str(act.get("structure") or ""):
            st = structures.get(nxt)
            if st:
                act = {**act, "structure": st}
        rev = _review_digest_merged(d, by_day[d], snapshots, rebuilt=rebuilt)
        newly.append(rs2.settle_day(d, rev, act, next_day=nxt).to_dict())

    return {"ok": True, "settled": newly, "pending": len(skipped),
            "skipped": skipped}


def should_settle_now(now: datetime | None = None) -> tuple[bool, str]:
    """**什么时候该自动结算**：每个交易日 15:05 之后（收盘数据已定）。

    为什么定在 15:05 而不是 15:00：收盘瞬间的数据还在清算，
    过早结算会把尾盘竞价前的数字当收盘值，导致"复盘错了"的误判。
    """
    from datetime import datetime as _dt

    from kagent.data.calendar import is_trading_day

    now = now or _dt.now()
    if not is_trading_day(now):
        return False, "非交易日"
    hm = now.hour * 60 + now.minute
    if hm < 15 * 60 + 5:
        return False, f"未到收盘结算时间（{now:%H:%M} < 15:05）"
    return True, "已收盘，可结算"


def auto_settle(now: datetime | None = None) -> dict[str, Any]:
    """收盘后自动结算 + **过期补算**。

    这是用户要求的完整语义：
    - 收盘后在跑 → 当时就结算；
    - 收盘时没在跑 → 下次启动时把断档的**全部补上**（settle_all 天然幂等）。

    所以这里不做"是否已结算过"的判断，直接交给 settle_all ——
    它会跳过已结算的日子，把断档的补齐。
    """
    ok, why = should_settle_now(now)
    if not ok:
        return {"ran": False, "reason": why}
    res = settle_all()
    res["ran"] = True
    res["reason"] = why
    return res


def build(snap: dict | None = None, cards: list[dict] | None = None,
          regime: str = "") -> dict[str, Any]:
    """完整的历史复盘：**先结算历史**（用次日实际），再对比今日。

    顺序很重要：结算结果决定"哪些历史复盘值得参考"，
    对比只在"复盘成立"的日子上寻找可复用的模式。
    """
    # 每次构建前先补算（幂等：已结算的日子不会重复算）
    try:
        settle_all()
    except Exception as exc:  # noqa: BLE001 - 补算失败不应阻断查看
        _log_degraded("review.build.settle_all", exc)

    by_day = _daily_summaries()
    audit_result = rd.audit(by_day)
    audits = {d["as_of"]: d for d in audit_result.get("days") or []}

    digests = [_day_digest(d, rows) for d, rows in sorted(by_day.items())]
    # W4：历史日也挂上同一份四维读数（如当日 archive 已有）；旧档案没有这一项
    # 就不补造，compare 会显式显示「不可比」而不是假装没变。
    try:
        from kagent.live import archive as _archive_snaps
        _snaps = _archive_snaps.load_all()
        for _g in digests:
            _mr = ((_snaps.get(_g.get("as_of") or "") or {}).get("market_read") or {})
            if _mr:
                _g["market_read"] = _mr
    except Exception as _exc:  # noqa: BLE001 - 历史对比缺字段不影响今日页
        _log_degraded("review.build.market_read_history", _exc)
    # 全部日子都可对比：可信度由结算给，不由字段检查给
    # 只有通过 review_digest.audit_day 的数据复核（结构完整/一致、无高漂移）
    # 才能进入可比基线；旧实现直接等于全部 digests（17 天里 0 天真正可用）。
    usable = [g for g in digests
              if (audits.get(g["as_of"]) or {}).get("usable")]

    today = snapshot_digest(snap, cards, regime) if snap else None

    result: dict[str, Any] = {
        "audit": audit_result,
        "history": digests,
        "comparable_n": len(usable),
    }
    if today is not None:
        baseline = [g for g in usable if g["as_of"] != today["as_of"]]
        result["today"] = today
        result["comparison"] = rd.compare(today, baseline)
        result["structure_timeline"] = [
            {"as_of": g["as_of"], "structure": g["structure"]} for g in usable
        ]
        result["turning_points"] = rd.first_movers(usable, "structure")

    try:
        from kagent.live import review_settlement as rs

        usable_set = {d for d, a in audits.items() if a.get("usable")}
        result["settlement_stats"] = rs.stats(only_days=usable_set)
        result["settlement_stats_raw"] = rs.stats()
        result["settlements"] = sorted(
            rs.latest_settlements().values(), key=lambda x: str(x.get("as_of") or ""))
    except Exception:  # noqa: BLE001
        result["settlement_stats"] = {}
        result["settlements"] = []
    return result


__all__ = ["auto_settle", "build", "settle_all", "should_settle_now", "snapshot_digest"]
