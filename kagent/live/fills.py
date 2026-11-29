"""成交回单 CSV 解析（本地模型 ornith 生成 + 人工复核）。

支持中英文表头 / 无表头、BOM、全角标点、千分位、SH/SZ 前缀；
日期支持 2026-11-27 / 2026/11/27 / 20261127；脏行进 ``errors``，不抛异常。
"""

import csv
import io
import re
from datetime import datetime
from typing import Any, Dict, List, Optional


def _clean_cell(value: str) -> str:
    if value is None:
        return ""
    return value.strip()


def _to_halfwidth(text: str) -> str:
    out = []
    for ch in text:
        o = ord(ch)
        if 0xFF01 <= o <= 0xFF5E:
            out.append(chr(o - 0xFEE0))
        elif o == 0x3000:
            out.append(" ")
        else:
            out.append(ch)
    return "".join(out)


def _normalize_side(raw: str) -> Optional[str]:
    s = _clean_cell(raw).lower()
    if s in ("买入", "买", "b", "buy"):
        return "buy"
    if s in ("卖出", "卖", "s", "sell"):
        return "sell"
    if s == "证券买入":
        return "buy"
    if s == "证券卖出":
        return "sell"
    return None


def _normalize_date(raw: str) -> Optional[str]:
    s = _clean_cell(raw)
    if not s:
        return None
    m = re.match(r"^(\d{4})[-/](\d{1,2})[-/](\d{1,2})$", s)
    if m:
        y, mo, d = int(m.group(1)), int(m.group(2)), int(m.group(3))
        try:
            return datetime(y, mo, d).strftime("%Y-%m-%d")
        except ValueError:
            return None
    m = re.match(r"^(\d{8})$", s)
    if m:
        y, mo, d = int(m.group(1)[:4]), int(m.group(1)[4:6]), int(m.group(1)[6:8])
        try:
            return datetime(y, mo, d).strftime("%Y-%m-%d")
        except ValueError:
            return None
    return None


def _normalize_code(raw: str) -> str:
    s = _clean_cell(raw).upper()
    if s.startswith("SH") or s.startswith("SZ"):
        s = s[2:]
    s = re.sub(r"[^0-9A-Za-z]", "", s)
    if not s:
        return ""
    if s.isalpha():
        return s
    digits = re.sub(r"[^0-9]", "", s)
    if digits:
        s = digits
    return s.zfill(6)[:6]


def _parse_number(raw: str, kind: str) -> Any:
    s = _clean_cell(raw).replace(",", "").replace(" ", "")
    if not s:
        return None
    if kind == "price":
        try:
            v = float(s)
        except ValueError:
            return None
        if v > 0:
            return v
        return None
    if not re.match(r"^[+-]?\d+$", s):
        return None
    v = int(s)
    if v > 0:
        return v
    return None


_HEADER_MAP = {
    "日期": "date",
    "date": "date",
    "代码": "code",
    "code": "code",
    "方向": "side",
    "side": "side",
    "价格": "price",
    "price": "price",
    "数量": "shares",
    "shares": "shares",
    "时间": "time",
    "time": "time",
    "名称": "name",
    "name": "name",
}

_REQUIRED = ["date", "code", "side", "price", "shares"]


def _detect_columns(header: List[str]) -> Optional[Dict[str, int]]:
    found: Dict[str, int] = {}
    for idx, cell in enumerate(header):
        key = _HEADER_MAP.get(_clean_cell(cell).lower())
        if key and key not in found:
            found[key] = idx
    for req in _REQUIRED:
        if req not in found:
            return None
    return found


def _assume_columns(ncols: int) -> Dict[str, int]:
    order = ["date", "code", "side", "price", "shares", "time", "name"]
    return {name: idx for idx, name in enumerate(order[:ncols])}


def parse_fills(text: str) -> Dict[str, Any]:
    if text is None:
        return {"ok": False, "rows": [], "errors": [], "columns": {}}
    if text.startswith("\ufeff"):
        text = text[1:]
    text = _to_halfwidth(text)

    reader = csv.reader(io.StringIO(text))
    all_rows: List[List[str]] = []
    for row in reader:
        all_rows.append(row)

    errors: List[Dict[str, Any]] = []
    rows: List[Dict[str, Any]] = []
    columns: Dict[str, int] = {}

    data_rows: List[tuple] = []
    header_idx: Optional[int] = None

    for pos, row in enumerate(all_rows):
        line_no = pos + 1
        if not row:
            continue
        stripped = [_clean_cell(c) for c in row]
        if all(c == "" for c in stripped):
            continue
        if stripped[0].startswith("#"):
            continue
        norm = [_clean_cell(c).lower() for c in row]
        detected = _detect_columns(row)
        if detected is not None:
            header_idx = line_no
            columns = detected
            continue
        if header_idx is None:
            ncols = len(row)
            if ncols >= 5:
                columns = _assume_columns(ncols)
                header_idx = line_no
            else:
                errors.append({
                    "line": line_no,
                    "reason": "列数不足，无法识别表头或数据",
                })
                continue
        data_rows.append((line_no, row))

    if not columns:
        return {"ok": False, "rows": [], "errors": errors, "columns": {}}

    for line_no, row in data_rows:
        def get(col: str) -> str:
            idx = columns.get(col)
            if idx is None or idx >= len(row):
                return ""
            return _clean_cell(row[idx])

        stripped = [_clean_cell(c) for c in row]
        if all(c == "" for c in stripped):
            continue
        if stripped[0].startswith("#"):
            continue

        side_raw = get("side")
        side = _normalize_side(side_raw)
        if side is None:
            errors.append({
                "line": line_no,
                "reason": "direction 无效: %s" % side_raw,
            })
            continue

        date_raw = get("date")
        date = _normalize_date(date_raw)
        if date is None:
            errors.append({
                "line": line_no,
                "reason": "date 格式无效: %s" % date_raw,
            })
            continue

        code = _normalize_code(get("code"))
        if not code:
            errors.append({
                "line": line_no,
                "reason": "code 为空或无效",
            })
            continue

        price = _parse_number(get("price"), "price")
        if price is None:
            errors.append({
                "line": line_no,
                "reason": "price 不是正数",
            })
            continue

        shares = _parse_number(get("shares"), "shares")
        if shares is None:
            errors.append({
                "line": line_no,
                "reason": "shares 不是正整数",
            })
            continue

        time_raw = get("time")
        time_val = ""
        if time_raw:
            m = re.match(r"^(\d{1,2}):(\d{2})(?::(\d{2}))?", time_raw)
            if m:
                hh = int(m.group(1))
                mm = int(m.group(2))
                ss = int(m.group(3)) if m.group(3) else 0
                if 0 <= hh <= 23 and 0 <= mm <= 59 and 0 <= ss <= 59:
                    time_val = "%02d:%02d:%02d" % (hh, mm, ss)
                else:
                    time_val = ""
            else:
                time_val = ""

        name_val = _clean_cell(get("name"))

        amount = round(price * shares, 2)

        rows.append({
            "date": date,
            "code": code,
            "side": side,
            "price": price,
            "shares": shares,
            "amount": amount,
            "time": time_val,
            "name": name_val,
        })

    return {
        "ok": len(rows) >= 1,
        "rows": rows,
        "errors": errors,
        "columns": columns,
    }
