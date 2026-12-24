"""从 tdxview canonical ``md.bar`` 重建 Kagent 日线数据集（纯 Python，不用 pandas）。

`scripts/build_history_dataset.py --source tdxview` 的实际实现。原 pandas 版在
本机重复运行时触发过 Windows 原生 access violation（GC 期间）；这里改用逐票
``DataService._query`` + 纯 Python 列表计算 qfq 因子，避开 pandas/arrow 的大
对象生命周期。输出格式与旧 builder 完全一致（``data/history/kline/*.jsonl``）。

- 价格：与 ``DataService._build_daily(adjust="qfq")`` 同一条 qfq 链（pre_close /
  前收 的链式因子；见 ``_qfq_mult``）；
- 成交量：保持**未复权原始股数**（与旧 opentdx QFQ 数据集一致）；
- 保留旧数据集中晚于 canonical ``asOf`` 的尾部行（兼容尚未 ingestion 的日期）；
- names 沿用已有，缺失从 ``v_instruments`` 补；boards/shares/board_kline 保留。
"""

from __future__ import annotations

import json
import math
import time
from datetime import datetime
from pathlib import Path
from typing import Any


def _f(v: Any) -> float | None:
    if v is None:
        return None
    try:
        x = float(v)
    except (TypeError, ValueError):
        return None
    return x if math.isfinite(x) else None


def _qfq_mult(closes: list[float | None], pres: list[float | None]) -> list[float]:
    """复刻 DataService._adjust_multipliers(df, 'qfq')，不依赖 numpy/pandas。"""
    n = len(closes)
    mult = [1.0] * n
    if n < 2:
        return mult
    ratio = [1.0] * n
    for i in range(1, n):
        prev = _f(closes[i - 1])
        pre = _f(pres[i])
        cur = _f(closes[i])
        if prev is None or pre is None or cur is None or prev <= 0:
            continue
        r = pre / prev
        if (math.isfinite(r) and 0.05 < r < 20.0 and abs(r - 1.0) > 1e-9):
            ratio[i] = r
    for i in range(n - 2, -1, -1):
        mult[i] = mult[i + 1] * ratio[i + 1]
    return mult


def build_history_from_tdxview(out_dir: str | Path, days: int = 725, limit: int = 0) -> dict:
    from kagent.data import intraday_store
    from kagent.data import tdxview_bridge as tv

    out = Path(out_dir)
    kline_dir = out / "kline"
    kline_dir.mkdir(parents=True, exist_ok=True)
    t0 = time.time()
    svc = tv.get_data_service()
    day_rows = svc._query(
        "SELECT DISTINCT trade_date FROM v_bars ORDER BY trade_date DESC LIMIT ?",
        [int(days)],
    )
    day_list = sorted(str(r["trade_date"])[:10] for r in day_rows)
    if not day_list:
        raise RuntimeError("v_bars 无交易日数据")
    as_of = day_list[-1]
    sym_rows = svc._query(
        "SELECT DISTINCT instrument_id FROM v_bars WHERE trade_date >= ? "
        "ORDER BY instrument_id",
        [day_list[0]],
    )
    symbols = [str(r["instrument_id"]) for r in sym_rows]
    if limit:
        symbols = symbols[: int(limit)]
    print(f"[tdxview] canonical md.bar：{len(symbols)} 只 × 最近 {len(day_list)} 个交易日"
          f"（{day_list[0]} ~ {as_of}）", flush=True)

    names: dict[str, str] = {}
    np_ = out / "names.json"
    if np_.exists():
        try:
            names = json.loads(np_.read_text(encoding="utf-8"))
        except (OSError, json.JSONDecodeError):
            names = {}
    try:
        for r in svc._query("SELECT instrument_id, name FROM v_instruments"):
            code = str(r.get("instrument_id") or "").rsplit(".", 1)[-1]
            if code and r.get("name"):
                names.setdefault(code, str(r["name"]))
    except Exception as exc:  # noqa: BLE001
        print(f"[tdxview] 名称补全失败（沿用已有 names.json）：{exc}", flush=True)

    saved = skipped = dropped_empty = merged_tail = 0
    all_days: set[str] = set()
    saved_codes: set[str] = set()
    for i, symbol in enumerate(symbols, 1):
        code = symbol.rsplit(".", 1)[-1]
        try:
            raw = svc._query(
                "SELECT trade_date, open, high, low, close, pre_close, volume, amount "
                "FROM v_bars WHERE instrument_id = ? ORDER BY trade_date DESC LIMIT ?",
                [symbol, int(days)],
            )
        except Exception:  # noqa: BLE001
            skipped += 1
            continue
        if not raw:
            skipped += 1
            continue
        raw.sort(key=lambda r: str(r["trade_date"])[:10])
        closes = [_f(r.get("close")) for r in raw]
        pres = [_f(r.get("pre_close")) for r in raw]
        mult = _qfq_mult(closes, pres)
        bars: list[dict] = []
        for r, m in zip(raw, mult):
            d = str(r["trade_date"])[:10]
            o, h, lo, c = (_f(r.get("open")), _f(r.get("high")), _f(r.get("low")), _f(r.get("close")))
            v, amount = (_f(r.get("volume")), _f(r.get("amount")))
            if None in (o, h, lo, c, v, amount):
                continue
            if v <= 0 or amount <= 0 or c <= 0:
                dropped_empty += 1
                continue
            bars.append({
                "d": d, "o": round(o * m, 3), "h": round(h * m, 3),
                "l": round(lo * m, 3), "c": round(c * m, 3),
                "v": v, "amount": amount,
            })
        if not bars:
            skipped += 1
            continue
        p = kline_dir / f"{code}.jsonl"
        tail: list[dict] = []
        if p.exists():
            try:
                with p.open(encoding="utf-8") as fh:
                    old_rows = [json.loads(line) for line in fh if line.strip()]
                tail = [b for b in old_rows if str(b.get("d") or "") > as_of]
            except (OSError, json.JSONDecodeError):
                tail = []
        merged = {b["d"]: b for b in bars}
        for b in tail:
            if b.get("d") and b["d"] not in merged:
                merged[b["d"]] = b
                merged_tail += 1
        rows = sorted(merged.values(), key=lambda b: b["d"])
        with p.open("w", encoding="utf-8") as fh:
            for r in rows:
                fh.write(json.dumps(r, ensure_ascii=False) + "\n")
        saved_codes.add(code)
        all_days.update(r["d"] for r in rows)
        saved += 1
        if i % 200 == 0:
            print(f"    {i}/{len(symbols)} …已存 {saved} 只（{time.time() - t0:.0f}s）",
                  flush=True)

    stale_files_removed = preserved_tail_files = 0
    if not limit:
        for old in list(kline_dir.glob("*.jsonl")):
            if old.stem in saved_codes:
                continue
            keep = False
            try:
                lines = old.read_text(encoding="utf-8").splitlines()
                last = json.loads(lines[-1]) if lines else {}
                keep = str(last.get("d") or "") > as_of
            except (OSError, json.JSONDecodeError):
                keep = False
            if keep:
                preserved_tail_files += 1
                continue
            try:
                old.unlink()
                stale_files_removed += 1
            except OSError as exc:
                print(f"[tdxview] 清理旧文件失败 {old.name}：{exc}", flush=True)

    with np_.open("w", encoding="utf-8") as fh:
        json.dump(names, fh, ensure_ascii=False)

    all_sorted = sorted(all_days)
    meta = {
        "generated_at": datetime.now().isoformat(timespec="seconds"),
        "source": "tdxview canonical md.bar (qfq prices, raw volume)",
        "source_warehouse": str(tv.warehouse_root()),
        "source_as_of": as_of,
        "stocks_saved": saved, "stocks_skipped": skipped,
        "days_requested": int(days), "canonical_days": len(day_list),
        "trading_days": len(all_sorted),
        "first": all_sorted[0] if all_sorted else "",
        "last": all_sorted[-1] if all_sorted else "",
        "last_complete_date": all_sorted[-1] if all_sorted else "",
        "zero_volume_bars_dropped": dropped_empty,
        "tail_rows_from_previous_dataset": merged_tail,
        "stale_files_removed": stale_files_removed,
        "preserved_tail_files": preserved_tail_files,
        "with_boards": (out / "boards.json").exists(),
        "boards_note": "沿用已有 boards.json（tdxview canonical 未落地 board_member 视图）",
        "elapsed_s": round(time.time() - t0, 1),
    }
    with (out / "meta.json").open("w", encoding="utf-8") as fh:
        json.dump(meta, fh, ensure_ascii=False, indent=2)
    try:
        intraday_store.reset_cache()
    except Exception as exc:  # noqa: BLE001
        print(f"[tdxview] reset_cache 失败：{exc}", flush=True)
    print(f"[tdxview] 落盘 {saved} 只、跳过 {skipped} 只，交易日 {meta['trading_days']} 个"
          f"（{meta['first']} ~ {meta['last']}），尾部沿用 {merged_tail} 行，"
          f"{meta['elapsed_s']}s", flush=True)
    print(f"数据集目录：{out}", flush=True)
    return meta


__all__ = ["_qfq_mult", "build_history_from_tdxview"]
