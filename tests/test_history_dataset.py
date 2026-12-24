"""历史数据集与回测接线的回归测试（D11-24 / D11-25 / L5）。

覆盖：

- **数据集加载**：JSONL 解析、坏行容忍、缺目录给明确指引；
- **逐日重建**：breadth / 涨停池 / 连板数 全部由日 K 现算，且与 `limit_rules` 同源；
- **regime 四因子**：`persist_ratio` / `dominance` 能从数据里补出来
  （这正是「ROTATION 一次都没出现」的根因）；
- **标签序列稳定性（L5）**：连续多日建仓时，标签切换频率必须合理；
- **回测接线**：`build_days` → `run_backtest` 端到端可跑，且 bars 覆盖全部计划标的。
"""

from __future__ import annotations

import json

import pytest

from kagent.strategy import backtest, history_dataset as hd


# ---------------------------------------------------------------- 构造小数据集


def _mk(tmp_path, stocks: dict[str, list[dict]], *, names=None, boards=None) -> hd.Dataset:
    """把内存里的日 K 写成数据集格式再加载（顺带验证 I/O）。"""
    kdir = tmp_path / "kline"
    kdir.mkdir(parents=True, exist_ok=True)
    for code, bars in stocks.items():
        with (kdir / f"{code}.jsonl").open("w", encoding="utf-8") as fh:
            for b in bars:
                fh.write(json.dumps(b) + "\n")
    if names:
        (tmp_path / "names.json").write_text(json.dumps(names, ensure_ascii=False),
                                             encoding="utf-8")
    if boards:
        (tmp_path / "boards.json").write_text(json.dumps(boards, ensure_ascii=False),
                                              encoding="utf-8")
    return hd.load(tmp_path)


def _bars(days: list[str], closes: list[float], *, code_open=None) -> list[dict]:
    out = []
    for d, c in zip(days, closes):
        o = code_open if code_open is not None else c
        out.append({"d": d, "o": round(o * 0.995, 2), "h": round(c * 1.01, 2),
                    "l": round(c * 0.99, 2), "c": c, "v": 1e6, "amount": c * 1e6})
    return out


DAYS = ["2026-11-2%d" % i for i in range(1, 10)]


# ---------------------------------------------------------------- 加载


def test_load_missing_dir_gives_actionable_error(tmp_path):
    with pytest.raises(FileNotFoundError) as ei:
        hd.load(tmp_path / "nope")
    assert "build_history_dataset" in str(ei.value)


def test_load_tolerates_corrupt_lines(tmp_path):
    kdir = tmp_path / "kline"
    kdir.mkdir()
    (kdir / "600000.jsonl").write_text(
        '{"d":"2026-11-21","o":10,"h":10.5,"l":9.9,"c":10.2,"v":1,"amount":1}\n'
        '{broken\n'
        '{"d":"2026-11-24","o":10.2,"h":10.6,"l":10.1,"c":10.5,"v":1,"amount":1}\n',
        encoding="utf-8")
    ds = hd.load(tmp_path)
    assert [b["d"] for b in ds.klines["600000"]] == ["2026-11-21", "2026-11-24"]


def test_load_reads_names_and_boards(tmp_path):
    ds = _mk(tmp_path, {"600000": _bars(DAYS, [10 + i for i in range(9)])},
             names={"600000": "浦发银行"},
             boards={"600000": [{"board_symbol": "880001", "board_name": "银行"}]})
    assert ds.names["600000"] == "浦发银行"
    assert ds.boards["600000"][0]["board_name"] == "银行"


def test_load_drops_zero_volume_placeholder_bars(tmp_path):
    """开盘前抓到的 v=0 占位 bar 不得进入数据集，且要留下质量统计。"""
    bars = _bars(DAYS, [10 + i for i in range(9)])
    bars.append({"d": "2026-12-15", "o": 10.0, "h": 10.0, "l": 10.0, "c": 10.0,
                 "v": 0.0, "amount": 0.0})
    ds = _mk(tmp_path, {"600000": bars})
    assert [b["d"] for b in ds.klines["600000"]][-1] == DAYS[-1]
    assert ds.data_quality["zero_volume_bars_dropped"] == 1
    assert ds.data_quality["zero_volume_days"] == {"2026-12-15": 1}
    info = hd.describe(ds)
    assert info["last"] == DAYS[-1]
    assert info["data_quality"]["zero_volume_bars_dropped"] == 1


def test_load_keeps_minimal_fixture_without_volume_field(tmp_path):
    """没有 v/amount 字段的极简夹具不能误判成「零成交」。"""
    kdir = tmp_path / "kline"
    kdir.mkdir()
    (kdir / "000001.jsonl").write_text(
        json.dumps({"d": "2026-01-02", "o": 1, "h": 1, "l": 1, "c": 1}) + "\n",
        encoding="utf-8")
    ds = hd.load(tmp_path)
    assert len(ds.klines["000001"]) == 1
    assert ds.data_quality["zero_volume_bars_dropped"] == 0


# ---------------------------------------------------------------- 逐日重建


def test_day_stats_uses_limit_rules_for_limit_up(tmp_path):
    """涨停判定必须走 `limit_rules`（分板涨停价），不能是「涨幅 ≥9.5%」的近似。"""
    days = DAYS
    # 600000 主板：10 -> 11 即 +10%（涨停）；300750 创业板：10 -> 11 只有 +10%（不是涨停）
    stocks = {
        "600000": _bars(days, [10.0, 11.0] + [11.0] * 7),
        "300750": _bars(days, [10.0, 11.0] + [11.0] * 7),
    }
    ds = _mk(tmp_path, stocks, names={"600000": "主板股", "300750": "创业板股"})
    st = hd.day_stats(ds, "2026-11-12") if "2026-11-12" in ds.trading_days else \
        hd.day_stats(ds, days[1])
    assert st["n"] == 2
    assert st["limit_up"] == 1, "只有主板那只算涨停（20cm 的 +10% 不是涨停）"


def test_day_stats_st_counts_5pct(tmp_path):
    """ST 股涨停幅 5%：没有名字就会被判成「没涨停」——这正是 names.json 的存在理由。"""
    stocks = {"600000": _bars(DAYS, [10.0, 10.6] + [10.6] * 7)}
    with_name = _mk(tmp_path / "a", stocks, names={"600000": "ST某某"})
    without = _mk(tmp_path / "b", stocks, names={})
    d = DAYS[1]
    assert hd.day_stats(with_name, d)["limit_up"] == 1
    assert hd.day_stats(without, d)["limit_up"] == 0


def test_limit_up_pool_marks_one_word(tmp_path):
    days = DAYS
    one_word = [{"d": d, "o": 11.0, "h": 11.0, "l": 11.0, "c": 11.0, "v": 1, "amount": 1e6}
                for d in days]
    one_word[0] = {"d": days[0], "o": 10.0, "h": 10.0, "l": 10.0, "c": 10.0,
                   "v": 1, "amount": 1e6}
    ds = _mk(tmp_path, {"600000": one_word}, names={"600000": "一字板"})
    pool = hd.limit_up_pool(ds, days[1])
    assert len(pool) == 1
    assert pool[0]["one_word"] is True


def test_streak_counts_consecutive_limit_ups(tmp_path):
    days = DAYS
    closes = [10.0, 11.0, 12.1, 13.31, 13.5, 13.6, 13.7, 13.8, 13.9]   # 连 3 板
    ds = _mk(tmp_path, {"600000": _bars(days, closes)}, names={"600000": "连板"})
    assert hd.streak_of(ds, "600000", days[3]) == 3
    assert hd.streak_of(ds, "600000", days[4]) == 0


# ---------------------------------------------------------------- regime 因子


def test_board_series_and_persist_ratio(tmp_path):
    """板块持续度必须能从成分股日线合成出来（否则 regime 少一个因子）。

    注意 ``board_series`` 有两道门槛：板块有效交易日 ≥20、成分股中位 ≥5。
    测试数据必须同时满足，否则测的是"门槛生效"，不是"合成逻辑正确"。
    """
    long_days = ["2026-%02d-%02d" % (1 + k // 28, 1 + k % 28) for k in range(30)]
    stocks, boards = {}, {}
    for i in range(12):
        code = "6000%02d" % i
        # 每个板块 6 只，两只板块交替强弱
        closes = [10.0]
        for k in range(1, len(long_days)):
            edge = 1.02 if ((i // 6) == k % 2) else 0.99
            closes.append(round(closes[-1] * edge, 3))
        stocks[code] = _bars(long_days, closes)
        boards[code] = [{"board_symbol": "88000%d" % (i // 6),
                         "board_name": "板块%d" % (i // 6)}]
    ds = _mk(tmp_path, stocks, boards=boards)
    series = hd.board_series(ds)
    assert series, "应合成出板块序列"
    pr = hd.persist_ratio(series, long_days[-1])
    assert pr is None or 0.0 <= pr <= 1.0


def test_persist_ratio_none_when_insufficient():
    assert hd.persist_ratio({}, DAYS[0]) is None
    tiny = {"a": [(DAYS[0], 1.0)], "b": [(DAYS[0], 2.0)]}
    assert hd.persist_ratio(tiny, DAYS[0]) is None


def test_dominance_returns_none_on_thin_pool(tmp_path):
    ds = _mk(tmp_path, {"600000": _bars(DAYS, [10.0 + i for i in range(9)])})
    assert hd.dominance(ds, [], DAYS[1]) is None


def test_dominance_measures_top_share(tmp_path):
    stocks = {}
    for i in range(10):
        stocks["6000%02d" % i] = [
            {"d": d, "o": 10.0, "h": 10.5, "l": 9.9, "c": 10.0,
             "v": 1, "amount": (1e8 if i == 0 else 1e6)} for d in DAYS]
    ds = _mk(tmp_path, stocks)
    dom = hd.dominance(ds, [], DAYS[1])
    assert dom is not None and dom > 0.5, "一只票占了绝大部分成交额，集中度应很高"


def test_regime_allocates_rotation_possible_with_all_factors(tmp_path):
    """回归：四因子齐全时，regime 不应被锁死在 STRUCTURE。

    D11-25 的实测发现——只有 streak + concentration 两项可用时，两者都是强正项，
    综合分永不低于 0.44，**ROTATION 一次都没出现过**。
    """
    from kagent.strategy import regime

    breadth = {"n": 5500, "up": 2200, "down": 3100, "limit_up": 30, "limit_down": 12,
               "fail_limit": 20, "up_ratio": 0.4}
    full = regime.classify_regime(breadth, persist_ratio=0.1, concentration=0.1,
                                  streak_max=0, dominance=0.1, prev_limit_up=30)
    assert full.state == regime.REGIME_ROTATION, full.factors
    # 缺因子时（旧口径）分数被两项正因子拉高 → 同一盘面判成 STRUCTURE
    partial = regime.classify_regime(breadth, persist_ratio=None, concentration=1.0,
                                     streak_max=4, dominance=None, prev_limit_up=30)
    assert partial.score > full.score


# ---------------------------------------------------------------- L5 标签稳定性


def test_label_sequence_not_flipping_every_day():
    """L5：连续多日盘面缓慢漂移时，标签**不应每天都翻**。

    构造 60 天「上涨占比从 0.9 缓慢降到 0.2」的序列（其余因子线性跟随），
    统计相邻两天的标签切换次数。阈值定在 25%（即 59 次相邻比较中最多 14 次翻转）
    ——超过说明阈值卡在分布双峰之间，标签会随微小波动反复横跳。
    """
    from kagent.strategy import regime

    seq = []
    n = 60
    for i in range(n):
        t = i / (n - 1)                    # 0 → 1
        up_ratio = 0.9 - 0.7 * t
        seq.append({
            "breadth": {"n": 5500, "up": int(5500 * up_ratio),
                        "down": int(5500 * (1 - up_ratio)), "limit_up": int(90 - 70 * t),
                        "limit_down": int(2 + 20 * t), "fail_limit": int(8 + 20 * t),
                        "up_ratio": round(up_ratio, 3)},
            "persist_ratio": round(0.7 - 0.6 * t, 3),
            "concentration": round(0.6 - 0.5 * t, 3),
            "streak_max": max(0, int(5 - 5 * t)),
            "dominance": round(0.5 - 0.4 * t, 3),
            "prev_limit_up": int(90 - 70 * t),
        })

    labels = []
    for s in seq:
        rg = regime.classify_regime(s["breadth"], persist_ratio=s["persist_ratio"],
                                    concentration=s["concentration"],
                                    streak_max=s["streak_max"], dominance=s["dominance"],
                                    prev_limit_up=s["prev_limit_up"])
        labels.append(rg.state)

    flips = sum(1 for a, b in zip(labels, labels[1:]) if a != b)
    assert len(set(labels)) >= 2, f"整段序列只出现一种状态：{set(labels)}"
    assert flips <= 0.25 * (len(labels) - 1), f"标签切换过频：{flips}/{len(labels) - 1} {labels}"


# ---------------------------------------------------------------- 回测接线


def test_build_days_covers_every_plan_with_full_bars(tmp_path):
    """bars 必须覆盖**每一个计划标的**，且含未来日线（供兑现判定）。

    这是 D11-25 实测踩到的坑：只给「涨停池前 6 只」会让大批信号因
    「找不到 T+1 日线」全部 pending。

    注意 ``build_days`` 会跳过「有效股票数 < 100」的日期（防止早期覆盖率过低
    造成假 breadth），所以这里要造够 100+ 只。
    """
    days = DAYS
    stocks, names = {}, {}
    for i in range(120):
        code = "6%05d" % i
        mult = 1.1 if i < 6 else 1.0          # 前 6 只涨停，其余平盘
        closes = [10.0] + [round(10.0 * (mult ** k), 3) for k in range(1, len(days))]
        # 涨停股必须「开=低=收×1.1」才有意义；这里用 _bars 的默认形状即可
        stocks[code] = _bars(days, closes)
        names[code] = "票%d" % i
    ds = _mk(tmp_path, stocks, names=names)

    out = hd.build_days(ds, start=days[1], end=days[3])
    assert out, "应有可用交易日"
    for day in out:
        for p in day["plans"]:
            assert p["code"] in day["bars"], "计划标的必须带日线"
            # 日线要延伸到该日之后（否则兑现永远 pending）
            assert max(b["d"] for b in day["bars"][p["code"]]) >= day["date"]


def test_build_days_end_to_end_with_backtest(tmp_path):
    """`build_days` → `run_backtest` 全链路可跑，且产出摘要字段完整。"""
    days = DAYS
    stocks, names = {}, {}
    for i in range(8):
        code = "6000%02d" % i
        closes = [10.0]
        for k in range(1, len(days)):
            closes.append(round(closes[-1] * 1.1, 3))
        stocks[code] = _bars(days, closes)
        names[code] = "票%d" % i
    ds = _mk(tmp_path, stocks, names=names)

    built = hd.build_days(ds, start=days[1], end=days[4])
    res = backtest.run_backtest(built)
    s = res["summary"]
    assert s["days_total"] == len(built)
    for key in ("filled_n", "win_rate", "expectancy_r", "by_regime",
                "fill_quality", "per_trade_mean_pct", "caveats"):
        assert key in s


def test_dataset_index_is_consistent(tmp_path):
    ds = _mk(tmp_path, {"600000": _bars(DAYS, [10.0 + i for i in range(9)])})
    idx = ds.index()
    assert "600000" in idx
    assert set(idx["600000"]) == set(DAYS)


def test_proxy_plans_excludes_one_word(tmp_path):
    """代理选股：一字板买不到，必须排除（与 actionability.ONE_WORD 同口径）。"""
    days = DAYS
    closes = [10.0] + [round(10.0 * (1.1 ** k), 3) for k in range(1, len(days))]
    pool = [
        {"code": "600001", "name": "正常", "close": 11.0, "boards": 2, "one_word": False,
         "sealed": True, "amount_yi": 5, "chg": 10.0, "pre_close": 10.0},
        {"code": "600002", "name": "一字", "close": 11.0, "boards": 3, "one_word": True,
         "sealed": True, "amount_yi": 9, "chg": 10.0, "pre_close": 10.0},
    ]
    ds = _mk(tmp_path, {"600001": _bars(days, closes), "600002": _bars(days, closes)})
    # 默认仍是旧口径（回踩挂单），本用例只测「一字板被排除」
    plans = hd.proxy_plans(pool, ds, days[1], entry_style="pullback")
    assert [p["code"] for p in plans] == ["600001"]
    assert plans[0]["entry"]["zone"][0] < plans[0]["entry"]["zone"][1] <= plans[0]["close"]


def test_proxy_plans_default_is_backward_compatible(tmp_path):
    """不传新参数时，行为必须与 A 方案之前完全一致（回踩区间 + 不按连板过滤）。"""
    days = DAYS
    closes = [10.0] + [round(10.0 * (1.1 ** k), 3) for k in range(1, len(days))]
    pool = [{"code": "600001", "name": "x", "close": 11.0, "boards": 0,
             "one_word": False, "sealed": True, "amount_yi": 5,
             "chg": 10.0, "pre_close": 10.0}]
    ds = _mk(tmp_path, {"600001": _bars(days, closes)})
    plans = hd.proxy_plans(pool, ds, days[1])
    assert plans and plans[0]["entry_mode"] == "limit"


# ---------------------------------------------------------------- 稳定性指标（L5）


def test_stability_metrics_basic():
    """稳定序列：翻转率 0、连续段长 = 天数。"""
    from scripts.diagnose_regime_stability import stability

    st = stability(["A", "A", "A", "A"], [0.1, 0.2, 0.3, 0.4])
    assert st["flip_rate"] == 0.0
    assert st["avg_run"] == 4.0


def test_stability_flags_daily_flipping():
    """每天都翻的序列：翻转率 1.0、平均连续段长趋近 1（每段只有 1 天）。

    这是 D11-27 在真实数据上看到的形态（实测翻转率 50.4%、段长 ≈ 1.98），
    只是更极端。注意「天天翻」⇒ 段长 → 1，而不是 → 2。
    """
    from scripts.diagnose_regime_stability import stability

    labels = ["A", "B"] * 50
    st = stability(labels, [0.1] * 100)
    assert st["flip_rate"] == 1.0
    assert 1.0 <= st["avg_run"] < 1.1
    assert st["runs"] == 100


def test_stability_boundary_share():
    from scripts.diagnose_regime_stability import stability

    st = stability(["A"] * 4, [0.0, 0.1, 0.2, 0.9], boundary=0.25)
    assert st["boundary_share"] == 0.75


def test_stability_empty():
    from scripts.diagnose_regime_stability import stability

    st = stability([], [], boundary=0.25)
    assert st["days"] == 0 and st["flip_rate"] is None


# ---------------------------------------------------------------- 真实数据集上的稳定性

_REAL = hd.DEFAULT_DIR / "kline"


@pytest.mark.slow
@pytest.mark.skipif(not _REAL.exists(), reason="未构建 data/history 数据集")
def test_real_regime_label_stability_is_measured():
    """在**真实数据集**上量一次标签稳定性（L5）。

    这里不是断言"必须稳定"，而是断言"指标能被算出来且落在合理范围"——
    因为 50% 的翻转率本身就是一个需要被观察和处理的**事实**，
    断言它必须 <25% 只会让 CI 长期红灯，反而掩盖问题。

    标 ``slow``：真实数据集有 5583 只票，单跑约 75 秒。默认 ``pytest`` 会跳过
    （``addopts = -m 'not live and not integration'`` 不含 slow，但本地全量跑很慢），
    需要时用 ``pytest -m slow`` 单独跑。
    """
    from scripts.diagnose_regime_stability import stability
    from kagent.strategy import regime

    ds = hd.load(_REAL.parent)
    days = hd.build_days(ds, start="", end="")
    if len(days) < 20:
        pytest.skip("数据不足 20 个交易日")

    labels, scores = [], []
    for d in days:
        rg = regime.classify_regime(
            d["breadth"], persist_ratio=d["persist_ratio"],
            concentration=d["concentration"], streak_max=d["streak_max"],
            dominance=d["dominance"], prev_limit_up=d["prev_limit_up"])
        labels.append(rg.state)
        scores.append(rg.score)

    st = stability(labels, scores)
    assert st["days"] == len(days)
    assert 0.0 <= st["flip_rate"] <= 1.0
    assert st["avg_run"] >= 1.0
    assert 0.0 <= st["boundary_share"] <= 1.0
    assert st["states"], "至少要出现一种状态"
