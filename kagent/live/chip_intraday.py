"""
Intraday chips: cost distribution built from *minute* traded volume.

Two new 口径 the user asked for:

  A. 当日实时筹码  —— today's minute-by-minute traded volume, decayed by time
  B. 5 日分时筹码  —— the last N trading days of minute volume pooled together
                      (NOT 5 daily bars: that only knows each day's H/L, not where
                       volume actually changed hands)

Algorithm (event volume profile):
    for each minute bar (time, price, vol):
        分钟换手率 = vol / 流通股
        存量 *= (1 - 分钟换手率)          # 老筹码被这批成交换掉
        新筹码 += 分钟换手率 * 价格权重     # 三角核：价 ±tick 内线性衰减
    → 归一化后按价格分箱，导出 avg_cost / profit_ratio / range90 / peak

与 `chips.py` 的日线版本相比，这里的分辨率是**分钟**而不是日内高低点，
所以能反映"今天在哪个价位换手"。数据来源是 opentdx 已落盘的
`data/intraday/YYYY-MM-DD.parquet`（每行一天、全市场分钟成交）。

⚠ 流通股来自日线快照；拿不到时退化为"按分钟量占比的相对换手"，
并在结果里标 `basis="relative"`，不假装是绝对换手率。
"""

from __future__ import annotations

import logging
from datetime import date
from pathlib import Path
from typing import Any

log = logging.getLogger(__name__)

BINS = 56


def _intraday_root() -> Path:
    import os

    env = os.environ.get("OPENTDX_DATA")
    # 与 api_iv_chart._data_root 同一解析方式：仓库 的 opentdx/db/data
    return Path(env) if env else Path(__file__).resolve().parents[2].parent / "opentdx" / "db" / "data"


def _load_minutes(code: str, day: str) -> list[dict]:
    """读某只票某天的分钟成交（升序）。"""
    p = _intraday_root() / "intraday" / f"{day}.parquet"
    if not p.exists():
        return []
    try:
        import pyarrow.parquet as pq

        t = pq.read_table(p, columns=["symbol_key", "time", "price", "vol"])
        df = t.to_pandas()
        key = f"SZ.{code}" if code.startswith(("0", "3")) else f"SH.{code}"
        sub = df[df["symbol_key"].astype(str) == key]
        if sub.empty:
            sub = df[df["symbol_key"].astype(str).str.endswith(code)]
        if sub.empty:
            return []
        sub = sub.sort_values("time")
        return [
            {"t": str(r["time"])[:8], "p": float(r["price"]), "v": float(r["vol"])}
            for _, r in sub.iterrows()
            if float(r["price"]) > 0 and float(r["vol"]) > 0
        ]
    except Exception as exc:  # noqa: BLE001 - 分时筹码是增强项，失败不影响主图
        log.warning("[chip] 读分钟成交失败 %s %s：%s", code, day, exc)
        return []


def _available_days() -> list[str]:
    root = _intraday_root() / "intraday"
    if not root.exists():
        return []
    return sorted((p.stem for p in root.glob("*.parquet")), reverse=True)


def _tri_kernel(prices: list[float], lo: float, hi: float, bins: int = BINS) -> list[float]:
    """把一次成交按三角核摊到价格分箱上（价在 ±half-tick 内线性衰减）。"""
    if hi <= lo:
        return [0.0] * bins
    w = [0.0] * bins
    step = (hi - lo) / (bins - 1)
    half = step * 0.75
    for p in prices:
        i0 = int((p - lo) / step) if step else 0
        for i in range(max(0, i0 - 2), min(bins, i0 + 3)):
            centre = lo + i * step
            d = abs(centre - p)
            w[i] += max(0.0, 1.0 - d / half)
    return w


def intraday_chip(
    code: str,
    day: str | None = None,
    days_n: int = 1,
    float_shares: float | None = None,
) -> dict[str, Any] | None:
    """按分钟成交构建筹码。

    Parameters
    ----------
    code : 6 位代码
    day  : 截止交易日（含）；None = 最近一个有分钟数据的交易日
    days_n : 1 = 当日筹码；5 = 最近 5 个交易日分时成交合并
    float_shares : 流通股（股）；给了就用绝对换手率，否则按相对换手
    """
    avail = _available_days()
    use_days = [d for d in avail if day is None or d <= day][: max(1, days_n)]
    if not use_days:
        return None

    frames: list[dict] = []
    for d in use_days:
        frames.extend(_load_minutes(code, d))
    if len(frames) < 10:
        return None

    prices = [f["p"] for f in frames]
    lo, hi = min(prices), max(prices)
    if hi <= lo:
        hi = lo * 1.001
    bins = _tri_kernel(prices, lo, hi)

    # 存量演化：老筹码被换手率稀释，新成交按价格落位
    total_vol = sum(f["v"] for f in frames) or 1.0
    share = float_shares or 0.0
    basis = "absolute" if share > 0 else "relative"
    held = 1.0
    stock = [0.0] * BINS
    weight_sum = sum(bins) or 1.0
    seed = [b / weight_sum for b in bins]
    for f in frames:
        # 换手率：有流通股用绝对换手（%/bar），否则用"该分钟占全窗口量"的相对权重
        tr = (f["v"] / share) if share > 0 else (f["v"] / total_vol) * len(frames) / 480
        tr = max(0.0, min(tr, 0.5))
        k = _tri_kernel([f["p"]], lo, hi)
        ks = sum(k) or 1.0
        for i in range(BINS):
            stock[i] = stock[i] * (1 - tr) + (k[i] / ks) * tr
        held *= (1 - tr)
        if held <= 0:
            break
    if sum(stock) <= 0:
        stock = seed

    total = sum(stock) or 1.0
    norm = [s / total for s in stock]
    step = (hi - lo) / (BINS - 1)
    grid = [lo + i * step for i in range(BINS)]

    last = frames[-1]["p"]
    profit = sum(w for p, w in zip(grid, norm) if p <= last)
    avg_cost = sum(p * w for p, w in zip(grid, norm))
    peak = grid[max(range(BINS), key=lambda i: norm[i])]

    # 90% 成本区间（累计质量 5%–95%）
    acc = 0.0
    r_lo = r_hi = last
    for p, w in zip(grid, norm):
        acc += w
        if acc >= 0.05 and r_lo == last:
            r_lo = p
        if acc >= 0.95:
            r_hi = p
            break
    else:
        r_hi = grid[-1]

    return {
        "bins": [
            {"price": round(p, 2), "weight": round(w, 6), "profit": p <= last}
            for p, w in zip(grid, norm)
        ],
        "avg_cost": round(avg_cost, 2),
        "profit_ratio": round(profit, 4),
        "range90": [round(r_lo, 2), round(r_hi, 2)],
        "peak": round(peak, 2),
        "last_close": round(last, 2),
        "bars_used": len(frames),
        "method": "intraday-volume-profile",
        "derived": True,
        "basis": basis,
        "window": f"{days_n}d-intraday",
        "days": use_days,
        "window_src": "intraday",
        "as_of": use_days[0],
    }


def float_shares_hint(code: str) -> float | None:
    """用实时报价反推流通股（股数）。

    报价接口不直接给股本，但给了累计成交量与换手率：
        流通股 = 成交量(手) × 100 / (换手率% / 100)
    取数失败或数值离谱（<1e6 股 / >1e13 股）时返回 None，由调用方回落相对换手。
    """
    try:
        from opentdx import MARKET

        from kagent.live.service import market_of

        client = __import__("kagent.live.api", fromlist=["get_service"]).get_service().client()
        mk = MARKET.SH if market_of(code) == "SH" else MARKET.SZ
        info = client.stock_symbol_info(mk, code) or {}
        if isinstance(info, list):
            info = info[0] if info else {}
        vol = float(info.get("vol") or 0)
        turn = float(info.get("turnover") or 0)
        if vol <= 0 or turn <= 0:
            return None
        shares = vol * 100.0 / (turn / 100.0)
        if not (1e6 <= shares <= 1e13):
            return None
        return shares
    except Exception:  # noqa: BLE001 - 反推失败不影响主流程
        return None
