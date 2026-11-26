"""Kagent：交易复盘与盘中验证 Agent 系统（plan v1.0）。

Phase 0 交付：
- contracts   — plan §7 + §16.6 全部 JSON Schema（pydantic v2）
- config      — env-driven 配置（plan §0 硬边界固化）
- memory      — 四层记忆接口 + InMemory + Postgres + Redis
- data        — DataAdapter（opentdx 归一化 + fixture 降级）+ 健康检查
- llm         — LLMClient（缓存 + 六道校验 + fallback + 白盒记录）
"""

from __future__ import annotations

__version__ = "0.1.0"
