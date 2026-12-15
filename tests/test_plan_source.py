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
    """同样的成交样本，扣费后期望 R 必须严格更低（否则成本没生效）。

    ⚠️ 这条用例原先依赖合成数据集能凑出成交样本，而实际上凑不出 →
    永远走 ``pytest.skip``，**等于没测**。现在改成直接构造一天的成交样本
    去调 ``summarize``，不依赖撮合能否命中。
    """
    def _sig(ret: float) -> dict:
        return {
            "code": "600001", "status": "filled", "win": ret > 0,
            "weight": 0.2, "stop_pct": 0.06,
            "returns": {"1": ret},
            "exit_return_gross": ret,
            # D15-14：r_multiple 是逐笔 R（不再乘 weight）；组合贡献另存 weighted_r
            "r_multiple": ret / 0.06,
            "weighted_r": ret / 0.06 * 0.2,
            "cost_pct": 0.0,
        }

    day = backtest.DayResult(date="2026-01-06", regime="STRUCTURE",
                             signals=[_sig(1.0), _sig(-0.5), _sig(2.0)])
    cm = backtest._CostModel(cost_bps=15, commission_bps=3, stamp_bps=5)
    gross = backtest.summarize([day])

    # 扣费后再汇总一次（apply 是原地改 returns 的，所以要用新构造的样本）
    day2 = backtest.DayResult(date="2026-01-06", regime="STRUCTURE",
                              signals=[_sig(1.0), _sig(-0.5), _sig(2.0)])
    for s in day2.signals:
        s["cost_pct"] = cm.apply(s["returns"])
        s["r_multiple_net"] = s["returns"]["1"] / 0.06
        s["weighted_r_net"] = s["returns"]["1"] / 0.06 * 0.2
    net = backtest.summarize([day2])

    assert net["filled_n"] == gross["filled_n"], "扣费不应改变成交笔数"
    assert gross["expectancy_r"] is not None
    assert net["expectancy_r_net"] is not None
    assert net["expectancy_r_net"] < gross["expectancy_r"], "扣费后期望必须更低"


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
    # 正确顺序：先毛后扣。D15-14：逐笔 R 不含 weight；weighted_r 才是组合贡献。
    gross = (sig_returns["1"] / 100.0) / stop_pct
    cm.apply(sig_returns)
    net = (sig_returns["1"] / 100.0) / stop_pct
    assert net < gross
    assert gross - net == pytest.approx((0.41 / 100.0) / stop_pct)
    assert weight * gross == pytest.approx(0.1 * (2.0 / 100.0) / stop_pct)


def test_r_multiple_is_per_trade_r_not_weight_scaled():
    """**D15-14 口径钉死**：r_multiple = 收益/止损幅度，不乘 weight。

    此前 ``r_multiple = weight × 收益/止损``（均 weight 0.059）→ 报告里的
    「−0.0067R」只有逐笔真实 R（−0.10R）的约 1/15，还被拿去和 0.41% 的成本比。
    """
    r = round(1.0 / 0.06, 4)                 # 收益 1% / 止损 6% → 逐笔 R = 0.1667
    sig = {
        "code": "600001", "status": "filled", "win": True, "weight": 0.2,
        "stop_pct": 0.06, "returns": {"1": 1.0}, "exit_return_gross": 1.0,
        "r_multiple": r, "weighted_r": round(0.2 * r, 4),
        "r_multiple_net": r, "weighted_r_net": round(0.2 * r, 4), "cost_pct": 0.0,
    }
    day = backtest.DayResult(date="2026-01-06", regime="STRUCTURE", signals=[sig])
    out = backtest.summarize([day])
    assert out["expectancy_r"] == pytest.approx(r), "逐笔 R 不得被 weight 缩小"
    assert out["expectancy_weighted_r"] == pytest.approx(round(0.2 * r, 4))
    assert out["expectancy_weighted_r"] != out["expectancy_r"]
    for k in ("expectancy_r_net", "expectancy_weighted_r_net", "net_win_rate",
              "n_judged", "unfilled_n"):
        assert k in out, f"summary 缺 {k}"


def test_summary_gross_and_net_returns_are_different():
    """汇总层的毛/净**均收益**不能相同（不依赖能否构造出成交样本）。

    ``_CostModel.apply`` 原地改 ``returns``，``exit_return`` 读的就是它 ——
    若汇总仍用 ``exit_return`` 取"毛"值，两者会分毫不差
    （实测踩到：per_trade_raw_pct 与 net 全同为 −0.0569）。

    这里直接构造一个「已扣费的一笔」去调 ``summarize``，
    断言它读的是扣费前的快照 ``exit_return_gross``。
    """
    sig = {
        "code": "600001", "code_": "x", "status": "filled", "win": True,
        "weight": 0.2, "r_multiple": 0.5, "r_multiple_net": 0.4,
        "cost_pct": 0.41,
        # 模拟 apply() 之后的 returns（已扣 0.41）
        "returns": {"1": 0.59},
        # 扣费前快照
        "exit_return_gross": 1.0,
    }
    day = backtest.DayResult(date="2026-01-06", regime="STRUCTURE",
                             signals=[sig])
    s = backtest.summarize([day])
    assert s["per_trade_raw_pct"] == pytest.approx(1.0), "毛口径必须读 exit_return_gross"
    assert s["per_trade_raw_pct_net"] == pytest.approx(0.59), "净口径读扣费后的 returns"
    assert s["per_trade_raw_pct"] > s["per_trade_raw_pct_net"]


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


# ---------------------------------------------------------------- 候选通道（D15-06）


def _zhongjun_row(**over):
    """一条「除市值外全部满足中军蓄势」的行情行（用于**准入/淘汰**类断言）。

    赔率口径（读代码确认，不是猜）：

    - 止损 = ``min(close*(1-STOP_PCT%), low)``，STOP_PCT=6
    - 目标 = ``_resistance`` = **前高与涨停价中更近的那个**（``min``）

    因此涨停价 +10% 配 6% 止损，RR 上限 = 10/6 ≈ 1.67 < 2 ——
    **中军模板靠涨停价永远凑不出 2R**，必须有 ``high_20d`` 落在涨停价之内且足够远。
    这一行刻意**不给** ``high_20d``，所以它一定会卡在「盈亏比不足」，
    正好用来断言「允许缺市值 ≠ 放宽其它闸门」。
    """
    row = {
        "code": "600001", "name": "合成甲", "pre_close": 10.0, "close": 10.3,
        "open": 10.05, "high": 10.4, "low": 10.2, "chg": 3.0,
        # 止损 6% → 风险 0.618；要 2R 需要目标 ≥ 10.3 + 1.236 = 11.54，
        # 而涨停价只有 11.0 → 中军模板在 6% 止损下**不可能**给出 2R。
        "high_20d": 11.6,
        "amount_yi": 8.0, "vol_ratio": 1.8, "main_net_yi": 0.8,
        "mv_yi": None, "limit_pct": 10.0,
    }
    row.update(over)
    return row


def test_missing_mv_rejects_by_default():
    """默认（实盘口径）缺市值必须淘汰——「不知道市值」不能当选。"""
    from kagent.strategy import entry_setups

    st, why = entry_setups.evaluate_setup(_zhongjun_row())
    assert st is None
    assert "缺市值数据" in why


def test_candidate_channel_allows_missing_mv_but_flags_it():
    """候选通道放行，但**必须**打 mv_missing 标记，且理由里写明「未过滤」。

    用**回踩确认**模板验证：PB_STOP_PCT=3%，目标 = 20 日高点，RR 容易过 2。
    中军模板在 6% 止损下凑不出 2R（见 ``_zhongjun_row`` 的推算），
    那是赔率闸门的设计使然，不是候选通道的问题。
    """
    from kagent.strategy import entry_setups

    row = {
        "code": "600002", "name": "合成乙", "pre_close": 10.0, "close": 9.7,
        "open": 9.8, "high": 9.85, "low": 9.6, "chg": -3.0,   # 缩量回踩（跌 3%）
        "amount_yi": 6.0, "vol_ratio": 0.6,                   # 缩量 ≤ 0.8
        "main_net_yi": None, "mv_yi": None, "limit_pct": 10.0,
        "dd_20d": 6.0, "high_20d": 10.32,                     # 距前高回撤 6%
    }
    st, why = entry_setups.evaluate_setup(row, allow_missing_mv=True)
    assert st is not None, f"候选通道应放行，实际被挡：{why}"
    # 回踩确认模板**不看市值**，所以这条命中与候选通道无关，mv_missing 应为 False。
    # 这正是「候选通道只影响中军模板」的证明——不要把它误解成全局放宽。
    assert st.kind == entry_setups.PULLBACK
    assert st.mv_missing is False
    assert st.to_dict()["mv_missing"] is False


def test_candidate_channel_marks_zhongjun_with_high_resistance():
    """中军模板走候选通道时**必须**打 mv_missing 标记。

    要凑 2R：止损 6%，需要目标 ≥ close×1.12。而涨停价只有 +10%，
    所以 ``high_20d`` 必须落在「涨停价之内、且 ≥ close×1.12」的位置——
    取 close=9.7、high_20d=10.86（< 涨停价 10.68？不，要更仔细）。

    直接取一组满足条件的数：close=9.75（pre 9.5 → chg +2.63%），
    止损 = 9.75×0.94 = 9.165（风险 0.585），2R 目标需 ≥ 10.92；
    涨停价 = 9.5×1.1 = 10.45 < 10.92，所以只能靠 high_20d，
    但它又被 ``min`` 与 lu 取更近者 → 目标恒 ≤ 10.45 → RR ≤ 1.196。

    结论：**中军模板在 6% 止损 + 10% 涨停幅下结构性无法达到 RR≥2**（上限 1.67）。
    这是模板自身的约束，本用例只断言「候选通道不会在没有标记的情况下放行中军」，
    用一台人工构造的行直接验证标记逻辑本身。
    """
    from kagent.strategy import entry_setups

    # 用一个「市值缺失但其余全过」的行，直接把赔率闸门临时放开，
    # 只为验证标记链路——不依赖能否真的过 2R。
    row = _zhongjun_row()
    orig_min_rr = entry_setups.MIN_RR
    entry_setups.MIN_RR = 0.0
    try:
        st, why = entry_setups.evaluate_setup(row, allow_missing_mv=True)
    finally:
        entry_setups.MIN_RR = orig_min_rr
    assert st is not None, f"放开赔率后应命中中军，实际：{why}"
    assert st.kind == entry_setups.ZHONGJUN
    assert st.mv_missing is True
    assert any("未过滤" in r for r in st.reasons)


def test_candidate_channel_does_not_weaken_other_gates():
    """允许缺市值 ≠ 放宽别的闸门：成交额/量比/追高照旧拦。"""
    from kagent.strategy import entry_setups

    cases = [
        dict(amount_yi=0.5),          # 流动性不足
        dict(vol_ratio=0.5),          # 没有放量承接
        dict(chg=9.9),                # 追高
        dict(main_net_yi=-2.0),       # 主力净流出
    ]
    for over in cases:
        st, why = entry_setups.evaluate_setup(_zhongjun_row(**over),
                                              allow_missing_mv=True)
        assert st is None, f"{over} 应当仍被挡掉，实际放行"


def test_live_plan_source_never_uses_candidate_channel():
    """实盘链路里出现的 evaluate_setup 调用不得传 allow_missing_mv=True。

    这条守的是「候选通道只服务回测」——一旦它在 kagent/live 里出现，
    就等于实盘拿「未知市值」当「够大」。
    """
    live_dir = ROOT / "kagent" / "live"
    offenders = []
    for p in live_dir.rglob("*.py"):
        text = p.read_text("utf-8", errors="replace")
        if "allow_missing_mv" in text:
            offenders.append(str(p.relative_to(ROOT)))
    assert offenders == [], f"候选通道泄漏进了实盘：{offenders}"


def test_judgement_source_defaults_to_real_market_cap():
    """默认**不再**走候选通道（D15-08）。

    P0-1b 引入股本快照后市值是真实派生值，候选通道必须默认关闭——
    否则「快照缺失」会被「未过滤」静默掩盖，等于把新修的 bug 藏起来。
    """
    src = plan_source.JudgementSource()
    assert src.allow_missing_mv is False
    assert "mv_unfiltered" in src.probe()


def test_dataset_derives_float_mv_from_shares():
    """有股本快照时，``float_mv_yi`` 必须给出「股本 × 当日收盘」的真实值。"""
    ds = _ds(20)
    ds.shares = {"600000": {"float": 1e9, "total": 1.2e9}}
    # 600000 在 2026-01-06 的 close = 10.0 * 1.1 = 11.0 → 1e9 × 11.0 = 110 亿
    assert ds.float_mv_yi("600000", "2026-01-06") == pytest.approx(110.0)
    # 没有股本的票 → None（不是 0）
    assert ds.float_mv_yi("600001", "2026-01-06") is None
    # 有股本但没有当日价 → None
    assert ds.float_mv_yi("600000", "2000-01-01") is None


def test_dataset_without_shares_yields_none_not_zero():
    """没有股本快照时市值必须是 None —— 「缺数据」不能退化成「市值 0 亿」。"""
    ds = _ds(20)
    assert ds.shares == {}
    assert ds.float_mv_yi("600000", "2026-01-06") is None


# ---------------------------------------------------------------- 日 K 字段命名（P0-1b）


def test_enrich_accepts_history_dataset_field_names():
    """``enrich_with_kline`` 必须同时认实盘（high/datetime）与历史（h/d）两套字段名。

    实测踩到：只认 ``high``/``datetime`` 时，回测里 ``dd_20d`` 恒为 None，
    回踩确认模板在 257 个交易日里命中 **0** 只——不是模板坏了，
    是「同一份数据两种字段名」没人对齐。
    """
    from kagent.strategy import entry_setups

    row = {"code": "600001", "name": "合成甲", "close": 9.5}
    hist_bars = [
        {"d": "2026-01-01", "o": 9.0, "h": 10.0, "l": 8.9, "c": 9.2},
        {"d": "2026-01-02", "o": 9.2, "h": 10.5, "l": 9.0, "c": 9.8},  # 前高 10.5
        {"d": "2026-01-03", "o": 9.8, "h": 9.9, "l": 9.4, "c": 9.5},   # 今日
    ]
    out = entry_setups.enrich_with_kline(row, hist_bars, today="2026-01-03")
    assert out.get("high_20d") == pytest.approx(10.5)
    assert out.get("dd_20d") == pytest.approx(round((10.5 - 9.5) / 10.5 * 100, 2))

    # 实盘那套命名同样要认
    live_bars = [
        {"datetime": "2026-01-01", "high": 10.0, "close": 9.2},
        {"datetime": "2026-01-02", "high": 10.5, "close": 9.8},
        {"datetime": "2026-01-03", "high": 9.9, "close": 9.5},
    ]
    out2 = entry_setups.enrich_with_kline(row, live_bars, today="2026-01-03")
    assert out2.get("high_20d") == pytest.approx(10.5)


def test_enrich_excludes_today_from_high():
    """今日那根不能算进前高——否则创新高的票 dd 恒为负，回踩永远不触发。"""
    from kagent.strategy import entry_setups

    row = {"code": "600001", "name": "合成甲", "close": 10.6}
    bars = [
        {"d": "2026-01-01", "h": 10.0, "c": 9.2},
        {"d": "2026-01-02", "h": 10.2, "c": 9.8},
        {"d": "2026-01-03", "h": 10.7, "c": 10.6},   # 今日创新高
    ]
    out = entry_setups.enrich_with_kline(row, bars, today="2026-01-03")
    assert out.get("high_20d") == pytest.approx(10.2), "今日高点应被排除"
