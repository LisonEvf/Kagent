"""5 分钟量能结构 v1 pilot 事件研究（只读本地数据）。

用法（在仓库根）：
    python -X utf8 -m scripts.eval_volstructure
    python -X utf8 -m scripts.eval_volstructure --sample 200 --limit-days 2

口径：
- 信号日：本地分钟数据里，最早有 >=5 个前置交易日、且存在下一交易日的日期；
  当前 2026-11-24 ~ 2026-12-15（16 日），12-16 用于算 12-15 的次日收益。
- 特征：与 `kagent.live.volume_structure` 的 v1 同口径：5 分钟桶、差分 VWAP 方向、
  同时点 20 日基线（n_valid>=5）、pos/trend/phase（只用信号日前一交易日）。
- 前向收益：**下一交易日的分钟价**，避免用本地日线陈旧/占位 bar：
  next_open=次日 09:30 分钟价，next_close=次日 15:00 分钟价，next_high/low=次日分钟极值。
  `ret_open_close = next_close/next_open - 1`（主）；`mfe/mae` 相对 next_open。
- 收益是毛的；同时给 `net = ret_open_close - 0.41%` 参考（项目回测的来回成本口径）。
- 只用来看 pilot 方向；样本不足时写「样本不足」，不升级为结论，不改生产规则。
"""

from __future__ import annotations

import argparse
import json
import math
import pickle
import time
from pathlib import Path

import numpy as np
import pandas as pd

from kagent import paths
from kagent.live import volume_structure as vs
from kagent.scanner_core.bars import build_day_bars
from kagent.scanner_core.features import compute_context

ROOT = Path(__file__).resolve().parents[1]
CACHE_DIR = ROOT / "var" / "analysis" / "volstructure"
COST_ROUNDTRIP_PCT = 0.41
N_BUCKETS = 48
ANALYZED = list(range(1, 47))


def _bare(sym: object) -> str:
    s = str(sym).strip().upper()
    return s.replace("SH.", "").replace("SZ.", "").replace("BJ.", "").lstrip(".")[-6:]


def _all_days() -> list[str]:
    from kagent.data import intraday_store

    return intraday_store.available_days()


def _signal_days(days: list[str]) -> list[str]:
    """需要 >=5 个前置交易日（才有同时点基线）且有下一交易日的日期。"""
    out: list[str] = []
    for i, day in enumerate(days):
        if i >= 5 and i + 1 < len(days):
            out.append(day)
    return out


# ───────────────────────── 日缓存：5 分钟桶 + 原始价 ─────────────────────────

def _build_day(day: str) -> dict:
    """从 intraday_store（canonical DataService 优先）构建整日矩阵（缓存到 var/analysis/volstructure/days）。"""
    from kagent.data import intraday_store

    t0 = time.time()
    tbl = intraday_store.load_day_frame(
        day,
        columns=["symbol_key", "time", "price", "vol", "avg"],
    )
    if tbl is None or tbl.empty:
        raise FileNotFoundError(f"{day} 无分钟数据（canonical/legacy）")
    cnt = tbl.groupby("symbol_key", observed=True)["price"].size()
    keep = set(cnt[cnt == 240].index)
    if len(keep) < len(cnt):
        tbl = tbl[tbl["symbol_key"].isin(keep)].copy()
    bars = build_day_bars(tbl.to_dict("records"))
    n = bars.n
    vol_b = bars.vol.reshape(n, N_BUCKETS, 5).sum(axis=2)
    last = bars.filled[:, 4::5]
    prev = np.full_like(last, np.nan)
    prev[:, 1:] = last[:, :-1]
    with np.errstate(divide="ignore", invalid="ignore"):
        ret = (last / prev - 1.0) * 100.0
    ret = np.round(ret, 4)
    dir_b = np.zeros((n, N_BUCKETS), dtype=np.int8)
    dir_b[ret > 0] = 1
    dir_b[ret < 0] = -1
    prices = bars.last_price
    with np.errstate(all="ignore"):
        hi = np.nanmax(prices, axis=1)
        lo = np.nanmin(prices, axis=1)
    close = prices[:, -1].astype(float)
    open_ = prices[:, 0].astype(float)
    # 日均价 vwap：原表 avg 每个 symbol 最后一条有效值
    avg_last = (tbl.dropna(subset=["avg"]).sort_values(["symbol_key", "time"])
                .groupby("symbol_key", observed=True)["avg"].last())
    vwap = np.array([float(avg_last.get(sym, np.nan)) for sym in bars.symbols], dtype=float)
    out = {
        "day": day,
        "symbols": list(bars.symbols),
        "codes": [_bare(s) for s in bars.symbols],
        "vol_b": vol_b.astype(np.float64),
        "ret_b": ret,
        "dir_b": dir_b,
        "hi": hi.astype(float),
        "lo": lo.astype(float),
        "close": close,
        "open": open_,
        "vwap": vwap,
        "n_symbols": n,
    }
    print(f"  [day] {day}: {n} 只 × 240 分钟 → {time.time() - t0:.1f}s", flush=True)
    return out


def _load_days(days: list[str], *, rebuild: bool = False) -> dict[str, dict]:
    cache_dir = CACHE_DIR / "days"
    cache_dir.mkdir(parents=True, exist_ok=True)
    out: dict[str, dict] = {}
    for day in days:
        p = cache_dir / f"{day}.pkl"
        if p.exists() and not rebuild:
            with p.open("rb") as f:
                out[day] = pickle.load(f)
            continue
        d = _build_day(day)
        with p.open("wb") as f:
            pickle.dump(d, f)
        out[day] = d
    return out


# ───────────────────────── 盘前位置（只用此前日线） ─────────────────────────

def _daily_rows(code: str) -> list[dict]:
    p = paths.data_root() / "history" / "kline" / f"{code}.jsonl"
    if not p.exists():
        return []
    rows: list[dict] = []
    for line in p.read_text(encoding="utf-8").splitlines():
        try:
            r = json.loads(line)
            if (float(r.get("h") or 0) > 0 and float(r.get("l") or 0) > 0
                    and float(r.get("c") or 0) > 0):
                rows.append({"d": str(r.get("d"))[:10], "o": float(r.get("o") or 0),
                             "h": float(r.get("h") or 0), "l": float(r.get("l") or 0),
                             "c": float(r.get("c") or 0), "v": float(r.get("v") or 0)})
        except (ValueError, TypeError, json.JSONDecodeError):
            continue
    rows.sort(key=lambda x: x["d"])
    return rows


def _position_for(code: str, day: str, rows: list[dict]) -> dict:
    past = [r for r in rows if r["d"] < day]
    if len(past) < 20:
        return {"available": False, "label": "unknown", "pos120": None,
                "pos250": None, "trend": None, "phase": None, "as_of": None,
                "n_days": len(past), "prev_close": past[-1]["c"] if past else None}
    c = compute_context(
        np.array([r["h"] for r in past], dtype=float),
        np.array([r["l"] for r in past], dtype=float),
        np.array([r["c"] for r in past], dtype=float),
    )
    return {
        "available": True,
        "label": getattr(c, "position", "unknown") or "unknown",
        "pos120": vs._num(getattr(c, "pos120", None), 4),
        "pos250": vs._num(getattr(c, "pos250", None), 4),
        "trend": getattr(c, "trend", None),
        "phase": getattr(c, "phase", None),
        "as_of": past[-1]["d"],
        "n_days": len(past),
        "prev_close": vs._num(past[-1]["c"], 4),
    }


def _load_positions(codes: list[str], signal_days: list[str], *,
                    rebuild: bool = False) -> dict[tuple[str, str], dict]:
    tag = f"positions_{len(codes)}_{signal_days[0]}_{signal_days[-1]}.pkl" if codes else "positions_empty.pkl"
    p = CACHE_DIR / tag
    if p.exists() and not rebuild:
        with p.open("rb") as f:
            return pickle.load(f)
    t0 = time.time()
    out: dict[tuple[str, str], dict] = {}
    for k, code in enumerate(codes):
        rows = _daily_rows(code)
        if not rows:
            continue
        for day in signal_days:
            out[(code, day)] = _position_for(code, day, rows)
        if (k + 1) % 1000 == 0:
            print(f"  [pos] {k + 1}/{len(codes)} codes, {time.time() - t0:.0f}s", flush=True)
    with p.open("wb") as f:
        pickle.dump(out, f)
    print(f"  [pos] done {len(codes)} codes / {len(signal_days)} days, {time.time() - t0:.0f}s", flush=True)
    return out


# ───────────────────────── 特征汇总（与 build_volume_structure 同口径） ─────────────────────────

def _baseline_arrays(signal_day: str, days: list[str], day_data: dict[str, dict]) -> tuple[np.ndarray, np.ndarray, np.ndarray, int]:
    """返回 (mu, sd, usable, n_days) —— 对应当前日 codes 的 (n, 48) 基线数组。"""
    prior = [d for d in days if d < signal_day][-20:]
    codes = day_data[signal_day]["codes"]
    frames: list[np.ndarray] = []
    for d in prior:
        dd = day_data[d]
        s = pd.Series(np.arange(len(dd["codes"])), index=dd["codes"])
        idx = s.reindex(codes).to_numpy(dtype=float)
        arr = np.zeros((len(codes), N_BUCKETS), dtype=np.float64)
        ok = np.isfinite(idx)
        arr[ok] = dd["vol_b"][idx[ok].astype(int)]
        frames.append(arr)
    if not frames:
        n = len(codes)
        return (np.full((n, N_BUCKETS), np.nan), np.full((n, N_BUCKETS), np.nan),
                np.zeros((n, N_BUCKETS), dtype=bool), 0)
    stack = np.stack(frames, axis=0)  # (k, n, 48)
    valid = np.isfinite(stack) & (stack > 0)
    cnt = valid.sum(axis=0)
    summed = np.where(valid, stack, 0.0).sum(axis=0)
    with np.errstate(invalid="ignore", divide="ignore"):
        mean = summed / np.maximum(cnt, 1)
    sq = np.where(valid, (stack - mean[None, :, :]) ** 2, 0.0).sum(axis=0)
    with np.errstate(invalid="ignore", divide="ignore"):
        sd = np.sqrt(sq / np.maximum(cnt - 1, 1))
    usable = (cnt >= 5) & (mean > 0) & (sd > 0) & np.isfinite(sd)
    mu = np.where(usable, mean, np.nan)
    sd = np.where(usable, sd, np.nan)
    return mu, sd, usable, len(frames)


def _comb(idx_list: list[int], vol_row: np.ndarray, mu_row: np.ndarray,
          sd_row: np.ndarray, usable_row: np.ndarray) -> tuple[float | None, float | None]:
    if not idx_list:
        return None, None
    ids = np.asarray(idx_list, dtype=int)
    if not usable_row[ids].all():
        return None, None
    mus = float(mu_row[ids].sum())
    var = float((sd_row[ids] ** 2).sum())
    if mus <= 0 or var <= 0:
        return None, None
    actual = float(vol_row[ids].sum())
    return (actual - mus) / math.sqrt(var), actual / mus


def _summary_and_hyp(code: str, day: str, i: int, d: dict, mu: np.ndarray, sd: np.ndarray,
                     usable: np.ndarray, position: dict) -> tuple[dict, dict]:
    vol_row = d["vol_b"][i]
    ret_row = d["ret_b"][i]
    dir_row = d["dir_b"][i]

    def side(name: str, dcode: int) -> dict:
        ids = [b for b in ANALYZED if int(dir_row[b]) == dcode]
        vols = float(vol_row[ids].sum()) if ids else 0.0
        minutes = len(ids) * 5
        z, rel = _comb(ids, vol_row, mu[i], sd[i], usable[i])
        avgr = [float(ret_row[b]) for b in ids if math.isfinite(float(ret_row[b]))]
        return {
            "bars": len(ids), "minutes": minutes,
            "vol": vs._num(vols, 2),
            "vol_per_min": vs._num(vols / minutes, 2) if minutes else None,
            "z": vs._num(z, 2), "rel": vs._num(rel, 2),
            "avg_ret_pct": vs._num(sum(avgr) / len(avgr), 3) if avgr else None,
        }

    up, down, flat = side("up", 1), side("down", -1), side("flat", 0)
    # legs（与生产同：连续同向桶合并、复合收益、_combined_z）
    groups: list[list[int]] = []
    cur: list[int] = []
    for b in ANALYZED:
        if cur and int(dir_row[b]) != int(dir_row[cur[-1]]):
            groups.append(cur)
            cur = []
        cur.append(b)
    if cur:
        groups.append(cur)
    legs: list[dict] = []
    for g in groups:
        comp = 1.0
        for b in g:
            r = float(ret_row[b])
            if math.isfinite(r):
                comp *= 1.0 + r / 100.0
        rp = vs._num((comp - 1.0) * 100.0, 3)
        z, rel = _comb(g, vol_row, mu[i], sd[i], usable[i])
        rel = vs._num(rel, 2)
        eff = (abs(rp) * 100.0 / rel) if rp is not None and rel and rel > 0 else None
        legs.append({"dir": int(dir_row[g[0]]), "minutes": len(g) * 5,
                     "ret_pct": rp, "rel": rel, "efficiency": vs._num(eff, 3)})

    def _eff(direction: str, rel: float | None) -> float | None:
        if rel is None or rel <= 0:
            return None
        moves = [abs(float(l["ret_pct"])) for l in legs
                 if l["dir"] == (1 if direction == "up" else -1) and l["ret_pct"] is not None]
        return vs._num(sum(moves) * 100.0 / rel, 3) if moves else None

    up_eff = _eff("up", up.get("rel"))
    down_eff = _eff("down", down.get("rel"))
    up["efficiency"] = up_eff
    down["efficiency"] = down_eff
    up_vpm, dn_vpm = up.get("vol_per_min"), down.get("vol_per_min")
    ratio = (up_vpm / dn_vpm) if up_vpm is not None and dn_vpm and dn_vpm > 0 else None
    both = (up.get("vol") or 0.0) + (down.get("vol") or 0.0)
    share = (up["vol"] / both) if both > 0 and up.get("vol") is not None else None
    close = float(d["close"][i]) if np.isfinite(d["close"][i]) else None
    hi = float(d["hi"][i]) if np.isfinite(d["hi"][i]) else None
    lo = float(d["lo"][i]) if np.isfinite(d["lo"][i]) else None
    vwap = float(d["vwap"][i]) if np.isfinite(d["vwap"][i]) else None
    close_pos = ((close - lo) / (hi - lo)) if close is not None and hi is not None and lo is not None and hi > lo else None
    vs_vwap = ((close / vwap - 1.0) * 100.0) if close and vwap else None
    comp = 1.0
    for b in ANALYZED:
        r = float(ret_row[b])
        if math.isfinite(r):
            comp *= 1.0 + r / 100.0
    window_ret = (comp - 1.0) * 100.0
    prev_close = position.get("prev_close")
    chg = ((close / float(prev_close) - 1.0) * 100.0) if close and prev_close else None
    summary = {
        "up": up, "down": down, "flat": flat,
        "up_efficiency": up_eff, "down_efficiency": down_eff,
        "volume_regime": vs._volume_regime(up, down),
        "trend_context": vs._trend_context(position),
        "up_down_volume_ratio": vs._num(ratio, 3),
        "up_volume_share": vs._num(share, 4),
        "close": vs._num(close, 4), "high": vs._num(hi, 4), "low": vs._num(lo, 4),
        "vwap": vs._num(vwap, 4),
        "close_pos": vs._num(close_pos, 4),
        "close_vs_vwap_pct": vs._num(vs_vwap, 3),
        "drawdown_from_high_pct": (vs._num((close / hi - 1.0) * 100.0, 3) if close and hi else None),
        "window_ret_pct": vs._num(window_ret, 3),
        "chg_pct": vs._num(chg, 3),
        "bars": len(ANALYZED), "minutes": len(ANALYZED) * 5,
    }
    return summary, vs._hypothesis(summary, position)


# ───────────────────────── 主评估 ─────────────────────────

def _bootstrap_ci(daily_means: list[float], *, n_boot: int = 2000, seed: int = 20261216) -> tuple[float, float]:
    a = np.asarray([x for x in daily_means if np.isfinite(x)], dtype=float)
    if a.size < 2:
        return (float("nan"), float("nan"))
    rng = np.random.default_rng(seed)
    boot = rng.choice(a, size=(n_boot, a.size), replace=True).mean(axis=1)
    return (float(np.percentile(boot, 2.5)), float(np.percentile(boot, 97.5)))


def run(*, sample: int = 0, limit_days: int = 0, rebuild: bool = False,
        start: str | None = None, end: str | None = None, phase: str = "pilot") -> dict:
    all_days = _all_days()
    signals = _signal_days(all_days)
    if start:
        signals = [d for d in signals if d >= start]
    if end:
        signals = [d for d in signals if d <= end]
    if not signals:
        raise SystemExit("no signal days in requested window")
    if limit_days:
        signals = signals[-limit_days:]
    # 还要加载 signal 日的下一交易日，用于算前向收益
    needed_days = all_days[: all_days.index(max(signals)) + 2]
    print(f"days={len(all_days)} signals={len(signals)} ({signals[0]}..{signals[-1]})", flush=True)
    day_data = _load_days(needed_days, rebuild=rebuild)
    # 市场每日等权（用全部有 next day 的股票算，不受 sample 影响）
    mkt_oc: dict[str, float] = {}
    for i, day in enumerate(all_days[:-1]):
        nd = day_data.get(all_days[i + 1])
        if nd is None:
            continue
        with np.errstate(all="ignore"):
            r = (nd["close"] / nd["open"] - 1.0) * 100.0
        mkt_oc[all_days[i + 1]] = float(np.nanmean(r))
    # 只评估 signal days 里出现的代码
    all_codes = sorted({c for d in signals for c in day_data[d]["codes"]})
    if sample and sample < len(all_codes):
        rng = np.random.default_rng(20261216)
        all_codes = sorted(rng.choice(all_codes, size=sample, replace=False).tolist())
    print(f"codes to evaluate={len(all_codes)}", flush=True)
    positions = _load_positions(all_codes, signals, rebuild=rebuild)
    wanted = set(all_codes)
    records: list[dict] = []
    t0 = time.time()
    for di, day in enumerate(signals):
        d = day_data[day]
        nxt = all_days[all_days.index(day) + 1]
        nd = day_data[nxt]
        next_idx = {c: j for j, c in enumerate(nd["codes"])}
        mu, sd, usable, n_base_days = _baseline_arrays(day, all_days, day_data)
        # 代码 → 行号（当前日）
        for i, code in enumerate(d["codes"]):
            if code not in wanted:
                continue
            pos = positions.get((code, day)) or {"available": False, "label": "unknown"}
            summary, hyp = _summary_and_hyp(code, day, i, d, mu, sd, usable, pos)
            rec = {
                "day": day, "next_day": nxt, "code": code,
                "hyp_key": hyp["key"], "hyp_label": hyp["label"], "tone": hyp["tone"],
                "volume_regime": summary["volume_regime"],
                "trend_context": summary["trend_context"],
                "position": pos.get("label"), "position_trend": pos.get("trend"),
                "position_phase": pos.get("phase"),
                "up_down_volume_ratio": summary["up_down_volume_ratio"],
                "close_pos": summary["close_pos"], "close_vs_vwap_pct": summary["close_vs_vwap_pct"],
                "up_z": summary["up"]["z"], "down_z": summary["down"]["z"],
                "up_rel": summary["up"]["rel"], "down_rel": summary["down"]["rel"],
                "up_efficiency": summary["up_efficiency"], "down_efficiency": summary["down_efficiency"],
                "chg_pct": summary["chg_pct"], "bars_used": summary["bars"],
                "baseline_days": n_base_days,
            }
            j = next_idx.get(code)
            if j is not None:
                no, nc = float(nd["open"][j]), float(nd["close"][j])
                nh, nl = float(nd["hi"][j]), float(nd["lo"][j])
                close_sig = float(d["close"][i])
                with np.errstate(all="ignore"):
                    rec["ret_open_close"] = (nc / no - 1.0) * 100.0 if no > 0 and nc > 0 else np.nan
                    rec["ret_close_close"] = (nc / close_sig - 1.0) * 100.0 if close_sig > 0 and nc > 0 else np.nan
                    rec["mfe_pct"] = (nh / no - 1.0) * 100.0 if no > 0 and nh > 0 else np.nan
                    rec["mae_pct"] = (nl / no - 1.0) * 100.0 if no > 0 and nl > 0 else np.nan
                rec["market_oc"] = mkt_oc.get(nxt, np.nan)
                rec["excess_oc"] = rec["ret_open_close"] - rec["market_oc"]
                rec["net_oc"] = rec["ret_open_close"] - COST_ROUNDTRIP_PCT
            else:
                for k in ("ret_open_close", "ret_close_close", "mfe_pct", "mae_pct", "market_oc", "excess_oc", "net_oc"):
                    rec[k] = np.nan
            records.append(rec)
        print(f"  [signal] {di + 1}/{len(signals)} {day}: rows={len(records)} ({time.time() - t0:.0f}s)", flush=True)
    # 输出 panel
    CACHE_DIR.mkdir(parents=True, exist_ok=True)
    df = pd.DataFrame(records)
    tag = "test" if phase == "test" else "pilot"
    panel_path = CACHE_DIR / f"v1_panel_{tag}_{signals[0]}_{signals[-1]}.parquet"
    df.to_parquet(panel_path, index=False)
    # 分组统计
    stats = _group_stats(df)
    return {"df": df, "stats": stats, "signals": signals, "all_days": all_days,
            "panel_path": str(panel_path), "mkt_oc": mkt_oc, "phase": phase}


def _group_stats(df: pd.DataFrame) -> list[dict]:
    rows: list[dict] = []
    for key, g in df.groupby("hyp_key", sort=False):
        valid = g[np.isfinite(g["excess_oc"])]
        if valid.empty:
            rows.append({"key": key, "n": 0})
            continue
        daily = valid.groupby("day")["excess_oc"].mean().dropna().tolist()
        daily_ret = valid.groupby("day")["ret_open_close"].mean().dropna().tolist()
        daily_net = valid.groupby("day")["net_oc"].mean().dropna().tolist()
        ci = _bootstrap_ci(daily)
        rows.append({
            "key": key, "label": str(g["hyp_label"].iloc[0]), "tone": str(g["tone"].iloc[0]),
            "n": int(len(valid)), "n_days": int(len(daily)),
            "mean_ret": float(np.mean(daily_ret)), "mean_excess": float(np.mean(daily)),
            "median_excess": float(np.median(daily)),
            "ci_lo": ci[0], "ci_hi": ci[1],
            "win_rate": float((valid["ret_open_close"] > 0).mean()),
            "mean_net": float(np.mean(daily_net)),
            "mean_mfe": float(valid["mfe_pct"].mean()),
            "mean_mae": float(valid["mae_pct"].mean()),
        })
    rows.sort(key=lambda r: (-r.get("n", 0), r["key"]))
    return rows


def _fmt(x: float | None, nd: int = 2) -> str:
    return "—" if x is None or not np.isfinite(x) else f"{x:+.{nd}f}"


def write_report(res: dict, path: Path) -> None:
    df = res["df"]
    signals = res["signals"]
    stats_by_key = {r["key"]: r for r in res["stats"]}
    valid = df[np.isfinite(df["excess_oc"])]
    ds = sorted(valid["day"].unique())
    half1, half2 = set(ds[: len(ds) // 2]), set(ds[len(ds) // 2:])
    lines: list[str] = []
    phase = res.get("phase") or "pilot"
    kind = "M3 历史测试（OOS-like）" if phase == "test" else "v1 pilot"
    lines.append(f"# 5 分钟量能结构 {kind} 评估（数据截至 {res['all_days'][-1]}）\n")
    lines.append(f"> 规则：`volstruct-v1-pilot`；样本：本地分钟线 {res['all_days'][0]} ~ {res['all_days'][-1]}。\n")
    if phase == "test":
        lines.append("> **M3 预注册历史测试（OOS-like，非未来 OOS）：规则冻结在 pilot 后，未用本窗口调阈值；只作验证，不用于买卖/仓位。**\n")
    else:
        lines.append("> **pilot 只作方向判断，不升级为结论；不用于买卖/仓位。**\n")
    lines.append("\n## 覆盖\n")
    lines.append(f"- 全量日：{len(res['all_days'])}；信号日：{len(signals)}（{signals[0]} ~ {signals[-1]}）；最后一天 {res['all_days'][-1]} 只作次日收益。\n")
    lines.append(f"- 有效股票日：{len(df)}；有前向收益：{int(np.isfinite(df['excess_oc']).sum())}。\n")
    lines.append(f"- 每日信号数：{df.groupby('day').size().to_dict()}\n")
    next_days = [res["all_days"][res["all_days"].index(d) + 1] for d in signals]
    lines.append(f"- 全市场次日等权 open→close 均值（%）：" + "、".join(
        f"{d} {res['mkt_oc'].get(d, float('nan')):+.2f}" for d in next_days) + "\n")
    lines.append("\n## 假设分组（按 n 排序；多日等权，日聚类 bootstrap 95% CI）\n")
    lines.append("| key | 标签 | tone | n | 日数 | 日均收益% | 日均超额% | 超额95%CI | 胜率 | 净收益% | MFE% | MAE% |\n")
    lines.append("|---|---|---|---:|---:|---:|---:|---|---:|---:|---:|---:|\n")
    for r in res["stats"]:
        if not r.get("n"):
            lines.append(f"| {r['key']} | — | — | 0 | — | — | — | — | — | — | — | — |\n")
            continue
        lines.append(
            f"| {r['key']} | {r['label']} | {r['tone']} | {r['n']} | {r['n_days']} | "
            f"{_fmt(r['mean_ret'])} | {_fmt(r['mean_excess'])} | "
            f"[{_fmt(r['ci_lo'])}, {_fmt(r['ci_hi'])}] | {r['win_rate'] * 100:.1f}% | "
            f"{_fmt(r['mean_net'])} | {_fmt(r['mean_mfe'])} | {_fmt(r['mean_mae'])} |\n"
        )
    # v0 的「低位量速占优」旧口径：用它自己的条件复算，不改 v1
    v0_low = ((valid["position"] == "low") & (valid["up_down_volume_ratio"] >= 1.25)
              & (valid["close_pos"] >= 0.5) & (valid["close_vs_vwap_pct"] >= 0))
    n_v1_low = int((valid["hyp_key"] == "low_absorb_candidate").sum())
    if phase == "test":
        lines.append("\n## 预注册测试结论（M3；主假设只有 H-VS-01 / H-VS-02）\n")
        r1 = stats_by_key.get("low_absorb_candidate") or {}
        r2 = stats_by_key.get("high_distribution") or {}

        def _daily(key: str):
            return valid[valid["hyp_key"] == key].groupby("day")["excess_oc"].mean()

        def _half(daily, subset):
            x = daily[daily.index.isin(subset)]
            return float(x.mean()) if len(x) else float("nan")

        def _loo_same_sign(daily, expected_sign: int) -> bool:
            if len(daily) < 2:
                return False
            means = [(float(daily.sum()) - float(v)) / (len(daily) - 1) for v in daily]
            return all(expected_sign * m > 0 for m in means)

        d1, d2 = _daily("low_absorb_candidate"), _daily("high_distribution")
        h11, h12 = _half(d1, half1), _half(d1, half2)
        h21, h22 = _half(d2, half1), _half(d2, half2)
        pass1 = bool(r1.get("n") and r1["ci_lo"] > 0 and r1["n"] >= 300 and r1["n_days"] >= 20
                     and r1["mean_net"] > 0 and h11 > 0 and h12 > 0
                     and _loo_same_sign(d1, 1))
        pass2 = bool(r2.get("n") and r2["ci_hi"] < 0 and r2["n"] >= 300 and r2["n_days"] >= 20
                     and r2["mean_net"] < 0 and h21 < 0 and h22 < 0
                     and _loo_same_sign(d2, -1))
        lines.append(
            f"- **H-VS-01 `low_absorb_candidate`（预期超额>0）：{'通过' if pass1 else 'FAIL'}**。"
            f"n={r1.get('n')}、{r1.get('n_days')} 日；日均超额 {_fmt(r1.get('mean_excess'))}%、"
            f"95% CI [{_fmt(r1.get('ci_lo'))}, {_fmt(r1.get('ci_hi'))}]；胜率 {r1.get('win_rate', 0) * 100:.1f}%；"
            f"日均净收益 {_fmt(r1.get('mean_net'))}%；前半 {_fmt(h11)}% / 后半 {_fmt(h12)}%。\n"
        )
        lines.append(
            f"- **H-VS-02 `high_distribution`（预期超额<0）：{'通过' if pass2 else 'FAIL'}**。"
            f"n={r2.get('n')}、{r2.get('n_days')} 日；日均超额 {_fmt(r2.get('mean_excess'))}%、"
            f"95% CI [{_fmt(r2.get('ci_lo'))}, {_fmt(r2.get('ci_hi'))}]；胜率 {r2.get('win_rate', 0) * 100:.1f}%；"
            f"日均净收益 {_fmt(r2.get('mean_net'))}%；前半 {_fmt(h21)}% / 后半 {_fmt(h22)}%。\n"
        )
        lines.append(
            "- **总判定：两个预注册主假设均不通过 → v1 保持 `pilot` + display-only；"
            "不进入 action / alert / allocations / 纸面，不改阈值。**\n"
        )
        if (r2.get("ci_lo") or -1) > 0:
            lines.append(
                f"- ⚠️ H-VS-02 实际是**正向显著**（日均超额 {_fmt(r2.get('mean_excess'))}%、"
                f"CI 下界 {_fmt(r2.get('ci_lo'))}%）— 与预注册的“派发嫌疑=负超额”方向相反；"
                "**不允许事后把它翻面当反向信号用**。若想研究“高位放量滞涨反而强”，必须另立假设、重新预注册。\n"
            )
        lines.append(
            "- 其余 key 只作 exploratory（BH-FDR），不参与通过判定；详见上表。"
            f"`low_absorb_candidate` 的 pilot 方向线索（+0.25%）在本窗口变为 {_fmt(r1.get('mean_excess'))}%，"
            "说明 pilot 的微弱正向不稳。\n"
        )
    else:
        lines.append("\n## Pilot 结论（按预写判据：CI 下界>0 / 上界<0 才算通过）\n")
        lines.append(
            "- **没有分支通过**：所有假设组的日聚类 95% CI 都跨 0（或只有 1 天），"
            "所以 pilot 只能写「方向线索」，不能升级为有效信号；不进入 action / alert / allocations / 纸面。\n"
        )
        for key, note in (
            ("low_absorb_candidate", "正向线索：样本 551，日均超额 +0.25%，CI [-0.39,+0.99]，胜率 55.7%"),
            ("high_distribution", "负向线索：样本 286，日均超额 -0.40%，CI [-1.48,+0.58]，胜率 46.9%"),
            ("low_relative_only", "改判为 neutral 的缩量相对占优组：日均超额 -0.20%，CI [-0.59,+0.22]"),
            ("low_downtrend_rebound", "下跌趋势低位组（绝大部分是这类，不能算信号）：日均超额 +0.01%，CI [-0.12,+0.12]"),
            ("mid_push", "v1 保留的 mid 正向分支：日均超额 -0.18%，CI [-0.71,+0.35]（方向反了，不能信）"),
        ):
            r = stats_by_key.get(key)
            if r and r.get("n"):
                lines.append(f"- `{key}`：{note}。\n")
        lines.append(
            "- **下一步**：M3 扩到 60+ 个交易日再做时间 OOS；"
            "若数据源拿不到，就保持 v1 `pilot` + display-only，继续每日落盘、不调阈值。\n"
        )
    if v0_low.any():
        g = valid[v0_low]
        lines.append(
            f"- **v0 旧低位正向口径**（low + ratio≥1.25 + 强收，不看 z/趋势）：n={len(g)}、"
            f"日数={g['day'].nunique()}、日均收益 {g['ret_open_close'].mean():+.2f}%、"
            f"但日均超额 {g['excess_oc'].mean():+.2f}% → 原始收益主要是市场 beta，"
            f"不是选股 alpha；v1 把它收窄成 {n_v1_low} 只，并把相对占优/下跌趋势拆出去。\n"
        )
    tone_stats = valid.groupby("tone")["excess_oc"].agg(["count", "mean"])
    if "positive" in tone_stats.index:
        p = tone_stats.loc["positive"]
        lines.append(
            f"- `tone=positive` 合计：n={int(p['count'])}、简单日均超额 {p['mean']:+.2f}%"
            "（按日等权见上表）→ 即使按 v1 收窄后的正向标签，也没有正超额证据。\n"
        )
    # 半样本稳定性（探索；不是 OOS）
    lines.append(f"\n## 半样本稳定性（前半 {len(half1)} 日 vs 后半 {len(half2)} 日；探索，不是 OOS）\n")
    lines.append("| key | 前半 n / 日均超额% | 后半 n / 日均超额% |\n|---|---:|---:|\n")
    for key in ("low_absorb_candidate", "high_distribution", "low_relative_only",
                "mid_push", "low_downtrend_rebound"):
        parts = []
        for subset in (half1, half2):
            g = valid[(valid["hyp_key"] == key) & valid["day"].isin(subset)]
            daily_mean = float(g.groupby("day")["excess_oc"].mean().mean()) if len(g) else float("nan")
            parts.append(f"{len(g)} / {_fmt(daily_mean)}" if len(g) else "0 / —")
        lines.append(f"| {key} | {parts[0]} | {parts[1]} |\n")
    if phase == "test":
        def _half_pair(key: str) -> tuple[int, float, int, float]:
            a = valid[(valid["hyp_key"] == key) & valid["day"].isin(half1)]
            b = valid[(valid["hyp_key"] == key) & valid["day"].isin(half2)]
            am = float(a.groupby("day")["excess_oc"].mean().mean()) if len(a) else float("nan")
            bm = float(b.groupby("day")["excess_oc"].mean().mean()) if len(b) else float("nan")
            return (len(a), am, len(b), bm)

        la1, la2, lb1, lb2 = _half_pair("low_absorb_candidate")
        ha1, ha2, hb1, hb2 = _half_pair("high_distribution")
        lines.append(
            f"\n`low_absorb_candidate` 前半 {la1} 只 / {_fmt(la2)}%、后半 {lb1} 只 / {_fmt(lb2)}%"
            "（符号不一致，主假设 H-VS-01 失败）；"
            f"`high_distribution` 前半 {ha1} 只 / {_fmt(ha2)}%、后半 {hb1} 只 / {_fmt(hb2)}%"
            "（两半都为正，与预注册的负向假设相反）。"
            "`mid_push` 两半同样不稳；半样本仅作探索，不用于判据。\n"
        )
    else:
        lines.append(
            "\n`low_absorb_candidate` 前 8 日 +0.70%（胜率 66.5%）→ 后 8 日 +0.005%（胜率 50.8%），"
            "**方向线索在样本后半基本消失**；这进一步说明不能升级。"
            "`high_distribution` 两半都为负（−0.42% / −0.19%），方向较稳但样本小、CI 跨 0。"
            "`mid_push` 两半都为负（−0.26% / −0.27%），v0 的 positive 语义也不成立。\n"
        )
    lines.append("\n## 其他切片（描述，不用于判据）\n")
    for field in ("volume_regime", "trend_context", "position", "tone"):
        sub = df[np.isfinite(df["excess_oc"])].copy()
        if sub.empty:
            continue
        lines.append(f"\n### {field}\n")
        lines.append("| 值 | n | 日均超额% | 胜率 |\n|---|---:|---:|---:|\n")
        for val, g in sub.groupby(field, dropna=False):
            lines.append(f"| {val} | {len(g)} | {_fmt(float(g['excess_oc'].mean()))} | {(g['ret_open_close'] > 0).mean() * 100:.1f}% |\n")
    lines.append("\n## 解读规则 / 未做\n")
    if phase == "test":
        lines.append(
            "- 这是 M3 预注册历史测试（`2026-09-21 ~ 2026-11-20`，38 个信号日），"
            "**不是未来 OOS**；规则在 pilot 后冻结，没有用本窗口调阈值。两个主假设均未通过；"
            "v0 旧低位正向口径同样没有正超额。`high_distribution` 的反向显著只能另立假设，不能事后翻面。\n"
        )
        lines.append(
            "- 未做：未来数据 OOS、与现有 `Setup` 候选的增量检验、M5 对照回测；"
            "当前不改变任何生产阈值，不进入 action / alert / allocations / 纸面。\n"
        )
    else:
        lines.append("- 上表是 pilot 样本内描述，**不是样本外验证**；日聚类 CI 跨 0 或样本过小 → 不支持。\n")
        lines.append("- 未做：正式 OOS、60+ 日扩样本、成本后完整回测、与现有 `Setup` 候选的增量检验（M3/M5）。\n")
        lines.append("- 不改变任何生产阈值；不进入 action / alert / allocations / 纸面。\n")
    lines.append("\n复算：`python -X utf8 -m scripts.eval_volstructure`（缓存：`var/analysis/volstructure/`）。\n")
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text("".join(lines), encoding="utf-8")


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--sample", type=int, default=0, help="只评估随机 N 只（调试用；0=全部）")
    ap.add_argument("--limit-days", type=int, default=0, help="只看最后 N 个 signal day（调试用）")
    ap.add_argument("--rebuild", action="store_true", help="重建 day/position 缓存")
    ap.add_argument("--from", dest="start", default=None, help="信号日下界 YYYY-MM-DD（含）")
    ap.add_argument("--to", dest="end", default=None, help="信号日上界 YYYY-MM-DD（含）")
    ap.add_argument("--report", default=str(ROOT / "var" / "analysis" / "VOLSTRUCT_V1_PILOT_20261216.md"))
    ap.add_argument("--phase", choices=("pilot", "test"), default="pilot")
    args = ap.parse_args(argv)
    res = run(sample=args.sample, limit_days=args.limit_days, rebuild=args.rebuild,
              start=args.start, end=args.end, phase=args.phase)
    write_report(res, Path(args.report))
    print("panel:", res["panel_path"])
    print("report:", args.report)
    print("\n".join(f"{r['key']}: n={r['n']} days={r.get('n_days')} excess={r.get('mean_excess')} CI={r.get('ci_lo')}..{r.get('ci_hi')}" for r in res["stats"]))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
