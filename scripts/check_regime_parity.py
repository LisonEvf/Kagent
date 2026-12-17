"""W2 复核：在真实历史数据上逐日对照 live 因子函数与 history_dataset。

用法（会加载完整 data/history，约几十秒）::

    python -X utf8 -m scripts.check_regime_parity

说明：persistence 的对照是**同一份板块合成序列**喂给 live 函数，用来验证
时间方向/窗口/抽样完全一致；当前历史数据里没有官方板块指数日 K，历史侧仍是
成分股等权代理，这一上游数据源差异不能用这个脚本证明。
"""

from __future__ import annotations

import json

from kagent.live import regime_factors as rf
from kagent.strategy import history_dataset as hd


def _rows_for(ds: hd.Dataset, date: str, limit_codes: set[str]) -> list[dict]:
    rows: list[dict] = []
    for code in ds.klines:
        per = (ds.index().get(code) or {}).get(date)
        bar = ds.bar_on(code, date)
        if per is None or not bar:
            continue
        rows.append({
            "code": code, "name": ds.names.get(code, ""), "chg": float(per[0]),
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


class _SeriesClient:
    def __init__(self, series: dict[str, list[tuple[str, float]]]):
        self.by_sym = {}
        for sym, points in series.items():
            closes = [100.0]
            for _d, chg in points:
                closes.append(closes[-1] * (1 + chg / 100))
            self.by_sym[sym] = [
                {"date": d, "close": closes[i + 1]} for i, (d, _chg) in enumerate(points)
            ]

    def stock_kline(self, market, code, period, start=0, count=10):
        return self.by_sym.get(code, [])


def run(start: str = "2026-12-11", end: str = "2026-12-15") -> dict:
    ds = hd.load()
    days = hd.build_days(ds, start=start, end=end)
    series = hd.board_series(ds)
    names = hd.board_names(ds)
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
        latest.sort(key=lambda x: -x["chg"])
        live_persist = rf.concept_persistence(
            {"as_of": date, "_concepts_all": latest[:40]},
            _SeriesClient({x["code"]: series[x["code"]] for x in latest[:40]}),
        )
        out.append({
            "date": date,
            "streak_history": day["streak_max"], "streak_live": live_streak,
            "dominance_history": day["dominance"], "dominance_live": live_dom,
            "persist_history": day["persist_ratio"], "persist_live_same_series": live_persist,
            "streak_ok": live_streak == day["streak_max"],
            "dominance_ok": live_dom == day["dominance"],
            "persist_same_series_ok": live_persist == day["persist_ratio"],
        })
    return {
        "start": start, "end": end, "days": out,
        "all_equal": all(x["streak_ok"] and x["dominance_ok"]
                         and x["persist_same_series_ok"] for x in out),
        "persistence_source_caveat": (
            "历史侧为成分股等权代理；live 为官方板块指数日 K。此脚本仅证明同一序列下算法一致，"
            "不能证明两边的板块涨跌幅数据同源。"
        ),
    }


if __name__ == "__main__":
    result = run()
    print(json.dumps(result, ensure_ascii=False, indent=2))
    raise SystemExit(0 if result["all_equal"] else 1)
