"""A self-contained implementation of Qlib's Alpha158 feature definitions.

The feature list and expressions are derived from Microsoft Qlib 0.9.7
(``qlib/contrib/data/loader.py`` — ``Alpha158DL.get_feature_config`` and
``qlib/contrib/data/handler.py`` — ``Alpha158``), which is distributed under
the MIT License.  This module deliberately has no Qlib runtime dependency: it
computes the same 158 raw daily features directly on a local OHLCV frame.

Scope
-----
* ``KBar`` (9), raw price ratios (4) and five windows (5/10/20/30/60) for the
  29 rolling operators = 158 features.
* Rolling operators follow Qlib's ``min_periods=1`` behaviour.  Regression
  features (``BETA``/``RSQR``/``RESI``) use ordinary least squares over the
  available rows in each window, matching Qlib's Cython helpers.
* This is the *raw* feature layer.  Qlib's dataset processors (for example
  ``CSZScoreNorm`` / ``CSRankNorm``) are research-time transforms and are not
  applied here.  The factor evaluation service computes cross-sectional ranks
  separately when it needs them.

Public API
----------
``FACTOR_COUNT``, ``get_catalog()``, ``get_factor_meta(name)``,
``compute_factor(frame, name)``.
"""
from __future__ import annotations

from dataclasses import dataclass
from typing import Any, Callable

import numpy as np
import pandas as pd

QLIB_VERSION = "0.9.7"
WINDOWS: tuple[int, ...] = (5, 10, 20, 30, 60)

CATEGORY_META: dict[str, dict[str, str]] = {
    "kbar": {
        "label": "K 线形态",
        "description": "单根 K 线的实体、影线与收盘位置，共 9 个无量纲形态特征。",
    },
    "price": {
        "label": "价格结构",
        "description": "开盘、最高、最低与成交均价相对收盘价的位置。",
    },
    "momentum": {
        "label": "动量与超买超卖",
        "description": "价格变化、区间分位、高低点位置及 RSI 风格的涨跌强弱。",
    },
    "trend": {
        "label": "趋势与回归",
        "description": "均线偏离、线性回归斜率、拟合优度、残差与区间极值。",
    },
    "volatility": {
        "label": "波动与相关",
        "description": "价格与成交量的波动、量价相关及成交量加权波动。",
    },
    "volume": {
        "label": "量价与成交",
        "description": "涨跌天数占比、成交量均线及成交量变化方向的一致性。",
    },
}

# Base operator order and classification. Order inside a category follows the
# original Alpha158 expression order as closely as practical.
_BASE_ORDER: list[tuple[str, str]] = [
    ("ROC", "momentum"),
    ("MA", "trend"),
    ("STD", "volatility"),
    ("BETA", "trend"),
    ("RSQR", "trend"),
    ("RESI", "trend"),
    ("MAX", "trend"),
    ("MIN", "trend"),
    ("QTLU", "momentum"),
    ("QTLD", "momentum"),
    ("RANK", "momentum"),
    ("RSV", "momentum"),
    ("IMAX", "momentum"),
    ("IMIN", "momentum"),
    ("IMXD", "momentum"),
    ("CORR", "volatility"),
    ("CORD", "volatility"),
    ("CNTP", "volume"),
    ("CNTN", "volume"),
    ("CNTD", "volume"),
    ("SUMP", "momentum"),
    ("SUMN", "momentum"),
    ("SUMD", "momentum"),
    ("VMA", "volume"),
    ("VSTD", "volatility"),
    ("WVMA", "volatility"),
    ("VSUMP", "volume"),
    ("VSUMN", "volume"),
    ("VSUMD", "volume"),
]


@dataclass(frozen=True)
class BaseMeta:
    title: str
    description: str
    expression: str

    def format_for(self, window: int) -> str:
        return self.expression.format(w=window)


_BASE_META: dict[str, BaseMeta] = {
    "ROC": BaseMeta(
        "价格动量",
        "N 日前的收盘价相对当前收盘价，衡量过去一段时间的涨跌幅度。",
        "Ref($close, {w}) / $close",
    ),
    "MA": BaseMeta(
        "均线偏离",
        "过去 N 日收盘价简单均线相对当前收盘价的位置。",
        "Mean($close, {w}) / $close",
    ),
    "STD": BaseMeta(
        "价格波动率",
        "过去 N 日收盘价的标准差相对当前收盘价的比值。",
        "Std($close, {w}) / $close",
    ),
    "BETA": BaseMeta(
        "趋势斜率",
        "过去 N 日收盘价对时间做线性回归的斜率，经当前收盘价归一化。",
        "Slope($close, {w}) / $close",
    ),
    "RSQR": BaseMeta(
        "趋势拟合度",
        "过去 N 日收盘价线性回归的 R²，数值越高说明走势越接近一条直线。",
        "Rsquare($close, {w})",
    ),
    "RESI": BaseMeta(
        "回归残差",
        "收盘价相对过去 N 日线性回归拟合终点的残差，经收盘价归一化。",
        "Resi($close, {w}) / $close",
    ),
    "MAX": BaseMeta(
        "区间最高价压力",
        "过去 N 日最高价相对当前收盘价的比值。",
        "Max($high, {w}) / $close",
    ),
    "MIN": BaseMeta(
        "区间最低价支撑",
        "过去 N 日最低价相对当前收盘价的比值。",
        "Min($low, {w}) / $close",
    ),
    "QTLU": BaseMeta(
        "价格上分位",
        "过去 N 日收盘价的 80% 分位数相对当前收盘价的比值。",
        "Quantile($close, {w}, 0.8) / $close",
    ),
    "QTLD": BaseMeta(
        "价格下分位",
        "过去 N 日收盘价的 20% 分位数相对当前收盘价的比值。",
        "Quantile($close, {w}, 0.2) / $close",
    ),
    "RANK": BaseMeta(
        "区间价格分位",
        "当前收盘价在过去 N 日收盘价中的百分位排名。",
        "Rank($close, {w})",
    ),
    "RSV": BaseMeta(
        "未成熟随机值",
        "收盘价在 N 日最高价与最低价区间中的位置，即 RSV。",
        "($close - Min($low, {w})) / (Max($high, {w}) - Min($low, {w}) + 1e-12)",
    ),
    "IMAX": BaseMeta(
        "高点距今天数",
        "过去 N 日中最高价出现位置距窗口末端的归一化距离（Aroon 构成项）。",
        "IdxMax($high, {w}) / {w}",
    ),
    "IMIN": BaseMeta(
        "低点距今天数",
        "过去 N 日中最低价出现位置距窗口末端的归一化距离（Aroon 构成项）。",
        "IdxMin($low, {w}) / {w}",
    ),
    "IMXD": BaseMeta(
        "高低点位置差",
        "最高价与最低价出现位置的归一化距离差，正值偏向下行动量。",
        "(IdxMax($high, {w}) - IdxMin($low, {w})) / {w}",
    ),
    "CORR": BaseMeta(
        "量价相关性",
        "过去 N 日收盘价与对数成交量（log(volume + 1)）的滚动相关系数。",
        "Corr($close, Log($volume + 1), {w})",
    ),
    "CORD": BaseMeta(
        "量价变化相关性",
        "价格变化比与成交量变化比对数之间的滚动相关系数。",
        "Corr($close / Ref($close, 1), Log($volume / Ref($volume, 1) + 1), {w})",
    ),
    "CNTP": BaseMeta(
        "上涨天数占比",
        "过去 N 日中收盘价高于前一交易日的天数占比。",
        "Mean($close > Ref($close, 1), {w})",
    ),
    "CNTN": BaseMeta(
        "下跌天数占比",
        "过去 N 日中收盘价低于前一交易日的天数占比。",
        "Mean($close < Ref($close, 1), {w})",
    ),
    "CNTD": BaseMeta(
        "涨跌天数差",
        "过去 N 日上涨天数占比与下跌天数占比之差。",
        "Mean($close > Ref($close, 1), {w}) - Mean($close < Ref($close, 1), {w})",
    ),
    "SUMP": BaseMeta(
        "上涨强度",
        "过去 N 日上涨幅度之和占全部价格变化绝对值之和的比例（RSI 风格）。",
        "Sum(Greater($close - Ref($close, 1), 0), {w}) / (Sum(Abs($close - Ref($close, 1)), {w}) + 1e-12)",
    ),
    "SUMN": BaseMeta(
        "下跌强度",
        "过去 N 日下跌幅度之和占全部价格变化绝对值之和的比例（RSI 风格）。",
        "Sum(Greater(Ref($close, 1) - $close, 0), {w}) / (Sum(Abs($close - Ref($close, 1)), {w}) + 1e-12)",
    ),
    "SUMD": BaseMeta(
        "涨跌强度差",
        "过去 N 日上涨幅度总和与下跌幅度总和之差，经价格变化绝对值总和归一化。",
        "(Sum(Greater($close - Ref($close, 1), 0), {w}) - Sum(Greater(Ref($close, 1) - $close, 0), {w})) / (Sum(Abs($close - Ref($close, 1)), {w}) + 1e-12)",
    ),
    "VMA": BaseMeta(
        "成交量均线",
        "过去 N 日成交量简单均线相对当前成交量的比值。",
        "Mean($volume, {w}) / ($volume + 1e-12)",
    ),
    "VSTD": BaseMeta(
        "成交量波动",
        "过去 N 日成交量的标准差相对当前成交量的比值。",
        "Std($volume, {w}) / ($volume + 1e-12)",
    ),
    "WVMA": BaseMeta(
        "成交量加权波动",
        "收益率绝对值与成交量乘积的滚动标准差，经其滚动均值归一化。",
        "Std(Abs($close / Ref($close, 1) - 1) * $volume, {w}) / (Mean(Abs($close / Ref($close, 1) - 1) * $volume, {w}) + 1e-12)",
    ),
    "VSUMP": BaseMeta(
        "放量强度",
        "过去 N 日成交量增加量之和占成交量变化绝对值之和的比例。",
        "Sum(Greater($volume - Ref($volume, 1), 0), {w}) / (Sum(Abs($volume - Ref($volume, 1)), {w}) + 1e-12)",
    ),
    "VSUMN": BaseMeta(
        "缩量强度",
        "过去 N 日成交量减少量之和占成交量变化绝对值之和的比例。",
        "Sum(Greater(Ref($volume, 1) - $volume, 0), {w}) / (Sum(Abs($volume - Ref($volume, 1)), {w}) + 1e-12)",
    ),
    "VSUMD": BaseMeta(
        "量能变化强度差",
        "成交量增加幅度总和与减少幅度总和之差，经成交量变化绝对值总和归一化。",
        "(Sum(Greater($volume - Ref($volume, 1), 0), {w}) - Sum(Greater(Ref($volume, 1) - $volume, 0), {w})) / (Sum(Abs($volume - Ref($volume, 1)), {w}) + 1e-12)",
    ),
}

_KBAR_META: list[tuple[str, str, str]] = [
    ("KMID", "实体幅度", "($close - $open) / $open"),
    ("KLEN", "K 线全长", "($high - $low) / $open"),
    ("KMID2", "实体占全长", "($close - $open) / ($high - $low + 1e-12)"),
    ("KUP", "上影线幅度", "($high - Greater($open, $close)) / $open"),
    (
        "KUP2",
        "上影线占比",
        "($high - Greater($open, $close)) / ($high - $low + 1e-12)",
    ),
    ("KLOW", "下影线幅度", "(Less($open, $close) - $low) / $open"),
    (
        "KLOW2",
        "下影线占比",
        "(Less($open, $close) - $low) / ($high - $low + 1e-12)",
    ),
    ("KSFT", "收盘重心偏移", "(2 * $close - $high - $low) / $open"),
    (
        "KSFT2",
        "收盘重心占比",
        "(2 * $close - $high - $low) / ($high - $low + 1e-12)",
    ),
]

_PRICE_META: list[tuple[str, str, str]] = [
    ("OPEN0", "开盘价位置", "$open / $close"),
    ("HIGH0", "最高价位置", "$high / $close"),
    ("LOW0", "最低价位置", "$low / $close"),
    ("VWAP0", "均价位置", "$vwap / $close"),
]

_KBAR_TITLES = {name: title for name, title, _ in _KBAR_META}
_PRICE_TITLES = {name: title for name, title, _ in _PRICE_META}


def _make_catalog() -> tuple[list[dict[str, Any]], dict[str, dict[str, Any]]]:
    factors: list[dict[str, Any]] = []
    by_id: dict[str, dict[str, Any]] = {}

    for name, title, expression in _KBAR_META:
        meta = {
            "id": name,
            "base": name,
            "window": None,
            "title": title,
            "category": "kbar",
            "description": "Qlib Alpha158 K 线形态特征：" + title + "。",
            "expression": expression,
        }
        factors.append(meta)
        by_id[name] = meta

    for name, title, expression in _PRICE_META:
        meta = {
            "id": name,
            "base": name,
            "window": None,
            "title": title,
            "category": "price",
            "description": "Qlib Alpha158 价格结构特征：" + title + "。",
            "expression": expression,
        }
        factors.append(meta)
        by_id[name] = meta

    for base, category in _BASE_ORDER:
        bm = _BASE_META[base]
        for window in WINDOWS:
            name = f"{base}{window}"
            meta = {
                "id": name,
                "base": base,
                "window": window,
                "title": f"{window}日{bm.title}",
                "category": category,
                "description": bm.description,
                "expression": bm.format_for(window),
            }
            factors.append(meta)
            by_id[name] = meta

    return factors, by_id


FACTORS, _BY_ID = _make_catalog()
FACTOR_COUNT = len(FACTORS)
FACTOR_IDS: tuple[str, ...] = tuple(f["id"] for f in FACTORS)
assert FACTOR_COUNT == 158 and len(_BY_ID) == 158, "Alpha158 catalogue must contain 158 unique factors"


def get_catalog() -> dict[str, Any]:
    """Return the complete Alpha158 catalogue grouped for the UI."""
    groups: list[dict[str, Any]] = []
    for category, info in CATEGORY_META.items():
        members = [dict(f) for f in FACTORS if f["category"] == category]
        groups.append(
            {
                "id": category,
                "label": info["label"],
                "description": info["description"],
                "count": len(members),
                "factors": members,
            }
        )
    return {
        "source": "Microsoft Qlib Alpha158",
        "qlibVersion": QLIB_VERSION,
        "license": "MIT",
        "count": FACTOR_COUNT,
        "windows": list(WINDOWS),
        "labelExpression": "Ref($close, -2) / Ref($close, -1) - 1",
        "groups": groups,
        "factors": [dict(f) for f in FACTORS],
    }


def get_factor_meta(name: str) -> dict[str, Any]:
    try:
        return dict(_BY_ID[name])
    except KeyError as exc:  # pragma: no cover - defensive API boundary
        raise KeyError(f"未知的 Qlib Alpha158 因子: {name}") from exc


# ---------------------------------------------------------------------------
# Computation
# ---------------------------------------------------------------------------


def _ensure_columns(frame: pd.DataFrame) -> pd.DataFrame:
    required = {
        "instrument_id",
        "trade_date",
        "open",
        "high",
        "low",
        "close",
        "volume",
        "amount",
    }
    missing = sorted(required.difference(frame.columns))
    if missing:
        raise ValueError(f"行情数据缺少字段: {', '.join(missing)}")
    out = frame.copy()
    for col in ("open", "high", "low", "close", "volume", "amount"):
        out[col] = pd.to_numeric(out[col], errors="coerce").astype("float64")
    out["trade_date"] = pd.to_datetime(out["trade_date"])
    out["_orig_order"] = np.arange(len(out))
    return out.sort_values(["instrument_id", "trade_date"], kind="mergesort")


def _rolling(d: pd.DataFrame, s: pd.Series, window: int, method: str, **kwargs: Any) -> pd.Series:
    """Apply a per-instrument rolling method to ``s``."""
    # Keep the frame's index so arithmetic with the other d-indexed columns
    # aligns correctly even when callers pass a filtered/shuffled frame.
    tmp = pd.DataFrame(
        {"instrument_id": d["instrument_id"].to_numpy(), "_v": s.to_numpy()},
        index=d.index,
    )
    return tmp.groupby("instrument_id", sort=False)["_v"].transform(
        lambda x: getattr(x.rolling(window, min_periods=1), method)(**kwargs)
    )


def _rolling_pair(
    d: pd.DataFrame, x: pd.Series, y: pd.Series, window: int
) -> pd.Series:
    """Rolling correlation within each instrument, with natural NaN handling."""
    out = pd.Series(np.nan, index=d.index, dtype="float64")
    tmp = pd.DataFrame(
        {
            "instrument_id": d["instrument_id"].to_numpy(),
            "_x": x.to_numpy(),
            "_y": y.to_numpy(),
            "_idx": np.arange(len(d)),
        }
    )
    for _, group in tmp.groupby("instrument_id", sort=False):
        corr = group["_x"].rolling(window, min_periods=1).corr(group["_y"])
        out.iloc[group["_idx"].to_numpy()] = corr.to_numpy()
    return out


def _rolling_apply(d: pd.DataFrame, col: str, window: int, func: Callable[[np.ndarray], float]) -> pd.Series:
    return d.groupby("instrument_id", sort=False)[col].transform(
        lambda x: x.rolling(window, min_periods=1).apply(func, raw=True)
    )


def _slope(values: np.ndarray) -> float:
    values = np.asarray(values, dtype="float64")
    valid = np.isfinite(values)
    if valid.sum() < 2:
        return float("nan")
    y = values[valid]
    x = np.arange(len(y), dtype="float64")
    n = float(len(y))
    denom = n * np.dot(x, x) - x.sum() ** 2
    if abs(denom) < 1e-18:
        return float("nan")
    return float((n * np.dot(x, y) - x.sum() * y.sum()) / denom)


def _rsquare(values: np.ndarray) -> float:
    values = np.asarray(values, dtype="float64")
    valid = np.isfinite(values)
    if valid.sum() < 2:
        return float("nan")
    y = values[valid]
    x = np.arange(len(y), dtype="float64")
    n = float(len(y))
    denom_x = n * np.dot(x, x) - x.sum() ** 2
    denom_y = n * np.dot(y, y) - y.sum() ** 2
    if abs(denom_x) < 1e-18 or abs(denom_y) < 1e-18:
        return float("nan")
    corr = (n * np.dot(x, y) - x.sum() * y.sum()) / np.sqrt(denom_x * denom_y)
    return float(corr * corr)


def _residual(values: np.ndarray) -> float:
    values = np.asarray(values, dtype="float64")
    valid = np.isfinite(values)
    if valid.sum() < 2:
        return float("nan")
    y = values[valid]
    x = np.arange(len(y), dtype="float64")
    n = float(len(y))
    denom = n * np.dot(x, x) - x.sum() ** 2
    if abs(denom) < 1e-18:
        return float("nan")
    slope = (n * np.dot(x, y) - x.sum() * y.sum()) / denom
    intercept = y.mean() - slope * x.mean()
    return float(y[-1] - (slope * x[-1] + intercept))


def _idxmax(values: np.ndarray) -> float:
    values = np.asarray(values, dtype="float64")
    if values.size == 0 or not np.isfinite(values).any():
        return float("nan")
    return float(np.nanargmax(values) + 1)


def _idxmin(values: np.ndarray) -> float:
    values = np.asarray(values, dtype="float64")
    if values.size == 0 or not np.isfinite(values).any():
        return float("nan")
    return float(np.nanargmin(values) + 1)


def _safe_ratio(a: pd.Series, b: pd.Series) -> pd.Series:
    return a / b.replace(0, np.nan)


def compute_factor(frame: pd.DataFrame, factor_id: str) -> pd.Series:
    """Compute one raw Alpha158 factor for every row in ``frame``.

    Parameters
    ----------
    frame:
        Long OHLCV table.  Required columns: ``instrument_id``, ``trade_date``,
        ``open``, ``high``, ``low``, ``close``, ``volume``, ``amount``.
    factor_id:
        Any of the 158 IDs from :func:`get_catalog`.

    Returns
    -------
    pandas.Series
        Float values with the same index and original row order as ``frame``.
    """
    meta = get_factor_meta(factor_id)
    d = _ensure_columns(frame)
    base = str(meta["base"])
    window = meta["window"]

    o, h, l, c = d["open"], d["high"], d["low"], d["close"]
    v = d["volume"]
    amount = d["amount"]

    # ---- raw K-bar and price features -------------------------------------
    hl = h - l
    if base == "KMID":
        out = (c - o) / o
    elif base == "KLEN":
        out = hl / o
    elif base == "KMID2":
        out = (c - o) / (hl + 1e-12)
    elif base == "KUP":
        out = (h - np.maximum(o, c)) / o
    elif base == "KUP2":
        out = (h - np.maximum(o, c)) / (hl + 1e-12)
    elif base == "KLOW":
        out = (np.minimum(o, c) - l) / o
    elif base == "KLOW2":
        out = (np.minimum(o, c) - l) / (hl + 1e-12)
    elif base == "KSFT":
        out = (2 * c - h - l) / o
    elif base == "KSFT2":
        out = (2 * c - h - l) / (hl + 1e-12)
    elif base == "OPEN0":
        out = o / c
    elif base == "HIGH0":
        out = h / c
    elif base == "LOW0":
        out = l / c
    elif base == "VWAP0":
        # Bar amount is in CNY and volume is in shares for the TDX warehouse.
        vwap = amount / v.replace(0, np.nan)
        out = vwap / c
    else:
        assert window is not None
        w = int(window)
        prev_c = d.groupby("instrument_id", sort=False)["close"].shift(1)
        prev_v = d.groupby("instrument_id", sort=False)["volume"].shift(1)

        if base == "ROC":
            prev = d.groupby("instrument_id", sort=False)["close"].shift(w)
            out = prev / c
        elif base == "MA":
            out = _rolling(d, c, w, "mean") / c
        elif base == "STD":
            out = _rolling(d, c, w, "std") / c
        elif base == "BETA":
            out = _rolling_apply(d, "close", w, _slope) / c
        elif base == "RSQR":
            out = _rolling_apply(d, "close", w, _rsquare)
            # Qlib masks near-constant windows (std < 2e-5).
            out = out.mask(_rolling(d, c, w, "std").abs() < 2e-5, np.nan)
        elif base == "RESI":
            out = _rolling_apply(d, "close", w, _residual) / c
        elif base == "MAX":
            out = _rolling(d, h, w, "max") / c
        elif base == "MIN":
            out = _rolling(d, l, w, "min") / c
        elif base == "QTLU":
            out = _rolling(d, c, w, "quantile", q=0.8) / c
        elif base == "QTLD":
            out = _rolling(d, c, w, "quantile", q=0.2) / c
        elif base == "RANK":
            out = _rolling(d, c, w, "rank", pct=True)
        elif base == "RSV":
            lo = _rolling(d, l, w, "min")
            hi = _rolling(d, h, w, "max")
            out = (c - lo) / (hi - lo + 1e-12)
        elif base == "IMAX":
            out = _rolling_apply(d, "high", w, _idxmax) / float(w)
        elif base == "IMIN":
            out = _rolling_apply(d, "low", w, _idxmin) / float(w)
        elif base == "IMXD":
            out = (
                _rolling_apply(d, "high", w, _idxmax)
                - _rolling_apply(d, "low", w, _idxmin)
            ) / float(w)
        elif base == "CORR":
            logv = np.log(v + 1.0)
            out = _rolling_pair(d, c, logv, w)
        elif base == "CORD":
            price_ratio = c / prev_c.replace(0, np.nan)
            volume_ratio = v / prev_v.replace(0, np.nan)
            logvr = np.log(volume_ratio + 1.0)
            out = _rolling_pair(d, price_ratio, logvr, w)
        elif base == "CNTP":
            indicator = (c > prev_c).astype("float64")
            indicator = indicator.where(prev_c.notna())
            out = _rolling(d, indicator, w, "mean")
        elif base == "CNTN":
            indicator = (c < prev_c).astype("float64")
            indicator = indicator.where(prev_c.notna())
            out = _rolling(d, indicator, w, "mean")
        elif base == "CNTD":
            up = (c > prev_c).astype("float64").where(prev_c.notna())
            down = (c < prev_c).astype("float64").where(prev_c.notna())
            out = _rolling(d, up, w, "mean") - _rolling(d, down, w, "mean")
        elif base in {"SUMP", "SUMN", "SUMD"}:
            diff = c - prev_c
            gain = diff.clip(lower=0.0)
            loss = (-diff).clip(lower=0.0)
            abs_sum = _rolling(d, diff.abs(), w, "sum")
            gain_sum = _rolling(d, gain, w, "sum")
            loss_sum = _rolling(d, loss, w, "sum")
            if base == "SUMP":
                out = gain_sum / (abs_sum + 1e-12)
            elif base == "SUMN":
                out = loss_sum / (abs_sum + 1e-12)
            else:
                out = (gain_sum - loss_sum) / (abs_sum + 1e-12)
        elif base == "VMA":
            out = _rolling(d, v, w, "mean") / (v + 1e-12)
        elif base == "VSTD":
            out = _rolling(d, v, w, "std") / (v + 1e-12)
        elif base == "WVMA":
            ret = c / prev_c.replace(0, np.nan) - 1.0
            weighted = ret.abs() * v
            out = _rolling(d, weighted, w, "std") / (
                _rolling(d, weighted, w, "mean") + 1e-12
            )
        elif base in {"VSUMP", "VSUMN", "VSUMD"}:
            diff = v - prev_v
            gain = diff.clip(lower=0.0)
            loss = (-diff).clip(lower=0.0)
            abs_sum = _rolling(d, diff.abs(), w, "sum")
            gain_sum = _rolling(d, gain, w, "sum")
            loss_sum = _rolling(d, loss, w, "sum")
            if base == "VSUMP":
                out = gain_sum / (abs_sum + 1e-12)
            elif base == "VSUMN":
                out = loss_sum / (abs_sum + 1e-12)
            else:
                out = (gain_sum - loss_sum) / (abs_sum + 1e-12)
        else:  # pragma: no cover - catalogue and switch must stay in sync
            raise KeyError(f"未实现因子: {factor_id}")

    out = pd.to_numeric(out, errors="coerce").replace([np.inf, -np.inf], np.nan)
    out.index = d["_orig_order"].to_numpy()
    # ``out`` is a float Series with an integer positional index; restore the
    # caller's original index alignment.
    result = pd.Series(np.nan, index=frame.index, dtype="float64")
    result.iloc[out.index.to_numpy(dtype=int)] = out.to_numpy(dtype="float64")
    return result


def compute_alpha158(frame: pd.DataFrame) -> pd.DataFrame:
    """Compute all 158 features (primarily useful for tests / batch research)."""
    return pd.DataFrame({name: compute_factor(frame, name) for name in FACTOR_IDS}, index=frame.index)


__all__ = [
    "WINDOWS",
    "FACTOR_COUNT",
    "FACTOR_IDS",
    "get_catalog",
    "get_factor_meta",
    "compute_factor",
    "compute_alpha158",
    "QLIB_VERSION",
]
