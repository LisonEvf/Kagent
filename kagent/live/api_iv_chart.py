"""分时分析接口（融合方案 C3 的扩展）：周期切换 / 历史分时 / 量价筹码竞价 / 规则标注。

## 与 ``/stock/{code}`` 的区别

| | ``/stock/{code}`` | ``/api/v2/iv/chart/{code}`` |
|---|---|---|
| 日期 | 只支持**当日** | 支持**任意历史交易日** |
| 周期 | 固定日线 + 当日分时 | **1/5/15/30/60 分钟** 可切 |
| 内容 | K线 + 分时 + 资金 + 板块 | 分时 + 分钟量 + 筹码 + 竞价 + **规则标注** |
| 来源 | 实时接口 | **本地数仓优先**（历史），实时兜底 |

## 为什么历史走本地数仓

历史分时**只能逐只查**（单只约 18 ms，无批量接口）。前端切换标的时若每次都现拉，
体验会很差；而本地 ``db/data/intraday`` 已经是整日文件，读一只只要几毫秒。

所以：**日期 < 今天 → 读本地；日期 = 今天 → 调实时接口。**

## 规则标注

标注来自 ``ivchannel.store``（区间扫描落库）。每个标注点是一个**区间**而非单个时点：

- ``x0/x1``：区间在分时图上的起止位置（分钟序号）；
- ``rule_id/rule_name/direction``：命中了什么规则；
- ``evidence_level``：证据等级（O / O1 / M1 / M2）。

**同一标的同一分钟可能命中多条规则**，全部返回、不做过滤（与 G3 一致）。
"""

from __future__ import annotations

import logging
import threading
import time
from datetime import date
from pathlib import Path

from fastapi import APIRouter, HTTPException, Query

from kagent.live import cache_policy as _TTL

log = logging.getLogger(__name__)

router = APIRouter(prefix="/api/v2/iv", tags=["iv-channel"])

# 允许的周期（分钟）
PERIODS = (1, 5, 15, 30, 60)

# 分时结果缓存：同一只票/同一天/同一周期只算一次（读 parquet 很贵）
_CHART_CACHE: dict = {}
_CHART_LOCK = threading.Lock()


def _data_root() -> Path:
    """数仓根目录，统一由 :func:`kagent.paths.data_root` 解析。"""
    from kagent import paths

    return paths.data_root()


def _bare(code: str) -> str:
    s = str(code).strip().upper()
    for p in ("SH", "SZ", "BJ"):
        if s.startswith(p):
            s = s[len(p):]
            break
    return s.lstrip(".")


def _market_key(code: str) -> str:
    """``000001`` → ``SZ.000001``（与数仓 symbol_key 一致）。"""
    from kagent.ivchannel.datasource import _warehouse_key

    return _warehouse_key(code)


def _valid_code6(code: str) -> str | None:
    """只接受 6 位数字代码；``sh`` / ``0`` / 空串都不是代码。

    这是 ``_load_history`` 后缀回退的前置门：修前 ``endswith(_bare('sh'))``
    等于 ``endswith('')`` → 匹配全市场 1,339,440 行 → 前端 1.3M 根 bar
    在 ``Math.min(...prices)`` 上 RangeError 栈溢出，整页崩溃。
    """
    bare = _bare(code)
    if len(bare) == 6 and bare.isascii() and bare.isdigit():
        return bare
    return None


@router.get("/chart/{code}")
def iv_chart(
    code: str,
    day: str | None = Query(default=None, description="YYYY-MM-DD；缺省=今天（实时）"),
    period: int = Query(default=1, description="1/5/15/30/60 分钟"),
) -> dict:
    """分时分析数据：价 / 量 / 均价 / 筹码 / 竞价 / 规则标注。"""
    if period not in PERIODS:
        raise HTTPException(status_code=400, detail=f"period 必须是 {PERIODS} 之一")

    target = day or date.today().strftime("%Y-%m-%d")
    is_today = target == date.today().strftime("%Y-%m-%d")
    from kagent.live.freshness import now_iso, stamp

    built_at = now_iso()

    # 缓存：单票单日单周期结果。当日 12s（要新鲜），历史 10 分钟（不会变）。
    # 键里带 ``day or today``：请求「今天」与显式请求「12-11」可能拿到同一批
    # 行情，但 is_today 不同、标注日期不同，不能共用一份缓存。
    ck = (code, target, period)
    now = time.time()
    with _CHART_LOCK:
        hit = _CHART_CACHE.get(ck)
        if hit and now - hit[0] < (_TTL.CHART_TODAY if is_today else _TTL.CHART_HISTORY) \
                and hit[1].get("day") == target:
            return hit[1]

    payload: dict = {
        "code": code,
        "day": target,
        "period": period,
        "is_today": is_today,
        "bars": [],
        "auction": None,
        "chips": None,
        "iv_marks": [],
        "quality": "ok",
        "ohlc_quality": "CLOSE_ONLY",
        "meta": stamp(observed_at=built_at, ttl_s=_TTL.CHART_TODAY if is_today else None,
                      finalized=not is_today, stale=False, source="local",
                      quality="ok", units={"price": "CNY", "volume": "lot"}),
    }

    if _valid_code6(code) is None:
        # 早退：无效代码不进入实时取数 / 历史后缀回退（修前 'sh' 会拿到全市场 1.3M 行，
        # 前端 Math.min(...bars) 栈溢出崩溃）。
        payload["quality"] = "missing"
        payload["source"] = "local:invalid-code"
        payload["meta"].update(quality="missing", source="local")
        return payload

    if is_today:
        rows, quality, src = _load_today(code)
    else:
        rows, quality, src = _load_history(code, target)

    payload["quality"] = quality
    payload["source"] = src
    payload["meta"].update(quality=quality, source=str(src).split(":")[0] or "local")
    # ⚠️ 规则标注必须用**实际取到行情的那一天**，不能用请求日。
    #
    # 2026-12-12（周六）实测：请求 day=今天 → `_load_today` 回退到上一交易日
    # `prev:2026-12-11` 的行情，但这里仍拿 target(12-12) 去读规则命中，
    # 结果永远是 0 条——**图上一条色带都不显示**，而且接口返回 200 不报错。
    # 用户在周末/盘前打开分时，看到的就是「有分时、没标注」。
    bars_day = _bars_day(src, target)
    if not rows:
        return payload

    payload["bars"] = _aggregate(rows, period)
    payload["auction"] = _auction(rows)
    payload["iv_marks"] = _iv_marks(code, bars_day, payload["bars"], period)
    try:
        payload["chips"] = _chips(code, target)
    except Exception as exc:  # noqa: BLE001 - 筹码是派生数据，失败不影响主图
        log.info("[iv] 筹码计算失败 %s：%s", code, exc)

    # 集合竞价逐笔（09:15–09:25）：优先用该交易日落盘，其次当日实时
    payload["auction_ticks"], payload["auction_src"] = _auction_ticks(code, target)
    with _CHART_LOCK:
        _CHART_CACHE[ck] = (time.time(), payload)
        if len(_CHART_CACHE) > 400:          # 简单上限，避免无限增长
            for k in list(_CHART_CACHE)[:200]:
                _CHART_CACHE.pop(k, None)
    return payload


# ───────────────────────── 取数 ─────────────────────────
def _norm_rows(raw: list[dict]) -> list[dict]:
    """统一成 ``{t: "HH:MM", price, vol, avg}``（按时间升序）。"""
    out: list[dict] = []
    for r in raw or []:
        t = r.get("time")
        if t is None:
            continue
        s = str(t)
        hhmm = s[:5] if len(s) >= 5 and s[2] == ":" else s
        try:
            out.append({
                "t": hhmm,
                "price": float(r.get("price")) if r.get("price") is not None else None,
                "vol": float(r.get("vol") or 0.0),
                "avg": float(r.get("avg")) if r.get("avg") is not None else None,
            })
        except (TypeError, ValueError):
            continue
    return out


def _auction_ticks(code: str, day: str | None = None) -> tuple[list[dict], str]:
    """竞价逐笔：返回 ``(ticks, src)``，src ∈ {"local", "live", "none"}。

    优先级：
    1. 该交易日的落盘文件 `auction/{day}.parquet`（结构与 intraday 相同）；
    2. 当日且无落盘 → 实时 `stock_auction`；
    3. 其余 → 空（历史覆盖率有限，不拿别的日子冒充）。
    """
    import pyarrow.parquet as pq

    target = day or date.today().strftime("%Y-%m-%d")
    p = _data_root() / "auction" / f"{target}.parquet"
    if p.exists():
        try:
            t = pq.read_table(p, columns=["symbol_key", "time", "price", "matched", "unmatched"])
            df = t.to_pandas()
            key = _market_key(code)
            sub = df[df["symbol_key"].astype(str) == key]
            if sub.empty:
                sub = df[df["symbol_key"].astype(str).str.endswith(code)]
            if not sub.empty:
                sub = sub.sort_values("time")
                out = []
                for _, r in sub.iterrows():
                    price = float(r["price"] or 0)
                    if price <= 0:
                        continue
                    out.append({
                        "t": str(r["time"])[:8],
                        "price": round(price, 2),
                        "matched": int(r["matched"] or 0),
                        "unmatched": int(r["unmatched"] or 0),
                    })
                return out, "local"
        except Exception as exc:  # noqa: BLE001 - 落盘读取失败退回实时
            log.info("[iv] 历史竞价读取失败 %s %s：%s", code, target, exc)

    if day and day != date.today().strftime("%Y-%m-%d"):
        return [], "none"

    try:
        from kagent.data.enums import MARKET

        from kagent.live.api import get_service
        from kagent.live.service import market_of

        svc = get_service()
        mk = MARKET.SH if market_of(code) == "SH" else MARKET.SZ
        raw = svc.client().stock_auction(mk, code) or {}
        out: list[dict] = []
        for it in (raw.get("items") or []):
            t = it.get("time")
            price = float(it.get("price") or 0)
            if t is None or price <= 0:
                continue
            out.append({
                "t": t.strftime("%H:%M:%S") if hasattr(t, "strftime") else str(t)[:8],
                "price": round(price, 2),
                "matched": int(it.get("matched") or 0),
                "unmatched": int(it.get("unmatched") or 0),
            })
        return out, ("live" if out else "none")
    except Exception as exc:  # noqa: BLE001
        log.info("[iv] 竞价逐笔不可用 %s：%s", code, exc)
        return [], "none"

def _load_history(code: str, day: str) -> tuple[list[dict], str, str]:
    bare = _valid_code6(code)
    if bare is None:
        # 不是 6 位代码就不读全市场文件。否则 'sh' / '0' 的 suffix 回退会把
        # 1.3M 行全喂给 _aggregate → 前端 Math.min(...bars) 栈溢出（已复现）。
        return [], "missing", "local:invalid-code"
    # 历史分钟唯一源：tdxview canonical + DataService（旧 data/intraday 已退役）。
    try:
        from kagent.data import api as market_data

        rows = market_data.load_day_minutes(code, day)
    except Exception as exc:  # noqa: BLE001 - 迁入数据源失败绝不能影响本地历史读取
        log.info("[iv] tdxview 历史分钟不可用 %s %s：%s", code, day, exc)
        rows = None
    if rows:
        return rows, "ok", "tdxview:md.intraday_minute"
    return [], "missing", "local:missing"


def _fetch_live_intraday(code: str) -> list[dict]:
    """问 opentdx 的分时接口（与服务层 `_build_stock` 同一条取数路径）。

    ⚠ 历史 bug：这里曾调用 `get_service().intraday(code)` —— 服务层没有这个方法，
    异常被 except 吞掉后静默退到"今天的本地文件"（当日未落盘 → 空），
    表现为**盘中/盘后分时页永远是空的**，后端只在日志里留一行 warning。
    """
    from kagent.live.api import get_service
    from kagent.live.service import market_of

    svc = get_service()
    raw = svc._retry(  # noqa: SLF001 - 复用服务层重试/校验，避免两套取数逻辑
        # stock_tick_chart 需要 MARKET 枚举；传字符串 market key 会静默返回 0 条
        lambda: svc.client().stock_tick_chart(market_of(code), _bare(code)),
        tries=3,
        delay=0.5,
        validate=lambda r: bool(r),
    ) or []
    return _norm_rows(raw)


def _previous_history_day(code: str, today: str) -> tuple[str, list[dict]]:
    """最近一个"有这只票分时"的历史交易日（不含今天）。"""
    from kagent.data import api as market_data

    days = list(reversed(market_data.available_days(before=today)))
    for d in days[:8]:                      # 最多往回找 8 个交易日
        rows, _q, _src = _load_history(code, d)
        if rows:
            return d, rows
    return "", []


def _load_today(code: str) -> tuple[list[dict], str, str]:
    """当日分时；当日没有就回退到**前一个交易日**。

    ``source``：``live`` / ``prev:YYYY-MM-DD`` / ``fallback:...``，
    前端据此提示"当前显示的是前一个交易日"。
    """
    if _valid_code6(code) is None:
        # 与 _load_history 同一道门：无效代码不进入实时取数。
        return [], "missing", "local:invalid-code"
    today = date.today().strftime("%Y-%m-%d")
    try:
        rows = _fetch_live_intraday(code)
        if rows:
            return rows, "ok", "live"
    except Exception as exc:  # noqa: BLE001
        log.warning("[iv] 实时分时取数失败 %s：%s (%s)", code, type(exc).__name__, exc)

    prev_day, prev_rows = _previous_history_day(code, today)
    if prev_rows:
        return prev_rows, "ok", f"prev:{prev_day}"

    rows, quality, src = _load_history(code, today)
    return rows, quality, f"fallback:{src}"


# ───────────────────────── 聚合 ─────────────────────────
def _bucket_end_label(start_idx: int, period: int) -> str:
    """桶结束的墙钟标签（上午止于 11:30、下午止于 15:00）。

    与仓库/上游的 60m 桶边界一致：09:30–10:30 的桶叫 10:30，而不是块首 09:30；
    但 Kagent 前端沿用 ``t`` 为块首，这里只把结束时刻放进 ``bucket_end``，
    不改 ``t`` 的旧语义（``_iv_marks`` 按 ``t`` 定位）。
    """
    if start_idx < 120:
        minutes = 9 * 60 + 30 + start_idx + period
        minutes = min(minutes, 11 * 60 + 30)
    else:
        minutes = 13 * 60 + (start_idx - 120) + period
        minutes = min(minutes, 15 * 60)
    return f"{minutes // 60:02d}:{minutes % 60:02d}"


def _aggregate_legacy(rows: list[dict], period: int) -> list[dict]:
    """非标准分钟标签的兜底：仍按行序切块（保留旧行为）。"""
    out: list[dict] = []
    for i in range(0, len(rows), period):
        chunk = rows[i : i + period]
        prices = [c["price"] for c in chunk if c["price"] is not None]
        if not prices:
            continue
        out.append({
            "t": chunk[0]["t"],
            "o": prices[0],
            "h": max(prices),
            "l": min(prices),
            "c": prices[-1],
            "v": sum(c["vol"] for c in chunk),
            "avg": chunk[-1]["avg"],
            "bucket_start": chunk[0]["t"],
            "bar_count": len(chunk),
            "ohlc_quality": "CLOSE_ONLY",
        })
    return out


def _aggregate(rows: list[dict], period: int) -> list[dict]:
    """把 1 分钟原始行聚合成 N 分钟 K 线。

    - **按交易时段锚定的桶**：``09:30→0, 11:29→119, 13:00→120, 14:59→239``
      （复用 ``scanner_core.bars.minute_index``），桶 = ``idx//period``。
      旧实现按 ``range(0, len(rows), period)`` 按行号切——缺行/半日会让整个
      上午的桶错位（10:33 的第一行会被当成 10:30 的桶首）。
    - ``t`` 仍是**块首**标签（兼容前端与 ``_iv_marks`` 的定位）；另给
      ``bucket_start/bucket_end/bar_count/ohlc_quality``。
    - ``h/l`` 是块内分钟末笔价的极值（没有分钟内高低点），所以统一标
      ``ohlc_quality="CLOSE_ONLY"``，不冒充真实 OHLC。
    """
    try:
        from kagent.scanner_core.bars import index_to_label, minute_index
    except ImportError:
        return _aggregate_legacy(rows, period)

    if period == 1:
        out: list[dict] = []
        for r in rows:
            try:
                idx = minute_index(str(r.get("t") or ""))
            except (ValueError, TypeError):
                return _aggregate_legacy(rows, period)
            out.append({
                "t": r["t"],
                "o": r["price"],
                "h": r["price"],
                "l": r["price"],
                "c": r["price"],
                "v": r["vol"],
                "avg": r["avg"],
                "bucket_start": r["t"],
                "bucket_end": _bucket_end_label(idx, 1),
                "bar_count": 1,
                "ohlc_quality": "CLOSE_ONLY",
            })
        return out
    try:
        keyed: list[tuple[int, dict]] = []
        for r in rows:
            keyed.append((minute_index(str(r.get("t") or "")), r))
    except (ValueError, TypeError):
        return _aggregate_legacy(rows, period)

    buckets: dict[int, list[dict]] = {}
    for idx, r in keyed:
        buckets.setdefault(idx // period, []).append(r)

    out: list[dict] = []
    for bucket_idx in sorted(buckets):
        chunk = buckets[bucket_idx]
        prices = [c["price"] for c in chunk if c["price"] is not None]
        if not prices:
            continue
        start_idx = bucket_idx * period
        out.append({
            "t": index_to_label(start_idx),
            "o": prices[0],
            "h": max(prices),
            "l": min(prices),
            "c": prices[-1],
            "v": sum(c["vol"] for c in chunk),
            # 区间末端累计均价（口径与数仓一致）
            "avg": chunk[-1]["avg"],
            "bucket_start": index_to_label(start_idx),
            "bucket_end": _bucket_end_label(start_idx, period),
            "bar_count": len(chunk),
            "ohlc_quality": "CLOSE_ONLY",
        })
    return out


# ───────────────────────── 竞价 ─────────────────────────
def _auction(rows: list[dict]) -> dict | None:
    """竞价：09:30 那一分钟的量即集合竞价撮合量（数仓口径）。"""
    first = next((r for r in rows if r["t"] == "09:30"), None)
    if first is None:
        return None
    total = sum(r["vol"] for r in rows) or 1.0
    return {
        "t": "09:30",
        "vol": first["vol"],
        "price": first["price"],
        "ratio_of_day": round(first["vol"] / total, 4),
        "note": "09:30 bar 含集合竞价撮合量（DEC-15），量能规则默认排除",
    }


# ───────────────────────── 筹码 ─────────────────────────
def _chips(code: str, day: str) -> dict | None:
    """筹码分布：用**截至该日**的日线做换手衰减 + 三角核（派生数据）。

    直接用 Kagent 已有的 ``kagent.live.chips.chip_distribution``，
    不另写一套算法——两处实现必然漂移（R9 同类问题）。
    """
    from kagent.live.chips import chip_distribution

    root = _data_root() / "fakt_kline" / "4" / "1"
    if not root.exists():
        return None
    target = next(iter(root.glob(f"*_{_bare(code)}.parquet")), None)
    if target is None:
        return None

    import pyarrow.parquet as pq

    df = pq.read_table(target).to_pandas().sort_values("dt")
    df = df[df["dt"].astype(str) < day]        # 只用该日之前（禁止未来函数）
    if len(df) < 20:
        return None
    bars = [
        {
            "d": str(r["dt"])[:10],
            "o": float(r["open"]), "h": float(r["high"]),
            "l": float(r["low"]), "c": float(r["close"]),
            "v": float(r["vol"]), "amt": float(r.get("amount") or 0),
            "turnover": float(r.get("turnover") or 0),
        }
        for _, r in df.iterrows()
    ]
    out = chip_distribution(bars)
    if not isinstance(out, dict):
        return None
    out["derived"] = True
    out["as_of"] = day
    return out


# ───────────────────────── 规则标注 ─────────────────────────
def _bars_day(src: str, target: str) -> str:
    """从 ``source`` 解析「这批 bars 实际属于哪一天」。

    ``source`` 的取值（见 ``_load_today`` / ``_load_history``）：

    - ``live`` / ``ok``            → 就是请求日 ``target``；
    - ``prev:YYYY-MM-DD``          → 回退到了上一交易日，**必须用这个日期**；
    - ``fallback:xxx:YYYY-MM-DD``  → 其他回退，取末尾日期；
    - 其他                          → 保守用 ``target``。
    """
    s = str(src or "")
    if ":" in s:
        tail = s.rsplit(":", 1)[-1]
        if len(tail) == 10 and tail[4] == "-" and tail[7] == "-":
            return tail
    return target


def _iv_marks(code: str, day: str, bars: list[dict], period: int) -> list[dict]:
    """把当日区间扫描的命中映射到分时图的 x 位置。

    返回**每一条命中**，不做过滤（G3）。同一区间可能有多条规则。
    """
    try:
        from kagent.ivchannel import store

        hits = store.read_day(day)
    except Exception:  # noqa: BLE001
        return []
    if not hits:
        return []
    key = _market_key(code)
    bare = _bare(code)
    mine = [
        h for h in hits
        if str(h.get("sym")) in (key, bare) and str(h.get("rule_id") or "") != ""
    ]
    if not mine:
        return []

    # 区间 → 图上位置：按时间标签找最近的一根 bar
    times = [b["t"] for b in bars]
    def _pos(hm: str) -> int:
        for i, t in enumerate(times):
            if t >= hm:
                return i
        return max(0, len(times) - 1)

    from kagent.ivchannel.clock import default_clock

    clock = default_clock()
    out: list[dict] = []
    for h in mine:
        code_iv = str(h.get("iv_code") or "")
        try:
            iv = clock.by_code(code_iv)
        except KeyError:
            continue
        start = iv.start.strftime("%H:%M")
        end = (iv.end.hour * 60 + iv.end.minute - 1)
        end_hm = f"{end // 60:02d}:{end % 60:02d}"
        out.append({
            "iv_code": code_iv,
            "iv_idx": int(h.get("iv_idx") or iv.idx),
            "x0": _pos(start),
            "x1": _pos(end_hm),
            "rule_id": str(h.get("rule_id") or ""),
            "rule_name": str(h.get("rule_name") or ""),
            "direction": str(h.get("direction") or "neutral"),
            "evidence_level": str(h.get("evidence_level") or ""),
            "strength": float(h.get("strength") or 0.0),
            "basis": str(h.get("basis") or ""),
            "z_pts": _num(h.get("z_pts")),
            "close_pos": _num(h.get("close_pos")),
            # 确认/否证条件：规则命中唯一能被人拿去继续跟踪的部分
            "confirm": _strlist(h.get("confirm")),
            "falsify": _strlist(h.get("falsify")),
        })
    out.sort(key=lambda m: (m["x0"], -m["strength"]))
    return out


def _num(v):
    try:
        f = float(v)
    except (TypeError, ValueError):
        return None
    return f if f == f else None  # NaN 过滤


def _strlist(v) -> list[str]:
    """落库的列表列读回可能是 list / numpy 数组 / None，统一成字符串列表。"""
    if v is None:
        return []
    if isinstance(v, str):
        return [v] if v else []
    try:
        return [str(x) for x in list(v)]
    except TypeError:
        return []


@router.get("/chart/{code}/days")
def iv_chart_days(code: str, limit: int = Query(default=30, ge=1, le=250)) -> dict:
    """该标的**有本地分时**的最近 N 个交易日（前端日期选择器用）。"""
    from kagent.data import api as market_data

    all_days = market_data.available_days()
    if not all_days:
        return {"code": code, "days": [], "n": 0, "note": "本地无分时目录"}
    days = all_days[-limit:]
    return {
        "code": code,
        "days": list(reversed(days)),
        "n": len(days),
        # 数据边界（前端据此显示"能翻到哪天"）
        "count": len(all_days),
        "earliest": all_days[0] if all_days else None,
        "latest": all_days[-1] if all_days else None,
        "coverage_note": (
            f"本地分钟数据 {all_days[0]} ~ {all_days[-1]}" if all_days else "本地暂无分钟数据"
        ),
    }


# ───────────────────────── 5 分钟量能结构（盘后复盘参考） ─────────────────────────
@router.get("/vol-structure/{code}")
def iv_vol_structure(
    code: str,
    day: str | None = Query(default=None, description="交易日 YYYY-MM-DD；缺省=本地最新有数据的交易日"),
    window: int = Query(default=5, description="v0 只支持 5 分钟桶"),
) -> dict:
    """5 分钟涨跌桶的量能对比 + 位置 + 同时点基线 → **行为假设**（不是资金意图定论）。

    只用已落盘的本地 1 分钟线（盘后复盘）。返回里的 ``disclaimer`` /
    ``caveats`` / ``hypothesis.falsify`` 必须随结论一起展示，不能只截「label」。
    """
    from kagent.live import volume_structure as vs

    if int(window) != vs.WINDOW_MINUTES:
        raise HTTPException(status_code=400, detail="v0 只支持 5 分钟桶（window=5）")

    target = day
    if not target:
        from kagent.data import api as market_data

        days = market_data.available_days()
        if not days:
            return vs.build_volume_structure(
                code, date.today().strftime("%Y-%m-%d"), [],
                baseline=None,
                position={"available": False, "label": "unknown"},
            )
        target = days[-1]

    rows, _quality, src = _load_history(code, target)
    if not rows:
        out = vs.build_volume_structure(
            code, target, [], baseline=None,
            position={"available": False, "label": "unknown"},
        )
        out["source"] = src
        return out

    try:
        baseline = vs.load_same_time_baseline(code, target)
        position = vs.daily_position(code, target)
        out = vs.build_volume_structure(
            code, target, rows, baseline=baseline, position=position,
        )
    except Exception as exc:  # noqa: BLE001 - 复盘辅助层失败不拖垮分时图
        log.exception("[iv] 量能结构计算失败 %s %s", code, target)
        out = vs.build_volume_structure(
            code, target, [], baseline=None,
            position={"available": False, "label": "unknown"},
        )
        out["reason"] = f"量能结构计算失败：{exc}"
    out["source"] = src
    return out


# ───────────────────────── 分时筹码 + K 线翻页 ─────────────────────────
@router.get("/chip/{code}")
def iv_chip_intraday(
    code: str,
    days: int = Query(default=1, ge=1, le=10, description="1=当日筹码；5=最近 5 个交易日的分时合并"),
    day: str | None = Query(default=None, description="截止交易日 YYYY-MM-DD；缺省=最近有分钟数据的交易日"),
) -> dict:
    """按**分钟成交**构建的筹码分布（当日 / 多日分时池）。

    与 `/api/v2/stock` 的日线筹码不同：那个只看每天的 H/L/C，
    这个用每分钟成交价与成交量做换手衰减，能反映"今天在哪个价位换手"。
    """
    from kagent.live.chip_intraday import intraday_chip

    from kagent.live.chip_intraday import float_shares_hint

    # 分钟数据不带股本：先用换手率反推流通股，成功则是绝对换手，失败回落相对换手
    shares = float_shares_hint(code)
    out = intraday_chip(code, day=day, days_n=days, float_shares=shares)
    if out is None:
        return {"available": False, "code": code, "days": days,
                "reason": "该标的没有可用的分钟成交（停牌 / 未落盘）"}
    out["available"] = True
    out["code"] = code
    return out


@router.get("/bars/{code}")
def iv_bars_page(
    code: str,
    period: int = Query(default=5, description="1/5/15/30/60 分钟"),
    day: str | None = Query(default=None, description="交易日；缺省=最近有分钟数据的交易日"),
    before: str | None = Query(default=None, description="HH:MM，返回该时刻之前（更早）的 bar"),
    limit: int = Query(default=120, ge=20, le=480),
) -> dict:
    """连续向前翻页的分钟 K 线。

    返回按时间升序排列的 ``bars``，以及
      * ``has_more``    ：更早还有没有数据
      * ``next_before`` ：下一次请求该传的 before
      * ``prev_day``    ：跨日时下一个更早的交易日
    """
    if period not in PERIODS:
        raise HTTPException(status_code=400, detail=f"period 必须是 {PERIODS} 之一")

    from kagent.data import api as market_data

    days = list(reversed(market_data.available_days()))
    today = date.today().strftime("%Y-%m-%d")
    target = day or (days[0] if days else None)
    # 当日实时数据尚未落盘时，available_days() 没有今天；显式请求今天时把
    # 它补进候选，否则 idx 会退回 0 直接把「今天」忽略掉（ETF/盘中 5 分空白）。
    if target == today and today not in days:
        days = [today, *days]
    if not days or not target:
        from kagent.live.freshness import now_iso, stamp

        return {"bars": [], "has_more": False, "next_before": None, "prev_day": None,
                "ohlc_quality": "CLOSE_ONLY",
                "meta": stamp(ttl_s=None, finalized=False, stale=False,
                              source="local", quality="missing",
                              units={"price": "CNY", "volume": "lot"})}

    from kagent.live.freshness import now_iso, stamp

    built_at = now_iso()

    def _bars_of(d: str) -> list[dict]:
        rows, _q, _s = (_load_today(code) if d == today else _load_history(code, d))
        return _aggregate(rows, period)

    page: list[dict] = []
    cursor_day = target
    cursor_before = before
    idx = days.index(target) if target in days else 0
    while idx < len(days) and len(page) < limit:
        d = days[idx]
        chunk = _bars_of(d)
        if cursor_before:
            chunk = [b for b in chunk if str(b.get("t")) < cursor_before]
        take = chunk[-(limit - len(page)):] if chunk else []
        if take:
            page = take + page
        cursor_day = d
        cursor_before = str(take[0]["t"]) if take else None
        if len(page) >= limit:
            break
        # 本日已取完：换到上一交易日，从该日尾部继续
        idx += 1
        cursor_before = None

    # 是否还有更早的数据：本日之前还有 bar，或者还有更早的交易日
    has_more = False
    next_before = None
    next_day = None
    if cursor_day:
        remaining_same_day = _bars_of(cursor_day)
        if before or cursor_before:
            remaining_same_day = [b for b in remaining_same_day if str(b.get("t")) < (cursor_before or before or "99:99")]
        elif page:
            remaining_same_day = [b for b in remaining_same_day if str(b.get("t")) < str(page[0].get("t"))]
        if remaining_same_day:
            has_more = True
            next_before = str(remaining_same_day[-1]["t"])
            next_day = cursor_day
    if not has_more:
        earlier_days = [d for d in days if d < (cursor_day or target)]
        if earlier_days:
            has_more = True
            next_day = earlier_days[0]
            next_before = None      # 该日从尾部开始

    _quality = "ok" if page else "missing"
    return {
        "code": code,
        "day": target,
        "period": period,
        "bars": page,
        "has_more": bool(has_more),
        "next_before": next_before,
        "next_day": next_day,
        # 翻到底时给出原因与本地数据边界，前端可直接显示"已到 X"，而不是静默变灰
        "stop_reason": None if has_more else "no-earlier-data",
        "earliest": days[-1] if days else None,
        "prev_day": next_day if next_day and next_day != target else None,
        "quality": _quality,
        "ohlc_quality": "CLOSE_ONLY",
        "meta": stamp(observed_at=built_at,
                      ttl_s=_TTL.CHART_TODAY if target == today else None,
                      finalized=target != today, stale=False, source="local",
                      quality=_quality,
                      units={"price": "CNY", "volume": "lot"}),
    }


# ───────────────────────── 竞价逐笔 ─────────────────────────
@router.get("/auction/{code}")
def iv_auction_detail(code: str) -> dict:
    """集合竞价逐笔（09:15–09:25）。

    数据来自 opentdx `stock_auction`：每笔给价格、累计撮合量、未匹配量。
    盘后/休市时返回最近一次抓到的结果并标 `stale=True`，不伪装成实时。
    """
    from kagent.live.service import market_of

    try:
        from kagent.data.enums import MARKET

        from kagent.live.api import get_service

        svc = get_service()
        mk = MARKET.SH if market_of(code) == "SH" else MARKET.SZ
        raw = svc.client().stock_auction(mk, code) or {}
    except Exception as exc:  # noqa: BLE001
        log.warning("[iv] 竞价逐笔取数失败 %s：%s", code, exc)
        return {"available": False, "code": code, "items": [], "reason": str(exc)[:120]}

    items = []
    for it in raw.get("items") or []:
        t = it.get("time")
        if t is None:
            continue
        items.append({
            "t": t.strftime("%H:%M:%S") if hasattr(t, "strftime") else str(t)[:8],
            "price": round(float(it.get("price") or 0), 2),
            "matched": int(it.get("matched") or 0),
            "unmatched": int(it.get("unmatched") or 0),
        })
    if not items:
        return {"available": False, "code": code, "items": [], "reason": "竞价时段尚无撮合记录"}

    prices = [x["price"] for x in items if x["price"] > 0]
    last = items[-1]
    # 未匹配量为正 = 买盘余量（想抢），为负 = 卖盘余量（想跑）
    tone = "buy" if last["unmatched"] > 0 else ("sell" if last["unmatched"] < 0 else "flat")
    return {
        "available": True,
        "code": code,
        "items": items,
        "n": len(items),
        "first_t": items[0]["t"],
        "last_t": last["t"],
        "open_price": last["price"],
        "final_matched": last["matched"],
        "final_unmatched": last["unmatched"],
        "tone": tone,
        "price_high": max(prices) if prices else None,
        "price_low": min(prices) if prices else None,
        "note": "matched=累计撮合量(手)，unmatched=未匹配量(正=买盘余量/负=卖盘余量)",
    }


# ───────────────────────── 概念线跨日 ─────────────────────────
@router.get("/theme-lines/{date}")
def iv_theme_lines_day(date: str, compare: bool = Query(default=False)) -> dict:
    """某个交易日的概念线摘要；compare=true 时与前一交易日对比。"""
    from kagent.live import theme_lines_history as tlh

    if compare:
        return tlh.compare(date)
    data = tlh.load(date)
    if not data:
        return {"available": False, "date": date, "reason": "该日没有概念线摘要",
                "dates": tlh.dates()[:10]}
    data["available"] = True
    return data


# ───────────────────────── 概念线手动重算 ─────────────────────────
@router.post("/concept-lines/refresh")
def iv_concept_lines_refresh() -> dict:
    """立即重算概念线（后台线程平时 5 分钟一次）。

    用途：① 调整参数后立即看效果；② 让热度 sparkline 尽快积累采样点。
    """
    from kagent.live import theme_lines_source

    try:
        from kagent.live.api import get_service

        svc = get_service()
        snap = svc.snapshot_peek() or {}
        hot = list(snap.get("hot_concepts") or [])
        if not hot:
            return {"ok": False, "reason": "快照还没有 hot_concepts（等首屏建好后重试）"}
        stats = theme_lines_source.refresh_concept_lines(svc, hot)
        lines, _ = theme_lines_source.concept_lines_cached()
        primary = [l for l in lines if l.get("primary")]
        return {
            "ok": True,
            "stats": stats,
            "concepts": len(primary),
            "samples": max((len(l.get("heat_hist") or []) for l in primary), default=0),
        }
    except Exception as exc:  # noqa: BLE001
        return {"ok": False, "reason": str(exc)[:160]}
