"""W2：实盘 regime 因子与历史数据集必须改用同一把尺。"""

from __future__ import annotations

import json

from kagent.live import regime_factors as rf
from kagent.strategy import history_dataset as hd
from kagent.strategy import regime_measure as rm
from kagent.strategy import regime


DATES = [f"2026-12-{d:02d}" for d in range(9, 18)]


def _kl(closes: list[float], dates: list[str] | None = None) -> list[dict]:
    ds = dates or DATES[-len(closes):]
    return [{"d": d, "datetime": d, "close": c, "amount": 0.0}
            for d, c in zip(ds, closes)]


class _Client:
    def __init__(self, kl_by_code: dict[str, list[dict]]):
        self.kl_by_code = kl_by_code

    def stock_kline(self, market, code, period, start=0, count=10):
        return self.kl_by_code.get(code, [])


def test_streak_units_match_between_live_and_history():
    """五连板：live 与 history_dataset 都必须返回 5，而不是 4。"""
    board5 = [10.0, 11.0, 12.1, 13.31, 14.64, 16.11]
    bars = _kl(board5)
    ds = hd.Dataset(klines={"600003": [{"d": b["d"], "c": b["close"]} for b in bars]},
                    names={"600003": "小票五板"})
    rows = [{"code": "600003", "name": "小票五板", "is_limit_up": True, "amount": 1.0}]
    client = _Client({"600003": bars})

    assert rf.max_streak(rows, client) == 5
    assert hd.streak_max(ds, DATES[-1], ["600003"]) == 5
    assert rf.max_streak(rows, client) == hd.streak_max(ds, DATES[-1], ["600003"])


def test_no_limit_up_is_zero_not_missing():
    """「今天没有涨停」是可观测的 0；不能与「取数全失败」的 None 混为一谈。"""
    ds = hd.Dataset(klines={})
    assert rf.max_streak([], _Client({})) == 0
    assert hd.streak_max(ds, DATES[-1], []) == 0


def test_dominance_uses_same_candidate_pool_in_live_and_history():
    """同一批行情：live 与 history_dataset 的 dominance 必须逐位一致。"""
    dates = DATES[-2:]
    klines: dict[str, list[dict]] = {}
    rows: list[dict] = []
    for i in range(60):
        code = f"60{i:04d}"
        chg = round(-2.0 + i * 0.2, 2)   # 10 名以外也有不同涨幅
        prev = 10.0
        cur = round(prev * (1 + chg / 100), 4)
        amount = 1e8 * (1 + (59 - i) * 0.08)
        klines[code] = [
            {"d": dates[0], "c": prev, "amount": amount},
            {"d": dates[1], "c": cur, "amount": amount},
        ]
        rows.append({"code": code, "chg": chg, "amount": amount,
                     "is_limit_up": i < 5})
    ds = hd.Dataset(klines=klines, names={r["code"]: r["code"] for r in rows})
    pool = [{"code": r["code"]} for r in rows if r["is_limit_up"]]

    live = rf.dominance({"as_of": dates[1], "_rows": rows}, rows)
    hist = hd.dominance(ds, pool, dates[1])
    pure = rm.dominance_from_rows(rows)
    assert live == hist == pure


def test_dominance_same_snapshot_scale_not_all_a_amount():
    """6 个候选、top3 占去大部分成交额：0.75 不能因为除以全 A 变成 0.000x。"""
    rows = [
        {"code": "600001", "chg": 10.0, "amount": 40e8, "is_limit_up": True},
        {"code": "600002", "chg": 9.0, "amount": 30e8, "is_limit_up": True},
        {"code": "600003", "chg": 8.0, "amount": 20e8, "is_limit_up": True},
        {"code": "600004", "chg": 7.0, "amount": 5e8, "is_limit_up": False},
        {"code": "600005", "chg": 6.0, "amount": 4e8, "is_limit_up": False},
        {"code": "600006", "chg": 5.0, "amount": 1e8, "is_limit_up": False},
    ]
    assert rf.dominance({"_rows": rows}, rows) == 0.9


def test_board_series_prefers_official_concept_index_history(tmp_path):
    """有 board_kline.json 时，persistence 用官方概念指数，不再用等权成员代理。"""
    (tmp_path / "board_kline.json").write_text(json.dumps({
        "source": "opentdx BOARD_TYPE.GN", "boards": {
            "880001": {"name": "甲", "bars": [["2026-12-10", 100.0],
                                               ["2026-12-11", 110.0]]},
            "880002": {"name": "乙", "bars": [["2026-12-10", 100.0],
                                               ["2026-12-11", 102.0]]},
        }}, ensure_ascii=False), encoding="utf-8")
    ds = hd.Dataset(klines={}, source_dir=str(tmp_path))
    assert hd.official_board_series(ds) == {
        "880001": [("2026-12-11", 10.0)],
        "880002": [("2026-12-11", 2.0)],
    }
    assert hd.board_series(ds) == hd.official_board_series(ds)


def test_board_series_falls_back_when_official_history_is_absent(tmp_path):
    ds = hd.Dataset(klines={}, source_dir=str(tmp_path))
    assert hd.official_board_series(ds) == {}
    assert hd.board_series(ds) == {}


def _synthetic_series(strong_code: str, today_big: str | None = None) -> dict[str, list[dict]]:
    """12 个概念：strong 每日 +10%；其它历史 +1%；可选 today_big 当天 +30% 但历史 0。"""
    out: dict[str, list[dict]] = {}
    for i in range(12):
        code = f"88{i:04d}"
        closes = [100.0]
        for _ in range(8):
            rate = 1.10 if code == strong_code else (
                1.0 if code == today_big else 1.01)
            closes.append(round(closes[-1] * rate, 4))
        if today_big == code:
            closes[-1] = round(closes[-2] * 1.30, 4)
        out[code] = _kl(closes)
    return out


def test_persistence_is_chronological_and_does_not_count_today():
    """按时间正序、只看 as_of 之前：一个持续强势的概念应得 1.0（top_n=1）。"""
    strong = "880000"
    kl = _synthetic_series(strong)
    client = _Client(kl)
    concepts = [{"code": c, "name": c, "chg": 10.0 if c == strong else 0.0}
                for c in kl]
    snap = {"as_of": DATES[-1], "concepts": concepts}
    assert rf.concept_persistence(snap, client, top_n=1) == 1.0


def test_persistence_does_not_use_today_return_as_yesterday_proof():
    """今天突然强的概念不能靠今天的收益冒充过去 5 日持续强势。"""
    strong, today_big = "880000", "880001"
    kl = _synthetic_series(strong, today_big=today_big)
    client = _Client(kl)
    concepts = [{"code": c, "name": c, "chg": 30.0 if c == today_big else 0.0}
                for c in kl]
    snap = {"as_of": DATES[-1], "concepts": concepts}
    assert rf.concept_persistence(snap, client, top_n=1) == 0.0


def test_factor_streak_mapping_is_one_based():
    """与历史数据集同口径：首板 -0.4、2板 0、3板 0.6、4板及以上 1.0。"""
    assert regime.factor_streak(1) == -0.4
    assert regime.factor_streak(2) == 0.0
    assert regime.factor_streak(3) == 0.6
    assert regime.factor_streak(4) == 1.0
    assert regime.factor_streak(0) == -0.8
    assert regime.factor_streak(None) == 0.0


def test_regime_carries_version_digest_and_streak_coverage():
    rg = regime.classify_regime(
        {"n": 5000, "up": 2500, "down": 2400, "limit_up": 40,
         "limit_down": 10, "up_ratio": 0.5},
        persist_ratio=0.5, concentration=0.5, streak_max=4, dominance=0.3,
        streak_coverage={"total": 10, "fetched": 8, "coverage": 0.8, "value": 4},
    ).to_dict()
    assert rg["method_version"] == "regime-v2.0"
    assert len(rg["factors"]["input_digest"]) == 16
    assert rg["factors"]["streak_coverage"]["fetched"] == 8
    assert any("8/10" in w for w in rg["warnings"])
