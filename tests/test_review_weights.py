"""复盘调权：有界浮动 + 样本门槛 + 全留痕可回滚。

## 这组测试在保护什么

用户要求"权重有界浮动 + 全留痕可回滚 + 顾问是预置配置"，并明确**建议不自动生效**。
这些约束不是保守，而是防系统性风险：

- 没有边界限制 → 系统几次判断错就把某因子调到极端，然后越来越自信地错下去；
- 没有样本门槛 → 3 次判断错就调权，等于拟合噪声；
- 没有留痕 → "为什么今天仓位是 30%" 会变成"模型自己调的"，无人能追责。
"""

from __future__ import annotations


import pytest

from kagent.live import verdict_ledger as vl
from kagent.strategy import factor_weights as fw
from kagent.strategy import review_weights as rw


@pytest.fixture(autouse=True)
def _isolate(tmp_path, monkeypatch):
    monkeypatch.setenv("KAGENT_FACTOR_WEIGHTS_PATH", str(tmp_path / "w.json"))
    monkeypatch.setenv("KAGENT_FACTOR_WEIGHTS_AUDIT", str(tmp_path / "w_audit.jsonl"))
    monkeypatch.setenv("KAGENT_VERDICT_LEDGER_PATH", str(tmp_path / "v.jsonl"))
    # 这是旧 verdict_log 迁移口径的测试：不要让同进程里其他用例写出的
    # prediction ledger 把 analyze() 切到新口径。
    monkeypatch.setenv("KAGENT_PREDICTIONS_PATH", str(tmp_path / "predictions-none.jsonl"))
    monkeypatch.setenv("KAGENT_ALLOW_LEGACY_WEIGHTS", "1")
    yield


# ---------------------------------------------------------------- 基座


def test_current_defaults_to_normalized_baseline():
    cur = fw.current()
    assert set(cur) == set(fw.BASELINE)
    assert sum(cur.values()) == pytest.approx(1.0, abs=1e-6)


def test_weights_always_normalize_to_one():
    fw.apply({"persist_ratio": 0.9, "concentration": 0.9,
              "streak_max": 0.9, "dominance": 0.9}, reason="测试")
    # 权重保留 4 位小数，和允许 1e-3 的舍入误差
    assert sum(fw.current().values()) == pytest.approx(1.0, abs=1e-3)


def test_bounds_are_baseline_times_ratio():
    b = fw.bounds()
    total = sum(fw.BASELINE.values())
    for k, base in fw.BASELINE.items():
        lo, hi = b[k]
        assert lo == pytest.approx(base / total * fw.MIN_RATIO, abs=1e-4)
        assert hi == pytest.approx(base / total * fw.MAX_RATIO, abs=1e-4)


def test_apply_keeps_every_factor_within_bounds():
    """无论怎么调，每个因子都留在「基线 × [0.5, 2.0]」内。

    注意实现方式：先归一化再截断再归一化，所以越界请求会被**夹回区间**，
    而不是原样写进文件。这里断言的是结果约束，不依赖内部 clipped 是否触发。
    """
    fw.apply({"persist_ratio": 0.95, "concentration": 0.01,
              "streak_max": 0.01, "dominance": 0.01}, reason="极端")
    cur = fw.current()
    b = fw.bounds()
    for k, v in cur.items():
        lo, hi = b[k]
        assert lo - 1e-3 <= v <= hi + 1e-3, f"{k}={v} 越界 [{lo},{hi}]"
    assert sum(cur.values()) == pytest.approx(1.0, abs=1e-3)


def test_apply_requires_reason_in_audit():
    fw.apply({"persist_ratio": 0.45}, reason="因为连续 3 次判断错")
    h = fw.history()[-1]
    assert h["action"] == "apply"
    assert "因为连续 3 次判断错" in h["reason"]
    assert h["before"] and h["after"]


def test_reset_restores_baseline():
    fw.apply({"persist_ratio": 0.5}, reason="调一下")
    fw.reset(reason="回滚")
    assert fw.current() == pytest.approx(dict(fw.BASELINE), abs=1e-6)


def test_rollback_to_previous_version():
    fw.apply({"persist_ratio": 0.45}, reason="第一版")
    fw.apply({"persist_ratio": 0.50}, reason="第二版")
    target = fw.current()
    idx = len(fw.history()) - 1          # 「第二版」那条（必须在清空之前取）
    fw.reset(reason="清空")
    assert fw.current()["persist_ratio"] != pytest.approx(target["persist_ratio"], abs=1e-3)
    fw.rollback_to(idx, reason="回到第二版")
    assert fw.current()["persist_ratio"] == pytest.approx(target["persist_ratio"], abs=1e-3)


def test_rollback_out_of_range_raises():
    with pytest.raises(IndexError):
        fw.rollback_to(999)


def test_clamp_step_limits_single_change():
    assert fw.clamp_step(0.4, 0.9) == pytest.approx(0.4 * (1 + fw.MAX_STEP))
    assert fw.clamp_step(0.4, 0.1) == pytest.approx(0.4 * (1 - fw.MAX_STEP))
    assert fw.clamp_step(0.4, 0.42) == pytest.approx(0.42)


def test_can_adjust_requires_samples():
    ok, why = fw.can_adjust(5)
    assert ok is False and "样本不足" in why
    ok2, _ = fw.can_adjust(fw.MIN_SAMPLES)
    assert ok2 is True


# ---------------------------------------------------------------- 归因 → 建议


def _seal(cid, theme, outcome, cause=""):
    vl.seal({"id": cid, "theme": theme, "title": "t", "claim": "c",
             "stance": "ATTACK", "confidence": 0.6, "falsify": ["x"]},
            as_of="2026-12-08", outcome=outcome, cause=cause)


def test_insufficient_samples_block_adjustment():
    for i in range(5):
        _seal(f"J{i}", 1, vl.OUTCOME_FALSIFIED, vl.CAUSE_JUDGEMENT)
    res = rw.analyze()
    assert res["can_apply"] is False
    assert res["samples"] == 5
    # 样本不足时建议值必须等于当前值（不给出会误导的"建议"）
    assert res["suggested"] == pytest.approx(res["current"], abs=1e-9)


def test_enough_samples_produces_suggestion():
    for i in range(fw.MIN_SAMPLES + 5):
        _seal(f"J{i}", 1, vl.OUTCOME_FALSIFIED, vl.CAUSE_JUDGEMENT)
    res = rw.analyze()
    assert res["can_apply"] is True
    assert res["changed"] is True
    # 主题 1 依赖 dominance + persist_ratio → 这两个应下调
    assert res["suggested"]["dominance"] < res["current"]["dominance"]
    assert res["suggested"]["persist_ratio"] < res["current"]["persist_ratio"]


def test_deception_does_not_change_weights():
    """被走势欺骗的样本**不参与调权** —— 判据没错，改权重解决不了。"""
    for i in range(30):
        _seal(f"J{i}", 1, vl.OUTCOME_FALSIFIED, vl.CAUSE_DECEPTION)
    res = rw.analyze()
    assert res["samples"] == 0
    assert res["can_apply"] is False
    assert vl.CAUSE_DECEPTION in res["ignored_causes"] or res["ignored_causes"] == []


def test_pattern_inside_does_not_change_weights():
    """模式内亏损是策略成本，改权重会破坏正期望。"""
    for i in range(30):
        _seal(f"J{i}", 2, vl.OUTCOME_FALSIFIED, vl.CAUSE_INSIDE)
    res = rw.analyze()
    assert res["samples"] == 0
    assert res["can_apply"] is False


def test_execution_and_data_excluded():
    for i in range(15):
        _seal(f"A{i}", 3, vl.OUTCOME_FALSIFIED, vl.CAUSE_EXECUTION)
    for i in range(15):
        _seal(f"B{i}", 3, vl.OUTCOME_FALSIFIED, vl.CAUSE_DATA)
    assert rw.analyze()["samples"] == 0


def test_confirmed_shifts_weight_up():
    """判断对了 → 对应因子上调。"""
    for i in range(30):
        _seal(f"J{i}", 4, vl.OUTCOME_CONFIRMED)
    res = rw.analyze()
    assert res["can_apply"] is True
    # 主题 4 对应 concentration + dominance
    assert res["suggested"]["concentration"] >= res["current"]["concentration"]


def test_suggestion_stays_within_bounds():
    for i in range(80):
        _seal(f"J{i}", 1, vl.OUTCOME_FALSIFIED, vl.CAUSE_JUDGEMENT)
    res = rw.analyze()
    b = fw.bounds()
    for k, v in res["suggested"].items():
        lo, hi = b[k]
        assert lo - 1e-6 <= v <= hi + 1e-6, f"{k}={v} 越界 [{lo},{hi}]"


def test_single_apply_respects_max_step():
    for i in range(80):
        _seal(f"J{i}", 1, vl.OUTCOME_FALSIFIED, vl.CAUSE_JUDGEMENT)
    before = fw.current()
    rw.apply_suggestion()
    after = fw.current()
    for k in after:
        assert abs(after[k] - before[k]) <= before[k] * fw.MAX_STEP + 1e-3


def test_apply_suggestion_raises_without_samples():
    with pytest.raises(PermissionError):
        rw.apply_suggestion()


def test_apply_writes_audit_with_reason():
    for i in range(40):
        _seal(f"J{i}", 1, vl.OUTCOME_FALSIFIED, vl.CAUSE_JUDGEMENT)
    out = rw.apply_suggestion()
    assert out["applied"] is True
    h = fw.history()[-1]
    assert h["action"] == "apply"
    assert h["samples"] == 40
    assert "下调" in h["reason"] or "上调" in h["reason"]


def test_theme_to_factor_mapping_covers_all_themes():
    assert set(rw.THEME_FACTORS) == {1, 2, 3, 4, 5}
    for m in rw.THEME_FACTORS.values():
        assert sum(m.values()) == pytest.approx(1.0)
        for f in m:
            assert f in fw.BASELINE


def test_unknown_theme_spreads_evenly():
    """主题未知时把责任平摊到全部因子，不偏袒某一个。"""
    got = rw._failing_factor({"theme": 99})
    assert len(got) == len(fw.BASELINE)


# ---------------------------------------------------------------- regime 接上权重


def test_regime_uses_adjustable_weights(monkeypatch):
    """regime 的加权合成必须读 factor_weights（调权后无需重启即生效）。"""
    from kagent.strategy import regime as rg

    captured = {}

    def fake_current():
        captured["called"] = True
        return {"persist_ratio": 0.10, "concentration": 0.10,
                "streak_max": 0.40, "dominance": 0.40}

    monkeypatch.setattr(fw, "current", fake_current)
    rg.classify_regime(persist_ratio=0.8, concentration=0.8, streak_max=4,
                       dominance=0.5, breadth={"limit_up": 60, "up_ratio": 0.7})
    assert captured.get("called"), "regime 没有读可调权重"


def test_theme0_seal_uses_history_seq_for_attribution(monkeypatch):
    """D15-24：旧 seal theme=0 → 用 judgement_history 的 seq 回填主题再归因。"""
    from kagent.live import memory_mirror

    n = fw.MIN_SAMPLES + 1
    for i in range(n):
        vl.seal({"id": f"J-HIST-{i}", "theme": 0, "title": "t", "claim": "c",
                 "stance": "ATTACK", "confidence": 0.6, "falsify": ["x"]},
                as_of="2026-12-08", outcome=vl.OUTCOME_FALSIFIED,
                cause=vl.CAUSE_JUDGEMENT)
    monkeypatch.setattr(memory_mirror, "seq_by_card",
                        lambda: {f"J-HIST-{i}": 1 for i in range(n)})
    res = rw.analyze()
    assert res["can_apply"] is True
    # 主题 1 只连 dominance + persist_ratio → 只有它们记 miss
    assert res["per_factor"]["dominance"]["misses"] == n
    assert res["per_factor"]["persist_ratio"]["misses"] == n
    assert res["per_factor"]["concentration"]["misses"] == 0


def test_invalid_seals_are_excluded_from_weights():
    """D15-25：标 invalid 的（测试夹具 / 坏数据）不参与调权样本。"""
    n = fw.MIN_SAMPLES + 5
    for i in range(n):
        _seal(f"J{i}", 1, vl.OUTCOME_FALSIFIED, vl.CAUSE_JUDGEMENT)
    assert rw.analyze()["samples"] == n
    for i in range(n):
        vl.mark_invalid(f"J{i}", "test_fixture")
    res = rw.analyze()
    assert res["samples"] == 0
    assert res["can_apply"] is False
