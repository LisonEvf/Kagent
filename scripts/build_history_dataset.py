"""历史行情数据集抓取（D11-24 / 评析 C1 的真实数据来源）。

## 为什么需要它

回测引擎 `strategy/backtest.py` 早就写好了，但**没有数据可喂**——它能证明
"回测机制是通的"，却证明不了"参数是好的"。本脚本补齐前半段：

    tdxview canonical `md.bar`（默认）  →  本地数据集(JSONL)  →  breadth/因子重建  →  run_backtest(days)
    （`--source opentdx` 仍可用：经 gateway → opentdxd 抓取，无 Python 直连）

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
    python -m scripts.build_history_dataset --source tdxview --days 725
    python -m scripts.build_history_dataset --days 60 --limit 500   # 冒烟测试

2026-12-24：`--source auto`（默认）有 tdxview canonical 仓库时优先用 `md.bar`（qfq 价格、
原始成交量）；仓库未覆盖的尾部日期沿用旧 `data/history` 的日线。canonical 的 `board_member`
视图未落地，`--with-boards` 在 tdxview 模式下沿用已有 `boards.json`，不联网抓板块。

**边界**：只读行情，不下单；`opentdx` 有窗口限流，因此逐只串行 + 退避重试。
"""

from __future__ import annotations

import argparse
import json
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
    # 开盘前抓当日 K 线会得到 v=0, amount=0 的占位 bar（2026-12-15 08:50 那次
    # 抓到 5,582/5,585 只全市场都是这种）。空 bar 没有成交、不是有效交易日，
    # 不进数据集；读侧 ``history_dataset.load`` 也会再兜底。
    if row["v"] <= 0 or row["amount"] <= 0:
        return None
    if not day or row["c"] <= 0 or row["l"] <= 0 or row["h"] < row["l"]:
        return None
    return row


def _build_from_tdxview(args) -> None:
    """从 canonical 重建数据集（纯 Python 实现；2026-12-24 替换 pandas 版）。"""
    from kagent.data.tdxview_history import build_history_from_tdxview

    build_history_from_tdxview(args.out, int(args.days), int(args.limit or 0))


def main() -> None:
    ap = argparse.ArgumentParser(description="抓取全 A 历史日 K，构建回测数据集")
    ap.add_argument("--days", type=int, default=120, help="每只股票的日 K 根数（默认 120）")
    ap.add_argument("--limit", type=int, default=0, help="只抓前 N 只（0=全部，冒烟测试用）")
    ap.add_argument("--with-boards", action="store_true", help="同时抓板块归属（regime 集中度因子用）")
    ap.add_argument("--out", default=str(OUT_DIR), help="输出目录")
    ap.add_argument("--sleep", type=float, default=0.0, help="每只之间的额外休眠（秒）")
    ap.add_argument(
        "--source", choices=("auto", "tdxview", "opentdx"), default="auto",
        help="auto=有 tdxview canonical 仓库就用它（默认），否则回退 opentdx",
    )
    args = ap.parse_args()

    # 2026-12-24：日线主来源切到迁入的 tdxview canonical 仓库（DuckDB 只读，不联网）。
    # 目前 auto 会优先 tdxview；显式 --source opentdx 仍可用（离线/对照用）。
    source = args.source
    if source == "auto":
        try:
            from kagent.data import catalog as catalog

            source = "tdxview" if catalog.available() else "opentdx"
        except Exception:  # noqa: BLE001 - 仓库缺失时照旧走 opentdx
            source = "opentdx"
    if source == "tdxview":
        _build_from_tdxview(args)
        return

    try:
        import opentdx
        from opentdx import ADJUST, CATEGORY, PERIOD, MARKET
    except Exception as exc:  # pragma: no cover - 依赖缺失时给出明确指引
        raise SystemExit(f"需要 opentdx（pip install -e .）：{exc}")

    from kagent.data.calendar import is_trading_day
    from kagent.data.gateway import new_tdx_client

    out_dir = Path(args.out)
    kline_dir = out_dir / "kline"
    kline_dir.mkdir(parents=True, exist_ok=True)

    client = new_tdx_client()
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

    saved, skipped, all_days, dropped_empty = 0, 0, set(), 0
    saved_codes: set[str] = set()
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
            try:
                if float(k.get("vol") or 0) <= 0 or float(k.get("amount") or 0) <= 0:
                    dropped_empty += 1
                    continue
            except (TypeError, ValueError):
                pass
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
        saved_codes.add(code)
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

    # 全量重跑时清理上一轮遗留、这一轮已不在册/取不到数据的旧文件；
    # --limit 是冒烟/局部模式，不能据此删其它票的历史。
    stale_files_removed = 0
    if not args.limit:
        for old in kline_dir.glob("*.jsonl"):
            if old.stem not in saved_codes:
                try:
                    old.unlink()
                    stale_files_removed += 1
                except OSError:
                    pass
        if stale_files_removed:
            print(f"    清理旧文件 {stale_files_removed} 个（不在本轮保存集）", flush=True)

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
        "last_complete_date": days[-1] if days else "",
        "zero_volume_bars_dropped": dropped_empty,
        "stale_files_removed": stale_files_removed,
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
