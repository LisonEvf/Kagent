"""从 ``data/history/kline`` 重建每日**收盘**宽度（D15-25）。

## 为什么需要

- ``archive`` 的 ``data/memory/daily/<date>.json`` 是 ``service.market_snapshot()``
  每次构建时顺手写的，**当日首次写入后不再覆盖** → 历史存档大量是 08:53 盘前 /
  10:41 盘中 / 11:26 上午的快照，根本不能当「次日实际」。
  例：12-07 saved_at=10:41、12-08=11:26、12-04=09:28（只有 12-02 是 22:28 的盘后）；
  12-03/09/11 是 amount 0；12-13/14/15 三天完全相同（1140.0 / 1.0 / 20）。
- ``data/history/kline`` 是 5585 只 × 325 天的日线（收盘价 + amount），可以重算
  **收盘** 的 ``up_ratio / amount_yi / limit_up / limit_down / median / mean``。

## 口径与验证

- ``up_ratio = up / n``（n = 有效价 > 0 的股票数）
- ``amount_yi = sum(amount) / 1e8``
- 涨停 = ``close == 按板别算出的涨停价``：主板 10%、创业板/科创板 20%、北交所 30%。
  **不按 ST 名字改幅度**——Kagent 实测全 A ST 股的交易所涨跌停价清一色
  10%/20%/30%（没有 5%）；且 ``pre_close`` 先 round 到 2 位再算涨停价
  （数据源是 float32，直接算会差 1 分钱）。
- 已验证：12-02 与当日盘后好快照：up_ratio .682 vs .6815、median 0.90 vs 0.9、
  mean 1.30 vs 1.36、amount 18331 vs 18348.7 ✓；今天 12-15 的涨停规则复现
  Kagent 的 42/42（含 *ST美丽 1.11=1.01×1.10）。
- **structure 无法从日线还原 → 留空**（结算时 structure 维度记 unknown，
  不编造）。
"""

from __future__ import annotations

import json
import os
from datetime import datetime
from decimal import ROUND_HALF_UP, Decimal
from pathlib import Path

from kagent.paths import data_root

KLINE_DIR = data_root() / "history" / "kline"
NAMES_PATH = data_root() / "history" / "names.json"
DEFAULT_PATH = data_root() / "memory" / "review_actuals_rebuilt.json"

_ENV = "KAGENT_REBUILT_ACTUALS_PATH"


def _out_path() -> Path:
    env = os.environ.get(_ENV)
    return Path(env) if env else DEFAULT_PATH


def limit_ratio(code: str) -> Decimal:
    """板别涨跌幅上限：主板 10%、创业板/科创板 20%、北交所 30%（不看 ST）。"""
    code = str(code or "")
    if code.startswith(("300", "301", "688")):
        return Decimal("0.20")
    if code.startswith(("8", "920", "43")):
        return Decimal("0.30")
    return Decimal("0.10")


def limit_price(pre_close: float, ratio: Decimal) -> float:
    """涨停价（pre_close 先 round(2) 再四舍五入到分）。"""
    p = Decimal(str(round(float(pre_close), 2)))
    return float((p * (1 + ratio)).quantize(Decimal("0.01"), rounding=ROUND_HALF_UP))


def rebuild(dates: list[str], *, kline_dir: Path | None = None) -> dict[str, dict]:
    """按日重算收盘宽度。返回 ``{date: actual}``（缺数据的日期不出现）。"""
    kd = Path(kline_dir) if kline_dir else KLINE_DIR
    want = set(dates)
    acc: dict[str, dict] = {
        d: {"n": 0, "up": 0, "down": 0, "flat": 0, "lu": 0, "ld": 0,
            "amount": 0.0, "pcts": []}
        for d in want
    }
    for p in kd.glob("*.jsonl"):
        code = p.stem
        try:
            with p.open("r", encoding="utf-8") as fh:
                rows = [json.loads(line) for line in fh if line.strip()]
        except (OSError, json.JSONDecodeError):
            continue
        ratio = limit_ratio(code)
        for i in range(1, len(rows)):
            r = rows[i]
            d = str(r.get("d") or "")
            if d not in want:
                continue
            pc = float(rows[i - 1].get("c") or 0)
            c = float(r.get("c") or 0)
            if pc <= 0 or c <= 0:
                continue
            a = acc[d]
            a["n"] += 1
            pct = (c / pc - 1) * 100
            a["pcts"].append(pct)
            if pct > 0:
                a["up"] += 1
            elif pct < 0:
                a["down"] += 1
            else:
                a["flat"] += 1
            a["amount"] += float(r.get("amount") or 0)
            if abs(c - limit_price(pc, ratio)) < 0.005:
                a["lu"] += 1
            if abs(c - limit_price(pc, -ratio)) < 0.005:
                a["ld"] += 1

    out: dict[str, dict] = {}
    for d in sorted(want):
        a = acc[d]
        n = a["n"]
        if n <= 0 or a["amount"] <= 0:
            continue       # 该日无有效数据（如盘前占位）→ 不产出，保持「待补」
        pcts = sorted(a["pcts"])
        mid = len(pcts) // 2
        med = pcts[mid] if len(pcts) % 2 else (pcts[mid - 1] + pcts[mid]) / 2
        out[d] = {
            "as_of": d,
            "structure": "",          # 日线无法还原结构 → 留给结算记 unknown
            "limit_up": a["lu"],
            "limit_down": a["ld"],
            "up_ratio": round(a["up"] / n, 4),
            "amount_yi": round(a["amount"] / 1e8, 1),
            "n": n,
            "up": a["up"],
            "down": a["down"],
            "flat": a["flat"],
            "median": round(med, 2),
            "mean": round(sum(pcts) / n, 2),
            "source": "history_kline_rebuilt",
        }
    return out


def build(dates: list[str], *, kline_dir: Path | None = None) -> dict[str, dict]:
    """重算并落盘，返回 ``{date: actual}``。"""
    out = rebuild(dates, kline_dir=kline_dir)
    stamp = datetime.now().isoformat(timespec="seconds")
    for v in out.values():
        v["built_at"] = stamp
    p = _out_path()
    p.parent.mkdir(parents=True, exist_ok=True)
    p.write_text(json.dumps(out, ensure_ascii=False, indent=1), encoding="utf-8")
    return out


def load() -> dict[str, dict]:
    p = _out_path()
    if not p.exists():
        return {}
    try:
        data = json.loads(p.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError):
        return {}
    return data if isinstance(data, dict) else {}


def clear() -> None:
    p = _out_path()
    try:
        if p.exists():
            p.unlink()
    except OSError:
        pass


__all__ = ["DEFAULT_PATH", "KLINE_DIR", "build", "clear", "limit_price",
           "limit_ratio", "load", "rebuild"]
