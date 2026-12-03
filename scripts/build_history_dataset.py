"""历史行情数据集抓取（D11-24 / 评析 C1 的真实数据来源）。

## 为什么需要它

回测引擎 `strategy/backtest.py` 早就写好了，但**没有数据可喂**——它能证明
"回测机制是通的"，却证明不了"参数是好的"。本脚本补齐前半段：

    opentdx 全 A 日 K  →  本地数据集(JSONL)  →  breadth/因子重建  →  run_backtest(days)

## 抓什么

1. **全 A 日 K**：`stock_board_members(CATEGORY.A)` 拿到当日在册的 5500+ 只，
   逐只拉 `count` 根前复权日线；
2. **交易日历对齐**：用 `kagent.data.calendar` 剔除周末与法定休市
   （数据源自己也会给日期，这里做二次校验）；
3. **板块归属**（可选 `--with-boards`）：逐只 `stock_belong_board`，用于 regime 的
   `concentration` 因子；不做也能跑，只是该因子标"取不到"。

## 落盘格式

    data/history/kline/<code>.jsonl     每行一根：{"d","o","h","l","c","v","amount"}
    data/history/meta.json              {generated_at, days, stocks, first, last, ...}

**只存 OHLCV**，不存派生指标——breadth / 涨停数 / 连板高度全部由
`kagent.strategy.history_dataset` 从原始日 K 重建，保证与实盘口径同源。

## 用法

    python -m scripts.build_history_dataset --days 120
    python -m scripts.build_history_dataset --days 250 --with-boards
    python -m scripts.build_history_dataset --days 60 --limit 500   # 冒烟测试

**边界**：只读行情，不下单；`opentdx` 有窗口限流，因此逐只串行 + 退避重试。
"""

from __future__ import annotations

import argparse
import json
import os
import sys
import time
from datetime import datetime
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

OUT_DIR = ROOT / "data" / "history"
KLINE_DIR = OUT_DIR / "kline"


def _digits(code: str) -> str:
    """统一成 6 位代码（数据源可能带 SH/SZ 前缀）。"""
    s = str(code).strip().upper()
    for p in ("SH", "SZ", "BJ"):
        if s.startswith(p):
            return s[2:]
    return s


def _market_of(code: str, market_enum) -> object:
    """按代码前缀判市场（与 kagent.data.adapter 口径一致）。"""
    c = _digits(code)
    if c.startswith(("60", "68", "90")):
        return market_enum.SH
    if c.startswith(("4", "8", "92")):
        return market_enum.BJ
    return market_enum.SZ


def _retry(fn, *, tries: int = 3, base_delay: float = 0.25, validate=None):
    """带校验的退避重试（opentdx 有窗口限流，首次请求也可能返回 None）。"""
    last = None
    for i in range(tries):
        try:
            last = fn()
        except Exception:  # noqa: BLE001 - 单只失败不影响整轮
            last = None
        if validate is None:
            if last:
                return last
        elif validate(last):
            return last
        time.sleep(base_delay * (i + 1))
    return last


def _bar(dt, o, h, lo, c, v, amount) -> dict | None:
    """一根日 K → 精简 dict；字段缺失/非法返回 None（不猜）。"""
    try:
        day = str(dt)[:10]
        row = {"d": day, "o": round(float(o), 3), "h": round(float(h), 3),
               "l": round(float(lo), 3), "c": round(float(c), 3),
               "v": float(v), "amount": float(amount)}
    except (TypeError, ValueError):
        return None
    if not day or row["c"] <= 0 or row["l"] <= 0 or row["h"] < row["l"]:
        return None
    return row


def main() -> None:
    ap = argparse.ArgumentParser(description="抓取全 A 历史日 K，构建回测数据集")
    ap.add_argument("--days", type=int, default=120, help="每只股票的日 K 根数（默认 120）")
    ap.add_argument("--limit", type=int, default=0, help="只抓前 N 只（0=全部，冒烟测试用）")
    ap.add_argument("--with-boards", action="store_true", help="同时抓板块归属（regime 集中度因子用）")
    ap.add_argument("--out", default=str(OUT_DIR), help="输出目录")
    ap.add_argument("--sleep", type=float, default=0.0, help="每只之间的额外休眠（秒）")
    args = ap.parse_args()

    try:
        import opentdx
        from opentdx import ADJUST, CATEGORY, PERIOD, MARKET, TdxClient
    except Exception as exc:  # pragma: no cover - 依赖缺失时给出明确指引
        raise SystemExit(f"需要 opentdx（pip install -e .）：{exc}")

    from kagent.data.calendar import is_trading_day

    out_dir = Path(args.out)
    kline_dir = out_dir / "kline"
    kline_dir.mkdir(parents=True, exist_ok=True)

    client = TdxClient()
    # 首连握手：opentdx 新建连接后第一次请求可能被丢
    try:
        client.stock_symbol_info(MARKET.SH, "000001")
    except Exception:  # noqa: BLE001
        pass

    t0 = time.time()
    members = _retry(lambda: client.stock_board_members(CATEGORY.A),
                     validate=lambda r: bool(r) and len(r) > 1000) or []
    if len(members) < 1000:
        raise SystemExit(f"全 A 快照为空（{len(members)} 行），行情源不可用")
    if args.limit:
        members = members[: args.limit]
    print(f"[1/3] 全 A 成员 {len(members)} 只（{time.time() - t0:.1f}s）", flush=True)

    saved, skipped, all_days = 0, 0, set()
    boards_map: dict[str, list[dict]] = {}
    names: dict[str, str] = {}
    for i, m in enumerate(members, 1):
        code = _digits(m.get("code") or "")
        if not code:
            skipped += 1
            continue
        name = str(m.get("name") or "")
        if name:
            names[code] = name
        market = _market_of(code, MARKET)
        kl = _retry(
            lambda: client.stock_kline(market, code, PERIOD.DAILY, start=0,
                                       count=args.days, adjust=ADJUST.QFQ),
            validate=lambda r: bool(r))
        rows = []
        for k in kl or []:
            dt = k.get("datetime") or k.get("date")
            bar = _bar(dt, k.get("open"), k.get("high"), k.get("low"),
                       k.get("close"), k.get("vol"), k.get("amount"))
            if bar is None or not is_trading_day(bar["d"]):
                continue
            rows.append(bar)
        if not rows:
            skipped += 1
            continue
        rows.sort(key=lambda r: r["d"])
        with (kline_dir / f"{code}.jsonl").open("w", encoding="utf-8") as fh:
            for r in rows:
                fh.write(json.dumps(r, ensure_ascii=False) + "\n")
        all_days.update(r["d"] for r in rows)
        saved += 1

        if args.with_boards:
            bl = _retry(lambda: client.stock_belong_board(market, code))
            if bl:
                boards_map[code] = [
                    {"board_symbol": str(b.get("board_symbol") or ""),
                     "board_name": str(b.get("board_symbol_name") or "")}
                    for b in bl
                ]

        if i % 200 == 0:
            print(f"    {i}/{len(members)} …已存 {saved} 只（{time.time() - t0:.0f}s）",
                  flush=True)
        if args.sleep:
            time.sleep(args.sleep)

    print(f"[2/3] 日 K 落盘 {saved} 只、跳过 {skipped} 只", flush=True)

    if boards_map:
        with (out_dir / "boards.json").open("w", encoding="utf-8") as fh:
            json.dump(boards_map, fh, ensure_ascii=False)

    # 股票名称：重建涨停池与 ST 判定都要用（ST 的涨停幅是 5%，没名字就判错）
    with (out_dir / "names.json").open("w", encoding="utf-8") as fh:
        json.dump(names, fh, ensure_ascii=False)

    days = sorted(all_days)
    meta = {
        "generated_at": datetime.now().isoformat(timespec="seconds"),
        "source": f"opentdx {getattr(opentdx, '__version__', '0.2.4')}",
        "stocks_saved": saved,
        "stocks_skipped": skipped,
        "days_requested": args.days,
        "trading_days": len(days),
        "first": days[0] if days else "",
        "last": days[-1] if days else "",
        "with_boards": bool(boards_map),
        "elapsed_s": round(time.time() - t0, 1),
    }
    with (out_dir / "meta.json").open("w", encoding="utf-8") as fh:
        json.dump(meta, fh, ensure_ascii=False, indent=2)
    print(f"[3/3] 交易日 {meta['trading_days']} 个（{meta['first']} ~ {meta['last']}），"
          f"总耗时 {meta['elapsed_s']}s", flush=True)
    print(f"数据集目录：{out_dir}", flush=True)


if __name__ == "__main__":
    main()