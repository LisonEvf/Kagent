"""实盘数据探针：用 opentdx（与 MCP local server 同源）核对 2026-11-27 真实盘面。

用途：为 UI v2 的数据契约收集真实字段与量级，输出 docs/real-data-audit.json。
运行：python scripts/probe_mcp_live.py
"""
from __future__ import annotations

import json
import statistics
import time
from datetime import datetime
from pathlib import Path

import opentdx
from opentdx import BOARD_TYPE, MARKET, PERIOD, ADJUST
from kagent.data.gateway import new_tdx_client

OUT = Path(__file__).resolve().parents[1] / "docs" / "real-data-audit.json"
c = new_tdx_client()


def safe(label, fn, default=None):
    t0 = time.time()
    try:
        v = fn()
        print(f"  [ok] {label} ({round(time.time()-t0,2)}s)")
        return v
    except Exception as e:  # noqa: BLE001
        print(f"  [ERR] {label}: {type(e).__name__}: {e}")
        return default


print("== board list (行业/概念/地域) ==")
boards = {}
for name, bt in [("HY", BOARD_TYPE.HY), ("GN", BOARD_TYPE.GN), ("DQ", BOARD_TYPE.DQ)]:
    lst = safe(f"board_list {name}", lambda bt=bt: c.stock_board_list(bt) or [])
    boards[name] = lst
    print(f"     {name}: {len(lst) if lst else 0}")

print("== 全 A 快照 ==")
a_members = safe("board_members CATEGORY.A", lambda: c.stock_board_members(opentdx.CATEGORY.A) or [], [])
print(f"     members: {len(a_members)}")

rows = []
for m in a_members:
    pre = m.get("pre_close") or 0.0
    close = m.get("close") or 0.0
    if not pre or not close:
        continue
    rows.append({
        "code": m.get("code"),
        "name": (m.get("name") or "").strip(),
        "pre_close": pre,
        "open": m.get("open"),
        "high": m.get("high"),
        "low": m.get("low"),
        "close": close,
        "chg": round((close - pre) / pre * 100, 2),
        "amount": m.get("amount") or 0.0,
        "vol": m.get("vol") or 0.0,
        "turnover": m.get("turnover"),
        "main_net": m.get("main_net_amount"),
        "vol_ratio": m.get("vol_ratio"),
    })

chgs = [r["chg"] for r in rows]
amt = sum(r["amount"] for r in rows)
breadth = {
    "n": len(rows),
    "up": sum(1 for x in chgs if x > 0),
    "down": sum(1 for x in chgs if x < 0),
    "flat": sum(1 for x in chgs if x == 0),
    "limit_up": sum(1 for x in chgs if x >= 9.8),
    "limit_down": sum(1 for x in chgs if x <= -9.8),
    "up_gt5": sum(1 for x in chgs if x >= 5),
    "down_lt_m5": sum(1 for x in chgs if x <= -5),
    "median": round(statistics.median(chgs), 2),
    "mean": round(statistics.mean(chgs), 2),
    "amount_yi": round(amt / 1e8, 1),
}
print("     breadth:", breadth)

print("== 指数 ==")
indexes = {}
for mk, code, nm in [
    (MARKET.SH, "000001", "上证指数"),
    (MARKET.SZ, "399001", "深证成指"),
    (MARKET.SZ, "399006", "创业板指"),
    (MARKET.SH, "000688", "科创50"),
    (MARKET.SH, "000016", "上证50"),
    (MARKET.SH, "000852", "中证1000"),
    (MARKET.SH, "000905", "中证500"),
]:
    q = safe(f"quote {nm}", lambda mk=mk, code=code: c.stock_symbol_info(mk, code))
    if q:
        info = q[0] if isinstance(q, list) else q
        pre = info.get("pre_close") or 0.0
        close = info.get("close") or 0.0
        indexes[nm] = {
            "code": code,
            "close": close,
            "chg": round((close - pre) / pre * 100, 2) if pre else None,
            "amount_yi": round((info.get("amount") or 0) / 1e8, 1),
            "vol": info.get("vol"),
        }
        print(f"     {nm} {indexes[nm]}")

print("== 涨幅榜 / 跌幅榜 ==")
top = sorted(rows, key=lambda r: r["chg"], reverse=True)[:25]
bot = sorted(rows, key=lambda r: r["chg"])[:15]
for r in top[:12]:
    print(f"     +{r['chg']:>6}% {r['name']:<8} {r['code']} 额{r['amount']/1e8:>6.1f}亿 换手{r['turnover']}")

print("== 板块排行（行业） ==")
hy = boards.get("HY") or []
hy_sorted = sorted(hy, key=lambda b: b.get("change_pct") or 0, reverse=True)
sector_top = [{"code": b.get("code"), "name": b.get("name"), "chg": b.get("change_pct"),
               "amount": b.get("amount"), "up": b.get("rise_count"), "down": b.get("fall_count")}
              for b in hy_sorted[:12]]
for s in sector_top:
    print(f"     {s['chg']:>6} {s['name']}")

gn = boards.get("GN") or []
gn_sorted = sorted(gn, key=lambda b: b.get("change_pct") or 0, reverse=True)
concept_top = [{"code": b.get("code"), "name": b.get("name"), "chg": b.get("change_pct"),
                "amount": b.get("amount")} for b in gn_sorted[:12]]
print("     概念:", [x["name"] for x in concept_top])

print("== 龙头个股详情（K线/分时/资金/筹码源数据） ==")
focus = []
seen = set()
for r in top:
    if r["code"] in seen:
        continue
    seen.add(r["code"])
    focus.append(r)
    if len(focus) >= 6:
        break

stock_payload = {}
for r in focus:
    code = r["code"]
    mk = MARKET.SH if code.startswith(("6", "9")) else MARKET.SZ
    kl = safe(f"kline {code}", lambda mk=mk, code=code: c.stock_kline(mk, code, PERIOD.DAILY, start=0, count=120, adjust=ADJUST.QFQ) or [])
    tick = safe(f"tick {code}", lambda mk=mk, code=code: c.stock_tick_chart(mk, code) or [])
    flow = safe(f"flow {code}", lambda mk=mk, code=code: c.stock_capital_flow(mk, code))
    boards_of = safe(f"belong {code}", lambda mk=mk, code=code: c.stock_belong_board(mk, code) or [])
    stock_payload[code] = {
        "quote": r,
        "kline": kl,
        "tick_n": len(tick or []),
        "tick_head": (tick or [])[:3],
        "flow": flow,
        "belong": [b.get("name") for b in (boards_of or [])][:6],
    }
    print(f"     {r['name']} {code}: kline={len(kl or [])} tick={len(tick or [])} boards={[b.get('name') for b in (boards_of or [])][:4]}")

print("== 涨停/异动 ==")
unusual = safe("unusual SH", lambda: c.stock_unusual(MARKET.SH) or [])
monitor = safe("market_monitor SH", lambda: c.stock_market_monitor(MARKET.SH, count=10) or [])
print(f"     unusual={len(unusual or [])} monitor={len(monitor or [])}")

payload = {
    "collected_at": datetime.now().isoformat(timespec="seconds"),
    "source": "opentdx 0.2.4 (same origin as MCP local server)",
    "trade_date": "2026-11-27",
    "breadth": breadth,
    "indexes": indexes,
    "top_gainers": top,
    "top_losers": bot,
    "sector_top": sector_top,
    "concept_top": concept_top,
    "stocks": stock_payload,
    "unusual_n": len(unusual or []),
    "monitor_n": len(monitor or []),
    "boards_hy_n": len(hy),
    "boards_gn_n": len(gn),
}
OUT.write_text(json.dumps(payload, ensure_ascii=False, default=str, indent=1), encoding="utf-8")
print(f"\nwritten -> {OUT} ({OUT.stat().st_size/1024:.1f} KB)")
