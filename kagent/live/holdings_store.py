"""用户持仓（本地文件，供卖出侧计划使用）。不接账户、不同步券商，纯手工录入。"""

from __future__ import annotations

import json
import threading
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
PATH = ROOT / "data" / "settings" / "holdings.json"
_LOCK = threading.RLock()


def _read() -> list[dict]:
    if not PATH.exists():
        return []
    try:
        raw = json.loads(PATH.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError):
        return []
    out = []
    for h in raw if isinstance(raw, list) else []:
        try:
            code = str(h.get("code", "")).strip()
            cost = float(h.get("cost", 0))
            shares = int(h.get("shares", 0))
        except (TypeError, ValueError):
            continue
        if len(code) != 6 or cost <= 0 or shares <= 0:
            continue
        out.append({"code": code, "name": str(h.get("name") or ""), "cost": cost,
                    "shares": shares, "note": str(h.get("note") or "")})
    return out


def _write(items: list[dict]) -> None:
    PATH.parent.mkdir(parents=True, exist_ok=True)
    PATH.write_text(json.dumps(items, ensure_ascii=False, indent=2), encoding="utf-8")


def list_holdings() -> list[dict]:
    with _LOCK:
        return _read()


def upsert_holding(code: str, name: str, cost: float, shares: int, note: str = "") -> list[dict]:
    code = code.strip()
    if len(code) != 6 or not code.isdigit():
        raise ValueError("code 必须是 6 位数字代码")
    if cost <= 0:
        raise ValueError("cost 必须 > 0")
    if shares <= 0:
        raise ValueError("shares 必须是正整数")
    with _LOCK:
        items = [h for h in _read() if h["code"] != code]
        items.append({"code": code, "name": name.strip(), "cost": round(float(cost), 3),
                      "shares": int(shares), "note": note.strip()})
        _write(items)
        return items


def remove_holding(code: str) -> list[dict]:
    with _LOCK:
        items = [h for h in _read() if h["code"] != code.strip()]
        _write(items)
        return items


def clear_holdings() -> None:
    with _LOCK:
        if PATH.exists():
            PATH.unlink()
