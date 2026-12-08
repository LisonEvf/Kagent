"""成交回单存储（本地 JSON，按 (date,code,side,price,shares,time) 去重）。

## 为什么要有单条增删改

原本只有「批量导入」和「清空」两个动作。实际用起来立刻遇到三个问题：

- **录错一条就得清空重来**：整个文件是唯一的改法；
- **漏一笔只能再粘一遍 CSV**：而重复行会被去重静默吞掉，用户不知道到底加没加上；
- **看得到但删不掉单条**：券商对账单和手工补录混在一起时无法区分。

所以这里补上 ``add_one`` / ``update_one`` / ``delete_one``，
并让每个动作返回**受影响的记录**，由调用方决定怎么提示。

## 改记录会换 key

``key`` 是内容哈希（含价格/数量/时间），改任意字段都会变。
所以 ``update_one`` 按**旧 key** 定位、写入**新 key**，
并在返回值里把两个 key 都带出去，避免前端拿着旧 key 再操作时找不到记录。
"""

from __future__ import annotations

import hashlib
import json
import threading
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
PATH = ROOT / "data" / "settings" / "fills.json"
_LOCK = threading.RLock()

# 允许的买卖方向（中英文都收，统一存成 buy/sell）
_SIDE_ALIASES = {
    "buy": "buy", "b": "buy", "买": "buy", "买入": "buy", "证券买入": "buy",
    "sell": "sell", "s": "sell", "卖": "sell", "卖出": "sell", "证券卖出": "sell",
}

FIELDS = ("date", "code", "side", "price", "shares", "time", "name", "fee", "note")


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


def normalize(row: dict) -> dict:
    """规范化一条回单：方向统一、价格/数量转数字、代码补零。

    抛 ``ValueError`` 说明这条数据本身不合法（缺字段/数值非法），
    由上层转成 400 —— 不要静默丢弃，用户需要知道哪一条没进去。
    """
    out: dict = {}
    for k in FIELDS:
        if k in row and row[k] not in (None, ""):
            out[k] = row[k]

    date = str(out.get("date") or "").strip()
    if not date:
        raise ValueError("缺少日期")
    out["date"] = date[:10]

    code = str(out.get("code") or "").strip().upper()
    for pre in ("SH", "SZ", "BJ"):
        if code.startswith(pre):
            code = code[len(pre):]
    if not (len(code) == 6 and code.isdigit()):
        raise ValueError(f"代码格式不对：{row.get('code')!r}")
    out["code"] = code

    side_raw = str(out.get("side") or "").strip().lower()
    side = _SIDE_ALIASES.get(side_raw)
    if not side:
        raise ValueError(f"方向只能是买入/卖出：{row.get('side')!r}")
    out["side"] = side

    try:
        price = float(out.get("price"))
    except (TypeError, ValueError):
        raise ValueError(f"价格非法：{out.get('price')!r}") from None
    if price <= 0:
        raise ValueError("价格必须 > 0")
    out["price"] = round(price, 4)

    try:
        shares = int(float(out.get("shares")))
    except (TypeError, ValueError):
        raise ValueError(f"数量非法：{out.get('shares')!r}") from None
    if shares <= 0:
        raise ValueError("数量必须 > 0")
    out["shares"] = shares

    if out.get("time"):
        out["time"] = str(out["time"]).strip()[:8]
    return out


def add_one(row: dict) -> dict:
    """新增一条回单。重复（同内容）时返回 ``duplicate=True`` 而不静默跳过。"""
    rec = normalize(row)
    with _LOCK:
        items = _read()
        seen = {i.get("key") or _key(i) for i in items}
        k = _key(rec)
        if k in seen:
            existing = next(i for i in items if (i.get("key") or _key(i)) == k)
            return {**existing, "duplicate": True}
        entry = {**rec, "key": k}
        items.append(entry)
        _write(items)
        return {**entry, "duplicate": False}


def update_one(old_key: str, row: dict) -> dict:
    """按旧 key 修改一条回单。返回新的记录（含新 key）。"""
    rec = normalize(row)
    with _LOCK:
        items = _read()
        idx = next((i for i, it in enumerate(items)
                    if (it.get("key") or _key(it)) == old_key), None)
        if idx is None:
            raise KeyError(f"找不到回单：{old_key}")
        new_key = _key(rec)
        items[idx] = {**rec, "key": new_key}
        _write(items)
        return {"before_key": old_key, **items[idx]}


def delete_one(key: str) -> dict:
    """按 key 删除一条回单。"""
    with _LOCK:
        items = _read()
        idx = next((i for i, it in enumerate(items)
                    if (it.get("key") or _key(it)) == key), None)
        if idx is None:
            raise KeyError(f"找不到回单：{key}")
        removed = items.pop(idx)
        _write(items)
        return removed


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
