"""W2 复核：在真实历史数据上逐日对照 live 因子函数与 history_dataset。

用法（会加载完整 data/history，约几十秒）::

    python -X utf8 -m scripts.check_regime_parity

说明：persistence 只有在 ``data/history/board_kline.json``（官方概念指数日 K）
存在时才算同源通过；否则历史侧是等权成员代理，脚本退出1，不冒充 parity。
"""

from __future__ import annotations

import argparse
import json
from pathlib import Path

from kagent.live import regime_factors as rf
from kagent.strategy import history_dataset as hd


def _rows_for(ds: hd.Dataset, date: str, limit_codes: set[str]) -> list[dict]:
    rows: list[dict] = []
    for code in ds.klines:
        bar = ds.bar_on(code, date)
        prev = ds.prev_bar(code, date)
        if not bar or not prev or prev.get("c", 0) <= 0:
            continue
        rows.append({
            "code": code, "name": ds.names.get(code, ""),
            "chg": (float(bar["c"]) / float(prev["c"]) - 1) * 100,
            "amount": float(bar.get("amount") or 0),
            "is_limit_up": code in limit_codes,
        })
    return rows


class _PointInTimeClient:
    def __init__(self, ds: hd.Dataset, date: str):
        self.ds = ds
        self.date = date

    def stock_kline(self, market, code, period, start=0, count=10):
        bars = [b for b in (self.ds.klines.get(code) or []) if b["d"] <= self.date]
        return [{"close": b["c"], "date": b["d"]} for b in bars[-count:]]


class _OfficialBoardClient:
    """用 board_kline.json 里的**原始收盘**喂 live 函数，而不是用已四舍五入的收益倒推。"""

    def __init__(self, ds: hd.Dataset):
        path = Path(ds.source_dir) / "board_kline.json"
        doc = json.loads(path.read_text(encoding="utf-8"))
        boards = doc.get("boards") if isinstance(doc, dict) else doc
        self.by_sym = {
            str(sym): [{"date": d, "close": c} for d, c in (v.get("bars") or [])]
            for sym, v in boards.items()
        }

    def stock_kline(self, market, code, period, start=0, count=10):
        return self.by_sym.get(code, [])


def run(start: str = "2026-12-11", end: str = "2026-12-15") -> dict:
    ds = hd.load()
    days = hd.build_days(ds, start=start, end=end) if (start or end) else hd.build_days(ds)
    series = hd.board_series(ds)
    source = "official_board_index" if hd.official_board_series(ds) else "equal_weight_proxy"
    names = hd.board_names(ds)
    board_client = _OfficialBoardClient(ds) if source == "official_board_index" else None
    out = []
    for day in days:
        date = day["date"]
        lu = {x["code"] for x in day["limit_up_pool"]}
        rows = _rows_for(ds, date, lu)
        client = _PointInTimeClient(ds, date)
        live_streak = rf.max_streak(rows, client)
        live_dom = rf.dominance({"_rows": rows}, rows)

        # 用同一份 board_series 合成 live 的 concepts/client，验证 persistence 算法。
        latest = []
        for sym, points in series.items():
            m = dict(points)
            if date in m:
                latest.append({"code": sym, "name": names.get(sym, sym), "chg": m[date]})
        latest.sort(key=lambda x: (-x["chg"], x["code"]))
        live_persist = (rf.concept_persistence(
            {"as_of": date, "_concepts_all": latest[:40]}, board_client,
        ) if board_client is not None else None)
        out.append({
            "date": date,
            "streak_history": day["streak_max"], "streak_live": live_streak,
            "dominance_history": day["dominance"], "dominance_live": live_dom,
            "persist_history": day["persist_ratio"], "persist_live_same_series": live_persist,
            "streak_ok": live_streak == day["streak_max"],
            "dominance_ok": live_dom == day["dominance"],
            "persist_same_series_ok": live_persist == day["persist_ratio"],
        })
    all_equal = all(x["streak_ok"] and x["dominance_ok"]
                    and x["persist_same_series_ok"] for x in out)
    return {
        "start": start, "end": end, "days": out,
        "persistence_source": source,
        "all_equal": all_equal and source == "official_board_index",
        "persistence_source_caveat": (
            "" if source == "official_board_index" else
            "缺 data/history/board_kline.json：历史侧仍为成分股等权代理，"
            "不是官方板块指数，不可宣称同源 parity。"
        ),
    }


if __name__ == "__main__":
    ap = argparse.ArgumentParser()
    ap.add_argument("--all", action="store_true", help="对照全部 325 个有数据的历史交易日")
    ap.add_argument("--start", default="2026-12-11")
    ap.add_argument("--end", default="2026-12-15")
    args = ap.parse_args()
    result = run("" if args.all else args.start, "" if args.all else args.end)
    print(json.dumps(result, ensure_ascii=False, indent=2))
    raise SystemExit(0 if result["all_equal"] else 1)
