"""跟风观察（Follow-Watch）· 只读板块。

## 它是什么

把 C-0001 的研究（用户原题：「是否存在：今天走出什么形态 → 明天极大概率引来跟风？
或今天出货不顺利 → 明天高开吸引跟风以出货？」）落成 App 里一个**每日可回看的
只读观察板块**：

- ``seal``  : 当日收盘封死涨停（强封板 → 次日跟风），带连板身位、一字、封板质量
  （首封时间 / 开板回封）、量价，以及该分类在 C-0001 主样本里的**次日高开率基准**；
- ``dist``  : 当日命中六类「出货不顺利」价量代理的股票（炸板 / 长上影 / 长上影+放量 /
  放量滞涨 / 冲高回落≥3% / 高位放量阴线），基准是「次日高开率 29–33%，低于全市场
  38.1%」——它们**不是**高开诱多信号，列出来是为了观察与证伪；
- ``verify``: 上一交易日这两张名单在**今天**的实际结果（高开率 / gap / 开→收 /
  晋级率 / 高开低走率），对照研究基准。

**只读观察，不是买入建议**：不写观察池、不进 allocations、不产生交易指令。
数据：``data/cache/follow_watch/days/<date>.json``（``scripts/build_follow_watch.py``
盘后生成）；当日 live 快照尚未归档时，``board()`` 会从 market snapshot 现算一份。
"""

from __future__ import annotations

import json
import os
from datetime import datetime
from pathlib import Path

from kagent.paths import data_root

# ── 研究基准：C-0001 主样本 2025-12-05~2026-12-11（246 交易日，n=1,352,164）──
# 值 = 次日高开率 P(gap>0)，单位 %（分类历史频率，不是个股预测，也不是收益）。
# 口径：ST 修正 + 一字按 h=l=c 识别 + 炸板含"高开炸板回绿"；
# 终稿主表为原口径（60.3/62.7/66.6/71.0/85.2），两口径差 ≤1.5pp、方向一致。
CALIBRATION = {
    "study": "C-0001",
    "sample": "2025-12-05~2026-12-11 · 246 交易日 · n=1,352,164",
    "definition": "ST 修正 + 一字按 h=l=c + 炸板含高开炸板回绿",
    "all": 38.11,
    "seal": {"首板": 61.24, "2板": 63.86, "3板": 67.52, "4板+": 71.99, "一字": 86.50, "非一字": 60.61},
    "seal_ex_one": {"首板": 60.59, "2板": 60.15, "3板": 59.63, "4板+": 65.43},
    "dist": {
        "炸板": 29.80,
        "长上影": 33.27,
        "长上影+放量": 30.52,
        "放量滞涨": 29.06,
        "冲高回落≥3%": 32.84,
        "高位放量阴线": 30.74,
    },
    # 同一样本的条件基率（用于说明"高开→低走"是普遍条件规律）
    "fade": {"all_gap_pos": 51.99, "all_gap_gt5_ex_lu": 75.28, "all_gap_gt5_o2c_pct": -3.20},
}

DIST_PATTERNS = ["炸板", "长上影", "长上影+放量", "放量滞涨", "冲高回落≥3%", "高位放量阴线"]

DIST_DEFS: dict[str, str] = {
    "炸板": "最高价触及涨停价、收盘未封（含高开炸板回绿）",
    "长上影": "上影≥2% 且 最高涨幅≥5%（非涨停）",
    "长上影+放量": "长上影 且 量比≥1.5",
    "放量滞涨": "量比≥2 且 |涨跌|<2%（非涨停）",
    "冲高回落≥3%": "最高涨幅≥5% 且 自最高回落≥3%（非涨停）",
    "高位放量阴线": "20 日涨幅≥20% 且 量比≥1.5 且 收阴（非涨停）",
}

SEAL_DEFS: dict[str, str] = {
    "一字": "全天 h=l=c 涨停价，买不到",
    "未开板": "封板后未再打开（分钟收盘口径，探索性）",
    "开板回封": "封板后打开≥1次、收盘回封（分钟收盘口径，探索性）",
    "首封": "首次触及涨停价的时间（分钟收盘口径，探索性）",
}

NOTES = [
    "只读研究观察，不构成买卖建议：不进观察池、不进 allocations、不产生交易指令。",
    "研究基准来自 C-0001 主样本（2025-12-05~2026-12-11，246 交易日，n=1,352,164）的分类历史频率，不是个股预测。",
    "「跟风」用次日高开/冲高/再涨停/放量代理；「出货不顺利」用六类价量形状代理；均不识别主力意图、非因果。",
    "研究结论：只有一字板（约 86.5%）达到「极大概率」，但 T 日全天封死买不到；可买到的非一字涨停约 60.6%。",
    "研究结论：六类「出货不顺利」代理之后次日高开率 29–33%，低于全市场 38.1%——不支持「次日高开诱多」。",
    "涨停以 live 归档（data/settings/pool/limit_up_*.json）为准；更早日期为日线重算，与实盘快照可能差 1–3 只。",
]


def days_dir() -> Path:
    """每日归档目录（可由环境变量覆盖，测试用）。"""
    override = os.environ.get("KAGENT_FOLLOW_WATCH_DIR")
    if override:
        return Path(override)
    return data_root() / "cache" / "follow_watch" / "days"


def dates() -> list[str]:
    """有归档的交易日（升序）。"""
    d = days_dir()
    if not d.exists():
        return []
    return sorted(p.stem for p in d.glob("*.json") if len(p.stem) == 10)


def latest_date() -> str | None:
    ds = dates()
    return ds[-1] if ds else None


def load_day(date: str) -> dict | None:
    p = days_dir() / f"{date}.json"
    if not p.exists():
        return None
    try:
        return json.loads(p.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError):
        return None


def save_day(doc: dict) -> None:
    d = days_dir()
    d.mkdir(parents=True, exist_ok=True)
    (d / f"{doc['date']}.json").write_text(
        json.dumps(doc, ensure_ascii=False, separators=(",", ":")), encoding="utf-8"
    )


# ────────────────────────────── 基准引用 ──────────────────────────────


def bucket(streak: int) -> str:
    """连板身位分档：1=首板，2=2板，3=3板，≥4=4板+。"""
    if streak <= 1:
        return "首板"
    if streak == 2:
        return "2板"
    if streak == 3:
        return "3板"
    return "4板+"


def ref_seal(bucket_name: str, one_word: bool) -> tuple[float, str]:
    """该分类的研究参考（次日高开率 %，label）。"""
    if one_word:
        rate = float(CALIBRATION["seal"]["一字"])
        return rate, f"一字 {rate:.1f}% · 买不到"
    rate = float(CALIBRATION["seal_ex_one"][bucket_name])
    return rate, f"剔一字·{bucket_name} {rate:.1f}%"


def ref_dist(patterns: list[str]) -> tuple[float, float, str]:
    rates = [CALIBRATION["dist"][k] for k in patterns if k in CALIBRATION["dist"]]
    if not rates:
        return 0.0, 0.0, "—"
    lo, hi = min(rates), max(rates)
    label = f"{lo:.1f}%" if lo == hi else f"{lo:.1f}–{hi:.1f}%"
    return round(lo, 2), round(hi, 2), label


# ────────────────────────────── 验证聚合 ──────────────────────────────


def summarize_verify(prev_day: dict | None, outcome_map: dict[str, dict]) -> dict | None:
    """上一交易日的两张名单 → 今天实际兑现。

    ``outcome_map[code] = {gap_pct, o2c_pct, chg_pct, is_lu}``。
    """
    if not prev_day:
        return None
    seal = prev_day.get("seal") or []
    dist = prev_day.get("dist") or []

    def _agg(items: list[dict]) -> dict | None:
        matched = []
        for it in items:
            o = outcome_map.get(it["code"])
            if o is None or o.get("gap_pct") is None:
                continue
            matched.append((it, o))
        if not matched:
            return None
        gaps = [o["gap_pct"] for _, o in matched]
        o2cs = [o["o2c_pct"] for _, o in matched if o["o2c_pct"] is not None]
        chgs = [o["chg_pct"] for _, o in matched if o["chg_pct"] is not None]
        gapups = [g for g in gaps if g > 0]
        lu_n = sum(1 for _, o in matched if o.get("is_lu"))
        fade = sum(1 for _, o in matched if (o.get("gap_pct") or 0) > 0 and (o.get("o2c_pct") or 0) < 0)
        refs = [it.get("ref_rate") for it, _ in matched if it.get("ref_rate") is not None]
        ref = (sum(refs) / len(refs)) if refs else None
        return {
            "n": len(items),
            "matched": len(matched),
            "gap_up_rate": round(len(gapups) / len(matched), 4),
            "avg_gap_pct": round(sum(gaps) / len(gaps), 2),
            "avg_o2c_pct": round(sum(o2cs) / len(o2cs), 2) if o2cs else None,
            "avg_chg_pct": round(sum(chgs) / len(chgs), 2) if chgs else None,
            "promotion_rate": round(lu_n / len(matched), 4),
            "promoted_n": lu_n,
            "fade_rate": round(fade / len(matched), 4),
            "fade_rate_cond": round(fade / len(gapups), 4) if gapups else None,
            "ref_rate": round(ref, 2) if ref is not None else None,
        }

    lu_agg = _agg(seal)
    dist_agg = _agg(dist)
    if lu_agg is None and dist_agg is None:
        return None
    lu_items = None
    if seal:
        lu_items = []
        for it in seal:
            o = outcome_map.get(it["code"])
            if o is None or o.get("gap_pct") is None:
                continue
            lu_items.append(
                {
                    "code": it["code"],
                    "name": it["name"],
                    "streak": it.get("streak"),
                    "bucket": it.get("bucket"),
                    "quality": it.get("quality"),
                    "one_word": it.get("one_word"),
                    "gap_pct": o["gap_pct"],
                    "o2c_pct": o["o2c_pct"],
                    "chg_pct": o["chg_pct"],
                    "is_lu": o["is_lu"],
                }
            )
    return {"prev_date": prev_day.get("date"), "lu": lu_agg, "dist": dist_agg, "lu_items": lu_items}


# ────────────────────────────── 由 live snapshot 现算当天 ──────────────────────────────


def _pct(v) -> float | None:
    try:
        f = float(v)
    except (TypeError, ValueError):
        return None
    if f != f:  # NaN
        return None
    return f


def _r(v, nd: int = 2):
    if v is None:
        return None
    return round(float(v), nd)


def outcome_map_from_snapshot(snapshot: dict) -> dict[str, dict]:
    out: dict[str, dict] = {}
    for r in snapshot.get("_rows") or snapshot.get("rows") or []:
        code = str(r.get("code") or "").zfill(6)
        pre = _pct(r.get("pre_close"))
        op = _pct(r.get("open"))
        cl = _pct(r.get("close"))
        gap = (op / pre - 1) * 100 if (pre and op) else None
        o2c = (cl / op - 1) * 100 if (op and cl) else None
        out[code] = {
            "gap_pct": _r(gap),
            "o2c_pct": _r(o2c),
            "chg_pct": _r(_pct(r.get("chg"))),
            "is_lu": bool(r.get("is_limit_up")),
        }
    return out


def _intraday_quality(date: str, lu_rows: list[dict]) -> dict[str, dict]:
    """从 data/intraday/<date>.parquet 现算首封时间 / 开板次数（失败返回 {}）。

    分钟价是分钟收盘价：会漏掉部分盘中触板（研究口径：touched 召回 93.4%、
    炸板召回 79.6%）。所以有则展示、无则留空，不编造。
    """
    try:
        import pandas as pd

        path = data_root() / "intraday" / f"{date}.parquet"
        if not path.exists():
            return {}
        raw = pd.read_parquet(path, columns=["time", "price", "symbol_key"])
        raw["code"] = raw["symbol_key"].astype(str).str.split(".").str[-1].str.zfill(6)
        codes = {r["code"] for r in lu_rows}
        sub = raw[raw["code"].isin(codes)]
        if sub.empty:
            return {}
        out: dict[str, dict] = {}
        for code, g in sub.groupby("code", sort=False):
            g = g.sort_values("time")
            row = next((r for r in lu_rows if r["code"] == code), None)
            if row is None:
                continue
            limit = _pct(row.get("close")) or 0.0
            at = (g["price"].astype(float) >= limit - 0.005).to_numpy()
            if not at.any():
                continue
            idx = int(at.argmax())
            first_seal = str(g["time"].iloc[idx])[:5]
            opens = int(((at[1:] == False) & (at[:-1] == True)).sum())  # noqa: E712
            out[code] = {"first_seal": first_seal, "open_times": opens}
        return out
    except Exception:  # noqa: BLE001 - live 现算失败不阻塞
        return {}


def build_live_day(snapshot: dict, prev_day: dict | None = None) -> dict:
    """由 live snapshot 现算一个「跟风观察」交易日（供尚未归档的最新交易日使用）。"""
    rows = snapshot.get("_rows") or snapshot.get("rows") or []
    date = str(snapshot.get("as_of") or snapshot.get("trade_date") or "")[:10]
    if not date or not rows:
        raise ValueError("snapshot 缺少 as_of / _rows")

    prev_streak: dict[str, int] = {}
    if prev_day:
        for it in prev_day.get("seal") or []:
            prev_streak[str(it.get("code"))] = int(it.get("streak") or 1)

    lu_rows: list[dict] = []
    for r in rows:
        if not r.get("is_limit_up"):
            continue
        code = str(r.get("code") or "").zfill(6)
        streak = prev_streak.get(code, 0) + 1 if code in prev_streak else 1
        lu_rows.append(
            {
                "code": code,
                "name": str(r.get("name") or ""),
                "close": _pct(r.get("close")),
                "high": _pct(r.get("high")),
                "low": _pct(r.get("low")),
                "streak": streak,
            }
        )
    quality = _intraday_quality(date, [{"code": r["code"], "close": r["close"]} for r in lu_rows])

    seal: list[dict] = []
    for r in lu_rows:
        code = r["code"]
        streak = r["streak"]
        b = bucket(streak)
        c, h, l = r["close"] or 0.0, r["high"] or 0.0, r["low"] or 0.0
        one_word = h <= c + 0.005 and l >= c - 0.005
        q = quality.get(code) or {}
        quality_label = None
        first_seal = None
        open_times = None
        if one_word:
            quality_label = "一字"
            first_seal = "09:30"
        elif q.get("first_seal"):
            first_seal = q["first_seal"]
            open_times = q.get("open_times")
            quality_label = "未开板" if not open_times else "开板回封"
        rate, label = ref_seal(b, one_word)
        row = next((x for x in rows if str(x.get("code") or "").zfill(6) == code), {})
        chg = _pct(row.get("chg"))
        chg20 = _pct(row.get("chg_20d"))
        vr = _pct(row.get("vol_ratio"))
        tags: list[str] = []
        if one_word:
            tags.append("一字·不可买")
        if quality_label == "开板回封":
            tags.append("开板回封")
        if first_seal and first_seal >= "14:30":
            tags.append("尾盘封板")
        if chg20 is not None and chg20 >= 20:
            tags.append("20日高位")
        if vr is not None and vr >= 2:
            tags.append("放量")
        seal.append(
            {
                "code": code,
                "name": r["name"],
                "streak": streak,
                "bucket": b,
                "one_word": one_word,
                "quality": quality_label,
                "first_seal": first_seal,
                "open_times": open_times,
                "chg_pct": _r(chg),
                "amount_yi": _r(_pct(row.get("amount_yi"))),
                "vol_ratio": _r(vr),
                "chg_20d_pct": _r(chg20),
                "ref_rate": round(rate, 2),
                "ref_label": label,
                "tags": tags,
            }
        )
    seal.sort(key=lambda x: (-x["streak"], 0 if x["one_word"] else 1, x["first_seal"] or "99:99", -(x["amount_yi"] or 0)))

    # 出货不顺利代理
    dist: list[dict] = []
    counts: dict[str, int] = {k: 0 for k in DIST_PATTERNS}
    for r in rows:
        if r.get("is_limit_up"):
            continue
        code = str(r.get("code") or "").zfill(6)
        pre = _pct(r.get("pre_close")) or 0.0
        op = _pct(r.get("open")) or 0.0
        hi = _pct(r.get("high")) or 0.0
        cl = _pct(r.get("close")) or 0.0
        chg = (_pct(r.get("chg")) or 0.0) / 100.0
        chg20 = (_pct(r.get("chg_20d")) or 0.0) / 100.0
        vr = _pct(r.get("vol_ratio")) or 0.0
        if pre <= 0:
            continue
        high_chg = hi / pre - 1
        us = (hi - max(op, cl)) / pre
        pats: list[str] = []
        if r.get("is_fail_limit"):
            pats.append("炸板")
        long_upper = us >= 0.02 and high_chg >= 0.05
        if long_upper:
            pats.append("长上影")
            if vr >= 1.5:
                pats.append("长上影+放量")
        if vr >= 2.0 and abs(chg) < 0.02:
            pats.append("放量滞涨")
        if high_chg >= 0.05 and (hi - cl) / hi >= 0.03 if hi > 0 else False:
            pats.append("冲高回落≥3%")
        if chg20 >= 0.20 and vr >= 1.5 and chg < 0:
            pats.append("高位放量阴线")
        pats = [k for k in DIST_PATTERNS if k in pats]
        if not pats:
            continue
        for k in pats:
            counts[k] = counts.get(k, 0) + 1
        lo_rate, hi_rate, lab = ref_dist(pats)
        dist.append(
            {
                "code": code,
                "name": str(r.get("name") or ""),
                "patterns": pats,
                "chg_pct": _r(_pct(r.get("chg"))),
                "high_chg_pct": _r(high_chg * 100),
                "upper_shadow_pct": _r(us * 100),
                "vol_ratio": _r(vr),
                "chg_20d_pct": _r(_pct(r.get("chg_20d"))),
                "amount_yi": _r(_pct(r.get("amount_yi"))),
                "ref_rate": lo_rate,
                "ref_rate_hi": hi_rate,
                "ref_label": lab,
            }
        )
    dist.sort(key=lambda x: (-len(x["patterns"]), 0 if "炸板" in x["patterns"] else 1, -(x["amount_yi"] or 0)))

    b = snapshot.get("breadth") or {}
    gap_pos = 0
    gap_n = 0
    fade_n = 0
    for r in rows:
        pre = _pct(r.get("pre_close")) or 0.0
        op = _pct(r.get("open")) or 0.0
        cl = _pct(r.get("close")) or 0.0
        if pre <= 0 or op <= 0:
            continue
        gap_n += 1
        if op / pre - 1 > 0:
            gap_pos += 1
            if cl and cl / op - 1 < 0:
                fade_n += 1
    market = {
        "n": int(b.get("n") or len(rows)),
        "limit_up": int(b.get("limit_up") or len(seal)),
        "fail_limit": int(b.get("fail_limit") or counts.get("炸板", 0)),
        "touched": int(b.get("touched_limit") or (len(seal) + counts.get("炸板", 0))),
        "fail_rate": _r(_pct(b.get("fail_rate")), 4),
        "max_streak": max([x["streak"] for x in seal] or [0]),
        "up_ratio": _r(_pct(b.get("up_ratio")), 4),
        "median_chg_pct": _r(_pct(b.get("median"))),
        "amount_yi": _r(_pct(b.get("amount_yi")), 1),
        "gap_up_rate": round(gap_pos / gap_n, 4) if gap_n else None,
        "gap_pos_fade_rate": round(fade_n / gap_pos, 4) if gap_pos else None,
    }
    if market["fail_rate"] is None and (market["limit_up"] + market["fail_limit"]):
        market["fail_rate"] = round(market["fail_limit"] / (market["limit_up"] + market["fail_limit"]), 4)

    verify = summarize_verify(prev_day, outcome_map_from_snapshot(snapshot)) if prev_day else None
    return {
        "date": date,
        "built_at": datetime.now().isoformat(timespec="seconds"),
        "source": "live-snapshot",
        "calibration_version": CALIBRATION["study"],
        "market": market,
        "seal": seal,
        "dist": dist,
        "dist_counts": counts,
        "verify": verify,
    }


# ────────────────────────────── 对外：board() ──────────────────────────────


def _read_snapshot() -> dict | None:
    """读 live 快照缓存（data/cache/live/market_snapshot.json）。失败返回 None。"""
    path = data_root() / "cache" / "live" / "market_snapshot.json"
    if not path.exists():
        return None
    try:
        raw = json.loads(path.read_text(encoding="utf-8"))
        snap = raw.get("value") if isinstance(raw, dict) and "value" in raw else raw
        return snap if isinstance(snap, dict) else None
    except (OSError, json.JSONDecodeError):
        return None


def ensure_live_day(snapshot: dict | None = None) -> str | None:
    """若 live 快照的交易日比归档更新，现算并落盘一份（仅该日）。

    返回最新归档日期。测试环境（KAGENT_API_TEST_MODE=1）不落盘。
    """
    snap = snapshot or _read_snapshot()
    if not snap:
        return None
    as_of = str(snap.get("as_of") or snap.get("trade_date") or "")[:10]
    if len(as_of) != 10 or not as_of[:4].isdigit():
        return None
    have = dates()
    if as_of in have:
        return as_of if (not have or as_of >= have[-1]) else have[-1]
    if os.environ.get("KAGENT_API_TEST_MODE") == "1":
        return have[-1] if have else None
    prev = load_day(have[-1]) if have else None
    try:
        doc = build_live_day(snap, prev)
    except Exception:  # noqa: BLE001 - 现算失败时退回最近归档，不让接口挂掉
        return have[-1] if have else None
    save_day(doc)
    return as_of


def board(date: str | None = None) -> dict:
    """跟风观察板块数据。``date`` 缺省 = 最新归档（会尝试把 live 快照现算归档）。"""
    ensure_live_day()
    ds = dates()
    if not ds:
        raise FileNotFoundError("跟风观察归档为空：先运行 python -m scripts.build_follow_watch")
    if not date:
        date = ds[-1]
    if date not in ds:
        raise KeyError(f"没有 {date} 的归档（可选 {ds[0]} ~ {ds[-1]}）")
    day = load_day(date)
    if day is None:
        raise KeyError(f"归档读取失败：{date}")
    snap = _read_snapshot()
    snap_date = str((snap or {}).get("as_of") or "")[:10]
    out = dict(day)
    out.update(
        {
            "dates": ds,
            "latest": ds[-1],
            "calibration": CALIBRATION,
            "dist_patterns": DIST_PATTERNS,
            "dist_defs": DIST_DEFS,
            "seal_defs": SEAL_DEFS,
            "notes": NOTES,
            "stale": bool(snap_date and snap_date > ds[-1]),
            "snapshot_date": snap_date or None,
        }
    )
    return out
