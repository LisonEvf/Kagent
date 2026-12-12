"""区间扫描落库（融合方案 C1）。

**核心规则（G3 / 硬约束 C6）：全部规则命中都落盘，不做任何过滤。**

``entered_kagent`` 只记录「这条命中是否被 Kagent 决策链采用」，
它是**展示用的标记**，不是写盘条件。落盘条数必须等于规则产出条数。

存储布局::

    var/iv/{hday}.parquet        命中明细，一行一条 (sym, iv_idx, rule_id)
    var/iv/{hday}_meta.json      当日扫描元信息（各区间是否跑过 / 质量 / 耗时）

为什么用 parquet 而不是 SQLite：与 Kagent 现有「按日归档」的做法一致
（``live/archive.py``），且按日查询不会被历史数据拖慢。
"""

from __future__ import annotations

import json
import logging
import os
import threading
from datetime import date, timedelta
from pathlib import Path

log = logging.getLogger(__name__)

_COLS = [
    "hday", "iv_idx", "iv_code", "sym", "rule_id", "rule_name",
    "direction", "strength", "evidence_level", "entered_kagent", "basis",
    "confirm", "falsify",
    "z_pts", "pctl120", "close_pos", "upper_shadow", "lower_shadow",
    "body_ratio", "iv_ret", "suppressed_extreme", "pending_missing", "illiquid",
    "triggered_at",
]

_write_lock = threading.Lock()


def iv_dir() -> Path:
    env = os.environ.get("IV_OUT_DIR")
    if env:
        return Path(env)
    return Path(__file__).resolve().parents[2] / "var" / "iv"


# ───────────────────────── 写 ─────────────────────────
def write_day(hday: str, rows: list[dict], meta: dict | None = None) -> Path:
    """写某日的扫描结果。**已存在则合并**（同一天多轮扫描/重启重跑都不丢数据）。

    ``rows`` 里每条必须含 ``_COLS`` 的子集；缺的列补 None。
    合并键 = ``(sym, iv_idx, rule_id)``，后写覆盖前写。
    """
    import pandas as pd

    base = iv_dir()
    base.mkdir(parents=True, exist_ok=True)
    p = base / f"{hday}.parquet"

    new = pd.DataFrame([{c: r.get(c) for c in _COLS} for r in rows], columns=_COLS)
    with _write_lock:
        old = pd.read_parquet(p) if p.exists() else None
        if old is not None and len(old):
            df = pd.concat([old, new], ignore_index=True)
        else:
            df = new
        df = df.drop_duplicates(subset=["sym", "iv_idx", "rule_id"], keep="last")
        tmp = p.with_suffix(".parquet.tmp")
        df.to_parquet(tmp, index=False)
        tmp.replace(p)

        if meta is not None:
            mp = base / f"{hday}_meta.json"
            mtmp = mp.with_suffix(".json.tmp")
            mtmp.write_text(json.dumps(meta, ensure_ascii=False, indent=1), encoding="utf-8")
            mtmp.replace(mp)
    return p


# ───────────────────────── 读 ─────────────────────────
# 列表型列：parquet round-trip 后会变成 numpy.ndarray，
# 读出来必须还原成 list，否则调用方 `if r["confirm"]` 会抛
# "truth value of an empty array is ambiguous"，API 序列化也会变成非标准结构。
_LIST_COLS = ("confirm", "falsify")


def _plain(rec: dict) -> dict:
    """行 → 纯 Python 结构（numpy 数组还原成 list，NaN 还原成 None）。"""
    out = {}
    for k, v in rec.items():
        if k in _LIST_COLS:
            out[k] = [] if v is None else [str(x) for x in list(v)]
        elif v is None:
            out[k] = None
        elif hasattr(v, "item") and not isinstance(v, (str, bytes)):
            out[k] = v.item()
        else:
            out[k] = v
    return out


def _records(df) -> list[dict]:
    return [_plain(r) for r in df.to_dict(orient="records")]


def read_day(hday: str) -> list[dict]:
    """某日全部命中（**不过滤**，只到 hday 为止）。"""
    import pandas as pd

    p = iv_dir() / f"{hday}.parquet"
    if not p.exists():
        return []
    df = pd.read_parquet(p)
    return _records(df)


def read_stock(code: str, *, days: int = 20, end: str | None = None) -> list[dict]:
    """个股跨 ``days`` 个交易日的命中历史（升序）。

    键匹配**按 6 位代码匹配、不依赖市场前缀**：同一个 ``920002`` 在不同地方
    可能写成 ``BJ.920002`` / ``SZ.920002``，按前缀硬匹配会静默查不到
    （2026-12-12 北交所标的因此推演出空结果）。
    """
    import pandas as pd

    end_d = date.fromisoformat(end) if end else date.today()
    hdays = _recent_days(days, end_d)
    out: list[dict] = []
    code6 = _code6(code)
    for hday in hdays:
        p = iv_dir() / f"{hday}.parquet"
        if not p.exists():
            continue
        df = pd.read_parquet(p)
        if df.empty or "sym" not in df:
            continue
        sub = df[df["sym"].astype(str).str[-6:] == code6]
        if len(sub):
            out.extend(_records(sub))
    out.sort(key=lambda r: (str(r.get("hday")), int(r.get("iv_idx") or 0)))
    return out


def _code6(code: str) -> str:
    """``SH.600555`` / ``600555`` / ``920002`` → 后 6 位数字。"""
    digits = "".join(ch for ch in str(code) if ch.isdigit())
    return digits[-6:].zfill(6) if digits else ""


def read_scan_meta(hday: str) -> dict:
    p = iv_dir() / f"{hday}_meta.json"
    if not p.exists():
        return {"hday": hday, "available": False, "intervals": {}}
    meta = json.loads(p.read_text(encoding="utf-8"))
    meta["available"] = True
    return meta


# ───────────────────────── 工具 ─────────────────────────
def _recent_days(n: int, end: date) -> list[str]:
    """截至 ``end``（含）的最近 n 个交易日，降序。"""
    from kagent.data.calendar import is_trading_day

    out: list[str] = []
    cursor = end
    guard = 0
    while len(out) < n and guard < n * 4:
        if is_trading_day(cursor):
            out.append(cursor.strftime("%Y-%m-%d"))
        cursor -= timedelta(days=1)
        guard += 1
    return out


def _norm_code(code: str) -> str:
    """统一成 ``SZ.000001`` 形式，与落库键一致。"""
    from kagent.ivchannel.datasource import _warehouse_key

    return _warehouse_key(code)