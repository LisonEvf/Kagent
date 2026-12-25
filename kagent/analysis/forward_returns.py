"""日线前向收益标签（只读研究工具，不参与实时决策）。

口径固定、可复述：

* 决策日 T：使用 T 收盘及之前已知的信息；
* 建仓：下一交易日 T+1 的收盘价（不假设能抢到 T 收盘）；
* 持有：entry 后 1 / 3 / 5 个交易日，卖出价 = 对应交易日的收盘价；
* 市场交易日用完整交易日历对齐，不用个股自己的行号。T+1 / exit 当天没有 bar
  （停牌、退市、数据缺口）→ 该标签为 None；不把下一根可用 K 线拉过来凑。
* 最大回撤使用 entry 收盘到 exit 收盘的 close-only 路径
  ``min(path / running_peak - 1)``；若路径中间有交易日缺 close，MDD 为 None。
* 成本后收益：单次来回扣 ``roundtrip_cost_pct``（默认 41 bps = 0.41%），
  与 D15-14 的 15bp/边滑点 + 3bp/边佣金 + 5bp 卖出印花税一致。
  这是假设，不是实时成交成本；不包含冲击成本、滑点变化、冲击成交失败。

标签仅用于“结果已知后”的评估；调用方必须避免把未来列当作决策输入。
"""
from __future__ import annotations

from collections.abc import Iterable, Sequence
from typing import Any

import numpy as np
import pandas as pd

DEFAULT_HORIZONS: tuple[int, ...] = (1, 3, 5)
ENTRY_OFFSET = 1
DEFAULT_ROUNDTRIP_COST_PCT = 0.41
COST_ASSUMPTIONS = {
    "slippage_bps_per_side": 15.0,
    "commission_bps_per_side": 3.0,
    "stamp_bps_sell": 5.0,
    "roundtrip_cost_pct": DEFAULT_ROUNDTRIP_COST_PCT,
    "formula": "2*15 + 2*3 + 5 = 41 bps round-trip; same as D15-14/backtest assumption",
}
REQUIRED_COLUMNS = ("instrument_id", "trade_date", "close")

# A 股代码段过滤：`ref.instrument.instrument_kind` 全为 UNKNOWN，不能当过滤器。
# 该规则是**代码段启发式**，不是交易所官方分类；在 2026-12-25 与 live 的
# CATEGORY.A universe 5583 只逐日对齐（测试/脚本输出会记录这一点）。
A_SHARE_PREFIXES_BY_MARKET = {
    "CN.SH": ("600", "601", "603", "605", "688", "689"),
    "CN.SZ": ("000", "001", "002", "003", "300", "301"),
    "CN.BJ": ("43", "83", "87", "88", "92"),
}


def a_share_symbols_sql(symbol_col: str = "instrument_id", market_col: str = "market_key") -> str:
    """返回 SQL 布尔表达式：用代码段筛 A 股（不是官方 instrument_kind）。

    用于 tdxview/duckdb panel。若 schema 没有 ``market_key``，先由
    ``instrument_id`` 的前缀构造 ``market_key`` 再用。
    """
    parts = []
    for market, prefixes in A_SHARE_PREFIXES_BY_MARKET.items():
        length = len(prefixes[0])
        clauses = " OR ".join(
            f"substr(split_part({symbol_col}, '.', 3), 1, {length}) = '{p}'"
            for p in prefixes
        )
        parts.append(f"({market_col} = '{market}' AND ({clauses}))")
    return "(" + " OR ".join(parts) + ")"


def is_a_share_symbol(instrument_id: str) -> bool:
    """Python 版本的同口径判断（用于非 SQL 场景/测试）。"""
    raw = str(instrument_id or "").upper()
    parts = raw.split(".")
    if len(parts) == 3 and parts[0] == "CN":
        market, code = "CN." + parts[1], parts[2]
    elif len(parts) == 2:
        market, code = "CN." + parts[0], parts[1]
    else:
        return False
    prefixes = A_SHARE_PREFIXES_BY_MARKET.get(market)
    return bool(prefixes) and code.startswith(prefixes)


def _validated_horizons(horizons: Iterable[int]) -> tuple[int, ...]:
    hs = tuple(sorted({int(h) for h in horizons}))
    if not hs or any(h <= 0 for h in hs):
        raise ValueError("horizons 必须是正整数")
    return hs


def _as_datetime_index(values: Any) -> pd.DatetimeIndex:
    idx = pd.DatetimeIndex(pd.to_datetime(values)).sort_values()
    if idx.has_duplicates:
        raise ValueError("交易日历不能有重复日期")
    return idx


def _exit_date_frame(index: pd.DatetimeIndex, columns: pd.Index, shift: int) -> pd.DataFrame:
    """把 index 向后移动 shift 行，广播成 close 同形状的日期矩阵。"""
    n, m = len(index), len(columns)
    out = np.full((n, m), np.datetime64("NaT"), dtype="datetime64[ns]")
    if n > shift:
        out[: n - shift, :] = index.to_numpy(dtype="datetime64[ns]")[shift:, None]
    return pd.DataFrame(out, index=index, columns=columns)


def _shift(df: pd.DataFrame, rows: int) -> pd.DataFrame:
    """向后（未来）移动 rows 行；Pandas 的 shift(-n) 在行尾补 NaN。"""
    return df.shift(-rows)


def forward_labels_from_wide(
    close: pd.DataFrame,
    *,
    horizons: Iterable[int] = DEFAULT_HORIZONS,
    entry_offset: int = ENTRY_OFFSET,
    roundtrip_cost_pct: float = DEFAULT_ROUNDTRIP_COST_PCT,
) -> dict[str, dict[int, pd.DataFrame] | pd.DataFrame]:
    """从 close wide（index=交易日, columns=标的）生成前向标签宽表。

    返回 ``entry_date``、``gross``/``net``/``mdd``/``exit_date`` 四个按 horizon
    分组的 DataFrame 字典（DateFrame 均为 float 或 datetime）。所有行都是
    “以该行日期为决策日”的标签；最后几天尚未到期自然是 NaN/NaT。
    """
    if not isinstance(close, pd.DataFrame):
        raise TypeError("close 必须是 DataFrame")
    if close.empty:
        raise ValueError("close 必须是非空 DataFrame")
    if not isinstance(close.index, pd.DatetimeIndex):
        raise TypeError("close.index 必须是 DatetimeIndex")
    if not close.index.is_monotonic_increasing or close.index.has_duplicates:
        raise ValueError("close.index 必须严格升序且无重复")
    if entry_offset < 0:
        raise ValueError("entry_offset 不能为负")
    cost = float(roundtrip_cost_pct)
    if not np.isfinite(cost) or cost < 0:
        raise ValueError("roundtrip_cost_pct 必须是非负有限数")
    hs = _validated_horizons(horizons)
    index, columns = close.index, close.columns
    n, m = len(index), len(columns)
    result: dict[str, object] = {
        "entry_date": _exit_date_frame(index, columns, entry_offset),
    }
    gross: dict[int, pd.DataFrame] = {}
    net: dict[int, pd.DataFrame] = {}
    mdd: dict[int, pd.DataFrame] = {}
    exit_dates: dict[int, pd.DataFrame] = {}
    for h in hs:
        entry = _shift(close, entry_offset).to_numpy(dtype="float64")
        exit_ = _shift(close, entry_offset + h).to_numpy(dtype="float64")
        with np.errstate(divide="ignore", invalid="ignore"):
            g = (exit_ / entry - 1.0) * 100.0
        g = np.where(np.isfinite(g) & (entry > 0), g, np.nan)
        gross[h] = pd.DataFrame(g, index=index, columns=columns)
        net[h] = pd.DataFrame(g - cost if cost else g, index=index, columns=columns)
        exit_dates[h] = _exit_date_frame(index, columns, entry_offset + h)

        # close-only path from entry to exit inclusive; running peak/drawdown
        path0 = entry.copy()
        dd = np.zeros((n, m), dtype="float64")
        peak = path0
        for j in range(1, h + 1):
            v = _shift(close, entry_offset + j).to_numpy(dtype="float64")
            peak = np.maximum(peak, v)
            with np.errstate(divide="ignore", invalid="ignore"):
                ratio = np.where(peak > 0, v / peak - 1.0, np.nan)
            dd = np.minimum(dd, ratio)
        dd = dd * 100.0
        dd = np.where(np.isfinite(entry) & (entry > 0), dd, np.nan)
        mdd[h] = pd.DataFrame(dd, index=index, columns=columns)
    result["gross"] = gross
    result["net"] = net
    result["mdd"] = mdd
    result["exit_date"] = exit_dates
    return result  # type: ignore[return-value]


def add_forward_labels(
    frame: pd.DataFrame,
    *,
    calendar: Sequence | pd.DatetimeIndex | None = None,
    horizons: Iterable[int] = DEFAULT_HORIZONS,
    entry_offset: int = ENTRY_OFFSET,
    roundtrip_cost_pct: float = DEFAULT_ROUNDTRIP_COST_PCT,
) -> pd.DataFrame:
    """给 long daily panel 追加 ``fwd_*`` 前向标签列。

    必填列：``instrument_id``、``trade_date``、``close``；不修改原 DataFrame。
    重复 ``(instrument_id, trade_date)`` 会直接报错，不静默取最后一条。
    """
    missing = [c for c in REQUIRED_COLUMNS if c not in frame.columns]
    if missing:
        raise ValueError(f"缺少列: {missing}")
    df = frame.copy()
    df["trade_date"] = pd.to_datetime(df["trade_date"])
    df["instrument_id"] = df["instrument_id"].astype(str)
    if df.duplicated(["trade_date", "instrument_id"]).any():
        raise ValueError("daily panel 存在重复的 (trade_date, instrument_id)")
    if df.empty:
        return df

    dates = _as_datetime_index(calendar if calendar is not None else df["trade_date"].unique())
    if not df["trade_date"].isin(dates).all():
        raise ValueError("daily panel 存在不在 calendar 中的 trade_date")
    wide = (
        df.pivot(index="trade_date", columns="instrument_id", values="close")
        .reindex(dates)
        .astype("float64")
    )
    # only symbols actually present in df, keeping stable order
    wide = wide.reindex(columns=pd.Index(df["instrument_id"].drop_duplicates()))
    labels = forward_labels_from_wide(
        wide, horizons=horizons, entry_offset=entry_offset,
        roundtrip_cost_pct=roundtrip_cost_pct,
    )
    date_pos = wide.index.get_indexer(df["trade_date"])
    sym_pos = wide.columns.get_indexer(df["instrument_id"])

    def take(matrix: pd.DataFrame) -> np.ndarray:
        return matrix.to_numpy()[date_pos, sym_pos]

    entry_dates = labels["entry_date"]
    df["fwd_entry_date"] = pd.to_datetime(take(entry_dates)).strftime("%Y-%m-%d")
    for h in _validated_horizons(horizons):
        df[f"fwd_ret_{h}d_pct"] = take(labels["gross"][h])
        df[f"fwd_net_ret_{h}d_pct"] = take(labels["net"][h])
        df[f"fwd_mdd_{h}d_pct"] = take(labels["mdd"][h])
        ex = take(labels["exit_date"][h])
        df[f"fwd_exit_{h}d_date"] = pd.to_datetime(ex).strftime("%Y-%m-%d")
    return df


__all__ = [
    "A_SHARE_PREFIXES_BY_MARKET",
    "COST_ASSUMPTIONS",
    "DEFAULT_HORIZONS",
    "DEFAULT_ROUNDTRIP_COST_PCT",
    "ENTRY_OFFSET",
    "a_share_symbols_sql",
    "add_forward_labels",
    "forward_labels_from_wide",
    "is_a_share_symbol",
]
