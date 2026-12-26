"""历史行情取数（策略层公用）：日 K 与收盘价，带磁盘缓存与批量报价。

三个消费方都需要它：

- ``kagent.strategy.kelly``：用成交回单的「卖出价 vs 买入均价」算历史胜率；
- ``kagent.strategy.backtest``：用日 K 回放 T+1/T+3/T+5 的收益，得到**盈亏比 b** 与**胜率 p**；
- ``kagent.memory.archive`` 的历史页：回放当天判断在后续交易日的兑现情况。

设计约束：

1. **只读、可缓存**：日 K 一天不变，缓存到 ``data/cache/history/``，命中即返回；
2. **绝不编造**：拿不到就返回 ``None``，由调用方决定降级（统计标注「样本不足」）；
3. **批量优先**：一日多只票的收盘价用一次 ``stock_quotes_fields`` 批量取，
   而不是逐只调用（opentdx 有窗口限流）。
"""

from __future__ import annotations

import json
import threading
from datetime import datetime
from pathlib import Path

from kagent.paths import data_root
CACHE_DIR = data_root() / "cache" / "history"
_LOCK = threading.RLock()

BARS_PER_TICKER = 120     # 缓存根数（足够回放 T+5 与近 20 日位置）


def _path(code: str) -> Path:
    return CACHE_DIR / f"k_{code}.json"


def _market_of(code: str):
    from kagent.data.enums import MARKET

    c = code.strip().upper()
    if c.startswith(("SH", "6", "5")):
        return MARKET.SH
    if c.startswith(("BJ", "4", "8", "92")):
        return MARKET.BJ
    return MARKET.SZ


def _bare(code: str) -> str:
    c = code.strip().upper()
    return c[2:] if c[:2] in ("SH", "SZ", "BJ") else c


def _read_cache(code: str) -> list[dict] | None:
    p = _path(code)
    if not p.exists():
        return None
    try:
        raw = json.loads(p.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError):
        return None
    bars = raw.get("bars") if isinstance(raw, dict) else None
    return bars if isinstance(bars, list) and bars else None


def _write_cache(code: str, bars: list[dict], as_of: str) -> None:
    CACHE_DIR.mkdir(parents=True, exist_ok=True)
    payload = {"code": code, "as_of": as_of,
               "fetched_at": datetime.now().isoformat(timespec="seconds"), "bars": bars}
    tmp = _path(code).with_suffix(".tmp")
    tmp.write_text(json.dumps(payload, ensure_ascii=False), encoding="utf-8")
    tmp.replace(_path(code))


def bars(code: str, client, *, as_of: str = "", refresh: bool = False,
         count: int = BARS_PER_TICKER) -> list[dict]:
    """取日 K（升序：旧 → 新），每根 ``{d,o,h,l,c,v}``。

    缓存键带 ``as_of``（交易日）：同一天重复读命中缓存，换日期自动重取。
    """
    bc = _bare(code)
    if not refresh:
        cached = _read_cache(bc)
        if cached and (not as_of or cached[-1]["d"] >= as_of):
            return cached
    if client is None:
        # 没有实时连接：只能用磁盘缓存，取不到就是空（不编造）
        return _read_cache(bc) or []
    try:
        from kagent.data.enums import ADJUST, PERIOD

        kl = client.stock_kline(_market_of(bc), bc, PERIOD.DAILY, start=0,
                                count=count, adjust=ADJUST.QFQ) or []
    except Exception:  # noqa: BLE001 - 取数失败沿用旧缓存，再不济返回空
        return _read_cache(bc) or []
    out = [{"d": str(k.get("datetime"))[:10],
            "o": float(k.get("open") or 0), "h": float(k.get("high") or 0),
            "l": float(k.get("low") or 0), "c": float(k.get("close") or 0),
            "v": float(k.get("vol") or 0)} for k in kl]
    out = [b for b in out if b["d"] and b["c"] > 0]
    if out:
        _write_cache(bc, out, out[-1]["d"])
    return out


def close_on(bars_list: list[dict], date: str) -> float | None:
    """某交易日的收盘价；那天停牌/不在区间 → ``None``。"""
    for b in reversed(bars_list):
        if b["d"] == date:
            return b["c"] if b["c"] > 0 else None
        if b["d"] < date:
            return None
    return None


def trading_days(bars_list: list[dict]) -> list[str]:
    return [b["d"] for b in bars_list]


def session_dates(as_of: str, bars_list: list[dict], n: int) -> list[str] | None:
    """``as_of`` 起（含）的 n 个交易日；数据不够 → ``None``。"""
    days = trading_days(bars_list)
    if as_of not in days:
        return None
    i = days.index(as_of)
    seg = days[i:i + n]
    return seg if len(seg) == n else None


def has_horizon(as_of: str, bars_list: list[dict], n: int) -> bool:
    """``as_of`` 之后（不含）是否还有 ``n`` 个交易日可回放（T+n 口径）。

    回放用的是「T+0 起第 n 根」，所以需要 ``as_of`` 在列表中的位置满足
    ``index + n < len``——比 :func:`session_dates` 少要一根，专门给 T+N 使用。
    """
    days = trading_days(bars_list)
    if as_of not in days:
        return False
    return days.index(as_of) + n < len(days)


def return_between(bars_list: list[dict], d0: str, d1: str) -> float | None:
    """区间收益（%）：``d0`` 收盘 → ``d1`` 收盘。任一端缺失返回 ``None``。"""
    a = close_on(bars_list, d0)
    b = close_on(bars_list, d1)
    if a is None or b is None or a <= 0:
        return None
    return round((b / a - 1) * 100, 3)


def batch_quotes(codes: list[str], client, fields=None) -> dict[str, dict]:
    """批量取当前报价（收盘价 / 昨收 / 涨跌幅），返回 ``{code: {...}}``。

    用 ``stock_quotes_fields`` 一次请求；失败返回空字典（调用方降级）。
    """
    if not codes or client is None:
        return {}
    from kagent.data.fields import FieldBit, PresetField

    f = fields or (PresetField.BASIC + FieldBit.VOL_RATIO + FieldBit.TURNOVER)
    pairs = [(_market_of(_bare(c)), _bare(c)) for c in codes]
    out: dict[str, dict] = {}
    for i in range(0, len(pairs), 80):     # 分块，避免单次请求过大
        chunk = pairs[i:i + 80]
        try:
            rows = client.stock_quotes_fields(chunk, f) or []
        except Exception as exc:  # noqa: BLE001
            from kagent.runtime import faults as _faults
            _faults.record('silent.strategy.history_data:164', exc, kind="degraded")
            continue
        for r in rows:
            code = _bare(str(r.get("code") or ""))
            pre = float(r.get("pre_close") or 0)
            close = float(r.get("close") or 0)
            out[code] = {
                "close": close,
                "pre_close": pre,
                "chg": round((close / pre - 1) * 100, 2) if pre else 0.0,
                "vol_ratio": float(r.get("vol_ratio") or 0),
                "turnover": float(r.get("turnover") or 0),
                "name": str(r.get("name") or ""),
            }
    return out


def batch_change(codes: list[str], client) -> dict[str, dict]:
    """批量取「5 日 / 20 日涨跌幅（%）」：``{code: {chg_5d, chg_20d}}``。

    D15-30（接线修复）：``selection.evaluate_member`` 的 ``MAX_GAIN_5D`` 过滤与
    ``position`` 打分需要这两个字段，但快照与板块成分接口都不返回它们——
    此前 ``chg_5d/chg_20d`` 在 live 里恒为 None，追高过滤永远不触发、位置分恒
    0.5（等于这条规则从未上线）。opentdx 的批量报价接口已有现成字段
    ``FieldBit.CHANGE_5D_PCT / CHANGE_20D_PCT``，一次 80 只，全市场 ~1.5s。

    返回缺字段的 code 不出现（调用方保留 ``None``，不编 0）。失败按块跳过，
    由调用方决定是否记为降级；本函数不抛异常。
    """
    if not codes or client is None:
        return {}
    from kagent.data.fields import FieldBit, PresetField

    fields = PresetField.BASIC + FieldBit.CHANGE_5D_PCT + FieldBit.CHANGE_20D_PCT
    out: dict[str, dict] = {}
    for i in range(0, len(codes), 80):
        chunk = codes[i:i + 80]
        pairs = [(_market_of(_bare(c)), _bare(c)) for c in chunk]
        try:
            rows = client.stock_quotes_fields(pairs, fields) or []
        except Exception as exc:  # noqa: BLE001 - 单块失败不拖垮整批
            from kagent.runtime import faults as _faults

            _faults.record("silent.strategy.history_data:batch_change", exc,
                           kind="degraded")
            continue
        for r in rows:
            code = _bare(str(r.get("code") or ""))
            if not code:
                continue
            item: dict = {}
            for key, src in (("chg_5d", "change_5d_pct"), ("chg_20d", "change_20d_pct")):
                v = r.get(src)
                try:
                    item[key] = None if v is None else round(float(v), 2)
                except (TypeError, ValueError):
                    item[key] = None
            out[code] = item
    return out


def reset_cache_for_tests() -> None:
    """测试隔离：清空内存锁状态（磁盘缓存由测试自行指向 tmp）。"""
    with _LOCK:
        pass
