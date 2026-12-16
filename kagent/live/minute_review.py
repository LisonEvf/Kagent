"""分钟复盘中间件：分钟线 → 事件 → 题材强度时序 → 可溯源时间线。

这一层补的是 2026-12-16 能力评估里的「过程层」：

1. **读**：``data/intraday/{date}.parquet``（240 点/票，全 A）；
2. **抽**：``minute_events.extract_stock_events`` —— 首封、炸板、回封、
   跌停、翘板、翻红、冲高回落；
3. **聚**：按当日热点概念把成员涨跌、封板数、炸板数、回封数做成每分钟序列；
4. **落盘**：``var/minute_review/{date}/review.json``（事件带 ID，叙事带引用）。

## 数据边界（必须显式）

- 事件是**分钟末成交价**口径，不是逐笔。分钟内的开合看不见（见 minute_events）。
- 12-15 的日状态（昨收 / 涨停价）在 12-16 盘后已不可从当日快照取到，这里在
  「快照 as_of == 下一交易日」时用其 ``pre_close`` 对回前收、用 ``limit_pct``
  推涨跌停价；同时用当日涨停池的 close/chg 校正。**可推导才推导，缺就缺**。
- 题材成员来自当日热概念 + 概念板块成分；若板块成分是当前拉的而不是当日快照，
  ``theme_members_source`` 会写明 ``board_members(current)``，不装作历史快照。
- 事件 / 序列 / 叙事全部只是「事实层」：不生成交易指令，不修改任何账本。
"""

from __future__ import annotations

import json
import math
import threading
import time
from datetime import datetime
from decimal import ROUND_HALF_UP, Decimal
from pathlib import Path
from typing import Any

from kagent.live import minute_events as me

TOL = me.PRICE_TOL
_BUILD_LOCK = threading.RLock()

# 需要「关键事件」的硬事件：全部保留；翻红/回落只对曾有身位的票保留。
_HARD_TYPES = {
    "first_limit_up", "limit_up_break", "limit_up_reseal",
    "first_limit_down", "limit_down_open", "limit_down_reseal",
}


# ---------------------------------------------------------------- paths


def _minute_dir() -> Path:
    from kagent import paths

    return paths.minute_dir()


def _day_dir(date: str) -> Path:
    return _minute_dir() / str(date)


def _review_path(date: str) -> Path:
    return _day_dir(date) / "review.json"


def _state_path(date: str) -> Path:
    return _day_dir(date) / "state.json"


def _snapshot_path() -> Path:
    from kagent import paths

    return paths.data_root() / "cache" / "live" / "market_snapshot.json"


def _archive_path(date: str) -> Path:
    from kagent import paths

    return paths.data_root() / "memory" / "daily" / f"{date}.json"


def _intraday_path(date: str) -> Path:
    from kagent import paths

    return paths.intraday_dir() / f"{date}.parquet"


def _load_json(p: Path) -> dict | None:
    try:
        if p.exists():
            return json.loads(p.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError):
        return None
    return None


def _write_json_atomic(p: Path, doc: dict) -> None:
    p.parent.mkdir(parents=True, exist_ok=True)
    tmp = p.with_suffix(p.suffix + ".tmp")
    tmp.write_text(json.dumps(doc, ensure_ascii=False, allow_nan=False), encoding="utf-8")
    tmp.replace(p)


def _f(v: Any) -> float | None:
    try:
        x = float(v)
    except (TypeError, ValueError):
        return None
    return x if math.isfinite(x) else None


def _round_price(x: float) -> float:
    """交易所的涨跌停价是四舍五入（half-up），不是 Python 的银行家舍入。"""
    return float(Decimal(str(x)).quantize(Decimal("0.01"), rounding=ROUND_HALF_UP))


def _limit_prices(pre_close: float | None, limit_pct: float | None) -> tuple[float | None, float | None]:
    if pre_close is None or pre_close <= 0 or limit_pct is None or limit_pct <= 0:
        return None, None
    pct = Decimal(str(limit_pct)) / Decimal(100)
    # 先把浮点前收规整到分（7.8499999→7.85），否则 7.85×0.9 会算成 7.0649…→7.06，
    # 而交易所口径是 7.065→7.07。12-16 有 3 只跌停就这么漏了。
    pre = Decimal(str(pre_close)).quantize(Decimal("0.01"), rounding=ROUND_HALF_UP)
    up = float((pre * (Decimal(1) + pct)).quantize(Decimal("0.01"), rounding=ROUND_HALF_UP))
    down = float((pre * (Decimal(1) - pct)).quantize(Decimal("0.01"), rounding=ROUND_HALF_UP))
    return up, down


# ---------------------------------------------------------------- snapshot state


def _snapshot_doc() -> dict | None:
    doc = _load_json(_snapshot_path())
    if not isinstance(doc, dict):
        return None
    # market_snapshot.json 外面有 _schema/value 包装
    val = doc.get("value") if isinstance(doc.get("value"), dict) else doc
    return val if isinstance(val, dict) else None


def _state_from_same_day_snapshot(snap: dict) -> dict:
    """快照 as_of == 目标日：pre_close 就是昨收，limit_up_price 就是涨停价。"""
    items: dict[str, dict] = {}
    for r in snap.get("_rows") or []:
        code = str(r.get("code") or "").strip()
        if not code:
            continue
        pre = _f(r.get("pre_close"))
        pct = _f(r.get("limit_pct"))
        lu = _f(r.get("limit_up_price"))
        ld = _f(r.get("limit_down_price"))
        if ld is None:
            _, ld = _limit_prices(pre, pct)
        items[code] = {
            "name": str(r.get("name") or code),
            "pre_close": pre,
            "limit_pct": pct,
            "limit_up_price": lu if lu and lu > 0 else _limit_prices(pre, pct)[0],
            "limit_down_price": ld,
            "is_st": bool(r.get("is_st")),
            "is_bj": bool(r.get("is_bj")),
        }
    return items


def _last_price_from_intraday(day: str) -> dict[str, float]:
    """某日全市场最后一分钟价 → ``{6位代码: price}``。用于没有快照时推前收。"""
    p = _intraday_path(day)
    if not p.exists():
        return {}
    try:
        import pandas as pd

        df = pd.read_parquet(p, columns=["symbol_key", "time", "price"])
        df = df.dropna(subset=["price"])
        df["_dk"] = df["symbol_key"].astype(str).str.rsplit(".", n=1).str[-1]
        df = df.sort_values(["_dk", "time"], kind="stable")
        last = df.groupby("_dk", sort=False)["price"].last()
        return {str(k).zfill(6): float(v) for k, v in last.items() if float(v) > 0}
    except Exception:  # noqa: BLE001 - 推导失败就如实缺
        return {}


def _state_from_prev_close_snapshot(snap: dict, date: str) -> dict:
    """快照是下一交易日时，用其 ``pre_close`` 倒推前一交易日的涨跌停价。

    只在前一交易日确实是 date（``prev_trading_day(as_of) == date``）时使用，
    否则价格尺度对不上，宁可不建。
    """
    rows = snap.get("_rows") or []
    if not rows:
        return {}
    try:
        from kagent.data.calendar import prev_trading_day

        prev = str(prev_trading_day(date))
    except Exception:  # noqa: BLE001
        prev = ""
    closes = _last_price_from_intraday(prev) if prev else {}
    if not closes:
        return {}
    items: dict[str, dict] = {}
    for r in rows:
        code = str(r.get("code") or "").strip()
        if not code:
            continue
        pre = closes.get(code)
        if pre is None:
            continue
        pct = _f(r.get("limit_pct"))
        lu, ld = _limit_prices(pre, pct)
        items[code] = {
            "name": str(r.get("name") or code),
            "pre_close": pre,
            "limit_pct": pct,
            "limit_up_price": lu,
            "limit_down_price": ld,
            "is_st": bool(r.get("is_st")),
            "is_bj": bool(r.get("is_bj")),
        }
    return items


def _apply_limit_up_pool(state: dict, date: str) -> int:
    """用当日涨停池的 close/chg 校正涨停价和前收。

    12-15 实测：用 12-14 分钟末价 × limit_pct 推 42 只涨停，2 只因 SDK 舍入 /
    名称变更对不上（19.55*1.1 被 Python round 成 21.50）。涨停池的 close 是
    交易所口径的涨停价，直接覆盖；pre_close 由 close/chg 反推。
    """
    try:
        from kagent.live import pool_store

        items = pool_store._read("limit_up", date) or []
    except Exception:  # noqa: BLE001
        return 0
    n = 0
    for it in items:
        code = str(it.get("code") or "").strip()
        row = state.get(code)
        if not row:
            continue
        close = _f(it.get("close"))
        chg = _f(it.get("chg"))
        if close and close > 0:
            row["limit_up_price"] = round(close, 3)
            if chg is not None and chg > -100:
                row["pre_close"] = round(close / (1 + chg / 100.0), 3)
            n += 1
    return n


def ensure_state(date: str, *, refresh: bool = False) -> dict | None:
    """确保 ``state.json`` 存在（日级快照状态；不是分钟数据）。"""
    p = _state_path(date)
    if p.exists() and not refresh:
        return _load_json(p)
    snap = _snapshot_doc()
    if not snap:
        return None
    as_of = str(snap.get("as_of") or "")
    items: dict = {}
    src = ""
    if as_of == date:
        items = _state_from_same_day_snapshot(snap)
        src = "snapshot_same_day"
    else:
        try:
            from kagent.data.calendar import prev_trading_day

            if as_of and str(prev_trading_day(as_of)) == date:
                items = _state_from_prev_close_snapshot(snap, date)
                src = "snapshot_next_day_pre_close"
        except Exception:  # noqa: BLE001
            items = {}
    if not items:
        return None
    fixed = _apply_limit_up_pool(items, date)
    doc = {
        "date": date, "source": src, "limit_up_pool_fixed": fixed,
        "created_at": datetime.now().isoformat(timespec="seconds"),
        "items": items,
    }
    _write_json_atomic(p, doc)
    return doc


def capture_snapshot_state(snap: dict) -> bool:
    """由 ``LiveMarketService._build_snapshot`` 调用：把当日的昨收/涨跌停价留一份。

    只在 ``as_of == 本地今天`` 时写，且同一天已有 state 就不重复写。这样以后
    回补 12-15 的分时时，不会再去猜 12-15 的涨停价（12-16 快照的 pre_close
    只能告诉我们 12-15 的收盘价，不是 12-15 的前收）。
    """
    if not isinstance(snap, dict):
        return False
    date = str(snap.get("as_of") or "")
    if not date or date != datetime.now().strftime("%Y-%m-%d"):
        return False
    p = _state_path(date)
    if p.exists():
        return False
    items = _state_from_same_day_snapshot(snap)
    if not items:
        return False
    _write_json_atomic(p, {
        "date": date, "source": "snapshot_same_day",
        "created_at": datetime.now().isoformat(timespec="seconds"),
        "items": items,
    })
    return True


# ---------------------------------------------------------------- boards / themes


def _board_counts(date: str) -> dict[str, int]:
    """从涨停池历史数连板数（1=首板）；只算当日涨停票。"""
    try:
        from kagent.live import pool_store

        days = sorted(d for d in pool_store.dates("limit_up") if d <= date)
        if not days or date not in days:
            return {}
        pools = {d: {str(x.get("code")) for x in (pool_store._read("limit_up", d) or [])}
                 for d in days}
        i = days.index(date)
        out: dict[str, int] = {}
        for code in pools[date]:
            n = 0
            j = i
            while j >= 0 and code in pools[days[j]]:
                n += 1
                j -= 1
            if n:
                out[code] = n
        return out
    except Exception:  # noqa: BLE001
        return {}


def _prev_limit_up_codes(date: str) -> set[str]:
    try:
        from kagent.live import pool_store

        d = pool_store.prev_date("limit_up", date)
        if not d:
            return set()
        return {str(x.get("code")) for x in (pool_store._read("limit_up", d) or [])}
    except Exception:  # noqa: BLE001
        return set()


def _archive_context(date: str) -> dict:
    """当日收盘档案里的少量上下文（宽度 / 结构），只读。"""
    d = _load_json(_archive_path(date)) or {}
    b = d.get("breadth") or {}
    s = d.get("structure") or {}
    return {
        "available": bool(d),
        "breadth": {k: b.get(k) for k in (
            "n", "up", "down", "limit_up", "limit_down", "fail_limit",
            "touched_limit", "fail_rate", "up_ratio", "amount_yi",
        ) if k in b},
        "structure": {"type": s.get("type"), "reasons": (s.get("reasons") or [])[:3]},
        "hot_concepts": [
            {"name": x.get("name"), "code": x.get("code"),
             "limit_ups": x.get("limit_ups"), "count": x.get("count")}
            for x in (d.get("hot_concepts") or [])
        ],
    }


def _expected_from_context(ctx: dict) -> dict:
    """从收盘档案萃取期望值；breadth 没存的（炸板/触板）从结构理由里解析。

    12-15 的档案 reasons 形如「炸板率 42% >25%（炸板 30 家 / 触板 72 家）」。
    解析不到就 None，**绝不补 0**。
    """
    import re

    b = ctx.get("breadth") or {}
    out = {"limit_up": b.get("limit_up"), "limit_down": b.get("limit_down"),
           "fail_limit": b.get("fail_limit"), "touched_limit": b.get("touched_limit")}
    if out["fail_limit"] is None or out["touched_limit"] is None:
        text = " ".join(str(x) for x in ((ctx.get("structure") or {}).get("reasons") or []))
        m = re.search(r"炸板\s*(\d+)\s*家\s*/\s*触板\s*(\d+)\s*家", text)
        if m:
            if out["fail_limit"] is None:
                out["fail_limit"] = int(m.group(1))
            if out["touched_limit"] is None:
                out["touched_limit"] = int(m.group(2))
    return out


def _members_from_cache_or_service(code: str, limit: int = 2000) -> list[str]:
    """概念成分：优先读本地板块缓存（同源 opentdx），没有才现场取。

    500 条不够：12-15 的「芯片」概念有 949 只成分，取前 500 会漏掉快克智能
    （它当天 11:22 首封）→ 题材时间线里少一只关键票。优先用 2000 档的完整表。
    """
    cache_dir = _snapshot_path().parent
    for n in (2000, limit, 500, 200, 60):
        f = cache_dir / f"board_members_{code}_{n}.json"
        if not f.exists():
            continue
        doc = _load_json(f) or {}
        rows = doc.get("value") if isinstance(doc, dict) else doc
        if isinstance(rows, list) and rows:
            out = [str(x.get("code") or "").zfill(6) for x in rows if isinstance(x, dict) and x.get("code")]
            if out:
                return out[:max(limit, n)] if limit else out
    try:
        from kagent.live.service import LiveMarketService

        rows = LiveMarketService().board_members(str(code), limit) or []
        return [str(x.get("code") or "").zfill(6) for x in rows if x.get("code")][:limit]
    except Exception:  # noqa: BLE001
        return []


def _resolve_themes(date: str, snap: dict | None = None,
                    theme_members: dict[str, list[str]] | None = None) -> tuple[list[dict], str]:
    """当日热点概念 + 成员。返回 ``(themes, membership_source)``。"""
    if theme_members:
        # 调用方直接给成员表（测试 / 指定题材回放）：不再依赖当日热概念清单。
        return ([{"key": str(name), "name": str(name), "code": "",
                  "members": [str(c).zfill(6) for c in codes],
                  "membership_source": "passed_in"}
                 for name, codes in theme_members.items() if codes],
                "passed_in")
    ctx = _archive_context(date)
    hot = ctx.get("hot_concepts") or []
    if not hot and snap and str(snap.get("as_of")) == date:
        hot = [{"name": x.get("name"), "code": x.get("code")} for x in (snap.get("hot_concepts") or [])]
    # 也允许用快照的题材线（有完整 codes 时更好）：按概念名取并集
    snap_lines: dict[str, list[str]] = {}
    if snap and str(snap.get("as_of")) == date:
        for ln in ((snap.get("theme_lines") or {}).get("lines") or []):
            cname = (ln.get("concept") or {}).get("name") if isinstance(ln.get("concept"), dict) else ln.get("concept")
            if not cname:
                continue
            codes = ln.get("codes") or []
            if codes:
                snap_lines.setdefault(str(cname), []).extend(str(c).zfill(6) for c in codes)

    themes: list[dict] = []
    seen: set[str] = set()
    for h in hot[:8]:
        name = str(h.get("name") or "").strip()
        code = str(h.get("code") or "").strip()
        if not name or name in seen:
            continue
        seen.add(name)
        members: list[str] = []
        src = ""
        if theme_members and theme_members.get(name):
            members = [str(c).zfill(6) for c in theme_members[name]]
            src = "passed_in"
        elif snap_lines.get(name):
            members = list(dict.fromkeys(snap_lines[name]))
            src = "snapshot_theme_lines"
        elif code:
            members = _members_from_cache_or_service(code, 2000)
            src = "board_members"
        if not members:
            continue
        themes.append({"key": name, "name": name, "code": code, "members": members,
                       "membership_source": src})
    # 没有热概念时退回快照的题材线名（保持可用）
    for name, codes in snap_lines.items():
        if name in seen or not codes:
            continue
        seen.add(name)
        themes.append({"key": name, "name": name, "code": "", "members": list(dict.fromkeys(codes)),
                       "membership_source": "snapshot_theme_lines"})
    return themes, ("passed_in" if theme_members else "board_members")


# ---------------------------------------------------------------- intraday


def _load_intraday(date: str):
    import pandas as pd

    p = _intraday_path(date)
    if not p.exists():
        return None
    df = pd.read_parquet(p, columns=["symbol_key", "time", "price", "vol"])
    df = df.dropna(subset=["price"])
    df["code"] = df["symbol_key"].astype(str).str.rsplit(".", n=1).str[-1].str.zfill(6)
    # time 可能是 datetime.time；统一 HH:MM
    df["hm"] = [me.hhmm(t) for t in df["time"]]
    df = df[df["hm"].astype(bool)].copy()
    df["price"] = df["price"].astype(float)
    df["vol"] = pd.to_numeric(df["vol"], errors="coerce").fillna(0.0).astype(float)
    return df.sort_values(["code", "hm"], kind="stable").reset_index(drop=True)


def _reconcile_limit_prices(df, state: dict) -> dict:
    """用分钟价反查「昨收 × 当前 ST 口径」是否已过时。

    2026-12-15 实测：4 只 12-16 已戴帽的 ST 股（如 ST 信通 600289）在 12-15
    还是 10% 涨跌幅；用 12-16 快照的 limit_pct=5 去算 5.28 元涨停价，会把
    5.32 的普通上涨误判成「触板并封住」。反过来若 12-15 是 ST、12-16 摘帽，
    也会漏掉。这里只处理**能证伪的**一种：分钟价已经超过所算涨停价 → 该
    涨跌幅口径一定过时 → 退回该板块的标准涨跌幅（主板 10% / 双创 20%等）。
    """
    from kagent.data.limit_rules import TRUE_LIMIT_PCT, board_of

    if df.empty:
        return {}
    agg = df.groupby("code")["price"].agg(["max", "min"])
    corrections: dict[str, dict] = {}
    for code, row in agg.iterrows():
        st = state.get(str(code))
        if not st:
            continue
        pre = _f(st.get("pre_close"))
        if not pre or pre <= 0:
            continue
        hi = _f(row.get("max"))
        lo = _f(row.get("min"))
        pct = _f(st.get("limit_pct")) or 0.0
        board_pct = float(TRUE_LIMIT_PCT.get(board_of(str(code)), 0.10)) * 100.0
        changed = False
        lu = _f(st.get("limit_up_price"))
        ld = _f(st.get("limit_down_price"))
        if lu and hi is not None and hi > lu + 0.01 and board_pct > pct:
            new_lu, new_ld = _limit_prices(pre, board_pct)
            if new_lu and hi <= new_lu + 0.01:
                st["limit_pct"] = board_pct
                st["limit_up_price"] = new_lu
                st["limit_down_price"] = new_ld
                changed = True
        if (not changed and ld and lo is not None and lo < ld - 0.01
                and board_pct > pct):
            new_lu, new_ld = _limit_prices(pre, board_pct)
            if new_ld and lo >= new_ld - 0.01:
                st["limit_pct"] = board_pct
                st["limit_up_price"] = new_lu
                st["limit_down_price"] = new_ld
                changed = True
        if changed:
            corrections[str(code)] = {"name": st.get("name"), "limit_pct": board_pct}
    return corrections


# ---------------------------------------------------------------- narrative


def _sentence(ev: dict) -> str:
    name = ev.get("name") or ev.get("code") or ""
    typ = ev.get("type")
    t = ev.get("time") or ""
    b = ev.get("board_label") or ""
    if typ == "first_limit_up":
        add = f"（{b}）" if ev.get("boards") and ev.get("boards") >= 2 else ""
        return f"{t} {name}首封涨停{add}"
    if typ == "limit_up_break":
        return f"{t} {name}炸板"
    if typ == "limit_up_reseal":
        return f"{t} {name}回封"
    if typ == "first_limit_down":
        return f"{t} {name}跌停"
    if typ == "limit_down_open":
        return f"{t} {name}翘板"
    if typ == "limit_down_reseal":
        return f"{t} {name}再封跌停"
    if typ == "turn_red":
        lp = ev.get("low_pct_before")
        return f"{t} {name}翻红" + (f"（此前最低 {lp}%）" if lp is not None else "")
    if typ == "fade_from_high":
        d = ev.get("drawdown_pct")
        return f"{t} {name}自高点回落" + (f" {d}%" if d is not None else "")
    return f"{t} {name}{ev.get('label') or typ}"


def _is_key_event(ev: dict, profile: dict) -> bool:
    """哪些事件值得进复盘时间线（不是全部事件都值得占屏幕）。"""
    typ = ev.get("type")
    if typ in ("first_limit_up", "limit_up_break", "limit_up_reseal", "first_limit_down"):
        return True
    prev_boards = int(profile.get("prev_boards") or 0)
    boards = int(profile.get("boards") or 0)
    if typ in ("limit_down_open", "limit_down_reseal"):
        # 普通票的跌停开合太密（12-15 共 350 条）；只保留「昨日有身位」的。
        return bool(profile.get("prev_limit_up") or prev_boards >= 2 or boards >= 2)
    if typ == "turn_red":
        return bool(profile.get("prev_limit_up") or boards >= 2 or prev_boards >= 2)
    if typ == "fade_from_high":
        return bool(profile.get("prev_limit_up") or boards >= 2 or prev_boards >= 2)
    return False


def _theme_focus_events(name: str, events: list[dict]) -> list[dict]:
    """给一条题材挑「值得进复盘文字」的事件。

    不按时间平铺所有首封（会把 09:30 一堆 ST 顶到最前面），而是：
    1. 高板 + 最早首封的 5 只（按板数优先、时间次之）；
    2. 这些票的炸板 / 回封（它们才是「过程」）；
    3. 昨日有身位、当天跌停的票（老周期退潮）。
    """
    inth = [e for e in events if name in (e.get("themes") or [])]
    if not inth:
        return []
    firsts = [e for e in inth if e.get("type") == "first_limit_up"]
    picked: dict[str, dict] = {}

    def take(e: dict) -> None:
        picked[e["id"]] = e

    for e in sorted(firsts, key=lambda x: (-(x.get("boards") or 0), x.get("time") or ""))[:5]:
        take(e)
    for e in sorted(firsts, key=lambda x: x.get("time") or "")[:2]:
        take(e)
    lead_codes = {e.get("code") for e in picked.values()}
    for e in inth:
        if e.get("code") in lead_codes and e.get("type") in (
                "limit_up_break", "limit_up_reseal", "turn_red", "fade_from_high"):
            take(e)
    down_hi = [e for e in inth if e.get("type") == "first_limit_down"
               and (e.get("prev_boards") or 0) >= 2]
    for e in sorted(down_hi, key=lambda x: x.get("time") or "")[:3]:
        take(e)
    high_turn = [e for e in inth if e.get("type") in ("turn_red", "fade_from_high")
                 and (e.get("prev_boards") or 0) >= 2]
    for e in sorted(high_turn, key=lambda x: x.get("time") or "")[:2]:
        take(e)
    out = sorted(picked.values(), key=lambda x: (x.get("time") or "", x.get("id") or ""))
    return out[:12]


def _theme_stats_line(stats: dict) -> str:
    """把题材统计压成一句中文（不重复时间线里的事件）。"""
    bits: list[str] = []
    peak = stats.get("peak_sealed") or {}
    if isinstance(peak, dict) and peak.get("value"):
        bits.append(f"最高 {peak['value']} 家封板（{peak.get('time')}）")
    if stats.get("close_sealed") is not None:
        bits.append(f"收盘封住 {int(stats['close_sealed'])} 家")
    if stats.get("break_total"):
        bits.append(f"炸板 {stats['break_total']} 次")
    if stats.get("reseal_total"):
        bits.append(f"回封 {stats['reseal_total']} 次")
    pa = stats.get("peak_avg_chg") or {}
    if isinstance(pa, dict) and pa.get("value") is not None:
        bits.append(f"成员均涨峰值 {pa['value']:+.2f}%（{pa.get('time')}）")
    return "；".join(bits) + ("。" if bits else "")


# ---------------------------------------------------------------- build


def _clean_numeric(series, ndigits: int = 2) -> list[float | None]:
    out = []
    for v in series:
        try:
            fv = float(v)
        except (TypeError, ValueError):
            out.append(None)
            continue
        if not math.isfinite(fv):  # NaN / inf → None
            out.append(None)
        else:
            out.append(round(fv, ndigits))
    return out


def _best(times: list[str], vals: list[float | None]) -> dict | None:
    cand = [(t, v) for t, v in zip(times, vals) if v is not None]
    if not cand:
        return None
    t, v = max(cand, key=lambda x: (x[1], -int(x[0].replace(":", ""))))
    return {"time": t, "value": v}


def _theme_series(df, state: dict, profiles: dict, themes: list[dict],
                  times: list[str]) -> tuple[list[dict], dict]:
    """按题材聚合每分钟强度序列（成员等权）。"""
    out: list[dict] = []
    # 以下列由 build_day 一次性挂好：pre_close / limit_up_price /
    # limit_down_price / pct / at_up / at_down / is_up

    for th in themes:
        codes = [c for c in th["members"] if c in state]
        sub = df[df["code"].isin(codes)]
        if sub.empty:
            continue
        member_codes = sorted(sub["code"].unique().tolist())
        # 分钟序列
        g = sub.groupby("hm", sort=True)
        agg = g.agg(avg_chg=("pct", "mean"), up_ratio=("is_up", "mean"),
                    sealed=("at_up", "sum"), limit_down=("at_down", "sum")).reindex(times)
        # 事件计数（按分钟）
        from collections import Counter
        cnt = Counter()
        for c in member_codes:
            p = profiles.get(c)
            if not p:
                continue
            for ev in p.get("events") or []:
                typ = ev.get("type")
                if typ == "first_limit_up":
                    cnt[(ev["time"], "new_limit_up")] += 1
                elif typ == "limit_up_break":
                    cnt[(ev["time"], "break")] += 1
                elif typ == "limit_up_reseal":
                    cnt[(ev["time"], "reseal")] += 1
                elif typ == "first_limit_down":
                    cnt[(ev["time"], "new_limit_down")] += 1
        s = {
            "times": list(times),
            "avg_chg": _clean_numeric(agg["avg_chg"].tolist(), 2),
            "up_ratio": _clean_numeric(agg["up_ratio"].tolist(), 3),
            "sealed": _clean_numeric(agg["sealed"].tolist(), 0),
            "limit_down": _clean_numeric(agg["limit_down"].tolist(), 0),
            "new_limit_up": _clean_numeric([cnt.get((t, "new_limit_up"), 0) for t in times], 0),
            "break": _clean_numeric([cnt.get((t, "break"), 0) for t in times], 0),
            "reseal": _clean_numeric([cnt.get((t, "reseal"), 0) for t in times], 0),
            "new_limit_down": _clean_numeric([cnt.get((t, "new_limit_down"), 0) for t in times], 0),
        }
        peaks = {
            "avg_chg": _best(times, s["avg_chg"]),
            "up_ratio": _best(times, s["up_ratio"]),
            "sealed": _best(times, s["sealed"]),
            "limit_down": _best(times, s["limit_down"]),
        }
        first_nonzero = next((t for t, v in zip(times, s["new_limit_up"]) if v), None)
        last = len(times) - 1
        th["series"] = s
        th["stats"] = {
            "member_n": len(th["members"]),
            "matched_n": len(member_codes),
            "first_limit_up_time": first_nonzero,
            "peak_avg_chg": peaks["avg_chg"],
            "peak_up_ratio": peaks["up_ratio"],
            "peak_sealed": peaks["sealed"],
            "break_total": int(sum(x for x in s["break"] if x)),
            "reseal_total": int(sum(x for x in s["reseal"] if x)),
            "close_avg_chg": s["avg_chg"][last] if times else None,
            "close_sealed": s["sealed"][last] if times else None,
            "first_limit_up_n": int(sum(x for x in s["new_limit_up"] if x)),
            "limit_down_first_n": int(sum(x for x in s["new_limit_down"] if x)),
        }
        # 成员画像（涨幅前 10）供 UI 展示
        mem = []
        for c in member_codes:
            p = profiles.get(c) or {}
            mem.append({
                "code": c, "name": p.get("name") or (state.get(c) or {}).get("name") or c,
                "chg": p.get("close_pct"), "boards": p.get("boards") or 0,
                "first_limit_up": p.get("first_limit_up"),
                "limit_up_sealed": bool(p.get("limit_up_sealed_close")),
                "limit_down_first": p.get("first_limit_down"),
            })
        mem.sort(key=lambda x: float(x.get("chg") or -999), reverse=True)
        th["top_members"] = mem[:10]
        out.append(th)
    def _strength(x: dict) -> tuple:
        s = x.get("stats") or {}
        peak = s.get("peak_sealed") or {}
        return (float(peak.get("value") or 0) if isinstance(peak, dict) else 0.0,
                float(s.get("close_avg_chg") or -999))

    # 主排序用「最高同时封板家数」——这是当日线内最强时的资金承认度；
    # 均涨受成员数 / 权重影响更大（12-15 的汽车电子就因成员少排到过第二）。
    out.sort(key=_strength, reverse=True)
    return out, {"themes": len(out)}


def build_day(date: str, *, force: bool = False,
              theme_members: dict[str, list[str]] | None = None,
              fade_pct: float = me.DEFAULT_FADE_PCT) -> dict:
    """生成某交易日的分钟复盘产物；有现成 review.json 就直接读。

    返回 ``review`` 字典（含 ``available``）。缺分钟线或 day state 时返回
    ``available=False`` + 明确 reason，不造数据。
    """
    date = str(date)
    with _BUILD_LOCK:
        p = _review_path(date)
        if p.exists() and not force:
            d = _load_json(p)
            if d:
                return d
        t0 = time.perf_counter()
        df = _load_intraday(date)
        if df is None or df.empty:
            return {"ok": False, "available": False, "date": date,
                    "reason": "data/intraday 无该日分钟线（先回补）"}
        state_doc = ensure_state(date)
        if not state_doc:
            return {"ok": False, "available": False, "date": date,
                    "reason": "无该日昨收/涨跌停价状态（快照已覆盖，无法推前收）"}
        state = state_doc.get("items") or {}
        if not state:
            return {"ok": False, "available": False, "date": date,
                    "reason": "state.items 为空"}
        # 12-16 的 ST 名单 ≠ 12-15 的 ST 名单：能用分钟价证伪的口径先修掉
        corrections = _reconcile_limit_prices(df, state)
        if corrections:
            state_doc["limit_price_corrections"] = corrections
            try:
                _write_json_atomic(_state_path(date), state_doc)
            except Exception as exc:  # noqa: BLE001
                from kagent.runtime import faults

                faults.record("live.minute_review.persist_state", exc,
                              kind="persist_failed")
        boards = _board_counts(date)
        prev_codes = _prev_limit_up_codes(date)
        prev_boards: dict[str, int] = {}
        try:
            from kagent.live import pool_store

            prev_pool_date = pool_store.prev_date("limit_up", date)
            if prev_pool_date:
                prev_boards = _board_counts(prev_pool_date)
        except Exception:  # noqa: BLE001 - 只是叙事用的「昨日高度」，缺了不影响事件
            prev_boards = {}
        times = sorted(df["hm"].dropna().unique().tolist())
        ctx = _archive_context(date)

        # 一次性把状态列挂到 df 上（别在每只/每分钟里 lambda state.get）
        df["pre_close"] = df["code"].map({c: (v or {}).get("pre_close") for c, v in state.items()})
        df["limit_up_price"] = df["code"].map({c: (v or {}).get("limit_up_price") for c, v in state.items()})
        df["limit_down_price"] = df["code"].map({c: (v or {}).get("limit_down_price") for c, v in state.items()})
        df["pct"] = (df["price"] / df["pre_close"] - 1.0) * 100.0
        df["at_up"] = df["limit_up_price"].notna() & (df["price"] >= df["limit_up_price"] - TOL)
        df["at_down"] = df["limit_down_price"].notna() & (df["price"] <= df["limit_down_price"] + TOL)
        df["is_up"] = (df["pct"] > 0).astype(float)

        # 逐票抽事件
        profiles: dict[str, dict] = {}
        try:
            grouped = df.groupby("code", sort=False)
        except Exception:  # noqa: BLE001
            grouped = []
        for code, g in grouped:
            st = state.get(code) or {}
            pts = list(zip(g["hm"].tolist(), g["price"].tolist(), g["vol"].tolist()))
            profiles[code] = me.extract_stock_events(
                pts, code=code, name=str(st.get("name") or code), date=date,
                pre_close=st.get("pre_close"), limit_up_price=st.get("limit_up_price"),
                limit_down_price=st.get("limit_down_price"),
                boards=int(boards.get(code, 0) or 0),
                prev_limit_up=code in prev_codes, fade_pct=fade_pct,
            )
            profiles[code]["prev_boards"] = int(prev_boards.get(code, 0) or 0)

        # 事件平铺 + 归属题材 + 关键事件标记
        themes, membership_source = _resolve_themes(date, None, theme_members)
        code_themes: dict[str, list[str]] = {}
        for th in themes:
            for c in th["members"]:
                code_themes.setdefault(c, []).append(th["name"])
        all_events: list[dict] = []
        for code, prof in profiles.items():
            prof["themes"] = code_themes.get(code, [])
            for ev in prof.get("events") or []:
                ev["themes"] = prof["themes"]
                ev["key"] = _is_key_event(ev, prof)
                ev["prev_boards"] = int(prof.get("prev_boards") or 0)
                ev["text"] = _sentence(ev)
                all_events.append(ev)
        all_events.sort(key=lambda e: (e.get("time") or "", e.get("code") or "", e.get("id") or ""))

        # 题材强度时序
        themes_out = []
        if themes:
            for th in themes:
                themes_out.append({k: th[k] for k in ("key", "name", "code", "members" ) if k in th}
                                  | {"membership_source": th.get("membership_source", "")}
                                  )
            # 用纯 dict 复制，避免给原 th 丢引用；_theme_series 会就地写
            by_key = {t["key"]: t for t in themes_out}
            for th in themes:
                by_key[th["key"]].update({"members": th["members"]})
            themes_out, _ = _theme_series(df, state, profiles, themes_out, times)
            # 事件计数 / 前几个事件 id（不内嵌事件本体，避免重复）
            for th in themes_out:
                evs = [e for e in all_events if e.get("key") and th["name"] in (e.get("themes") or [])]
                th["key_event_count"] = len(evs)
                th["first_event_time"] = evs[0]["time"] if evs else None
                th["event_ids"] = [e["id"] for e in evs[:40]]

        # 全市场分钟序列
        mkt = None
        try:
            ag = df.groupby("hm", sort=True).agg(
                avg_chg=("pct", "mean"), up_ratio=("is_up", "mean"),
                sealed=("at_up", "sum"), limit_down=("at_down", "sum"),
            ).reindex(times)
            mkt = {
                "times": times,
                "avg_chg": _clean_numeric(ag["avg_chg"].tolist(), 2),
                "up_ratio": _clean_numeric(ag["up_ratio"].tolist(), 3),
                "sealed": _clean_numeric(ag["sealed"].tolist(), 0),
                "limit_down": _clean_numeric(ag["limit_down"].tolist(), 0),
            }
            for typ, key in (("first_limit_up", "new_limit_up"), ("limit_up_break", "break"),
                             ("limit_up_reseal", "reseal"), ("first_limit_down", "new_limit_down")):
                mkt[key] = [sum(1 for e in all_events if e["type"] == typ and e["time"] == t) for t in times]
        except Exception:  # noqa: BLE001 - 市场序列失败不影响事件层
            mkt = None

        # 质量核对
        n_first_up = sum(1 for e in all_events if e["type"] == "first_limit_up")
        n_sealed = sum(1 for p in profiles.values() if p.get("limit_up_sealed_close"))
        n_failed = sum(1 for p in profiles.values() if p.get("limit_up_failed"))
        n_first_down = sum(1 for e in all_events if e["type"] == "first_limit_down")
        n_down_sealed = sum(1 for p in profiles.values() if p.get("limit_down_sealed_close"))
        expected = _expected_from_context(ctx)
        warnings: list[str] = []
        if expected.get("limit_up") is not None and expected["limit_up"] != n_sealed:
            warnings.append(f"涨停封板核对：快照 {expected['limit_up']} / 分钟线 {n_sealed}")
        if expected.get("limit_down") is not None and expected["limit_down"] != n_down_sealed:
            warnings.append(f"跌停核对：快照 {expected['limit_down']} / 分钟线封住 {n_down_sealed}")
        if expected.get("fail_limit") is not None and expected["fail_limit"] != n_failed:
            # 这是分钟末价口径的已知盲区（分钟内炸板又回封看不见），不是算错；
            # 仍写进 warnings，让「差多少」可见。
            warnings.append(
                f"炸板核对：快照 {expected['fail_limit']} / 分钟线 {n_failed}"
                f"（差 {expected['fail_limit'] - n_failed} 为分钟内回封，分钟末价不可见）"
            )
        if expected.get("touched_limit") is not None and expected["touched_limit"] != n_first_up:
            warnings.append(
                f"触板核对：快照 {expected['touched_limit']} / 分钟线首封 {n_first_up}"
            )
        if len(times) != 240:
            warnings.append(f"分钟轴 {len(times)} 点（正常 240）")
        if n_first_up != n_sealed + n_failed:
            warnings.append(f"首封 {n_first_up} ≠ 封住 {n_sealed} + 失败 {n_failed}")
        quality = "ok" if not warnings else "warn"

        coverage = {
            "intraday_rows": len(df),
            "intraday_symbols": int(df["code"].nunique()),
            "state_symbols": len(state),
            "matched_symbols": sum(1 for c in profiles if state.get(c)),
            "unmatched_symbols": sum(1 for c in profiles if not state.get(c)),
            "minutes": len(times),
            "events": len(all_events),
            "first_limit_up": n_first_up,
            "limit_up_sealed": n_sealed,
            "limit_up_failed": n_failed,
            "first_limit_down": n_first_down,
            "limit_down_sealed": n_down_sealed,
            "prev_limit_up": len(prev_codes),
            "boards_matched": len(boards),
            "themes": len(themes_out),
            "theme_membership_source": membership_source,
            "limit_price_corrections": (len(corrections) if corrections
                                        else len(state_doc.get("limit_price_corrections") or {})),
            "expected": expected,
        }
        key_events = [e for e in all_events if e.get("key")]
        # 给 UI 的叙事句：题材挑「值得说的」事件（高板 + 早首封 + 它们的开合），
        # 不是按时间把 09:30 一堆 ST 顶到最前。
        narrative = []
        for th in themes_out:
            evs = _theme_focus_events(th["name"], all_events)
            narrative.append({
                "theme": th["name"],
                "sentence": "；".join(e.get("text") or "" for e in evs),
                "stats": _theme_stats_line(th.get("stats") or {}),
                "event_ids": [e["id"] for e in evs],
                "more": 0,
            })

        doc = {
            "ok": True, "available": True, "date": date,
            "generated_at": datetime.now().isoformat(timespec="seconds"),
            "elapsed_ms": int((time.perf_counter() - t0) * 1000),
            "quality": quality, "warnings": warnings,
            "coverage": coverage, "context": ctx,
            "themes": themes_out,
            "market_series": mkt,
            "events": all_events,
            "key_events": key_events,
            "narrative": narrative,
            "notes": [
                "事件为分钟末成交价口径；分钟内开合不可见。",
                "题材成员为当日热概念 + 概念板块成分；membership_source 见 coverage。",
                "仅事实与规则抽取，不含交易指令。",
            ],
        }
        _write_json_atomic(p, doc)
        return doc


def load_review(date: str) -> dict | None:
    d = _load_json(_review_path(date))
    if d is None and _review_path(date).exists():
        return None
    return d


def latest_date() -> str | None:
    base = _minute_dir()
    if not base.exists():
        return None
    ds = sorted(p.name for p in base.iterdir() if p.is_dir() and (p / "review.json").exists())
    return ds[-1] if ds else None


__all__ = [
    "_review_path",
    "_state_path",
    "build_day",
    "capture_snapshot_state",
    "ensure_state",
    "latest_date",
    "load_review",
]
