"""标签生成（plan §1.3.2：事后打标签，防穿越，核心）。

标签**只能用决策点之后的数据**（``subsequent_bars`` 的 ``ts`` 恒 ``>= decision_point_ts``）。
每个标签函数入口都跑 :func:`_assert_no_lookahead`：一旦发现有早于决策点的 bar 被消费，
立即 ``AssertionError``——这是 Area 1 的硬约束，测试据此断言"标签不穿越"。

标签函数签名统一：``label(decision_point_ts, result, subsequent_bars) -> <Label>``。

覆盖三类判定（plan §1.3.2 表）：
| 判定 | Ground-truth 标签 | 数据来源 |
|---|---|---|
| 结构判定 | 次日方向是否匹配结构隐含倾向 | 次日日线 |
| 诱多/诱空 | 突破关键位后 N 根内是否真回到另一侧 | 后续分时/日线 |
| 做 T 建议 | 建议方向与后续是否回归一致 | 后续分时/日线 |
"""

from __future__ import annotations

from dataclasses import dataclass, field
from datetime import datetime

# 结构类型 → 隐含市场倾向（用于方向性标签）
_STRUCTURE_TENDENCY: dict[str, str] = {
    "reversal": "down",          # 撤退：看空
    "euphoria": "up",            # 情绪高潮：看多
    "trend_continuation": "up",  # 普涨延续：看多
    "grouping": "up",            # 抱团：看多
    "speculation": "unknown",    # 妖股炒作：方向不明
    "chaos": "unknown",          # 混沌：方向不明
    "range_bound": "unknown",    # 震荡：方向不明
}


@dataclass
class Bar:
    """单根 K 线 / 分时点（统一接口）。"""

    ts: str
    open: float
    high: float
    low: float
    close: float
    vol: float = 0.0

    @property
    def body(self) -> float:
        return self.close - self.open


@dataclass
class StructureLabel:
    """结构判定标签。"""

    date: str
    decision_structure: str
    label: str  # "match" | "mismatch" | "unknown"
    basis: str
    no_lookahead: bool = True


@dataclass
class TrapLabel:
    """诱多/诱空标签。"""

    code: str
    date: str
    direction: str  # "bull" | "bear"
    breakout_ref: float
    label: str  # "real" | "false" | "unknown"
    basis: str
    no_lookahead: bool = True


@dataclass
class TTradeLabel:
    """做 T 建议标签。"""

    code: str
    date: str
    suggested_direction: str  # "long" | "short"
    label: str  # "win" | "loss" | "unknown"
    basis: str
    no_lookahead: bool = True


# ─────────────── 穿越防护 ───────────────

_TS_FORMATS = ("%Y-%m-%d %H:%M:%S", "%Y-%m-%d %H:%M", "%Y-%m-%d")


def _parse_ts(ts: str) -> datetime:
    for fmt in _TS_FORMATS:
        try:
            return datetime.strptime(ts, fmt)
        except ValueError:
            continue
    raise ValueError(f"无法解析时间戳: {ts!r}")


def _assert_no_lookahead(decision_point_ts: str, bars: list[Bar]) -> None:
    """断言所有被消费的 bar 都 ``>= decision_point_ts``（无穿越）。

    :raises AssertionError: 存在早于决策点的 bar。
    """
    dp = _parse_ts(decision_point_ts)
    for b in bars:
        if _parse_ts(b.ts) < dp:
            raise AssertionError(
                f"穿越违规：bar ts={b.ts} 早于决策点 {decision_point_ts}，"
                f"标签只能消费决策点之后的数据"
            )


def _subsequent(bars: list[Bar], decision_point_ts: str) -> list[Bar]:
    """决策点之后的 bar（严格 ``> decision_point_ts``）。"""
    dp = _parse_ts(decision_point_ts)
    return [b for b in bars if _parse_ts(b.ts) > dp]


# ─────────────── 结构判定标签 ───────────────

def label_structure(
    decision_point_ts: str,
    decision_structure: str,
    subsequent_bars: list[Bar],
    reference_close: float,
) -> StructureLabel:
    """次日方向是否匹配结构隐含倾向（plan §1.3.2 结构判定）。

    :param decision_point_ts: 决策时点。
    :param decision_structure: 决策判定的结构类型。
    :param subsequent_bars: 决策点之后的日线（``ts`` 恒 ≥ 决策点，内部断言）。
    :param reference_close: 决策日收盘（计算次日收益率的基准）。
    :returns: :class:`StructureLabel`；无后续 bar 或结构方向不明 → ``unknown``。
    """
    _assert_no_lookahead(decision_point_ts, subsequent_bars)
    subs = _subsequent(bars=subsequent_bars, decision_point_ts=decision_point_ts)
    tendency = _STRUCTURE_TENDENCY.get(decision_structure, "unknown")

    if not subsequent_bars or reference_close <= 0:
        return StructureLabel(decision_point_ts, decision_structure, "unknown",
                              "无后续K线或基准价缺失", no_lookahead=True)
    if tendency == "unknown":
        return StructureLabel(decision_point_ts, decision_structure, "unknown",
                              f"结构 {decision_structure} 方向不明，不产生方向性标签",
                              no_lookahead=True)

    nxt = subs[0]
    ret = (nxt.close - reference_close) / reference_close
    expected_up = tendency == "up"
    actual_up = ret > 0
    match = expected_up == actual_up
    return StructureLabel(
        decision_point_ts, decision_structure,
        "match" if match else "mismatch",
        f"次日收益 {ret:+.2%}，结构倾向 {'看多' if expected_up else '看空'}，"
        f"{'匹配' if match else '不匹配'}",
        no_lookahead=True,
    )


# ─────────────── 诱多/诱空标签 ───────────────

def label_intraday_trap(
    code: str,
    decision_point_ts: str,
    direction: str,
    breakout_ref: float,
    subsequent_bars: list[Bar],
    look_back_n: int = 5,
) -> TrapLabel:
    """突破关键位后 N 根内是否真回到另一侧（plan §1.3.2 诱多/诱空）。

    - ``bull``（诱多）：突破 ``breakout_ref`` 上沿 → 后续 N 根内收盘回到 ref 下方 = 真诱多。
    - ``bear``（诱空）：跌破 ``breakout_ref`` → 后续 N 根内收盘回到 ref 上方 = 真诱空。

    :param look_back_n: 判定"真反转"的最大后续根数。
    """
    _assert_no_lookahead(decision_point_ts, subsequent_bars)
    subs = _subsequent(bars=subsequent_bars, decision_point_ts=decision_point_ts)
    if not subsequent_bars or breakout_ref <= 0:
        return TrapLabel(code, decision_point_ts, direction, breakout_ref, "unknown",
                         "无后续K线", no_lookahead=True)

    window = subs[:look_back_n]
    if direction == "bull":
        # 真诱多：后续出现收盘 < ref（价回到关键位另一侧）
        reversed_flag = any(b.close < breakout_ref for b in window)
        label = "real" if reversed_flag else "false"
        basis = f"后续{len(window)}根内收盘{'跌破' if reversed_flag else '未跌破'}参考位 {breakout_ref:.2f}"
    else:  # bear
        reversed_flag = any(b.close > breakout_ref for b in window)
        label = "real" if reversed_flag else "false"
        basis = f"后续{len(window)}根内收盘'升回'参考位 {breakout_ref:.2f}"
    return TrapLabel(code, decision_point_ts, direction, breakout_ref, label, basis,
                     no_lookahead=True)


# ─────────────── 做 T 建议标签 ───────────────

def label_t_trade(
    code: str,
    decision_point_ts: str,
    suggested_direction: str,
    subsequent_bars: list[Bar],
) -> TTradeLabel:
    """建议方向与后续是否回归一致（plan §1.3.2 做 T 建议）。

    :param suggested_direction: "long"（做多/正 T）或 "short"（做空/反 T）。
    """
    _assert_no_lookahead(decision_point_ts, subsequent_bars)
    subs = _subsequent(bars=subsequent_bars, decision_point_ts=decision_point_ts)
    if not subsequent_bars or len(subs) < 1:
        return TTradeLabel(code, decision_point_ts, suggested_direction, "unknown",
                           "无后续K线", no_lookahead=True)

    first, last = subs[0].close, subs[-1].close
    if first <= 0:
        return TTradeLabel(code, decision_point_ts, suggested_direction, "unknown",
                           "基准价缺失", no_lookahead=True)
    ret = (last - first) / first
    # long 赢 = 后续上涨；short 赢 = 后续下跌
    win = ret > 0 if suggested_direction == "long" else ret < 0
    return TTradeLabel(
        code, decision_point_ts, suggested_direction,
        "win" if win else "loss",
        f"后续{len(subs)}根收益 {ret:+.2%}，{'做多' if suggested_direction == 'long' else '做空'}"
        f"{'盈利' if win else '亏损'}",
        no_lookahead=True,
    )


# ─────────────── 从 fixture 条构造 Bar ───────────────

def bars_from_kline(raw_kline: list[dict]) -> list[Bar]:
    """opentdx/kline fixture 原始条 → :class:`Bar`（按 datetime 升序）。"""
    bars = [
        Bar(ts=p["datetime"].split()[0], open=float(p["open"]), high=float(p["high"]),
            low=float(p["low"]), close=float(p["close"]), vol=float(p.get("vol", 0.0)))
        for p in raw_kline
    ]
    return sorted(bars, key=lambda b: _parse_ts(b.ts))


def bars_from_intraday(raw_intraday: list[dict], date: str) -> list[Bar]:
    """分时 fixture 原始条 → :class:`Bar`（time 拼接 date）。"""
    return [
        Bar(ts=f"{date} {p['time']}", open=float(p["price"]), high=float(p["price"]),
            low=float(p["price"]), close=float(p["price"]), vol=float(p.get("vol", 0.0)))
        for p in raw_intraday
    ]


@dataclass
class DayLabels:
    """单交易日全部标签（供聚合）。"""

    date: str
    structure: StructureLabel | None = None
    traps: list[TrapLabel] = field(default_factory=list)
    t_trades: list[TTradeLabel] = field(default_factory=list)

    @property
    def has_labels(self) -> bool:
        return bool(self.structure or self.traps or self.t_trades)

    def to_dict(self) -> dict:
        return {
            "date": self.date,
            "structure": self.structure.__dict__ if self.structure else None,
            "traps": [t.__dict__ for t in self.traps],
            "t_trades": [t.__dict__ for t in self.t_trades],
        }
