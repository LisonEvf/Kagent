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
