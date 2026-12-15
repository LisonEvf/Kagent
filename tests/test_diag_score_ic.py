"""H-007 诊断函数（D15-16）：Spearman IC / 日内置换 / top-vs-rest。"""

from __future__ import annotations

import random

from scripts import diag_score_ic as ds


def test_spearman_perfect_and_reverse():
    assert ds.spearman([1, 2, 3], [10, 20, 30]) == 1.0
    assert ds.spearman([1, 2, 3], [30, 20, 10]) == -1.0
    assert ds.spearman([1, 1], [1, 2]) is None


def _day(date, scores, rs, status="filled"):
    return {"date": date,
            "signals": [{"status": status, "score": s, "r_multiple_net": r}
                        for s, r in zip(scores, rs)]}


def test_daily_ic_requires_three_and_filters_by_end():
    per_day = [
        _day("2026-01-05", [1, 2, 3], [-0.5, 0.0, 0.5]),
        _day("2026-01-06", [1, 2], [-0.5, 0.5]),          # <3 → 跳过
        _day("2026-07-01", [3, 2, 1], [0.5, 0.0, -0.5]),  # 超 end → 跳过
    ]
    out = ds.daily_ic(per_day, end="2026-06-30")
    assert len(out) == 1 and out[0]["date"] == "2026-01-05"
    assert out[0]["ic"] == 1.0


def test_diagnose_passes_on_perfect_ranking():
    per_day = [_day(f"2026-01-{i:02d}", [1, 2, 3], [-0.5, 0.0, 0.5])
               for i in range(1, 31)]
    res = ds.diagnose(per_day, end="2026-06-30")
    assert res["mean_ic"]["mean_ic"] == 1.0
    assert res["mean_ic"]["p_perm"] < 0.05
    assert res["top_vs_rest"]["ci"][0] > 0
    assert res["pass"] is True


def test_diagnose_fails_on_random_scores():
    rng = random.Random(3)
    per_day = []
    for i in range(1, 41):
        rs = [rng.gauss(0, 1) for _ in range(3)]
        per_day.append(_day(f"2026-01-{i:02d}", [1, 2, 3], rs))
    res = ds.diagnose(per_day, end="2026-06-30")
    assert res["pass"] is False
