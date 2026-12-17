"""连板高度与涨停判定的口径回归测试。

## 这组测试来自一次和同花顺的实盘对账（2026-12-08）

对账发现三处真实缺陷，每一个都会让「主线/板块/连板」判断失真：

1. **连板恒为 0**：``consecutive_limit_ups`` 拿 ``float(bars[i].get("c"))`` 去算，
   而调用方传的是 ``[{"c": x}]`` —— 对 dict 调 ``.get`` 直接抛 AttributeError，
   被 ``max_streak`` 的 ``except: continue`` 静默吞掉。**所有票都是"首板"**。
2. **连板被抽样掩盖**：只查成交额前 24 只，而高连板股多为中小市值题材股，
   实测把「8天5板」算成「全是首板」。
3. **涨停价算错**：``limit_up_price`` 用了 ``LIMIT_PCT``（执行阈值 9.8%）
   当真实涨停幅（应 10%），算出的涨停价偏低 3~5 分，会把"差一分钱到涨停"误判成涨停。

另外厘清一个**口径**：「X天Y板」是"N 个交易日内累计涨停 M 次"（不要求连续），
与"连板高度（截至今日连续涨停天数）"不是同一个指标，不能互相替代。
"""

from __future__ import annotations

import pytest

from kagent.data.limit_rules import TRUE_LIMIT_PCT, board_of, true_limit_pct
from kagent.live.regime_factors import consecutive_limit_ups, max_streak, max_streak_detail
from kagent.strategy.actionability import is_limit_up_close, limit_up_price

# 新疆火炬 603080 的真实日线（2026-11-24 ~ 12-08，升序收盘）
XINJIANG = [16.15, 16.14, 15.53, 15.40, 16.94, 18.63, 18.56, 20.42,
            20.85, 19.74, 21.71, 23.88]
# 兰石重装 603169（低单价，检验四舍五入到分）
LANSHI = [4.70, 4.62, 4.40, 4.41, 4.63, 4.80, 4.74, 4.71, 5.18, 5.70, 5.50, 6.05]


# ---------------------------------------------------------------- 连板计算


def test_consecutive_accepts_price_list():
    """连板函数必须接受**价格列表**（这是它的契约）。"""
    assert consecutive_limit_ups(XINJIANG, "603080", "新疆火炬") == 2


def test_consecutive_rejects_dict_quietly_regression():
    """传 dict 曾导致异常被吞、连板恒为 0。

    现在契约是价格列表；若有人再传 dict，应该**立刻暴露**而不是悄悄返回 0。
    """
    with pytest.raises((AttributeError, TypeError)):
        consecutive_limit_ups([{"c": 1.0}, {"c": 2.0}], "600000", "测试")  # type: ignore[arg-type]


@pytest.mark.parametrize("closes,code,name,expect", [
    (XINJIANG, "603080", "新疆火炬", 2),   # 12-07、12-08 连板（11-30 后断过）
    (LANSHI, "603169", "兰石重装", 1),     # 12-08 单日
    ([10.0, 11.0, 12.1], "600000", "浦发银行", 2),
    ([10.0], "600000", "浦发银行", 0),     # 只有一根，无法判定
    ([], "600000", "浦发银行", 0),
])
def test_consecutive_counts_trailing_streak(closes, code, name, expect):
    assert consecutive_limit_ups(closes, code, name) == expect


def test_streak_is_not_n_days_m_boards():
    """「8天5板」≠「5连板」。

    新疆火炬 8 个交易日里涨停 5 次，但其中 11-30 之后就断过，
    真正连续只有末尾 2 天。混用会让「情绪高潮」（连板≥5）永远误判。
    """
    streak = consecutive_limit_ups(XINJIANG, "603080", "新疆火炬")
    total_up_days = sum(
        1 for i in range(1, len(XINJIANG))
        if is_limit_up_close("603080", "新疆火炬", XINJIANG[i - 1], XINJIANG[i])
    )
    assert streak == 2
    assert total_up_days == 5          # 8天5板
    assert streak < total_up_days      # 两者不可互换


# ---------------------------------------------------------------- 涨停价


@pytest.mark.parametrize("code,name,pre,expect", [
    ("603080", "新疆火炬", 15.40, 16.94),   # 主板 10%
    ("603169", "兰石重装", 4.80, 5.28),
    ("600079", "ST人福", 10.00, 10.50),     # ST 5%
    ("300308", "中际旭创", 100.00, 120.00),  # 创业板 20%
    ("688111", "金山办公", 100.00, 120.00),  # 科创板 20%
    ("920396", "常辅股份", 10.00, 13.00),    # 北交所 30%
])
def test_limit_up_price_uses_true_limit_pct(code, name, pre, expect):
    """涨停价必须用真实涨停幅（10/20/30/5），不能用 9.8% 执行阈值。"""
    assert limit_up_price(code, name, pre) == expect


def test_limit_up_price_differs_from_execution_threshold():
    """用 9.8% 会算低几分钱 —— 这正是"差一分钱被误判涨停"的来源。"""
    wrong = round(15.40 * (1 + 0.098), 2)
    right = limit_up_price("603080", "新疆火炬", 15.40)
    assert right == 16.94
    assert wrong == 16.91
    assert right > wrong


@pytest.mark.parametrize("name", ["ST人福", "*ST田野", "st康美"])
def test_st_uses_tighter_limit(name):
    assert true_limit_pct("600079", name) == TRUE_LIMIT_PCT["ST"]


@pytest.mark.parametrize("code,name,expect", [
    ("600079", "ST人福", 0.05),      # 主板 ST：5%
    ("300173", "ST福能", 0.20),      # 创业板 ST：仍是 20%
    ("688033", "*ST天宜", 0.20),     # 科创板 ST：仍是 20%
    ("920023", "*ST田野", 0.30),     # 北交所：30%
])
def test_st_limit_pct_is_board_aware(code, name, expect):
    """ST 的 5% 只管主板；创业板/科创板 ST 沿用板块涨停幅。

    实盘踩过：2026-12-08 盘中把 ST 一律按 5% 算，导致
    `*ST天宜 +12.19%`、`*ST利达 +9.11%` 等 14 只被误判成涨停，
    涨停家数虚高到 117（同花顺报 104）。
    """
    assert true_limit_pct(code, name) == expect


def test_limit_up_requires_exact_price_not_greater_than():
    """涨停必须是「正好在涨停价上」，不能用 >= 单向比较。

    单向比较时任何涨幅超过涨停幅的票都会被算成涨停——
    正是上面 ST 口径 bug 被放大的原因。
    """
    # 主板 ST：涨停价 10.50。10.91 涨幅远超 5%，不是涨停（是数据异常）
    assert is_limit_up_close("603828", "*ST利达", 10.00, 10.50) is True
    assert is_limit_up_close("603828", "*ST利达", 10.00, 10.91) is False
    # 科创板 ST：涨停价 12.00
    assert is_limit_up_close("688033", "*ST天宜", 10.00, 12.00) is True
    assert is_limit_up_close("688033", "*ST天宜", 10.00, 11.22) is False


@pytest.mark.parametrize("code,board", [
    ("600000", "MAIN"), ("000001", "MAIN"), ("300308", "GEM"),
    ("688111", "STAR"), ("920396", "BJ"), ("830799", "BJ"),
])
def test_board_classification(code, board):
    assert board_of(code) == board


# ---------------------------------------------------------------- 抽样


class _FakeClient:
    """返回预设日 K 的假行情客户端。"""

    def __init__(self, kl_by_code: dict[str, list[float]]):
        self.kl = kl_by_code
        self.calls: list[str] = []

    def stock_kline(self, market, code, period, start=0, count=10):
        self.calls.append(code)
        closes = self.kl.get(code, [])
        return [{"close": c} for c in closes]


def test_max_streak_scans_whole_pool_by_default():
    """连板高度必须扫描**整个涨停池**，不能只看成交额前 N。"""
    # 成交额最大的两只是首板，真正的 5 连板在成交额末尾
    rows = [
        {"code": "600001", "name": "大票首板", "is_limit_up": True, "amount": 9e9},
        {"code": "600002", "name": "大票首板2", "is_limit_up": True, "amount": 8e9},
        {"code": "600003", "name": "小票五板", "is_limit_up": True, "amount": 1e8},
    ]
    flat = [10.0, 10.05, 10.02, 10.1, 9.98, 10.04]
    board5 = [10.0, 11.0, 12.1, 13.31, 14.64, 16.11]
    client = _FakeClient({"600001": flat, "600002": flat, "600003": board5})

    # W2：统一为 1 基实际连板数（首板=1、五连板=5），与历史数据集同一口径。
    assert max_streak(rows, client) == 5, "5 连板 → 实际连板数应为 5"
    assert "600003" in client.calls, "高连板股必须被扫描到，不能因为成交额小被漏掉"


def test_max_streak_sample_param_still_works():
    """显式传 sample 时仍可封顶（弱网/极端行情降级用）。"""
    rows = [
        {"code": "600001", "name": "大票首板", "is_limit_up": True, "amount": 9e9},
        {"code": "600003", "name": "小票五板", "is_limit_up": True, "amount": 1e8},
    ]
    # 首板：最后一天 10→11（+10%）。旧 fixture 的 flat 其实不是涨停 K 线，
    # 但行标记 is_limit_up=True，导致旧 0 基断言看起来“通过”。
    flat = [10.0, 10.5, 10.2, 10.3, 10.4, 11.44]
    board5 = [10.0, 11.0, 12.1, 13.31, 14.64, 16.11]
    client = _FakeClient({"600001": flat, "600003": board5})
    assert max_streak(rows, client, sample=1) == 1     # 只查了首板那只（1 基）
    assert "600003" not in client.calls


def test_max_streak_empty_pool():
    # 「没有涨停」是可观测的 0；「全是取数失败」才是 None。
    assert max_streak([], _FakeClient({})) == 0


def test_max_streak_skips_failing_ticker():
    """单只取数失败不能拖垮整体（但也不能像旧实现那样把异常吞成"全 0"）。"""

    class Flaky(_FakeClient):
        def stock_kline(self, market, code, period, start=0, count=10):
            if code == "600009":
                raise RuntimeError("网络超时")
            return super().stock_kline(market, code, period, start, count)

    board5 = [10.0, 11.0, 12.1, 13.31, 14.64, 16.11]
    rows = [
        {"code": "600009", "name": "取数失败", "is_limit_up": True, "amount": 9e9},
        {"code": "600003", "name": "小票五板", "is_limit_up": True, "amount": 1e8},
    ]
    assert max_streak(rows, Flaky({"600003": board5})) == 5


def test_max_streak_detail_exposes_partial_coverage_not_silent_perfect():
    """一只取数失败不能拖垮整体，但覆盖率必须如实写出（W2）。"""
    board5 = [10.0, 11.0, 12.1, 13.31, 14.64, 16.11]
    rows = [
        {"code": "600009", "name": "取数失败", "is_limit_up": True, "amount": 9e9},
        {"code": "600003", "name": "小票五板", "is_limit_up": True, "amount": 1e8},
    ]
    # 用第一个 code 抛错、第二个成功，避免依赖 _FakeClient 的默认空返回
    class Half(_FakeClient):
        def stock_kline(self, market, code, period, start=0, count=10):
            if code == "600009":
                raise RuntimeError("网络超时")
            return super().stock_kline(market, code, period, start, count)

    d = max_streak_detail(rows, Half({"600003": board5}))
    assert d["value"] == 5 and d["total"] == 2 and d["fetched"] == 1
    assert d["coverage"] == 0.5 and d["failed"] == 1


# ---------------------------------------------------------------- 涨停判定


def test_limit_up_by_price_not_by_approx_pct():
    """涨停判定要用**涨停价**，不能只看涨跌幅区间。

    容差 0.011 元是为了吸收交易所的价格四舍五入（1 分钱内视为同一价），
    所以"差 1 分钱"仍算涨停。真正的区别在**低价股**：
    4.80 的涨停价是 5.28；5.20（+8.33%）明显不是涨停，
    而旧实现的 ``chg >= 9.8%*0.98 = 9.604%`` 会漏掉/误判一批边界样本。
    """
    assert is_limit_up_close("603169", "兰石重装", 4.80, 5.28) is True
    assert is_limit_up_close("603169", "兰石重装", 4.80, 5.27) is True   # 1 分钱内，容差认可
    assert is_limit_up_close("603169", "兰石重装", 4.80, 5.20) is False  # 差 8 分，不是涨停
    assert is_limit_up_close("603169", "兰石重装", 4.80, 5.18) is False  # +7.9%
