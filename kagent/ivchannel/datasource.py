"""回补用的数据源适配（融合方案 B2 的取数层）。

**唯一职责**：给定 (symbol, hday)，拉回该日 240 分钟的分时行。
不做任何计算、不缓存、不重试重排（限速与重试由 ``backfill.py`` 控制）。

输出列与 ``db/data/intraday/{hday}.parquet`` 保持同构：
``symbol_key / time / price / vol / avg``

其中：

- ``price`` = 该分钟**最后一笔**成交价（接口原生口径，**不是**形态计算用价）；
- ``vol``   = 该分钟成交量（手）；
- ``avg``   = **当日累计均价**（接口原生口径）。真正的分钟 VWAP 要靠
  ``(avg_m·CumV_m − avg_{m−1}·CumV_{m−1}) / (CumV_m − CumV_{m−1})`` 差分重建，
  这一步在 ``bars.py`` 里做（scanner M1），**不在这里做**——回补只负责搬运原始数据。

连接策略（DEC-03）：每个回补进程**自己持一条连接**，不与 Kagent 主链路共享。
"""

from __future__ import annotations

import os
import threading
from datetime import date

_lock = threading.Lock()
_client = None


def _market_of(sym: str) -> str:
    """把 symbol_key 映射到 SH / SZ / BJ。

    优先用 Kagent 既有的 :func:`market_of`（有前缀时直返回）；
    裸代码（如 ``000001``）它返回 ``''``，这里按首位数字兜底补判。
    """
    from kagent.data.normalize import market_of

    m = market_of(str(sym))
    if m:
        return m
    digits = "".join(ch for ch in str(sym) if ch.isdigit())
    # 北交所 920xxx 也以 9 开头：必须先判 92/8/4，再判沪市 6/5/9。
    # 旧顺序把 920023 判成 SH，于是 12-15/12-16 的 359 只北交所票
    # 在回补里全部静默漏掉（data/intraday 只有 SH/SZ，无 BJ）。
    if digits.startswith(("4", "8", "92")):
        return "BJ"
    if digits.startswith(("6", "5", "9")):
        return "SH"
    return "SZ"


def _bare(sym: str) -> str:
    """去掉市场前缀，只留 6 位代码。

    不用 ``normalize.bare``：它对 ``SZ.000001`` 这种带点的写法会留下 ``.000001``。
    这里自己剥，保证只在开头匹配前缀。
    """
    s = str(sym).strip().upper()
    for p in ("SH", "SZ", "BJ"):
        if s.startswith(p):
            s = s[len(p):]
            break
    return s.lstrip(".").strip()


def _ensure_client():
    """单例客户端（进程内一条连接）。

    参考 ``kagent/data/adapter.py`` 的做法：``TdxClient()`` 后显式 ``connect()``。
    """
    global _client
    with _lock:
        if _client is not None:
            return _client
        import opentdx

        host = os.environ.get("OPENTDX_HOST")
        port = os.environ.get("OPENTDX_PORT")
        if host and port:
            _client = opentdx.TdxClient(host=host, port=int(port))
        else:
            _client = opentdx.TdxClient()
        if hasattr(_client, "connect"):
            try:
                _client.connect()
            except Exception as exc:  # noqa: BLE001 - 惰性连接也算可用
                from kagent.runtime import faults as _faults
                _faults.record('silent.ivchannel.datasource:83', exc, kind="degraded")
        return _client


def fetch_intraday(sym: str, hday: str) -> list[dict] | None:
    """拉一只票某一日的分时。异常向上抛（由 backfill 计数失败）。"""
    import opentdx

    c = _ensure_client()
    market = getattr(opentdx.MARKET, _market_of(sym))
    d = date.fromisoformat(hday)
    rows = c.stock_tick_chart(market, _bare(sym), query_date=d)
    if not rows:
        return []
    out: list[dict] = []
    for r in rows:
        t = r.get("time")
        if t is None:
            continue
        out.append(
            {
                # ⚠️ 键格式必须与数仓完全一致（实测 db/data/intraday/2026-10-19.parquet）：
                #   symbol_key : "SH.600153" / "SZ.000001"（市场前缀 + 点）
                #   time       : datetime.time 类型（不是字符串）
                # 否则合并后会变成两套键，同一分钟出现两条记录。
                "symbol_key": _warehouse_key(sym),
                "time": _to_time(t),
                "price": _f(r.get("price")),
                "vol": _f(r.get("vol")),
                "avg": _f(r.get("avg")),
            }
        )
    return out


def _warehouse_key(sym: str) -> str:
    """``000001`` → ``SZ.000001``（与 dim/fakt 数仓口径一致）。"""
    m = _market_of(sym)
    return f"{m}.{_bare(sym)}"


def _to_time(t):
    """``09:30`` / ``09:30:00`` / ``time`` → :class:`datetime.time`。"""
    from datetime import time as _time

    if isinstance(t, _time):
        return t
    s = str(t)
    parts = s.split(":")
    h = int(parts[0])
    mi = int(parts[1]) if len(parts) > 1 else 0
    sec = int(parts[2]) if len(parts) > 2 else 0
    return _time(h, mi, sec)


def _f(v):
    try:
        return float(v)
    except (TypeError, ValueError):
        return None


def close() -> None:
    """释放连接（进程退出时调用）。"""
    global _client
    with _lock:
        c, _client = _client, None
    try:
        if c is not None and hasattr(c, "close"):
            c.close()
    except Exception as exc:  # noqa: BLE001
        from kagent.runtime import faults as _faults
        _faults.record('silent.ivchannel.datasource:156', exc, kind="degraded")
