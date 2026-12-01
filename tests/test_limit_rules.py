"""A2：分板涨跌停判定规则（plan A2 / 审计 O-15 / M-02）。

测试矩阵：主板 9.79/9.80/9.81、ST 4.79/4.80、创业 19.79/19.80、科创 19.80、
北交 29.80、名称含 *ST；必须包含「9.5% 不再判涨停」的反向断言。
"""

from __future__ import annotations


def test_board_of_prefix():
    from kagent.data.limit_rules import board_of
    assert board_of("600519") == "MAIN"
    assert board_of("000001") == "MAIN"
    assert board_of("300750") == "GEM"
    assert board_of("688000") == "STAR"
    assert board_of("830000") == "BJ"
    assert board_of("430000") == "BJ"
    assert board_of("") == "MAIN"  # 未知默认 MAIN


def test_is_st():
    from kagent.data.limit_rules import is_st
    assert is_st("*ST海航") is True
    assert is_st("ST康美") is True
    assert is_st("贵州茅台") is False


def test_mainboard_change_pct_threshold():
    """主板涨跌幅阈值 9.8%：9.79→False、9.80→True、9.81→True。"""
    from kagent.data.limit_rules import is_limit_up
    assert is_limit_up("600519", "贵州茅台", 9.79) is False
    assert is_limit_up("600519", "贵州茅台", 9.80) is True
    assert is_limit_up("600519", "贵州茅台", 9.81) is True


def test_mainboard_limit_price():
    """主板涨停价判定：pre_close=10 → 涨停价 10.98，容差 0.005。"""
    from kagent.data.limit_rules import is_limit_up
    assert is_limit_up("600519", "贵州茅台", 9.7, pre_close=10.0, close=10.97) is False
    assert is_limit_up("600519", "贵州茅台", 9.7, pre_close=10.0, close=10.98) is True
    assert is_limit_up("600519", "贵州茅台", 9.7, pre_close=10.0, close=11.00) is True


def test_st_threshold_priority():
    """ST 股 ±4.8%：4.79→False、4.80→True；ST 优先于代码分板。"""
    from kagent.data.limit_rules import is_limit_down, is_limit_up
    assert is_limit_up("000001", "ST测试", 4.79) is False
    assert is_limit_up("000001", "ST测试", 4.80) is True
    assert is_limit_down("000001", "ST测试", -4.80) is True
    # 同名冲突以名称优先：代码是主板，但名称含 ST → 取 ST 阈值 4.8%
    assert is_limit_up("600519", "*ST海航", 4.80) is True


def test_gem_threshold():
    """创业板 ±20%：19.79→False、19.80→True。"""
    from kagent.data.limit_rules import is_limit_up
    assert is_limit_up("300750", "宁德时代", 19.79) is False
    assert is_limit_up("300750", "宁德时代", 19.80) is True


def test_star_threshold():
    """科创板 ±20%：19.80→True。"""
    from kagent.data.limit_rules import is_limit_up
    assert is_limit_up("688000", "寒武纪", 19.80) is True
    assert is_limit_up("688000", "寒武纪", 19.79) is False


def test_bj_threshold():
    """北交所 ±30%：29.80→True。"""
    from kagent.data.limit_rules import is_limit_up
    assert is_limit_up("830000", "北交所", 29.80) is True
    assert is_limit_up("830000", "北交所", 29.79) is False


def test_95_not_limit_up():
    """反向断言（M-02）：9.5% 不再判涨停（旧适配器 bug）。"""
    from kagent.data.limit_rules import is_limit_up
    assert is_limit_up("600519", "贵州茅台", 9.5) is False
    assert is_limit_up("600519", "贵州茅台", -9.5) is False  # 也不是跌停


def test_limit_down_mainboard():
    """主板跌停：-11.0→True、-9.5→False。"""
    from kagent.data.limit_rules import is_limit_down
    assert is_limit_down("600519", "贵州茅台", -11.0) is True
    assert is_limit_down("600519", "贵州茅台", -9.5) is False
    assert is_limit_down("600519", "贵州茅台", -9.80) is True


def test_stale_pre_close_not_limit_up():
    """回归（2026-12-01）：pre_close 与 close 不同源时不得误判涨停。

    「昨日涨停收 500、今日回落」若 pre_close 仍停留在更早的低价（384），
    价格口径会算出「现价远高于涨停价」而误报涨停。涨幅才是当日真值。
    """
    from kagent.data.limit_rules import is_limit_up
    # 创业板涨停线 19.8%；chg=-1% 明显未达 → 即便 close(495) 高于按 stale pre_close 算的涨停价
    assert is_limit_up("300308", "中际旭创", -1.0, pre_close=384.0, close=495.0) is False
    # 同日真实涨停（chg=20%）仍然成立
    assert is_limit_up("300308", "中际旭创", 20.0, pre_close=500.0, close=600.0) is True


def test_stale_pre_close_not_limit_down():
    """回归（2026-12-01）：跌停侧同一护栏。"""
    from kagent.data.limit_rules import is_limit_down
    assert is_limit_down("300308", "中际旭创", 1.0, pre_close=500.0, close=310.0) is False
    assert is_limit_down("300308", "中际旭创", -20.0, pre_close=500.0, close=400.0) is True


def test_small_pct_gap_still_trusts_price():
    """护栏不得误伤正常四舍五入差：成交价恰在涨停价上、涨幅 9.7% 仍判涨停。"""
    from kagent.data.limit_rules import is_limit_up
    assert is_limit_up("600519", "贵州茅台", 9.7, pre_close=10.0, close=10.98) is True
