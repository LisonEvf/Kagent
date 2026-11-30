"""Area 10 §10.3.4：盘口语言分析（Level2 预留接口）。

⚠️ 前置条件：需要 Level2 数据源接入。当前 opentdx 仅提供 Level1。
本模块为预留设计，待数据源就绪后实施。
当前所有函数返回 None/空值，优雅降级。
"""
from __future__ import annotations

from pydantic import BaseModel, Field


class OrderBookAnalysis(BaseModel):
    """盘口分析结果（Level2 就绪后填充）。"""

    bid_depth: float = 0.0           # 买盘深度(万元)
    ask_depth: float = 0.0           # 卖盘深度(万元)
    imbalance: float = 0.0           # 买卖不平衡度(-1~1, 正=买方强)
    cancel_speed: float = 0.0        # 撤单速度(笔/秒)
    spoofing_detected: bool = False  # 虚假挂单检测
    available: bool = False          # Level2 数据是否可用
    reason: str = "Level2 数据源未接入"  # 不可用原因


def analyze_order_book(code: str) -> OrderBookAnalysis | None:
    """预留接口：分析指定标的的盘口数据。

    当前实现：返回 None（Level2 未接入）。
    未来实现：接入 Level2 API 后返回完整分析。

    调用方应检查返回值是否为 None，或使用 available 字段判断。
    """
    return None


def is_level2_available() -> bool:
    """检查 Level2 数据源是否已接入。"""
    return False
