"""分板涨跌停判定（plan A2 / 审计 O-15 / M-02）+ 分板交易阈值（D7-16）。

旧适配器把所有股票统一用 ``change_pct >= 9.5`` 判涨停，未区分主板/创业/科创/
北交/ST 的分板阈值，也未用「涨停价」判定（M-02）。本模块按交易所分板：

``LIMIT_PCT``          各板块涨跌幅上限（小数，如主板 0.098 = 9.8%）
``board_of(code)``     按代码前缀判板块
``is_st(name)``        名称含 ``ST`` 标记 ST 股（涨停 ±4.8%）
``is_limit_up/down``   判定涨跌停：先按「涨停价」（有 pre_close/close），
                       否则用涨跌幅阈值；ST 优先取名称。

D7-16 新增：**分板交易阈值表**（单位全部是 %，与 live 层口径一致）。
「竞价高开 >5% = 溢价被吃」这类阈值对 10cm 主板是半程线，对 20cm 创业板/
科创板却只是 1/4 行程，一刀切会把创业板的正常溢价误判为「被吃」。因此按
板块给出默认值，ST 优先于代码分板（与涨跌停判定同一优先级规则）：

``CHASE_OPEN_MAX_PCT``  竞价高开超过此值视为「隔夜溢价被吃」，不追
``COST_STOP_PCT``       持仓止损相对成本的最大回撤（止损地板）
``MAX_STOP_PCT``        计划止损相对买点的最大幅度（风险封顶，用于定仓）
``T_DEV_PCT``           做 T 的分时均价偏离触发阈值
``TRAIL_PROFIT_PCT``    浮盈达到此值后止损上移到成本

数值是「默认值」，运行时可经语义记忆/threshold_config 覆盖（阈值变更仍需
人工确认）；分板口径见本模块各常量。
"""

from __future__ import annotations

# 分板涨跌幅上限（小数）。主板 10%、ST 5%、创业板/科创板 20%、北交所 30%。
# 这里取交易所公告价容差后的执行阈值（主板 9.8%、ST 4.8% 等），避免 0.001 浮点越界。
LIMIT_PCT = {"MAIN": 0.098, "ST": 0.048, "GEM": 0.198, "STAR": 0.198, "BJ": 0.298}

# 真实涨停幅度（小数）——**算涨停价**必须用这个，不能用上面的执行阈值。
# 两者用途不同，混用会算错价：
#   主板现价 16.94，真实涨停价 = round(16.94*1.10, 2) = 18.63；
#   若误用 LIMIT_PCT 的执行阈值 = round(16.94*1.098, 2) = 18.60 —— 少了 3 分钱，
#   于是"涨到 18.60~18.62（未涨停）"会被当成涨停，连板天数被虚增。
TRUE_LIMIT_PCT = {"MAIN": 0.10, "ST": 0.05, "GEM": 0.20, "STAR": 0.20, "BJ": 0.30}

# 涨停价判定容差（元）
_PRICE_TOL = 0.005

# 一致性护栏：价格口径说涨停、但涨幅比涨停阈值低超过这么多（百分点），
# 判为 pre_close 与 close 不同源（跨日/合成数据），以涨幅为准。
# 取 1 个百分点：足以拦住「昨日涨停、今日回落」，又不影响 9.7% 落在涨停价这类正常四舍五入差。
_PCT_GUARD = 1.0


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
    """ST 优先取名称，否则按代码分板取执行阈值（小数）。"""
    if is_st(name):
        return LIMIT_PCT["ST"]
    return LIMIT_PCT[board_of(code)]


def true_limit_pct(code: str, name: str) -> float:
    """真实涨停幅度（小数）：10% / 5% / 20% / 30%。

    算**涨停价**时用这个；判"是否达到涨停"时用 :func:`_pct_for` 的执行阈值。

    ⚠️ ST 的 5% 只适用于**主板**：创业板/科创板的 ST/*ST 仍按 20%
    （交易所只对风险警示股票沿用板块涨停幅），北交所 30%。
    旧实现一律返回 5%，会把创业板 ST 股 +12% 判成"超过涨停幅"的异常，
    或在单向比较下误判成涨停。
    """
    if is_st(name):
        # 只有**主板**的 ST 才收窄到 5%；创业板/科创板/北交所的 ST 沿用板块涨停幅
        # （交易所只对主板风险警示股票打对折）
        return TRUE_LIMIT_PCT["ST"] if board_of(code) == "MAIN" else TRUE_LIMIT_PCT[board_of(code)]
    return TRUE_LIMIT_PCT[board_of(code)]


def is_limit_up(code: str, name: str, change_pct: float,
                pre_close: float | None = None, close: float | None = None) -> bool:
    """判定涨停（plan A2 判定优先级）。

    ① 有 ``pre_close``/``close`` 时用「涨停价」判定：
       ``round(pre_close * (1 + pct), 2)``，容差 ``_PRICE_TOL``；
    ② 否则用涨跌幅阈值（``change_pct >= pct * 100``）；
    ③ ST 优先：名称含 ST 取 ST 阈值（即使代码为主板）。

    一致性护栏：``change_pct`` 与 ``pre_close``/``close`` 必须互相印证。
    实盘中二者同源（都来自同一笔快照），但回放/合成/跨日缓存时
    ``pre_close`` 可能属于上一交易日，直接用价格算涨停价会把
    「昨日涨停、今日回落」误判为「今日涨停」。因此当**涨幅明显未达阈值**
    （低于阈值 ``_PCT_GUARD`` 个百分点以上）而价格口径说涨停时，以涨幅为准。
    小差异（如 9.7% vs 9.8% 但成交价正好在涨停价上）仍以价格为真值——
    涨跌幅是按四舍五入的 pre_close 反推的，价格才是交易所的真实成交。
    """
    pct = _pct_for(code, name)
    by_pct = change_pct >= pct * 100 - 1e-6
    if pre_close and close is not None:
        limit_price = round(pre_close * (1 + pct), 2)
        by_price = round(float(close), 2) >= limit_price - _PRICE_TOL
        if by_price and change_pct < pct * 100 - _PCT_GUARD:
            # 涨幅明显没到涨停却显示涨停价 → pre_close 与 close 不同源，判未涨停
            return False
        return by_price
    return by_pct


def is_limit_down(code: str, name: str, change_pct: float,
                  pre_close: float | None = None, close: float | None = None) -> bool:
    """判定跌停（与 ``is_limit_up`` 对称，含同一一致性护栏）。"""
    pct = _pct_for(code, name)
    by_pct = change_pct <= -pct * 100 + 1e-6
    if pre_close and close is not None:
        limit_price = round(pre_close * (1 - pct), 2)
        by_price = round(float(close), 2) <= limit_price + _PRICE_TOL
        if by_price and change_pct > -pct * 100 + _PCT_GUARD:
            return False
        return by_price
    return by_pct


# ---------------------------------------------------------------------------
# D7-16：分板交易阈值表（单位 %）。锚定逻辑：
# - 主板（10cm）沿用既有经验值（高开 5% = 半程、成本止损 6%、追高封顶 8%）；
# - 创业板/科创板（20cm）波动天然更大，取涨停幅的 ~40%（高开 8%）并同比例放宽
#   止损/做 T 阈值，避免把正常波动误判为「溢价被吃 / 该止损」；
# - 北交所（30cm）再放宽一档；ST（5cm）收紧到主板的一半左右。
# 全部是默认值，可被语义记忆覆盖；改动必须走人工确认（plan §0）。

CHASE_OPEN_MAX_PCT = {"MAIN": 5.0, "ST": 2.5, "GEM": 8.0, "STAR": 8.0, "BJ": 12.0}
COST_STOP_PCT = {"MAIN": 6.0, "ST": 4.0, "GEM": 9.0, "STAR": 9.0, "BJ": 12.0}
MAX_STOP_PCT = {"MAIN": 8.0, "ST": 6.0, "GEM": 12.0, "STAR": 12.0, "BJ": 15.0}
T_DEV_PCT = {"MAIN": 5.0, "ST": 3.0, "GEM": 7.0, "STAR": 7.0, "BJ": 8.0}
TRAIL_PROFIT_PCT = {"MAIN": 15.0, "ST": 10.0, "GEM": 20.0, "STAR": 20.0, "BJ": 25.0}

# D11-12：可执行性判定里的「延伸线」比例。
# 旧实现是全局常数 0.7 —— 对主板是 7%，对 20cm 创业板也是 14%。
# 但「主板涨 7%」与「创业板涨 14%」在**次日回调概率**上并不等价：20cm 票的
# 日波动天然更大，同样的相对位置只意味着更少的剩余空间。因此按板块分档：
# 10cm 类保留 0.7；20cm 类放宽到 0.75（日内追高阈值相对上移）；30cm 北交 0.8。
EXTEND_RATIO_BY_BOARD = {"MAIN": 0.70, "ST": 0.70, "GEM": 0.75, "STAR": 0.75, "BJ": 0.80}


def board_pct(code: str, name: str, table: dict[str, float]) -> float:
    """按「ST 优先、代码分板兜底」从阈值表取值（%）。"""
    key = "ST" if is_st(name) else board_of(code)
    return table.get(key, table["MAIN"])


BOARD_LABEL = {"MAIN": "主板", "GEM": "创业板", "STAR": "科创板", "BJ": "北交所", "ST": "ST"}


def board_label(code: str, name: str = "") -> str:
    """板块中文名（用于告警/计划文案，ST 优先）。"""
    return BOARD_LABEL["ST"] if is_st(name) else BOARD_LABEL.get(board_of(code), "主板")


def chase_open_max(code: str, name: str = "") -> float:
    """竞价高开超过此值（%）视为「隔夜溢价被吃」，不追。"""
    return board_pct(code, name, CHASE_OPEN_MAX_PCT)


def cost_stop_pct(code: str, name: str = "") -> float:
    """持仓止损地板：成本价 × (1 − 此值/100)。"""
    return board_pct(code, name, COST_STOP_PCT)


def max_stop_pct(code: str, name: str = "") -> float:
    """计划止损相对买点的最大幅度（%），用于风险封顶与定仓。"""
    return board_pct(code, name, MAX_STOP_PCT)


def t_dev_pct(code: str, name: str = "") -> float:
    """做 T 的分时均价偏离触发阈值（%）。"""
    return board_pct(code, name, T_DEV_PCT)


def trail_profit_pct(code: str, name: str = "") -> float:
    """浮盈达到此值（%）后止损上移到成本。"""
    return board_pct(code, name, TRAIL_PROFIT_PCT)


def extend_ratio(code: str, name: str = "") -> float:
    """「延伸线」占涨停幅的比例（0~1），按板块分档（D11-12）。

    延伸线（%）= 该板块涨停幅（%）× 本比例；当日涨幅超过它即视为
    「已进入延伸段，剩余空间小于止损空间，盈亏比不划算」。
    """
    return board_pct(code, name, EXTEND_RATIO_BY_BOARD)


def extend_line_pct(code: str, name: str = "") -> float:
    """延伸线本身（百分数）：分板涨停幅 × 分板比例。"""
    return round(board_pct(code, name, LIMIT_PCT) * 100 * extend_ratio(code, name), 2)
