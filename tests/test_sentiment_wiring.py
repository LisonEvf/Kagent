"""D14-03：把 ``analysis/`` 零引用模块接入生产的正确性。

## 这个文件守的是「静默失效」

两个模块本身写得没错，接错的是**单位**与**缺失**：

- 快照 ``fail_rate`` 是 0-1 小数，而 ``sentiment_cycle`` 按 ``%`` 判（``> 40``）。
  直接接进去 → 三条判据全失效 → **永远兜底 cooling（退潮）**。
  不报错、有输出、结论恒定，这是最危险的一种错。
- ``streak_max`` 此前恒缺失 → ``_check_hot`` 的 ``>= 5`` 永不成立。

因此用例分三类：单位归一、证据不足不判定、真实数据形态。
"""

from __future__ import annotations

import pytest

from kagent.analysis.sector_rotation import RotationSignal, track_sector_rotation
from kagent.live import sentiment_wiring


def _snap(**breadth) -> dict:
    base = {
        "promotion_rate": 30.0,   # %
        "loss_effect": 1.0,       # %
        "fail_rate": 0.20,        # 0-1
        "up_ratio": 0.55,         # 0-1
        "n": 5000, "up": 2750, "down": 2250,
        "limit_up": 50, "limit_down": 10,
    }
    base.update(breadth)
    return {"breadth": base, "streak_max": 3}


# ---------------------------------------------------------------- 单位归一

def test_fail_rate_is_converted_from_fraction_to_percent():
    """0.20 → 20.0。若不换算，「炸板率>25/40」两条判据永远不成立。"""
    out = sentiment_wiring.build_sentiment(_snap(fail_rate=0.20))
    assert out["metrics"]["fail_rate"] == 20.0


def test_promotion_rate_is_not_double_converted():
    """promotion_rate 在快照里已是 %，不能再乘 100。"""
    out = sentiment_wiring.build_sentiment(_snap(promotion_rate=55.0))
    assert out["metrics"]["promotion_rate"] == 55.0


def test_loss_effect_is_not_double_converted():
    out = sentiment_wiring.build_sentiment(_snap(loss_effect=4.5))
    assert out["metrics"]["loss_effect"] == 4.5


def test_up_ratio_stays_a_fraction():
    """up_ratio 是 0-1 比例，模块也按 0-1 判，不能换算。"""
    out = sentiment_wiring.build_sentiment(_snap(up_ratio=0.72))
    assert out["metrics"]["breadth_ratio"] == 0.72


def test_high_fail_rate_now_actually_triggers():
    """回归：炸板率 46.74% 必须能触发 overheat，而不是恒落 cooling。"""
    out = sentiment_wiring.build_sentiment(_snap(fail_rate=0.4674))
    assert out["metrics"]["fail_rate"] == 46.74
    assert out["phase"] == "overheat"


def test_hot_requires_consecutive_boards_having_real_value():
    """连板高度参与判定：给了 6 才可能 hot。"""
    out = sentiment_wiring.build_sentiment(
        {"breadth": {"promotion_rate": 60.0, "loss_effect": 0.5,
                     "fail_rate": 0.10, "up_ratio": 0.70}, "streak_max": 6})
    assert out["phase"] == "hot"


# ---------------------------------------------------------------- 证据不足

@pytest.mark.parametrize("missing_key", ["promotion_rate", "loss_effect", "fail_rate", "up_ratio"])
def test_missing_metric_does_not_fall_back_to_cooling(missing_key):
    """缺任一关键指标 → 不判定，**绝不落进 cooling 兜底**。

    「没样本」被读成「退潮」就是编造结论，与 fail_rate 同一原则。
    """
    snap = _snap()
    snap["breadth"][missing_key] = None
    out = sentiment_wiring.build_sentiment(snap)
    assert out["available"] is False
    assert out["phase"] is None
    assert missing_key in out["missing"]
    assert out["stage_level"] is None


def test_missing_streak_max_is_not_zero():
    """streak_max 缺失不能当 0——0 会让 `>=5` 判据安静地假。"""
    snap = _snap()
    snap["streak_max"] = None
    out = sentiment_wiring.build_sentiment(snap)
    assert out["available"] is False
    assert "streak_max" in out["missing"]


def test_limit_down_seal_absence_is_disclosed():
    """跌停封单强度数据源不提供 → 必须如实标注 degraded，而不是假装算过。"""
    out = sentiment_wiring.build_sentiment(_snap())
    assert out["available"] is True
    assert "limit_down_seal" in out["degraded"]
    assert out["metrics"]["limit_down_seal"] is None, "缺数据不能填 0"


def test_missing_seal_cannot_silently_disable_promotion_overheat_branch():
    """W4：promotion>70 时，缺 limit_down_seal 使 overheat 条件 unavailable → unknown。"""
    out = sentiment_wiring.build_sentiment(_snap(promotion_rate=80.0))
    assert out["conditions"]["overheat"] == "unavailable"
    assert out["phase"] == "unknown"
    assert out["stage_level"] is None


def test_no_explicit_condition_is_unknown_not_cooling():
    """所有条件都不命中 → unknown；不能默认 cooling。"""
    out = sentiment_wiring.build_sentiment(_snap(promotion_rate=45.0, fail_rate=0.10,
                                                 up_ratio=0.55, loss_effect=0.0))
    assert out["available"] is True
    assert out["phase"] == "unknown"
    assert out["stage_level"] is None


def test_empty_breadth_is_unavailable_not_cooling():
    out = sentiment_wiring.build_sentiment({"breadth": {}, "streak_max": None})
    assert out["available"] is False
    assert out["phase"] is None


# ---------------------------------------------------------------- 板块轮动

def test_rotation_detects_continuity():
    today = [{"name": n, "chg": 1.0, "chg_source": "tdx"}
             for n in ["AI", "半导体", "储能", "光伏", "锂电"]]
    prev = [{"name": n, "chg": 1.0} for n in ["AI", "半导体", "储能", "光伏", "锂电"]]
    sig = track_sector_rotation(today, prev)
    assert sig.continuity == 1.0
    assert sig.rotation_direction == "收敛"


def test_rotation_detects_full_switch():
    today = [{"name": n, "chg": 1.0, "chg_source": "tdx"} for n in ["A", "B", "C", "D", "E"]]
    prev = [{"name": n, "chg": 1.0} for n in ["V", "W", "X", "Y", "Z"]]
    sig = track_sector_rotation(today, prev)
    assert sig.continuity == 0.0
    assert sig.rotation_direction == "切换"
    assert set(sig.new_entries) == set("ABCDE")
    assert set(sig.exits) == set("VWXYZ")


def test_rotation_without_history_is_not_a_false_switch():
    """首次运行无昨日榜：可以给出"切换"，但 yesterday_leaders 必须为空。

    这不是错，是「还没有可比对象」——用例锁住它不冒充成"真的全换了"。
    """
    today = [{"name": "A", "chg": 2.0, "chg_source": "tdx"}]
    sig = track_sector_rotation(today, [])
    assert sig.yesterday_leaders == []
    assert sig.exits == []


def test_rotation_tracking_roundtrip():
    rot = {"tracking": RotationSignal(today_leaders=["A"], continuity=0.0,
                                      rotation_direction="切换").model_dump()}
    back = sentiment_wiring.rotation_tracking(rot)
    assert back is not None and back.today_leaders == ["A"]


def test_rotation_tracking_handles_missing():
    assert sentiment_wiring.rotation_tracking(None) is None
    assert sentiment_wiring.rotation_tracking({"tracking": None}) is None
