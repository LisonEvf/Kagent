"""回测统计闸门（D15-16）：聚类 bootstrap / power / DSR / PBO。"""

from __future__ import annotations

import json
import random
from pathlib import Path

import pytest

from kagent.strategy import backtest_stats as bs

ROOT = Path(__file__).resolve().parents[1]


# ---------------------------------------------------------------- 聚类 bootstrap

def test_cluster_bootstrap_counts_and_bounds():
    by_day = {"d1": [1.0, 2.0], "d2": [0.0], "d3": [-1.0, 4.0]}
    ci = bs.cluster_bootstrap_ci(by_day, reps=200, seed=1)
    assert ci["n"] == 5 and ci["clusters"] == 3 and ci["reps"] == 200
    assert ci["lo"] <= ci["mean"] <= ci["hi"]
    # 固定种子 → 可复现
    assert ci == bs.cluster_bootstrap_ci(by_day, reps=200, seed=1)


def test_cluster_bootstrap_empty_is_none_not_zero():
    ci = bs.cluster_bootstrap_ci({})
    assert ci["lo"] is None and ci["n"] == 0 and ci["clusters"] == 0


def test_cluster_bootstrap_resamples_days_not_trades():
    """把同一天的 N 笔合成 1 个 cluster：cluster 数=3，与逐笔 n=5 不同。"""
    by_day = {"d1": [1.0, 2.0], "d2": [0.0], "d3": [-1.0, 4.0]}
    ci = bs.cluster_bootstrap_ci(by_day, reps=500, seed=2)
    assert ci["clusters"] == 3 and ci["n"] == 5


# ---------------------------------------------------------------- t / power

def test_mean_and_t_known_values():
    r = bs.mean_and_t([1.0, 2.0, 3.0])
    assert r["mean"] == 2.0 and r["n"] == 3
    assert r["sd"] == 1.0
    assert r["t"] == pytest.approx(3.464, abs=0.01)
    assert bs.mean_and_t([1.0])["t"] is None
    assert bs.t_stat([1.0, 1.0, 1.0]) is None      # sd=0 不算 t


def test_required_n_formula_and_monotonic():
    n10 = bs.required_n(0.10, 0.794)
    n5 = bs.required_n(0.05, 0.794)
    assert n10 == 495
    assert n5 == pytest.approx(n10 * 4, rel=0.02)   # 效应减半 → 样本 ×4
    assert bs.required_n(0.10, 0.794, two_sided=False) < n10
    with pytest.raises(ValueError):
        bs.required_n(0, 1.0)


# ---------------------------------------------------------------- DSR

def test_deflated_sharpe_penalises_trial_count():
    rng = random.Random(11)
    rets = [0.25 + rng.gauss(0, 1) for _ in range(200)]
    d1 = bs.deflated_sharpe_ratio(rets, 1)
    d50 = bs.deflated_sharpe_ratio(rets, 50)
    assert d1["dsr"] is not None and d50["dsr"] is not None
    assert d1["dsr"] > d50["dsr"], "多试几次必须让 DSR 变小"
    assert d50["sr0"] > d1["sr0"]


def test_deflated_sharpe_negative_is_zero():
    rng = random.Random(3)
    rets = [-0.2 + rng.gauss(0, 1) for _ in range(200)]
    assert bs.deflated_sharpe_ratio(rets, 5)["dsr"] < 0.05


def test_deflated_sharpe_handles_short_series():
    assert bs.deflated_sharpe_ratio([1.0, 2.0], 5)["dsr"] is None


# ---------------------------------------------------------------- PBO / CSCV

def test_pbo_noise_is_not_a_clean_edge():
    """纯噪声里「挑 IS 最好的」→ 其 OOS 排名应当接近随机（PBO≈0.5）。"""
    rng = random.Random(7)
    T, N = 64, 6
    matrix = [[rng.gauss(0, 1) for _ in range(N)] for _ in range(T)]
    res = bs.pbo_cscv(matrix, n_blocks=8)
    assert res["pbo"] is not None
    assert 0.25 <= res["pbo"] <= 0.75
    assert res["n_configs"] == 6 and res["n_combinations"] == 70


def test_pbo_real_edge_lowers_pbo():
    rng = random.Random(8)
    T, N = 64, 5
    matrix = [[rng.gauss(0, 1) for _ in range(N)] for _ in range(T)]
    for row in matrix:
        row[0] += 2.0            # 第 0 列真的有 edge
    res = bs.pbo_cscv(matrix, n_blocks=8)
    assert res["pbo"] <= 0.2, res


def test_pbo_insufficient_data_returns_none():
    r = bs.pbo_cscv([[1.0, 2.0]] * 4, n_blocks=8)
    assert r["pbo"] is None
    assert bs.pbo_cscv([[1.0], [2.0], [3.0], [4.0]], n_blocks=2)["pbo"] is None


# ---------------------------------------------------------------- 对真报告复核

@pytest.mark.skipif(not (ROOT / "var" / "backtest_judgement.json").exists(),
                    reason="需要本地产物 var/backtest_judgement.json")
def test_cluster_ci_reproduces_report_numbers():
    """硬核对：报告里的 505 笔净 R → 均值 −0.1024、CI [−0.179, −0.0225]。"""
    doc = json.loads((ROOT / "var" / "backtest_judgement.json").read_text("utf-8"))
    by_day = {d["date"]: [s["r_multiple_net"] for s in d.get("signals") or []
                          if s.get("status") == "filled"
                          and s.get("r_multiple_net") is not None]
              for d in doc["per_day"]}
    by_day = {k: v for k, v in by_day.items() if v}
    ci = bs.cluster_bootstrap_ci(by_day)
    assert ci["n"] == 505 and ci["clusters"] == 171
    assert ci["mean"] == pytest.approx(-0.1024, abs=0.001)
    assert ci["lo"] == pytest.approx(-0.179, abs=0.002)
    assert ci["hi"] == pytest.approx(-0.0225, abs=0.002)
    assert ci["hi"] < 0, "净 R 的 95% CI 上界应仍 < 0"
