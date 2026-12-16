"""5 分钟量能结构 v0：纯计算 + 路由契约。

这些用例锁住的是「口径」而不是「结论对不对」：
- 5 分钟桶按时间对齐、差分 VWAP 定方向；
- 09:30 / 14:55 竞价桶的量不进入涨跌量对比；
- 同时点 z 用方差合成（不是把分钟 sigma 平均）；
- 假设必须带依据和证伪条件，且明确是「假设」不是「真实意图」。
"""

from __future__ import annotations

import json

import pytest


def _labels() -> list[str]:
    from kagent.scanner_core.bars import index_to_label

    return [index_to_label(i) for i in range(240)]


def _make_rows(returns: list[float], vols: list[float]) -> list[dict]:
    """48 个 5 分钟桶的环比收益/每桶总量 → 240 根 1 分钟行。

    桶内价格常数，均价用累计成交额/累计量算，保证 build_day_bars 的差分
    VWAP 能还原出桶末价。桶 0 是 09:30 竞价桶，桶 47 是 14:55 收盘桶。
    """
    assert len(returns) == 48 and len(vols) == 48
    labels = _labels()
    rows: list[dict] = []
    price = 10.0
    cum_v = cum_amt = 0.0
    for b in range(48):
        if b > 0:
            price *= 1.0 + returns[b] / 100.0
        per = vols[b] / 5.0
        for j in range(5):
            i = b * 5 + j
            cum_v += per
            cum_amt += price * per
            rows.append({
                "t": labels[i], "price": round(price, 6), "vol": per,
                "avg": cum_amt / cum_v if cum_v else price,
            })
    return rows


def _pattern_rows() -> tuple[list[dict], list[float]]:
    """10 个上涨桶（1000/桶）+ 5 个下跌桶（500/桶）+ 31 个平盘桶（1000/桶）。

    桶 0 和桶 47 故意放巨量，用来看它们是否被正确剔除。
    """
    rets = [0.0] * 48
    vols = [1000.0] * 48
    for b in range(1, 11):
        rets[b] = 1.0
        vols[b] = 1000.0
    for b in range(11, 16):
        rets[b] = -0.5
        vols[b] = 500.0
    for b in range(16, 47):
        rets[b] = 0.0
        vols[b] = 1000.0
    vols[0] = 9_999_999.0   # 09:30 竞价桶：应剔除
    rets[0] = 0.0
    vols[47] = 8_888_888.0  # 14:55 收盘桶：应剔除
    rets[47] = 3.0
    return _make_rows(rets, vols), [float(v) for v in vols]


def test_buckets_exclude_auction_volume_and_use_per_minute_rates():
    from kagent.live.volume_structure import build_volume_structure

    rows, _vols = _pattern_rows()
    out = build_volume_structure("000001", "2026-12-16", rows)
    assert out["available"] is True
    assert out["bars_used"] == 46
    assert [e["t"] for e in out["excluded"]] == ["09:30", "14:55"]

    s = out["summary"]
    assert s["up"]["bars"] == 10 and s["up"]["minutes"] == 50
    assert s["down"]["bars"] == 5 and s["down"]["minutes"] == 25
    assert s["flat"]["bars"] == 31
    # 每桶 5 分钟，所以 1000/桶 = 200/分钟，500/桶 = 100/分钟
    assert s["up"]["vol_per_min"] == pytest.approx(200.0)
    assert s["down"]["vol_per_min"] == pytest.approx(100.0)
    assert s["up_down_volume_ratio"] == pytest.approx(2.0)
    assert s["up_volume_share"] == pytest.approx(0.8)
    # 竞价巨量不能出现在涨跌量里
    assert s["up"]["vol"] == pytest.approx(10_000.0)
    assert s["down"]["vol"] == pytest.approx(2_500.0)
    assert s["up"]["z"] is None and s["down"]["z"] is None
    assert out["baseline"]["available"] is False


def test_legs_are_consecutive_same_direction_buckets():
    from kagent.live.volume_structure import build_volume_structure

    rows, _vols = _pattern_rows()
    out = build_volume_structure("000001", "2026-12-16", rows)
    legs = out["legs"]
    assert [l["dir"] for l in legs] == ["up", "down", "flat"]
    up, down, flat = legs
    assert (up["bars"], up["minutes"], up["start"], up["end"]) == (10, 50, "09:35", "10:25")
    assert down["start"] == "10:25"
    assert up["vol_per_min"] == pytest.approx(200.0)
    assert up["ret_pct"] == pytest.approx((1.01 ** 10 - 1) * 100, rel=1e-3)
    assert flat["ret_pct"] == pytest.approx(0.0)
    assert flat["efficiency"] is None


def test_combined_z_uses_variance_composition():
    from kagent.live.volume_structure import _combined_z

    buckets = [{"mu": 100.0, "sigma": 10.0, "n_valid": 20, "usable": True} for _ in range(6)]
    z, rel = _combined_z([110.0] * 5, [1, 2, 3, 4, 5], {"buckets": buckets})
    assert z == pytest.approx(50.0 / (10.0 * 5 ** 0.5))
    assert rel == pytest.approx(550.0 / 500.0)
    # 任一桶基线不可用 → 整组不硬算
    buckets[2] = {"mu": None, "sigma": None, "n_valid": 2, "usable": False}
    assert _combined_z([110.0] * 5, [1, 2, 3, 4, 5], {"buckets": buckets}) == (None, None)


def test_baseline_min_valid_is_five_nonzero_days():
    from kagent.live.volume_structure import _baseline_bucket_stats

    assert _baseline_bucket_stats([100, 110, 120, 0])["usable"] is False
    assert _baseline_bucket_stats([100, 110, 120, 0])["n_valid"] == 3
    s = _baseline_bucket_stats([100, 110, 120, 0, 130, 140])
    assert s["usable"] is True and s["n_valid"] == 5
    assert s["mu"] == pytest.approx(120.0)


def test_hypothesis_is_labelled_reference_and_has_falsifier():
    from kagent.live.volume_structure import _hypothesis

    summary = {
        "up_down_volume_ratio": 1.8, "up_volume_share": 0.64,
        "close_pos": 0.8, "close_vs_vwap_pct": 0.5,
        "up": {"z": 1.4}, "down": {"z": 0.2},
    }
    pos = {"available": True, "label": "low", "pos120": 0.12, "pos250": 0.2,
           "as_of": "2026-12-15"}
    h = _hypothesis(summary, pos)
    assert h["key"] == "low_absorb_candidate"
    assert "候选" in h["label"]
    assert h["evidence"] and h["falsify"]
    assert "不是资金意图定论" in h["note"]
    # 位置未知不能硬给方向
    h2 = _hypothesis(summary, {"available": False, "label": "unknown"})
    assert h2["key"] == "undetermined"
    assert h2["tone"] == "unknown"


def test_empty_rows_returns_honest_unavailable():
    from kagent.live.volume_structure import build_volume_structure

    out = build_volume_structure("000001", "2026-12-16", [])
    assert out["available"] is False
    assert out["quality"] == "missing"
    assert out["hypothesis"]["key"] == "undetermined"
    assert out["disclaimer"]


def test_vol_structure_route_contract(monkeypatch):
    from fastapi import FastAPI
    from fastapi.testclient import TestClient

    from kagent.live import api_iv_chart
    from kagent.live import volume_structure as vs

    rows, _vols = _pattern_rows()
    monkeypatch.setattr(api_iv_chart, "_load_history", lambda code, day: (rows, "ok", "local"))
    monkeypatch.setattr(vs, "load_same_time_baseline", lambda code, day: {
        "available": False, "lookback_days": 20, "min_valid": 5, "n_days": 0,
        "dates": [], "buckets": [],
    })
    monkeypatch.setattr(vs, "daily_position", lambda code, day: {
        "available": True, "label": "mid", "pos120": 0.5, "pos250": 0.5,
        "trend": "range", "phase": "mid", "as_of": "2026-12-15",
        "n_days": 200, "prev_close": 10.0,
    })

    app = FastAPI()
    app.include_router(api_iv_chart.router)
    client = TestClient(app)
    r = client.get("/api/v2/iv/vol-structure/000001?day=2026-12-16&window=5")
    assert r.status_code == 200
    body = r.json()
    assert body["available"] is True
    assert body["source"] == "local"
    assert body["summary"]["up_down_volume_ratio"] == pytest.approx(2.0)
    assert body["hypothesis"]["evidence"]
    json.dumps(body, ensure_ascii=False)  # 必须可序列化
    assert client.get("/api/v2/iv/vol-structure/000001?window=15").status_code == 400


def test_invalid_code_does_not_fall_back_to_whole_market():
    """回归：输入 `sh` 时 endswith('') 会匹配全市场 1.3M 行 → 1.3M 根 bars
    → IvIntradayChart 的 Math.min(...prices) 栈溢出 RangeError → 页面崩溃。
    只接受 6 位数字代码；后缀回退必须唯一匹配。"""
    from kagent.live.api_iv_chart import _load_history, _load_today, _valid_code6

    for bad in ("sh", "SH", "0", "", " ", ".", "abc", "sh."):
        assert _valid_code6(bad) is None, bad
        rows, quality, src = _load_history(bad, "2026-12-16")
        assert rows == [], bad
        assert quality == "missing", bad
        assert src == "local:invalid-code", bad

    for good in ("000001", "600000", "920992", "SH600000", "sz.000001"):
        assert _valid_code6(good) is not None, good

    # 当日取数同样要在联网之前拦住非法代码
    assert _load_today("sh")[0] == []


def test_invalid_chart_code_short_circuits_without_fetching(monkeypatch):
    """`/iv/chart/sh` 不应进入实时或历史取数；直接回空 bars，而不是 1.3M 根。"""
    from fastapi import FastAPI
    from fastapi.testclient import TestClient

    from kagent.live import api_iv_chart

    called = []
    monkeypatch.setattr(api_iv_chart, "_load_today", lambda code: called.append(code) or ([], "ok", "live"))
    monkeypatch.setattr(api_iv_chart, "_load_history", lambda code, day: called.append(code) or ([], "ok", "local"))
    app = FastAPI()
    app.include_router(api_iv_chart.router)
    r = TestClient(app).get("/api/v2/iv/chart/sh?period=1&day=2026-12-16")
    assert r.status_code == 200
    body = r.json()
    assert body["bars"] == []
    assert body["quality"] == "missing"
    assert body["source"] == "local:invalid-code"
    assert called == []
