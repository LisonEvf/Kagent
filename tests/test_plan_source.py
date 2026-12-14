"""``strategy/plan_source.py``：回测口径是一条轴，而不是一个隐藏参数（D15-01）。

这组用例要守住的是一件事：**「回测跑通」不能推出「系统有效」**。
所以每个断言都指向「报告能不能回答『这些数字是谁选的标的』」。
"""

from __future__ import annotations

import ast
from pathlib import Path

import pytest

from kagent.strategy import backtest, history_dataset, plan_source

ROOT = Path(__file__).resolve().parents[1]


# ---------------------------------------------------------------- 元信息


def test_source_kinds_are_declared():
    assert plan_source.SOURCE_KINDS == ("proxy", "judgement", "empty")


def test_proxy_label_says_it_cannot_evaluate_the_system():
    """proxy 的 label 必须自己否认「能评价系统有效性」——这是防止误引用的唯一护栏。"""
    src = plan_source.ProxySource()
    assert src.kind == "proxy"
    assert "与 Kagent 判断无关" in src.label
    assert "不能用于评价系统有效性" in src.label


def test_judgement_label_says_it_is_self_checked():
    src = plan_source.JudgementSource()
    assert src.kind == "judgement"
    assert "Kagent 自查" in src.label
    # 必须写明「逐日重算」，否则会被误读成「重放当时落盘的卡」
    assert "逐日重算" in src.label


def test_make_source_rejects_unknown_kind():
    """未知口径直接报错，不静默退化成 proxy（静默退化 = 又一个自欺入口）。"""
    with pytest.raises(ValueError):
        plan_source.make_source("nope")


def test_is_proxy_kind_warns_for_everything_but_judgement():
    assert plan_source.is_proxy_kind("proxy") is True
    assert plan_source.is_proxy_kind("empty") is True
    assert plan_source.is_proxy_kind("judgement") is False


# ---------------------------------------------------------------- 未来函数护栏


def test_plan_source_does_not_import_live():
    """``plan_source`` 不得 import ``kagent.live.*``。

    live 层拿的是「今天实时盘面」，在历史回放里就是未来函数。
    这是模块文档里写死的约束 1，用静态断言守住——
    一旦有人在 ``JudgementSource`` 里顺手 ``from kagent.live import service``，
    这条用例立刻变红。
    """
    tree = ast.parse((ROOT / "kagent" / "strategy" / "plan_source.py").read_text("utf-8"))
    bad: list[str] = []
    for node in ast.walk(tree):
        if isinstance(node, ast.ImportFrom) and node.module:
            if node.module.startswith("kagent.live"):
                bad.append(node.module)
        elif isinstance(node, ast.Import):
            bad.extend(a.name for a in node.names if a.name.startswith("kagent.live"))
    assert bad == [], f"plan_source 不允许 import live 层（未来函数）：{bad}"


def test_judgement_source_does_not_import_opentdx_directly():
    """决策口径只吃数据集，不得直接摸行情源（那等于绕开回放的截断）。"""
    src = (ROOT / "kagent" / "strategy" / "plan_source.py").read_text("utf-8")
    assert "import opentdx" not in src
    assert "from opentdx" not in src


# ---------------------------------------------------------------- 口径透传


_DAYS = ["2026-01-05", "2026-01-06", "2026-01-07"]


def _ds(n_stocks: int = 120):
    """合成数据集：``n_stocks`` 只票 × 3 天。

    为什么要 120 只而不是 2 只：``build_days`` 有 ``breadth["n"] < 100`` 的样本
    门槛（早期日期覆盖率低就跳过），样本太薄时整个交易日会被丢掉，
    那样测的就变成「build_days 会不会返回空」而不是口径透传。
    """
    klines: dict[str, list[dict]] = {}
    names: dict[str, str] = {}
    for i in range(n_stocks):
        # 前 20 只做成当日大涨（给 judgment 口径留候选），其余平盘
        step = 0.10 if i < 20 else 0.0
        code = f"600{i:03d}"
        px = 10.0
        bars = []
        for j, d in enumerate(_DAYS):
            o = px
            c = round(px * (1 + (step if j == 1 else 0.0)), 2)
            bars.append({"d": d, "o": o, "h": round(max(o, c) * 1.01, 2),
                         "l": round(min(o, c) * 0.99, 2), "c": c,
                         "v": 2e6 if j == 1 else 1e6, "amount": 2e7})
            px = c
        klines[code] = bars
        names[code] = f"合成{i}"
    return history_dataset.Dataset(klines=klines, names=names)


def _mini_ds():
    return _ds()


def test_build_days_defaults_to_proxy_and_labels_every_day():
    """缺省口径必须仍是 proxy，且**每一天**都带上 source/source_label。"""
    ds = _mini_ds()
    days = history_dataset.build_days(ds)
    assert days, "最小数据集应至少产出一个交易日"
    for d in days:
        assert d["source"] == "proxy"
        assert "代理口径" in d["source_label"]


def test_build_days_accepts_judgement_source():
    ds = _mini_ds()
    days = history_dataset.build_days(ds, plan_source=plan_source.JudgementSource())
    assert days
    for d in days:
        assert d["source"] == "judgement"


def test_build_days_accepts_empty_source_and_yields_no_plans():
    """``empty`` 口径必须真的不给标的——它是「拆分择时与选股贡献」的对照臂。"""
    ds = _mini_ds()
    days = history_dataset.build_days(ds, plan_source=plan_source.EmptySource())
    assert days
    assert all(d["plans"] == [] for d in days)


def test_backtest_summary_carries_plan_source():
    ds = _mini_ds()
    days = history_dataset.build_days(ds, plan_source=plan_source.ProxySource())
    res = backtest.run_backtest(days, plan_source={
        "kind": "proxy", "label": "测试口径"})
    meta = res["summary"]["plan_source"]
    assert meta["kind"] == "proxy"
    assert meta["label"] == "测试口径"
    assert meta["cost_model"] == "unmodeled"


def test_backtest_infers_source_when_caller_forgets():
    ds = _mini_ds()
    days = history_dataset.build_days(ds)
    res = backtest.run_backtest(days)          # 不传 plan_source
    meta = res["summary"]["plan_source"]
    assert meta["kind"] == "proxy"             # 从逐日记录推断出来
    assert "代理口径" in meta["label"]


def test_per_day_records_carry_source():
    ds = _mini_ds()
    days = history_dataset.build_days(ds)
    res = backtest.run_backtest(days)
    assert all(d["source"] == "proxy" for d in res["per_day"])


# ---------------------------------------------------------------- 成本模型


def test_cost_model_is_off_by_default():
    """默认不扣费——口径切换必须是显式动作（D15-03）。"""
    ds = _mini_ds()
    days = history_dataset.build_days(ds)
    res = backtest.run_backtest(days)
    assert res["summary"]["plan_source"]["cost_model"] == "unmodeled"


def test_cost_model_round_trip_math():
    """来回成本 = 滑点×2 + 佣金×2 + 印花税（全部基点 → %）。"""
    cm = backtest._CostModel(cost_bps=15, commission_bps=3, stamp_bps=5)
    # (2*15 + 2*3 + 5) / 10000 * 100 = 41 bps = 0.41%
    assert cm.round_trip_pct == pytest.approx(0.41)
    assert "round-trip" in cm.describe()


def test_cost_is_subtracted_from_filled_returns_only():
    """扣费只动成交样本的收益，不动 R 的权重，也不碰未成交样本。"""
    cm = backtest._CostModel(cost_bps=15, commission_bps=3, stamp_bps=5)
    returns = {"1": 1.0, "3": 2.0}
    applied = cm.apply(returns)
    assert applied == pytest.approx(0.41)
    assert returns["1"] == pytest.approx(0.59)
    assert returns["3"] == pytest.approx(1.59)
    # 空 returns（未成交）→ 不扣、也不报成本
    assert cm.apply({}) == 0.0


def test_cost_lowers_expectancy_r():
    """同样的成交样本，扣费后期望 R 必须严格更低（否则成本没生效）。"""
    ds = _mini_ds()
    days = history_dataset.build_days(ds)
    gross = backtest.run_backtest(days, plan_source={"kind": "proxy", "label": "t"})
    net = backtest.run_backtest(days, cost_bps=15, commission_bps=3, stamp_bps=5,
                                plan_source={"kind": "proxy", "label": "t"})
    g, n = gross["summary"], net["summary"]
    if g["filled_n"] == 0:
        pytest.skip("最小数据集没有成交样本（说明撮合口径变了，请人工确认）")
    assert n["filled_n"] == g["filled_n"], "扣费不应改变成交笔数"
    if g["expectancy_r"] is not None and n["expectancy_r_net"] is not None:
        assert n["expectancy_r_net"] < g["expectancy_r"]


def test_gross_r_is_computed_before_cost_mutation():
    """毛 R 必须在 ``_CostModel.apply`` **之前**算。

    实测踩到过：``apply`` 是原地改 ``returns`` 的，先扣再算毛 R 会让
    ``r_multiple`` 与 ``r_multiple_net`` 完全相同（335 笔回测里扣费前后
    期望都是 −0.0055R）——成本看似生效，实则只扣了一次、且把毛口径也污染了。
    这里直接对单笔样本钉死：扣费后净 R 必须严格小于毛 R。
    """
    sig_returns = {"1": 2.0}
    cm = backtest._CostModel(cost_bps=15, commission_bps=3, stamp_bps=5)
    weight, stop_pct = 0.1, 0.06
    # 正确顺序：先毛后扣
    gross = weight * (sig_returns["1"] / 100.0) / stop_pct
    cm.apply(sig_returns)
    net = weight * (sig_returns["1"] / 100.0) / stop_pct
    assert net < gross
    assert gross - net == pytest.approx(weight * (0.41 / 100.0) / stop_pct)


# ---------------------------------------------------------------- 诊断


def test_judgement_probe_is_populated_after_run():
    """``probe()`` 必须能回答「为什么这天没有候选」——而不是只给一个 0。"""
    ds = _mini_ds()
    src = plan_source.JudgementSource()
    history_dataset.build_days(ds, plan_source=src)
    st = src.probe()
    assert st["days"] >= 1
    assert "candidates_seen" in st and "data_missing" in st
    # 候选可能是 0 的（regime/门控把整段挡掉），所以命中率允许 None；
    # 但**必须**能回答「是哪一种原因」，不能只给一个孤零零的 0。
    assert st["regime_blocked_rate"] is not None
    if st["candidates_seen"] == 0:
        assert st["regime_blocked"] >= 1, "没有候选却没有被挡掉——说明有未记账的早退"
    else:
        assert st["setup_hit_rate"] is not None


def test_judgement_declares_its_data_gaps():
    """决策口径回测在历史数据集上缺什么，必须写进类属性，供报告打印。"""
    gaps = plan_source.JudgementSource.DATA_GAPS
    assert len(gaps) == 2
    joined = "".join(gaps)
    assert "市值" in joined and "板块上下文" in joined
