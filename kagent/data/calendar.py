"""交易日历（D11-13）：A 股法定休市 + 调休日。

## 为什么要独立成一个模块

旧实现的交易日判断只有一句 ``while d.weekday() >= 5: d += 1 day``
（``live/service.py:next_trading_day``、``runtime/scheduler.prev_trading_day``）：

- 国庆 / 春节等连续休市时，「下一交易日」会落到实际休市日 → 判断卡上的
  「次日 09:15 看三点」、行动台的「【下一交易日 计划】」、盘前归因的
  ``prev_limit_up`` 全部错位一天；
- T+1 / T+3 / T+5 的**兑现回放本身没事**（它按日 K 的交易日数取），但凡是
  「按自然日推算交易日」的文案与判据都会错——典型的「局部对、全局错」。

本模块提供一个**可注入、可扩展**的交易日历：

1. 内置 :data:`HOLIDAYS` —— 覆盖 2025–2027 的法定休市日（含调休补班日说明）；
2. 支持外部日历文件（``data/market_calendar.txt``，每行 ``YYYY-MM-DD``），
   用于补录临时休市（如台风、重大事件）而无需改代码；
3. **未知年份优雅降级**：日历覆盖不到的年份退回「只跳周末」，并在
   :func:`infer_trading_day` 里如实标注 ``fallback=True``，不假装知道。

## 口径

- ``is_trading_day(d)``：非周末 **且** 不在休市表里；
- ``next_trading_day(d, n=1)``：从 ``d`` 的**次日**起算第 n 个交易日；
- ``prev_trading_day(d, n=1)``：从 ``d`` 的**前一日**起算第 n 个交易日；
- ``trading_days_between(a, b)``：闭区间内的交易日数（用于 T+N 偏移校验）。

数据来源说明：休市日按国务院节假日安排整理；**调休补班的周末不交易**
（A 股不跟随周末补班开市），因此本表只需要「周末 + 法定休市日」。
"""

from __future__ import annotations

import os
from datetime import date, datetime, timedelta
from functools import lru_cache

from kagent.data._paths import data_root

# ---------------------------------------------------------------- 法定休市日
# 按国务院办公厅节假日安排整理（A 股：周末一律休市，另加下列工作日休市）。
# 每年年底更新一次即可；缺失年份自动降级为「只跳周末」。
HOLIDAYS: frozenset[str] = frozenset({
    # ---- 2025 ----
    "2025-01-01",                                                    # 元旦
    "2025-01-28", "2025-01-29", "2025-01-30", "2025-01-31",          # 春节
    "2025-02-03", "2025-02-04",
    "2025-04-04", "2025-04-07",                                      # 清明
    "2025-05-01", "2025-05-02", "2025-05-05",                        # 劳动节
    "2025-06-02",                                                    # 端午
    "2025-10-01", "2025-10-02", "2025-10-03", "2025-10-06",          # 国庆+中秋
    "2025-10-07", "2025-10-08",
    # ---- 2026 ----
    "2026-01-01", "2026-01-02",                                      # 元旦
    "2026-02-16", "2026-02-17", "2026-02-18", "2026-02-19",          # 春节
    "2026-02-20", "2026-02-23",
    "2026-04-06",                                                    # 清明
    "2026-05-01", "2026-05-04", "2026-05-05",                        # 劳动节
    "2026-06-19",                                                    # 端午
    "2026-09-25",                                                    # 中秋
    "2026-10-01", "2026-10-02", "2026-10-05", "2026-10-06",          # 国庆
    "2026-10-07", "2026-10-08",
    # ---- 2027（预排，随官方安排更新）----
    "2027-01-01",                                                    # 元旦
    "2027-02-08", "2027-02-09", "2027-02-10", "2027-02-11",          # 春节
    "2027-02-12", "2027-02-15",
    "2027-04-05",                                                    # 清明
    "2027-05-03", "2027-05-04", "2027-05-05",                        # 劳动节
    "2027-06-09",                                                    # 端午
    "2027-09-15",                                                    # 中秋
    "2027-10-01", "2027-10-04", "2027-10-05", "2027-10-06",          # 国庆
    "2027-10-07", "2027-10-08",
})

# 日历覆盖的年份区间（区间外一律走「只跳周末」降级路径）
COVERED_YEARS: frozenset[int] = frozenset({2025, 2026, 2027})

# 外部补录文件（每行一个 YYYY-MM-DD，'#' 起注释）；缺失不影响运行
CALENDAR_FILE = os.environ.get("KAGENT_MARKET_CALENDAR") or str(data_root() / "market_calendar.txt")


def _parse(d: date | datetime | str) -> date:
    if isinstance(d, datetime):
        return d.date()
    if isinstance(d, date):
        return d
    return date.fromisoformat(str(d)[:10])


@lru_cache(maxsize=4)
def _external_holidays(path: str) -> frozenset[str]:
    """读取外部补录休市日（带缓存）。文件不存在/不可读 → 空集。"""
    try:
        if not path or not os.path.exists(path):
            return frozenset()
        out = set()
        with open(path, encoding="utf-8") as fh:
            for line in fh:
                line = line.split("#", 1)[0].strip()
                if line:
                    out.add(line[:10])
        return frozenset(out)
    except OSError:
        return frozenset()


def all_holidays(path: str | None = None) -> frozenset[str]:
    """内置休市日 ∪ 外部补录休市日。"""
    return HOLIDAYS | _external_holidays(path if path is not None else CALENDAR_FILE)


def year_covered(year: int) -> bool:
    """该年是否有可靠日历（否则只能退回「只跳周末」）。"""
    return year in COVERED_YEARS


def is_trading_day(d: date | datetime | str, *, path: str | None = None) -> bool:
    """是否交易日：非周末且不在休市表。"""
    day = _parse(d)
    if day.weekday() >= 5:
        return False
    return day.isoformat() not in all_holidays(path)


def next_trading_day(
    d: date | datetime | str | None = None,
    n: int = 1,
    *,
    path: str | None = None,
) -> str:
    """从 ``d`` 的**次日**起算第 ``n`` 个交易日（``n>=1``）。

    :param d: 基准日（缺省今天）。
    :param n: 第几个交易日，默认 1。
    """
    if n < 1:
        raise ValueError("n 必须 >= 1")
    cur = _parse(d or date.today())
    found = 0
    # 上限 400 天：足够跨过任何一次长假，异常输入不会死循环
    for _ in range(4000):
        cur += timedelta(days=1)
        if is_trading_day(cur, path=path):
            found += 1
            if found >= n:
                return cur.isoformat()
    raise RuntimeError(f"找不到第 {n} 个交易日（起点 {d}）")


def prev_trading_day(
    d: date | datetime | str | None = None,
    n: int = 1,
    *,
    path: str | None = None,
) -> str:
    """从 ``d`` 的**前一日**起算第 ``n`` 个交易日。"""
    if n < 1:
        raise ValueError("n 必须 >= 1")
    cur = _parse(d or date.today())
    found = 0
    for _ in range(4000):
        cur -= timedelta(days=1)
        if is_trading_day(cur, path=path):
            found += 1
            if found >= n:
                return cur.isoformat()
    raise RuntimeError(f"找不到第 {n} 个交易日（起点 {d}）")


def infer_trading_day(d: date | datetime | str, *, path: str | None = None) -> dict:
    """推断 ``d`` 实际所属的交易日，并说明依据。

    「节假日的行情快照」属于哪个交易日？——取决于快照里的 ``as_of`` 从哪来。
    这里只回答「日期本身是不是交易日」，并如实标出 ``fallback``：

    - 是交易日 → ``{"date": d, "is_trading": True, "fallback": False}``；
    - 不是 → ``{"date": prev_trading_day(d), "is_trading": False, ...}``；
    - 年份不在日历覆盖区间 → ``fallback=True``（只按周末判断，可能不准）。
    """
    day = _parse(d)
    covered = year_covered(day.year)
    trading = is_trading_day(day, path=path)
    return {
        "date": day.isoformat() if trading else prev_trading_day(day, path=path),
        "is_trading": trading,
        "fallback": not covered,
        "reason": ("交易日" if trading else "非交易日（周末/休市），归属上一交易日")
        + ("" if covered else f"；{day.year} 年日历未收录，按周末粗略判断"),
    }


def trading_days_between(
    start: date | datetime | str,
    end: date | datetime | str,
    *,
    path: str | None = None,
) -> int:
    """闭区间 ``[start, end]`` 内的交易日数（含两端，均为交易日时）。"""
    a, b = _parse(start), _parse(end)
    if a > b:
        a, b = b, a
    count = 0
    cur = a
    while cur <= b:
        if is_trading_day(cur, path=path):
            count += 1
        cur += timedelta(days=1)
    return count


def calendar_meta() -> dict:
    """日历自检信息（给健康检查/文档用）：覆盖年份、休市天数、补录文件路径。"""
    return {
        "covered_years": sorted(COVERED_YEARS),
        "builtin_holidays": len(HOLIDAYS),
        "external_file": CALENDAR_FILE,
        "external_holidays": len(_external_holidays(CALENDAR_FILE)),
    }
