"""每日涨停池 / 竞价量持久化（用于「昨日涨停溢价」与「竞价量比」）。

只存派生所需的最小字段，按交易日一个文件；同一天重复写入是幂等的。
数据目录：``data/settings/pool/``（已 gitignore）。
"""

from __future__ import annotations

import json
import threading
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
DIR = ROOT / "data" / "settings" / "pool"
_LOCK = threading.RLock()


def _path(kind: str, date: str) -> Path:
    return DIR / f"{kind}_{date}.json"


def _read(kind: str, date: str) -> list[dict] | None:
    p = _path(kind, date)
    if not p.exists():
        return None
    try:
        raw = json.loads(p.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError):
        return None
    return raw.get("items") if isinstance(raw, dict) else None


def _write(kind: str, date: str, items: list[dict]) -> None:
    DIR.mkdir(parents=True, exist_ok=True)
    p = _path(kind, date)
    p.write_text(json.dumps({"date": date, "items": items}, ensure_ascii=False), encoding="utf-8")


def dates(kind: str) -> list[str]:
    if not DIR.exists():
        return []
    return sorted(p.stem[len(kind) + 1:] for p in DIR.glob(f"{kind}_*.json"))


def prev_date(kind: str, date: str) -> str | None:
    earlier = [d for d in dates(kind) if d < date]
    return earlier[-1] if earlier else None


# ---------------------------------------------------------------- 涨停池

def save_limit_up(date: str, rows: list[dict]) -> None:
    """rows: [{code,name,close,chg,amount_yi}]（只保留涨停股）。"""
    items = [
        {"code": str(r["code"]), "name": str(r.get("name") or ""),
         "close": round(float(r.get("close") or 0), 2),
         "chg": round(float(r.get("chg") or 0), 2),
         "amount_yi": round(float(r.get("amount_yi") or 0), 2)}
        for r in rows
    ]
    with _LOCK:
        _write("limit_up", date, items)


def prev_limit_up(date: str) -> tuple[str | None, list[dict]]:
    d = prev_date("limit_up", date)
    return (d, _read("limit_up", d) or []) if d else (None, [])


def premium(date: str, today_rows: list[dict]) -> dict | None:
    """昨日涨停股的今日开盘/收盘溢价（开盘溢价 = 今日 open / 昨收 - 1）。"""
    base_date, pool = prev_limit_up(date)
    if not base_date or not pool:
        return None
    by_code = {str(r["code"]): r for r in today_rows}
    opens, closes, hit = [], [], []
    # 晋级率：昨日涨停 → 今日**仍然涨停**（不是「还在涨」）。
    # 这是情绪周期最核心的持续性指标：晋级率崩 = 昨日最强的钱今天没接住。
    promoted = 0
    for p in pool:
        r = by_code.get(p["code"])
        if not r:
            continue
        pre = float(r.get("pre_close") or 0)
        open_p = float(r.get("open") or 0)
        close_p = float(r.get("close") or 0)
        if pre <= 0 or open_p <= 0:
            continue
        o = (open_p / pre - 1) * 100
        c = (close_p / pre - 1) * 100 if close_p > 0 else 0.0
        opens.append(o)
        closes.append(c)
        if r.get("is_limit_up"):
            promoted += 1
        hit.append({"code": p["code"], "name": p.get("name") or r.get("name"),
                    "open_pct": round(o, 2), "close_pct": round(c, 2)})
    if not opens:
        return None
    return {
        "base_date": base_date,
        "pool_n": len(pool),
        "matched_n": len(opens),
        "avg_open": round(sum(opens) / len(opens), 2),
        "avg_close": round(sum(closes) / len(closes), 2),
        # 晋级率（%）：分母用**匹配上的**样本数，不是昨日池总数——
        # 停牌/退市的票今天没有行情，算进分母会把晋级率系统性压低。
        "promoted_n": promoted,
        "promotion_rate": round(promoted / len(opens) * 100, 2),
        "positive": sum(opens) / len(opens) > 0,
        "samples": sorted(hit, key=lambda x: x["open_pct"], reverse=True)[:10],
    }


# ---------------------------------------------------------------- 竞价量

def save_auction(date: str, rows: list[dict]) -> None:
    """rows: [{code,name,pre_close,matched,price}]（9:25 时点的累计匹配量）。"""
    items = [
        {"code": str(r["code"]), "name": str(r.get("name") or ""),
         "pre_close": round(float(r.get("pre_close") or 0), 2),
         "matched": int(r.get("matched") or 0),
         "price": round(float(r.get("price") or 0), 2)}
        for r in rows if int(r.get("matched") or 0) > 0
    ]
    with _LOCK:
        _write("auction", date, items)


def prev_auction(date: str) -> dict[str, dict]:
    """上一日的竞价量：{code: row}。"""
    d = prev_date("auction", date)
    if not d:
        return {}
    return {str(r["code"]): r for r in (_read("auction", d) or [])}


# ---------------------------------------------------------------- 板块排名

def save_sector_ranking(date: str, sectors: list[dict]) -> None:
    """存当日板块涨跌幅榜（供次日比较轮动）。

    只存 ``name`` + ``chg`` + ``chg_source``：轮动只需要「排名与涨跌」，
    多存会让文件变大且引入与当日无关的字段，次日口径容易对不上。
    **只收官方口径**（``chg_source == "tdx"``）——探针均值不是板块涨跌幅，
    拿它当轮动依据会造成与 ``_build_rotation`` 里记录过的同一类失真。
    """
    items = [
        {"name": str(s["name"]), "chg": round(float(s.get("chg") or 0), 2)}
        for s in sectors
        if s.get("name") and s.get("chg_source") == "tdx"
    ]
    if not items:
        return
    with _LOCK:
        _write("sector_rank", date, items)


def prev_sector_ranking(date: str) -> list[dict]:
    """上一交易日的板块涨跌幅榜；没有则返回空列表。"""
    d = prev_date("sector_rank", date)
    return _read("sector_rank", d) or [] if d else []
