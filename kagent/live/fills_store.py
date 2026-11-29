"""成交回单存储（本地 JSON，按 (date,code,side,price,shares,time) 去重）。"""

from __future__ import annotations

import hashlib
import json
import threading
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
PATH = ROOT / "data" / "settings" / "fills.json"
_LOCK = threading.RLock()


def _key(f: dict) -> str:
    blob = "|".join(str(f.get(k) or "") for k in ("date", "code", "side", "price", "shares", "time"))
    return hashlib.sha256(blob.encode()).hexdigest()[:16]


def _read() -> list[dict]:
    if not PATH.exists():
        return []
    try:
        raw = json.loads(PATH.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError):
        return []
    return raw if isinstance(raw, list) else []


def _write(items: list[dict]) -> None:
    PATH.parent.mkdir(parents=True, exist_ok=True)
    PATH.write_text(json.dumps(items, ensure_ascii=False, indent=2), encoding="utf-8")


def add_fills(rows: list[dict]) -> tuple[list[dict], int]:
    """返回 (全部回单, 新增条数)。"""
    with _LOCK:
        items = _read()
        seen = {i.get("key") or _key(i) for i in items}
        added = 0
        for r in rows:
            k = _key(r)
            if k in seen:
                continue
            seen.add(k)
            items.append({**r, "key": k})
            added += 1
        if added:
            _write(items)
        return items, added


def list_fills(date: str | None = None) -> list[dict]:
    with _LOCK:
        items = _read()
    if date:
        items = [i for i in items if i.get("date") == date]
    return sorted(items, key=lambda x: (x.get("date", ""), x.get("time", "")))


def clear() -> None:
    with _LOCK:
        if PATH.exists():
            PATH.unlink()
