"""Prompt 层（plan §16.4 三段式）。

- :class:`PromptRegistry` — Prompt 版本注册表
- :func:`register_default_prompts` — 注册 Phase 2 默认 Prompt
"""

from __future__ import annotations

from .registry import (
    PromptDef,
    PromptRegistry,
    get_registry,
    register_default_prompts,
)

# 自动注册 Phase 2 默认 Prompt，确保 Agent 侧始终可用。
register_default_prompts()

__all__ = [
    "PromptDef", "PromptRegistry",
    "get_registry", "register_default_prompts",
]
