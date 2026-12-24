"""行情缓存 TTL 的唯一口径表（2026-12-24）。

分散在各调用点的魔法数字集中在这里：改一个值即可审计「哪类数据能旧多久」。
数值**保持 Kagent 原有节奏**，TTL 分层只借鉴外部行情服务的设计——它们的
多客户端/3s 节奏与本产品不同，盲目照抄只会把上游负载放大 5–10 倍。分层原则：

======== ======== =========================================
层       默认 TTL  说明
======== ======== =========================================
tick      1s        1 秒逐笔层（FastTicker 自己 1s 刷新内存）
auction   15s       竞价时段；盘外 120s
market    8s        盘中行情切片；盘外 60s
stock     45s       盘中个股详情；盘后/盘前 max(ttl, 300)
reference 300s      板块/ETF 等参考数据
snapshot  30s       盘中全 A 快照；收盘 120s；盘后 max(ttl, 300)
chart     12s       分时图当日；历史日 600s
======== ======== =========================================
"""

from __future__ import annotations

# 逐笔层（FastTicker 的 interval_s 由 settings 控制；此处是其默认值）
TICK = 1

# 全 A 快照（service._snap_ttl）
SNAPSHOT_LIVE = 30
SNAPSHOT_CLOSE = 120
SNAPSHOT_OFF = 300

# 个股 / 竞价 / 板块
STOCK_LIVE = 45
AUCTION_AUCTION = 15
AUCTION_OFF = 120
BOARD_AUCTION = 60
REFERENCE = 300
ETF = 120

# 行情切片 / 分时图 / 指数分时
MARKET_SLICE_LIVE = 8
MARKET_SLICE_OFF = 60
INDEX_TICK = 30
CHART_TODAY = 12
CHART_HISTORY = 600

__all__ = [
    "AUCTION_AUCTION",
    "AUCTION_OFF",
    "BOARD_AUCTION",
    "CHART_HISTORY",
    "CHART_TODAY",
    "ETF",
    "INDEX_TICK",
    "MARKET_SLICE_LIVE",
    "MARKET_SLICE_OFF",
    "REFERENCE",
    "SNAPSHOT_CLOSE",
    "SNAPSHOT_LIVE",
    "SNAPSHOT_OFF",
    "STOCK_LIVE",
    "TICK",
]
