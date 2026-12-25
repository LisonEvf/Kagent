"""前向收益基线评估：随机 / 等权 / 动量 / 固定趋势，按日聚类统计。

不参与实时决策、不写预测账本。它回答的是：

* 同一批 A 股日线上，简单基线的未来 1/3/5 日收益是什么；
* 与等权相比，随机 / 动量 / 固定趋势有没有区分度；
* 分时间段看是否稳定，以及按日 block bootstrap 的均值区间。

它**不能**回答“因子显著”“策略有效”：没有参数拟合、没有多重检验校正、
没有真实执行/成交回测。输出只作为描述性基线和后续假设的对照。
"""
from __future__ import annotations

from collections.abc import Iterable, Sequence

import numpy as np
import pandas as pd

from kagent.analysis.forward_returns import (
    DEFAULT_HORIZONS,
    DEFAULT_ROUNDTRIP_COST_PCT,
    ENTRY_OFFSET,
    _as_datetime_index,
    _validated_horizons,
    forward_labels_from_wide,
)

BASELINE_NAMES = ("equal_weight", "random", "momentum_20", "fixed_trend_mom20")


def build_baseline_masks(
    close: pd.DataFrame,
    amount: pd.DataFrame,
    *,
    pick_n: int = 50,
    min_history: int = 20,
    seed: int = 42,
    universe_size: int | None = None,
) -> dict[str, pd.DataFrame]:
    """构造逐日选择 mask（index=交易日, columns=标的）。

    统一 eligible = 当日有 close、amount>0，且至少 ``min_history`` 个交易日前
    价格可用于 ret、``min_history`` 日均线可用。所有 baseline 都用同一
    eligible；不以未来价格筛选。若 ``universe_size`` 不为空，只在当日成交额
    前 N 的 eligible 中选择（这是额外的流动性筛选，不是默认）。
    """
    if not isinstance(close, pd.DataFrame):
        raise TypeError("close 必须是 DataFrame")
    if close.empty:
        raise ValueError("close 必须是非空 DataFrame")
    if not isinstance(close.index, pd.DatetimeIndex):
        raise TypeError("close.index 必须是 DatetimeIndex")
    if list(close.columns) != list(amount.columns) or not close.index.equals(amount.index):
        raise ValueError("close/amount 的 index 与 columns 必须完全一致")
    if min_history < 1 or pick_n < 1:
        raise ValueError("min_history / pick_n 必须 >= 1")
    close = close.astype("float64")
    amount = amount.astype("float64").reindex(index=close.index, columns=close.columns)
    ret = close / close.shift(min_history) - 1.0
    ret = ret.replace([np.inf, -np.inf], np.nan)
    ma = close.rolling(min_history, min_periods=min_history).mean()
    eligible = close.notna() & (close > 0) & (amount > 0) & ret.notna() & ma.notna()
    if universe_size is not None:
        size = int(universe_size)
        if size < 1:
            raise ValueError("universe_size 必须 >= 1")
        liq_rank = amount.where(eligible).rank(axis=1, ascending=False, method="first")
        eligible = eligible & (liq_rank <= size)

    out: dict[str, pd.DataFrame] = {}
    out["equal_weight"] = eligible.copy()

    # fixed a priori: 20-day momentum positive + close above 20-day MA
    signal = eligible & (ret > 0) & (close > ma)
    out["fixed_trend_mom20"] = _top_mask(ret.where(signal), pick_n)

    # same selection rule, but no quality filter: top 20-day momentum
    out["momentum_20"] = _top_mask(ret.where(eligible), pick_n)

    # deterministic random sample from the same eligible set each day
    rng = np.random.default_rng(int(seed))
    random_mask = np.zeros(eligible.shape, dtype=bool)
    for row in range(len(eligible)):
        codes = np.flatnonzero(eligible.iloc[row].to_numpy(dtype=bool))
        if len(codes) == 0:
            continue
        k = min(int(pick_n), len(codes))
        chosen = rng.choice(codes, size=k, replace=False)
        random_mask[row, chosen] = True
    out["random"] = pd.DataFrame(random_mask, index=eligible.index, columns=eligible.columns)
    return out


def _top_mask(score: pd.DataFrame, pick_n: int) -> pd.DataFrame:
    rank = score.rank(axis=1, ascending=False, method="first")
    return rank.le(int(pick_n)).fillna(False)


def walk_forward_windows(
    dates: Sequence | pd.DatetimeIndex,
    *,
    test_days: int = 63,
    step_days: int = 63,
    min_days: int = 20,
) -> list[dict]:
    """把有序交易日切成滚动评估窗口（无参数拟合的 walk-forward 分段）。

    这里没有训练/拟合；每个窗口是**时间上更晚的测试段**，参数全部是事先
    固定的。若未来加入可训练参数，必须再把 train 窗口显式接进来。
    """
    ds = pd.DatetimeIndex(pd.to_datetime(dates)).sort_values().unique()
    if test_days < 1 or step_days < 1:
        raise ValueError("test_days / step_days 必须 >= 1")
    out = []
    for start in range(0, len(ds), int(step_days)):
        chunk = ds[start:start + int(test_days)]
        if len(chunk) < int(min_days):
            continue
        out.append({
            "start": chunk[0].strftime("%Y-%m-%d"),
            "end": chunk[-1].strftime("%Y-%m-%d"),
            "n_days": len(chunk),
        })
    return out


def moving_block_bootstrap_ci(
    values: Sequence[float],
    *,
    block_days: int = 5,
    reps: int = 2000,
    seed: int = 42,
    alpha: float = 0.05,
) -> dict:
    """对按日序列做 moving block bootstrap 的均值区间。

    每次重抽连续 block（而不是把每天独立打散），保留短期自相关。返回的
    区间是“日序列均值”的抽样区间；它不替代对总体/策略显著性的正式检验。
    """
    arr = np.asarray(list(values), dtype="float64")
    arr = arr[np.isfinite(arr)]
    reps = int(reps)
    n = len(arr)
    base = {
        "method": "moving_block_bootstrap", "n_days": n,
        "block_days": None, "reps": reps, "seed": int(seed), "alpha": float(alpha),
        "mean": None, "ci_low": None, "ci_high": None,
    }
    if n == 0 or reps <= 0:
        return base
    block = max(1, min(int(block_days), n))
    n_blocks = int(np.ceil(n / block))
    rng = np.random.default_rng(int(seed))
    boots = np.empty(reps, dtype="float64")
    last_start = n - block
    for i in range(reps):
        starts = rng.integers(0, last_start + 1, size=n_blocks)
        idx = (starts[:, None] + np.arange(block)[None, :]).reshape(-1)[:n]
        boots[i] = arr[idx].mean()
    lo, hi = np.quantile(boots, [float(alpha) / 2, 1 - float(alpha) / 2])
    base.update({
        "block_days": block,
        "mean": round(float(arr.mean()), 4),
        "ci_low": round(float(lo), 4),
        "ci_high": round(float(hi), 4),
    })
    return base


def compare_state_accuracy_and_return(
    rows: Sequence[dict],
    *,
    state_key: str = "state_correct",
    return_key: str = "net_return_pct",
) -> dict:
    """把“状态判对”和“收益为正”分开统计，防止互相冒充。

    ``rows`` 每条需有 bool 值 ``state_correct`` 与数值 ``net_return_pct``。
    这里不把“判对”当成“赚钱”，也不把收益为正反推成“状态判对”。状态口径
    的权威来源仍是 prediction_ledger/outcome_metrics；本函数只做并列展示。
    """
    clean: list[tuple[bool, float]] = []
    for row in rows:
        if state_key not in row or return_key not in row:
            continue
        v = row.get(return_key)
        if v is None or not np.isfinite(float(v)):
            continue
        clean.append((bool(row.get(state_key)), float(v)))
    n = len(clean)
    if n == 0:
        return {
            "n": 0, "state_accuracy": None, "mean_return_pct": None,
            "mean_return_when_state_correct": None,
            "mean_return_when_state_wrong": None,
            "warning": "状态命中率与收益是两个口径；不能互相替代",
        }
    correct = [v for ok, v in clean if ok]
    wrong = [v for ok, v in clean if not ok]
    return {
        "n": n,
        "state_accuracy": round(len(correct) / n, 4),
        "mean_return_pct": round(float(np.mean([v for _, v in clean])), 4),
        "mean_return_when_state_correct": round(float(np.mean(correct)), 4) if correct else None,
        "mean_return_when_state_wrong": round(float(np.mean(wrong)), 4) if wrong else None,
        "warning": "状态命中率与收益是两个口径；不能互相替代",
    }


def _daily_rows(
    names: Sequence[str], masks: dict[str, pd.DataFrame],
    gross: pd.DataFrame, net: pd.DataFrame, mdd: pd.DataFrame,
    dates: pd.DatetimeIndex,
) -> dict[str, pd.DataFrame]:
    """按 baseline 生成逐日横截面均值行；不含未来日期。"""
    out: dict[str, pd.DataFrame] = {}
    for name in names:
        sel = masks[name].reindex(index=dates, columns=gross.columns).fillna(False).to_numpy(dtype=bool)
        g = gross.reindex(index=dates).to_numpy(dtype="float64")
        n = net.reindex(index=dates).to_numpy(dtype="float64")
        d = mdd.reindex(index=dates).to_numpy(dtype="float64")
        valid_g = sel & np.isfinite(g)
        valid_n = sel & np.isfinite(n)
        valid_d = sel & np.isfinite(d)
        n_sel = sel.sum(axis=1).astype("int64")
        n_valid = valid_n.sum(axis=1).astype("int64")

        def _mean(values: np.ndarray, valid: np.ndarray) -> np.ndarray:
            total = np.where(valid, values, 0.0).sum(axis=1)
            cnt = valid.sum(axis=1)
            with np.errstate(divide="ignore", invalid="ignore"):
                return np.divide(total, cnt, out=np.full(len(dates), np.nan), where=cnt > 0)

        rows = pd.DataFrame({
            "n_selected": n_sel,
            "n_valid": n_valid,
            "n_positive_net": (valid_n & (n > 0)).sum(axis=1).astype("int64"),
            "gross_mean_pct": _mean(g, valid_g),
            "net_mean_pct": _mean(n, valid_n),
            "mdd_mean_pct": _mean(d, valid_d),
        }, index=dates)
        out[name] = rows
    return out


def _summarize_daily(daily: pd.DataFrame) -> dict:
    n = len(daily)
    if n == 0:
        return {
            "n_days": 0, "n_selected": 0, "n_valid": 0, "coverage": None,
            "mean_daily_gross_pct": None, "mean_daily_net_pct": None,
            "median_daily_net_pct": None, "worst_day_net_pct": None,
            "positive_day_rate": None, "win_rate_net": None,
            "avg_trade_mdd_pct": None,
        }
    n_sel = int(daily["n_selected"].sum())
    n_valid = int(daily["n_valid"].sum())
    n_pos = int(daily["n_positive_net"].sum())
    return {
        "n_days": int(n),
        "n_selected": n_sel,
        "n_valid": n_valid,
        "coverage": round(n_valid / n_sel, 4) if n_sel else None,
        "mean_daily_gross_pct": round(float(daily["gross_mean_pct"].mean()), 4),
        "mean_daily_net_pct": round(float(daily["net_mean_pct"].mean()), 4),
        "median_daily_net_pct": round(float(daily["net_mean_pct"].median()), 4),
        "worst_day_net_pct": round(float(daily["net_mean_pct"].min()), 4),
        "positive_day_rate": round(float((daily["net_mean_pct"] > 0).mean()), 4),
        "win_rate_net": round(n_pos / n_valid, 4) if n_valid else None,
        "avg_trade_mdd_pct": round(float(daily["mdd_mean_pct"].mean()), 4),
    }


def evaluate_baselines(
    bars: pd.DataFrame,
    *,
    calendar: Sequence | pd.DatetimeIndex | None = None,
    start: str | None = None,
    end: str | None = None,
    horizons: Iterable[int] = DEFAULT_HORIZONS,
    entry_offset: int = ENTRY_OFFSET,
    roundtrip_cost_pct: float = DEFAULT_ROUNDTRIP_COST_PCT,
    pick_n: int = 50,
    min_history: int = 20,
    seed: int = 42,
    universe_size: int | None = None,
    test_days: int = 63,
    step_days: int = 63,
    min_days: int = 20,
    bootstrap_reps: int = 2000,
    block_days: int = 5,
    bootstrap_seed: int = 42,
    include_daily: bool = False,
) -> dict:
    """计算前向标签 + 四个基线 + 逐日统计 + walk-forward + block bootstrap。

    ``bars`` 为 long daily DataFrame（instrument_id / trade_date / close / amount）。
    ``close`` 必须是同一复权口径（默认调用方传 HFQ）；本函数只做标签与选择。
    ``start``/``end`` 仅限制**评估日**；之前的数据仍可用于 lookback。
    """
    for col in ("instrument_id", "trade_date", "close", "amount"):
        if col not in bars.columns:
            raise ValueError(f"bars 缺少列: {col}")
    df = bars.copy()
    df["trade_date"] = pd.to_datetime(df["trade_date"])
    df["instrument_id"] = df["instrument_id"].astype(str)
    if df.duplicated(["trade_date", "instrument_id"]).any():
        raise ValueError("bars 存在重复 (trade_date, instrument_id)")
    if df.empty:
        raise ValueError("bars 为空")
    index = _as_datetime_index(calendar if calendar is not None else df["trade_date"].unique())
    if not df["trade_date"].isin(index).all():
        raise ValueError("bars 日期不在 calendar 中")
    close = df.pivot(index="trade_date", columns="instrument_id", values="close").reindex(index).astype("float64")
    amount = df.pivot(index="trade_date", columns="instrument_id", values="amount").reindex(index).astype("float64")
    hs = _validated_horizons(horizons)
    labels = forward_labels_from_wide(
        close, horizons=hs, entry_offset=entry_offset,
        roundtrip_cost_pct=roundtrip_cost_pct,
    )
    masks = build_baseline_masks(
        close, amount, pick_n=pick_n, min_history=min_history,
        seed=seed, universe_size=universe_size,
    )
    lo = pd.Timestamp(start) if start else index[0]
    hi = pd.Timestamp(end) if end else index[-1]
    eval_dates = index[(index >= lo) & (index <= hi)]

    summary: list[dict] = []
    daily_by: dict[tuple[str, int], pd.DataFrame] = {}
    for h in hs:
        per = _daily_rows(
            BASELINE_NAMES, masks, labels["gross"][h], labels["net"][h],
            labels["mdd"][h], eval_dates,
        )
        for name in BASELINE_NAMES:
            d = per[name]
            d = d[d["n_valid"] > 0].copy()
            daily_by[(name, h)] = d
            s = _summarize_daily(d)
            s.update({"horizon": h, "baseline": name})
            s["_net_series"] = d["net_mean_pct"]
            summary.append(s)

    # Align each baseline with equal-weight on the same dates before diffing.
    by_key = {(s["horizon"], s["baseline"]): s for s in summary}
    for h in hs:
        ew = daily_by[("equal_weight", h)]["net_mean_pct"]
        for name in BASELINE_NAMES:
            s = by_key[(h, name)]
            if name == "equal_weight":
                s["excess_vs_equal_weight_net_pct"] = 0.0
                s["excess_ci95"] = None
            else:
                d = daily_by[(name, h)]["net_mean_pct"]
                diff = pd.concat([d, ew], axis=1, join="inner").dropna()
                diff = diff.iloc[:, 0] - diff.iloc[:, 1]
                if len(diff):
                    s["excess_vs_equal_weight_net_pct"] = round(float(diff.mean()), 4)
                    s["excess_ci95"] = _ci_tuple(moving_block_bootstrap_ci(
                        diff.tolist(), block_days=block_days, reps=bootstrap_reps,
                        seed=bootstrap_seed,
                    ))
                else:
                    s["excess_vs_equal_weight_net_pct"] = None
                    s["excess_ci95"] = None
            ci = moving_block_bootstrap_ci(
                daily_by[(name, h)]["net_mean_pct"].tolist(), block_days=block_days,
                reps=bootstrap_reps, seed=bootstrap_seed,
            )
            s["net_ci95"] = _ci_tuple(ci)
            # gross uses the same resampling design
            s["gross_ci95"] = _ci_tuple(moving_block_bootstrap_ci(
                daily_by[(name, h)]["gross_mean_pct"].tolist(), block_days=block_days,
                reps=bootstrap_reps, seed=bootstrap_seed,
            ))

    # Rolling chronological windows: no parameter fitting, just later test periods.
    wf: dict[str, list[dict]] = {}
    for h in hs:
        all_dates = sorted({
            d for name in BASELINE_NAMES
            for d in daily_by[(name, h)].index
        })
        windows = walk_forward_windows(
            all_dates, test_days=test_days, step_days=step_days, min_days=min_days,
        )
        out_w = []
        for w in windows:
            w_lo, w_hi = pd.Timestamp(w["start"]), pd.Timestamp(w["end"])
            base_metrics = {}
            for name in BASELINE_NAMES:
                d = daily_by[(name, h)]
                x = d.loc[(d.index >= w_lo) & (d.index <= w_hi)]
                base_metrics[name] = {
                    "n_days": len(x),
                    "mean_daily_net_pct": round(float(x["net_mean_pct"].mean()), 4) if len(x) else None,
                    "mean_daily_gross_pct": round(float(x["gross_mean_pct"].mean()), 4) if len(x) else None,
                }
            out_w.append({**w, "baselines": base_metrics})
        wf[str(h)] = out_w

    # Remove internal Series before serializing.
    slim_summary = []
    for s in summary:
        c = dict(s)
        c.pop("_net_series", None)
        slim_summary.append(c)

    valid_dates = sorted({
        d for frame in daily_by.values() for d in frame.index
    })
    report = {
        "meta": {
            "label": {
                "entry_offset": entry_offset,
                "horizons": list(hs),
                "roundtrip_cost_pct": float(roundtrip_cost_pct),
                "return_unit": "percent (not decimal)",
                "gross_definition": "(exit_close / entry_close - 1) * 100",
                "net_definition": "gross_return_pct - roundtrip_cost_pct",
                "entry_close": "next trading day's close (T+1, entry_offset=1)",
                "exit_close": "close after horizon trading days on the market calendar",
                "missing_bar": "entry/exit missing -> label None; missing intermediate close -> MDD None",
                "mdd_definition": "min(close / running_peak - 1) * 100 over entry..exit close path",
                "cost_assumptions": {
                    "slippage_bps_per_side": 15.0,
                    "commission_bps_per_side": 3.0,
                    "stamp_bps_sell": 5.0,
                    "roundtrip_cost_pct": float(roundtrip_cost_pct),
                },
            },
            "baselines": {
                "equal_weight": "all eligible A-shares, equal weight",
                "random": f"deterministic random sample (seed={seed}); up to {pick_n} names/day",
                "momentum_20": f"top {pick_n} by 20-trading-day total return; no quality filter",
                "fixed_trend_mom20": f"top {pick_n} with 20d return > 0 and close > 20d MA",
            },
            "selection": {
                "eligible": "A-share code-segment filter; close>0; amount>0; ret20 and MA20 available on T",
                "universe_size": universe_size,
                "all_baselines_use_same_eligible_universe": True,
                "min_history": int(min_history),
                "pick_n": int(pick_n),
                "seed": int(seed),
                "a_share_prefixes": "kagent.analysis.forward_returns.A_SHARE_PREFIXES_BY_MARKET",
            },
            "evaluation": {
                "start": valid_dates[0].strftime("%Y-%m-%d") if valid_dates else None,
                "end": valid_dates[-1].strftime("%Y-%m-%d") if valid_dates else None,
                "n_decision_days": len(valid_dates),
                "requested_start": eval_dates[0].strftime("%Y-%m-%d") if len(eval_dates) else None,
                "requested_end": eval_dates[-1].strftime("%Y-%m-%d") if len(eval_dates) else None,
                "note": "descriptive baseline only; not a holdout claim; no parameter fitting",
            },
            "walk_forward": {
                "test_days": int(test_days), "step_days": int(step_days),
                "min_days": int(min_days), "fit": "none (all rules fixed a priori)",
            },
            "bootstrap": {
                "method": "moving block bootstrap over daily cross-sectional means",
                "block_days": int(block_days), "reps": int(bootstrap_reps),
                "seed": int(bootstrap_seed), "alpha": 0.05,
                "unit": "daily equal-weight mean net return pct; 95% percentile interval",
            },
            "metric_scope": {
                "state_correctness": "not computed in this report; use prediction_ledger/outcome_metrics",
                "return_correctness": "this report (forward return / cost-adjusted return / MDD)",
                "warning": "状态正确率高不等于收益为正；不要把 status hit rate 当收益证据",
            },
        },
        "summary": sorted(slim_summary, key=lambda x: (x["horizon"], BASELINE_NAMES.index(x["baseline"]))),
        "walk_forward": wf,
    }
    if include_daily:
        report["daily"] = {
            str(h): {
                name: [
                    {"date": d.strftime("%Y-%m-%d"), **{k: (None if pd.isna(v) else float(v)) for k, v in row.items()}}
                    for d, row in daily_by[(name, h)].iterrows()
                ]
                for name in BASELINE_NAMES
            }
            for h in hs
        }
    return report


def _ci_tuple(ci: dict) -> list[float] | None:
    if ci.get("ci_low") is None or ci.get("ci_high") is None:
        return None
    return [ci["ci_low"], ci["ci_high"]]


__all__ = [
    "BASELINE_NAMES",
    "build_baseline_masks",
    "compare_state_accuracy_and_return",
    "evaluate_baselines",
    "moving_block_bootstrap_ci",
    "walk_forward_windows",
]
