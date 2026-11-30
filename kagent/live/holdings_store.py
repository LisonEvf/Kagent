"""用户持仓（本地文件，供卖出侧计划使用）。不接账户、不同步券商，纯手工录入。

``bought_at``（建仓日期 YYYY-MM-DD，可选）用于 T+1 门控（D7-17）：当日建仓的
股份今日不可卖，卖出信号要走「被骗」分支而不是普通止损分支。
"""

from __future__ import annotations

import json
import re
import threading
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
PATH = ROOT / "data" / "settings" / "holdings.json"
_LOCK = threading.RLock()
_DATE = re.compile(r"^\d{4}-\d{2}-\d{2}$")


def _valid_bought_at(s: str) -> bool:
    """YYYY-MM-DD 且月/日在合法区间（与 t1._valid_date 同口径）。"""
    if not _DATE.match(s):
        return False
    return "01" <= s[5:7] <= "12" and "01" <= s[8:10] <= "31"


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
        bought_at = str(h.get("bought_at") or "").strip()
        if not _valid_bought_at(bought_at):
            bought_at = ""
        out.append({"code": code, "name": str(h.get("name") or ""), "cost": cost,
                    "shares": shares, "note": str(h.get("note") or ""),
                    "bought_at": bought_at})
    return out


def _write(items: list[dict]) -> None:
    PATH.parent.mkdir(parents=True, exist_ok=True)
    PATH.write_text(json.dumps(items, ensure_ascii=False, indent=2), encoding="utf-8")


def list_holdings() -> list[dict]:
    with _LOCK:
        return _read()


def upsert_holding(code: str, name: str, cost: float, shares: int, note: str = "",
                   bought_at: str = "") -> list[dict]:
    code = code.strip()
    if len(code) != 6 or not code.isdigit():
        raise ValueError("code 必须是 6 位数字代码")
    if cost <= 0:
        raise ValueError("cost 必须 > 0")
    if shares <= 0:
        raise ValueError("shares 必须是正整数")
    bought_at = (bought_at or "").strip()
    if bought_at and not _valid_bought_at(bought_at):
        raise ValueError("bought_at 必须是合法的 YYYY-MM-DD 日期或留空")
    with _LOCK:
        old = next((h for h in _read() if h["code"] == code), None)
        # 未显式给日期时保留旧记录里的建仓日期（避免改成本/股数时把 T+1 依据弄丢）
        if not bought_at and old:
            bought_at = old.get("bought_at", "")
        items = [h for h in _read() if h["code"] != code]
        items.append({"code": code, "name": name.strip(), "cost": round(float(cost), 3),
                      "shares": int(shares), "note": note.strip(),
                      "bought_at": bought_at})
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
