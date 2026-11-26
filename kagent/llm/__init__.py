"""LLM 层（plan §16）。

- :class:`LLMClient` — 缓存 + 六道校验 + fallback + 白盒记录
- :class:`StreamProxyClient` — pi-ai HTTP 网关（streamProxy 契约）
- :func:`validate` — 六道校验实现
- :class:`FallbackLLMProvider` — 无网关时的离线降级
"""

from __future__ import annotations

from .client import LLMClient, build_llm_client
from .gateway import FallbackLLMProvider, StreamProxyClient, build_provider
from .validation import validate

__all__ = [
    "LLMClient", "build_llm_client",
    "StreamProxyClient", "FallbackLLMProvider", "build_provider",
    "validate",
]
