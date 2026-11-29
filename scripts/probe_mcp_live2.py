"""实盘数据探针 2：指数趋势 / 板块字段 / 主板科技龙头明细。

输出 docs/real-data-audit2.json，供 UI v2 判断卡（when/why/how）取真实数值。
"""
from __future__ import annotations

import json
import statistics
from datetime import datetime, date
from pathlib import Path

import opentdx
from opentdx import BOARD_TYPE, MARKET, PERIOD, ADJUST
from opentdx.tdxClient import TdxClient

OUT = Path(__file__).resolve().parents[1] / "docs" / "real-data-audit2.json"
c = TdxClient()

print("== GN board 字段样例 ==")
gn = c.stock_board_list(BOARD_TYPE.GN) or []
print("n=", len(gn))
if gn:
    print("keys:", sorted(gn[0].keys()))
    print("sample:", json.dumps(gn[0], ensure_ascii=False, default=str)[:600])

print("== 指数 40 日 K 线（含成交额） ==")
idx = {}
for mk, code, name in [
    (MARKET.SH, "000001", "上证指数"),
    (MARKET.SZ, "399006", "创业板指"),
    (MARKET.SH, "000688", "科创50"),
    (MARKET.SH, "000852", "中证1000"),
    (MARKET.SH, "000016", "上证50"),
]:
    kl = c.stock_kline(mk, code, PERIOD.DAILY, start=0, count=40, adjust=ADJUST.NONE) or []
    idx[name] = [
        {"d": str(k["datetime"])[:10], "o": k["open"], "h": k["high"], "l": k["low"],
         "c": k["close"], "v": k["vol"], "amt": k["amount"]}
        for k in kl
    ]
    tail = idx[name][-6:]
    print(f"  {name}: {len(kl)} bars, last={tail[-1]['d']} close={tail[-1]['c']:.2f} amt={tail[-1]['amt']/1e8:.0f}亿")
    for t in tail:
        print(f"     {t['d']} c={t['c']:.2f} amt={t['amt']/1e8:.0f}亿")

print("== 主板科技龙头明细 ==")
codes = [("SZ", "301236", "软通动力"), ("SZ", "300925", "法本信息"), ("SZ", "300377", "赢时胜"),
         ("SZ", "300663", "科蓝软件"), ("SH", "688172", "燕东微"), ("SZ", "301660", "粤芯半导"),
         ("SH", "688981", "中芯国际"), ("SZ", "300750", "宁德时代")]
stocks = {}
for mkname, code, name in codes:
    mk = MARKET.SH if mkname == "SH" else MARKET.SZ
    try:
        info = c.stock_symbol_info(mk, code)
        info = info[0] if isinstance(info, list) else info
    except Exception as e:
        print(f"  [ERR] info {code} {e}")
        info = {}
    try:
        kl = c.stock_kline(mk, code, PERIOD.DAILY, start=0, count=250, adjust=ADJUST.QFQ) or []
    except Exception as e:
        print(f"  [ERR] kline {code} {e}")
        kl = []
    try:
        tick = c.stock_tick_chart(mk, code) or []
    except Exception as e:
        print(f"  [ERR] tick {code} {e}")
        tick = []
    try:
        flow = c.stock_capital_flow(mk, code)
    except Exception as e:
        print(f"  [ERR] flow {code} {e}")
        flow = None
    try:
        bl = c.stock_belong_board(mk, code) or []
    except Exception as e:
        print(f"  [ERR] belong {code} {e}")
        bl = []
    pre = (info or {}).get("pre_close") or 0
    close = (info or {}).get("close") or 0
    stocks[code] = {
        "name": name,
        "market": mkname,
        "info": info,
        "chg": round((close - pre) / pre * 100, 2) if pre else None,
        "kline": [{"d": str(k["datetime"])[:10], "o": k["open"], "h": k["high"], "l": k["low"],
                   "c": k["close"], "v": k["vol"], "amt": k["amount"],
                   "turnover": k.get("turnover")} for k in kl],
        "tick": [{"t": str(t.get("datetime") or t.get("time")), "p": t.get("price"),
                  "avg": t.get("avg_price"), "v": t.get("vol"), "amt": t.get("amount")} for t in tick],
        "flow": flow,
        "belong": [b.get("name") for b in bl][:8],
    }
    print(f"  {name}({code}) chg={stocks[code]['chg']} kline={len(kl)} tick={len(tick)} boards={stocks[code]['belong']}")
    if tick:
        print("     tick keys:", sorted(tick[0].keys()))

print("== 市场异动字段 ==")
try:
    un = c.stock_unusual(MARKET.SH) or []
    print("unusual keys:", sorted(un[0].keys()) if un else None)
    print("sample:", json.dumps(un[0], ensure_ascii=False, default=str)[:400] if un else None)
except Exception as e:
    print("unusual ERR", e)

payload = {
    "collected_at": datetime.now().isoformat(timespec="seconds"),
    "trade_date": "2026-11-27",
    "indexes": idx,
    "stocks": stocks,
    "gn_sample": gn[0] if gn else None,
    "gn_head": [{"code": b.get("code"), "name": b.get("name")} for b in gn[:20]],
}
OUT.write_text(json.dumps(payload, ensure_ascii=False, default=str, indent=1), encoding="utf-8")
print(f"\nwritten -> {OUT} ({OUT.stat().st_size/1024:.1f} KB)")
