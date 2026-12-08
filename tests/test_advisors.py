"""顾问系统：预置参数包 + 主 Agent 挂载 + 全留痕。

## 这组测试在保护什么

用户明确要求「顾问是预置配置而非自动生成代码」。这不是技术保守，而是**可追责**：

如果 LLM 能现场生成新的 Agent 逻辑，"今天为什么把仓位压到 20%" 就无法回答——
它可能来自一段昨天才被写出来、没人读过的代码。反过来，从**封闭的预置集合**里
选一个，选错了可以归因、可以改回去、可以查是哪天谁挂的、为什么。

所以这里钉死：
1. 可选顾问是**封闭集合**，不存在"动态创建"的入口；
2. 挂载**必须写原因**，并进审计；
3. 顾问偏好是**乘数**，叠加在复盘学到的权重之上，不覆盖它。
"""

from __future__ import annotations

import pytest

from kagent.agents import advisors as adv
from kagent.strategy import factor_weights as fw


@pytest.fixture(autouse=True)
def _isolate(tmp_path, monkeypatch):
    monkeypatch.setenv("KAGENT_ADVISOR_PATH", str(tmp_path / "advisor.json"))
    monkeypatch.setenv("KAGENT_ADVISOR_AUDIT", str(tmp_path / "advisor_audit.jsonl"))
    monkeypatch.setenv("KAGENT_FACTOR_WEIGHTS_PATH", str(tmp_path / "w.json"))
    monkeypatch.setenv("KAGENT_FACTOR_WEIGHTS_AUDIT", str(tmp_path / "wa.jsonl"))
    yield


# ---------------------------------------------------------------- 预置集合


def test_advisors_are_a_closed_preset_set():
    """可选顾问是封闭集合 —— 没有"动态创建顾问"的入口。"""
    ids = {a["id"] for a in adv.list_all()}
    assert ids == {"theme", "trend", "rebound", "neutral"}


def test_every_advisor_has_complete_config():
    for a in adv.ADVISORS.values():
        assert a.name and a.summary
        assert a.regime_fit, f"{a.id} 没有适配的市场状态"
        assert a.to_dict()["weight_bias"] == dict(a.weight_bias)


def test_advisor_weight_bias_covers_known_factors():
    """顾问只能偏好已知因子，拼错的名字会被静默忽略——所以这里直接断言。"""
    for a in adv.ADVISORS.values():
        for k in a.weight_bias:
            assert k in fw.BASELINE, f"{a.id} 的 weight_bias 含未知因子 {k}"


def test_unknown_advisor_id_raises():
    with pytest.raises(KeyError):
        adv.mount("llm_generated_agent", reason="幻觉出来的顾问")


# ---------------------------------------------------------------- 推荐


@pytest.mark.parametrize("state,expect", [
    ("STRUCTURE", "theme"),
    ("TREND", "trend"),
    ("DEFENSE", "rebound"),
    ("ROTATION", "neutral"),
    ("DATA_MISSING", "neutral"),
    ("UNKNOWN_STATE", "neutral"),   # 不认识的状态 → 保守
])
def test_recommend_by_regime(state, expect):
    assert adv.recommend(state).id == expect


def test_recommend_does_not_mount():
    """推荐不等于挂载 —— 主 Agent 只能建议，不能自己改配置。"""
    adv.recommend("STRUCTURE")
    assert adv.current_id() == ""


# ---------------------------------------------------------------- 挂载


def test_default_when_nothing_mounted():
    assert adv.current_id() == ""
    assert adv.current().id == adv.DEFAULT_ADVISOR


def test_mount_requires_reason():
    with pytest.raises(TypeError):
        adv.mount("theme")            # type: ignore[call-arg]


def test_mount_and_audit():
    a = adv.mount("trend", reason="板块同步、方向明确")
    assert a.id == "trend"
    assert adv.current_id() == "trend"
    h = adv.history()
    assert h and h[-1]["action"] == "mount"
    assert h[-1]["to"] == "trend"
    assert "板块同步" in h[-1]["reason"]


def test_unmount_back_to_default():
    adv.mount("theme", reason="有梯队")
    adv.unmount(reason="梯队散了")
    assert adv.current_id() == ""
    assert adv.current().id == adv.DEFAULT_ADVISOR
    assert adv.history()[-1]["action"] == "unmount"


def test_switch_between_advisors_is_audited():
    adv.mount("theme", reason="有梯队")
    adv.mount("rebound", reason="恐慌出清")
    h = adv.history()
    assert h[-1]["from"] == "theme" and h[-1]["to"] == "rebound"


# ---------------------------------------------------------------- 权重叠加


def test_weight_bias_is_multiplier_not_override():
    """顾问偏好是**乘数**：不能覆盖掉复盘学到的权重调整。"""
    fw.apply({"streak_max": 0.30}, reason="复盘学习：连板高度更重要")
    base = fw.current()
    biased = adv.apply_weight_bias(base, "theme")
    # theme 顾问把 streak_max 乘 1.8 → 占比应相对提高
    assert biased["streak_max"] > base["streak_max"] * 0.9
    assert sum(biased.values()) == pytest.approx(1.0, abs=1e-3)


def test_neutral_advisor_keeps_base_weights():
    base = fw.current()
    assert adv.apply_weight_bias(base, "neutral") == pytest.approx(base, abs=1e-6)


def test_theme_advisor_emphasizes_streak():
    base = dict(fw.BASELINE)
    biased = adv.apply_weight_bias(base, "theme")
    assert biased["streak_max"] > base["streak_max"]
    assert biased["persist_ratio"] < base["persist_ratio"]


def test_trend_advisor_emphasizes_persistence():
    base = dict(fw.BASELINE)
    biased = adv.apply_weight_bias(base, "trend")
    assert biased["persist_ratio"] > base["persist_ratio"]
    assert biased["streak_max"] < base["streak_max"]


def test_rebound_advisor_is_conservative():
    """超跌反弹是防御市里**唯一**允许小仓试错的模式 → 仓位系数 0.5。"""
    a = adv.ADVISORS["rebound"]
    assert a.position_factor <= 0.5
    assert a.entry_tightness >= 1.0      # 更严


def test_resolve_returns_single_source_of_truth():
    adv.mount("theme", reason="有梯队")
    r = adv.resolve()
    assert r["mounted"] is True
    assert r["advisor"]["id"] == "theme"
    assert r["reason"] == "有梯队"
    assert r["effective_weights"] and r["base_weights"]
    assert r["position_factor"] == adv.ADVISORS["theme"].position_factor


def test_resolve_without_mount_uses_default():
    r = adv.resolve()
    assert r["mounted"] is False
    assert r["advisor"]["id"] == adv.DEFAULT_ADVISOR


# ---------------------------------------------------------------- regime 集成


def test_regime_applies_advisor_bias(monkeypatch):
    """regime 必须把顾问偏好叠加上去（否则挂载顾问等于没生效）。"""
    from kagent.strategy import regime as rg

    captured = {}

    def fake_bias(base, aid=""):
        captured["called"] = True
        return dict(base)

    monkeypatch.setattr(adv, "apply_weight_bias", fake_bias)
    rg.classify_regime(persist_ratio=0.6, concentration=0.5, streak_max=3,
                       dominance=0.3, breadth={"limit_up": 50, "up_ratio": 0.6})
    assert captured.get("called"), "regime 没有应用顾问偏好"