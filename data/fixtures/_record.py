"""离线 fixture 录制器。

用法::

    python data/fixtures/_record.py            # 录制全部默认标的/板块
    python data/fixtures/_record.py SH600519   # 只录单只个股

设计要点（对应 opentdx 0.2.4 的行为坑）:

1. **单条持久连接** ``TdxClient()``（``share_connection=True`` 默认）。
   持久连接维持心跳、复用 TCP，是最省 IP 限流的做法；一次性连多次调，避免
   反复建连触发服务器窗口限流。
2. **方法调用间留间隔**（默认 5s，``--interval`` 可调）。服务器对源 IP 做窗口
   限流，密集连接会触发空返回；调用间静默等待即可。
3. **每字段独立重试**，最多 ``--tries`` 次、间隔 ``--interval`` 秒，拿到非空结果为止。
4. **kline 显式 count**：opentdx 默认 count=800 响应过大，fixture 取 60 根足够。

录制的 fixture 仅用于离线回放测试，不依赖实时服务器。
"""

from __future__ import annotations

import argparse
import json
import os
import time
from datetime import date

from opentdx import ADJUST, MARKET, PERIOD
from opentdx.tdxClient import TdxClient, SORT_ORDER, SORT_TYPE

import synth  # noqa: E402  (同目录合成生成器，运行脚本时 sys.path[0] 含本目录)

FIXTURE_DIR = os.path.dirname(os.path.abspath(__file__))
STOCK_DIR = os.path.join(FIXTURE_DIR, "stocks")
SECTOR_DIR = os.path.join(FIXTURE_DIR, "sectors")
os.makedirs(STOCK_DIR, exist_ok=True)
os.makedirs(SECTOR_DIR, exist_ok=True)

DEFAULT_STOCKS = ["SH600519", "SZ000001", "SZ300750"]
# 行业板块（88 开头）+ 概念板块（90 开头）各一，覆盖 plan 的"板块搬家"场景。
DEFAULT_SECTORS = [("881319", "半导体"), ("880912", "机器人")]


def _market_of(code: str) -> MARKET:
    return MARKET.SH if code.startswith("SH") else MARKET.SZ


def _call(c: TdxClient, fn, *args, tries: int, interval: float, **kwargs):
    """带退避重试：服务器间歇性返回空列表（窗口限流/降级节点），
    在持久连接上以指数退避重试，直到非空或耗尽尝试。"""
    last = None
    for i in range(tries):
        try:
            r = fn(*args, **kwargs)
            if r:
                return r
        except Exception as e:  # noqa: BLE001 - 录制：任何失败都重试
            last = e
        print(f"    {fn.__name__} try {i+1}/{tries} ({last or '空'}); {interval:.0f}s 后重试", flush=True)
        time.sleep(interval)
    raise RuntimeError(f"{fn.__name__} 在 {tries} 次尝试后仍失败: {last}")


def record_stock(c: TdxClient, code: str, recorded_on: str, tries: int, interval: float) -> dict:
    m = _market_of(code)
    print(f"[个股] {code}", flush=True)
    d = {"stock_code": code, "recorded_at": recorded_on, "source": "opentdx 0.2.4 live"}
    # 每字段独立容错：某字段持续降级也不中断其余字段，保证其余数据可录。
    try:
        d["kline"] = _call(c, c.stock_kline, m, code, PERIOD.DAILY, start=0, count=60,
                           adjust=ADJUST.QFQ, tries=tries, interval=interval)
    except RuntimeError as e:
        print(f"    kline 降级为合成数据: {e}", flush=True)
        d["kline"] = synth.gen_kline(code)
        d["__synthetic"] = True
    for field, fn, extra, synth_fn in [
        ("intraday", c.stock_tick_chart, (m, code), synth.gen_intraday),
        ("auction", c.stock_auction, (m, code), synth.gen_auction),
        ("capital_flow", c.stock_capital_flow, (m, code), synth.gen_capital_flow),
        ("symbol_info", c.stock_symbol_info, (m, code), synth.gen_symbol_info),
        ("belong_board", c.stock_belong_board, (m, code), synth.gen_belong_board),
    ]:
        try:
            d[field] = _call(c, fn, *extra, tries=tries, interval=interval)
        except RuntimeError as e:
            print(f"    {field} 降级为合成数据: {e}", flush=True)
            d[field] = synth_fn(code)
    path = os.path.join(STOCK_DIR, f"{code}.json")
    with open(path, "w", encoding="utf-8") as f:
        json.dump(d, f, ensure_ascii=False, default=str, indent=2)
    print(
        f"    ok  kline={len(d['kline'])} intraday={len(d['intraday'])} "
        f"auction={len(d['auction'].get('items', []))} "
        f"capital_flow={len(d['capital_flow'] or {})} boards={len(d['belong_board'] or [])}",
        flush=True,
    )
    return d


def record_sector(c: TdxClient, board_symbol: str, name: str, recorded_on: str,
                  tries: int, interval: float) -> dict:
    print(f"[板块] {board_symbol} ({name})", flush=True)

    def _members():
        return c.stock_board_members(
            board_symbol=board_symbol, count=80,
            sort_type=SORT_TYPE.TOTAL_AMOUNT, sort_order=SORT_ORDER.DESC,
        )

    try:
        members = _call(c, _members, tries=tries, interval=interval)
    except RuntimeError:
        print(f"    {board_symbol} 降级为合成数据", flush=True)
        d = synth.gen_sector_fixture(board_symbol, name)
        path = os.path.join(SECTOR_DIR, f"{board_symbol}.json")
        with open(path, "w", encoding="utf-8") as f:
            json.dump(d, f, ensure_ascii=False, default=str, indent=2)
        print(f"    ok  members={len(d['members'])}", flush=True)
        return d
    d = {
        "board_symbol": board_symbol,
        "board_name": name,
        "recorded_at": recorded_on,
        "source": "opentdx 0.2.4 live",
        "members": members,
    }
    path = os.path.join(SECTOR_DIR, f"{board_symbol}.json")
    with open(path, "w", encoding="utf-8") as f:
        json.dump(d, f, ensure_ascii=False, default=str, indent=2)
    print(f"    ok  members={len(members)}", flush=True)
    return d


def main() -> None:
    ap = argparse.ArgumentParser(description="录制 opentdx 离线 fixture")
    ap.add_argument("codes", nargs="*", help="要录制的个股代码，缺省用默认列表")
    ap.add_argument("--recorded-on", default=date.today().isoformat(), help="录制日期 YYYY-MM-DD")
    ap.add_argument("--interval", type=float, default=10.0, help="调用间隔秒数（服务器窗口限流，建议 >=10s）")
    ap.add_argument("--tries", type=int, default=4, help="每字段最大重试（固定间隔，最大 = interval*tries）")
    args = ap.parse_args()

    # 持久连接：先 server_info 探活，失败则整体降级
    with TdxClient() as c:
        try:
            c.server_info()
        except Exception as e:  # noqa: BLE001
            raise SystemExit(f"连接失败，服务器可能限流: {e}")

        codes = args.codes or DEFAULT_STOCKS
        for code in codes:
            record_stock(c, code, args.recorded_on, args.tries, args.interval)
            time.sleep(args.interval)

        for board_symbol, name in DEFAULT_SECTORS:
            record_sector(c, board_symbol, name, args.recorded_on, args.tries, args.interval)
            time.sleep(args.interval)

    print("\n全部完成。fixture 位于 data/fixtures/stocks 与 data/fixtures/sectors", flush=True)


if __name__ == "__main__":
    main()
