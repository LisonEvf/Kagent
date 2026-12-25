"""跟风观察板（Follow-Watch）· 每日归档构建。

## 是什么

把 C-0001 研究（“今日强封板 → 次日高开跟风” / “出货不顺利 → 次日高开诱多？”）
落成可每天回看的盘后观察板：为每个交易日生成一份 ``days/<date>.json``：

- ``seal``   : 当日收盘封死涨停的股票（身位、一字、封板质量、首封时间、量价），
               附**研究参考**（该分类在 2025-12-05~2026-12-11 的次日高开率）。
- ``dist``   : 当日命中“出货不顺利”价量代理的股票（炸板 / 长上影 / 长上影+放量 /
               放量滞涨 / 冲高回落≥3% / 高位放量阴线）。
- ``verify`` : 上一交易日这两张名单在**今天**的实际兑现（高开率、gap、开→收、
               晋级率），用于对照研究基准，而不是预测。

## 数据来源（全部为本地已有数据）

- ``data/history/kline/*.jsonl``           日线（前复权，2025-08-12 ~ 2026-12-14）
- ``data/history/recent/kline/*.jsonl``    近期日线（2026-11-09 ~ 2026-12-23，同源补齐）
- ``data/history/names.json`` / recent/names.json   名称（ST 5% 涨停价判定）
- ``var/research/intraday_daily.parquet``  （可选）分钟级封板质量：首封时间/开板次数

## 用法

    python -X utf8 -m scripts.build_follow_watch
    python -X utf8 -m scripts.build_follow_watch --start 2026-09-14

只读行情、只写 ``data/cache/follow_watch/days/``；不产生买卖建议。
研究口径与基准数字见 ``kagent/live/follow_watch.py`` 的 ``CALIBRATION`` 与 ``DECISIONS.md``。
"""

from __future__ import annotations

import argparse
import json
import sys
import time
from datetime import datetime
from pathlib import Path

import numpy as np
import pandas as pd

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from kagent.data.limit_rules import board_of, true_limit_pct  # noqa: E402
from kagent.live.follow_watch import CALIBRATION, DIST_PATTERNS  # noqa: E402

DEFAULT_OUT = ROOT / "data" / "cache" / "follow_watch" / "days"
START = "2026-09-14"
OLD_LAST = "2026-12-14"  # 旧 kline 的最后有效日；之后用 recent 数据
OLD_READ_FROM = "2026-07-01"  # 旧数据回看起点（给 chg_20d / 连板留足前置）


def _bucket(streak: int) -> str:
    """连板身位分档：1=首板，2=2板，3=3板，≥4=4板+。"""
    if streak <= 1:
        return "首板"
    if streak == 2:
        return "2板"
    if streak == 3:
        return "3板"
    return "4板+"


def _read_jsonl(path: Path, *, min_date: str | None = None, tail: int | None = None) -> list[dict]:
    rows: list[dict] = []
    with path.open("r", encoding="utf-8") as fh:
        lines = fh.readlines()
    if tail is not None:
        lines = lines[-tail:]
    for raw in lines:
        raw = raw.strip()
        if not raw:
            continue
        try:
            r = json.loads(raw)
        except json.JSONDecodeError:
            continue
        d = str(r.get("d") or "")
        if not d or (min_date and d < min_date):
            continue
        if r.get("c") is None or float(r.get("c") or 0) <= 0:
            continue
        rows.append(
            {
                "d": d,
                "code": path.stem,
                "o": float(r.get("o") or 0.0),
                "h": float(r.get("h") or 0.0),
                "l": float(r.get("l") or 0.0),
                "c": float(r.get("c") or 0.0),
                "v": float(r.get("v") or 0.0),
                "amount": float(r.get("amount") or 0.0),
            }
        )
    return rows


def _load_bars() -> pd.DataFrame:
    t0 = time.time()
    rows: list[dict] = []
    old_dir = ROOT / "data" / "history" / "kline"
    old_files = sorted(old_dir.glob("*.jsonl"))
    for f in old_files:
        rows.extend(_read_jsonl(f, min_date=OLD_READ_FROM, tail=170))
    print(f"[1/5] 旧日线 {len(old_files)} 只 / {len(rows)} 行（{time.time() - t0:.1f}s）", flush=True)

    recent_dir = ROOT / "data" / "history" / "recent" / "kline"
    recent_files = sorted(recent_dir.glob("*.jsonl")) if recent_dir.exists() else []
    recent_rows: list[dict] = []
    for f in recent_files:
        recent_rows.extend(_read_jsonl(f))
    print(f"[2/5] 近期日线 {len(recent_files)} 只 / {len(recent_rows)} 行（{time.time() - t0:.1f}s）", flush=True)

    df_old = pd.DataFrame(rows)
    df_recent = pd.DataFrame(recent_rows)
    if df_old.empty and df_recent.empty:
        raise SystemExit("没有日线数据：先运行 scripts.build_history_dataset / 确认 data/history 存在")
    return df_old, df_recent, recent_files


def _prepare(df: pd.DataFrame, names: dict[str, str], *, source: str) -> pd.DataFrame:
    """单一行情源内计算派生指标（前后复权基准一致，不跨源 shift）。"""
    if df.empty:
        return df
    df = df.copy()
    df["code"] = df["code"].astype(str).str.zfill(6)
    df["d"] = df["d"].astype(str)
    df = df.sort_values(["code", "d"]).reset_index(drop=True)
    df["name"] = df["code"].map(names).fillna("")
    g = df.groupby("code", sort=False)
    df["prev_close"] = g["c"].shift(1)
    df["chg"] = df["c"] / df["prev_close"] - 1
    df["high_chg"] = df["h"] / df["prev_close"] - 1
    df["upper_shadow"] = (df["h"] - np.maximum(df["o"], df["c"])) / df["prev_close"]
    df["v_ma5"] = g["v"].transform(lambda s: s.shift(1).rolling(5, min_periods=3).mean())
    df["vol_ratio"] = df["v"] / df["v_ma5"]
    df["chg_20d"] = g["c"].transform(lambda s: s / s.shift(20) - 1)

    pcts = np.array([true_limit_pct(c, n) for c, n in zip(df["code"], df["name"])], dtype=float)
    df["lim_pct"] = pcts
    df["limit_price"] = (df["prev_close"] * (1 + pcts)).round(2)
    df["down_price"] = (df["prev_close"] * (1 - pcts)).round(2)
    tol = 0.005
    # 涨停判定（修正口径，与 C-0001 终稿 §3.4 同向）：
    #  - ST 主板：收盘达 5% 涨停价且 chg≤5.5%，或收盘达 10% 涨停价 → 才算涨停
    #    （用当前名称给历史行套 ST 5% 会把 7% 之类既非 5% 也非 10% 的行误判为涨停）
    #  - 其余板块：按取整涨停价，剔除 chg 超名义涨幅 5pp 以上的异常行
    #  - 炸板：最高价触及涨停价且收盘未封 —— 不要求 chg>0（"高开炸板回绿"也算）
    df["is_st"] = df["name"].str.upper().str.contains("ST")
    df["board"] = df["code"].map(board_of)
    st_main = (df["is_st"] & (df["board"] == "MAIN")).to_numpy()
    p5 = (df["prev_close"] * 1.05).round(2)
    p10 = (df["prev_close"] * 1.10).round(2)
    std_lu = ((df["c"] >= df["limit_price"] - tol) & (df["chg"] > 0)).to_numpy()
    st_lu = (((df["c"] >= p5 - tol) & (df["chg"] <= 0.055)) | (df["c"] >= p10 - tol)).to_numpy()
    over = (df["chg"] > (df["lim_pct"] + 0.05)).to_numpy()
    valid_prev = df["prev_close"].notna().to_numpy()
    is_lu = np.where(st_main, st_lu, std_lu & ~over) & valid_prev
    touched_std = (df["h"] >= df["limit_price"] - tol).to_numpy() & ~over & ~(
        (df["high_chg"] > df["lim_pct"] + 0.05).to_numpy()
    )
    touched = np.where(st_main, False, touched_std) & valid_prev
    df["is_lu"] = is_lu
    df["touched"] = touched
    df["broken"] = df["touched"] & ~df["is_lu"]
    df["one_word"] = df["is_lu"] & (df["h"] <= df["c"] + tol) & (df["l"] >= df["c"] - tol)
    df["is_ld"] = (df["c"] <= df["down_price"] + tol) & (df["chg"] < 0) & df["prev_close"].notna()

    # 连板数（同一数据源内从第一行起算；旧源从 7 月起、近期源从 11-09 起，足够覆盖窗口）
    lu = df["is_lu"].to_numpy()
    code_arr = df["code"].to_numpy()
    streak = np.zeros(len(df), dtype=np.int32)
    for i in range(len(df)):
        if lu[i]:
            streak[i] = streak[i - 1] + 1 if (i > 0 and code_arr[i] == code_arr[i - 1]) else 1
    df["lu_streak"] = streak
    df["source"] = source
    return df


def _load_quality(lu_map: dict[str, dict[str, float]]) -> dict[tuple[str, str], dict]:
    """分钟级封板质量：首封时间 / 开板次数（从 data/intraday/<date>.parquet 现算）。

    仅对当日**涨停**的股票计算：把分钟收盘价 ≥ 涨停价（= 当日收盘价，官方涨停）
    看作"在板上"。分钟价是分钟收盘价，会漏掉部分盘中触板（研究口径：touched
    召回 93.4%、炸板召回 79.6%），因此质量标签属探索性；无法计算则缺省（None），
    不编造。不用 var/research 的缓存：那份用固定涨跌幅算涨停价，ST 10% 场景会错。
    """
    out: dict[tuple[str, str], dict] = {}
    day_dir = ROOT / "data" / "intraday"
    if not day_dir.exists():
        return out
    for d, lims in lu_map.items():
        path = day_dir / f"{d}.parquet"
        if not path.exists():
            continue
        try:
            raw = pd.read_parquet(path, columns=["time", "price", "symbol_key"])
        except Exception:  # noqa: BLE001 - 单日失败不阻塞
            continue
        raw["code"] = raw["symbol_key"].astype(str).str.split(".").str[-1].str.zfill(6)
        raw = raw[raw["code"].isin(lims)]
        if raw.empty:
            continue
        for code, g in raw.groupby("code", sort=False):
            g = g.sort_values("time")
            at = (g["price"].astype(float) >= float(lims[code]) - 0.005).to_numpy()
            if not at.any():
                continue
            idx = int(at.argmax())
            first = str(g["time"].iloc[idx])[:5]
            opens = int(((at[1:] == False) & (at[:-1] == True)).sum())  # noqa: E712
            out[(d, code)] = {"first_seal": first, "open_times": opens}
    return out


def _load_official_lu() -> dict[str, set[str]]:
    """实盘归档的涨停池（data/settings/pool/limit_up_<date>.json）。

    这些文件由 live 脉冲在收盘后写入，是当日 `is_limit_up` 的官方名单；
    覆盖 2026-11-27~2026-12-23。用于**覆盖**日线重算的涨停判定（ST 名称变化 /
    取整边界 / 北交所等场景下日线重算会有 1~3 只差异）。
    """
    out: dict[str, set[str]] = {}
    pool_dir = ROOT / "data" / "settings" / "pool"
    if not pool_dir.exists():
        return out
    for p in sorted(pool_dir.glob("limit_up_*.json")):
        date = p.stem[len("limit_up_") :]
        if len(date) != 10:
            continue
        try:
            items = json.loads(p.read_text(encoding="utf-8")).get("items") or []
        except Exception:  # noqa: BLE001
            continue
        codes = {str(it.get("code") or "").zfill(6) for it in items if it.get("code")}
        if codes:
            out[date] = codes
    return out


def _hhmm(minute_of_day: int | None) -> str | None:
    if minute_of_day is None:
        return None
    try:
        m = int(minute_of_day)
    except (TypeError, ValueError):
        return None
    if m < 0 or m > 23 * 60 + 59:
        return None
    return f"{m // 60:02d}:{m % 60:02d}"


def _round(v, nd: int = 3):
    try:
        f = float(v)
    except (TypeError, ValueError):
        return None
    if not np.isfinite(f):
        return None
    return round(f, nd)


def _seal_items(day: pd.DataFrame, quality: dict[tuple[str, str], dict]) -> list[dict]:
    lu = day[day["is_lu"]].copy()
    if lu.empty:
        return []
    items: list[dict] = []
    for r in lu.itertuples(index=False):
        streak = int(r.lu_streak)
        bucket = _bucket(streak)
        one_word = bool(r.one_word)
        q = quality.get((r.d, r.code), {})
        first_seal_q = q.get("first_seal")
        n_opens = q.get("open_times")
        quality_label = None
        if one_word:
            quality_label = "一字"
        elif first_seal_q is not None and not one_word:
            quality_label = "未开板" if (n_opens is None or n_opens == 0) else "开板回封"
        first_seal = "09:30" if one_word else first_seal_q
        ref_rate = float(CALIBRATION["seal"]["一字"]) if one_word else float(CALIBRATION["seal_ex_one"][bucket])
        if one_word:
            ref_label = f"一字 {ref_rate:.1f}% · 买不到"
        else:
            ref_label = f"剔一字·{bucket} {ref_rate:.1f}%"
        tags: list[str] = []
        if one_word:
            tags.append("一字·不可买")
        if quality_label == "开板回封":
            tags.append("开板回封")
        if first_seal and first_seal >= "14:30":
            tags.append("尾盘封板")
        if r.chg_20d is not None and not pd.isna(r.chg_20d) and r.chg_20d >= 0.20:
            tags.append("20日高位")
        if r.vol_ratio is not None and not pd.isna(r.vol_ratio) and r.vol_ratio >= 2:
            tags.append("放量")
        items.append(
            {
                "code": r.code,
                "name": r.name,
                "streak": streak,
                "bucket": bucket,
                "one_word": one_word,
                "quality": quality_label,
                "first_seal": first_seal,
                "open_times": None if (n_opens is None or one_word) else int(n_opens),
                "chg_pct": _round(r.chg * 100, 2),
                "amount_yi": _round(r.amount / 1e8, 2),
                "vol_ratio": _round(r.vol_ratio, 2),
                "chg_20d_pct": _round((r.chg_20d * 100) if r.chg_20d is not None and not pd.isna(r.chg_20d) else None, 2),
                "ref_rate": round(ref_rate, 2),
                "ref_label": ref_label,
                "tags": tags,
            }
        )
    items.sort(key=lambda x: (-x["streak"], 0 if x["one_word"] else 1, x["first_seal"] or "99:99", -x["amount_yi"]))
    return items


def _dist_masks(day: pd.DataFrame) -> dict[str, pd.Series]:
    not_lu = ~day["is_lu"]
    m = {
        "炸板": day["broken"],
        "长上影": not_lu & (day["upper_shadow"] >= 0.02) & (day["high_chg"] >= 0.05),
        "长上影+放量": not_lu & (day["upper_shadow"] >= 0.02) & (day["high_chg"] >= 0.05) & (day["vol_ratio"] >= 1.5),
        "放量滞涨": not_lu & (day["vol_ratio"] >= 2.0) & (day["chg"].abs() < 0.02),
        "冲高回落≥3%": not_lu & (day["high_chg"] >= 0.05) & ((day["h"] - day["c"]) / day["h"] >= 0.03),
        "高位放量阴线": not_lu & (day["chg_20d"] >= 0.20) & (day["vol_ratio"] >= 1.5) & (day["chg"] < 0),
    }
    return m


def _dist_items(day: pd.DataFrame) -> tuple[list[dict], dict[str, int]]:
    masks = _dist_masks(day)
    counts = {k: int(v.sum()) for k, v in masks.items()}
    hit = np.zeros(len(day), dtype=bool)
    for v in masks.values():
        hit |= v.to_numpy()
    mask_np = {k: v.to_numpy() for k, v in masks.items()}
    hit_idx = np.flatnonzero(hit)
    sub = day.iloc[hit_idx]
    items: list[dict] = []
    for pos, r in enumerate(sub.itertuples(index=False)):
        i = hit_idx[pos]
        pats = [k for k in DIST_PATTERNS if bool(mask_np[k][i])]
        rates = [CALIBRATION["dist"][k] for k in pats]
        items.append(
            {
                "code": r.code,
                "name": r.name,
                "patterns": pats,
                "chg_pct": _round(r.chg * 100, 2),
                "high_chg_pct": _round(r.high_chg * 100, 2),
                "upper_shadow_pct": _round(r.upper_shadow * 100, 2),
                "vol_ratio": _round(r.vol_ratio, 2),
                "chg_20d_pct": _round((r.chg_20d * 100) if r.chg_20d is not None and not pd.isna(r.chg_20d) else None, 2),
                "amount_yi": _round(r.amount / 1e8, 2),
                "ref_rate": round(min(rates), 2),
                "ref_rate_hi": round(max(rates), 2),
                "ref_label": (
                    f"{min(rates):.1f}%" if min(rates) == max(rates) else f"{min(rates):.1f}–{max(rates):.1f}%"
                ),
            }
        )
    items.sort(key=lambda x: (-len(x["patterns"]), 0 if "炸板" in x["patterns"] else 1, -(x["amount_yi"] or 0)))
    return items, counts


def _market_summary(day: pd.DataFrame) -> dict:
    n = len(day)
    lu = int(day["is_lu"].sum())
    broken = int(day["broken"].sum())
    prev = day["prev_close"]
    gap = day["o"] / prev - 1
    o2c = day["c"] / day["o"] - 1
    gap_pos = gap > 0
    gap_n = int((prev.notna() & (day["o"] > 0)).sum())
    return {
        "n": n,
        "limit_up": lu,
        "fail_limit": broken,
        "touched": lu + broken,
        "fail_rate": round(broken / (lu + broken), 4) if (lu + broken) else None,
        "max_streak": int(day["lu_streak"].max()),
        "up_ratio": round(float((day["chg"] > 0).mean()), 4),
        "median_chg_pct": _round(day["chg"].median() * 100, 2),
        "amount_yi": _round(day["amount"].sum() / 1e8, 1),
        # 同日大盘基准：次日（本日）高开率 & "高开股的低走率"——解释「条件高开低走」时用
        "gap_up_rate": round(float(gap_pos.sum() / gap_n), 4) if gap_n else None,
        "gap_pos_fade_rate": round(float((o2c[gap_pos] < 0).mean()), 4) if gap_pos.any() else None,
    }


def _outcome_lookup(day: pd.DataFrame) -> dict[str, dict]:
    out: dict[str, dict] = {}
    for r in day.itertuples(index=False):
        prev = r.prev_close
        gap = None if (prev is None or pd.isna(prev) or prev <= 0) else (r.o / prev - 1) * 100
        out[r.code] = {
            "gap_pct": _round(gap, 2),
            "o2c_pct": _round((r.c / r.o - 1) * 100, 2) if r.o else None,
            "chg_pct": _round(r.chg * 100, 2),
            "is_lu": bool(r.is_lu),
        }
    return out


def _verify(prev_day: dict | None, today_day: pd.DataFrame) -> dict | None:
    """上一交易日的两张名单 → 今天实际兑现。"""
    if not prev_day:
        return None
    out = _outcome_lookup(today_day)
    seal = prev_day.get("seal") or []
    dist = prev_day.get("dist") or []

    def _agg(items: list[dict], kind: str) -> dict | None:
        matched = []
        for it in items:
            o = out.get(it["code"])
            if o is None or o.get("gap_pct") is None:
                continue
            matched.append((it, o))
        if not matched:
            return None
        gaps = [o["gap_pct"] for _, o in matched]
        o2cs = [o["o2c_pct"] for _, o in matched if o["o2c_pct"] is not None]
        chgs = [o["chg_pct"] for _, o in matched if o["chg_pct"] is not None]
        gapups = [g for g in gaps if g > 0]
        lu_n = sum(1 for _, o in matched if o["is_lu"])
        fade = sum(1 for _, o in matched if (o["gap_pct"] or 0) > 0 and (o["o2c_pct"] or 0) < 0)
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
            "ref_source": kind,
        }

    lu_agg = _agg(seal, "seal")
    dist_agg = _agg(dist, "dist")
    if lu_agg is None and dist_agg is None:
        return None
    lu_items = None
    if seal:
        lu_items = []
        for it in seal:
            o = out.get(it["code"])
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


def build(days_out: Path, start: str) -> dict:
    df_old, df_recent, recent_files = _load_bars()
    names: dict[str, str] = {}
    for p in (ROOT / "data" / "history" / "names.json", ROOT / "data" / "history" / "recent" / "names.json"):
        if p.exists():
            try:
                names.update(json.loads(p.read_text(encoding="utf-8")))
            except Exception:  # noqa: BLE001
                pass

    old = _prepare(df_old, names, source="old") if not df_old.empty else df_old
    recent = _prepare(df_recent, names, source="recent") if not df_recent.empty else df_recent
    if isinstance(old, pd.DataFrame) and not old.empty:
        old = old[(old["d"] >= start) & (old["d"] <= OLD_LAST)].copy()
    if isinstance(recent, pd.DataFrame) and not recent.empty:
        recent = recent[recent["d"] > OLD_LAST].copy()
    # 旧源缺 12-15 后的数据 → 用 recent 补齐；若旧源本身已含 12-15 后数据则以旧源为准
    frames = [x for x in (old, recent) if isinstance(x, pd.DataFrame) and not x.empty]
    if not frames:
        raise SystemExit("没有可用于构建的行情数据")
    panel = pd.concat(frames, ignore_index=True)
    panel = panel[panel["d"] >= start].copy()
    # 涨停池以 live 归档为准（有则覆盖），并重算炸板/一字/连板
    official = _load_official_lu()
    if official:
        panel["is_lu"] = [
            (code in official[d]) if d in official else bool(lu)
            for d, code, lu in zip(panel["d"], panel["code"], panel["is_lu"])
        ]
        tol = 0.005
        panel["broken"] = panel["touched"] & ~panel["is_lu"]
        panel["one_word"] = (
            panel["is_lu"] & (panel["h"] <= panel["c"] + tol) & (panel["l"] >= panel["c"] - tol)
        )
        # 重算连板（覆盖后 is_lu 变了）
        panel = panel.sort_values(["code", "d"]).reset_index(drop=True)
        lu_arr = panel["is_lu"].to_numpy()
        code_arr = panel["code"].to_numpy()
        streak = np.zeros(len(panel), dtype=np.int32)
        for i in range(len(panel)):
            if lu_arr[i]:
                streak[i] = streak[i - 1] + 1 if (i > 0 and code_arr[i] == code_arr[i - 1]) else 1
        panel["lu_streak"] = streak
        print(f"    已用 live 涨停池覆盖 {len([d for d in panel['d'].unique() if d in official])} 个交易日", flush=True)

    # 封板质量：分钟数据（仅涨停股）。从原图算，不用固定涨跌幅的缓存。
    lu_map: dict[str, dict[str, float]] = {}
    for r in panel[panel["is_lu"]].itertuples(index=False):
        lu_map.setdefault(r.d, {})[r.code] = float(r.c)
    quality = _load_quality(lu_map)
    print(f"[3/5] 分钟封板质量覆盖 {len(quality)} 只涨停（{len(lu_map)} 日）", flush=True)
    dates = sorted(panel["d"].unique())
    print(f"[3/5] 窗口 {dates[0]} ~ {dates[-1]}（{len(dates)} 日），参与构建 {len(panel)} 行", flush=True)

    days_out.mkdir(parents=True, exist_ok=True)
    built: dict[str, dict] = {}
    prev_day: dict | None = None
    for d in dates:
        day = panel[panel["d"] == d].copy()
        if day.empty:
            continue
        seal = _seal_items(day, quality)
        dist, counts = _dist_items(day)
        doc = {
            "date": d,
            "built_at": datetime.now().isoformat(timespec="seconds"),
            "source": "official-daily",
            "calibration_version": CALIBRATION["study"],
            "market": _market_summary(day),
            "seal": seal,
            "dist": dist,
            "dist_counts": counts,
            "verify": _verify(prev_day, day),
        }
        built[d] = doc
        prev_day = doc

    for d, doc in built.items():
        (days_out / f"{d}.json").write_text(
            json.dumps(doc, ensure_ascii=False, separators=(",", ":")), encoding="utf-8"
        )
    latest = dates[-1]
    print(f"[4/5] 已写 {len(built)} 个交易日 → {days_out}", flush=True)
    m = built[latest]["market"]
    print(
        f"[5/5] 最新 {latest}：涨停 {m['limit_up']} · 炸板 {m['fail_limit']} · 最高板 {m['max_streak']} · "
        f"封死 {len(built[latest]['seal'])} 只 · 代理 {len(built[latest]['dist'])} 只",
        flush=True,
    )
    return {"dates": dates, "latest": latest}


def main() -> None:
    ap = argparse.ArgumentParser(description="构建跟风观察板每日归档")
    ap.add_argument("--start", default=START, help="起始交易日 YYYY-MM-DD")
    ap.add_argument("--out", default=str(DEFAULT_OUT), help="输出目录")
    args = ap.parse_args()
    t0 = time.time()
    info = build(Path(args.out), args.start)
    print(f"完成：{len(info['dates'])} 日（{info['dates'][0]} ~ {info['latest']}），耗时 {time.time() - t0:.1f}s")


if __name__ == "__main__":
    main()
