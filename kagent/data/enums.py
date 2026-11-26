"""opentdx 0.2.4 枚举封装（plan §1.2.3 / §8.1.2）。

集中封装 opentdx 的 MARKET / PERIOD / ADJUST / SORT_TYPE / SORT_ORDER / BOARD_TYPE，
便于 DataAdapter 统一调用并锁定行为（避免散落的魔法字符串）。
"""

from __future__ import annotations

from opentdx import ADJUST, MARKET, PERIOD
from opentdx.tdxClient import SORT_ORDER, SORT_TYPE

__all__ = ["ADJUST", "MARKET", "PERIOD", "SORT_ORDER", "SORT_TYPE"]

# 供 DataAdapter 使用的默认 K 线参数
DEFAULT_KLINE_COUNT = 60
KLINE_ADJUST = ADJUST.QFQ

# 板块默认：按成交额降序
BOARD_SORT_TYPE = SORT_TYPE.TOTAL_AMOUNT
BOARD_SORT_ORDER = SORT_ORDER.DESC
BOARD_COUNT = 80
