"""区间证据进入决策的判定与边界（P2-1）。

## 这个模块存在的理由

``entered_kagent`` 以前在 ``scanner_core/iv_backend.py:460`` **硬编码为 False**，
四个交易日 197,253 条命中里 100% 是 False，而决策侧从来没有读过区间命中。
README 把区间扫描当「判断力」卖，它对判断的贡献恒为零。

这里要保证三件事：

1. **白名单**：不是所有规则都该进决策（描述性规则进了就是噪声）；
2. **不越闸门**：区间证据只影响得分/排序，不能让不合格的票变合格（plan §0）；
3. **能统计**：``entered_kagent`` 必须真的被写对，而不是又一个恒 False 的字段。
"""

from __future__ import annotations


from kagent.live.iv_evidence import (
    DECISION_RULES,
    admitted,
    mark_entered,
    summarize_hits,
)


# ---------------------------------------------------------------- 白名单


def test_only_whitelisted_rules_are_admitted():
    assert admitted("6★")
    assert admitted("2★")
    assert not admitted("99"), "未知规则不得进入决策"
    assert not admitted(""), "空 rule_id 不得进入决策"


def test_whitelist_is_documented():
    """白名单里每条都要有中文说明——没有说明的规则就是没人审过的规则。"""
    for rid, desc in DECISION_RULES.items():
        assert desc.strip(), f"{rid} 缺说明"


# ---------------------------------------------------------------- 汇总


def test_bullish_rules_produce_positive_score():
    """``5★ 放量上涨`` 是**唯一**三天超额全正的规则（校准后权重 +0.6）。"""
    ev = summarize_hits("600001", [
        {"rule_id": "5★", "rule_name": "放量上涨", "evidence_level": "M1", "strength": 0.9,
         "iv_code": "O1"},
        {"rule_id": "20", "rule_name": "缩量不跌", "evidence_level": "M1", "strength": 0.8,
         "iv_code": "O2"},
    ])
    assert ev.score > 0
    assert ev.verdict == "bullish"
    assert ev.entered is True
    assert len(ev.hits) == 2


def test_bearish_rules_produce_negative_score():
    """``16 放量突破后缩量回踩`` 校准后翻为负向（实测三天全部跑输）。

    注意：单条规则分数为负，但**落进了中性带**——这是刻意的。
    校准只基于 4 个交易日，翻转后的权重被压到 ±0.4，
    单条弱证据不该单独把结论推到 bearish（那等于让 4 天的数据说了算）。
    """
    ev = summarize_hits("600002", [
        {"rule_id": "16", "rule_name": "放量突破后缩量回踩", "evidence_level": "M1",
         "strength": 0.95, "iv_code": "O2"},
    ])
    assert ev.score < 0, "方向应为负（实测三天全部跑输）"
    assert ev.verdict == "neutral", "单条弱证据不该跨进 bearish"


def test_stacked_bearish_rules_do_reach_bearish():
    """多条同向弱证据叠加后，才应该跨进 bearish。"""
    ev = summarize_hits("600002", [
        {"rule_id": "16", "evidence_level": "M1", "strength": 1.0, "iv_code": "O2"},
        {"rule_id": "1★", "evidence_level": "M1", "strength": 1.0, "iv_code": "O3"},
    ])
    assert ev.score < -0.5
    assert ev.verdict == "bearish"


def test_neutral_rule_produces_no_evidence():
    """``38 对倒量`` 方向分为 0 → 参与判定但不产出方向证据。

    （旧版这条用例拿 ``20`` 当例子，是因为我一开始把 ``20`` 记成了「区间震荡」；
    落盘数据显示 ``20`` 实为「缩量不跌」、方向 +0.3，所以例子换成真正中性的 ``38``。）
    """
    ev = summarize_hits("600003", [
        {"rule_id": "38", "rule_name": "对倒量", "evidence_level": "M1", "strength": 1.0},
    ])
    assert ev.considered == 1        # 参与了判定
    assert ev.hits == []             # 但没有产出方向证据
    assert ev.entered is False


def test_weak_positive_rule_still_counts_as_evidence():
    """``20 缩量不跌`` 方向 +0.3 → 属于弱正证据，不算"没证据"。"""
    ev = summarize_hits("600008", [
        {"rule_id": "20", "rule_name": "缩量不跌", "evidence_level": "M1", "strength": 1.0},
    ])
    assert ev.score > 0
    assert ev.entered is True
    assert ev.verdict == "neutral"      # 弱正 → 中性带（±0.5 内）


def test_non_whitelisted_rules_are_ignored():
    ev = summarize_hits("600004", [
        {"rule_id": "3★", "rule_name": "未审规则", "evidence_level": "M1", "strength": 1.0},
    ])
    assert ev.considered == 0
    assert ev.entered is False


def test_evidence_level_changes_weight():
    """M1 比 M2 更硬，同样强度的 M1 得分应更高。"""
    a = summarize_hits("x", [{"rule_id": "6★", "evidence_level": "M1", "strength": 0.5}])
    b = summarize_hits("x", [{"rule_id": "6★", "evidence_level": "M2", "strength": 0.5}])
    assert a.score > b.score


def test_same_direction_pileup_is_capped():
    """同向刷分保护：最多取 MAX_CONTRIB 条，超出不继续加分。"""
    many = [{"rule_id": "6★", "evidence_level": "M1", "strength": 1.0} for _ in range(10)]
    ev = summarize_hits("600005", many)
    one = summarize_hits("600005", [{"rule_id": "6★", "evidence_level": "M1", "strength": 1.0}])
    assert ev.score <= one.score * 3 + 1e-6


def test_conflicting_evidence_lands_neutral():
    ev = summarize_hits("600006", [
        {"rule_id": "6★", "evidence_level": "M1", "strength": 0.5},   # +
        {"rule_id": "2★", "evidence_level": "M1", "strength": 0.5},   # −
    ])
    assert abs(ev.score) < 0.5
    assert ev.verdict == "neutral"


def test_empty_hits():
    ev = summarize_hits("600007", [])
    assert ev.entered is False
    assert ev.score == 0.0
    assert ev.reason() == ""


def test_reason_mentions_rules():
    ev = summarize_hits("x", [{"rule_id": "5★", "rule_name": "放量上涨",
                               "evidence_level": "M1", "strength": 0.9, "iv_code": "O1"}])
    r = ev.reason()
    assert "放量上涨" in r and "bullish" in r


def test_direction_table_is_backed_by_calibration():
    """方向表必须有数据背书，不能只靠语义。

    校准脚本（``scripts/calibrate_iv_rules.py``）在 4 个真实交易日上发现
    **6/10 条规则的方向与语义相反**，其中 4 条三天全一致。这里断言：

    1. ``SEMANTIC_SIGN``（纯语义）与 ``_RULE_SIGN``（实测校准后）**确实不同** ——
       如果两者完全相同，说明有人把校准结果悄悄改回"看起来合理"的样子；
    2. 被翻转的那几条权重必须**更弱**（≤0.5），因为样本只有 4 天，不是定论。
    """
    from kagent.live.iv_evidence import SEMANTIC_SIGN, _RULE_SIGN

    flipped = [rid for rid in SEMANTIC_SIGN
               if SEMANTIC_SIGN[rid] != 0 and _RULE_SIGN.get(rid, 0) != 0
               and (SEMANTIC_SIGN[rid] > 0) != (_RULE_SIGN.get(rid, 0) > 0)]
    assert len(flipped) >= 3, f"校准后应有至少 3 条规则被翻转，实际 {flipped}"
    for rid in flipped:
        assert abs(_RULE_SIGN[rid]) <= 0.5, (
            f"{rid} 被翻转后权重应保守（≤0.5），实际 {_RULE_SIGN[rid]}")


def test_score_thresholds_stay_neutral_for_weak_evidence():
    """弱证据（校准后大多 ≤0.4）不应该轻易跨进 bullish/bearish。"""
    ev = summarize_hits("x", [{"rule_id": "20", "evidence_level": "M1",
                               "strength": 1.0, "iv_code": "O1"}])
    assert ev.verdict == "neutral"


# ---------------------------------------------------------------- 落库回写


def test_mark_entered_sets_flag_only_for_adopted_codes():
    hits = [
        {"sym": "SZ.600001", "rule_id": "6★"},
        {"sym": "SZ.600001", "rule_id": "99"},      # 非白名单 → 即使票被采用也不标
        {"sym": "SZ.600002", "rule_id": "6★"},      # 票没被采用 → False
    ]
    out = mark_entered(hits, {"600001"})
    assert out[0]["entered_kagent"] is True
    assert out[1]["entered_kagent"] is False
    assert out[2]["entered_kagent"] is False


def test_mark_entered_handles_symbol_key_format():
    """``symbol_key`` 形式（``SH.600001``）也要能识别。"""
    out = mark_entered([{"symbol_key": "SH.600001", "rule_id": "6★"}], {"600001"})
    assert out[0]["entered_kagent"] is True


# ---------------------------------------------------------------- 不越闸门


def test_iv_evidence_does_not_change_admission():
    """**核心边界**：区间证据只叠分，不改变准入。

    plan §0 硬约束：衍生信号只做交叉验证，不进入触发条件。
    这里用一只「成交额不足」的票验证——即使区间证据拉满，仍应被淘汰。
    """
    from kagent.strategy import entry_setups

    row = {
        "code": "600001", "name": "合成甲", "pre_close": 10.0, "close": 10.3,
        "open": 10.05, "high": 10.4, "low": 10.2, "chg": 3.0,
        "amount_yi": 0.5,            # 流动性不足 → 必须淘汰
        "vol_ratio": 1.8, "main_net_yi": 0.8, "mv_yi": 100.0, "limit_pct": 10.0,
        "high_20d": 11.6,
    }
    strong_ev = {"entered": True, "score": 10.0, "verdict": "bullish",
                 "hits": [{"rule_id": "6★", "rule_name": "放量上攻"}]}
    st, why = entry_setups.evaluate_setup(row, iv_evidence=strong_ev)
    assert st is None, "区间证据不得让流动性不足的票变成可选"
    assert "成交额" in why


def test_iv_evidence_raises_score_when_candidate_is_valid(monkeypatch):
    """显式打开 IV_SCORE 后，正向证据应提高得分；负向证据应降低得分。

    W1 起默认关闭（H-004/H-005 未过）；本用例只保留旧数学行为的回归。
    """
    from kagent.strategy import entry_setups

    monkeypatch.setenv("KAGENT_IV_SCORE_ENABLED", "1")
    base = {
        "code": "600002", "name": "合成乙", "pre_close": 10.0, "close": 9.7,
        "open": 9.8, "high": 9.85, "low": 9.6, "chg": -3.0,
        "amount_yi": 6.0, "vol_ratio": 0.6,
        "main_net_yi": None, "mv_yi": None, "limit_pct": 10.0,
        "dd_20d": 6.0, "high_20d": 10.32,
    }
    plain, _ = entry_setups.evaluate_setup(base)
    assert plain is not None

    bull = {"entered": True, "score": 1.2, "verdict": "bullish",
            "hits": [{"rule_id": "1★", "rule_name": "缩量下跌"}]}
    bear = {"entered": True, "score": -1.2, "verdict": "bearish",
            "hits": [{"rule_id": "2★", "rule_name": "放量下跌"}]}
    up, up_why = entry_setups.evaluate_setup(base, iv_evidence=bull)
    down, down_why = entry_setups.evaluate_setup(base, iv_evidence=bear)
    assert up is not None and down is not None
    assert up.score > plain.score, f"正向证据应提高得分：{up.score} vs {plain.score}"
    assert down.score < plain.score, f"负向证据应降低得分：{down.score} vs {plain.score}"
    assert any("区间证据" in r for r in up.reasons), "理由里必须能看出凭什么加分"


def test_iv_evidence_score_delta_is_capped(monkeypatch):
    """证据再强也不能翻盘：加成有上限（默认 ±15 分）。"""
    from kagent.strategy.entry_setups import _with_iv_evidence

    monkeypatch.setenv("KAGENT_IV_SCORE_ENABLED", "1")
    huge = {"entered": True, "score": 100.0, "verdict": "bullish", "hits": []}
    score, _ = _with_iv_evidence(50.0, huge)
    assert score <= 65.0
    assert score >= 50.0


def test_iv_evidence_none_is_noop():
    from kagent.strategy.entry_setups import _with_iv_evidence

    score, txt = _with_iv_evidence(42.0, None)
    assert score == 42.0 and txt == ""
    # entered=False 的也一样不生效
    score2, txt2 = _with_iv_evidence(42.0, {"entered": False, "score": 5.0})
    assert score2 == 42.0 and txt2 == ""


# ---------------------------------------------------------------- 接线（D15-14）

def _hit(sym: str, rule_id: str, **kw) -> dict:
    base = {"hday": "2026-12-14", "iv_code": "O1", "sym": sym, "rule_id": rule_id,
            "rule_name": "", "evidence_level": "M1", "strength": 0.5,
            "direction": "bullish", "basis": "", "entered_kagent": False}
    base.update(kw)
    return base


def test_evidence_for_codes_reads_day_parquet(tmp_path, monkeypatch):
    """生产路径：从 var/iv 读当日命中 → 按票汇总出证据。"""
    monkeypatch.setenv("IV_OUT_DIR", str(tmp_path))
    from kagent.ivchannel import store
    from kagent.live import iv_evidence as ie

    ie.clear_cache()
    store.write_day("2026-12-14", [
        _hit("SZ.600001", "5★"),
        _hit("SZ.600002", "6★"),
        _hit("SZ.600003", "99"),          # 非白名单 → 不产证据
    ])
    ev = ie.evidence_for_codes(["600001", "600002", "600003"], "2026-12-14")
    assert set(ev) == {"600001", "600002"}
    assert ev["600001"]["entered"] is True and ev["600001"]["score"] > 0
    assert ie.evidence_for_codes(["600001"], "2099-01-01") == {}


def test_refresh_entered_kagent_writes_back(tmp_path, monkeypatch):
    """回写：被采用的票的白名单命中 → True；其余仍 False。"""
    monkeypatch.setenv("IV_OUT_DIR", str(tmp_path))
    from kagent.ivchannel import store
    from kagent.live import iv_evidence as ie

    ie.clear_cache()
    store.write_day("2026-12-14", [
        _hit("SZ.600001", "5★"),          # 有证据 → True
        _hit("SZ.600001", "99"),          # 非白名单 → False
        _hit("SZ.600002", "38"),          # 方向 0 → 不产证据 → False
    ])
    out = ie.refresh_entered_kagent("2026-12-14")
    assert out["total"] == 3 and out["entered"] == 1
    got = {r["rule_id"]: r["entered_kagent"] for r in store.read_day("2026-12-14")}
    assert got["5★"] is True and got["99"] is False and got["38"] is False


def test_setups_for_passes_iv_evidence_to_evaluate_setup(monkeypatch):
    """生产接线：``_setups_for`` 必须真的把 iv_evidence 传给 evaluate_setup。

    此前 ``evaluate_setup`` 有 iv_evidence 形参、有 8 处测试，但生产调用点
    一次都没传 —— 这就是 P2-1 上一版"已交付"的全部内容。
    """
    from kagent.live import api
    from kagent.live import iv_evidence as ie
    from kagent.strategy import entry_setups as es

    # W1 默认关闭；本用例验证的是显式打开时的旧接线仍然存在。
    monkeypatch.setenv("KAGENT_IV_SCORE_ENABLED", "1")
    calls: list[dict] = []

    def spy(row, **kw):
        calls.append({"code": row.get("code"), "kw": kw})
        return None, "stub"

    monkeypatch.setattr(es, "evaluate_setup", spy)
    monkeypatch.setattr(ie, "evidence_for_codes",
                        lambda codes, hday: {"600001": {
                            "entered": True, "score": 1.2, "verdict": "bullish",
                            "hits": [{"rule_id": "5★", "rule_name": "放量上涨"}]}})
    rows = [
        {"code": "600001", "name": "甲", "chg": 2.0, "amount": 3e8, "vol_ratio": 1.2},
        {"code": "600002", "name": "乙", "chg": 1.0, "amount": 1e8, "vol_ratio": 1.1},
    ]
    api._setups_for(rows, object(), [{"limit_ups": 3}], today="2026-12-14")
    assert calls, "evaluate_setup 未被调用"
    by = {c["code"]: c["kw"] for c in calls}
    assert by["600001"].get("iv_evidence") is not None
    assert by["600001"]["iv_evidence"]["score"] == 1.2
    assert by["600002"].get("iv_evidence") is None, "没有证据的票必须传 None（=无证据）"
