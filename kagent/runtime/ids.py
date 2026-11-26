"""ID 生成（plan T0-5）。

- ``next_event_id(date, phase)``：``EVT-{date}-{phase}-{seq:02d}``，``seq`` 按 date 自增
  （Redis ``INCR`` 的 InMemory 近似），保证同秒生成也全唯一。
- ``next_hypothesis_id(date, seq)``：``H-{date}-{seq:02d}``。

验收（plan T0-5）：同秒生成 100 个 ID 全唯一；冻结 14:00 得到正确 TTL。
"""

from __future__ import annotations

_counters: dict[str, int] = {}


def next_event_id(date: str, phase: str) -> str:
    """生成唯一事件 id（当日序号自增，跨日重置）。

    :param date: 交易日期 ``YYYY-MM-DD``。
    :param phase: 阶段名（``AUCTION`` / ``OPEN30`` / ``INTRADAY`` …），仅用于可读性。
    :returns: ``EVT-{date}-{phase}-{seq:02d}``。
    """
    seq = _counters.get(date, 0) + 1
    _counters[date] = seq
    return f"EVT-{date}-{phase}-{seq:02d}"


def next_hypothesis_id(date: str, seq: int) -> str:
    """生成唯一假设卡 id。

    :param date: 交易日期 ``YYYY-MM-DD``。
    :param seq: 当日序号（由调用方或 Redis INCR 提供）。
    :returns: ``H-{date}-{seq:02d}``。
    """
    return f"H-{date}-{seq:02d}"


def reset_counters() -> None:
    """测试隔离：清空当日序号计数器。"""
    _counters.clear()
