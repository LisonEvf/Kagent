"""区间通道（ivchannel）：把 scanner 的「分钟级、同时点、全市场」判断接进 Kagent。

设计约束（融合方案 §1）：

- **只读**：本包的输出不进 ``rules/``、``entry_gate``、``llm/``；
- **独立时钟**：区间概念来自 scanner 配置，与 ``session_phase`` 不同义（C2）；
- **强制新鲜**：区间边界取数不走快照磁盘缓存（C3）；
- **差分 VWAP 只增不改**：新增字段，不替换现有 ``price``（C4）；
- **静默**：回补不阻塞启动、不弹窗、不刷 SSE（C5）。
"""

from __future__ import annotations

__all__ = ["clock", "contracts", "coverage", "backfill", "store"]