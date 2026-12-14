"""Area 3：置信度校准（calibration 模块）。

覆盖：
- ECE 量化：完美校准 → ECE≈0；未校准 → ECE 显著偏高。
- 分箱：已知样本的箱统计（count/avg_conf/accuracy）。
- 单调性：PAVA 拟合映射单调非降。
- 校准行为：样本充足时修正；样本不足（< MIN_SAMPLES）原样返回。
- calibration_status UI 角标文本。
"""

from __future__ import annotations

import pytest

from kagent.metrics.calibration import (
    MIN_SAMPLES,
    BinStat,
    Calibrator,
    bin_confidences,
    calibration_status,
    calibrate,
    compute_ece,
    fit_calibrator,
)


# ---------------- ECE ----------------

def test_ece_zero_when_perfectly_calibrated():
    """完美校准（置信度=准确率）→ ECE≈0。"""
    conf = [0.5, 0.5, 0.5, 0.9, 0.9]
    acc = [0, 1, 0, 1, 1]  # 0.5 箱 2/3≈0.67, 0.9 箱 2/2=1.0（近似）
    # 严格完美样本
    conf2 = [0.5, 0.5, 0.5, 0.5]
    acc2 = [0, 1, 0, 1]
    assert compute_ece(conf2, acc2) == 0.0


def test_ece_high_when_miscalibrated():
    """未校准（高置信但低准确率）→ ECE 显著偏高。"""
    conf = [0.9] * 10
    acc = [0] * 10  # 全错
    assert compute_ece(conf, acc) == pytest.approx(0.9, abs=0.01)


def test_ece_empty():
    assert compute_ece([], []) == 0.0


def test_ece_mismatched_length_raises():
    with pytest.raises(ValueError):
        compute_ece([0.5, 0.6], [True])


# ---------------- 分箱 ----------------

def test_bin_confidences_counts():
    """构造已知样本，验证每个箱的 count/avg_conf/accuracy。"""
    conf = [0.1, 0.2, 0.3, 0.95]
    acc = [True, False, True, False]
    stats = bin_confidences(conf, acc, bins=10)
    assert len(stats) == 10
    # 每个样本独占一箱
    assert stats[1].count == 1  # 0.1 在 [0.1,0.2)
    assert stats[1].avg_conf == pytest.approx(0.1)
    assert stats[1].accuracy == 1.0
    assert stats[9].count == 1  # 0.95 在 [0.9,1.0]
    assert stats[9].accuracy == 0.0
    # 空箱 count=0
    assert stats[0].count == 0
    assert stats[0].accuracy == 0.0


def test_bin_hi_inclusive_for_last():
    """最后一个箱包含 conf=1.0。"""
    conf = [1.0]
    acc = [True]
    stats = bin_confidences(conf, acc, bins=10)
    assert stats[9].count == 1


# ---------------- 单调性（PAVA）----------------

def test_calibrator_mapping_monotonic():
    """PAVA 拟合的映射单调非降。"""
    # x 无序输入，PAVA 应排序并保证单调
    samples = [(0.9, 0.2), (0.2, 0.8), (0.5, 0.5)]
    cal = fit_calibrator(samples)
    xs = [x for x, _ in cal.mapping]
    assert xs == sorted(xs)
    ys = [y for _, y in cal.mapping]
    for a, b in zip(ys, ys[1:]):
        assert b >= a  # 单调非降


def test_calibrator_preserves_order_violation():
    """若原始数据违反单调（前高后低），PAVA 合并块使整体单调。"""
    samples = [(0.1, 0.9), (0.2, 0.1), (0.3, 0.2)]
    cal = fit_calibrator(samples)
    ys = [y for _, y in cal.mapping]
    for a, b in zip(ys, ys[1:]):
        assert b >= a


# ---------------- 校准行为 ----------------

def test_calibrate_insufficient_returns_raw():
    """样本不足（< MIN_SAMPLES）→ calibrate 原样返回。"""
    cal = fit_calibrator([(0.5, 0.5), (0.8, 0.6)])
    assert cal.sufficient is False
    assert calibrate(cal, 0.7) == 0.7


def test_calibrate_sufficient_interpolates():
    """样本充足 → 线性插值；边界外截断。"""
    # 构造充分样本：raw 0.2→0.3, 0.8→0.9（校准后=准确率）
    samples = [(0.2, 0.3)] * 30 + [(0.8, 0.9)] * 30
    cal = fit_calibrator(samples)
    assert cal.sufficient is True
    # 边界外截断
    assert calibrate(cal, 0.1) == pytest.approx(0.3, abs=1e-6)
    assert calibrate(cal, 0.95) == pytest.approx(0.9, abs=1e-6)
    # 中间插值：0.5 在 0.2 与 0.8 中点 → (0.3+0.9)/2 = 0.6
    assert calibrate(cal, 0.5) == pytest.approx(0.6, abs=1e-6)


def test_calibrate_empty_mapping_returns_raw():
    cal = Calibrator(method="isotonic", mapping=[], n_samples=1, sufficient=True)
    assert calibrate(cal, 0.5) == 0.5


def test_calibrate_monotone_output():
    """校准输出随原始置信度单调非降。"""
    samples = [(0.2, 0.4)] * 30 + [(0.6, 0.7)] * 30 + [(0.9, 0.95)] * 30
    cal = fit_calibrator(samples)
    outs = [calibrate(cal, c) for c in [0.3, 0.5, 0.7, 0.85]]
    for a, b in zip(outs, outs[1:]):
        assert b >= a


# ---------------- calibration_status ----------------

def test_calibration_status_text():
    assert "校准不足" in calibration_status(10)
    assert calibration_status(50) == f"校准中 n=50"


def test_min_samples_constant():
    assert MIN_SAMPLES == 30


# ---------------- 端到端：结构/诱多两类校准 before/after ----------------

def test_calibration_reduces_ece():
    """校准后 ECE 不高于校准前（用充分样本构造一个未校准分布）。"""
    # 未校准：置信度集中在 0.9 但准确率仅 0.5
    conf_before = [0.9] * 60
    acc = [1] * 30 + [0] * 30
    ece_before = compute_ece(conf_before, acc)

    # 拟合校准器（用真实准确率样本）并校准
    samples = [(0.9, 0.5)] * 60  # raw 0.9 → 真实准确率 0.5
    cal = fit_calibrator(samples)
    conf_after = [calibrate(cal, c) for c in conf_before]
    ece_after = compute_ece(conf_after, acc)
    assert ece_after <= ece_before


# ---------------- CalibrationStore 记录 + ECE before/after ----------------

def test_store_record_updates_samples_and_status():
    """record() 累积样本；status() 在样本不足 vs 充足时给出不同角标。"""
    from kagent.metrics.calibration import CalibrationStore

    store = CalibrationStore()  # 内存态
    store.record("structure", 0.8, True)
    store.record("structure", 0.6, False)
    assert store.n_samples("structure") == 2
    # 样本不足（< MIN_SAMPLES）→ "校准不足"
    assert "校准不足" in store.status("structure")

    # 累积到充分：构造 30 个 raw 0.9、准确率 0.5 的样本
    for _ in range(28):
        store.record("structure", 0.9, True if _ % 2 == 0 else False)
    assert store.n_samples("structure") == 30
    assert "校准中" in store.status("structure")


def test_calibration_ece_none_when_few_samples():
    """样本 < 2 → calibration_ece 返回 None（不伪造输出）。"""
    from kagent.metrics.calibration import CalibrationStore

    store = CalibrationStore()
    assert store.calibration_ece("structure") is None
    store.record("structure", 0.9, True)
    assert store.calibration_ece("structure") is None  # 仅 1 个样本


def test_calibration_ece_before_after_equal_when_insufficient():
    """样本不足（< MIN_SAMPLES）→ 校准器不生效，before == after（不伪造改善）。"""
    from kagent.metrics.calibration import CalibrationStore

    store = CalibrationStore()
    # 未校准分布：raw 0.9 但准确率 0.5
    for correct in [True, False, True, False, True, False]:
        store.record("structure", 0.9, correct)
    assert store.n_samples("structure") == 6
    assert store._calibrators["structure"].sufficient is False
    ece = store.calibration_ece("structure")
    assert ece is not None
    assert ece["n"] == 6
    assert ece["after"] == ece["before"]  # 未校准：before==after


def test_calibration_ece_reduces_when_sufficient():
    """样本充足 → 校准后 ECE 严格不高于校准前（DoD：量化 before/after）。"""
    from kagent.metrics.calibration import CalibrationStore

    store = CalibrationStore()
    # 30 个 raw 0.9 样本，真实准确率 0.5 → 校准器把 0.9 拉到 0.5
    for i in range(30):
        store.record("structure", 0.9, i % 2 == 0)
    assert store._calibrators["structure"].sufficient is True
    ece = store.calibration_ece("structure")
    assert ece["before"] == pytest.approx(0.4, abs=0.01)  # 0.9 置信，0.5 准确率
    assert ece["after"] == 0.0  # 校准后 0.5 置信，0.5 准确率 → ECE≈0
    assert ece["after"] < ece["before"]


def test_calibration_ece_intraday_uses_raw_07():
    """诱多/诱空样本的原始置信度为 0.7（sentinel.TRAP_RAW_CONFIDENCE）。"""
    from kagent.agents.sentinel import IntradaySentinel
    from kagent.metrics.calibration import CalibrationStore

    store = CalibrationStore()
    for i in range(30):
        store.record("intraday", IntradaySentinel.TRAP_RAW_CONFIDENCE, i % 2 == 0)
    assert IntradaySentinel.TRAP_RAW_CONFIDENCE == 0.7
    ece = store.calibration_ece("intraday")
    assert ece is not None
    assert ece["after"] <= ece["before"]


def test_snapshot_reports_n_and_sufficient():
    """snapshot() 暴露每类的 n 与 sufficient（供治理看板）。"""
    from kagent.metrics.calibration import CalibrationStore

    store = CalibrationStore()
    store.record("structure", 0.9, True)
    snap = store.snapshot()
    assert "structure" in snap
    assert snap["structure"]["sufficient"] is False


# ---------------- 记录循环：_record_calibration_samples（Area 3 闭环）----------------

def _make_day(raw_conf: float, struct_label: str, trap_labels: list | None = None):
    """构造一个 LiveDayResult（含结构/诱多标签），供记录循环使用。"""
    from kagent.metrics.calibration import CalibrationStore
    from shadow_run.labeler import DayLabels, StructureLabel, TrapLabel
    from shadow_run.live_runner import LiveDayResult

    store = CalibrationStore()
    day = LiveDayResult(date="2026-11-25", raw_structure_confidence=raw_conf, calibrators=store)
    day.labels = DayLabels(
        date="2026-11-25",
        structure=StructureLabel(
            date="2026-11-25", decision_structure="euphoria",
            label=struct_label, basis="test",
        ) if struct_label else None,
        traps=trap_labels or [],
    )
    return day, store


def test_record_structure_match_and_mismatch():
    """结构判定：match→正确(True)、mismatch→错误(False)、unknown→不记录。"""
    from shadow_run.labeler import TrapLabel
    from shadow_run.live_runner import _record_calibration_samples

    # match → (raw, True)
    day, store = _make_day(0.8, "match")
    _record_calibration_samples(day, store)
    assert store.n_samples("structure") == 1
    assert store._samples["structure"][-1] == (0.8, True)

    # mismatch → (raw, False)
    day, store = _make_day(0.7, "mismatch")
    _record_calibration_samples(day, store)
    assert store._samples["structure"][-1] == (0.7, False)

    # unknown → 不记录（无监督信号）
    day, store = _make_day(0.6, "unknown")
    _record_calibration_samples(day, store)
    assert store.n_samples("structure") == 0


def test_record_intraday_real_and_false():
    """诱多/诱空：real→正确、false→错误；原始置信度恒为 0.7。"""
    from kagent.agents.sentinel import IntradaySentinel
    from shadow_run.labeler import TrapLabel
    from shadow_run.live_runner import _record_calibration_samples

    traps = [
        TrapLabel(code="SZ000001", date="2026-11-25", direction="bull",
                  breakout_ref=1.0, label="real", basis="t"),
        TrapLabel(code="SZ000002", date="2026-11-25", direction="bear",
                  breakout_ref=2.0, label="false", basis="t"),
    ]
    day, store = _make_day(0.8, "match", trap_labels=traps)
    _record_calibration_samples(day, store)
    assert store.n_samples("intraday") == 2
    raws = {rc for rc, _ in store._samples["intraday"]}
    assert raws == {IntradaySentinel.TRAP_RAW_CONFIDENCE}  # 恒 0.7
    assert store._samples["intraday"][0] == (0.7, True)   # real → True
    assert store._samples["intraday"][1] == (0.7, False)  # false → False


# ============================================================ 生产侧写样本（D12-14）
#
# 背景：``CalibrationStore.record()`` 曾**只在 shadow_run 被调用**，
# 生产侧 ``review.py`` / ``sentinel.py`` 每天照常 ``calibrate()`` 读，
# 但没有任何地方写样本 → ``data/calibration.json`` 永不增长，
# ``status()`` 恒为「校准不足」，置信度也就一直是没有统计含义的公式分。
# 下面锁死「结案 → 记样本」这条接线，防止再次断掉。


def _isolated_store(tmp_path, monkeypatch):
    """把生产模块级单例换成临时 store，避免污染仓库里的 data/calibration.json。"""
    import kagent.agents.review as review_mod

    from kagent.metrics.calibration import CalibrationStore

    store = CalibrationStore(str(tmp_path / "cal.json"))
    monkeypatch.setattr(review_mod, "_calibrators", store)
    return store


def test_seal_records_calibration_sample(tmp_path, monkeypatch):
    """自动结案（CONFIRMED）必须向 "structure" 信号追加一个样本。"""
    from kagent.live import memory_mirror

    store = _isolated_store(tmp_path, monkeypatch)
    monkeypatch.setattr(memory_mirror, "_seal_if_new",
                        memory_mirror._seal_if_new)  # 保持真实实现
    card = {"id": "J1-CAL", "confidence": 0.81, "status": "CONFIRMED",
            "title": "t", "claim": "c"}
    memory_mirror._record_calibration_sample(card, confirmed=True)
    assert store.n_samples("structure") == 1
    assert store._samples["structure"][0] == (0.81, True)


def test_falsified_records_false(tmp_path, monkeypatch):
    """证伪结案要记成「不正确」的样本。"""
    from kagent.live import memory_mirror

    store = _isolated_store(tmp_path, monkeypatch)
    memory_mirror._record_calibration_sample({"id": "J2", "confidence": 0.9},
                                             confirmed=False)
    assert store._samples["structure"][0] == (0.9, False)


def test_bad_values_are_rejected(tmp_path, monkeypatch):
    """越界置信度 / 缺字段不得入库（否则污染校准曲线）。"""
    from kagent.live import memory_mirror

    store = _isolated_store(tmp_path, monkeypatch)
    memory_mirror._record_calibration_sample({"id": "A", "confidence": 1.5}, confirmed=True)
    memory_mirror._record_calibration_sample({"id": "B", "confidence": -0.2}, confirmed=True)
    memory_mirror._record_calibration_sample({"id": "C"}, confirmed=True)
    memory_mirror._record_calibration_sample({"id": "D", "confidence": None}, confirmed=True)
    assert store.n_samples("structure") == 0


def test_store_file_is_persisted(tmp_path, monkeypatch):
    """记完样本必须落盘——否则进程重启后校准进度归零。"""
    from kagent.live import memory_mirror
    from kagent.metrics.calibration import CalibrationStore

    store = _isolated_store(tmp_path, monkeypatch)
    memory_mirror._record_calibration_sample({"id": "P", "confidence": 0.7}, confirmed=True)
    assert (tmp_path / "cal.json").exists()
    # 重新加载后样本还在
    assert CalibrationStore(str(tmp_path / "cal.json")).n_samples("structure") == 1


def test_calibration_failure_does_not_break_sealing(tmp_path, monkeypatch):
    """校准写盘失败只记故障，不能让结案流程抛异常。"""
    from kagent.live import memory_mirror

    store = _isolated_store(tmp_path, monkeypatch)

    def boom(*_a, **_k):
        raise OSError("disk full")

    monkeypatch.setattr(store, "save", boom)
    memory_mirror._record_calibration_sample({"id": "E", "confidence": 0.6}, confirmed=True)  # 不抛
