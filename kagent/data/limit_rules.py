"""分板涨跌停判定（plan A2 / 审计 O-15 / M-02）。

旧适配器把所有股票统一用 ``change_pct >= 9.5`` 判涨停，未区分主板/创业/科创/
北交/ST 的分板阈值，也未用「涨停价」判定（M-02）。本模块按交易所分板：

``LIMIT_PCT``          各板块涨跌幅上限（小数，如主板 0.098 = 9.8%）
``board_of(code)``     按代码前缀判板块
``is_st(name)``        名称含 ``ST`` 标记 ST 股（涨停 ±4.8%）
``is_limit_up/down``   判定涨跌停：先按「涨停价」（有 pre_close/close），
                       否则用涨跌幅阈值；ST 优先取名称。
"""

from __future__ import annotations

# 分板涨跌幅上限（小数）。主板 10%、ST 5%、创业板/科创板 20%、北交所 30%。
# 这里取交易所公告价容差后的执行阈值（主板 9.8%、ST 4.8% 等），避免 0.001 浮点越界。
LIMIT_PCT = {"MAIN": 0.098, "ST": 0.048, "GEM": 0.198, "STAR": 0.198, "BJ": 0.298}

# 涨停价判定容差（元）
_PRICE_TOL = 0.005


def board_of(code: str) -> str:
    """按代码前缀判板块：60/00→MAIN、30→GEM、68→STAR、8/4/92→BJ，未知默认 MAIN。"""
    c = code.strip()
    if c.startswith("60") or c.startswith("00"):
        return "MAIN"
    if c.startswith("30"):
        return "GEM"
    if c.startswith("68"):
        return "STAR"
    if c.startswith(("8", "4")) or c.startswith("92"):
        return "BJ"
    return "MAIN"


def is_st(name: str) -> bool:
    """名称含 ``ST`` 即 ST 股（``"ST" in name.upper()``）。"""
    return "ST" in (name or "").upper()


def _pct_for(code: str, name: str) -> float:
    """ST 优先取名称，否则按代码分板取阈值（小数）。"""
    if is_st(name):
        return LIMIT_PCT["ST"]
    return LIMIT_PCT[board_of(code)]


def is_limit_up(code: str, name: str, change_pct: float,
                pre_close: float | None = None, close: float | None = None) -> bool:
    """判定涨停（plan A2 判定优先级）。

    ① 有 ``pre_close``/``close`` 时用「涨停价」判定：
       ``round(pre_close * (1 + pct), 2)``，容差 ``_PRICE_TOL``；
    ② 否则用涨跌幅阈值（``change_pct >= pct * 100``）；
    ③ ST 优先：名称含 ST 取 ST 阈值（即使代码为主板）。
    """
    pct = _pct_for(code, name)
    if pre_close and close is not None:
        limit_price = round(pre_close * (1 + pct), 2)
        return round(float(close), 2) >= limit_price - _PRICE_TOL
    return change_pct >= pct * 100 - 1e-6


def is_limit_down(code: str, name: str, change_pct: float,
                  pre_close: float | None = None, close: float | None = None) -> bool:
    """判定跌停（与 ``is_limit_up`` 对称）。"""
    pct = _pct_for(code, name)
    if pre_close and close is not None:
        limit_price = round(pre_close * (1 - pct), 2)
        return round(float(close), 2) <= limit_price + _PRICE_TOL
    return change_pct <= -pct * 100 + 1e-6
