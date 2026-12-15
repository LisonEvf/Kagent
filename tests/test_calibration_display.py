"""校准闭环的展示层（P3-1）。

## 这条测试真正在守什么

计划的 P3-1 是「样本 ≥30 后，把 ``_card_confidence`` 从公式分改为**校准后概率**，
并在卡片上同时展示两者与差值；界面上必须显示「校准样本 n=xx」」。

**当前 n=5**，远不到 30。所以本轮的交付是「展示层 + 诚实的缺口说明」，
而不是「改用校准概率」。

这里最重要的一条是 ``test_insufficient_samples_do_not_fake_calibration``：
样本不足时必须 ``calibrated=None`` 且写出 n，**不能**悄悄返回原值 ——
那样界面上看起来"已校准"，实际是公式分套了个新名字。

复盘里的原话：「没有停止条件的自适应 = 准确地学会一个错误的策略」。
用 5 个样本拟合映射再拿去指导决策，就是那种情况。
"""

from __future__ import annotations

import pytest

from kagent.live.judgements_parts import scoring
from kagent.metrics.calibration import MIN_SAMPLES


# ---------------------------------------------------------------- 基本契约


def test_returns_all_required_fields():
    out = scoring._calibrated_confidence(0.62)
    for k in ("raw", "calibrated", "delta", "n", "sufficient", "note"):
        assert k in out, f"缺字段 {k}"
    assert out["raw"] == 0.62


def test_raw_is_preserved_verbatim():
    """公式分必须原样保留 —— 它是唯一"没有被拟合过"的数字。"""
    for raw in (0.30, 0.55, 0.90):
        assert scoring._calibrated_confidence(raw)["raw"] == raw


# ---------------------------------------------------------------- 核心：不冒充


def test_insufficient_samples_do_not_fake_calibration():
    """**核心**：样本不足时 calibrated 必须是 None，且 note 里写明 n。"""
    out = scoring._calibrated_confidence(0.62)
    if out["n"] < MIN_SAMPLES:
        assert out["calibrated"] is None, (
            "样本不足却给出了校准值 —— 等于用几个样本拟合出一条映射冒充校准")
        assert out["delta"] is None
        assert out["sufficient"] is False
        assert f"n={out['n']}" in out["note"], "界面必须显示校准样本 n=xx"
        assert "不足" in out["note"] or "暂不校准" in out["note"]


def test_sufficient_samples_produce_delta():
    """样本充足时应给出 calibrated 与 delta，且三者自洽。"""
    out = scoring._calibrated_confidence(0.62)
    if out["sufficient"]:
        assert out["calibrated"] is not None
        assert out["delta"] == pytest.approx(out["calibrated"] - out["raw"], abs=1e-3)


def test_note_always_present():
    """无论哪条分支，note 都不能为空 —— 否则界面上只剩一个数字，无从解释。"""
    out = scoring._calibrated_confidence(0.5)
    assert out["note"].strip()


# ---------------------------------------------------------------- 失败隔离


def test_calibration_failure_does_not_break_cards(monkeypatch):
    """校准层炸了也不能影响卡片生成（它只是增强信息）。"""
    import kagent.metrics.calibration as cal

    def boom(*a, **k):
        raise RuntimeError("校准库坏了")

    monkeypatch.setattr(cal.CalibrationStore, "n_samples", boom)
    out = scoring._calibrated_confidence(0.7)
    assert out["raw"] == 0.7
    assert out["calibrated"] is None
    assert "不可用" in out["note"]


# ---------------------------------------------------------------- 卡片挂载


def test_cards_carry_calibration_block():
    """4 张卡都要带上 confidence_calibration（计划要求界面同时展示两者）。"""
    from pathlib import Path
    import json

    from kagent.live.judgements_parts import cards

    root = Path(__file__).resolve().parents[1]
    p = root / "data" / "cache" / "live" / "market_snapshot.json"
    try:
        doc = json.loads(p.read_text(encoding="utf-8"))
        snap = doc.get("value") if isinstance(doc, dict) and "value" in doc else doc
    except (OSError, json.JSONDecodeError):
        pytest.skip("没有可用的实时快照")

    out = cards.build_judgements(snap, "2026-12-15")
    assert out, "应至少生成一张卡"
    for c in out:
        assert "confidence_calibration" in c, f"{c.get('id')} 缺校准信息"
        cc = c["confidence_calibration"]
        assert cc["raw"] == c["confidence"], "raw 必须等于卡片上的公式分"
        assert cc["note"], "必须能解释为什么是/不是校准值"


# ---------------------------------------------------------------- 参数不漂移


def test_min_samples_is_thirty():
    """门槛 30 是计划写死的；改它必须走 DECISIONS。"""
    assert MIN_SAMPLES == 30


# ---------------------------------------------------------------- 样本数必须来自真实文件

def test_n_is_read_from_the_calibration_file():
    """D15-14：``CalibrationStore()`` 不传 path 是空内存库 → 永远报 n=0。

    必须读 ``settings.calibration_store_path``（与 review.py/sentinel.py 同源），
    才能报出 data/calibration.json 里真实的 5 条。
    """
    import json
    from pathlib import Path

    from kagent.config import settings

    p = Path(settings.calibration_store_path)
    assert p.exists(), f"校准样本文件不存在：{p}"
    real = sum(len(v) for v in json.loads(p.read_text("utf-8")).get("samples", {}).values())
    out = scoring._calibrated_confidence(0.62)
    assert out["n"] == real, f"展示层报 n={out['n']}，文件里是 {real}"
    assert out["n"] > 0
