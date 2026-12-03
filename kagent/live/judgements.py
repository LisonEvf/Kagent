"""判断引擎（门面）：把真实盘面数据转成「挂起判断卡」。

## D11-08：按职责拆分为 ``judgements_parts`` 子包

本模块原来是一个 1326 行的单体文件，同时装着「打分工具 / 5 张主判断卡 / 轮动卡 /
反向卡 / 可验证表达式 / 观察池 / 告警 / 验证清单」六件事。阅读时必须整段跳过
600 行才能找到某个函数，review 与定位都很困难。现在按职责拆开：

| 模块 | 职责 | 行数量级 |
|---|---|---|
| ``judgements_parts.scoring`` | 归一化 / 打分 / 立场推导 / 句式工具 | ~120 |
| ``judgements_parts.cards`` | J1–J5 五张主判断卡（``build_judgements``） | ~660 |
| ``judgements_parts.rotation_card`` | A3 板块轮动卡 | ~170 |
| ``judgements_parts.counterparts`` | A5 反向卡、盘中可验证表达式、叙述写回 | ~220 |
| ``judgements_parts.watchlist`` | 观察池 / 告警 / 验证清单 | ~160 |

**本模块只做重导出**，对外接口（``build_judgements`` / ``build_watchlist`` /
``build_alerts`` / ``build_verification`` / ``apply_narrative_fields`` 以及
``judgements._clamp`` 这类内部工具）**与拆分前完全一致**——调用方与测试都不需要改。

边界（plan §0 / §16，保持不变）：

- 结构类型由 ``service.classify_structure`` 规则判定，本包不判定结构；
- 生成的是**可证伪假设**（``status=SUSPENDED``），置信度由**可复算的证据打分**给出，
  每个分值都能追到具体字段；
- 叙述文本可由 LLM 生成（``narrative_source="llm"``），不可用时降级为规则模板，
  数值永远来自数据。
"""

from __future__ import annotations

from kagent.live.judgements_parts.cards import build_judgements
from kagent.live.judgements_parts.counterparts import (
    _apply_narrative,
    _attach_counterparts,
    _build_checks,
    _counterpart_title,
    apply_narrative_fields,
)
from kagent.live.judgements_parts.rotation_card import build_rotation_card
from kagent.live.judgements_parts.scoring import (
    STATUS_LABEL,
    SUSPENDED,
    _blend,
    _card_confidence,
    _clamp,
    _history,
    _n,
    _pct,
    _signed,
    _stance_of,
    _yi,
)
from kagent.live.judgements_parts.watchlist import (
    build_alerts,
    build_verification,
    build_watchlist,
)

__all__ = [
    # 判断卡
    "build_judgements",
    "build_rotation_card",
    "build_watchlist",
    "build_alerts",
    "build_verification",
    "apply_narrative_fields",
    # 状态
    "SUSPENDED",
    "STATUS_LABEL",
    # 打分工具（历史调用方直接引用过这些下划线函数，保持可用）
    "_clamp",
    "_n",
    "_signed",
    "_blend",
    "_stance_of",
    "_pct",
    "_yi",
    "_card_confidence",
    "_history",
    "_build_checks",
    "_attach_counterparts",
    "_apply_narrative",
    "_counterpart_title",
]