"""分钟研究面板：只读取 ``quality='OK'``，并提供统一成交量单位。

为什么另开入口：
- warehouse 的 ``md.intraday_minute`` 有 670 个旧交易日为 ``PARTIAL``（2023-12-21
  至 2026-10-08）；旧的显示/兼容链路 ``intraday_store`` 仍保留其历史数据。
- 研究/新分析不能直接拿 PARTIAL 与 OK 混在一起；本模块的默认且唯一的行为是
  **只要 quality='OK'**，并在 SQL 和返回 DataFrame 上双重校验。
- 仓库 minute ``volume`` 是手（LOT），日线 ``md.bar.volume`` 是股。研究面板同时
  保留 ``volume_lots`` 与换算后的 ``volume_shares``；下游只消费 shares，避免
  把两种单位相加。``volume_multiplier`` 缺失时 shares 为 None，不用 1/100 猜。
- 收盘后 ``quality=OK`` 也可能包含停牌/未上市 ETF 的 240 条全 0 行（实测 12-25
  有 56 只）；``last_price<=0`` 的行不是可研究价格，统一剔除。

这个模块不猜缺失值、不把 PARTIAL 当 OK，也不把分钟时间当作交易所原始时间：
``time_inferred`` 原样保留供调用方标注。
"""
from __future__ import annotations

from collections.abc import Sequence

import numpy as np
import pandas as pd

REQUIRED_COLUMNS = (
    "instrument_id", "trade_date", "minute_at", "last_price", "avg_price",
    "volume", "volume_unit", "volume_multiplier", "time_inferred", "quality",
)


def normalize_minute_frame(
    frame: pd.DataFrame,
    *,
    quality: str = "OK",
) -> pd.DataFrame:
    """过滤质量并统一单位；不修改输入。

    ``quality`` 默认 ``"OK"``；传 ``None`` 表示不筛选（仅用于质量对照，
    不应进入正式研究结论）。返回列至少包括 ``volume_lots`` 与
    ``volume_shares``，其中 ``volume_shares`` 仅在单位可识别时非空。
    """
    missing = [c for c in REQUIRED_COLUMNS if c not in frame.columns]
    if missing:
        raise ValueError(f"minute frame 缺少列: {missing}")
    out = frame.copy()
    out["quality"] = out["quality"].astype(str).str.upper()
    if quality is not None:
        want = str(quality).upper()
        out = out[out["quality"] == want].copy()
    out["volume_lots"] = pd.to_numeric(out["volume"], errors="coerce")
    mult = pd.to_numeric(out["volume_multiplier"], errors="coerce")
    unit = out["volume_unit"].astype(str).str.upper()
    # Only LOT is present in the current warehouse; SHARE is supported for
    # future incoming data. Unknown unit -> None, never assume 100.
    shares = np.where(unit == "LOT", out["volume_lots"].to_numpy() * mult.to_numpy(),
                      np.where(unit == "SHARE", out["volume_lots"].to_numpy(), np.nan))
    out["volume_shares"] = shares.astype("float64")
    out["price"] = pd.to_numeric(out["last_price"], errors="coerce")
    # 0 价不是价格：停牌/未上市 ETF 在 canonical 里也会是 quality=OK 的 240 行
    # last_price=0、volume=0。研究入口先剔除，避免零收益/零价污染因子。
    out = out[out["price"].notna() & (out["price"] > 0)].copy()
    out["avg_price"] = pd.to_numeric(out["avg_price"], errors="coerce")
    out["minute_at"] = pd.to_datetime(out["minute_at"])
    out["trade_date"] = pd.to_datetime(out["trade_date"]).dt.date
    return out.sort_values(["instrument_id", "minute_at"], kind="mergesort").reset_index(drop=True)


def load_minute_panel(
    day: str,
    *,
    symbols: Sequence[str] | None = None,
    quality: str = "OK",
) -> dict:
    """从 canonical v_minutes 读取某日 strict 分钟面板。

    返回 ``{"rows": DataFrame, "meta": {...}}``。没有数据返回空 DataFrame，
    不是异常；任何质量不合格行不会进入 rows。只读，不写缓存。
    """
    from kagent.data import api as market_data

    day = str(day)[:10]
    rows = market_data.minute_panel_rows(
        day, quality=quality,
        symbols=[str(s) for s in symbols] if symbols else None,
    )
    if not rows:
        return {"rows": pd.DataFrame(), "meta": {
            "trade_date": day, "quality": quality, "rows": 0,
            "unit": "volume_shares = volume_lots * volume_multiplier (LOT only)",
        }}
    raw = pd.DataFrame(rows)
    frame = normalize_minute_frame(raw, quality=quality)
    return {
        "rows": frame,
        "meta": {
            "trade_date": day,
            "quality": quality,
            "rows": len(frame),
            "symbols": int(frame["instrument_id"].nunique()) if len(frame) else 0,
            "a_share_time_inferred_all": bool(frame["time_inferred"].fillna(False).all()) if len(frame) else None,
            "unit": "volume_shares = volume_lots * volume_multiplier (LOT only)",
        },
    }


def available_ok_days() -> list[str]:
    """实际有 quality=OK 分钟数据的交易日（升序）；只读。"""
    from kagent.data import api as market_data

    return market_data.minute_ok_days()


__all__ = ["available_ok_days", "load_minute_panel", "normalize_minute_frame"]
