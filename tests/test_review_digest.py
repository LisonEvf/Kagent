"""历史复盘：复核 → 对比 → 变化 → 结论。

## 这组测试在保护什么

用户要求「复盘要回顾历史复盘…对历史复盘的数据也要复核，避免历史存档了错误的数据」。

实测发现历史档案确实有三类不可比问题，而且**如果不先复核，对比结论一定是错的**：

1. `structure` 字段恒为 null（落盘时没带上）→ "结构变没变"根本无从判断；
2. 11-27 平均置信 0.83，12-03 之后稳定在 0.45~0.55 → 这是**评分口径变了**，
   不是市场更没方向了，跨这段比较没有意义；
3. 同日同卡混着 trail（盘中瞬时）与 eod（日终），不分清会把瞬时值当结论。

所以这里的核心不是"算得对不对"，而是**该承认比不了的时候要承认**。
"""

from __future__ import annotations

import pytest

from kagent.live import review_digest as rd


def row(cid, conf, structure="", mode="eod", lines=None, as_of="2026-12-08"):
    return {"as_of": as_of, "card_id": cid, "confidence": conf,
            "structure": structure, "mode": mode, "main_line": lines or []}


# ---------------------------------------------------------------- 单日复核


def test_clean_day_passes():
    rows = [row(f"J{i}", 0.5, "情绪高潮") for i in range(5)]
    a = rd.audit_day("2026-12-08", rows)
    assert a.usable is True
    assert a.structure == "情绪高潮"
    assert a.issues == []


def test_missing_structure_is_flagged():
    """结构字段缺失必须报出来 —— 它是"变没变"的核心维度。"""
    rows = [row(f"J{i}", 0.5, "") for i in range(5)]
    a = rd.audit_day("2026-12-08", rows)
    assert a.usable is False
    assert any("结构字段缺失" in i for i in a.issues)


def test_too_few_cards_is_flagged():
    rows = [row("J1", 0.5, "震荡"), row("J2", 0.5, "震荡")]
    a = rd.audit_day("2026-12-08", rows)
    assert any("样本不足" in i for i in a.issues)
    assert a.usable is False


def test_inconsistent_structure_is_flagged():
    rows = [row(f"J{i}", 0.5, "情绪高潮" if i < 3 else "震荡") for i in range(5)]
    a = rd.audit_day("2026-12-08", rows)
    assert any("结构记录不一致" in i for i in a.issues)
    assert a.usable is False


def test_high_intraday_drift_is_flagged():
    """同一天同一卡置信度从 0.3 跳到 0.8 —— 那天的结论不稳定。"""
    rows = [row("J1", 0.3, "震荡", mode="trail"),
            row("J1", 0.8, "震荡", mode="trail"),
            row("J2", 0.5, "震荡"), row("J3", 0.5, "震荡")]
    a = rd.audit_day("2026-12-08", rows)
    assert a.confidence_drift == pytest.approx(0.5)
    assert any("漂移过大" in i for i in a.issues)
    assert a.usable is False, "5 张卡+结构齐全也不能抵消 drift>0.25"


def test_eod_preferred_over_trail_for_confidence():
    """置信度均值只取日终快照（eod），不把盘中瞬时值混进来。"""
    rows = [row("J1", 0.9, "震荡", mode="trail"),
            row("J1", 0.3, "震荡", mode="eod"),
            row("J2", 0.3, "震荡", mode="eod")]
    a = rd.audit_day("2026-12-08", rows)
    assert a.avg_confidence == pytest.approx(0.3)
    assert a.source_mode == "mixed"


def test_empty_day():
    a = rd.audit_day("2026-12-08", [])
    assert a.usable is False
    assert a.issues


# ---------------------------------------------------------------- 整体复核


def _by_day():
    return {
        "2026-11-27": [row(f"J{i}", 0.83, "") for i in range(5)],
        "2026-12-02": [row(f"J{i}", 0.55, "") for i in range(5)],
        "2026-12-03": [row(f"J{i}", 0.55, "") for i in range(5)],
    }


def test_regime_break_detected():
    """11-27 的 0.83 → 12-02 的 0.55 是口径断层，不是市场变化。"""
    res = rd.audit(_by_day())
    assert len(res["regime_breaks"]) == 1
    assert res["regime_breaks"][0]["from"] == "2026-11-27"
    assert "口径" in res["regime_breaks"][0]["note"]


def test_unusable_days_are_not_comparable():
    """复核不通过的日子保留在档案中，但不能进入可比基线/准确率分母。"""
    res = rd.audit(_by_day())
    assert res["comparable_days"] == []
    assert res["usable_days"] == []
    assert res["unusable_days"] == ["2026-11-27", "2026-12-02", "2026-12-03"]
    assert res["all_days"] == ["2026-11-27", "2026-12-02", "2026-12-03"]


def test_clean_day_is_comparable_and_settled_verdict_counts(monkeypatch):
    """只有无 issue 的干净日才进 comparable_days 和 verdict 分项。"""
    from kagent.live import review_settlement as rs

    monkeypatch.setattr(rs, "latest_settlements", lambda: {
        "2026-12-08": {"verdict": "partly", "summary": "部分偏差", "next_day": "2026-12-09"},
    })
    res = rd.audit({"2026-12-08": [row(f"J{i}", 0.5, "情绪高潮") for i in range(5)]})
    assert res["comparable_days"] == ["2026-12-08"]
    assert res["partly_days"] == ["2026-12-08"]
    assert [d["as_of"] for d in res["settled_days"]] == ["2026-12-08"]


def test_unusable_settlement_becomes_insufficient_evidence(monkeypatch):
    """有原始结算但数据复核失败（如 drift>0.25）→ 不能计入 hit/miss。"""
    from kagent.live import review_settlement as rs

    monkeypatch.setattr(rs, "latest_settlements", lambda: {
        "2026-12-08": {"verdict": "hit", "summary": "复盘成立", "next_day": "2026-12-09"},
    })
    rows = [row(f"J{i}", 0.5, "情绪高潮", mode="eod") for i in range(4)]
    rows += [row("J0", 0.9, "情绪高潮", mode="trail"),
             row("J1", 0.2, "情绪高潮", mode="trail")]
    res = rd.audit({"2026-12-08": rows})
    day = res["days"][0]
    assert day["usable"] is False
    assert day["verdict"] == "insufficient"
    assert day["raw_verdict"] == "hit"
    assert res["hit_days"] == [] and res["settled_days"] == []
    assert res["insufficient_days"] == ["2026-12-08"]
    assert res["raw_verdict_counts"]["hit"] == 1


def test_verdict_comes_from_settlement_not_field_check():
    """每天的 ``verdict`` 来自结算（次日实际），不是字段检查结论。

    没有结算记录时一律 ``unknown``（待结算），
    **不会因为字段齐全就标成"可信"**，也不会因为字段缺失就否定它。
    """
    res = rd.audit(_by_day())
    assert all(d["verdict"] == "unknown" for d in res["days"])
    assert all("尚未结算" in d["summary"] for d in res["days"])
    # 字段问题保留，但只作为"数据完好度"提示
    assert all("data_issues" in d for d in res["days"])


def test_summary_reports_settlement_progress():
    res = rd.audit(_by_day())
    s = res["summary"]
    assert "次日实际走势结算" in s
    assert "待结算" in s


# ---------------------------------------------------------------- 今日对比


def _today(**kw):
    base = {"as_of": "2026-12-09", "structure": "情绪高潮", "limit_up": 106,
            "up_ratio": 0.94, "amount_yi": 15686, "main_lines": ["芯片", "机器人"],
            "avg_confidence": 0.5}
    base.update(kw)
    return base


def _base(**kw):
    base = {"as_of": "2026-12-08", "structure": "情绪高潮", "limit_up": 106,
            "up_ratio": 0.94, "amount_yi": 15686, "main_lines": ["芯片", "机器人"],
            "avg_confidence": 0.5}
    base.update(kw)
    return base


def test_no_history():
    res = rd.compare(_today(), [])
    assert res["verdict"] == "无历史可比"
    assert res["insights"]


def test_all_same_is_continuation():
    res = rd.compare(_today(), [_base()])
    assert res["verdict"].startswith("延续")
    assert res["changed_count"] == 0
    assert any("按既有计划执行" in i for i in res["insights"])


def test_structure_change_is_flagged():
    res = rd.compare(_today(), [_base(structure="震荡")])
    # 只有结构变了 → 判"局部变化（市场结构）"，这是刻意的分级：
    # 单一维度变化和多维同时变化，该采取的动作力度不同。
    assert "变化" in res["verdict"]
    assert "市场结构" in res["verdict"]
    c = next(x for x in res["changes"] if x["dim"] == "structure")
    assert c["changed"] is True
    assert "震荡" in c["note"] and "情绪高潮" in c["note"]
    assert any("最需要改动作" in i for i in res["insights"])


def test_limit_up_expansion_needs_threshold():
    """涨停家数小波动不算变化（阈值 ≥max(10, 20%)）。"""
    res = rd.compare(_today(limit_up=112), [_base(limit_up=106)])
    c = next(x for x in res["changes"] if x["dim"] == "limit_up")
    assert c["changed"] is False          # +6 < 10

    res2 = rd.compare(_today(limit_up=140), [_base(limit_up=106)])
    c2 = next(x for x in res2["changes"] if x["dim"] == "limit_up")
    assert c2["changed"] is True


def test_amount_shrink_is_flagged():
    res = rd.compare(_today(amount_yi=11000), [_base(amount_yi=15686)])
    c = next(x for x in res["changes"] if x["dim"] == "amount")
    assert c["changed"] is True
    assert "缩量" in c["note"]
    assert any("存量博弈" in i for i in res["insights"])


def test_main_line_rotation_shows_enter_and_exit():
    res = rd.compare(_today(main_lines=["芯片", "固态电池"]),
                     [_base(main_lines=["芯片", "机器人"])])
    c = next(x for x in res["changes"] if x["dim"] == "main_lines")
    assert c["changed"] is True
    assert c["added"] == ["固态电池"]
    assert c["dropped"] == ["机器人"]
    assert any("主线换人" in i for i in res["insights"])


def test_different_line_taxonomies_are_not_compared():
    """**不同分类体系不能直接比。**

    实测踩到：历史存的是同花顺概念（人工智能/光刻机），今日是题材线
    （华虹宏力·华海诚科）。两套体系 name 不对 name，直接做集合差会得出
    "主线全部换人"的假结论——而实际可能只是换了叫法。
    """
    res = rd.compare(
        _today(main_lines=["华虹宏力·华海诚科"], main_line_source="theme_line"),
        [_base(main_lines=["人工智能", "光刻机"], main_line_source="concept")],
    )
    c = next(x for x in res["changes"] if x["dim"] == "main_lines")
    assert c["incomparable"] is True
    assert c["changed"] is False
    assert c["added"] == [] and c["dropped"] == []
    assert "不能判定为主线换人" in c["note"]


def test_same_taxonomy_still_compares():
    """同体系下正常比较（有交集就不是"完全不可比"）。"""
    res = rd.compare(
        _today(main_lines=["芯片", "固态电池"], main_line_source="theme_line"),
        [_base(main_lines=["芯片"], main_line_source="theme_line")],
    )
    c = next(x for x in res["changes"] if x["dim"] == "main_lines")
    assert c.get("incomparable") is not True
    assert c["added"] == ["固态电池"]


def test_missing_history_structure_is_incomparable_not_silent():
    """历史没存结构时，**明确标不可比**，而不是静默跳过让结论看起来完整。"""
    res = rd.compare(_today(), [_base(structure="")])
    c = next(x for x in res["changes"] if x["dim"] == "structure")
    assert c["incomparable"] is True
    assert c["changed"] is False
    assert "无法对比" in c["note"]
    assert "structure" in res["incomparable_dims"]
    assert any("历史缺失" in i for i in res["insights"])


def test_confidence_drop_warns_to_reduce_size():
    res = rd.compare(_today(avg_confidence=0.35), [_base(avg_confidence=0.55)])
    assert any("降低单笔仓位" in i for i in res["insights"])


def test_multiple_changes_verdict():
    res = rd.compare(_today(limit_up=140, amount_yi=11000), [_base()])
    assert res["verdict"] == "变化"
    assert res["changed_count"] >= 2


def _mr(*, breadth="narrow", sentiment="cooling", liquidity="contracting",
        mainline_style="observed"):
    return {"dimensions": {
        "breadth": {"state": breadth},
        "sentiment": {"state": sentiment},
        "liquidity": {"state": liquidity},
        "mainline_style": {"state": mainline_style},
    }}


def test_incomparable_does_not_claim_no_change_or_follow_plan():
    """不可比维度存在时，不能把“未检验”写成“均无显著变化/按既有计划执行”。"""
    res = rd.compare(
        _today(market_read=_mr(sentiment="unknown")),
        [_base(market_read=_mr())],
    )
    assert res["verdict"].startswith("延续")
    assert "market_read.sentiment" in res["incomparable_dims"]
    joined = " ".join(res["insights"])
    assert "按既有计划执行" not in joined
    assert "均无显著变化" not in joined
    assert "不可比" in joined
    assert "不能判定为“无显著变化”" in joined or "没有足够证据" in joined


def test_market_read_given_on_both_sides_is_compared():
    """today/base 都带 market_read 时，四维应真正进入 comparison（不是永远不可比）。"""
    res = rd.compare(
        _today(market_read=_mr(breadth="narrow")),
        [_base(market_read=_mr(breadth="broad"))],
    )
    dims = {c["dim"]: c for c in res["changes"]}
    assert dims["market_read.breadth"]["prev"] == "broad"
    assert dims["market_read.breadth"]["now"] == "narrow"
    assert dims["market_read.breadth"]["changed"] is True
    assert "market_read.breadth" not in res["incomparable_dims"]


def test_review_source_snapshot_keeps_market_read():
    """端到端还原今日快照时不能漏掉 market_read（本次 P0 的根因）。"""
    from kagent.live.api_review import review_source_snapshot

    mr = _mr()
    got = review_source_snapshot({
        "meta": {"trade_date": "2026-12-23"},
        "market": {"market_read": mr, "breadth": {"up": 1},
                   "liquidity": {}, "structure": {}, "theme_lines": {}},
    })
    assert got["market_read"] == mr
    assert got["as_of"] == "2026-12-23"


def test_audit_summary_counts_partly(monkeypatch):
    """15 个已结算日必须加总为 hit+partly+miss+changed，不能漏 partly。"""
    from kagent.live import review_settlement as rs

    monkeypatch.setattr(rs, "latest_settlements", lambda: {
        "2026-12-08": {"verdict": "partly", "summary": "部分偏差",
                       "next_day": "2026-12-09"},
    })
    res = rd.audit({"2026-12-08": [row(f"J{i}", 0.5, "情绪高潮") for i in range(5)]})
    assert res["partly_days"] == ["2026-12-08"]
    assert "部分偏差 1" in res["summary"]


def test_review_source_comparable_baseline_uses_audit_usable_days(monkeypatch):
    """review_source.build 的可比基线必须是 audit=usable 的日子；不能退回全部 digests。"""
    from kagent.live import review_source as rsrc

    clean = [row(f"J{i}", 0.5, "情绪高潮", as_of="2026-12-08") for i in range(5)]
    bad = [row(f"J{i}", 0.5, "", as_of="2026-12-09") for i in range(5)]
    monkeypatch.setattr(rsrc, "settle_all", lambda: {"ran": False})
    monkeypatch.setattr(rsrc, "_daily_summaries",
                        lambda: {"2026-12-08": clean, "2026-12-09": bad})
    out = rsrc.build()
    assert out["comparable_n"] == 1
    assert out["audit"]["comparable_days"] == ["2026-12-08"]
    assert out["audit"]["all_days"] == ["2026-12-08", "2026-12-09"]
    assert out["settlement_stats"]["sample_basis"] == "only_usable_days"


# ---------------------------------------------------------------- 转折点


def test_first_movers_finds_turning_points():
    hist = [
        {"as_of": "12-02", "structure": "震荡"},
        {"as_of": "12-03", "structure": "震荡"},
        {"as_of": "12-04", "structure": "情绪高潮"},
        {"as_of": "12-07", "structure": "情绪高潮"},
    ]
    assert rd.first_movers(hist, "structure") == ["12-04"]
